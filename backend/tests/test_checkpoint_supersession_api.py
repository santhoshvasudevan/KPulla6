"""Audited checkpoint supersession regressions (Refs #81 corrective follow-up)."""

from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from debt.models import CashMovementType
from debt.bank_ledger_services import create_manual_cash_movement
from debt.services import create_bank_account
from portfolios.models import ContributionCoverageCheckpoint, Portfolio
from portfolios.seed import ensure_default_portfolio


def _deposit(portfolio, amount="3000", on=date(2026, 1, 15)):
    return CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=on,
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal(amount),
    )


def _post_checkpoint(api_client, portfolio_id, **overrides):
    payload = {
        "checkpoint_date": "2026-01-31",
        "opening_date": "2026-01-01",
        "account_kind": "BROKER",
        "currency": "EUR",
        "opening_cash_native": "0",
        "closing_cash_native": "3000",
        "evidence_reference": "stmt",
    }
    payload.update(overrides)
    return api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio_id}",
        payload,
        format="json",
    )


def _opening_evidence(api_client, portfolio_id):
    return api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio_id}",
        {
            "classification": "OPENING_CAPITAL",
            "source_identity": "broker_opening:2026-01-01",
            "evidence_reference": "opening-stmt",
            "note": "Zero opening cash evidenced",
        },
        format="json",
    )


@pytest.mark.django_db
def test_incorrect_checkpoint_superseded_then_confirmed(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    _deposit(portfolio)

    bad = _post_checkpoint(
        api_client,
        portfolio.id,
        opening_cash_native="99999",
        closing_cash_native="3000",
        evidence_reference="",
    )
    assert bad.status_code == 201
    bad_id = bad.json()["id"]

    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    assert report["status"] == "needs_review"
    assert "unexplained_cash_difference" in report["blockers"]
    assert api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}&display_currency=EUR",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": report["revision"],
            "evidence_summary": "blocked",
        },
        format="json",
    ).status_code == 422

    # Plain append of a corrected checkpoint must not be enough without supersession.
    appended = _post_checkpoint(
        api_client,
        portfolio.id,
        opening_cash_native="0",
        closing_cash_native="3000",
        evidence_reference="stmt-fixed",
    )
    # After the fix, same-slot create is rejected in favor of supersede; either way confirmation
    # must remain blocked until an explicit supersession removes the bad active checkpoint.
    if appended.status_code == 201:
        assert _opening_evidence(api_client, portfolio.id).status_code == 201
        still_blocked = api_client.get(
            f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
        ).json()
        assert "unexplained_cash_difference" in still_blocked["blockers"]

    replacement = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{bad_id}/supersede"
        f"?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "3000",
            "evidence_reference": "stmt-fixed",
            "correction_reason": "Opening balance was mistyped",
        },
        format="json",
    )
    assert replacement.status_code == 201, replacement.content
    new_id = replacement.json()["id"]

    assert _opening_evidence(api_client, portfolio.id).status_code == 201

    after = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    active_ids = {row["id"] for row in after["checkpoints"]}
    history_ids = {row["id"] for row in after["checkpoint_history"]}
    assert new_id in active_ids
    assert bad_id not in active_ids
    assert bad_id in history_ids
    assert "unexplained_cash_difference" not in after["blockers"]
    hist = next(row for row in after["checkpoint_history"] if row["id"] == bad_id)
    assert hist["superseded_by_id"] == new_id
    assert "mistyped" in (hist.get("correction_reason") or after["checkpoints"][0].get("correction_reason") or "")

    confirm = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}&display_currency=EUR",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": after["revision"],
            "evidence_summary": "corrected opening",
        },
        format="json",
    )
    assert confirm.status_code == 201, confirm.content
    assert api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()["status"] == "reconciled_since_date"

    # Original audit row preserved with original values.
    original = ContributionCoverageCheckpoint.objects.get(pk=bad_id)
    assert original.opening_cash_native == Decimal("99999")
    assert original.superseded_at is not None
    assert original.superseded_by_id == new_id


@pytest.mark.django_db
def test_mismatched_replacement_and_missing_evidence_remain_blocked(
    api_client, legacy_seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    _deposit(portfolio)
    bad = _post_checkpoint(
        api_client, portfolio.id, opening_cash_native="99999", evidence_reference=""
    ).json()["id"]

    still_wrong = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{bad}/supersede?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "50000",
            "closing_cash_native": "3000",
            "evidence_reference": "stmt",
            "correction_reason": "still wrong opening",
        },
        format="json",
    )
    assert still_wrong.status_code == 201
    assert _opening_evidence(api_client, portfolio.id).status_code == 201
    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    assert "unexplained_cash_difference" in report["blockers"]
    assert api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}&display_currency=EUR",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": report["revision"],
            "evidence_summary": "no",
        },
        format="json",
    ).status_code == 422


@pytest.mark.django_db
def test_supersede_rejects_wrong_owner_and_incompatible_identity(
    api_client, legacy_seeded, test_user, other_user
):
    portfolio = ensure_default_portfolio(test_user)
    _deposit(portfolio)
    bad_id = _post_checkpoint(
        api_client, portfolio.id, opening_cash_native="99999", evidence_reference=""
    ).json()["id"]

    other_client = api_client
    # Authenticate as other user via force_login pattern used in suite.
    from rest_framework.test import APIClient

    foreign = APIClient()
    foreign.force_authenticate(user=other_user)
    denied = foreign.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{bad_id}/supersede",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "3000",
            "evidence_reference": "x",
            "correction_reason": "steal",
        },
        format="json",
    )
    assert denied.status_code in {403, 404, 422}

    bad_currency = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{bad_id}/supersede?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "USD",
            "opening_cash_native": "0",
            "closing_cash_native": "3000",
            "evidence_reference": "x",
            "correction_reason": "wrong currency",
        },
        format="json",
    )
    assert bad_currency.status_code == 422

    bad_period = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{bad_id}/supersede?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-02-28",
            "opening_date": "2026-02-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "3000",
            "evidence_reference": "x",
            "correction_reason": "wrong period",
        },
        format="json",
    )
    assert bad_period.status_code == 422


@pytest.mark.django_db
def test_replacing_broker_checkpoint_does_not_clear_bank_mismatch(
    api_client, legacy_seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    _deposit(portfolio, "800")
    bank = create_bank_account(
        test_user,
        name="EUR checking",
        institution_name="Bank",
        account_number="EUR-SUP-1",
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

    broker_bad = _post_checkpoint(
        api_client,
        portfolio.id,
        opening_cash_native="99999",
        closing_cash_native="800",
        evidence_reference="",
    ).json()["id"]
    bank_cp = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BANK",
            "bank_account_id": bank.id,
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "999",
            "evidence_reference": "bank-mismatch",
        },
        format="json",
    )
    assert bank_cp.status_code == 201

    assert api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{broker_bad}/supersede"
        f"?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "800",
            "evidence_reference": "broker-ok",
            "correction_reason": "fixed broker opening",
        },
        format="json",
    ).status_code == 201

    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    assert "unexplained_cash_difference" in report["blockers"]
    bank_row = next(r for r in report["checkpoints"] if r["account_kind"] == "BANK")
    assert bank_row["unexplained_difference"] != 0


@pytest.mark.django_db
def test_supersession_chain_and_competing_successor_rejected(
    api_client, legacy_seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    _deposit(portfolio)
    first = _post_checkpoint(
        api_client, portfolio.id, opening_cash_native="99999", evidence_reference=""
    ).json()["id"]
    second = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{first}/supersede?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "100",
            "closing_cash_native": "3000",
            "evidence_reference": "v2",
            "correction_reason": "first correction",
        },
        format="json",
    ).json()["id"]
    third = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{second}/supersede?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "3000",
            "evidence_reference": "v3",
            "correction_reason": "second correction",
        },
        format="json",
    )
    assert third.status_code == 201
    third_id = third.json()["id"]

    competing = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{first}/supersede?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "3000",
            "evidence_reference": "compete",
            "correction_reason": "should fail",
        },
        format="json",
    )
    assert competing.status_code in {409, 422}

    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    active_ids = [row["id"] for row in report["checkpoints"] if row["account_kind"] == "BROKER"]
    assert active_ids == [third_id]
    history_ids = {row["id"] for row in report["checkpoint_history"]}
    assert {first, second}.issubset(history_ids)


@pytest.mark.django_db
def test_supersession_invalidates_confirmation_and_stale_revision(
    api_client, legacy_seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    _deposit(portfolio)
    cp = _post_checkpoint(api_client, portfolio.id).json()["id"]
    assert _opening_evidence(api_client, portfolio.id).status_code == 201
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
    old_revision = report["revision"]

    assert api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{cp}/supersede?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "3000",
            "evidence_reference": "restated",
            "correction_reason": "restated evidence reference",
        },
        format="json",
    ).status_code == 201

    after = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    assert after["status"] == "needs_review"
    assert after["revision"] != old_revision
    stale = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}&display_currency=EUR",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": old_revision,
            "evidence_summary": "stale",
        },
        format="json",
    )
    assert stale.status_code == 409


@pytest.mark.django_db
def test_more_than_twenty_active_checkpoints_cannot_hide_blockers(
    api_client, legacy_seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    # One mismatched active broker checkpoint for Jan.
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 15),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100"),
    )
    assert _post_checkpoint(
        api_client,
        portfolio.id,
        opening_cash_native="99999",
        closing_cash_native="100",
        evidence_reference="bad-jan",
    ).status_code == 201

    # Create 20 additional independent monthly matched checkpoints (different periods).
    for month in range(1, 21):
        year = 2024
        opening = date(year, ((month - 1) % 12) + 1, 1)
        # Use distinct currencies via synthetic bank accounts so periods don't collide on broker EUR.
        bank = create_bank_account(
            test_user,
            name=f"Bank {month}",
            institution_name="Bank",
            account_number=f"HIDE-{month}",
            currency="EUR",
            portfolio_id=portfolio.id,
        )
        create_manual_cash_movement(
            test_user,
            bank_account_id=bank.id,
            movement_type=CashMovementType.MANUAL_DEPOSIT,
            amount=Decimal("10"),
            movement_date=opening,
        )
        res = api_client.post(
            f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
            {
                "checkpoint_date": opening.isoformat(),
                "opening_date": opening.isoformat(),
                "account_kind": "BANK",
                "bank_account_id": bank.id,
                "currency": "EUR",
                "opening_cash_native": "0",
                "closing_cash_native": "10",
                "evidence_reference": f"ok-{month}",
            },
            format="json",
        )
        assert res.status_code == 201, res.content

    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio.id}&display_currency=EUR"
    ).json()
    assert len(report["checkpoints"]) >= 21
    assert "unexplained_cash_difference" in report["blockers"]
    assert any(
        row["account_kind"] == "BROKER" and row["unexplained_difference"] != 0
        for row in report["checkpoints"]
    )


@pytest.mark.django_db
def test_supersession_does_not_mutate_financial_rows(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    entry = _deposit(portfolio)
    before_amount = entry.amount
    before_count = CashLedgerEntry.objects.filter(portfolio=portfolio).count()
    bad_id = _post_checkpoint(
        api_client, portfolio.id, opening_cash_native="99999", evidence_reference=""
    ).json()["id"]
    assert api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{bad_id}/supersede?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-01-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "3000",
            "evidence_reference": "fixed",
            "correction_reason": "fix opening",
        },
        format="json",
    ).status_code == 201
    entry.refresh_from_db()
    assert entry.amount == before_amount
    assert CashLedgerEntry.objects.filter(portfolio=portfolio).count() == before_count
