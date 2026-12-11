"""Confirm a pending mutual-fund purchase without posting cash again (#109)."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import MutualFundNavFetchState
from tests.conftest import cached_mf_nav
from tests.test_cash_aware_transactions_api import _deposit, _enable_cash_aware
from tests.test_pending_mf_purchase_api import URL as PENDING, _payload
from transactions.models import PendingMutualFundPurchase, Transaction

SUMMARY = "/api/v1/portfolio/summary"
REVIEW = "/api/v1/transactions/review"
CONTRIBUTIONS = "/api/v1/portfolio/net-contributions"


def _preview(purchase_id):
    return f"/api/v1/transactions/pending-purchases/{purchase_id}/completion-preview"


def _complete(purchase_id):
    return f"/api/v1/transactions/pending-purchases/{purchase_id}/complete"


def _point(summary, day):
    return next(point for point in summary["timeseries"] if point["date"] == day)


def _open(api_client, portfolio, **overrides):
    created = api_client.post(PENDING, _payload(portfolio, **overrides), format="json")
    assert created.status_code == 201, created.json()
    return created.json()


@pytest.mark.django_db
def test_cached_nav_does_not_complete_or_invent_units(api_client, cash_aware_portfolio):
    portfolio = _enable_cash_aware(cash_aware_portfolio)
    _deposit(portfolio, day="2026-01-01", amount="5000", currency="INR")
    pending = _open(api_client, portfolio)
    cached_mf_nav("120504", "2026-03-10", "40")

    assert Transaction.objects.count() == 0
    preview = api_client.post(_preview(pending["id"]), {"nav_date": "2026-03-10"}, format="json")
    assert preview.status_code == 200, preview.json()
    body = preview.json()
    assert body["nav"] is not None
    assert body["units_allotted"] is None
    assert body["market_value"] is None
    assert body["writes"] is False
    assert body["paid_value"] == pending["paid_value"]
    assert Transaction.objects.count() == 0
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_PURCHASE).count() == 1


@pytest.mark.django_db
def test_confirmation_reuses_cash_and_replaces_pending_value(api_client, cash_aware_portfolio):
    portfolio = _enable_cash_aware(cash_aware_portfolio)
    _deposit(portfolio, day="2026-01-01", amount="5000", currency="INR")
    pending = _open(api_client, portfolio, paid_value="1000.00")
    cash_id = CashLedgerEntry.objects.get(entry_type=CashEntryType.PENDING_MF_PURCHASE).id
    cached_mf_nav("120504", "2026-03-10", "40")

    preview = api_client.post(
        _preview(pending["id"]),
        {"nav_date": "2026-03-10", "units_allotted": "25", "paid_value": "1"},
        format="json",
    )
    assert preview.status_code == 200, preview.json()
    assert preview.json()["paid_value"].startswith("1000")
    assert preview.json()["market_value"].startswith("1000")
    assert preview.json()["ready"] is True

    confirmed = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "25",
            "paid_value": "1",
            "revision": preview.json()["revision"],
            "client_request_id": "complete-1",
        },
        format="json",
    )
    assert confirmed.status_code == 201, confirmed.json()
    body = confirmed.json()
    assert body["transaction_id"]
    assert body["cash_entry_id"] == cash_id
    assert body["investment_date"] == "2026-03-01"
    assert body["paid_value"].startswith("1000")
    assert body["replayed"] is False
    assert Transaction.objects.count() == 1
    entry = CashLedgerEntry.objects.get(pk=cash_id)
    assert entry.entry_type == CashEntryType.BUY_SETTLEMENT
    assert entry.amount == Decimal("-1000.0000")
    assert entry.date.isoformat() == "2026-03-01"
    assert entry.linked_transaction_id == body["transaction_id"]
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).count() == 1
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_PURCHASE).exists()

    replay = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "25",
            "client_request_id": "complete-1",
        },
        format="json",
    )
    assert replay.status_code == 200, replay.json()
    assert replay.json()["transaction_id"] == body["transaction_id"]
    assert replay.json()["replayed"] is True
    assert Transaction.objects.count() == 1

    summary = api_client.get(
        SUMMARY, {"portfolio_id": portfolio.id, "display_currency": "INR"}
    ).json()
    assert summary["current_value"] == pytest.approx(5000)
    assert _point(summary, "2026-03-05")["portfolio_value"] == pytest.approx(5000)
    assert _point(summary, "2026-03-10")["portfolio_value"] == pytest.approx(5000)
    assert not any(
        bucket["label"] == "Pending" for bucket in summary["allocation_buckets"]["buckets"]
    )
    review = api_client.get(REVIEW, {"portfolio_id": portfolio.id})
    assert review.json()["count"] == 0
    contributions = api_client.get(
        CONTRIBUTIONS, {"portfolio_id": portfolio.id, "display_currency": "INR"}
    )
    assert contributions.json()["net_contributions"] == pytest.approx(5000)

    removed = api_client.delete(f"/api/v1/transactions/{body['transaction_id']}")
    assert removed.status_code == 400, removed.json()
    assert CashLedgerEntry.objects.filter(pk=cash_id).exists()
    assert Transaction.objects.count() == 1


@pytest.mark.django_db
def test_same_day_completion_does_not_count_pending_and_units(api_client, cash_aware_portfolio):
    portfolio = _enable_cash_aware(cash_aware_portfolio)
    _deposit(portfolio, day="2026-01-01", amount="5000", currency="INR")
    pending = _open(api_client, portfolio, investment_date="2026-03-01", nav_date="2026-03-01")
    cached_mf_nav("120504", "2026-03-01", "40")
    preview = api_client.post(
        _preview(pending["id"]),
        {"units_allotted": "25"},
        format="json",
    )
    confirmed = api_client.post(
        _complete(pending["id"]),
        {
            "units_allotted": "25",
            "revision": preview.json()["revision"],
            "client_request_id": "same-day",
        },
        format="json",
    )
    assert confirmed.status_code == 201, confirmed.json()
    summary = api_client.get(
        SUMMARY, {"portfolio_id": portfolio.id, "display_currency": "INR"}
    ).json()
    assert _point(summary, "2026-03-01")["portfolio_value"] == pytest.approx(5000)
    assert summary["current_value"] == pytest.approx(5000)


@pytest.mark.django_db
def test_stale_preview_unresolved_class_and_short_cash_do_not_write(
    api_client, cash_aware_portfolio, other_user
):
    portfolio = _enable_cash_aware(cash_aware_portfolio)
    _deposit(portfolio, day="2026-01-01", amount="5000", currency="INR")
    pending = _open(api_client, portfolio)
    cached_mf_nav("120504", "2026-03-10", "40")
    preview = api_client.post(
        _preview(pending["id"]),
        {"nav_date": "2026-03-10", "units_allotted": "20"},
        format="json",
    )
    assert preview.json()["classification_required"] is True
    stale = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "20",
            "amount_difference_class": "unresolved",
            "revision": "not-the-preview",
            "client_request_id": "stale",
        },
        format="json",
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_revision"
    assert Transaction.objects.count() == 0

    missing_class = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "20",
            "revision": preview.json()["revision"],
            "client_request_id": "needs-class",
        },
        format="json",
    )
    assert missing_class.status_code == 400
    assert Transaction.objects.count() == 0

    cached_mf_nav("120504", "2026-03-10", "41")
    moved = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "20",
            "amount_difference_class": "unresolved",
            "revision": preview.json()["revision"],
            "client_request_id": "moved-nav",
        },
        format="json",
    )
    assert moved.status_code == 409
    assert moved.json()["code"] == "stale_revision"
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_PURCHASE).count() == 1

    fresh = api_client.post(
        _preview(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "20",
            "amount_difference_class": "unresolved",
        },
        format="json",
    )
    confirmed = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "20",
            "amount_difference_class": "unresolved",
            "revision": fresh.json()["revision"],
            "client_request_id": "unresolved",
        },
        format="json",
    )
    assert confirmed.status_code == 201, confirmed.json()
    review = api_client.get(REVIEW, {"portfolio_id": portfolio.id}).json()
    assert review["count"] == 1
    assert review["transactions"][0]["transaction_id"] == confirmed.json()["transaction_id"]
    assert review["transactions"][0]["pending_purchase_id"] is None

    stranger = APIClient()
    stranger.force_authenticate(user=other_user)
    hidden = stranger.post(_preview(pending["id"]), {}, format="json")
    assert hidden.status_code == 404


@pytest.mark.django_db
def test_missing_display_fx_stays_unavailable_after_completion(api_client, cash_aware_portfolio):
    portfolio = _enable_cash_aware(cash_aware_portfolio)
    _deposit(portfolio, day="2026-01-01", amount="5000", currency="INR")
    pending = _open(api_client, portfolio)
    cached_mf_nav("120504", "2026-03-10", "40")
    preview = api_client.post(
        _preview(pending["id"]),
        {"nav_date": "2026-03-10", "units_allotted": "25"},
        format="json",
    )
    confirmed = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "25",
            "revision": preview.json()["revision"],
            "client_request_id": "fx",
        },
        format="json",
    )
    assert confirmed.status_code == 201, confirmed.json()
    summary = api_client.get(
        SUMMARY, {"portfolio_id": portfolio.id, "display_currency": "EUR"}
    )
    assert summary.status_code == 200, summary.json()
    assert summary.json()["current_value"] not in (0, 0.0)
    assert summary.json()["fx_status"] == "fx_unavailable"
    assert PendingMutualFundPurchase.objects.get(pk=pending["id"]).completed_transaction_id


@pytest.mark.django_db
def test_provisional_nav_completes_only_after_an_unsuccessful_fetch(api_client, cash_aware_portfolio):
    portfolio = _enable_cash_aware(cash_aware_portfolio)
    _deposit(portfolio, day="2026-01-01", amount="5000", currency="INR")
    pending = _open(api_client, portfolio)
    attempt = uuid.uuid4()
    MutualFundNavFetchState.objects.create(
        scheme_code="120504",
        nav_date=date(2026, 3, 10),
        last_outcome="date_unavailable",
        last_attempt_id=attempt,
        last_attempt_user=portfolio.user,
        last_attempt_at=timezone.now(),
    )
    body = {
        "nav_date": "2026-03-10",
        "units_allotted": "25",
        "fees": "0",
        "provisional_nav": "40",
        "provisional_attempt_id": str(attempt),
        "confirm_provisional_nav": True,
        "confirm_paid_value": True,
    }
    preview = api_client.post(_preview(pending["id"]), body, format="json")
    assert preview.status_code == 200, preview.json()
    assert preview.json()["ready"] is True
    assert Transaction.objects.count() == 0
    confirmed = api_client.post(
        _complete(pending["id"]),
        {**body, "revision": preview.json()["revision"], "client_request_id": "provisional"},
        format="json",
    )
    assert confirmed.status_code == 201, confirmed.json()
    assert confirmed.json()["nav"].startswith("40")
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).count() == 1


@pytest.mark.django_db
def test_blank_nav_date_charge_rounding_and_replay_do_not_duplicate_cash(
    api_client, cash_aware_portfolio, monkeypatch
):
    portfolio = _enable_cash_aware(cash_aware_portfolio)
    _deposit(portfolio, day="2026-01-01", amount="5000", currency="INR")
    pending = _open(api_client, portfolio, nav_date=None, client_request_id="blank-date")
    assert pending["nav_date"] is None
    cached_mf_nav("120504", "2026-03-10", "40")
    missing_date = api_client.post(
        _preview(pending["id"]), {"units_allotted": "25"}, format="json"
    )
    assert missing_date.status_code == 400

    preview = api_client.post(
        _preview(pending["id"]),
        {"nav_date": "2026-03-10", "units_allotted": "20"},
        format="json",
    )
    assert preview.status_code == 200, preview.json()
    assert preview.json()["ready"] is False
    assert preview.json()["classification_required"] is True
    assert preview.json()["difference"].startswith("200")
    assert preview.json()["charge_amount"].startswith("200")
    mismatched = api_client.post(
        _preview(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "20",
            "amount_difference_class": "charges",
            "fees": "199",
        },
        format="json",
    )
    assert mismatched.json()["ready"] is False
    rejected = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "20",
            "amount_difference_class": "charges",
            "fees": "199",
            "revision": mismatched.json()["revision"],
            "client_request_id": "bad-fee",
        },
        format="json",
    )
    assert rejected.status_code == 400
    assert Transaction.objects.count() == 0

    rounding = api_client.post(
        _preview(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "20",
            "amount_difference_class": "rounding",
            "statement_nav": "40.10",
        },
        format="json",
    )
    assert rounding.json()["ready"] is True
    assert rounding.json()["statement_conflict"] is True
    first = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "25",
            "revision": preview.json()["revision"],
            "client_request_id": "out-of-order",
        },
        format="json",
    )
    assert first.status_code == 409
    assert first.json()["code"] == "stale_revision"
    assert Transaction.objects.count() == 0

    confirmed = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "20",
            "amount_difference_class": "rounding",
            "statement_nav": "40.100000",
            "revision": rounding.json()["revision"],
            "client_request_id": "rounding",
        },
        format="json",
    )
    assert confirmed.status_code == 201, confirmed.json()
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).count() == 1
    assert Transaction.objects.get().fees == Decimal("0.0000")
    replay = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "20",
            "amount_difference_class": "rounding",
            "statement_nav": "40.1",
            "client_request_id": "rounding",
        },
        format="json",
    )
    assert replay.status_code == 200, replay.json()
    assert replay.json()["replayed"] is True
    changed = api_client.post(
        _complete(pending["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "25",
            "client_request_id": "rounding",
        },
        format="json",
    )
    assert changed.status_code == 409
    assert changed.json()["code"] == "completion_conflict"
    assert Transaction.objects.count() == 1

    monkeypatch.setattr(
        "transactions.pending_mf_completion.current_date", lambda: date(2026, 3, 1)
    )
    later = _open(api_client, portfolio, client_request_id="future")
    cached_mf_nav("120504", "2026-03-10", "40")
    future_preview = api_client.post(
        _preview(later["id"]),
        {"nav_date": "2026-03-10", "units_allotted": "25"},
        format="json",
    )
    assert future_preview.json()["future_nav"] is True
    assert future_preview.json()["ready"] is False
    before = api_client.get(
        SUMMARY, {"portfolio_id": portfolio.id, "display_currency": "INR"}
    ).json()["current_value"]
    blocked = api_client.post(
        _complete(later["id"]),
        {
            "nav_date": "2026-03-10",
            "units_allotted": "25",
            "revision": future_preview.json()["revision"],
            "client_request_id": "future-complete",
        },
        format="json",
    )
    assert blocked.status_code == 400
    assert blocked.json()["code"] == "future_nav"
    assert PendingMutualFundPurchase.objects.get(pk=later["id"]).completed_transaction_id is None
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_PURCHASE).count() == 1
    after = api_client.get(
        SUMMARY, {"portfolio_id": portfolio.id, "display_currency": "INR"}
    ).json()["current_value"]
    assert after == before
