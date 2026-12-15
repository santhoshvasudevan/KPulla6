"""#133 — summary must not re-read pending redemptions per MF holding."""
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
from tests.test_pending_mf_redemption_api import opened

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
):
    cached_mf_nav(scheme, "2026-03-01", "10")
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
        nav_date="2026-03-01",
        investment_date="2026-03-01",
    )
    assert response.status_code == 201, response.json()
    return response.json()


def _summary(api_client, **params):
    query = {"include_timeseries": "false", "display_currency": "INR", **params}
    with CaptureQueriesContext(connection) as captured:
        response = api_client.get("/api/v1/portfolio/summary", query)
    assert response.status_code == 200, response.content
    return response.json(), _redemption_query_count(captured)


def test_summary_pending_redemption_queries_do_not_grow_with_holdings(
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

    baseline, baseline_queries = _summary(api_client, portfolio_id=portfolio.id)
    assert baseline["pending_valuation"]["items"]
    # cash-aware buys debit cash; remaining 8 + full 10 units at NAV 10 + receivable 20
    assert baseline["current_value"] == 100000.0
    assert baseline["total_invested"] == 180.0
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

    grown, grown_queries = _summary(api_client, portfolio_id=portfolio.id)
    assert grown["current_value"] == baseline["current_value"]
    assert grown["total_invested"] == baseline["total_invested"] + 200.0
    assert grown["pending_valuation"]["value"] == baseline["pending_valuation"]["value"]
    # Four extra holdings must not introduce 2×4 redemption SELECTs (open + orders).
    assert grown_queries <= baseline_queries + 1


def test_summary_preserves_folio_isolation_across_portfolios(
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

    single, _ = _summary(api_client, portfolio_id=first.id)
    other, _ = _summary(api_client, portfolio_id=second.id)
    combined, combined_queries = _summary(api_client, portfolio_scope="all")

    # cash-aware: deposit 100000 − buy 100 + remaining 60 + receivable 44
    assert single["current_value"] == 100004.0
    assert other["current_value"] == 100000.0
    assert combined["current_value"] == single["current_value"] + other["current_value"]
    assert len(single["pending_valuation"]["items"]) == 1
    assert not (other.get("pending_valuation") or {}).get("items")
    pending_items = (combined.get("pending_valuation") or {}).get("items") or []
    assert len(pending_items) == 1
    assert pending_items[0]["portfolio_id"] == first.id
    # Bounded reporters (bulk inputs + receivable summaries), not per-holding pairs.
    assert combined_queries <= 12
