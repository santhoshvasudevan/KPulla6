from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from portfolios.seed import ensure_default_portfolio


@pytest.mark.django_db
def test_reconciliation_confirm_rejects_stale_revision(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    report = api_client.get(f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR")
    revision = report.json()["revision"]
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 2, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("10"),
    )
    res = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "needs_review",
            "reviewed_revision": revision,
            "evidence_summary": "stale",
        },
        format="json",
    )
    assert res.status_code == 409


@pytest.mark.django_db
def test_reconciliation_confirm_status_visible_in_report(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    report = api_client.get(f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR")
    revision = report.json()["revision"]
    res = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": revision,
            "evidence_summary": "reviewed",
        },
        format="json",
    )
    assert res.status_code == 201
    report_after = api_client.get(f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR")
    assert report_after.status_code == 200
    assert report_after.json()["status"] == "reconciled_since_date"


@pytest.mark.django_db
def test_complete_from_inception_rejected_without_evidence(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    )
    revision = report.json()["revision"]
    res = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}&display_currency=EUR",
        {
            "status": "complete_from_inception",
            "reviewed_revision": revision,
            "evidence_summary": "no evidence",
        },
        format="json",
    )
    assert res.status_code == 422
