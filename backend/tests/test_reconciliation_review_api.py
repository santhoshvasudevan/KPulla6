from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from portfolios.seed import ensure_default_portfolio


@pytest.mark.django_db
def test_reconciliation_report_and_checkpoint_roundtrip(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000"),
    )
    report = api_client.get(f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR")
    assert report.status_code == 200
    assert report.json()["status"] == "needs_review"

    checkpoint = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "1000",
            "evidence_reference": "stmt-jan",
        },
        format="json",
    )
    assert checkpoint.status_code == 201
    report_after = api_client.get(f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR")
    assert report_after.status_code == 200
    assert report_after.json()["status"] == "needs_review"




@pytest.mark.django_db
def test_reconciliation_report_exposes_checkpoint_difference(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 15),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000"),
    )
    checkpoint = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "900",
            "evidence_reference": "stmt-mismatch",
        },
        format="json",
    )
    assert checkpoint.status_code == 201
    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    )
    assert report.status_code == 200
    body = report.json()
    assert body["checkpoint"] is not None
    assert body["checkpoint"]["unexplained_difference"] == pytest.approx(-100.0)
    assert "unexplained_cash_difference" in body["blockers"]
