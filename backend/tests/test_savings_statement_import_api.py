"""Authenticated savings statement preview and apply (#90)."""

from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from cash.models import BrokerSavingsTransfer, CashEntryType, CashLedgerEntry
from debt.bank_ledger_services import create_manual_cash_movement
from debt.cash_ledger_flows import BankCashFlowKind, classify_bank_cash_movement
from debt.models import (
    BankAccount,
    CashMovement,
    CashMovementType,
    SavingsStatementBrokerLink,
    SavingsStatementObservation,
    SavingsStatementProposal,
)
from debt.services import create_bank_account
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from transactions.models import Transaction

PREVIEW = "/api/v1/savings-statement-import/preview"
APPLY = "/api/v1/savings-statement-import/apply"
LINK = "/api/v1/savings-statement-import/broker-links"
HEADER = "type,date,amount\n"


def _portfolio(user, *, cash_aware=True):
    portfolio = ensure_default_portfolio(user)
    portfolio.name = "Scalablefolio"
    portfolio.cash_aware_enabled = cash_aware
    portfolio.base_currency = "EUR"
    portfolio.save(update_fields=["name", "cash_aware_enabled", "base_currency", "updated_at"])
    return portfolio


def _savings(user, portfolio, **overrides):
    payload = dict(
        name="Tagesgeld",
        institution_name="Scalable",
        account_number="TG-90",
        currency="EUR",
        portfolio_id=portfolio.id,
        include_in_portfolio_value=True,
    )
    payload.update(overrides)
    return create_bank_account(user, **payload)


def _file(text):
    return SimpleUploadedFile("statement.csv", text.encode("utf-8"), content_type="text/csv")


def _preview(client, text, account, currency="EUR", decisions=None):
    data = {
        "file": _file(text),
        "bank_account_id": str(account.id),
        "currency": currency,
    }
    if decisions is not None:
        import json

        data["decisions"] = json.dumps(decisions)
    return client.post(PREVIEW, data, format="multipart")


def _apply(client, preview, account, currency="EUR"):
    body = preview.json()
    return client.post(
        APPLY,
        {
            "proposal_id": body["proposal_id"],
            "bank_account_id": account.id,
            "currency": currency,
            "revision": body["revision"],
        },
        format="json",
    )


def _contributions(client, portfolio):
    response = client.get(
        "/api/v1/portfolio/net-contributions",
        {"portfolio_id": portfolio.id, "display_currency": "EUR"},
    )
    assert response.status_code == 200, response.content
    return response.json()["net_contributions"]


@pytest.mark.django_db
def test_preview_posts_nothing_and_requires_an_owned_account(api_client, seeded, test_user, anon_client):
    portfolio = _portfolio(test_user)
    savings = _savings(test_user, portfolio)
    text = HEADER + "Deposit,15-01-2026,25.50\n"
    anonymous = _preview(anon_client, text, savings)
    assert anonymous.status_code in {401, 403}
    assert CashMovement.objects.count() == 0

    missing = api_client.post(PREVIEW, {"file": _file(text), "currency": "EUR"}, format="multipart")
    assert missing.status_code == 400
    preview = _preview(api_client, text, savings)
    assert preview.status_code == 200, preview.content
    body = preview.json()
    assert body["posted"] is False
    assert body["can_apply"] is True
    assert body["currency"] == "EUR"
    assert body["rows"][0]["date"] == "2026-01-15"
    assert body["rows"][0]["amount"] == "25.5000"
    assert body["rows"][0]["outcome"] == "new"
    assert "source_text" not in body
    assert CashMovement.objects.count() == 0
    assert SavingsStatementProposal.objects.filter(status="OPEN").count() == 1


@pytest.mark.django_db
def test_malformed_files_block_without_cash(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    savings = _savings(test_user, portfolio)
    samples = [
        "date,amount\n15-01-2026,10\n",
        HEADER + "Deposit,2026-01-15,10.00\n",
        HEADER + "Deposit,15-01-2026,10,00\n",
        HEADER + "Bonus,15-01-2026,10.00\n",
        HEADER + "Deposit,15-01-2026,-10.00\n",
        HEADER + "Deposit,15-01-2027,10.00\n",
        "type,date,amount,note\nDeposit,15-01-2026,10.00,x\n",
        HEADER,
    ]
    for text in samples:
        preview = _preview(api_client, text, savings)
        assert preview.status_code == 200, preview.content
        assert preview.json()["can_apply"] is False
        applied = _apply(api_client, preview, savings)
        assert applied.status_code == 409
        assert CashMovement.objects.count() == 0

    other = APIClient()
    other_user = get_user_model().objects.create_user("other-savings", "other-savings@example.com", "pass")
    other.force_authenticate(user=other_user)
    hidden = HEADER + "Deposit,15-01-2026,10.00\nSECRET-ROW\n"
    denied = _preview(other, hidden, savings)
    assert denied.status_code == 404
    assert b"SECRET-ROW" not in denied.content
    mismatch = _preview(api_client, HEADER + "Deposit,15-01-2026,10.00\n", savings, currency="USD")
    assert mismatch.status_code == 409
    assert CashMovement.objects.count() == 0


@pytest.mark.django_db
def test_deposit_interest_and_withdrawal_keep_dates_and_are_not_contributions(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user)
    savings = _savings(test_user, portfolio)
    manual = api_client.post(
        "/api/v1/cash-movements",
        {
            "bank_account_id": savings.id,
            "movement_type": "MANUAL_DEPOSIT",
            "amount": "100.0000",
            "movement_date": "2026-01-01",
            "portfolio_id": portfolio.id,
        },
        format="json",
    )
    assert manual.status_code == 201, manual.content
    before = _contributions(api_client, portfolio)
    text = (
        HEADER
        + "Deposit,15-01-2026,40.00\n"
        + "Interest,16-01-2026,1.25\n"
        + "Withdrawal,17-01-2026,-5.00\n"
        + "Movement,18-01-2026,-2.50\n"
        + "Movement,19-01-2026,3.00\n"
    )
    preview = _preview(api_client, text, savings)
    assert preview.json()["can_apply"] is True
    applied = _apply(api_client, preview, savings)
    assert applied.status_code == 200, applied.content
    assert applied.json()["posted"] is True
    assert applied.json()["replayed"] is False
    rows = list(CashMovement.objects.exclude(movement_type=CashMovementType.MANUAL_DEPOSIT).order_by("movement_date"))
    assert [row.movement_type for row in rows] == [
        CashMovementType.SAVINGS_DEPOSIT,
        CashMovementType.SAVINGS_INTEREST,
        CashMovementType.SAVINGS_WITHDRAWAL,
        CashMovementType.SAVINGS_MOVEMENT,
        CashMovementType.SAVINGS_MOVEMENT,
    ]
    assert [row.movement_date for row in rows] == [
        date(2026, 1, 15),
        date(2026, 1, 16),
        date(2026, 1, 17),
        date(2026, 1, 18),
        date(2026, 1, 19),
    ]
    assert rows[0].amount == Decimal("40.0000")
    assert rows[0].direction == "CREDIT"
    assert classify_bank_cash_movement(rows[0], bank_included=True) == BankCashFlowKind.IGNORED
    assert classify_bank_cash_movement(rows[1], bank_included=True) == BankCashFlowKind.INCOME_RETURN
    assert classify_bank_cash_movement(rows[2], bank_included=True) == BankCashFlowKind.IGNORED
    savings.refresh_from_db()
    portfolio.refresh_from_db()
    assert savings.current_balance == Decimal("136.7500")
    assert savings.include_in_portfolio_value is True
    assert portfolio.cash_aware_enabled is True
    assert _contributions(api_client, portfolio) == before
    rejected = api_client.post(
        "/api/v1/cash-movements",
        {
            "bank_account_id": savings.id,
            "movement_type": "SAVINGS_DEPOSIT",
            "amount": "1.0000",
            "movement_date": "2026-01-20",
        },
        format="json",
    )
    assert rejected.status_code == 400


@pytest.mark.django_db
def test_repeated_rows_stay_distinct_and_overlaps_need_a_choice(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    savings = _savings(test_user, portfolio)
    first = HEADER + "Deposit,15-01-2026,10.00\nDeposit,15-01-2026,10.00\n"
    preview = _preview(api_client, first, savings)
    assert [row["occurrence_index"] for row in preview.json()["rows"]] == [1, 2]
    applied = _apply(api_client, preview, savings)
    assert applied.status_code == 200, applied.content
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_DEPOSIT).count() == 2
    assert SavingsStatementObservation.objects.count() == 2

    again = _preview(api_client, first, savings)
    assert again.json()["rows"][0]["outcome"] == "unchanged"
    assert again.json()["can_apply"] is True
    replay_file = _apply(api_client, again, savings)
    assert replay_file.status_code == 200
    assert replay_file.json()["posted"] is False
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_DEPOSIT).count() == 2
    assert SavingsStatementObservation.objects.count() == 2

    overlap = HEADER + "Deposit,15-01-2026,10.00\n"
    blocked = _preview(api_client, overlap, savings)
    assert blocked.json()["can_apply"] is False
    assert blocked.json()["rows"][0]["needs_occurrence_choice"] is True
    assert blocked.json()["rows"][0]["outcome"] == "ambiguous"
    assert _apply(api_client, blocked, savings).status_code == 409
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_DEPOSIT).count() == 2

    existing = _preview(
        api_client,
        overlap,
        savings,
        decisions=[{"source_row": 2, "occurrence": "existing"}],
    )
    assert existing.json()["can_apply"] is True
    assert existing.json()["rows"][0]["outcome"] == "unchanged"
    assert _apply(api_client, existing, savings).status_code == 200
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_DEPOSIT).count() == 2
    assert SavingsStatementObservation.objects.count() == 2

    extra_text = HEADER + "Deposit,15-01-2026,10.00\nInterest,16-01-2026,0.10\n"
    extra = _preview(
        api_client,
        extra_text,
        savings,
        decisions=[{"source_row": 2, "occurrence": "new"}],
    )
    assert extra.json()["rows"][0]["outcome"] == "new"
    assert extra.json()["can_apply"] is True
    assert _apply(api_client, extra, savings).status_code == 200
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_DEPOSIT).count() == 3
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_INTEREST).count() == 1
    assert SavingsStatementObservation.objects.filter(bank_account=savings).count() == 4


@pytest.mark.django_db
def test_broker_match_supports_either_arrival_order_without_a_guess(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user, cash_aware=False)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 6, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100.0000"),
    )
    savings = _savings(test_user, portfolio)
    transfer = api_client.post(
        "/api/v1/cash/broker-savings-transfers",
        {
            "portfolio_id": portfolio.id,
            "bank_account_id": savings.id,
            "date": "2026-06-15",
            "currency": "EUR",
            "amount": "40.0000",
            "request_key": "savings-statement-90",
            "direction": "BROKER_TO_SAVINGS",
        },
        format="json",
    )
    assert transfer.status_code == 201, transfer.content
    before = CashMovement.objects.count()
    text = HEADER + "Deposit,20-06-2026,40.00\n"
    waiting = _preview(api_client, text, savings)
    row = waiting.json()["rows"][0]
    assert row["needs_broker_choice"] is True
    assert row["outcome"] == "ambiguous"
    assert waiting.json()["can_apply"] is False
    assert [item["kind"] for item in row["broker_candidates"]] == ["broker_savings_transfer"]
    assert _apply(api_client, waiting, savings).status_code == 409
    assert CashMovement.objects.count() == before

    linked = _preview(
        api_client,
        text,
        savings,
        decisions=[{"source_row": 2, "broker_savings_transfer_id": transfer.json()["id"]}],
    )
    assert linked.json()["rows"][0]["outcome"] == "linked"
    assert linked.json()["can_apply"] is True
    applied = _apply(api_client, linked, savings)
    assert applied.status_code == 200, applied.content
    assert applied.json()["posted"] is False
    assert applied.json()["created_movement_ids"] == []
    assert CashMovement.objects.count() == before
    assert SavingsStatementBrokerLink.objects.count() == 1
    savings.refresh_from_db()
    assert savings.current_balance == Decimal("40.0000")
    assert savings.include_in_portfolio_value is True

    later = _savings(test_user, portfolio, name="Later Tagesgeld", account_number="TG-90B")
    create_manual_cash_movement(
        test_user,
        bank_account_id=later.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("10.0000"),
        movement_date=date(2026, 1, 1),
        portfolio_id=portfolio.id,
    )
    first_text = HEADER + "Deposit,02-02-2026,7.00\n"
    first = _apply(api_client, _preview(api_client, first_text, later), later)
    assert first.status_code == 200, first.content
    assert first.json()["posted"] is True
    observation_id = first.json()["observation_ids"][0]
    entry = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 2, 3),
        currency="EUR",
        entry_type=CashEntryType.TRANSFER_OUT,
        amount=Decimal("-7.0000"),
    )
    movements = CashMovement.objects.filter(bank_account=later).count()
    link = api_client.post(
        LINK,
        {"observation_id": observation_id, "broker_ledger_entry_id": entry.id},
        format="json",
    )
    assert link.status_code == 200, link.content
    assert link.json()["posted"] is False
    assert link.json()["created_movement_ids"] == []
    assert CashMovement.objects.filter(bank_account=later).count() == movements
    replay = api_client.post(
        LINK,
        {"observation_id": observation_id, "broker_ledger_entry_id": entry.id},
        format="json",
    )
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert CashMovement.objects.filter(bank_account=later).count() == movements

    broker_only = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 3, 1),
        currency="EUR",
        entry_type=CashEntryType.TRANSFER_OUT,
        amount=Decimal("-8.0000"),
    )
    outgoing = HEADER + "Deposit,02-03-2026,8.00\n"
    unresolved = _preview(api_client, outgoing, later)
    assert unresolved.json()["can_apply"] is False
    chosen = _preview(
        api_client,
        outgoing,
        later,
        decisions=[{"source_row": 2, "broker_ledger_entry_id": broker_only.id}],
    )
    posted = _apply(api_client, chosen, later)
    assert posted.status_code == 200, posted.content
    assert posted.json()["created_movement_ids"]
    created = CashMovement.objects.get(pk=posted.json()["created_movement_ids"][0])
    assert created.movement_type == CashMovementType.SAVINGS_DEPOSIT
    assert created.amount == Decimal("8.0000")
    assert SavingsStatementBrokerLink.objects.filter(broker_ledger_entry=broker_only).count() == 1
    assert CashLedgerEntry.objects.filter(pk=broker_only.id).count() == 1


@pytest.mark.django_db
def test_apply_is_atomic_idempotent_and_rejects_stale_or_rebound_previews(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user)
    savings = _savings(test_user, portfolio)
    other = _savings(test_user, portfolio, name="Other", account_number="TG-OTHER")
    text = HEADER + "Withdrawal,16-01-2026,-3.00\n"
    preview = _preview(api_client, text, savings)
    assert preview.json()["can_apply"] is False
    blocked = _apply(api_client, preview, savings)
    assert blocked.status_code == 409
    assert CashMovement.objects.count() == 0
    assert SavingsStatementProposal.objects.get(pk=preview.json()["proposal_id"]).status == "OPEN"

    funded = HEADER + "Deposit,15-01-2026,12.00\n"
    ready = _preview(api_client, funded, savings)
    rebound = _apply(api_client, ready, other)
    assert rebound.status_code == 409
    assert rebound.json()["code"] == "binding_changed"
    BankAccount.objects.filter(pk=savings.id).update(currency="USD")
    changed = _apply(api_client, ready, savings)
    assert changed.status_code == 409
    assert changed.json()["code"] == "currency_changed"
    BankAccount.objects.filter(pk=savings.id).update(currency="EUR")
    create_manual_cash_movement(
        test_user,
        bank_account_id=savings.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("1.0000"),
        movement_date=date(2026, 1, 2),
        portfolio_id=portfolio.id,
    )
    stale = _apply(api_client, ready, savings)
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_proposal"
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_DEPOSIT).count() == 0

    fresh = _preview(api_client, funded, savings)
    first = _apply(api_client, fresh, savings)
    assert first.status_code == 200, first.content
    second = _apply(api_client, fresh, savings)
    assert second.status_code == 200
    assert second.json()["replayed"] is True
    assert second.json()["posted"] is False
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_DEPOSIT).count() == 1

    outsider = APIClient()
    user = get_user_model().objects.create_user("outsider", "outsider@example.com", "pass")
    outsider.force_authenticate(user=user)
    stolen = outsider.post(
        APPLY,
        {
            "proposal_id": fresh.json()["proposal_id"],
            "bank_account_id": savings.id,
            "currency": "EUR",
            "revision": 1,
        },
        format="json",
    )
    assert stolen.status_code == 404
    assert b"Deposit" not in stolen.content


@pytest.mark.django_db
def test_generic_csv_and_broker_transfer_paths_do_not_post_statement_rows(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user, cash_aware=False)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 6, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100.0000"),
    )
    savings = _savings(test_user, portfolio)
    text = HEADER + "Deposit,15-01-2026,9.00\n"
    generic = api_client.post(
        f"/api/v1/transactions/import-csv?portfolio_id={portfolio.id}",
        {"file": _file(text)},
        format="multipart",
    )
    assert generic.status_code in {200, 400}
    assert CashMovement.objects.count() == 0
    assert Transaction.objects.count() == 0
    broker = api_client.post(
        "/api/v1/cash/broker-savings-transfers",
        {
            "portfolio_id": portfolio.id,
            "bank_account_id": savings.id,
            "date": "2026-06-15",
            "currency": "EUR",
            "amount": "9.0000",
            "request_key": "still-a-broker-transfer",
            "direction": "BROKER_TO_SAVINGS",
        },
        format="json",
    )
    assert broker.status_code == 201, broker.content
    assert CashMovement.objects.get().movement_type == CashMovementType.TRANSFER_IN
    assert BrokerSavingsTransfer.objects.count() == 1
    assert Portfolio.objects.get(pk=portfolio.id).cash_aware_enabled is False


def _broker_pair(api_client, portfolio, savings, amount, key):
    response = api_client.post(
        "/api/v1/cash/broker-savings-transfers",
        {
            "portfolio_id": portfolio.id,
            "bank_account_id": savings.id,
            "date": "2026-06-15",
            "currency": "EUR",
            "amount": amount,
            "request_key": key,
            "direction": "BROKER_TO_SAVINGS",
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    return BrokerSavingsTransfer.objects.get(pk=response.json()["id"])


@pytest.mark.django_db
def test_one_outgoing_leg_has_one_savings_claim_and_rejects_aliases(api_client, seeded, test_user):
    from transactions.models import BrokerImportComponent, BrokerTradeImportProposal, BrokerTransferLink

    portfolio = _portfolio(test_user, cash_aware=False)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 6, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("200.0000"),
    )
    savings = _savings(test_user, portfolio)
    other = _savings(test_user, portfolio, name="Other Tagesgeld", account_number="TG-90-OTHER")
    transfer = _broker_pair(api_client, portfolio, savings, "40.0000", "one-claim-90")
    cash_before = CashMovement.objects.count()
    broker_before = CashLedgerEntry.objects.count()
    text = HEADER + "Deposit,20-06-2026,40.00\nDeposit,21-06-2026,40.00\n"
    both = _preview(
        api_client,
        text,
        savings,
        decisions=[
            {"source_row": 2, "broker_savings_transfer_id": transfer.id},
            {"source_row": 3, "broker_ledger_entry_id": transfer.broker_ledger_entry_id},
        ],
    )
    assert both.json()["can_apply"] is False
    assert both.json()["rows"][0]["outcome"] == "linked"
    assert both.json()["rows"][1]["outcome"] == "rejected"
    assert _apply(api_client, both, savings).status_code == 409
    assert CashMovement.objects.count() == cash_before
    assert SavingsStatementBrokerLink.objects.count() == 0

    chosen = _preview(
        api_client,
        HEADER + "Deposit,20-06-2026,40.00\n",
        savings,
        decisions=[{"source_row": 2, "broker_ledger_entry_id": transfer.broker_ledger_entry_id}],
    )
    assert chosen.json()["rows"][0]["outcome"] == "linked"
    assert [item["id"] for item in chosen.json()["rows"][0]["broker_candidates"]] == [transfer.id]
    applied = _apply(api_client, chosen, savings)
    assert applied.status_code == 200, applied.content
    assert applied.json()["posted"] is False
    assert applied.json()["created_movement_ids"] == []
    assert SavingsStatementBrokerLink.objects.count() == 1
    link = SavingsStatementBrokerLink.objects.get()
    assert link.broker_savings_transfer_id == transfer.id
    assert link.broker_ledger_entry_id == transfer.broker_ledger_entry_id
    replay = api_client.post(
        LINK,
        {
            "observation_id": applied.json()["observation_ids"][0],
            "broker_savings_transfer_id": transfer.id,
        },
        format="json",
    )
    assert replay.status_code == 200, replay.content
    assert replay.json()["replayed"] is True
    assert replay.json()["posted"] is False
    assert replay.json()["created_movement_ids"] == []
    assert SavingsStatementBrokerLink.objects.count() == 1
    assert CashMovement.objects.count() == cash_before
    assert CashLedgerEntry.objects.count() == broker_before

    second = _apply(
        api_client,
        _preview(
            api_client,
            HEADER + "Deposit,21-06-2026,40.00\n",
            savings,
            decisions=[{"source_row": 2, "occurrence": "new", "unlinked": True}],
        ),
        savings,
    )
    assert second.status_code == 200, second.content
    duplicate = api_client.post(
        LINK,
        {
            "observation_id": second.json()["observation_ids"][0],
            "broker_ledger_entry_id": transfer.broker_ledger_entry_id,
        },
        format="json",
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "already_linked"
    assert SavingsStatementBrokerLink.objects.count() == 1
    assert CashMovement.objects.filter(bank_account=savings).count() == cash_before + 1

    elsewhere = _apply(
        api_client,
        _preview(api_client, HEADER + "Deposit,22-06-2026,40.00\n", other),
        other,
    )
    assert elsewhere.status_code == 200, elsewhere.content
    wrong_account = api_client.post(
        LINK,
        {
            "observation_id": elsewhere.json()["observation_ids"][0],
            "broker_savings_transfer_id": transfer.id,
        },
        format="json",
    )
    assert wrong_account.status_code == 409
    wrong_entry = api_client.post(
        LINK,
        {
            "observation_id": elsewhere.json()["observation_ids"][0],
            "broker_ledger_entry_id": transfer.broker_ledger_entry_id,
        },
        format="json",
    )
    assert wrong_entry.status_code == 409
    assert SavingsStatementBrokerLink.objects.count() == 1
    other_cash = CashMovement.objects.filter(bank_account=other).count()

    out_entry = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 7, 1),
        currency="EUR",
        entry_type=CashEntryType.TRANSFER_OUT,
        amount=Decimal("-15.0000"),
    )
    in_entry = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 7, 2),
        currency="EUR",
        entry_type=CashEntryType.TRANSFER_IN,
        amount=Decimal("15.0000"),
    )
    proposal = BrokerTradeImportProposal.objects.create(
        user=test_user,
        portfolio=portfolio,
        file_sha256="a" * 64,
        history_digest="b" * 64,
        plan_digest="c" * 64,
        source_text="synthetic",
        status="APPLIED",
    )
    outgoing = BrokerImportComponent.objects.create(
        portfolio=portfolio,
        proposal=proposal,
        provider_reference="R-OUT-90",
        component_role="TRANSFER_OUT",
        content_digest="d" * 64,
        source_row=2,
        source_line="out",
        normalized_json={},
        ledger_entry=out_entry,
    )
    incoming = BrokerImportComponent.objects.create(
        portfolio=portfolio,
        proposal=proposal,
        provider_reference="R-IN-90",
        component_role="TRANSFER_IN",
        content_digest="e" * 64,
        source_row=3,
        source_line="in",
        normalized_json={},
        ledger_entry=in_entry,
    )
    BrokerTransferLink.objects.create(
        user=test_user,
        outgoing_component=outgoing,
        incoming_component=incoming,
    )
    matched_preview = _preview(api_client, HEADER + "Deposit,03-07-2026,15.00\n", other)
    assert matched_preview.json()["rows"][0]["broker_candidates"] == []
    assert matched_preview.json()["rows"][0]["needs_broker_choice"] is False
    posted = _apply(api_client, matched_preview, other)
    assert posted.status_code == 200, posted.content
    refused = api_client.post(
        LINK,
        {
            "observation_id": posted.json()["observation_ids"][0],
            "broker_ledger_entry_id": out_entry.id,
        },
        format="json",
    )
    assert refused.status_code == 409
    assert "broker counterpart" in refused.json()["detail"]
    assert SavingsStatementBrokerLink.objects.filter(broker_ledger_entry=out_entry).count() == 0
    assert CashMovement.objects.filter(bank_account=other).count() == other_cash + 1
    listed = api_client.get(f"/api/v1/savings-statement-import/observations?bank_account_id={other.id}")
    assert listed.status_code == 200
    ids = {row["observation_id"] for row in listed.json()["rows"]}
    assert posted.json()["observation_ids"][0] in ids
    assert all(row["broker_candidates"] == [] or row["observation_id"] != posted.json()["observation_ids"][0] for row in listed.json()["rows"])


def _current_value(api_client, portfolio):
    return api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": portfolio.id,
            "display_currency": "EUR",
            "include_timeseries": "false",
        },
    ).json()["current_value"]


def _statement_deposit(api_client, savings, text):
    preview = _preview(api_client, text, savings)
    assert preview.status_code == 200, preview.content
    assert preview.json()["can_apply"] is True
    applied = _apply(api_client, preview, savings)
    assert applied.status_code == 200, applied.content
    return applied.json()


@pytest.mark.django_db
def test_savings_first_transfer_reuses_one_deposit_in_current_value(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user, cash_aware=True)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 6, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100.0000"),
    )
    savings = _savings(test_user, portfolio)
    before = _current_value(api_client, portfolio)
    applied = _statement_deposit(api_client, savings, HEADER + "Deposit,10-06-2026,40.00\n")
    deposit = CashMovement.objects.get(movement_type=CashMovementType.SAVINGS_DEPOSIT)
    evidence = (
        deposit.movement_date,
        deposit.movement_type,
        deposit.amount,
        deposit.source,
        deposit.description,
    )
    assert _current_value(api_client, portfolio) == pytest.approx(before + 40)

    created = api_client.post(
        "/api/v1/cash/broker-savings-transfers",
        {
            "portfolio_id": portfolio.id,
            "bank_account_id": savings.id,
            "date": "2026-06-15",
            "currency": "EUR",
            "amount": "40.0000",
            "request_key": "savings-first-90",
            "direction": "BROKER_TO_SAVINGS",
            "savings_observation_id": applied["observation_ids"][0],
        },
        format="json",
    )
    assert created.status_code == 201, created.content
    body = created.json()
    assert body["savings_credit"] == "existing_statement_deposit"
    assert body["counts_as_external_contribution"] is False
    assert body["bank_movement_id"] == deposit.id
    savings_leg = next(leg for leg in body["legs"] if leg["ledger"] == "savings")
    broker_leg = next(leg for leg in body["legs"] if leg["ledger"] == "broker")
    assert savings_leg["date"] == "2026-06-10"
    assert savings_leg["movement_type"] == CashMovementType.SAVINGS_DEPOSIT
    assert broker_leg["date"] == "2026-06-15"
    assert broker_leg["amount"] == pytest.approx(-40)
    assert CashMovement.objects.filter(movement_type=CashMovementType.TRANSFER_IN).count() == 0
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_DEPOSIT).count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).count() == 1
    deposit.refresh_from_db()
    assert (
        deposit.movement_date,
        deposit.movement_type,
        deposit.amount,
        deposit.source,
        deposit.description,
    ) == evidence
    link = SavingsStatementBrokerLink.objects.get()
    assert link.observation_id == applied["observation_ids"][0]
    assert link.broker_ledger_entry_id == body["broker_ledger_entry_id"]
    assert link.broker_savings_transfer_id == body["id"]
    assert _current_value(api_client, portfolio) == pytest.approx(before)
    contributions = api_client.get(
        "/api/v1/portfolio/net-contributions",
        {"portfolio_id": portfolio.id, "display_currency": "EUR"},
    ).json()
    assert contributions["net_contributions"] == pytest.approx(100)

    replay = api_client.post(
        "/api/v1/cash/broker-savings-transfers",
        {
            "portfolio_id": portfolio.id,
            "bank_account_id": savings.id,
            "date": "2026-06-15",
            "currency": "EUR",
            "amount": "40.0000",
            "request_key": "savings-first-90",
            "direction": "BROKER_TO_SAVINGS",
            "savings_observation_id": applied["observation_ids"][0],
        },
        format="json",
    )
    assert replay.status_code == 200, replay.content
    assert replay.json()["replayed"] is True
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).count() == 1

    duplicate = api_client.post(
        "/api/v1/cash/broker-savings-transfers",
        {
            "portfolio_id": portfolio.id,
            "bank_account_id": savings.id,
            "date": "2026-06-15",
            "currency": "EUR",
            "amount": "40.0000",
            "request_key": "savings-first-90-again",
            "direction": "BROKER_TO_SAVINGS",
            "savings_observation_id": applied["observation_ids"][0],
        },
        format="json",
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "already_linked"
    assert CashMovement.objects.count() == 1
    assert _current_value(api_client, portfolio) == pytest.approx(before)


@pytest.mark.django_db
def test_link_refuses_a_deposit_and_transfer_that_are_already_both_posted(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user, cash_aware=True)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 6, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100.0000"),
    )
    savings = _savings(test_user, portfolio, account_number="TG-90-BOTH")
    applied = _statement_deposit(api_client, savings, HEADER + "Deposit,10-06-2026,40.00\n")
    ordinary = api_client.post(
        "/api/v1/cash/broker-savings-transfers",
        {
            "portfolio_id": portfolio.id,
            "bank_account_id": savings.id,
            "date": "2026-06-15",
            "currency": "EUR",
            "amount": "40.0000",
            "request_key": "ordinary-after-statement",
            "direction": "BROKER_TO_SAVINGS",
        },
        format="json",
    )
    assert ordinary.status_code == 201, ordinary.content
    assert ordinary.json()["savings_credit"] == "new_transfer_in"
    inflated = _current_value(api_client, portfolio)
    movements = CashMovement.objects.count()
    entries = CashLedgerEntry.objects.count()
    refused = api_client.post(
        LINK,
        {
            "observation_id": applied["observation_ids"][0],
            "broker_savings_transfer_id": ordinary.json()["id"],
        },
        format="json",
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "both_already_posted"
    assert "already both posted" in refused.json()["detail"]
    assert "later" in refused.json()["detail"]
    assert SavingsStatementBrokerLink.objects.count() == 0
    assert CashMovement.objects.count() == movements
    assert CashLedgerEntry.objects.count() == entries
    assert _current_value(api_client, portfolio) == pytest.approx(inflated)
    assert inflated == pytest.approx(140)
