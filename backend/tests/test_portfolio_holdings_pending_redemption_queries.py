"""#148 — holdings must not re-read pending redemptions per MF holding."""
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


def _holdings(api_client, **params):
    query = {"display_currency": "INR", **params}
    with CaptureQueriesContext(connection) as captured:
        response = api_client.get("/api/v1/portfolio/holdings", query)
    assert response.status_code == 200, response.content
    return response.json(), _redemption_query_count(captured)


def _mf_rows(payload):
    return [h for h in payload["holdings"] if h.get("asset_type") == "MUTUAL_FUND"]


def test_holdings_pending_redemption_queries_do_not_grow_with_holdings(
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

    baseline, baseline_queries = _holdings(api_client, portfolio_id=portfolio.id)
    rows = {row["folio_number"]: row for row in _mf_rows(baseline)}
    assert rows["F-1"]["quantity"] == 8.0
    assert rows["F-2"]["quantity"] == 10.0
    assert any(
        "Executed redemption units are out of this holding" in w
        for w in rows["F-1"]["warnings"]
    )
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

    grown, grown_queries = _holdings(api_client, portfolio_id=portfolio.id)
    grown_rows = {row["folio_number"]: row for row in _mf_rows(grown)}
    assert grown_rows["F-1"]["quantity"] == 8.0
    assert grown_rows["F-2"]["quantity"] == 10.0
    assert len(_mf_rows(grown)) == len(_mf_rows(baseline)) + 4
    # Four extra holdings must not introduce 2×4 redemption SELECTs (open + orders).
    assert grown_queries <= baseline_queries + 1


def test_holdings_preserves_folio_isolation_across_portfolios(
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

    single, _ = _holdings(api_client, portfolio_id=first.id)
    other, _ = _holdings(api_client, portfolio_id=second.id)
    combined, combined_queries = _holdings(api_client, portfolio_scope="all")

    single_row = _mf_rows(single)[0]
    other_row = _mf_rows(other)[0]
    assert single_row["quantity"] == 6.0
    assert other_row["quantity"] == 10.0
    assert first.name in single_row["portfolio_names"]
    assert second.name not in single_row["portfolio_names"]

    combined_row = next(
        row for row in _mf_rows(combined) if row["folio_number"] == shared_folio
    )
    # Same scheme+folio across portfolios aggregates remaining units only.
    assert combined_row["quantity"] == 16.0
    assert first.name in combined_row["portfolio_names"]
    assert second.name in combined_row["portfolio_names"]
    # Bulk open+orders only — not a per-holding SELECT pair.
    assert combined_queries <= 4


def test_monday_estimate_thursday_receipt_delta_retained_on_valuation_endpoints(
    api_client, legacy_seeded, test_user, monkeypatch,
):
    """20 units × INR10 estimate → INR195 receipt once; prior days keep estimate.

    Holdings removes units/warns; summary/performance retain estimate vs cash split
    (complements statement/unavailable cases in test_pending_redemption_reporting_api).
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

    holdings_before, _ = _holdings(api_client, portfolio_id=portfolio.id)
    mf = next(row for row in _mf_rows(holdings_before) if row["folio_number"] == "F-MON")
    assert mf["quantity"] == 10.0
    assert any("Executed redemption" in w for w in mf["warnings"])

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
    pending = body["pending_valuation"]
    assert pending["value"] == 200
    assert pending["status"] == "estimated"
    assert pending["items"][0]["basis"] == "cached_nav_estimate"
    assert pending["items"][0]["estimated"] is True
    buckets = {item["label"]: item["value"] for item in body["allocation_buckets"]["buckets"]}
    assert buckets["Pending"] == 200
    assert buckets["Cash / Bank Cash"] == 99700
    monday_point = next(v for v in body["timeseries"] if v["date"] == monday.isoformat())
    assert monday_point["portfolio_value"] == body["current_value"]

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

    after = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": portfolio.id,
            "display_currency": "INR",
            "include_timeseries": "true",
        },
    ).json()
    assert not any(b["label"] == "Pending" for b in after["allocation_buckets"]["buckets"])
    # Prior Monday retains the estimated pending contribution; Thursday books cash 195 (delta 5).
    monday_after = next(v for v in after["timeseries"] if v["date"] == monday.isoformat())
    thursday_after = next(v for v in after["timeseries"] if v["date"] == thursday.isoformat())
    assert monday_after["portfolio_value"] == monday_point["portfolio_value"]
    assert thursday_after["portfolio_value"] == monday_point["portfolio_value"] - 5

    holdings_after, _ = _holdings(api_client, portfolio_id=portfolio.id)
    mf_after = next(row for row in _mf_rows(holdings_after) if row["folio_number"] == "F-MON")
    # Receipt alone does not restore units; verified sale does. Units stay reduced.
    assert mf_after["quantity"] == 10.0
