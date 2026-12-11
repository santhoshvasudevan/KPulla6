"""Coverage and membership regressions for contribution review (#76/#77)."""

from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashLedgerEntry
from debt.bank_ledger_services import create_manual_cash_movement
from debt.models import CashMovement, CashMovementType
from debt.services import create_bank_account, update_bank_account
from portfolios.models import ContributionCoverageConfirmation
from portfolios.reconciliation_service import (
    compute_reconciliation_revision,
    create_coverage_confirmation,
)
from portfolios.scope import resolve_portfolio_scope
from portfolios.seed import ensure_default_portfolio
from portfolios.services import create_portfolio, update_portfolio


def checkpoint(client, query, *, kind="BROKER", bank_id=None, closing="1000", portfolio_id=None):
    payload = {
        "opening_date": "2026-01-01",
        "checkpoint_date": "2026-01-31",
        "account_kind": kind,
        "currency": "EUR",
        "opening_cash_native": "0",
        "closing_cash_native": closing,
        "evidence_reference": f"{kind} January statement",
    }
    if bank_id is not None:
        payload["bank_account_id"] = bank_id
    if portfolio_id is not None:
        payload["portfolio_id"] = portfolio_id
    response = client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?{query}", payload, format="json"
    )
    assert response.status_code == 201, response.content


def opening_evidence(client, query, identity):
    response = client.post(
        f"/api/v1/portfolio/reconciliation/evidence?{query}",
        {
            "classification": "OPENING_CAPITAL",
            "source_identity": identity,
            "evidence_reference": "Opening statement",
        },
        format="json",
    )
    assert response.status_code == 201, response.content


def report(client, query):
    response = client.get(
        f"/api/v1/portfolio/reconciliation-report?{query}&display_currency=EUR"
    )
    assert response.status_code == 200, response.content
    return response.json()


def confirm(client, query, revision):
    return client.post(
        f"/api/v1/portfolio/reconciliation/confirm?{query}&display_currency=EUR",
        {
            "status": "complete_from_inception",
            "reviewed_revision": revision,
            "evidence_summary": "Reviewed source statements",
        },
        format="json",
    )


@pytest.mark.django_db
@pytest.mark.parametrize("combined", [False, True])
def test_complete_coverage_requires_bank_evidence_without_movement_portfolio_tag(
    api_client, legacy_seeded, test_user, combined
):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio, date=date(2026, 1, 10), currency="EUR",
        entry_type="CASH_DEPOSIT", amount=Decimal("1000"),
    )
    bank = create_bank_account(
        test_user, name="Included bank", institution_name="Synthetic",
        account_number="coverage", currency="EUR", portfolio_id=portfolio.id,
    )
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    # Keep an established association through audited history, as after a correction.
    old = create_manual_cash_movement(
        test_user, bank_account_id=bank.id, movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("1"), movement_date=date(2026, 1, 5), portfolio_id=portfolio.id,
    )
    reversal = api_client.post(
        f"/api/v1/cash-movements/{old.id}/reverse",
        {"reason": "Synthetic original corrected", "reversal_date": "2026-01-06"},
        format="json",
    )
    assert reversal.status_code == 201, reversal.content
    # Settings -> Record movement does not require a movement-level portfolio tag.
    create_manual_cash_movement(
        test_user, bank_account_id=bank.id, movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("700"), movement_date=date(2026, 1, 12),
    )
    query = "portfolio_scope=all" if combined else f"portfolio_id={portfolio.id}"
    checkpoint(api_client, query, portfolio_id=portfolio.id if combined else None)
    opening_evidence(api_client, query, "broker_opening:2026-01-01")
    incomplete = report(api_client, query)
    assert incomplete["net_contributions"]["net_contributions"] == 1700
    rejected = confirm(api_client, query, incomplete["revision"])
    assert rejected.status_code == 422, rejected.content
    assert "missing_component_checkpoint" in incomplete["blockers"]
    assert "missing_component_opening_evidence" in incomplete["blockers"]

    before = list(
        CashMovement.objects.filter(bank_account=bank).order_by("id").values_list(
            "id", "amount", "direction"
        )
    )
    checkpoint(api_client, query, kind="BANK", bank_id=bank.id, closing="700")
    opening_evidence(api_client, query, f"bank_opening:{bank.id}")
    ready = report(api_client, query)
    assert ready["blockers"] == [], ready
    accepted = confirm(api_client, query, ready["revision"])
    assert accepted.status_code == 201, accepted.content
    assert report(api_client, query)["status"] == "complete_from_inception"
    assert list(
        CashMovement.objects.filter(bank_account=bank).order_by("id").values_list(
            "id", "amount", "direction"
        )
    ) == before


@pytest.mark.django_db
@pytest.mark.parametrize("change", ["create", "activate", "deactivate"])
def test_confirmation_rejects_membership_changed_after_scope_resolution(test_user, change):
    ensure_default_portfolio(test_user)
    target = create_portfolio(test_user, name="Existing second")
    if change == "activate":
        update_portfolio(test_user, target.id, is_active=False)
    scope = resolve_portfolio_scope(test_user, portfolio_scope="all")
    reviewed = compute_reconciliation_revision(user=test_user, scope=scope)
    if change == "create":
        create_portfolio(test_user, name="New member")
    else:
        update_portfolio(test_user, target.id, is_active=(change == "activate"))
    with pytest.raises(ValueError, match="stale_review_revision"):
        create_coverage_confirmation(
            user=test_user, scope=scope, status="needs_review", reviewed_revision=reviewed,
            evidence_summary="Prior membership",
        )
    assert not ContributionCoverageConfirmation.objects.filter(user=test_user).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "opening_date,opening_cash,expected_movements",
    [("2026-01-01", "0", 700), ("2026-01-05", "1", 699)],
)
def test_bank_checkpoint_includes_dated_reversal_postings(
    api_client, legacy_seeded, test_user, opening_date, opening_cash, expected_movements
):
    portfolio = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user, name="Corrected bank", institution_name="Synthetic",
        account_number="reversal-coverage", currency="EUR", portfolio_id=portfolio.id,
    )
    old = create_manual_cash_movement(
        test_user, bank_account_id=bank.id, movement_type="MANUAL_DEPOSIT",
        amount=Decimal("1"), movement_date=date(2026, 1, 5), portfolio_id=portfolio.id,
    )
    reversed_old = api_client.post(
        f"/api/v1/cash-movements/{old.id}/reverse",
        {"reason": "Corrected entry", "reversal_date": "2026-01-06"}, format="json",
    )
    assert reversed_old.status_code == 201, reversed_old.content
    create_manual_cash_movement(
        test_user, bank_account_id=bank.id, movement_type="MANUAL_DEPOSIT",
        amount=Decimal("700"), movement_date=date(2026, 1, 12),
    )
    query = f"portfolio_id={portfolio.id}"
    created = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?{query}",
        {
            "account_kind": "BANK", "bank_account_id": bank.id, "currency": "EUR",
            "opening_date": opening_date, "checkpoint_date": "2026-01-31",
            "opening_cash_native": opening_cash, "closing_cash_native": "700",
            "evidence_reference": "Corrected bank statement",
        },
        format="json",
    )
    assert created.status_code == 201, created.content
    evaluated = report(api_client, query)["checkpoint"]
    assert evaluated["covered_period_movements_native"] == expected_movements
    assert evaluated["expected_closing_native"] == 700
    assert evaluated["unexplained_difference"] == 0
    assert evaluated["matched"] is True
