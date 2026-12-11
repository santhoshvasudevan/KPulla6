"""Remaining Morecharts acceptance gaps: evidence reuse, component coverage, review locks."""

from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from debt.bank_ledger_services import create_manual_cash_movement
from debt.models import CashMovement, CashMovementType
from debt.services import create_bank_account, update_bank_account
from portfolios.models import ContributionEvidenceRecord, ContributionReviewGuard
from portfolios.seed import ensure_default_portfolio


@pytest.mark.django_db
def test_old_excluded_account_evidence_does_not_cover_new_funding(
    api_client, legacy_seeded, test_user
):
    p = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user,
        name="Excluded",
        institution_name="Synthetic",
        account_number="reuse",
        currency="EUR",
        portfolio_id=p.id,
    )
    create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("500"),
        movement_date=date(2026, 1, 1),
        portfolio_id=p.id,
    )
    report_url = f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    evidence = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={p.id}",
        {
            "classification": "EXCLUDED_FUNDING",
            "source_identity": f"bank_account:{bank.id}",
            "evidence_reference": "Reviewed January 2026 statement only",
        },
        format="json",
    )
    assert evidence.status_code == 201, evidence.content
    before = api_client.get(report_url).json()
    assert "excluded_account_funding" not in before["blockers"]
    before_count = CashMovement.objects.filter(bank_account_id=bank.id).count()
    create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("9000"),
        movement_date=date(2026, 2, 1),
        portfolio_id=p.id,
    )
    after = api_client.get(report_url).json()
    assert before["revision"] != after["revision"]
    assert "excluded_account_funding" in after["blockers"], {
        "blockers": after["blockers"],
        "evidence": after["evidence"],
    }
    # Prior evidence retained for audit; source ledger unchanged by evidence write.
    assert any(
        row["source_identity"] == f"bank_account:{bank.id}" for row in after["evidence"]
    )
    assert CashMovement.objects.filter(bank_account_id=bank.id).count() == before_count + 1


@pytest.mark.django_db
@pytest.mark.parametrize("combined", [False, True])
def test_complete_coverage_requires_included_bank_evidence(
    api_client, legacy_seeded, test_user, combined
):
    p = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=p,
        date=date(2026, 1, 10),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000"),
    )
    bank = create_bank_account(
        test_user,
        name="Unreviewed included bank",
        institution_name="Synthetic",
        account_number="coverage",
        currency="EUR",
        portfolio_id=p.id,
    )
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("700"),
        movement_date=date(2026, 1, 12),
        portfolio_id=p.id,
    )
    query = "portfolio_scope=all" if combined else f"portfolio_id={p.id}"
    cp = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?{query}",
        {
            "opening_date": "2026-01-01",
            "checkpoint_date": "2026-01-31",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "1000",
            "evidence_reference": "Broker only January statement",
            **({"portfolio_id": p.id} if combined else {}),
        },
        format="json",
    )
    assert cp.status_code == 201, cp.content
    ev = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?{query}",
        {
            "classification": "OPENING_CAPITAL",
            "source_identity": "broker_opening:2026-01-01",
            "evidence_reference": "Broker only opening statement",
            "note": "No bank evidence reviewed",
        },
        format="json",
    )
    assert ev.status_code == 201, ev.content
    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?{query}&display_currency=EUR"
    ).json()
    assert any("bank" in b or "component" in b for b in report["blockers"]), report["blockers"]
    confirm = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?{query}&display_currency=EUR",
        {
            "status": "complete_from_inception",
            "reviewed_revision": report["revision"],
            "evidence_summary": "Only broker reviewed; bank not reconciled",
        },
        format="json",
    )
    assert confirm.status_code == 422, {
        "status": confirm.status_code,
        "body": confirm.json(),
        "blockers": report["blockers"],
    }


@pytest.mark.django_db
def test_confirmation_acquires_shared_review_guard(api_client, legacy_seeded, test_user):
    p = ensure_default_portfolio(test_user)
    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    ).json()
    res = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={p.id}",
        {
            "status": "needs_review",
            "reviewed_revision": report["revision"],
            "evidence_summary": "guard check",
        },
        format="json",
    )
    assert res.status_code == 201, res.content
    assert ContributionReviewGuard.objects.filter(
        user=test_user, scope_kind="single", portfolio_id=p.id
    ).exists()
    assert ContributionReviewGuard.objects.filter(
        user=test_user, scope_kind="all", portfolio__isnull=True
    ).exists()


@pytest.mark.django_db(transaction=True)
def test_source_write_under_review_lock_changes_revision_before_confirm(
    api_client, legacy_seeded, test_user
):
    """Logical serialization: source mutation before confirm changes revision (SQLite-safe)."""
    p = ensure_default_portfolio(test_user)
    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    ).json()
    revision = report["revision"]
    CashLedgerEntry.objects.create(
        portfolio=p,
        date=date(2026, 3, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("25"),
    )
    confirm = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={p.id}",
        {
            "status": "needs_review",
            "reviewed_revision": revision,
            "evidence_summary": "stale after source write",
        },
        format="json",
    )
    assert confirm.status_code == 409, confirm.content
    assert ContributionEvidenceRecord.objects.count() == 0
