"""#149 — Metric Sheet must not re-read pending redemptions per MF holding."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from tests.conftest import cached_mf_nav
from tests.test_mutual_fund_unit_guard_api import _enable_cash, _post
from tests.test_pending_mf_redemption_api import action, opened

pytestmark = pytest.mark.django_db

SCHEME_A = "120503"
SCHEME_B = "120504"
NAME_A = "Test Direct Growth Fund"
NAME_B = "Test Direct Growth Fund B"


def _redemption_query_count(captured) -> int:
    return sum(
        1
        for q in captured
        if "pending_mutual_fund_redemptions" in q["sql"].lower()
    )


def _inr_portfolio(user, *, name: str = "INR Portfolio", default: bool = False) -> Portfolio:
    if default:
        portfolio = ensure_default_portfolio(user)
        portfolio.base_currency = "INR"
        portfolio.save(update_fields=["base_currency", "updated_at"])
        return _enable_cash(portfolio)
    return _enable_cash(
        Portfolio.objects.create(
            user=user,
            name=name,
            base_currency="INR",
            cash_aware_enabled=True,
            is_active=True,
        )
    )


def _buy_holding(
    api_client,
    *,
    portfolio_id: int,
    scheme: str,
    name: str,
    folio: str,
    units: str = "10",
    investment_date: str = "2026-03-01",
    nav_date: str = "2026-03-01",
):
    cached_mf_nav(scheme, nav_date, "10")
    cached_mf_nav(scheme, "2026-03-20", "10")
    response = _post(
        api_client,
        portfolio_id=portfolio_id,
        scheme_code=scheme,
        scheme_name=name,
        folio_number=folio,
        units_allotted=units,
        paid_value=str(Decimal(units) * 10),
        market_value=str(Decimal(units) * 10),
        nav="10",
        nav_date=nav_date,
        investment_date=investment_date,
    )
    assert response.status_code == 201, response.json()
    return response.json()


def _metric_sheet(api_client, **params):
    query = {"display_currency": "INR", "range": "ALL", **params}
    with CaptureQueriesContext(connection) as captured:
        response = api_client.get("/api/v1/analytics/performance-metrics", query)
    assert response.status_code == 200, response.content
    return response.json(), _redemption_query_count(captured)


def test_metric_sheet_pending_redemption_queries_do_not_grow_with_holdings(
    api_client, legacy_seeded, test_user, monkeypatch,
):
    """Growing MF holdings must not add a pending-redemption SELECT pair each."""
    monkeypatch.setattr("portfolios.dates.current_date", lambda: date(2026, 3, 20))
    portfolio = _inr_portfolio(test_user, default=True)
    _buy_holding(
        api_client, portfolio_id=portfolio.id, scheme=SCHEME_A, name=NAME_A, folio="F-1"
    )
    _buy_holding(
        api_client, portfolio_id=portfolio.id, scheme=SCHEME_B, name=NAME_B, folio="F-2"
    )
    opened(
        api_client,
        portfolio,
        scheme_code=SCHEME_A,
        scheme_name=NAME_A,
        folio_number="F-1",
        units="2",
        statement_net_receivable="20",
        client_request_id="redeem-a",
    )

    baseline, baseline_queries = _metric_sheet(api_client, portfolio_id=portfolio.id)
    assert baseline["pending_valuation_status"] == "partial"
    assert baseline["metrics"]["return"]["xirr"] is None
    assert baseline_queries >= 1

    for index in range(3, 7):
        _buy_holding(
            api_client,
            portfolio_id=portfolio.id,
            scheme=SCHEME_A,
            name=NAME_A,
            folio=f"F-{index}",
            units="5",
        )

    grown, grown_queries = _metric_sheet(api_client, portfolio_id=portfolio.id)
    assert grown["pending_valuation_status"] == baseline["pending_valuation_status"]
    assert grown["metrics"]["return"]["xirr"] is None
    # Four extra holdings must not introduce 2×4 redemption SELECTs (open + orders).
    assert grown_queries <= baseline_queries + 1


def test_metric_sheet_preserves_folio_isolation_across_portfolios(
    api_client, legacy_seeded, test_user, monkeypatch,
):
    monkeypatch.setattr("portfolios.dates.current_date", lambda: date(2026, 3, 20))
    first = _inr_portfolio(test_user, default=True)
    second = _inr_portfolio(test_user, name="Other INR")
    shared_folio = "SHARED-FOLIO"
    _buy_holding(
        api_client,
        portfolio_id=first.id,
        scheme=SCHEME_A,
        name=NAME_A,
        folio=shared_folio,
        units="10",
    )
    _buy_holding(
        api_client,
        portfolio_id=second.id,
        scheme=SCHEME_A,
        name=NAME_A,
        folio=shared_folio,
        units="10",
    )
    opened(
        api_client,
        first,
        scheme_code=SCHEME_A,
        scheme_name=NAME_A,
        folio_number=shared_folio,
        units="4",
        client_request_id="redeem-first",
    )

    single, _ = _metric_sheet(api_client, portfolio_id=first.id)
    other, _ = _metric_sheet(api_client, portfolio_id=second.id)
    combined, combined_queries = _metric_sheet(api_client, portfolio_scope="all")


    assert single["pending_valuation_status"] == "partial"
    assert single["metrics"]["return"]["xirr"] is None
    # Second portfolio has no open redemption → returns remain available.
    assert other.get("pending_valuation_status") in (None, "ok", "supported")
    assert other["metrics"]["return"]["xirr"] is not None or "Insufficient" in " ".join(
        other.get("warnings") or []
    )
    # Combined scope includes the open redemption from first.
    assert combined["pending_valuation_status"] == "partial"
    assert combined["metrics"]["return"]["xirr"] is None
    # Bulk open+orders once; independent RedemptionValuations may run per
    # cash/XIRR/report seam — still not a per-holding SELECT pair.
    assert combined_queries <= 12


def test_metric_sheet_monday_estimate_thursday_receipt_delta_retained(
    api_client, legacy_seeded, test_user, monkeypatch,
):
    """20 units × INR10 estimate → INR195 receipt once; prior days keep estimate.

    Metric Sheet panels keep dated pending qualifiers; summary/performance retain
    the estimate-vs-cash split covered elsewhere.
    """
    monday = date(2026, 3, 16)
    thursday = date(2026, 3, 19)
    as_of = date(2026, 3, 20)
    monkeypatch.setattr("portfolios.dates.current_date", lambda: as_of)

    portfolio = _inr_portfolio(test_user, default=True)
    _buy_holding(
        api_client,
        portfolio_id=portfolio.id,
        scheme=SCHEME_A,
        name=NAME_A,
        folio="F-MON",
        units="30",
        investment_date="2026-03-01",
        nav_date="2026-03-01",
    )
    cached_mf_nav(SCHEME_A, monday.isoformat(), "10")
    redemption = opened(
        api_client,
        portfolio,
        scheme_code=SCHEME_A,
        scheme_name=NAME_A,
        folio_number="F-MON",
        units="20",
        execution_date=monday.isoformat(),
        statement_net_receivable=None,
        client_request_id="redeem-monday-20",
    )

    before, before_queries = _metric_sheet(api_client, portfolio_id=portfolio.id)
    assert before["pending_valuation_status"] == "partial"
    assert before["metrics"]["return"]["xirr"] is None
    assert before["metrics"]["return"]["twror"] is None
    points_before = {
        p["date"]: p for p in before["performance_panels"]["points"]
    }
    monday_pt = points_before[monday.isoformat()]
    assert monday_pt.get("pending_valuation_status") in ("estimated", "partial")
    assert monday_pt.get("estimated") is True
    assert before_queries <= 6

    preview = action(
        api_client,
        redemption,
        "receipt-preview",
        dict(receipt_amount="195", receipt_date=thursday.isoformat()),
    )
    assert preview.status_code == 200, preview.json()
    received = action(
        api_client,
        redemption,
        "receipt",
        dict(
            receipt_amount="195",
            receipt_date=thursday.isoformat(),
            revision=preview.json()["revision"],
            client_request_id="receive-195",
        ),
    )
    assert received.status_code == 201, received.json()

    after, after_queries = _metric_sheet(api_client, portfolio_id=portfolio.id)
    points_after = {p["date"]: p for p in after["performance_panels"]["points"]}
    # Monday still shows estimated pending proceeds; Thursday books cash (receipt).
    assert points_after[monday.isoformat()].get("estimated") is True
    thursday_pt = points_after[thursday.isoformat()]
    # After receipt on Thursday, that day's pending qualifier should clear.
    assert thursday_pt.get("pending_valuation_status") in (None, "supported", "ok")
    assert after_queries <= before_queries + 1

    # Summary retains Monday estimate / Thursday cash delta (parity with #148).
    summary = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": portfolio.id,
            "display_currency": "INR",
            "include_timeseries": "true",
        },
    )
    assert summary.status_code == 200, summary.json()
    body = summary.json()
    monday_summary = next(v for v in body["timeseries"] if v["date"] == monday.isoformat())
    thursday_summary = next(
        v for v in body["timeseries"] if v["date"] == thursday.isoformat()
    )
    assert thursday_summary["portfolio_value"] == monday_summary["portfolio_value"] - 5
