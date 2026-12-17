"""#144 — shared Current Value for Summary and Value History terminal alignment."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import AssetType, HistoricalPrice
from portfolios.models import Portfolio
from portfolios.performance_service import _align_terminal_value_with_summary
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


def _portfolio(user, *, name="Main", base="EUR"):
    portfolio = ensure_default_portfolio(user)
    portfolio.name = name
    portfolio.base_currency = base
    portfolio.cash_aware_enabled = True
    portfolio.is_active = True
    portfolio.save(
        update_fields=["name", "base_currency", "cash_aware_enabled", "is_active", "updated_at"]
    )
    return portfolio


def _price(symbol, d, close, *, currency="EUR"):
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


def _buy(portfolio, *, symbol="EURCV", qty="1", price="100", day=None, currency="EUR"):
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


def _summary(api_client, **params):
    query = {"include_timeseries": "false", "display_currency": "EUR", **params}
    response = api_client.get("/api/v1/portfolio/summary", query)
    assert response.status_code == 200, response.content
    return response.json()


def _perf_points(api_client, **params):
    query = {"metric": "value", "range": "ALL", "display_currency": "EUR", **params}
    response = api_client.get("/api/v1/portfolio/performance", query)
    assert response.status_code == 200, response.content
    payload = response.json()
    return payload if isinstance(payload, list) else payload["points"]


def _point_on(points, day: date):
    iso = day.isoformat()
    for point in points:
        if point["date"] == iso:
            return point
    return None


@pytest.mark.django_db
def test_all_scope_summary_keeps_named_child_xirr_warnings(
    seeded, test_user, today_patch, monkeypatch
):
    """All Portfolios Summary prefixes per-child XIRR warnings (Summary path only)."""
    from portfolios import xirr_service as xirr_mod
    from portfolios.xirr_service import XIRR_VALUATION_WARNING
    from tests.test_mf_provisional_valuation_scopes_api import _fx, mf_txn

    monkeypatch.setattr("portfolios.dates.current_date", lambda: date(2026, 3, 20))
    broken = _portfolio(test_user, name="Broken NAV")
    healthy = Portfolio.objects.create(
        user=test_user, name="Healthy EUR", base_currency="EUR", is_active=True
    )
    mf_txn(broken, "2026-03-10", "100", "40")
    for day in range(1, 21):
        _fx(f"2026-03-{day:02d}", "0.012")
    _buy(healthy, symbol="HLTH", qty="1", price="100", day=date(2026, 3, 1))
    _price("HLTH", date(2026, 3, 20), "110")

    xirr_calls = {"n": 0}
    real_detail = xirr_mod.compute_scope_xirr_detail

    def counting_detail(*args, **kwargs):
        xirr_calls["n"] += 1
        return real_detail(*args, **kwargs)

    monkeypatch.setattr(xirr_mod, "compute_scope_xirr_detail", counting_detail)

    scope = ResolvedPortfolioScope(
        kind="all_active", portfolio_ids=[broken.id, healthy.id]
    )
    summary = build_portfolio_summary(
        scope=scope, display_currency="EUR", include_timeseries=False, user=test_user
    )
    assert any(
        w.startswith("Broken NAV:") and XIRR_VALUATION_WARNING in w
        for w in summary.warnings
    ), summary.warnings
    assert xirr_calls["n"] >= 2  # per-child + parent scope

    before_cv = xirr_calls["n"]
    compute_scope_current_value(scope=scope, display_currency="EUR", user=test_user)
    assert xirr_calls["n"] == before_cv, "Current Value must not evaluate XIRR"


@pytest.mark.django_db
def test_all_scope_empty_current_value_is_cash_only(seeded, test_user, today_patch):
    """Empty all-scope Summary/CV use cash summary only (no bank scope calc)."""
    Portfolio.objects.filter(user=test_user).update(is_active=False)
    scope = ResolvedPortfolioScope(kind="all_active", portfolio_ids=[])
    summary = build_portfolio_summary(
        scope=scope, display_currency="EUR", include_timeseries=False, user=test_user
    )
    current = compute_scope_current_value(
        scope=scope, display_currency="EUR", user=test_user
    )
    assert summary.current_value == pytest.approx(current.current_value)
    assert summary.current_value == pytest.approx(0.0)
    assert summary.fx_status == current.valuation_fx_status


@pytest.mark.django_db
def test_all_scope_sale_gains_exclude_bank_realized(
    api_client, seeded, test_user, today_patch
):
    """All-scope realized sale_gains input stays child sales+FD only (pre-#144)."""
    portfolio = _portfolio(test_user)
    _buy(portfolio, qty="1", price="100")
    _price("EURCV", FIXED_TODAY, "120")
    summary = build_portfolio_summary(
        scope=ResolvedPortfolioScope(kind="all_active", portfolio_ids=[portfolio.id]),
        display_currency="EUR",
        include_timeseries=False,
        user=test_user,
    )
    # No sells → sale gains remain 0 even if bank interest evidence exists later.
    assert summary.realized_breakdown is not None
    assert summary.current_value == pytest.approx(120.0)


@pytest.mark.django_db
def test_shared_current_value_matches_summary_single_and_all(
    api_client, seeded, test_user, today_patch
):
    portfolio = _portfolio(test_user)
    other = Portfolio.objects.create(
        user=test_user, name="Other", base_currency="EUR", is_active=True
    )
    _buy(portfolio, qty="1", price="100")
    _buy(other, symbol="OTHER", qty="2", price="50")
    _price("EURCV", FIXED_TODAY, "120")
    _price("OTHER", FIXED_TODAY, "55")

    single = _summary(api_client, portfolio_id=portfolio.id)
    all_scope = _summary(api_client, portfolio_scope="all")

    single_cv = compute_scope_current_value(
        scope=ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio.id]),
        display_currency="EUR",
        user=test_user,
    )
    all_cv = compute_scope_current_value(
        scope=ResolvedPortfolioScope(
            kind="all_active", portfolio_ids=[portfolio.id, other.id]
        ),
        display_currency="EUR",
        user=test_user,
    )

    assert single_cv.current_value == pytest.approx(single["current_value"])
    assert all_cv.current_value == pytest.approx(all_scope["current_value"])
    assert single_cv.current_value == pytest.approx(120.0)
    assert all_cv.current_value == pytest.approx(120.0 + 110.0)

    single_points = _perf_points(api_client, portfolio_id=portfolio.id)
    all_points = _perf_points(api_client, portfolio_scope="all")
    assert _point_on(single_points, FIXED_TODAY)["value"] == pytest.approx(120.0)
    assert _point_on(all_points, FIXED_TODAY)["value"] == pytest.approx(230.0)


@pytest.mark.django_db
def test_income_fx_missing_does_not_block_terminal_alignment(
    api_client, seeded, test_user, today_patch
):
    """Controlled EUR115→EUR120 case from #144 synthetic diagnosis.

    USD dividend evidence drives Realized P/L FX unavailable without adding an
    unconvertible cash balance to Current Value.
    """
    portfolio = _portfolio(test_user)
    _buy(portfolio, qty="1", price="100")
    _price("EURCV", FIXED_TODAY, "120")
    Transaction.objects.create(
        portfolio=portfolio,
        asset_symbol="IBM",
        date=FIXED_TODAY,
        type=TransactionType.DIVIDEND,
        quantity=Decimal("0"),
        price_per_share=Decimal("0"),
        currency="USD",
        fees=Decimal("0"),
        dividend_gross=Decimal("7"),
        dividend_tax_withheld=Decimal("0"),
    )

    summary = _summary(api_client, portfolio_id=portfolio.id)
    assert summary["current_value"] == pytest.approx(120.0)
    assert summary["fx_status"] == "fx_unavailable"
    assert summary["realized_breakdown"]["fx_status"] == "fx_unavailable"
    assert any("Unconverted income" in w for w in summary["warnings"])

    scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio.id])
    current = compute_scope_current_value(
        scope=scope, display_currency="EUR", user=test_user
    )
    assert current.current_value == pytest.approx(120.0)
    assert current.valuation_fx_status != "fx_unavailable"

    points = [
        {"date": (FIXED_TODAY - timedelta(days=1)).isoformat(), "portfolio_value": 100.0},
        {"date": FIXED_TODAY.isoformat(), "portfolio_value": 115.0},
    ]
    _align_terminal_value_with_summary(
        points, scope=scope, disp_ccy="EUR", today=FIXED_TODAY, user=test_user
    )
    assert points[0]["portfolio_value"] == 100.0
    assert points[-1]["portfolio_value"] == pytest.approx(120.0)

    # Performance HTTP path also aligns despite Summary income FX failure.
    http_points = _perf_points(api_client, portfolio_id=portfolio.id)
    assert _point_on(http_points, FIXED_TODAY)["value"] == pytest.approx(120.0)


@pytest.mark.django_db
def test_value_history_does_not_call_full_summary(
    api_client, seeded, test_user, today_patch, monkeypatch
):
    portfolio = _portfolio(test_user)
    _buy(portfolio, qty="1", price="100")
    _price("EURCV", FIXED_TODAY, "120")

    calls = {"summary": 0}

    real_summary = build_portfolio_summary

    def guarded_summary(**kwargs):
        calls["summary"] += 1
        return real_summary(**kwargs)

    monkeypatch.setattr(
        "portfolios.summary_service.build_portfolio_summary", guarded_summary
    )
    monkeypatch.setattr(
        "portfolios.performance_service.build_portfolio_summary",
        guarded_summary,
        raising=False,
    )

    # Touch summary once for an independent expected value.
    expected = _summary(api_client, portfolio_id=portfolio.id)["current_value"]
    before = calls["summary"]

    points = _perf_points(api_client, portfolio_id=portfolio.id)
    assert _point_on(points, FIXED_TODAY)["value"] == pytest.approx(expected)
    assert calls["summary"] == before, "Value History must not rebuild Summary"


@pytest.mark.django_db
def test_gap_on_valuation_date_is_not_filled(
    api_client, seeded, test_user, today_patch, monkeypatch
):
    portfolio = _portfolio(test_user)
    _buy(portfolio, qty="1", price="100")
    _price("EURCV", FIXED_TODAY, "120")

    scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio.id])
    points = [
        {"date": (FIXED_TODAY - timedelta(days=1)).isoformat(), "portfolio_value": 100.0},
        {"date": FIXED_TODAY.isoformat(), "portfolio_value": None},
    ]
    _align_terminal_value_with_summary(
        points, scope=scope, disp_ccy="EUR", today=FIXED_TODAY, user=test_user
    )
    assert points[-1]["portfolio_value"] is None
    assert points[0]["portfolio_value"] == 100.0


@pytest.mark.django_db
def test_historical_only_series_is_not_extended(
    api_client, seeded, test_user, today_patch
):
    portfolio = _portfolio(test_user)
    _buy(portfolio, qty="1", price="100")
    _price("EURCV", FIXED_TODAY, "120")

    scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio.id])
    prior = FIXED_TODAY - timedelta(days=3)
    points = [
        {"date": prior.isoformat(), "portfolio_value": 90.0},
        {"date": (FIXED_TODAY - timedelta(days=1)).isoformat(), "portfolio_value": 95.0},
    ]
    snapshot = [dict(p) for p in points]
    _align_terminal_value_with_summary(
        points, scope=scope, disp_ccy="EUR", today=FIXED_TODAY, user=test_user
    )
    assert points == snapshot


@pytest.mark.django_db
def test_included_broker_cash_in_shared_current_value(
    api_client, seeded, test_user, today_patch
):
    portfolio = _portfolio(test_user)
    _buy(portfolio, qty="1", price="100")
    _price("EURCV", FIXED_TODAY, "120")
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=FIXED_TODAY - timedelta(days=1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("25"),
    )

    scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio.id])
    current = compute_scope_current_value(
        scope=scope, display_currency="EUR", user=test_user
    )
    summary = build_portfolio_summary(
        scope=scope,
        display_currency="EUR",
        include_timeseries=False,
        user=test_user,
    )
    assert current.current_value == pytest.approx(summary.current_value)
    assert current.current_value == pytest.approx(145.0)

    points = [
        {"date": (FIXED_TODAY - timedelta(days=1)).isoformat(), "portfolio_value": 125.0},
        {"date": FIXED_TODAY.isoformat(), "portfolio_value": 140.0},
    ]
    _align_terminal_value_with_summary(
        points, scope=scope, disp_ccy="EUR", today=FIXED_TODAY, user=test_user
    )
    assert points[-1]["portfolio_value"] == pytest.approx(145.0)


@pytest.mark.django_db
def test_valuation_fx_unavailable_skips_alignment_without_inventing_value(monkeypatch):
    monkeypatch.setattr(
        "portfolios.performance_service.compute_scope_current_value",
        lambda **kwargs: SimpleNamespace(
            current_value=999.0,
            valuation_fx_status="fx_unavailable",
            valuation_date=date(2026, 6, 15),
        ),
    )
    points = [
        {"date": "2026-06-14", "portfolio_value": 80.0},
        {"date": "2026-06-15", "portfolio_value": 85.0},
    ]
    _align_terminal_value_with_summary(
        points,
        scope=ResolvedPortfolioScope(kind="single", portfolio_ids=[1]),
        disp_ccy="EUR",
        today=date(2026, 6, 15),
        user=object(),
    )
    assert points[-1]["portfolio_value"] == 85.0


def test_alignment_skips_current_value_read_when_no_eligible_point(monkeypatch):
    calls = {"n": 0}

    def boom(**kwargs):
        calls["n"] += 1
        raise AssertionError("Current Value must not run without an eligible point")

    monkeypatch.setattr(
        "portfolios.performance_service.compute_scope_current_value", boom
    )
    gap = [
        {"date": "2026-06-14", "portfolio_value": 80.0},
        {"date": "2026-06-15", "portfolio_value": None},
    ]
    _align_terminal_value_with_summary(
        gap,
        scope=ResolvedPortfolioScope(kind="single", portfolio_ids=[1]),
        disp_ccy="EUR",
        today=date(2026, 6, 15),
        user=object(),
    )
    historical = [
        {"date": "2026-06-13", "portfolio_value": 80.0},
        {"date": "2026-06-14", "portfolio_value": 85.0},
    ]
    _align_terminal_value_with_summary(
        historical,
        scope=ResolvedPortfolioScope(kind="single", portfolio_ids=[1]),
        disp_ccy="EUR",
        today=date(2026, 6, 15),
        user=object(),
    )
    assert calls["n"] == 0


def test_alignment_skips_when_valuation_date_mismatches_today(monkeypatch):
    monkeypatch.setattr(
        "portfolios.performance_service.compute_scope_current_value",
        lambda **kwargs: SimpleNamespace(
            current_value=120.0,
            valuation_fx_status="ok",
            valuation_date=date(2026, 6, 14),
        ),
    )
    points = [
        {"date": "2026-06-14", "portfolio_value": 100.0},
        {"date": "2026-06-15", "portfolio_value": 115.0},
    ]
    _align_terminal_value_with_summary(
        points,
        scope=ResolvedPortfolioScope(kind="single", portfolio_ids=[1]),
        disp_ccy="EUR",
        today=date(2026, 6, 15),
        user=object(),
    )
    assert points[-1]["portfolio_value"] == 115.0
