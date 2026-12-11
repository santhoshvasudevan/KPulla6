"""Authenticated historical statement correction preview and apply (#94)."""

import io
import json
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import transaction as db_transaction
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from cash.services import InsufficientCashError, historical_cash_ledger_entries
from market_data.models import Asset, AssetType
from debt.bank_ledger_services import create_cash_movement, create_manual_cash_movement
from debt.models import (
    CashMovement,
    CashMovementDirection,
    CashMovementSource,
    CashMovementType,
    SavingsStatementBrokerLink,
    SavingsStatementObservation,
    SavingsStatementProposal,
)
from debt.services import create_bank_account
from portfolios.models import Portfolio
from portfolios.net_contributions_service import (
    _effective_bank_movements,
    _effective_broker_entries,
)
from transactions.models import (
    BrokerImportComponent,
    BrokerTradeImportProposal,
    StatementCorrectionEffect,
    Transaction,
    TransactionType,
)
from transactions.cash_settlement import sync_stock_settlement
from transactions.services import AppliedBrokerImportError, create_transaction, update_transaction

PREVIEW = "/api/v1/statement-corrections/preview"
APPLY = "/api/v1/statement-corrections/apply"


def _user(name):
    return get_user_model().objects.create_user(
        username=name,
        email=f"{name}@example.com",
        password="synthetic",
    )


def _portfolio(user, name, *, default=False):
    return Portfolio.objects.create(
        user=user,
        name=name,
        base_currency="EUR",
        is_default=default,
        is_active=True,
        cash_aware_enabled=True,
    )


def _proposal(user, portfolio, model, **extra):
    payload = dict(
        user=user,
        revision=1,
        file_sha256="a" * 64,
        history_digest="b" * 64,
        plan_digest="c" * 64,
        source_text="synthetic source",
    )
    payload.update(extra)
    if model is BrokerTradeImportProposal:
        payload["portfolio"] = portfolio
        payload["status"] = BrokerTradeImportProposal.Status.APPLIED
    else:
        payload["status"] = SavingsStatementProposal.Status.APPLIED
    return model.objects.create(**payload)


def _component(portfolio, proposal, reference, role, normalized, **links):
    return BrokerImportComponent.objects.create(
        portfolio=portfolio,
        proposal=proposal,
        provider_reference=reference,
        component_role=role,
        content_digest=("d" + reference)[:64].ljust(64, "0"),
        source_row=links.pop("source_row", 2),
        source_line=f"source {reference}",
        normalized_json=normalized,
        **links,
    )


def _books():
    user = _user("statement-owner")
    other = _user("statement-other")
    portfolio = _portfolio(user, "Scalablefolio", default=True)
    elsewhere = _portfolio(user, "Elsewhere")
    estimated = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2024, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000.0000"),
        note="estimated funding",
    )
    buy = create_transaction(
        user,
        validated_data={
            "portfolio_id": portfolio.id,
            "type": TransactionType.BUY,
            "asset_symbol": "SAP.DE",
            "date": date(2024, 1, 2),
            "quantity": Decimal("10"),
            "price_per_share": Decimal("100"),
            "fees": Decimal("0"),
            "currency": "EUR",
        },
    )
    source_cash = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2024, 3, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000.0000"),
        note="source funding",
    )
    transfer = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2024, 3, 1),
        currency="EUR",
        entry_type=CashEntryType.TRANSFER_OUT,
        amount=Decimal("-200.0000"),
        note="to savings",
    )
    broker_proposal = _proposal(user, portfolio, BrokerTradeImportProposal)
    source_component = _component(
        portfolio,
        broker_proposal,
        "R-DEP",
        "CASH_DEPOSIT",
        {
            "role": "CASH_DEPOSIT",
            "status": "executed",
            "action": "deposit",
            "date": "2024-03-01",
            "posted": "1000.0000",
            "currency": "EUR",
            "reference": "R-DEP",
        },
        ledger_entry=source_cash,
        source_row=2,
    )
    retained = _component(
        portfolio,
        broker_proposal,
        "R-KEEP",
        "CASH_DEPOSIT",
        {
            "role": "CASH_DEPOSIT",
            "status": "executed",
            "action": "deposit",
            "date": "2024-03-15",
            "posted": "50.0000",
            "currency": "EUR",
            "reference": "R-KEEP",
        },
        source_row=3,
    )
    security = _component(
        portfolio,
        broker_proposal,
        "R-BUY",
        "SECURITY_MOVEMENT",
        {
            "role": "SECURITY_MOVEMENT",
            "status": "executed",
            "action": "BUY",
            "asset_symbol": "SAP.DE",
            "date": "2024-03-02",
            "quantity": "8.00000000",
            "price": "100.000000",
            "fee": "0.0000",
            "tax": "0.0000",
            "currency": "EUR",
            "reference": "R-BUY",
        },
        source_row=4,
    )
    fee = _component(
        portfolio,
        broker_proposal,
        "R-FEE",
        "FEE",
        {"role": "FEE", "status": "executed", "action": "fee"},
        source_row=5,
    )
    account = create_bank_account(
        user,
        name="Tagesgeld",
        institution_name="Scalable",
        account_number="TG-94",
        currency="EUR",
        portfolio_id=portfolio.id,
        include_in_portfolio_value=True,
    )
    estimated_savings = create_manual_cash_movement(
        user,
        bank_account_id=account.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("200.0000"),
        movement_date=date(2024, 1, 1),
        portfolio_id=portfolio.id,
        description="estimated savings funding",
    )
    statement_savings = create_cash_movement(
        user,
        bank_account_id=account.id,
        movement_type=CashMovementType.SAVINGS_DEPOSIT,
        amount=Decimal("200.0000"),
        movement_date=date(2024, 3, 1),
        direction=CashMovementDirection.CREDIT,
        portfolio_id=portfolio.id,
        description="Savings statement deposit",
        source=CashMovementSource.SYSTEM,
    )
    savings_proposal = _proposal(
        user,
        portfolio,
        SavingsStatementProposal,
        bank_account=account,
        currency="EUR",
    )
    observation = SavingsStatementObservation.objects.create(
        user=user,
        bank_account=account,
        proposal=savings_proposal,
        source_row=2,
        source_line="Deposit,01-03-2024,200.00",
        statement_type="Deposit",
        normalized_type="deposit",
        movement_date=date(2024, 3, 1),
        signed_amount=Decimal("200.0000"),
        currency="EUR",
        occurrence_index=1,
        movement=statement_savings,
        posted=True,
    )
    SavingsStatementBrokerLink.objects.create(
        user=user,
        observation=observation,
        broker_ledger_entry=transfer,
    )
    other_buy = create_transaction(
        user,
        validated_data={
            "portfolio_id": portfolio.id,
            "type": TransactionType.BUY,
            "asset_symbol": "MSFT",
            "date": date(2024, 3, 20),
            "quantity": Decimal("1"),
            "price_per_share": Decimal("1"),
            "fees": Decimal("0"),
            "currency": "EUR",
        },
    )
    untouched = CashLedgerEntry.objects.create(
        portfolio=elsewhere,
        date=date(2024, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("25.0000"),
    )
    return {
        "user": user,
        "other": other,
        "portfolio": portfolio,
        "elsewhere": elsewhere,
        "estimated": estimated,
        "buy": buy,
        "source_cash": source_cash,
        "source_component": source_component,
        "retained": retained,
        "security": security,
        "fee": fee,
        "account": account,
        "estimated_savings": estimated_savings,
        "statement_savings": statement_savings,
        "observation": observation,
        "other_buy": other_buy,
        "untouched": untouched,
        "transfer": transfer,
    }


def _rows(books):
    return [
        {
            "action": "replace_estimated_funding",
            "estimated_account": "broker",
            "estimated_id": books["estimated"].id,
            "source_kind": "broker_component",
            "source_id": books["source_component"].id,
        },
        {
            "action": "replace_estimated_funding",
            "estimated_account": "savings",
            "estimated_id": books["estimated_savings"].id,
            "source_kind": "savings_observation",
            "source_id": books["observation"].id,
        },
        {
            "action": "correct_investment",
            "transaction_id": books["buy"].id,
            "source_kind": "broker_component",
            "source_id": books["security"].id,
        },
        {
            "action": "post_retained_source",
            "source_kind": "broker_component",
            "source_id": books["retained"].id,
        },
    ]


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _preview(client, books, rows=None, reason="Replace estimated funding with the statements"):
    return client.post(
        PREVIEW,
        {
            "portfolio_id": books["portfolio"].id,
            "reason": reason,
            "rows": _rows(books) if rows is None else rows,
        },
        format="json",
    )


@pytest.mark.django_db
def test_composite_correction_replaces_estimates_and_keeps_source_history():
    books = _books()
    client = _client(books["user"])
    preview = _preview(client, books)
    assert preview.status_code == 200, preview.json()
    body = preview.json()
    assert body["posted"] is False
    assert body["can_apply"] is True
    effects = {row["effect"] for row in body["rows"]}
    assert effects == {"supersession", "edit", "addition"}
    assert {row["mechanism"] for row in body["rows"]} >= {"reversal", "settlement_sync", "source_post"}
    broker_row = next(row for row in body["rows"] if row["source"]["id"] == books["source_component"].id)
    assert broker_row["source"]["provider_reference"] == "R-DEP"
    assert broker_row["before"]["estimated"]["date"] == "2024-01-01"
    assert broker_row["after"]["estimated_effective"] is False
    assert broker_row["after"]["source_effective"] is True
    assert broker_row["cash_effects"][0]["date"] == "2024-01-01"
    trade_row = next(row for row in body["rows"] if row["effect"] == "edit")
    assert trade_row["quantity_effects"][0]["date"] == "2024-01-02"
    assert trade_row["quantity_effects"][1]["after_quantity"].startswith("8")
    assert CashLedgerEntry.objects.filter(is_reversal=True).count() == 0

    applied = client.post(
        APPLY,
        {
            "proposal_id": body["proposal_id"],
            "portfolio_id": books["portfolio"].id,
            "revision": body["revision"],
        },
        format="json",
    )
    assert applied.status_code == 200, applied.json()
    assert applied.json()["posted"] is True
    assert applied.json()["replayed"] is False

    books["estimated"].refresh_from_db()
    reversal = CashLedgerEntry.objects.get(reverses=books["estimated"], is_reversal=True)
    assert reversal.date == date(2024, 1, 1)
    assert reversal.amount == Decimal("-1000.0000")
    assert books["estimated"].reversal_reason == "" or reversal.reversal_reason
    assert "Replace estimated funding" in reversal.reversal_reason
    effective = historical_cash_ledger_entries(list(CashLedgerEntry.objects.filter(portfolio=books["portfolio"])))
    effective_ids = {entry.id for entry in effective}
    assert books["estimated"].id not in effective_ids
    assert reversal.id not in effective_ids
    assert books["source_cash"].id in effective_ids
    contributions = _effective_broker_entries(list(CashLedgerEntry.objects.filter(portfolio=books["portfolio"])))
    assert books["estimated"].id not in {entry.id for entry in contributions}
    assert books["source_cash"].id in {entry.id for entry in contributions}

    books["buy"].refresh_from_db()
    assert books["buy"].date == date(2024, 3, 2)
    assert books["buy"].quantity == Decimal("8")
    settlement = CashLedgerEntry.objects.get(
        linked_transaction=books["buy"], entry_type=CashEntryType.BUY_SETTLEMENT
    )
    assert settlement.date == date(2024, 3, 2)
    assert settlement.amount == Decimal("-800.0000")
    assert not CashLedgerEntry.objects.filter(
        linked_transaction=books["buy"], date=date(2024, 1, 2)
    ).exists()
    books["security"].refresh_from_db()
    assert books["security"].transaction_id == books["buy"].id

    books["retained"].refresh_from_db()
    assert books["retained"].ledger_entry.amount == Decimal("50.0000")
    assert books["retained"].ledger_entry.date == date(2024, 3, 15)

    savings_reversal = CashMovement.objects.get(reverses=books["estimated_savings"], is_reversal=True)
    assert savings_reversal.movement_date == date(2024, 1, 1)
    bank_effective = _effective_bank_movements(
        list(CashMovement.objects.filter(bank_account=books["account"]))
    )
    bank_ids = {movement.id for movement in bank_effective}
    assert books["estimated_savings"].id not in bank_ids
    assert books["statement_savings"].id in bank_ids
    assert books["statement_savings"].movement_type == CashMovementType.SAVINGS_DEPOSIT

    books["untouched"].refresh_from_db()
    assert books["untouched"].amount == Decimal("25.0000")
    assert not CashLedgerEntry.objects.filter(portfolio=books["elsewhere"], is_reversal=True).exists()
    books["other_buy"].refresh_from_db()
    assert books["other_buy"].date == date(2024, 3, 20)
    update_transaction(
        books["user"],
        books["other_buy"].id,
        validated_data={"date": date(2024, 3, 21)},
        update_portfolio=False,
    )
    with pytest.raises(AppliedBrokerImportError):
        update_transaction(
            books["user"],
            books["buy"].id,
            validated_data={"date": date(2024, 3, 3)},
            update_portfolio=False,
        )

    replay = client.post(
        APPLY,
        {
            "proposal_id": body["proposal_id"],
            "portfolio_id": books["portfolio"].id,
            "revision": body["revision"],
        },
        format="json",
    )
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert replay.json()["posted"] is False
    assert CashLedgerEntry.objects.filter(reverses=books["estimated"]).count() == 1
    assert StatementCorrectionEffect.objects.filter(proposal_id=body["proposal_id"]).count() == 4

    report = client.get(f"/api/v1/statement-corrections/{body['proposal_id']}")
    assert report.status_code == 200
    recorded = report.json()["effects"]
    assert recorded[0]["source_identity"]
    assert recorded[0]["before"]
    assert recorded[0]["recorded_at"]
    assert report.json()["actor_user_id"] == books["user"].id


@pytest.mark.django_db
def test_unprovable_rows_explain_the_rejection_and_apply_writes_nothing():
    books = _books()
    client = _client(books["user"])
    settlement = CashLedgerEntry.objects.get(linked_transaction=books["buy"])
    other_trade = create_transaction(
        books["user"],
        validated_data={
            "portfolio_id": books["portfolio"].id,
            "type": TransactionType.BUY,
            "asset_symbol": "SAP.DE",
            "date": date(2024, 3, 10),
            "quantity": Decimal("1"),
            "price_per_share": Decimal("1"),
            "fees": Decimal("0"),
            "currency": "EUR",
        },
    )
    books["security"].transaction = other_trade
    books["security"].save(update_fields=["transaction"])
    preview = _preview(
        client,
        books,
        rows=[
            {
                "action": "replace_estimated_funding",
                "estimated_account": "broker",
                "estimated_id": books["estimated"].id,
                "source_id": books["source_component"].id,
                "amount": "5",
            },
            {
                "action": "replace_estimated_funding",
                "estimated_account": "broker",
                "estimated_id": settlement.id,
                "source_id": books["source_component"].id,
            },
            {
                "action": "replace_estimated_funding",
                "estimated_account": "broker",
                "estimated_id": books["estimated"].id,
                "source_id": books["fee"].id,
            },
            {
                "action": "correct_investment",
                "transaction_id": books["buy"].id,
                "source_id": books["security"].id,
            },
            {
                "action": "replace_estimated_funding",
                "estimated_account": "savings",
                "estimated_id": books["estimated_savings"].id,
                "source_id": 999999,
            },
            {"action": "rewrite_ledger", "estimated_id": books["estimated"].id},
        ],
    )
    assert preview.status_code == 200, preview.json()
    body = preview.json()
    assert body["can_apply"] is False
    reasons = [row["reason"] for row in body["rows"]]
    assert any("invent" in reason for reason in reasons)
    assert any("Protected settlement" in reason for reason in reasons)
    assert any("not a deposit" in reason for reason in reasons)
    assert any("different trade" in reason for reason in reasons)
    assert any("No savings source observation" in reason for reason in reasons)
    assert any("Unsupported correction" in reason for reason in reasons)
    applied = client.post(
        APPLY,
        {
            "proposal_id": body["proposal_id"],
            "portfolio_id": books["portfolio"].id,
            "revision": body["revision"],
        },
        format="json",
    )
    assert applied.status_code == 409
    assert CashLedgerEntry.objects.filter(is_reversal=True).count() == 0
    books["buy"].refresh_from_db()
    assert books["buy"].date == date(2024, 1, 2)


@pytest.mark.django_db
def test_stale_history_scope_and_owner_leave_records_unchanged():
    books = _books()
    client = _client(books["user"])
    preview = _preview(client, books)
    body = preview.json()
    CashLedgerEntry.objects.create(
        portfolio=books["portfolio"],
        date=date(2024, 4, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1.0000"),
    )
    stale = client.post(
        APPLY,
        {
            "proposal_id": body["proposal_id"],
            "portfolio_id": books["portfolio"].id,
            "revision": body["revision"],
        },
        format="json",
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_proposal"
    assert CashLedgerEntry.objects.filter(is_reversal=True).count() == 0

    fresh = _preview(client, books)
    books["account"].portfolio = books["elsewhere"]
    books["account"].save(update_fields=["portfolio", "updated_at"])
    moved = client.post(
        APPLY,
        {
            "proposal_id": fresh.json()["proposal_id"],
            "portfolio_id": books["portfolio"].id,
            "revision": fresh.json()["revision"],
        },
        format="json",
    )
    assert moved.status_code == 409
    assert moved.json()["code"] == "stale_proposal"

    rebound = client.post(
        APPLY,
        {
            "proposal_id": fresh.json()["proposal_id"],
            "portfolio_id": books["elsewhere"].id,
            "revision": fresh.json()["revision"],
        },
        format="json",
    )
    assert rebound.status_code == 409
    assert rebound.json()["code"] == "binding_changed"

    outsider = _client(books["other"])
    hidden = outsider.post(
        APPLY,
        {
            "proposal_id": fresh.json()["proposal_id"],
            "portfolio_id": books["portfolio"].id,
            "revision": fresh.json()["revision"],
        },
        format="json",
    )
    assert hidden.status_code == 404
    assert outsider.post(PREVIEW, {"portfolio_id": books["portfolio"].id, "reason": "no", "rows": []}, format="json").status_code == 404
    anon = APIClient()
    assert anon.post(PREVIEW, {"portfolio_id": 1, "reason": "no", "rows": []}, format="json").status_code in (401, 403)
    books["buy"].refresh_from_db()
    assert books["buy"].quantity == Decimal("10")


@pytest.mark.django_db
def test_negative_combined_history_and_mid_apply_failure_roll_back():
    books = _books()
    client = _client(books["user"])
    early = _component(
        books["portfolio"],
        books["security"].proposal,
        "R-EARLY",
        "SECURITY_MOVEMENT",
        {
            "role": "SECURITY_MOVEMENT",
            "status": "executed",
            "action": "BUY",
            "asset_symbol": "SAP.DE",
            "date": "2023-01-01",
            "quantity": "10.00000000",
            "price": "100.000000",
            "fee": "0.0000",
            "tax": "0.0000",
            "currency": "EUR",
            "reference": "R-EARLY",
        },
        source_row=9,
    )
    blocked = _preview(
        client,
        books,
        rows=[
            {
                "action": "correct_investment",
                "transaction_id": books["buy"].id,
                "source_id": early.id,
            }
        ],
    )
    assert blocked.status_code == 200
    assert blocked.json()["can_apply"] is False
    assert blocked.json()["file_errors"][0]["code"] == "cash_history"
    refused = client.post(
        APPLY,
        {
            "proposal_id": blocked.json()["proposal_id"],
            "portfolio_id": books["portfolio"].id,
            "revision": 1,
        },
        format="json",
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "cash_history"

    ready = _preview(client, books)
    from transactions import statement_correction

    def explode(*args, **kwargs):
        raise RuntimeError("mid-apply")

    original = statement_correction.reverse_cash_movement
    statement_correction.reverse_cash_movement = explode
    try:
        with pytest.raises(RuntimeError):
            statement_correction.apply_statement_correction(
                books["user"],
                proposal_id=ready.json()["proposal_id"],
                portfolio_id=books["portfolio"].id,
                revision=ready.json()["revision"],
            )
    finally:
        statement_correction.reverse_cash_movement = original
    books["buy"].refresh_from_db()
    assert books["buy"].date == date(2024, 1, 2)
    assert CashLedgerEntry.objects.filter(is_reversal=True).count() == 0
    books["retained"].refresh_from_db()
    assert books["retained"].ledger_entry_id is None
    assert StatementCorrectionEffect.objects.count() == 0


def _trade(user, portfolio, symbol, when, quantity):
    return create_transaction(
        user,
        validated_data={
            "portfolio_id": portfolio.id,
            "type": TransactionType.BUY,
            "asset_symbol": symbol,
            "date": when,
            "quantity": Decimal(quantity),
            "price_per_share": Decimal("100"),
            "fees": Decimal("0"),
            "currency": "EUR",
        },
    )


def _security(portfolio, proposal, reference, symbol, when, quantity, source_row):
    return _component(
        portfolio,
        proposal,
        reference,
        "SECURITY_MOVEMENT",
        {
            "role": "SECURITY_MOVEMENT",
            "status": "executed",
            "action": "BUY",
            "asset_symbol": symbol,
            "date": when.isoformat(),
            "quantity": str(quantity),
            "price": "100.000000",
            "fee": "0.0000",
            "tax": "0.0000",
            "currency": "EUR",
            "reference": reference,
        },
        source_row=source_row,
    )


@pytest.mark.django_db
def test_two_trade_rebalance_applies_when_row_order_would_fail_cash():
    user = _user("rebalance-owner")
    portfolio = _portfolio(user, "Scalablefolio", default=True)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2024, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1200.0000"),
    )
    shrinking = _trade(user, portfolio, "AAA.DE", date(2024, 1, 2), "10")
    growing = _trade(user, portfolio, "BBB.DE", date(2024, 1, 3), "2")
    proposal = _proposal(user, portfolio, BrokerTradeImportProposal)
    small = _security(portfolio, proposal, "R-AAA", "AAA.DE", date(2024, 1, 2), "2", 1)
    large = _security(portfolio, proposal, "R-BBB", "BBB.DE", date(2024, 1, 3), "10", 2)

    with pytest.raises(InsufficientCashError):
        with db_transaction.atomic():
            growing.quantity = Decimal("10")
            growing.save(update_fields=["quantity"])
            sync_stock_settlement(growing)
    growing.refresh_from_db()
    assert growing.quantity == Decimal("2")

    client = _client(user)
    rows = [
        {
            "action": "correct_investment",
            "transaction_id": growing.id,
            "source_kind": "broker_component",
            "source_id": large.id,
        },
        {
            "action": "correct_investment",
            "transaction_id": shrinking.id,
            "source_kind": "broker_component",
            "source_id": small.id,
        },
    ]
    preview = client.post(
        PREVIEW,
        {"portfolio_id": portfolio.id, "reason": "Swap the two buy sizes", "rows": rows},
        format="json",
    )
    assert preview.status_code == 200, preview.content
    assert preview.json()["can_apply"] is True
    applied = client.post(
        APPLY,
        {
            "proposal_id": preview.json()["proposal_id"],
            "portfolio_id": portfolio.id,
            "revision": preview.json()["revision"],
        },
        format="json",
    )
    assert applied.status_code == 200, applied.content
    shrinking.refresh_from_db()
    growing.refresh_from_db()
    assert shrinking.quantity == Decimal("2")
    assert growing.quantity == Decimal("10")
    assert CashLedgerEntry.objects.get(linked_transaction=shrinking).amount == Decimal("-200.0000")
    assert CashLedgerEntry.objects.get(linked_transaction=growing).amount == Decimal("-1000.0000")
    assert CashLedgerEntry.objects.get(linked_transaction=shrinking).date == date(2024, 1, 2)
    assert CashLedgerEntry.objects.get(linked_transaction=growing).date == date(2024, 1, 3)


@pytest.mark.django_db
def test_apply_rolls_back_when_stored_chronology_disagrees(monkeypatch):
    user = _user("disagree-owner")
    portfolio = _portfolio(user, "Scalablefolio", default=True)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2024, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1200.0000"),
    )
    shrinking = _trade(user, portfolio, "AAA.DE", date(2024, 1, 2), "10")
    growing = _trade(user, portfolio, "BBB.DE", date(2024, 1, 3), "2")
    proposal = _proposal(user, portfolio, BrokerTradeImportProposal)
    small = _security(portfolio, proposal, "R-AAA", "AAA.DE", date(2024, 1, 2), "2", 1)
    large = _security(portfolio, proposal, "R-BBB", "BBB.DE", date(2024, 1, 3), "10", 2)
    from transactions import statement_correction
    from transactions.cash_settlement import sync_stock_settlement_batch

    def twist(txns):
        sync_stock_settlement_batch(txns)
        entry = CashLedgerEntry.objects.get(linked_transaction=txns[0])
        entry.amount = entry.amount - Decimal("1.0000")
        entry.save(update_fields=["amount"])

    monkeypatch.setattr(statement_correction, "sync_stock_settlement_batch", twist)
    client = _client(user)
    preview = client.post(
        PREVIEW,
        {
            "portfolio_id": portfolio.id,
            "reason": "Swap the two buy sizes",
            "rows": [
                {
                    "action": "correct_investment",
                    "transaction_id": growing.id,
                    "source_kind": "broker_component",
                    "source_id": large.id,
                },
                {
                    "action": "correct_investment",
                    "transaction_id": shrinking.id,
                    "source_kind": "broker_component",
                    "source_id": small.id,
                },
            ],
        },
        format="json",
    )
    applied = client.post(
        APPLY,
        {
            "proposal_id": preview.json()["proposal_id"],
            "portfolio_id": portfolio.id,
            "revision": preview.json()["revision"],
        },
        format="json",
    )
    assert applied.status_code == 409
    assert applied.json()["code"] == "chronology_disagreement"
    shrinking.refresh_from_db()
    growing.refresh_from_db()
    assert shrinking.quantity == Decimal("10")
    assert growing.quantity == Decimal("2")
    assert CashLedgerEntry.objects.get(linked_transaction=shrinking).amount == Decimal("-1000.0000")
    assert CashLedgerEntry.objects.get(linked_transaction=growing).amount == Decimal("-200.0000")
    assert StatementCorrectionEffect.objects.count() == 0


@pytest.mark.django_db
def test_one_funding_source_cannot_replace_two_estimates():
    books = _books()
    client = _client(books["user"])
    second = CashLedgerEntry.objects.create(
        portfolio=books["portfolio"],
        date=date(2024, 4, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1.0000"),
    )
    duplicate = _preview(
        client,
        books,
        rows=[
            {
                "action": "replace_estimated_funding",
                "estimated_account": "broker",
                "estimated_id": books["estimated"].id,
                "source_kind": "broker_component",
                "source_id": books["source_component"].id,
            },
            {
                "action": "replace_estimated_funding",
                "estimated_account": "broker",
                "estimated_id": second.id,
                "source_kind": "broker_component",
                "source_id": books["source_component"].id,
            },
        ],
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["can_apply"] is False
    assert "already used" in duplicate.json()["rows"][1]["reason"]

    preview = _preview(client, books)
    applied = client.post(
        APPLY,
        {
            "proposal_id": preview.json()["proposal_id"],
            "portfolio_id": books["portfolio"].id,
            "revision": preview.json()["revision"],
        },
        format="json",
    )
    assert applied.status_code == 200, applied.content
    again = _preview(
        client,
        books,
        rows=[
            {
                "action": "replace_estimated_funding",
                "estimated_account": "broker",
                "estimated_id": second.id,
                "source_kind": "broker_component",
                "source_id": books["source_component"].id,
            }
        ],
    )
    assert again.json()["can_apply"] is False
    assert f"correction {applied.json()['proposal_id']}" in again.json()["rows"][0]["reason"]
    refused = client.post(
        APPLY,
        {
            "proposal_id": again.json()["proposal_id"],
            "portfolio_id": books["portfolio"].id,
            "revision": again.json()["revision"],
        },
        format="json",
    )
    assert refused.status_code == 409
    assert not CashLedgerEntry.objects.filter(reverses=second).exists()


@pytest.mark.django_db
def test_user_selects_imported_statement_records_without_typing_raw_ids():
    user = _user("import-owner")
    other = _user("import-other")
    portfolio = _portfolio(user, "Scalablefolio", default=True)
    Asset.objects.create(
        asset_type=AssetType.STOCK,
        symbol="SAP.DE",
        display_name="Example",
        currency="EUR",
        is_active=True,
    )
    client = _client(user)
    deposit = client.post(
        "/api/v1/cash/deposits",
        {
            "portfolio_id": portfolio.id,
            "date": "2024-01-01",
            "currency": "EUR",
            "amount": "500.0000",
        },
        format="json",
    )
    assert deposit.status_code == 201, deposit.content
    header = (
        "date;status;reference;description;instrument type;action;isin;"
        "quantity;price;amount;fee;tax;currency\n"
    )
    text = header + (
        "2024-03-01;executed;R-DEP;Funding;cash;deposit;;;;1000,00;0,00;0,00;EUR\n"
        "2024-03-02;executed;R-BUY;Example AG;stock;BUY;DE000TEST094;2;10,00;-20,00;0,00;0,00;EUR\n"
    )
    payload = io.BytesIO(text.encode("utf-8"))
    payload.name = "broker.csv"
    preview = client.post(
        "/api/v1/transactions/broker-stock-import/preview",
        {
            "file": payload,
            "portfolio_id": str(portfolio.id),
            "listing_selections": json.dumps([{"isin": "DE000TEST094", "asset_symbol": "SAP.DE"}]),
        },
        format="multipart",
    )
    assert preview.status_code == 200, preview.content
    assert preview.json()["can_apply"] is True, preview.content
    imported = client.post(
        "/api/v1/transactions/broker-stock-import/apply",
        {
            "proposal_id": preview.json()["proposal_id"],
            "portfolio_id": portfolio.id,
            "revision": preview.json()["revision"],
        },
        format="json",
    )
    assert imported.status_code == 200, imported.content

    listed = client.get("/api/v1/statement-corrections/candidates", {"portfolio_id": portfolio.id})
    assert listed.status_code == 200, listed.content
    body = listed.json()
    raw = listed.content.decode()
    assert "source_line" not in raw
    assert "normalized_json" not in raw
    assert "Example AG" not in raw
    estimate = next(item for item in body["estimates"] if item["date"] == "2024-01-01" and item["account"] == "broker")
    source = next(item for item in body["posted_sources"] if item["reference"] == "R-DEP")
    trade = next(item for item in body["investments"] if item["symbol"] == "SAP.DE")
    evidence = next(item for item in body["investment_sources"] if item["reference"] == "R-BUY")
    assert estimate["amount"] == "500.0000"
    assert source["amount"] == "1000.0000"
    assert "id " in estimate["label"]
    assert trade["units"]
    assert evidence["units"] == "2.00000000"
    hidden = _client(other).get("/api/v1/statement-corrections/candidates", {"portfolio_id": portfolio.id})
    assert hidden.status_code == 404

    correction = client.post(
        PREVIEW,
        {
            "portfolio_id": portfolio.id,
            "reason": "Replace the January estimate with the imported deposit",
            "rows": [
                {
                    "action": "replace_estimated_funding",
                    "estimated_account": "broker",
                    "estimated_id": estimate["id"],
                    "source_kind": source["source_kind"],
                    "source_id": source["id"],
                }
            ],
        },
        format="json",
    )
    assert correction.status_code == 200, correction.content
    assert correction.json()["can_apply"] is True
    applied = client.post(
        APPLY,
        {
            "proposal_id": correction.json()["proposal_id"],
            "portfolio_id": portfolio.id,
            "revision": correction.json()["revision"],
        },
        format="json",
    )
    assert applied.status_code == 200, applied.content
    assert CashLedgerEntry.objects.filter(reverses_id=estimate["id"], is_reversal=True).exists()
    assert CashLedgerEntry.objects.get(pk=deposit.json()["id"]).amount == Decimal("500.0000")
    assert not CashLedgerEntry.objects.filter(broker_import_components__provider_reference="R-DEP", is_reversal=True).exists()
