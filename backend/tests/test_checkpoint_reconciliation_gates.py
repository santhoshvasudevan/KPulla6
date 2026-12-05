from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from portfolios.seed import ensure_default_portfolio


@pytest.mark.django_db
def test_opening_mismatch_cannot_auto_reconcile_from_closing_match(
    api_client, legacy_seeded, test_user
):
    """Opening 99999 + closing 3000 must not reconcile merely because ledger close is 3000."""
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 15),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("3000"),
    )

    checkpoint = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "99999",
            "closing_cash_native": "3000",
            "evidence_reference": "",
        },
        format="json",
    )
    assert checkpoint.status_code == 201

    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    )
    assert report.status_code == 200
    body = report.json()
    assert body["status"] == "needs_review"
    assert body["checkpoint"]["unexplained_difference"] != 0
    assert "unexplained_cash_difference" in body["blockers"]
    assert "missing_evidence" in body["blockers"]

    # Matching closing alone must not allow reconciled confirmation.
    confirm = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}&display_currency=EUR",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": body["revision"],
            "evidence_summary": "should fail",
        },
        format="json",
    )
    assert confirm.status_code == 422


@pytest.mark.django_db
def test_matched_broker_checkpoint_with_opening_evidence_can_confirm(
    api_client, legacy_seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 10),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000"),
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 20),
        currency="EUR",
        entry_type=CashEntryType.CASH_WITHDRAWAL,
        amount=Decimal("-200"),
    )

    checkpoint = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "800",
            "evidence_reference": "stmt-jan",
        },
        format="json",
    )
    assert checkpoint.status_code == 201

    evidence = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio.id}",
        {
            "classification": "OPENING_CAPITAL",
            "source_identity": "broker_opening:2026-01-01",
            "evidence_reference": "opening-stmt",
            "note": "Zero opening cash evidenced",
        },
        format="json",
    )
    assert evidence.status_code == 201

    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    )
    body = report.json()
    assert body["checkpoint"]["unexplained_difference"] == pytest.approx(0.0)
    assert body["status"] == "needs_review"  # still needs explicit confirmation

    confirm = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}&display_currency=EUR",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": body["revision"],
            "evidence_summary": "reviewed opening + closing",
        },
        format="json",
    )
    assert confirm.status_code == 201
    after = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    assert after["status"] == "reconciled_since_date"


@pytest.mark.django_db
def test_bank_and_broker_checkpoints_reconcile_separately(api_client, legacy_seeded, test_user):
    """Broker and bank covered-period checkpoints evaluate independently."""
    from debt.models import CashMovementType
    from debt.services import create_bank_account
    from debt.bank_ledger_services import create_manual_cash_movement

    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 10),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("800"),
    )
    bank = create_bank_account(
        test_user,
        name="EUR checking",
        institution_name="Bank",
        account_number="EUR-CP-1",
        currency="EUR",
        portfolio_id=portfolio.id,
    )
    create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("250"),
        movement_date=date(2026, 1, 12),
    )

    broker_cp = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "800",
            "evidence_reference": "broker-stmt",
        },
        format="json",
    )
    assert broker_cp.status_code == 201

    bank_cp = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BANK",
            "bank_account_id": bank.id,
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "250",
            "evidence_reference": "bank-stmt",
        },
        format="json",
    )
    assert bank_cp.status_code == 201

    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    kinds = {row["account_kind"]: row for row in report["checkpoints"]}
    assert kinds["BROKER"]["unexplained_difference"] == pytest.approx(0.0)
    assert kinds["BANK"]["unexplained_difference"] == pytest.approx(0.0)
    assert kinds["BANK"]["bank_account_id"] == bank.id


@pytest.mark.django_db
def test_missing_evidence_blocks_reconciled_confirmation(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 10),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("500"),
    )
    checkpoint = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "500",
            "evidence_reference": "stmt",
        },
        format="json",
    )
    assert checkpoint.status_code == 201
    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    assert "missing_opening_evidence" in report["blockers"]
    confirm = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}&display_currency=EUR",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": report["revision"],
            "evidence_summary": "no opening evidence",
        },
        format="json",
    )
    assert confirm.status_code == 422


@pytest.mark.django_db
def test_relevant_ledger_edit_invalidates_confirmed_coverage(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 10),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000"),
    )
    assert api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "1000",
            "evidence_reference": "stmt",
        },
        format="json",
    ).status_code == 201
    assert api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio.id}",
        {
            "classification": "OPENING_CAPITAL",
            "source_identity": "broker_opening:2026-01-01",
            "evidence_reference": "opening",
            "note": "zero open",
        },
        format="json",
    ).status_code == 201
    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    assert api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}&display_currency=EUR",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": report["revision"],
            "evidence_summary": "ok",
        },
        format="json",
    ).status_code == 201
    assert api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()["status"] == "reconciled_since_date"

    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 2, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("25"),
    )
    after = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    assert after["status"] == "needs_review"
