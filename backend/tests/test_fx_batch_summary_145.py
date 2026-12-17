"""#145 — batch repeated FX reads for Summary and shared Current Value."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from fx.lookup import (
    _apply_direct_preference_map_rows,
    _apply_legacy_map_rows,
    _merge_date_windows,
    convert_amount_with_fill,
    convert_amount_with_fill_from_maps,
    fx_request_cache,
    get_fx_rate_on_date,
    load_fx_rate_maps,
    load_fx_rate_maps_direct_for_dates,
)
from fx.models import FXRate
from fx.services import upsert_fx_rate
from market_data.models import AssetType, HistoricalPrice
from portfolios.models import Portfolio
from portfolios.scope import ResolvedPortfolioScope
from portfolios.seed import ensure_default_portfolio
from portfolios.summary_service import (
    build_portfolio_summary,
    compute_scope_current_value,
)
from transactions.models import Transaction, TransactionType

FIXED_TODAY = date(2026, 6, 15)


@pytest.fixture
def today_patch(monkeypatch):
    monkeypatch.setattr("portfolios.dates.current_date", lambda: FIXED_TODAY)
    return FIXED_TODAY


def _fx_query_count(captured) -> int:
    return sum(1 for q in captured if "fx_rates" in q["sql"].lower())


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


def _price(symbol, d, close, *, currency="USD"):
    HistoricalPrice.objects.update_or_create(
        asset_symbol=symbol,
        date=d if isinstance(d, date) else date.fromisoformat(d),
        defaults={
            "close_price": Decimal(close),
            "currency": currency,
            "source": "test",
            "asset_type": AssetType.STOCK,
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


@pytest.mark.django_db
def test_same_currency_and_exact_date_and_inverse_and_fill_and_missing():
    d = date(2026, 6, 10)
    earlier = d - timedelta(days=2)

    assert get_fx_rate_on_date("EUR", "EUR", d) == Decimal("1")
    amount, status = convert_amount_with_fill(Decimal("10"), "EUR", "EUR", d)
    assert amount == Decimal("10")
    assert status == "ok"

    upsert_fx_rate(from_currency="USD", to_currency="EUR", row_date=d, rate=Decimal("0.90"))
    assert get_fx_rate_on_date("USD", "EUR", d) == Decimal("0.90")

    FXRate.objects.all().delete()
    upsert_fx_rate(from_currency="EUR", to_currency="USD", row_date=d, rate=Decimal("1.25"))
    # Inverse-only: USD→EUR derived
    assert get_fx_rate_on_date("USD", "EUR", d) == Decimal("1") / Decimal("1.25")

    FXRate.objects.all().delete()
    upsert_fx_rate(from_currency="USD", to_currency="EUR", row_date=earlier, rate=Decimal("0.88"))
    amount, status = convert_amount_with_fill(Decimal("100"), "USD", "EUR", d)
    assert status == "filled"
    assert amount == Decimal("88")

    assert get_fx_rate_on_date("USD", "INR", d) is None
    amount, status = convert_amount_with_fill(Decimal("5"), "USD", "INR", d)
    assert amount is None
    assert status == "fx_unavailable"


@pytest.mark.django_db
def test_legacy_maps_and_direct_helper_diverge_on_non_reciprocal_rates():
    """Legacy last-wins inverse assignment vs direct-preference helper."""
    d = date(2026, 6, 11)
    usd_eur = upsert_fx_rate(
        from_currency="USD", to_currency="EUR", row_date=d, rate=Decimal("0.91")
    )
    eur_usd = upsert_fx_rate(
        from_currency="EUR", to_currency="USD", row_date=d, rate=Decimal("1.20")
    )

    # Point lookup always prefers the direct stored row.
    assert get_fx_rate_on_date("USD", "EUR", d) == Decimal("0.91")
    assert get_fx_rate_on_date("EUR", "USD", d) == Decimal("1.20")

    direct_maps = load_fx_rate_maps_direct_for_dates(
        {("USD", "EUR"), ("EUR", "USD")}, {d}, max_fill_days=0
    )
    assert direct_maps[("USD", "EUR")][d] == Decimal("0.91")
    assert direct_maps[("EUR", "USD")][d] == Decimal("1.20")

    # Controlled iteration order: process EUR→USD last so legacy overwrites USD→EUR
    # with the inverse of 1.20 (not the stored 0.91).
    legacy_out: dict[tuple[str, str], dict[date, Decimal]] = {}
    _apply_legacy_map_rows([usd_eur, eur_usd], legacy_out)
    assert legacy_out[("EUR", "USD")][d] == Decimal("1.20")
    assert legacy_out[("USD", "EUR")][d] == Decimal("1") / Decimal("1.20")
    assert legacy_out[("USD", "EUR")][d] != direct_maps[("USD", "EUR")][d]

    # Opposite controlled order: USD→EUR last restores the stored direct on that key.
    legacy_flipped: dict[tuple[str, str], dict[date, Decimal]] = {}
    _apply_legacy_map_rows([eur_usd, usd_eur], legacy_flipped)
    assert legacy_flipped[("USD", "EUR")][d] == Decimal("0.91")
    assert legacy_flipped[("EUR", "USD")][d] == Decimal("1") / Decimal("0.91")

    # Direct-preference row applicator is order-independent.
    direct_a: dict[tuple[str, str], dict[date, Decimal]] = {}
    direct_b: dict[tuple[str, str], dict[date, Decimal]] = {}
    _apply_direct_preference_map_rows([usd_eur, eur_usd], direct_a)
    _apply_direct_preference_map_rows([eur_usd, usd_eur], direct_b)
    assert direct_a[("USD", "EUR")][d] == direct_b[("USD", "EUR")][d] == Decimal("0.91")
    assert direct_a[("EUR", "USD")][d] == direct_b[("EUR", "USD")][d] == Decimal("1.20")


@pytest.mark.django_db
def test_legacy_load_fx_rate_maps_does_not_seed_exact_point_cache():
    d = date(2026, 6, 14)
    upsert_fx_rate(from_currency="USD", to_currency="EUR", row_date=d, rate=Decimal("0.77"))

    with fx_request_cache():
        maps = load_fx_rate_maps({("USD", "EUR")}, d, d)
        assert maps[("USD", "EUR")][d] == Decimal("0.77")
        with CaptureQueriesContext(connection) as captured:
            assert get_fx_rate_on_date("USD", "EUR", d) == Decimal("0.77")
        # Map load must not have seeded the exact cache; point lookup still queries.
        assert _fx_query_count(captured) >= 1


@pytest.mark.django_db
def test_direct_sparse_windows_skip_intervening_history():
    d1 = date(2026, 1, 10)
    mid = date(2026, 1, 20)
    d2 = date(2026, 2, 10)
    upsert_fx_rate(from_currency="USD", to_currency="EUR", row_date=d1, rate=Decimal("0.80"))
    upsert_fx_rate(from_currency="USD", to_currency="EUR", row_date=mid, rate=Decimal("0.85"))
    upsert_fx_rate(from_currency="USD", to_currency="EUR", row_date=d2, rate=Decimal("0.90"))

    windows = _merge_date_windows([d1, d2], max_fill_days=2)
    assert windows == [
        (d1 - timedelta(days=2), d1),
        (d2 - timedelta(days=2), d2),
    ]
    # Contiguous / overlapping windows merge.
    near = d1 + timedelta(days=3)
    merged = _merge_date_windows([d1, near], max_fill_days=2)
    assert len(merged) == 1
    assert merged[0] == (d1 - timedelta(days=2), near)

    fx_maps = load_fx_rate_maps_direct_for_dates(
        {("USD", "EUR")}, {d1, d2}, max_fill_days=2
    )
    by_date = fx_maps[("USD", "EUR")]
    assert d1 in by_date and d2 in by_date
    assert mid not in by_date


@pytest.mark.django_db
def test_request_cache_does_not_requery_present_or_missing_rates():
    d = date(2026, 6, 12)
    upsert_fx_rate(from_currency="USD", to_currency="EUR", row_date=d, rate=Decimal("0.9"))

    with fx_request_cache():
        with CaptureQueriesContext(connection) as first:
            assert convert_amount_with_fill(Decimal("10"), "USD", "EUR", d)[0] == Decimal(
                "9"
            )
            amount, status = convert_amount_with_fill(Decimal("10"), "GBP", "EUR", d)
            assert amount is None and status == "fx_unavailable"
        assert _fx_query_count(first) >= 1

        with CaptureQueriesContext(connection) as again:
            for _ in range(5):
                assert get_fx_rate_on_date("USD", "EUR", d) == Decimal("0.9")
                assert get_fx_rate_on_date("GBP", "EUR", d) is None
                convert_amount_with_fill(Decimal("10"), "USD", "EUR", d)
                convert_amount_with_fill(Decimal("10"), "GBP", "EUR", d)
        assert _fx_query_count(again) == 0


@pytest.mark.django_db
def test_load_fx_rate_maps_direct_for_dates_bounds_fill_window_not_future():
    d = date(2026, 6, 13)
    upsert_fx_rate(
        from_currency="USD",
        to_currency="EUR",
        row_date=d - timedelta(days=3),
        rate=Decimal("0.85"),
    )
    upsert_fx_rate(
        from_currency="USD",
        to_currency="EUR",
        row_date=d + timedelta(days=1),
        rate=Decimal("0.99"),
    )

    fx_maps = load_fx_rate_maps_direct_for_dates(
        {("USD", "EUR")}, {d}, max_fill_days=7
    )
    cv, status = convert_amount_with_fill_from_maps(
        Decimal("100"), "USD", "EUR", d, fx_maps
    )
    assert status == "filled"
    assert cv == Decimal("85")
    assert (d + timedelta(days=1)) not in fx_maps.get(("USD", "EUR"), {})


@pytest.mark.django_db
def test_summary_fx_queries_do_not_grow_with_same_pair_items(
    api_client, seeded, test_user, today_patch
):
    portfolio = _portfolio(test_user, base="USD")
    upsert_fx_rate(
        from_currency="USD", to_currency="EUR", row_date=FIXED_TODAY, rate=Decimal("0.90")
    )
    _price("AAA", FIXED_TODAY, "100", currency="USD")
    _price("BBB", FIXED_TODAY, "50", currency="USD")
    _buy(portfolio, symbol="AAA", qty="1", price="100")
    _buy(portfolio, symbol="BBB", qty="2", price="50")

    def _summary_fx_count():
        with CaptureQueriesContext(connection) as captured:
            response = api_client.get(
                "/api/v1/portfolio/summary",
                {
                    "portfolio_id": portfolio.id,
                    "include_timeseries": "false",
                    "display_currency": "EUR",
                },
            )
        assert response.status_code == 200, response.content
        return response.json(), _fx_query_count(captured)

    baseline, baseline_fx = _summary_fx_count()
    assert baseline["current_value"] == pytest.approx(180.0, rel=1e-6)
    assert baseline_fx >= 1

    for index in range(3, 8):
        sym = f"S{index}"
        _price(sym, FIXED_TODAY, "10", currency="USD")
        _buy(portfolio, symbol=sym, qty="1", price="10")

    grown, grown_fx = _summary_fx_count()
    assert grown["current_value"] == pytest.approx(225.0, rel=1e-6)
    assert grown_fx <= baseline_fx + 2


@pytest.mark.django_db
def test_summary_and_value_history_single_and_all_scope(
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
    upsert_fx_rate(
        from_currency="USD", to_currency="EUR", row_date=FIXED_TODAY, rate=Decimal("0.50")
    )
    _price("USDX", FIXED_TODAY, "200", currency="USD")
    _price("EURX", FIXED_TODAY, "40", currency="EUR")
    _buy(usd, symbol="USDX", qty="1", price="200", currency="USD")
    Transaction.objects.create(
        portfolio=eur,
        asset_symbol="EURX",
        date=FIXED_TODAY - timedelta(days=10),
        type=TransactionType.BUY,
        quantity=Decimal("1"),
        price_per_share=Decimal("40"),
        currency="EUR",
        fees=Decimal("0"),
    )

    single = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": usd.id,
            "include_timeseries": "false",
            "display_currency": "EUR",
        },
    ).json()
    assert single["current_value"] == pytest.approx(100.0, rel=1e-6)
    assert single["fx_status"] in {"ok", "filled"}

    all_summary = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_scope": "all",
            "include_timeseries": "false",
            "display_currency": "EUR",
        },
    ).json()
    assert all_summary["current_value"] == pytest.approx(140.0, rel=1e-6)

    single_scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[usd.id])
    current = compute_scope_current_value(
        scope=single_scope, display_currency="EUR", user=test_user
    )
    assert current.current_value == pytest.approx(100.0, rel=1e-6)

    single_perf = api_client.get(
        "/api/v1/portfolio/performance",
        {
            "portfolio_id": usd.id,
            "metric": "value",
            "range": "1Y",
            "display_currency": "EUR",
        },
    )
    assert single_perf.status_code == 200
    single_data = single_perf.json()
    single_points = single_data["points"] if isinstance(single_data, dict) else single_data
    assert single_points
    single_terminal = next(
        p for p in reversed(single_points) if p["date"] == FIXED_TODAY.isoformat()
    )
    assert single_terminal["value"] == pytest.approx(100.0, rel=1e-6)

    perf = api_client.get(
        "/api/v1/portfolio/performance",
        {
            "portfolio_scope": "all",
            "metric": "value",
            "range": "1Y",
            "display_currency": "EUR",
        },
    )
    assert perf.status_code == 200
    perf_data = perf.json()
    points = perf_data["points"] if isinstance(perf_data, dict) else perf_data
    assert points
    terminal = next(
        p for p in reversed(points) if p["date"] == FIXED_TODAY.isoformat()
    )
    assert terminal["value"] == pytest.approx(140.0, rel=1e-6)


@pytest.mark.django_db
def test_missing_fx_not_treated_as_zero_on_summary(
    api_client, seeded, test_user, today_patch
):
    portfolio = _portfolio(test_user, base="USD")
    _price("MISS", FIXED_TODAY, "100", currency="USD")
    _buy(portfolio, symbol="MISS", qty="1", price="100")
    payload = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": portfolio.id,
            "include_timeseries": "false",
            "display_currency": "EUR",
        },
    ).json()
    assert payload["current_value"] != 0
    assert payload["current_value"] == pytest.approx(100.0, rel=1e-6)
    assert payload["fx_status"] == "fx_unavailable"


@pytest.mark.django_db
def test_build_portfolio_summary_reuses_fx_request_cache(
    seeded, test_user, today_patch
):
    portfolio = _portfolio(test_user, base="USD")
    upsert_fx_rate(
        from_currency="USD", to_currency="EUR", row_date=FIXED_TODAY, rate=Decimal("0.80")
    )
    _price("CACHE", FIXED_TODAY, "50", currency="USD")
    _buy(portfolio, symbol="CACHE", qty="2", price="50")
    scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio.id])

    with CaptureQueriesContext(connection) as captured:
        result = build_portfolio_summary(
            scope=scope,
            include_timeseries=False,
            display_currency="EUR",
            user=test_user,
        )
    assert result.current_value == pytest.approx(80.0, rel=1e-6)
    exact_date_lookups = sum(
        1
        for q in captured
        if "fx_rates" in q["sql"].lower()
        and "limit" in q["sql"].lower()
        and ">=" not in q["sql"].lower()
    )
    assert exact_date_lookups <= 2
