"""Follow-up acceptance gaps for #75–#78 (reversals, evidence, revision, warnings)."""

from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from debt.bank_ledger_services import create_manual_cash_movement
from debt.models import CashMovement, CashMovementType
from debt.services import create_bank_account, update_bank_account
from portfolios.seed import ensure_default_portfolio


@pytest.mark.django_db
def test_reversed_bank_deposit_is_not_still_a_contribution(api_client, legacy_seeded, test_user):
    p = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user,
        name="Reversal",
        institution_name="Synthetic",
        account_number="audit-reverse",
        currency="EUR",
        portfolio_id=p.id,
    )
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    move = create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("500"),
        movement_date=date(2026, 1, 1),
        portfolio_id=p.id,
    )
    response = api_client.post(
        f"/api/v1/cash-movements/{move.id}/reverse",
        {"reason": "Synthetic deposit entered in error", "reversal_date": "2026-01-02"},
        format="json",
    )
    assert response.status_code == 201, response.content
    body = api_client.get(
        f"/api/v1/portfolio/net-contributions?portfolio_id={p.id}&display_currency=EUR"
    ).json()
    assert body["net_contributions"] == 0, body
    assert body["gross_contributions"] == 0, body


@pytest.mark.django_db
def test_reversed_bank_withdrawal_restores_net_contributions(api_client, legacy_seeded, test_user):
    p = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user,
        name="Withdraw reverse",
        institution_name="Synthetic",
        account_number="audit-withdraw-reverse",
        currency="EUR",
        portfolio_id=p.id,
    )
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("1000"),
        movement_date=date(2026, 1, 1),
        portfolio_id=p.id,
    )
    withdraw = create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type=CashMovementType.MANUAL_WITHDRAWAL,
        amount=Decimal("400"),
        movement_date=date(2026, 1, 2),
        portfolio_id=p.id,
    )
    mid = api_client.get(
        f"/api/v1/portfolio/net-contributions?portfolio_id={p.id}&display_currency=EUR"
    ).json()
    assert mid["net_contributions"] == pytest.approx(600.0)
    reversed_res = api_client.post(
        f"/api/v1/cash-movements/{withdraw.id}/reverse",
        {"reason": "Withdrawal entered in error", "reversal_date": "2026-01-03"},
        format="json",
    )
    assert reversed_res.status_code == 201, reversed_res.content
    after = api_client.get(
        f"/api/v1/portfolio/net-contributions?portfolio_id={p.id}&display_currency=EUR"
    ).json()
    assert after["net_contributions"] == pytest.approx(1000.0)
    assert after["gross_withdrawals"] == pytest.approx(0.0)


@pytest.mark.django_db
def test_deleting_nonlatest_cash_row_changes_review_revision(api_client, legacy_seeded, test_user):
    p = ensure_default_portfolio(test_user)
    old = CashLedgerEntry.objects.create(
        portfolio=p,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100"),
    )
    CashLedgerEntry.objects.create(
        portfolio=p,
        date=date(2026, 1, 2),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("200"),
    )
    url = f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    before = api_client.get(url).json()["revision"]
    deleted = api_client.delete(f"/api/v1/cash/ledger/{old.id}")
    assert deleted.status_code in (200, 204), deleted.content
    assert not CashLedgerEntry.objects.filter(pk=old.id).exists()
    after = api_client.get(url).json()["revision"]
    assert before != after, (before, after)


@pytest.mark.django_db
def test_stale_confirmation_rejected_after_nonlatest_deletion(api_client, legacy_seeded, test_user):
    p = ensure_default_portfolio(test_user)
    old = CashLedgerEntry.objects.create(
        portfolio=p,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100"),
    )
    CashLedgerEntry.objects.create(
        portfolio=p,
        date=date(2026, 1, 2),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("200"),
    )
    report_url = f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    revision = api_client.get(report_url).json()["revision"]
    # needs_review confirmations still require an exact revision match.
    api_client.delete(f"/api/v1/cash/ledger/{old.id}")
    confirm = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={p.id}",
        {
            "status": "needs_review",
            "reviewed_revision": revision,
            "evidence_summary": "stale after delete",
        },
        format="json",
    )
    assert confirm.status_code == 409, confirm.content
    body = api_client.get(report_url).json()
    assert body["revision"] != revision
    assert body["status"] == "needs_review"


@pytest.mark.django_db
def test_nonexistent_excluded_funding_identity_cannot_clear_blocker(
    api_client, legacy_seeded, test_user
):
    p = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user,
        name="Excluded",
        institution_name="Synthetic",
        account_number="audit-evidence",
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
    url = f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    assert "excluded_account_funding" in api_client.get(url).json()["blockers"]
    before_count = api_client.get(url).json().get("evidence", [])
    result = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={p.id}",
        {
            "classification": "EXCLUDED_FUNDING",
            "source_identity": "bank_account:999999",
            "evidence_reference": "synthetic-invalid",
        },
        format="json",
    )
    assert result.status_code in (400, 404, 422), result.content
    after = api_client.get(url).json()
    assert "excluded_account_funding" in after["blockers"]
    assert len(after.get("evidence", [])) == len(before_count)


@pytest.mark.django_db
def test_unrelated_excluded_funding_identity_does_not_clear_other_account(
    api_client, legacy_seeded, test_user
):
    p = ensure_default_portfolio(test_user)
    excluded = create_bank_account(
        test_user,
        name="Excluded A",
        institution_name="Synthetic",
        account_number="audit-ex-a",
        currency="EUR",
        portfolio_id=p.id,
    )
    other = create_bank_account(
        test_user,
        name="Excluded B",
        institution_name="Synthetic",
        account_number="audit-ex-b",
        currency="EUR",
        portfolio_id=p.id,
    )
    create_manual_cash_movement(
        test_user,
        bank_account_id=excluded.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("500"),
        movement_date=date(2026, 1, 1),
        portfolio_id=p.id,
    )
    url = f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    assert "excluded_account_funding" in api_client.get(url).json()["blockers"]
    # Evidence for the other excluded account (no funding movement) must not clear A.
    result = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={p.id}",
        {
            "classification": "EXCLUDED_FUNDING",
            "source_identity": f"bank_account:{other.id}",
            "evidence_reference": "wrong-account",
        },
        format="json",
    )
    # Either reject as unrelated to the exception, or accept but keep blocker for A.
    after = api_client.get(url).json()
    if result.status_code in (400, 404, 422):
        assert "excluded_account_funding" in after["blockers"]
    else:
        assert result.status_code == 201
        assert "excluded_account_funding" in after["blockers"]


@pytest.mark.django_db
def test_valid_excluded_funding_evidence_clears_matching_account_only(
    api_client, legacy_seeded, test_user
):
    p = ensure_default_portfolio(test_user)
    excluded = create_bank_account(
        test_user,
        name="Excluded Valid",
        institution_name="Synthetic",
        account_number="audit-ex-valid",
        currency="EUR",
        portfolio_id=p.id,
    )
    create_manual_cash_movement(
        test_user,
        bank_account_id=excluded.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("500"),
        movement_date=date(2026, 1, 1),
        portfolio_id=p.id,
    )
    url = f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    assert "excluded_account_funding" in api_client.get(url).json()["blockers"]
    result = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={p.id}",
        {
            "classification": "EXCLUDED_FUNDING",
            "source_identity": f"bank_account:{excluded.id}",
            "evidence_reference": "reviewed-excluded",
            "note": "Personal spending account",
        },
        format="json",
    )
    assert result.status_code == 201, result.content
    after = api_client.get(url).json()
    assert "excluded_account_funding" not in after["blockers"]
    # Source ledger unchanged.
    assert CashMovement.objects.filter(bank_account_id=excluded.id, is_reversal=False).count() == 1


@pytest.mark.django_db
def test_reversed_bank_withdrawal_clears_review_warning(api_client, legacy_seeded, test_user):
    p = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user,
        name="Warning reversal",
        institution_name="Synthetic",
        account_number="audit-warning",
        currency="EUR",
        portfolio_id=p.id,
    )
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    withdrawal = None
    for kind, amount, day, extra in [
        ("MANUAL_DEPOSIT", "10000", "2026-01-01", {}),
        ("ADJUSTMENT", "5000", "2026-01-02", {"direction": "CREDIT"}),
        ("MANUAL_WITHDRAWAL", "12000", "2026-01-03", {}),
    ]:
        res = api_client.post(
            "/api/v1/cash-movements",
            {
                "bank_account_id": bank.id,
                "portfolio_id": p.id,
                "movement_type": kind,
                "amount": amount,
                "movement_date": day,
                **extra,
            },
            format="json",
        )
        assert res.status_code == 201, res.content
        if kind == "MANUAL_WITHDRAWAL":
            withdrawal = res.json()
    assert withdrawal is not None
    assert withdrawal["review_warning"] is not None
    res = api_client.post(
        f"/api/v1/cash-movements/{withdrawal['id']}/reverse",
        {"reason": "Synthetic withdrawal entered in error", "reversal_date": "2026-01-04"},
        format="json",
    )
    assert res.status_code == 201, res.content
    detail = api_client.get(f"/api/v1/cash-movements/{withdrawal['id']}")
    assert detail.status_code == 200, detail.content
    assert detail.json()["review_warning"] is None, detail.json()
    net = api_client.get(
        f"/api/v1/portfolio/net-contributions?portfolio_id={p.id}&display_currency=EUR"
    ).json()
    assert net["net_contributions"] == pytest.approx(10000.0)


@pytest.mark.django_db
def test_broker_reversed_withdrawal_clears_review_warning(api_client, seeded, test_user):
    p = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=p,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("10000"),
    )
    CashLedgerEntry.objects.create(
        portfolio=p,
        date=date(2026, 1, 15),
        currency="EUR",
        entry_type=CashEntryType.SELL_SETTLEMENT,
        amount=Decimal("5000"),
    )
    create = api_client.post(
        "/api/v1/cash/withdrawals",
        {
            "portfolio_id": p.id,
            "date": "2026-01-20",
            "currency": "EUR",
            "amount": "12000",
            "source_of_funds": "test",
        },
        format="json",
    )
    assert create.status_code == 201, create.content
    assert create.json()["review_warning"] is not None
    wid = create.json()["id"]
    reverse = api_client.post(
        f"/api/v1/cash/ledger/{wid}/reverse",
        {"reason": "Withdrawal entered in error", "reversal_date": "2026-01-21"},
        format="json",
    )
    assert reverse.status_code == 201, reverse.content
    ledger = api_client.get("/api/v1/cash/ledger", {"portfolio_id": p.id})
    assert ledger.status_code == 200
    row = next(item for item in ledger.json()["items"] if item["id"] == wid)
    assert row["review_warning"] is None, row
