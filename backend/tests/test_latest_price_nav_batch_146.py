"""#146 — batch latest price/NAV reads for Summary and Current Value."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from market_data.models import Asset, AssetType, HistoricalPrice, PrimaryAssetClass
from market_data.nav_repository import latest_mutual_fund_navs_by_scheme
from market_data.price_lookup import latest_historical_price
from market_data.price_repository import (
    latest_holding_prices,
    latest_stock_prices_by_symbol,
)
from market_data.request_cache import latest_observation_cache
from portfolios.models import Portfolio
from portfolios.scope import ResolvedPortfolioScope
from portfolios.seed import ensure_default_portfolio
from portfolios.summary_service import (
    build_portfolio_summary,
    compute_scope_current_value,
)
from transactions.models import (
    BrokerImportComponent,
    BrokerTradeImportProposal,
    Transaction,
    TransactionType,
)

FIXED_TODAY = date(2026, 6, 15)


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
        date=day or (FIXED_TODAY - timedelta(days=30)),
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


def _mf_holding(portfolio, *, scheme="120503", units="10", nav="40", folio="F1"):
    from tests.conftest import cached_mf_nav, historical_mf_transaction

    nav_day = FIXED_TODAY - timedelta(days=5)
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


@pytest.mark.django_db
def test_latest_stock_prices_batch_uses_bounded_queries_and_tie_break():
    earlier = FIXED_TODAY - timedelta(days=2)
    _stock_price("AAA", earlier, "10")
    _stock_price("AAA", FIXED_TODAY, "12")
    _stock_price("BBB", FIXED_TODAY, "20")
    # Older row with higher id must not beat a newer date.
    _stock_price("CCC", earlier, "1")
    _stock_price("CCC", FIXED_TODAY, "3")
    # Bond close must not satisfy a stock lookup.
    _stock_price("BONDX", FIXED_TODAY, "999", asset_type=AssetType.BOND)

    with CaptureQueriesContext(connection) as captured:
        rows = latest_stock_prices_by_symbol(["aaa", "BBB", "CCC", "BONDX", "MISS"])
    assert _price_query_count(captured) <= 2
    assert rows["AAA"].close_price == Decimal("12")
    assert rows["BBB"].close_price == Decimal("20")
    assert rows["CCC"].close_price == Decimal("3")
    assert "BONDX" not in rows
    assert "MISS" not in rows


@pytest.mark.django_db
def test_latest_holding_prices_keeps_bond_vs_stock_eligibility():
    Asset.objects.create(
        asset_type=AssetType.BOND,
        symbol="BOND.DE",
        display_name="Bond",
        currency="EUR",
        primary_asset_class=PrimaryAssetClass.DEBT,
        is_active=True,
    )
    _stock_price("SHARE", FIXED_TODAY, "50", currency="EUR")
    _stock_price("BOND.DE", FIXED_TODAY, "111", currency="EUR", asset_type=AssetType.STOCK)
    _stock_price("BOND.DE", FIXED_TODAY - timedelta(days=1), "105", currency="EUR", asset_type=AssetType.BOND)

    rows = latest_holding_prices(
        ["SHARE", "BOND.DE", "GAP"],
        bond_symbols=["BOND.DE"],
        gap_symbols=["GAP"],
    )
    assert rows["SHARE"].close_price == Decimal("50")
    assert rows["BOND.DE"].close_price == Decimal("105")
    assert "GAP" not in rows


@pytest.mark.django_db
def test_latest_mutual_fund_navs_batch_preserves_missing_and_scheme_identity():
    from tests.conftest import cached_mf_nav

    cached_mf_nav("120503", FIXED_TODAY - timedelta(days=2), "40")
    cached_mf_nav("120503", FIXED_TODAY - timedelta(days=1), "42")
    cached_mf_nav("120504", FIXED_TODAY, "15")
    # Stock row must not satisfy MF NAV.
    _stock_price("120505", FIXED_TODAY, "99", currency="INR")

    with CaptureQueriesContext(connection) as captured:
        navs = latest_mutual_fund_navs_by_scheme(["120503", "120504", "120505", "999999"])
    assert _price_query_count(captured) <= 2
    assert navs["120503"].status == "ok"
    assert navs["120503"].nav == Decimal("42")
    assert navs["120504"].nav == Decimal("15")
    assert navs["120505"].status == "nav_missing"
    assert navs["999999"].status == "nav_missing"


@pytest.mark.django_db
def test_request_cache_reuses_equivalent_latest_lookups_only():
    _stock_price("AAA", FIXED_TODAY, "10")
    with latest_observation_cache():
        with CaptureQueriesContext(connection) as first:
            assert latest_historical_price("AAA").close_price == Decimal("10")
            latest_stock_prices_by_symbol(["AAA", "BBB"])
        assert _price_query_count(first) <= 2
        with CaptureQueriesContext(connection) as again:
            assert latest_historical_price("AAA").close_price == Decimal("10")
            assert latest_historical_price("BBB") is None
            assert "AAA" in latest_stock_prices_by_symbol(["AAA"])
        assert _price_query_count(again) == 0


@pytest.mark.django_db
def test_summary_latest_price_queries_do_not_grow_per_instrument(
    api_client, seeded, test_user, today_patch
):
    portfolio = _portfolio(test_user, base="USD")
    _stock_price("AAA", FIXED_TODAY, "100")
    _stock_price("BBB", FIXED_TODAY, "50")
    _buy(portfolio, symbol="AAA", qty="1", price="100")
    _buy(portfolio, symbol="BBB", qty="2", price="50")

    def _summary_price_count():
        with CaptureQueriesContext(connection) as captured:
            response = api_client.get(
                "/api/v1/portfolio/summary",
                {
                    "portfolio_id": portfolio.id,
                    "include_timeseries": "false",
                    "display_currency": "USD",
                },
            )
        assert response.status_code == 200, response.content
        return response.json(), _price_query_count(captured)

    baseline, baseline_prices = _summary_price_count()
    assert baseline["current_value"] == pytest.approx(200.0, rel=1e-6)
    assert baseline_prices >= 1

    for index in range(3, 8):
        sym = f"S{index}"
        _stock_price(sym, FIXED_TODAY, "10")
        _buy(portfolio, symbol=sym, qty="1", price="10")

    grown, grown_prices = _summary_price_count()
    assert grown["current_value"] == pytest.approx(250.0, rel=1e-6)
    assert grown_prices <= baseline_prices + 2


@pytest.mark.django_db
def test_summary_and_value_history_mixed_instruments_single_and_all(
    api_client, seeded, test_user, today_patch
):
    usd = _portfolio(test_user, name="USD Book", base="USD")
    eur = Portfolio.objects.create(
        user=test_user,
        name="EUR Book",
        base_currency="EUR",
        cash_aware_enabled=True,
        is_active=True,
    )
    _stock_price("USDX", FIXED_TODAY, "200", currency="USD")
    _buy(usd, symbol="USDX", qty="1", price="200", currency="USD")
    _mf_holding(usd, scheme="120503", units="2", nav="50", folio="U1")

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
        date=FIXED_TODAY - timedelta(days=10),
        type=TransactionType.BUY,
        quantity=Decimal("2"),
        price_per_share=Decimal("100"),
        currency="EUR",
        fees=Decimal("0"),
    )
    _mark_bond(test_user, eur, bond_txn, symbol="BOND.DE")
    # No bond cache → purchase-price estimate (2 * 100).
    # Stock-typed close must not value the verified bond.
    _stock_price("BOND.DE", FIXED_TODAY, "999", currency="EUR", asset_type=AssetType.STOCK)

    from fx.services import upsert_fx_rate

    upsert_fx_rate(
        from_currency="INR",
        to_currency="USD",
        row_date=FIXED_TODAY - timedelta(days=1),
        rate=Decimal("0.01"),
    )
    single = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": usd.id,
            "include_timeseries": "false",
            "display_currency": "USD",
        },
    ).json()
    # Stock 200 + MF 2 * 51 INR * 0.01 USD/INR.
    assert single["current_value"] == pytest.approx(200.0 + 2 * 51 * 0.01, rel=1e-6)

    all_summary = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_scope": "all",
            "include_timeseries": "false",
            "display_currency": "EUR",
        },
    ).json()
    assert all_summary["current_value"] is not None
    assert any("purchase prices" in w.lower() for w in all_summary.get("warnings", []))

    eur_summary = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": eur.id,
            "include_timeseries": "false",
            "display_currency": "EUR",
        },
    ).json()
    assert eur_summary["current_value"] == pytest.approx(200.0, rel=1e-6)

    # Drop MF NAV → missing observation leaves Current Value unavailable (not zero).
    HistoricalPrice.objects.filter(
        asset_symbol="120503", asset_type=AssetType.MUTUAL_FUND
    ).delete()
    missing_payload = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": usd.id,
            "include_timeseries": "false",
            "display_currency": "USD",
        },
    ).json()
    assert any("NAV missing" in w for w in missing_payload.get("warnings", []))
    assert missing_payload["current_value"] is None

    scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[eur.id])
    current = compute_scope_current_value(
        scope=scope, display_currency="EUR", user=test_user
    )
    assert current.current_value == pytest.approx(200.0, rel=1e-6)

    perf = api_client.get(
        "/api/v1/portfolio/performance",
        {
            "portfolio_id": eur.id,
            "metric": "value",
            "range": "1Y",
            "display_currency": "EUR",
        },
    )
    assert perf.status_code == 200
    points = perf.json()["points"] if isinstance(perf.json(), dict) else perf.json()
    terminal = next(p for p in reversed(points) if p["date"] == FIXED_TODAY.isoformat())
    assert terminal["value"] == pytest.approx(200.0, rel=1e-6)


@pytest.mark.django_db
def test_build_portfolio_summary_reuses_latest_observation_cache(
    seeded, test_user, today_patch
):
    portfolio = _portfolio(test_user, base="USD")
    _stock_price("CACHE", FIXED_TODAY, "50")
    _buy(portfolio, symbol="CACHE", qty="2", price="50")
    scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio.id])

    with CaptureQueriesContext(connection) as captured:
        result = build_portfolio_summary(
            scope=scope,
            include_timeseries=False,
            display_currency="USD",
            user=test_user,
        )
    assert result.current_value == pytest.approx(100.0, rel=1e-6)
    # Valuation batch plus allocation must not re-issue one LIMIT-1 latest per reuse.
    limit_latest = sum(
        1
        for q in captured
        if "historical_prices" in q["sql"].lower()
        and "limit" in q["sql"].lower()
        and "row_number" not in q["sql"].lower()
        and "partition" not in q["sql"].lower()
    )
    assert limit_latest <= 2
