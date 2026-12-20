"""#155 — 1Y Portfolio Metric Sheet batches overlapping price/NAV/FX windows.

Complementary edge coverage lives in existing suites:
- ``test_analytics_performance_metrics_api.py`` — portfolio Metric Sheet fractions and XIRR
- ``test_analytics_asset_metrics_api.py`` — asset Metric Sheet (must stay unbatched)
- ``test_mf_nav_performance_contract.py`` — fund NAV-only returns
- ``test_analytics_split_metrics_api.py`` — split-adjusted price warnings
- ``test_analytics_mf_nav_freshness.py`` — missing/stale NAV warnings
- ``test_metric_sheet_cash_inputs_154.py`` — cash/bank request reuse
- ``test_value_history_range_start_batch_147.py`` — range/bootstrap eligibility
- ``test_latest_price_nav_batch_146.py`` — latest vs as-of cache separation
- ``test_fx_batch_summary_145.py`` — FX request-cache and lookback
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from fx.models import FXRate
from market_data.models import AssetType, HistoricalPrice
from fx.lookup import load_fx_rate_maps
from portfolios.metric_sheet_cash_inputs import MetricSheetCashInputs
from portfolios.metric_sheet_market_inputs import (
    MetricSheetMarketInputs,
    _merge_overlapping,
    active_metric_sheet_market_inputs,
    covered_fx_rate_maps,
)
from portfolios.models import Portfolio
from portfolios.scope import ResolvedPortfolioScope
from portfolios.seed import ensure_default_portfolio
from tests.conftest import historical_mf_transaction
from transactions.models import Transaction

pytestmark = pytest.mark.django_db

TODAY = date(2026, 3, 15)
OLD_DATE = date(2024, 6, 1)
RECENT_DATE = date(2026, 1, 15)
ONE_YEAR_START = TODAY - timedelta(days=365)
LOOKBACK_OPEN = ONE_YEAR_START - timedelta(days=3)
BOOTSTRAP_OLD = ONE_YEAR_START - timedelta(days=20)
SCHEME_A = "120503"
SCHEME_B = "120716"


def _price(
    symbol: str,
    day: date,
    close: str,
    *,
    currency: str = "EUR",
    asset_type=AssetType.STOCK,
) -> None:
    HistoricalPrice.objects.update_or_create(
        asset_symbol=symbol,
        date=day,
        defaults={
            "close_price": Decimal(close),
            "currency": currency,
            "source": "test",
            "asset_type": asset_type,
        },
    )


def _seed_stock_history(symbol: str = "AAPL", *, currency: str = "EUR") -> None:
    for day, close in (
        (OLD_DATE, "90"),
        (BOOTSTRAP_OLD, "95"),
        (LOOKBACK_OPEN, "100"),
        (ONE_YEAR_START, "105"),
        (RECENT_DATE, "110"),
        (TODAY, "120"),
    ):
        _price(symbol, day, close, currency=currency)


def _nav(scheme: str, day: date, close: str) -> None:
    _price(scheme, day, close, currency="INR", asset_type=AssetType.MUTUAL_FUND)


def _fx(frm: str, to: str, day: date, rate: str) -> None:
    FXRate.objects.update_or_create(
        from_currency=frm,
        to_currency=to,
        date=day,
        defaults={"rate": Decimal(rate), "source": "test"},
    )


def _portfolio(user, *, name: str, default: bool = False, base: str = "EUR") -> Portfolio:
    if default:
        portfolio = ensure_default_portfolio(user)
        portfolio.name = name
        portfolio.base_currency = base
        portfolio.cash_aware_enabled = True
        portfolio.is_active = True
        portfolio.save(
            update_fields=[
                "name",
                "base_currency",
                "cash_aware_enabled",
                "is_active",
                "updated_at",
            ]
        )
        return portfolio
    return Portfolio.objects.create(
        user=user,
        name=name,
        base_currency=base,
        cash_aware_enabled=True,
        is_active=True,
    )


def _buy(
    portfolio: Portfolio,
    *,
    day: date,
    symbol: str = "AAPL",
    currency: str = "EUR",
) -> None:
    Transaction.objects.create(
        portfolio=portfolio,
        date=day,
        type="BUY",
        asset_symbol=symbol,
        quantity=Decimal("1"),
        price_per_share=Decimal("100"),
        currency=currency,
        fees=Decimal("0"),
    )


def _deposit(portfolio: Portfolio, *, day: date, amount: str, currency: str = "EUR") -> None:
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=day,
        currency=currency,
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal(amount),
    )


def _mf_buy(portfolio: Portfolio, *, scheme: str, folio: str, day: date) -> None:
    historical_mf_transaction(
        portfolio,
        {
            "asset_type": "MUTUAL_FUND",
            "scheme_code": scheme,
            "scheme_name": f"Fund {scheme}",
            "folio_number": folio,
            "type": "BUY",
            "investment_date": day.isoformat(),
            "nav_date": day.isoformat(),
            "nav": "100",
            "units_allotted": "10",
            "paid_value": "1000",
            "market_value": "1000",
            "fund_house": "Test AMC",
            "portfolio_id": portfolio.id,
        },
    )


def _selects(captured, table: str) -> list[str]:
    needle = f'from "{table}"'
    out = []
    for query in captured:
        sql = query["sql"].lower()
        if not sql.lstrip().startswith("select"):
            continue
        if needle in sql:
            out.append(query["sql"])
    return out


def _is_range_sql(sql: str) -> bool:
    lowered = sql.lower()
    return "date" in lowered and (">=" in sql or "between" in lowered)


def _is_asof_sql(sql: str) -> bool:
    return "<=" in sql and ">=" not in sql


def _market_counts(captured) -> dict[str, int]:
    prices = _selects(captured, "historical_prices")
    fx_rows = _selects(captured, "fx_rates")
    return {
        "historical_prices": len(prices),
        "price_range": sum(1 for sql in prices if _is_range_sql(sql)),
        "price_asof": sum(1 for sql in prices if _is_asof_sql(sql)),
        "fx_rates": len(fx_rows),
        "fx_range": sum(1 for sql in fx_rows if _is_range_sql(sql)),
    }


def _metric_sheet(api_client, **params):
    query = {"display_currency": "EUR", "range": "1Y", **params}
    with CaptureQueriesContext(connection) as captured:
        response = api_client.get("/api/v1/analytics/performance-metrics", query)
    assert response.status_code == 200, response.content
    return response.json(), captured, _market_counts(captured)


def _child(
    user,
    *,
    name: str,
    default: bool = False,
    symbol: str = "AAPL",
    scheme: str | None = None,
    usd: bool = False,
) -> Portfolio:
    portfolio = _portfolio(user, name=name, default=default)
    _deposit(portfolio, day=OLD_DATE, amount="1000")
    _buy(portfolio, day=OLD_DATE, symbol=symbol, currency="USD" if usd else "EUR")
    if scheme:
        _mf_buy(portfolio, scheme=scheme, folio=f"F-{name}", day=OLD_DATE)
    return portfolio


@pytest.fixture
def today_patch(monkeypatch):
    monkeypatch.setattr("portfolios.dates.current_date", lambda: TODAY)
    return TODAY


def test_metric_sheet_1y_market_queries_do_not_grow_with_shared_child_windows(
    api_client, seeded, test_user, today_patch,
):
    """Shared overlapping 1Y windows must not re-read the same price/NAV/FX rows."""
    _seed_stock_history("AAPL")
    for day, close in (
        (OLD_DATE, "100"),
        (LOOKBACK_OPEN, "101"),
        (ONE_YEAR_START, "102"),
        (RECENT_DATE, "103"),
        (TODAY, "104"),
    ):
        _nav(SCHEME_A, day, close)
    _fx("INR", "EUR", LOOKBACK_OPEN, "0.011")
    _fx("INR", "EUR", TODAY, "0.012")

    _child(test_user, name="Child A", default=True, scheme=SCHEME_A)
    _child(test_user, name="Child B", scheme=SCHEME_A)

    baseline_body, _, baseline = _metric_sheet(api_client, portfolio_scope="all")
    assert baseline_body["range"]["code"] == "1Y"
    assert baseline_body["metrics"]["return"]["xirr_scope"] == "full_scope"

    _child(test_user, name="Child C", scheme=SCHEME_A)
    _child(test_user, name="Child D", scheme=SCHEME_A)

    grown_body, _, grown = _metric_sheet(api_client, portfolio_scope="all")
    assert grown_body["range"]["code"] == "1Y"
    assert grown["historical_prices"] <= baseline["historical_prices"] + 2, (
        baseline,
        grown,
    )
    assert grown["fx_rates"] <= baseline["fx_rates"] + 2, (baseline, grown)
    assert grown["price_range"] <= baseline["price_range"] + 1, (baseline, grown)


def test_metric_sheet_1y_single_scope_reuses_equivalent_market_reads(
    api_client, seeded, test_user, today_patch,
):
    _seed_stock_history("AAPL")
    _nav(SCHEME_A, LOOKBACK_OPEN, "100")
    _nav(SCHEME_A, TODAY, "110")
    _fx("INR", "EUR", LOOKBACK_OPEN, "0.011")
    _fx("INR", "EUR", TODAY, "0.012")
    portfolio = _child(test_user, name="Solo", default=True, scheme=SCHEME_A)

    body, captured, counts = _metric_sheet(api_client, portfolio_id=portfolio.id)
    assert body["metrics"]["return"]["xirr_scope"] == "full_scope"
    # Series range + bootstrap/as-of + XIRR latest stay distinct; coverage
    # warnings must not re-query the already loaded 1Y window per symbol.
    assert counts["price_range"] <= 4, counts
    assert counts["historical_prices"] <= 10, counts
    assert _selects(captured, "historical_prices"), counts


def test_one_and_all_scope_parity_for_shared_holdings(
    api_client, seeded, test_user, today_patch,
):
    _seed_stock_history("AAPL")
    first = _child(test_user, name="Only", default=True)
    single, _, _ = _metric_sheet(api_client, portfolio_id=first.id)
    combined, _, _ = _metric_sheet(api_client, portfolio_scope="all")
    assert combined["metrics"]["return"]["cumulative_return"] == pytest.approx(
        single["metrics"]["return"]["cumulative_return"]
    )
    assert combined["warnings"] == single["warnings"]
    last_single = single["performance_panels"]["points"][-1]["portfolio_value"]
    last_all = combined["performance_panels"]["points"][-1]["portfolio_value"]
    assert last_all == pytest.approx(last_single)


def test_overlapping_windows_filter_incompatible_dates_instruments_and_pairs(
    api_client, seeded, test_user, today_patch,
):
    _seed_stock_history("AAPL")
    _seed_stock_history("MSFT", currency="USD")
    _fx("USD", "EUR", LOOKBACK_OPEN, "0.90")
    _fx("USD", "EUR", TODAY, "0.92")
    euro = _child(test_user, name="Euro", default=True, symbol="AAPL")
    dollar = _child(test_user, name="Dollar", symbol="MSFT", usd=True)

    euro_body, _, _ = _metric_sheet(api_client, portfolio_id=euro.id)
    dollar_body, _, _ = _metric_sheet(
        api_client, portfolio_id=dollar.id, display_currency="EUR"
    )
    all_body, _, _ = _metric_sheet(api_client, portfolio_scope="all")

    euro_last = euro_body["performance_panels"]["points"][-1]["portfolio_value"]
    dollar_last = dollar_body["performance_panels"]["points"][-1]["portfolio_value"]
    all_last = all_body["performance_panels"]["points"][-1]["portfolio_value"]
    assert euro_last is not None and dollar_last is not None and all_last is not None
    assert all_last == pytest.approx(euro_last + dollar_last, rel=1e-6)

    one_year, _, one_year_counts = _metric_sheet(
        api_client, portfolio_id=euro.id, range="1Y"
    )
    all_range, all_captured, _ = _metric_sheet(
        api_client, portfolio_id=euro.id, range="ALL"
    )
    assert one_year["range"]["start"] != all_range["range"]["start"]
    all_price_sql = " ".join(_selects(all_captured, "historical_prices")).lower()
    assert OLD_DATE.isoformat() in all_price_sql or all_range["range"]["start"] <= OLD_DATE.isoformat()
    # A later 1Y request must not reuse the ALL-range payload.
    one_year_again, _, _ = _metric_sheet(api_client, portfolio_id=euro.id, range="1Y")
    assert one_year_again["range"] == one_year["range"]
    assert one_year_counts["price_range"] >= 1


def test_window_opening_uses_bootstrap_and_lookback_not_unrelated_history(
    api_client, seeded, test_user, today_patch,
):
    _price("AAPL", BOOTSTRAP_OLD, "80")
    _price("AAPL", LOOKBACK_OPEN, "100")
    _price("AAPL", TODAY, "120")
    portfolio = _child(test_user, name="Open", default=True)
    body, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id)
    points = body["performance_panels"]["points"]
    opening = next(p for p in points if p["date"] >= ONE_YEAR_START.isoformat())
    assert opening["portfolio_value"] is not None
    # Opening observation is leftover cash 900 plus the lookback close of 100.
    # The older bootstrap close of 80 must not replace that in-window observation.
    assert opening["portfolio_value"] == pytest.approx(1100.0)

    HistoricalPrice.objects.filter(asset_symbol="AAPL", date=LOOKBACK_OPEN).delete()
    bootstrap_only, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id)
    boot_open = next(
        p
        for p in bootstrap_only["performance_panels"]["points"]
        if p["date"] >= ONE_YEAR_START.isoformat()
    )
    assert boot_open["portfolio_value"] == pytest.approx(1080.0)


def test_missing_price_nav_fx_and_permitted_lookback(
    api_client, seeded, test_user, today_patch,
):
    portfolio = _portfolio(test_user, name="Gaps", default=True)
    _deposit(portfolio, day=OLD_DATE, amount="1000")
    _buy(portfolio, day=OLD_DATE, symbol="NOPX")
    missing_price, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id)
    assert any("Cached prices are missing" in w for w in missing_price["warnings"])

    _seed_stock_history("USD1", currency="USD")
    usd = _portfolio(test_user, name="Usd", base="USD")
    _buy(usd, day=OLD_DATE, symbol="USD1", currency="USD")
    missing_fx, _, _ = _metric_sheet(
        api_client, portfolio_id=usd.id, display_currency="EUR"
    )
    assert missing_fx["performance_panels"]["points"][-1]["portfolio_value"] is None or any(
        "FX" in w or "fx" in w.lower() for w in missing_fx["warnings"]
    )

    _fx("USD", "EUR", TODAY - timedelta(days=3), "0.91")
    lookback, _, _ = _metric_sheet(
        api_client, portfolio_id=usd.id, display_currency="EUR"
    )
    assert lookback["performance_panels"]["points"][-1]["portfolio_value"] is not None

    mf = _portfolio(test_user, name="Fund")
    _deposit(mf, day=OLD_DATE, amount="1000")
    _mf_buy(mf, scheme=SCHEME_B, folio="F-MISS", day=OLD_DATE)
    missing_nav, _, _ = _metric_sheet(
        api_client, portfolio_id=mf.id, display_currency="INR"
    )
    assert any("No cached NAV" in w or "NAV" in w for w in missing_nav["warnings"])

    _nav(SCHEME_B, TODAY, "110")
    # Stock-typed row for the same scheme must not count as accepted MF NAV.
    HistoricalPrice.objects.filter(
        asset_symbol=SCHEME_B, asset_type=AssetType.MUTUAL_FUND
    ).update(asset_type=AssetType.STOCK)
    wrong_type, _, _ = _metric_sheet(
        api_client, portfolio_id=mf.id, display_currency="INR"
    )
    assert any("No cached NAV" in w or "NAV" in w for w in wrong_type["warnings"])


def test_xirr_inception_inputs_stay_distinct_from_1y_history(
    api_client, seeded, test_user, today_patch,
):
    _seed_stock_history("AAPL")
    portfolio = _child(test_user, name="Xirr", default=True)
    one_year, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id, range="1Y")
    all_range, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id, range="ALL")
    assert one_year["metrics"]["return"]["xirr"] == pytest.approx(
        all_range["metrics"]["return"]["xirr"]
    )
    assert one_year["metrics"]["return"]["xirr_scope"] == "full_scope"
    assert one_year["range"]["start"] > all_range["range"]["start"]


def test_metric_sheet_market_inputs_are_request_isolated(
    api_client, seeded, test_user, today_patch,
):
    _seed_stock_history("AAPL")
    portfolio = _child(test_user, name="Iso", default=True)
    first, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id)
    first_last = first["performance_panels"]["points"][-1]["portfolio_value"]
    _price("AAPL", TODAY, "200")
    second, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id)
    second_last = second["performance_panels"]["points"][-1]["portfolio_value"]
    assert first_last is not None and second_last is not None
    assert second_last != pytest.approx(first_last)

    other = APIClient()
    from django.contrib.auth import get_user_model

    stranger = get_user_model().objects.create_user(
        username="stranger155", password="x", email="s155@example.com"
    )
    other.force_authenticate(user=stranger)
    other_portfolio = _portfolio(stranger, name="Other", default=True)
    _deposit(other_portfolio, day=OLD_DATE, amount="500")
    _buy(other_portfolio, day=OLD_DATE, symbol="AAPL")
    stranger_body, _, _ = _metric_sheet(other, portfolio_id=other_portfolio.id)
    owned_again, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id)
    assert owned_again["performance_panels"]["points"][-1]["portfolio_value"] == pytest.approx(
        second_last
    )
    assert stranger_body["subject"]["portfolio_id"] == other_portfolio.id


def test_empty_market_coverage_is_reused_without_inventing_values(
    api_client, seeded, test_user, today_patch,
):
    first = _child(test_user, name="Empty A", default=True, symbol="NONE1")
    _child(test_user, name="Empty B", symbol="NONE1")
    body, _, counts = _metric_sheet(api_client, portfolio_scope="all")
    assert any("Cached prices are missing" in w for w in body["warnings"])
    assert counts["historical_prices"] >= 1
    single, _, _ = _metric_sheet(api_client, portfolio_id=first.id)
    assert any("Cached prices are missing" in w for w in single["warnings"])


def test_disjoint_instrument_windows_batch_without_cross_product(
    api_client, seeded, test_user, today_patch,
):
    """Compatible 1Y bounds batch distinct symbols; disjoint dates stay separate."""
    _seed_stock_history("AAPL")
    _seed_stock_history("MSFT")
    _child(test_user, name="Apple", default=True, symbol="AAPL")
    _child(test_user, name="Micro", symbol="MSFT")
    baseline_body, _, baseline = _metric_sheet(api_client, portfolio_scope="all")
    assert baseline_body["performance_panels"]["points"][-1]["portfolio_value"] is not None

    _seed_stock_history("IBM")
    _seed_stock_history("ORCL")
    _child(test_user, name="Ibm", symbol="IBM")
    _child(test_user, name="Oracle", symbol="ORCL")
    grown_body, _, grown = _metric_sheet(api_client, portfolio_scope="all")
    assert grown_body["performance_panels"]["points"][-1]["portfolio_value"] is not None
    assert grown["price_range"] <= baseline["price_range"] + 1, (baseline, grown)

    assert _merge_overlapping(
        [(date(2024, 1, 1), date(2024, 1, 10)), (date(2024, 2, 1), date(2024, 2, 10))]
    ) == [
        (date(2024, 1, 1), date(2024, 1, 10)),
        (date(2024, 2, 1), date(2024, 2, 10)),
    ]
    assert _merge_overlapping(
        [(date(2025, 3, 8), date(2026, 3, 15)), (date(2025, 3, 15), date(2026, 3, 15))]
    ) == [(date(2025, 3, 8), date(2026, 3, 15))]


def test_stale_nav_warning_order_is_preserved(
    api_client, seeded, test_user, today_patch,
):
    stale_day = TODAY - timedelta(days=10)
    _nav(SCHEME_A, OLD_DATE, "100")
    _nav(SCHEME_A, stale_day, "101")
    _fx("INR", "EUR", stale_day, "0.011")
    portfolio = _child(test_user, name="Stale", default=True, scheme=SCHEME_A)
    body, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id)
    stale = [w for w in body["warnings"] if "stale" in w.lower() or "older than 5 days" in w]
    assert stale
    missing_idx = next(
        (i for i, w in enumerate(body["warnings"]) if "Cached prices are missing" in w),
        None,
    )
    stale_idx = body["warnings"].index(stale[0])
    if missing_idx is not None:
        assert missing_idx < stale_idx


def _usd_child_with_history(test_user):
    _seed_stock_history("USD1", currency="USD")
    return _child(test_user, name="UsdFx", default=True, symbol="USD1", usd=True)


def _prepare_market_store(test_user, portfolio):
    scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio.id])
    cash_inputs = MetricSheetCashInputs.load(scope, test_user)
    return MetricSheetMarketInputs.prepare(
        cash_inputs=cash_inputs,
        emit_start=ONE_YEAR_START,
        today=TODAY,
        display_currency="EUR",
    )


def test_dual_direction_fx_window_falls_back_and_matches_original_order(
    seeded, test_user, today_patch,
):
    """Ambiguous same-date dual FX directions must not use batched row order."""
    portfolio = _usd_child_with_history(test_user)
    _fx("USD", "EUR", LOOKBACK_OPEN, "0.90")
    _fx("EUR", "USD", LOOKBACK_OPEN, "1.20")
    _fx("USD", "EUR", TODAY, "0.92")
    _fx("EUR", "USD", TODAY, "1.18")

    original = load_fx_rate_maps({("USD", "EUR")}, LOOKBACK_OPEN, TODAY)
    original_rows = list(
        FXRate.objects.filter(date__gte=LOOKBACK_OPEN, date__lte=TODAY)
    )
    store = _prepare_market_store(test_user, portfolio)
    assert store.fx_maps
    for coverage in store.fx_maps:
        # Force a different observation order than the original single-window read
        # even when SQLite happens to return the same default order.
        coverage.rows = list(reversed(original_rows))

    with store.activate():
        covered, maps = covered_fx_rate_maps(
            {("USD", "EUR")}, LOOKBACK_OPEN, TODAY
        )
        assert covered is False
        assert maps == {}
        fallback = load_fx_rate_maps({("USD", "EUR")}, LOOKBACK_OPEN, TODAY)

    assert fallback == original
    assert fallback[("USD", "EUR")][TODAY] in {
        Decimal("0.92"),
        Decimal("1") / Decimal("1.18"),
    }


def test_single_direction_fx_window_stays_batched(
    seeded, test_user, today_patch,
):
    portfolio = _usd_child_with_history(test_user)
    _fx("USD", "EUR", LOOKBACK_OPEN, "0.90")
    _fx("USD", "EUR", TODAY, "0.92")

    original = load_fx_rate_maps({("USD", "EUR")}, LOOKBACK_OPEN, TODAY)
    store = _prepare_market_store(test_user, portfolio)
    assert store.fx_maps
    for coverage in store.fx_maps:
        coverage.rows = list(reversed(list(coverage.rows)))

    with store.activate():
        covered, maps = covered_fx_rate_maps(
            {("USD", "EUR")}, LOOKBACK_OPEN, TODAY
        )
        assert covered is True
        reused = load_fx_rate_maps({("USD", "EUR")}, LOOKBACK_OPEN, TODAY)

    assert maps[("USD", "EUR")][TODAY] == Decimal("0.92")
    assert reused == original == maps


def test_metric_sheet_1y_dual_direction_fx_matches_unbatched_read(
    api_client, seeded, test_user, today_patch, monkeypatch,
):
    portfolio = _usd_child_with_history(test_user)
    _fx("USD", "EUR", LOOKBACK_OPEN, "0.90")
    _fx("EUR", "USD", LOOKBACK_OPEN, "1.20")
    _fx("USD", "EUR", TODAY, "0.92")
    _fx("EUR", "USD", TODAY, "1.18")

    coverage_hits: list[tuple[date, date, bool]] = []
    real_covered = covered_fx_rate_maps
    real_prepare = MetricSheetMarketInputs.prepare
    original_rows = list(
        FXRate.objects.filter(date__gte=LOOKBACK_OPEN, date__lte=TODAY)
    )

    def _spy(pairs, start, end):
        covered, maps = real_covered(pairs, start, end)
        coverage_hits.append((start, end, covered))
        return covered, maps

    def _prepare(cls, **kwargs):
        store = real_prepare(**kwargs)
        for coverage in store.fx_maps:
            coverage.rows = list(reversed(original_rows))
        return store

    monkeypatch.setattr(
        "portfolios.metric_sheet_market_inputs.covered_fx_rate_maps", _spy
    )
    monkeypatch.setattr(MetricSheetMarketInputs, "prepare", classmethod(_prepare))

    batched_body, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id)
    series_hits = [
        covered
        for start, end, covered in coverage_hits
        if start <= LOOKBACK_OPEN and end >= TODAY
    ]
    assert series_hits
    assert all(covered is False for covered in series_hits)

    monkeypatch.setattr(
        MetricSheetMarketInputs,
        "prepare",
        classmethod(
            lambda cls, **kwargs: cls()
        ),
    )
    unbatched_body, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id)
    assert batched_body["performance_panels"]["points"][-1]["portfolio_value"] == pytest.approx(
        unbatched_body["performance_panels"]["points"][-1]["portfolio_value"]
    )
    assert batched_body["metrics"]["return"]["cumulative_return"] == pytest.approx(
        unbatched_body["metrics"]["return"]["cumulative_return"]
    )


def test_market_batching_is_limited_to_1y(
    api_client, seeded, test_user, today_patch, monkeypatch,
):
    _seed_stock_history("AAPL")
    portfolio = _child(test_user, name="Range", default=True)
    prepared: list[str] = []
    active_during: list[bool] = []
    real_prepare = MetricSheetMarketInputs.prepare

    def _prepare(cls, **kwargs):
        prepared.append("prepare")
        return real_prepare(**kwargs)

    monkeypatch.setattr(MetricSheetMarketInputs, "prepare", classmethod(_prepare))

    real_build = None
    from analytics import services as analytics_services

    real_build = analytics_services.build_return_value_timeseries

    def _timeseries(**kwargs):
        active_during.append(active_metric_sheet_market_inputs() is not None)
        return real_build(**kwargs)

    monkeypatch.setattr(
        analytics_services, "build_return_value_timeseries", _timeseries
    )

    all_body, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id, range="ALL")
    assert all_body["range"]["code"] == "ALL"
    three_year, _, _ = _metric_sheet(
        api_client, portfolio_id=portfolio.id, range="3Y"
    )
    assert three_year["range"]["code"] == "3Y"
    assert prepared == []
    assert active_during == [False, False]

    one_year, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id, range="1Y")
    assert one_year["range"]["code"] == "1Y"
    assert prepared == ["prepare"]
    assert active_during == [False, False, True]
    assert one_year["metrics"]["return"]["xirr_scope"] == "full_scope"
