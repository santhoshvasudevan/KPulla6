"""#147 — batch Value History range and starting price/NAV observations."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from market_data.models import Asset, AssetType, HistoricalPrice, PrimaryAssetClass
from market_data.nav_repository import (
    last_mutual_fund_navs_on_or_before,
    list_mutual_fund_navs_for_schemes,
)
from market_data.price_repository import (
    last_holding_prices_on_or_before,
    last_stock_prices_on_or_before,
    list_holding_prices_in_range,
)
from market_data.request_cache import latest_observation_cache
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from transactions.models import (
    BrokerImportComponent,
    BrokerTradeImportProposal,
    Transaction,
    TransactionType,
)

FIXED_TODAY = date(2026, 6, 15)
RANGE_START = date(2026, 1, 1)


@pytest.fixture
def today_patch(monkeypatch):
    monkeypatch.setattr("portfolios.dates.current_date", lambda: FIXED_TODAY)
    return FIXED_TODAY


def _price_query_count(captured) -> int:
    return sum(1 for q in captured if "historical_prices" in q["sql"].lower())


def _portfolio(user, *, name="Main", base="USD"):
    portfolio = ensure_default_portfolio(user)
    portfolio.name = name
    portfolio.base_currency = base
    portfolio.cash_aware_enabled = True
    portfolio.is_active = True
    portfolio.save(
        update_fields=["name", "base_currency", "cash_aware_enabled", "is_active", "updated_at"]
    )
    return portfolio


def _stock_price(symbol, d, close, *, currency="USD", asset_type=AssetType.STOCK):
    HistoricalPrice.objects.update_or_create(
        asset_symbol=symbol,
        date=d if isinstance(d, date) else date.fromisoformat(d),
        defaults={
            "close_price": Decimal(close),
            "currency": currency,
            "source": "test",
            "asset_type": asset_type,
        },
    )


def _buy(portfolio, *, symbol="USDBT", qty="1", price="100", day=None, currency="USD"):
    return Transaction.objects.create(
        portfolio=portfolio,
        asset_symbol=symbol,
        date=day or (FIXED_TODAY - timedelta(days=200)),
        type=TransactionType.BUY,
        quantity=Decimal(qty),
        price_per_share=Decimal(price),
        currency=currency,
        fees=Decimal("0"),
    )


def _mark_bond(user, portfolio, txn, *, symbol: str):
    proposal = BrokerTradeImportProposal.objects.create(
        user=user,
        portfolio=portfolio,
        file_sha256="a" * 64,
        history_digest="b" * 64,
        plan_digest="c" * 64,
        source_text="synthetic",
        status="APPLIED",
    )
    BrokerImportComponent.objects.create(
        portfolio=portfolio,
        proposal=proposal,
        provider_reference=f"bond-{txn.id}",
        component_role="SECURITY_MOVEMENT",
        content_digest="d" * 64,
        source_row=1,
        source_line="synthetic",
        normalized_json={"asset_symbol": symbol, "asset_type": AssetType.BOND},
        transaction=txn,
    )


def _mf_holding(portfolio, *, scheme="120503", units="10", nav="40", folio="F1", day=None):
    from tests.conftest import cached_mf_nav, historical_mf_transaction

    nav_day = day or (FIXED_TODAY - timedelta(days=200))
    cached_mf_nav(scheme, nav_day, nav)
    cached_mf_nav(scheme, FIXED_TODAY - timedelta(days=1), str(Decimal(nav) + 1))
    return historical_mf_transaction(
        portfolio,
        {
            "scheme_code": scheme,
            "scheme_name": f"Fund {scheme}",
            "folio_number": folio,
            "type": "BUY",
            "nav_date": nav_day,
            "investment_date": nav_day,
            "nav": nav,
            "units_allotted": units,
            "paid_value": str(Decimal(units) * Decimal(nav)),
            "market_value": str(Decimal(units) * Decimal(nav)),
            "fees": "0",
        },
        status="MATCH",
    )


def _perf_points(payload):
    if isinstance(payload, dict) and "points" in payload:
        return payload["points"]
    return payload


@pytest.mark.django_db
def test_last_stock_prices_on_or_before_batches_boundary_before_and_missing():
    as_of = RANGE_START
    before = as_of - timedelta(days=3)
    on_boundary = as_of
    after = as_of + timedelta(days=2)

    _stock_price("AAA", before, "10")
    _stock_price("AAA", on_boundary, "11")
    _stock_price("AAA", after, "99")  # must not win as-of / starting lookup
    _stock_price("BBB", before, "20")
    # CCC: only after as_of → no eligible starting observation
    _stock_price("CCC", after, "30")
    # DDD: older then newer on/before as_of — latest eligible date wins
    _stock_price("DDD", before, "1")
    _stock_price("DDD", on_boundary, "2")
    # Bond close must not satisfy stock lookup.
    _stock_price("BONDX", on_boundary, "999", asset_type=AssetType.BOND)

    with CaptureQueriesContext(connection) as captured:
        rows = last_stock_prices_on_or_before(
            ["aaa", "BBB", "CCC", "DDD", "BONDX", "MISS"], as_of
        )
    assert _price_query_count(captured) <= 2
    by_sym = {r.asset_symbol.upper(): r for r in rows}
    assert by_sym["AAA"].close_price == Decimal("11")
    assert by_sym["AAA"].date == on_boundary
    assert by_sym["BBB"].close_price == Decimal("20")
    assert "CCC" not in by_sym
    assert by_sym["DDD"].close_price == Decimal("2")
    assert by_sym["DDD"].date == on_boundary
    assert "BONDX" not in by_sym
    assert "MISS" not in by_sym
    assert all(r.date <= as_of for r in rows)


@pytest.mark.django_db
def test_last_holding_prices_keeps_bond_vs_stock_and_gap():
    Asset.objects.create(
        asset_type=AssetType.BOND,
        symbol="BOND.DE",
        display_name="Bond",
        currency="EUR",
        primary_asset_class=PrimaryAssetClass.DEBT,
        is_active=True,
    )
    _stock_price("SHARE", RANGE_START, "50", currency="EUR")
    _stock_price("BOND.DE", RANGE_START, "111", currency="EUR", asset_type=AssetType.STOCK)
    _stock_price(
        "BOND.DE",
        RANGE_START - timedelta(days=1),
        "105",
        currency="EUR",
        asset_type=AssetType.BOND,
    )

    rows = last_holding_prices_on_or_before(
        ["SHARE", "BOND.DE", "GAP"],
        RANGE_START,
        bond_symbols=["BOND.DE"],
        gap_symbols=["GAP"],
    )
    by_sym = {r.asset_symbol.upper(): r for r in rows}
    assert by_sym["SHARE"].close_price == Decimal("50")
    assert by_sym["BOND.DE"].close_price == Decimal("105")
    assert "GAP" not in by_sym


@pytest.mark.django_db
def test_mutual_fund_range_and_start_batch_preserve_scheme_and_boundaries():
    from tests.conftest import cached_mf_nav

    as_of = RANGE_START
    cached_mf_nav("120503", as_of - timedelta(days=5), "40")
    cached_mf_nav("120503", as_of, "41")
    cached_mf_nav("120503", as_of + timedelta(days=10), "42")
    cached_mf_nav("120503", FIXED_TODAY + timedelta(days=1), "999")  # future — excluded
    cached_mf_nav("120504", as_of - timedelta(days=1), "15")
    cached_mf_nav("120504", FIXED_TODAY - timedelta(days=1), "16")
    # Stock-typed row must not satisfy MF NAV.
    _stock_price("120505", as_of, "99", currency="INR")

    with CaptureQueriesContext(connection) as range_cap:
        ranged = list_mutual_fund_navs_for_schemes(
            ["120503", "120504", "120505"], as_of, FIXED_TODAY
        )
    assert _price_query_count(range_cap) <= 1
    assert all(r.date <= FIXED_TODAY for r in ranged)
    assert all(r.date >= as_of for r in ranged)
    schemes_in_range = {r.asset_symbol for r in ranged}
    assert "120503" in schemes_in_range
    assert "120504" in schemes_in_range
    assert "120505" not in schemes_in_range

    with CaptureQueriesContext(connection) as start_cap:
        starts = last_mutual_fund_navs_on_or_before(
            ["120503", "120504", "120505", "999999"], as_of
        )
    assert _price_query_count(start_cap) <= 1
    by_scheme = {r.asset_symbol: r for r in starts}
    assert by_scheme["120503"].close_price == Decimal("41")
    assert by_scheme["120503"].date == as_of
    assert by_scheme["120504"].close_price == Decimal("15")
    assert "120505" not in by_scheme
    assert "999999" not in by_scheme
    assert all(r.date <= as_of for r in starts)


@pytest.mark.django_db
def test_request_cache_reuses_equivalent_asof_lookups_only():
    _stock_price("AAA", RANGE_START, "10")
    with latest_observation_cache():
        with CaptureQueriesContext(connection) as first:
            rows = last_stock_prices_on_or_before(["AAA", "BBB"], RANGE_START)
        assert _price_query_count(first) <= 2
        assert len(rows) == 1
        with CaptureQueriesContext(connection) as again:
            again_rows = last_stock_prices_on_or_before(["AAA", "BBB"], RANGE_START)
        assert _price_query_count(again) == 0
        assert len(again_rows) == 1
        # Different as_of must not reuse.
        with CaptureQueriesContext(connection) as other:
            last_stock_prices_on_or_before(["AAA"], RANGE_START - timedelta(days=1))
        assert _price_query_count(other) >= 1


@pytest.mark.django_db
def test_value_history_range_start_queries_do_not_grow_per_instrument(
    api_client, seeded, test_user, today_patch
):
    portfolio = _portfolio(test_user, base="USD")
    _stock_price("AAA", RANGE_START - timedelta(days=10), "100")
    _stock_price("AAA", FIXED_TODAY - timedelta(days=1), "110")
    _stock_price("BBB", RANGE_START - timedelta(days=10), "50")
    _stock_price("BBB", FIXED_TODAY - timedelta(days=1), "55")
    _buy(portfolio, symbol="AAA", qty="1", price="100")
    _buy(portfolio, symbol="BBB", qty="2", price="50")

    def _vh_price_count():
        with CaptureQueriesContext(connection) as captured:
            response = api_client.get(
                "/api/v1/portfolio/performance",
                {
                    "portfolio_id": portfolio.id,
                    "metric": "value",
                    "range": "1Y",
                    "display_currency": "USD",
                },
            )
        assert response.status_code == 200, response.content
        return response.json(), _price_query_count(captured)

    baseline, baseline_prices = _vh_price_count()
    points = _perf_points(baseline)
    assert any(p.get("value") is not None for p in points)
    assert baseline_prices >= 1

    for index in range(3, 8):
        sym = f"S{index}"
        _stock_price(sym, RANGE_START - timedelta(days=10), "10")
        _stock_price(sym, FIXED_TODAY - timedelta(days=1), "11")
        _buy(portfolio, symbol=sym, qty="1", price="10")

    grown, grown_prices = _vh_price_count()
    assert grown_prices <= baseline_prices + 2


@pytest.mark.django_db
def test_value_history_mixed_instruments_single_and_all_preserve_gaps_and_bond_estimate(
    api_client, seeded, test_user, today_patch
):
    from fx.services import upsert_fx_rate

    usd = _portfolio(test_user, name="USD Book", base="USD")
    eur = Portfolio.objects.create(
        user=test_user,
        name="EUR Book",
        base_currency="EUR",
        cash_aware_enabled=True,
        is_active=True,
    )

    # Observations before the 1Y emit window (bootstrap), on a mid-range day, and recent.
    pre_range = FIXED_TODAY - timedelta(days=400)
    _stock_price("USDX", pre_range, "180", currency="USD")
    _stock_price("USDX", RANGE_START, "190", currency="USD")
    _stock_price("USDX", FIXED_TODAY - timedelta(days=1), "200", currency="USD")
    _buy(usd, symbol="USDX", qty="1", price="180", day=pre_range)

    _mf_holding(
        usd,
        scheme="120503",
        units="2",
        nav="50",
        folio="U1",
        day=pre_range,
    )

    Asset.objects.create(
        asset_type=AssetType.BOND,
        symbol="BOND.DE",
        display_name="Bond",
        currency="EUR",
        primary_asset_class=PrimaryAssetClass.DEBT,
        is_active=True,
    )
    bond_txn = Transaction.objects.create(
        portfolio=eur,
        asset_symbol="BOND.DE",
        date=pre_range,
        type=TransactionType.BUY,
        quantity=Decimal("2"),
        price_per_share=Decimal("100"),
        currency="EUR",
        fees=Decimal("0"),
    )
    _mark_bond(test_user, eur, bond_txn, symbol="BOND.DE")
    # Stock-typed close must not value the verified bond → purchase-price estimate.
    _stock_price("BOND.DE", FIXED_TODAY, "999", currency="EUR", asset_type=AssetType.STOCK)

    upsert_fx_rate(
        from_currency="INR",
        to_currency="USD",
        row_date=FIXED_TODAY - timedelta(days=1),
        rate=Decimal("0.01"),
    )
    upsert_fx_rate(
        from_currency="INR",
        to_currency="EUR",
        row_date=FIXED_TODAY - timedelta(days=1),
        rate=Decimal("0.011"),
    )

    single = api_client.get(
        "/api/v1/portfolio/performance",
        {
            "portfolio_id": usd.id,
            "metric": "value",
            "range": "1Y",
            "display_currency": "USD",
        },
    )
    assert single.status_code == 200
    single_points = _perf_points(single.json())
    terminal = next(
        p for p in reversed(single_points) if p["date"] == FIXED_TODAY.isoformat()
    )
    # Stock 200 + MF 2 * 51 INR * 0.01.
    assert terminal["value"] == pytest.approx(200.0 + 2 * 51 * 0.01, rel=1e-6)

    # Absent in-window close: bootstrap still supplies the starting observation.
    HistoricalPrice.objects.filter(
        asset_symbol="USDX", date__gt=pre_range
    ).delete()
    boot = last_stock_prices_on_or_before(["USDX"], RANGE_START)
    assert len(boot) == 1
    assert boot[0].date == pre_range
    assert boot[0].close_price == Decimal("180")

    eur_perf = api_client.get(
        "/api/v1/portfolio/performance",
        {
            "portfolio_id": eur.id,
            "metric": "value",
            "range": "1Y",
            "display_currency": "EUR",
        },
    )
    assert eur_perf.status_code == 200
    eur_body = eur_perf.json()
    warnings = eur_body.get("warnings", []) if isinstance(eur_body, dict) else []
    assert any("purchase prices" in w.lower() for w in warnings)
    eur_terminal = next(
        p
        for p in reversed(_perf_points(eur_body))
        if p["date"] == FIXED_TODAY.isoformat()
    )
    assert eur_terminal["value"] == pytest.approx(200.0, rel=1e-6)

    all_perf = api_client.get(
        "/api/v1/portfolio/performance",
        {
            "portfolio_scope": "all",
            "metric": "value",
            "range": "1Y",
            "display_currency": "EUR",
        },
    )
    assert all_perf.status_code == 200
    all_points = _perf_points(all_perf.json())
    assert any(p.get("value") is not None for p in all_points)

    # MF NAV missing → gap / warning path preserved (not silently zero).
    HistoricalPrice.objects.filter(
        asset_symbol="120503", asset_type=AssetType.MUTUAL_FUND
    ).delete()
    missing = api_client.get(
        "/api/v1/portfolio/performance",
        {
            "portfolio_id": usd.id,
            "metric": "value",
            "range": "1Y",
            "display_currency": "USD",
        },
    ).json()
    missing_warnings = missing.get("warnings", []) if isinstance(missing, dict) else []
    assert missing_warnings or any(
        p.get("value") is None for p in _perf_points(missing)
    )


@pytest.mark.django_db
def test_range_list_does_not_include_future_rows():
    future = FIXED_TODAY + timedelta(days=5)
    _stock_price("AAA", FIXED_TODAY - timedelta(days=1), "10")
    _stock_price("AAA", future, "99")
    rows = list_holding_prices_in_range(
        ["AAA"],
        RANGE_START,
        FIXED_TODAY,
        bond_symbols=[],
        gap_symbols=[],
    )
    assert rows
    assert all(r.date <= FIXED_TODAY for r in rows)
    assert all(r.close_price != Decimal("99") for r in rows)
