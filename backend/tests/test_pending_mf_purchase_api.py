"""Paid-only pending mutual-fund purchases (#108)."""

from datetime import date
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import Asset, AssetType, MutualFundProfile
from portfolios.seed import ensure_default_portfolio
from tests.conftest import cached_mf_nav
from tests.test_cash_aware_transactions_api import _deposit, _enable_cash_aware, _mf_payload
from transactions.models import PendingMutualFundPurchase, Transaction

URL = "/api/v1/transactions/pending-purchases"
SUMMARY = "/api/v1/portfolio/summary"
HOLDINGS = "/api/v1/portfolio/holdings"
REVIEW = "/api/v1/transactions/review"
CONTRIBUTIONS = "/api/v1/portfolio/net-contributions"


def _scheme(code="120504", name="Pending Fund"):
    asset, _ = Asset.objects.get_or_create(
        asset_type=AssetType.MUTUAL_FUND,
        symbol=code,
        defaults={"display_name": name, "currency": "INR", "is_active": True},
    )
    MutualFundProfile.objects.get_or_create(
        asset=asset,
        defaults={"scheme_code": code, "scheme_name": name},
    )
    return code, name


def _payload(portfolio, **overrides):
    code, name = _scheme()
    body = {
        "portfolio_id": portfolio.id,
        "scheme_code": code,
        "scheme_name": name,
        "folio_number": "007",
        "investment_date": "2026-03-01",
        "nav_date": "2026-03-10",
        "paid_value": "1000.00",
        "currency": "INR",
        "client_request_id": "pending-1",
    }
    body.update(overrides)
    return body


def _summary(api_client, portfolio, **params):
    query = {"portfolio_id": portfolio.id, "display_currency": "INR"}
    query.update(params)
    return api_client.get(SUMMARY, query)


def _point(summary, day):
    return next(point for point in summary["timeseries"] if point["date"] == day)


@pytest.mark.django_db
def test_pending_purchase_debits_cash_once_and_stays_unsellable(
    api_client, cash_aware_portfolio, test_user
):
    portfolio = _enable_cash_aware(cash_aware_portfolio)
    _deposit(portfolio, day="2026-01-01", amount="5000", currency="INR")
    created = api_client.post(URL, _payload(portfolio), format="json")
    assert created.status_code == 201, created.json()
    body = created.json()
    assert body["folio_number"] == "007"
    assert body["nav"] is None
    assert body["units_allotted"] is None
    assert body["estimated"] is True
    assert body["replayed"] is False
    assert Transaction.objects.count() == 0
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_PURCHASE).count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.CASH_DEPOSIT).count() == 1

    replay = api_client.post(URL, _payload(portfolio), format="json")
    assert replay.status_code == 200, replay.json()
    assert replay.json()["id"] == body["id"]
    assert replay.json()["replayed"] is True
    assert PendingMutualFundPurchase.objects.count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_PURCHASE).count() == 1

    summary = _summary(api_client, portfolio).json()
    assert summary["current_value"] == pytest.approx(5000)
    assert summary["total_invested"] == pytest.approx(0)
    assert summary["xirr"] is None or summary["xirr"] > -0.05
    assert _point(summary, "2026-02-28")["portfolio_value"] == pytest.approx(5000)
    assert _point(summary, "2026-03-01")["portfolio_value"] == pytest.approx(5000)
    assert _point(summary, "2026-03-10")["portfolio_value"] == pytest.approx(5000)
    pending_bucket = next(
        bucket for bucket in summary["allocation_buckets"]["buckets"] if bucket["label"] == "Pending"
    )
    assert pending_bucket["value"] == pytest.approx(1000)
    assert pending_bucket["estimated"] is True

    holdings = api_client.get(HOLDINGS, {"portfolio_id": portfolio.id, "display_currency": "INR"})
    assert holdings.status_code == 200
    assert all(item.get("asset_symbol") != "120504" for item in holdings.json().get("holdings", []))

    cached_mf_nav("120504", "2026-03-15", "10")
    sale = api_client.post(
        "/api/v1/transactions",
        {
            "asset_type": "MUTUAL_FUND",
            "portfolio_id": portfolio.id,
            "scheme_code": "120504",
            "scheme_name": "Pending Fund",
            "folio_number": "007",
            "type": "SELL",
            "investment_date": "2026-03-15",
            "nav_date": "2026-03-15",
            "nav": "10",
            "units_allotted": "1",
            "paid_value": "10",
            "market_value": "10",
            "fees": "0",
            "currency": "INR",
        },
        format="json",
    )
    assert sale.status_code == 400, sale.json()
    assert sale.json()["code"] == "insufficient_units"

    review = api_client.get(REVIEW, {"portfolio_id": portfolio.id})
    assert review.status_code == 200
    assert review.json()["count"] == 1
    item = review.json()["transactions"][0]
    assert item["transaction_id"] is None
    assert item["pending_purchase_id"] == body["id"]
    assert [reason["code"] for reason in item["reasons"]] == [
        "pending_units_missing",
        "pending_nav_missing",
    ]
    assert item["transaction"] is None

    contributions = api_client.get(
        CONTRIBUTIONS, {"portfolio_id": portfolio.id, "display_currency": "INR"}
    )
    assert contributions.status_code == 200
    assert contributions.json()["net_contributions"] == pytest.approx(5000)
    assert contributions.json()["gross_withdrawals"] == pytest.approx(0)


@pytest.mark.django_db
def test_pending_purchase_rejects_price_units_stale_cash_and_shortfall(
    api_client, cash_aware_portfolio, other_user
):
    portfolio = _enable_cash_aware(cash_aware_portfolio)
    _deposit(portfolio, day="2026-01-01", amount="1000", currency="INR")

    with_nav = api_client.post(URL, _payload(portfolio, nav="10"), format="json")
    assert with_nav.status_code == 400
    with_units = api_client.post(
        URL, _payload(portfolio, client_request_id="units", units_allotted="1"), format="json"
    )
    assert with_units.status_code == 400
    wrong_name = api_client.post(
        URL, _payload(portfolio, client_request_id="name", scheme_name="Other"), format="json"
    )
    assert wrong_name.status_code == 400
    foreign = api_client.post(
        URL, _payload(portfolio, client_request_id="usd", currency="USD"), format="json"
    )
    assert foreign.status_code == 400
    assert PendingMutualFundPurchase.objects.count() == 0

    stale = api_client.post(
        URL, _payload(portfolio, observed_cash_balance="1.00"), format="json"
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_cash"
    assert PendingMutualFundPurchase.objects.count() == 0

    short = api_client.post(
        URL,
        _payload(portfolio, client_request_id="short", paid_value="1000.01"),
        format="json",
    )
    assert short.status_code == 409, short.json()
    assert PendingMutualFundPurchase.objects.count() == 0
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_PURCHASE).exists()

    stranger = APIClient()
    stranger.force_authenticate(user=other_user)
    hidden = stranger.post(URL, _payload(portfolio, client_request_id="hidden"), format="json")
    assert hidden.status_code == 404


@pytest.mark.django_db
def test_legacy_pending_purchase_does_not_invent_cash_or_wealth(
    api_client, legacy_seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    assert portfolio.cash_aware_enabled is False
    created = api_client.post(URL, _payload(portfolio, client_request_id="legacy"), format="json")
    assert created.status_code == 201, created.json()
    assert created.json()["folio_number"] == "007"
    assert CashLedgerEntry.objects.count() == 0
    summary = _summary(api_client, portfolio).json()
    assert summary["current_value"] in (0, 0.0, None)
    assert summary["total_invested"] == pytest.approx(0)
    assert not any(
        bucket["label"] == "Pending" for bucket in summary["allocation_buckets"]["buckets"]
    )
    review = api_client.get(REVIEW, {"portfolio_id": portfolio.id})
    assert review.json()["count"] == 1


@pytest.mark.django_db
def test_explicit_pending_does_not_double_count_a_delayed_completed_buy(
    api_client, cash_aware_portfolio
):
    portfolio = _enable_cash_aware(cash_aware_portfolio)
    _deposit(portfolio, day="2026-01-01", amount="15000", currency="INR")
    cached_mf_nav("120503", "2026-03-10", "50")
    completed = api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            portfolio_id=portfolio.id,
            investment_date="2026-03-01",
            nav_date="2026-03-10",
            nav="50",
            units_allotted="100",
            paid_value="5000.00",
            market_value="5000.00",
            fees="0",
        ),
        format="json",
    )
    assert completed.status_code == 201, completed.json()
    pending = api_client.post(
        URL,
        _payload(portfolio, paid_value="10000.00", client_request_id="beside"),
        format="json",
    )
    assert pending.status_code == 201, pending.json()

    summary = _summary(api_client, portfolio).json()
    assert _point(summary, "2026-03-05")["portfolio_value"] == pytest.approx(15000)
    assert _point(summary, "2026-03-10")["portfolio_value"] == pytest.approx(15000)
    assert summary["current_value"] == pytest.approx(15000)
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_PURCHASE).count() == 1


@pytest.mark.django_db
def test_missing_fx_leaves_pending_value_unavailable(api_client, cash_aware_portfolio):
    portfolio = _enable_cash_aware(cash_aware_portfolio)
    _deposit(portfolio, day="2026-01-01", amount="5000", currency="INR")
    created = api_client.post(URL, _payload(portfolio), format="json")
    assert created.status_code == 201, created.json()
    summary = _summary(api_client, portfolio, display_currency="EUR")
    assert summary.status_code == 200, summary.json()
    body = summary.json()
    assert body["current_value"] is None
    assert body["fx_status"] == "fx_unavailable"
    assert body["xirr"] is None
    pending_bucket = next(
        bucket for bucket in body["allocation_buckets"]["buckets"] if bucket["label"] == "Pending"
    )
    assert pending_bucket["value"] is None
    assert pending_bucket["fx_status"] == "fx_unavailable"
