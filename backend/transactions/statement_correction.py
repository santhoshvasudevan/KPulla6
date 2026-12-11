"""Reviewed historical statement correction.

A preview names source records and estimated rows. It does not post. Apply
writes one revision through the owning reversal, transaction, and settlement
services after the combined chronology is valid. Amounts and dates come from
the source records. Protected settlement rows are not edited directly.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction as db_transaction
from django.utils import timezone

from cash.models import CashEntryType, CashLedgerEntry
from cash.reversal_services import reverse_broker_cash_ledger_entry
from cash.services import (
    FutureCashImpactError,
    InsufficientCashError,
    assert_proposed_ledger_non_negative,
    ledger_entry_to_point,
)
from debt.models import (
    BankAccount,
    CashMovement,
    CashMovementDirection,
    CashMovementSource,
    CashMovementType,
    SavingsStatementBrokerLink,
    SavingsStatementObservation,
)
from debt.bank_ledger_services import InsufficientBankBalanceError
from debt.reversal_services import reverse_cash_movement
from finance.cash import CashLedgerPoint, cash_balance_timeseries
from finance.oversell import detect_oversell
from portfolios.constants import VIRTUAL_ALL_PORTFOLIOS_NAME
from portfolios.models import Portfolio
from portfolios.review_locks import acquire_contribution_review_locks
from portfolios.services import PortfolioNotFoundError
from transactions.cash_settlement import sync_stock_settlement_batch
from transactions.finance_adapter import transaction_to_finance_dto
from transactions.models import (
    BrokerImportComponent,
    StatementCorrectionEffect,
    StatementCorrectionProposal,
    Transaction,
    TransactionType,
)
from transactions.services import TransactionValidationError, validate_transaction_payload

_CASH_Q = Decimal("0.0001")
_QTY_Q = Decimal("0.00000001")
_PRICE_Q = Decimal("0.000001")
_INVENTED = frozenset(
    {
        "amount",
        "date",
        "quantity",
        "price",
        "price_per_share",
        "fees",
        "fee",
        "tax",
        "currency",
        "entry_type",
        "note",
    }
)
_PROTECTED_LEDGER = frozenset(
    {
        CashEntryType.BUY_SETTLEMENT,
        CashEntryType.SELL_SETTLEMENT,
        CashEntryType.TRANSFER_IN,
        CashEntryType.TRANSFER_OUT,
        CashEntryType.FX_CONVERSION_IN,
        CashEntryType.FX_CONVERSION_OUT,
        CashEntryType.TAX,
        CashEntryType.TAX_RELEASED,
        CashEntryType.DIVIDEND_CASH,
        CashEntryType.INTEREST,
        CashEntryType.FEE,
        CashEntryType.COUPON,
    }
)
_TRADE_TYPES = frozenset({TransactionType.BUY, TransactionType.SELL})


class StatementCorrectionError(Exception):
    def __init__(self, message: str, *, code: str, status: int, **payload: Any):
        super().__init__(message)
        self.code = code
        self.status = status
        self.payload = payload


def _sha(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _money(value: Decimal) -> str:
    return str(value.quantize(_CASH_Q))


def _qty(value: Decimal) -> str:
    return format(value.quantize(_QTY_Q), "f")


def _dec(value: Any, quantum: Decimal) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise StatementCorrectionError(
            "The source record has an unreadable amount.",
            code="source",
            status=409,
        ) from exc
    return parsed.quantize(quantum)


def _iso(value: date | str) -> str:
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _parse_day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise StatementCorrectionError(
            "The source record has an unreadable date.",
            code="source",
            status=409,
        ) from exc


def _int_id(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _owned_portfolio(user, portfolio_id: Any) -> Portfolio:
    parsed = _int_id(portfolio_id)
    if parsed is None:
        raise StatementCorrectionError(
            "portfolio_id is required. All Portfolios cannot receive this correction.",
            code="portfolio",
            status=400,
        )
    portfolio = (
        Portfolio.objects.filter(pk=parsed, user=user, is_active=True)
        .exclude(name=VIRTUAL_ALL_PORTFOLIOS_NAME)
        .first()
    )
    if portfolio is None:
        raise PortfolioNotFoundError("Portfolio not found")
    return portfolio


def _history_payload(portfolio: Portfolio, user) -> list[Any]:
    from debt.models import SavingsFundingDecision
    transactions = []
    for txn in Transaction.objects.filter(portfolio=portfolio).order_by("id"):
        transactions.append(
            [
                txn.id,
                txn.updated_at.isoformat(),
                txn.type,
                txn.asset_symbol,
                txn.date.isoformat(),
                _qty(txn.quantity),
                _money(txn.price_per_share or Decimal("0")),
                _money(txn.fees),
                "" if txn.trade_tax is None else _money(txn.trade_tax),
            ]
        )
    ledger = []
    for entry in CashLedgerEntry.objects.filter(portfolio=portfolio).order_by("id"):
        ledger.append(
            [
                entry.id,
                entry.updated_at.isoformat(),
                entry.entry_type,
                _money(entry.amount),
                entry.date.isoformat(),
                entry.currency,
                entry.linked_transaction_id or "",
                entry.is_reversal,
                entry.reverses_id or "",
            ]
        )
    components = []
    for component in BrokerImportComponent.objects.filter(portfolio=portfolio).order_by("id"):
        components.append(
            [
                component.id,
                component.provider_reference,
                component.component_role,
                component.content_digest,
                component.transaction_id or "",
                component.ledger_entry_id or "",
            ]
        )
    accounts = []
    movements = []
    observations = []
    links = []
    for account in BankAccount.objects.filter(user=user, portfolio=portfolio).order_by("id"):
        accounts.append(
            [
                account.id,
                account.portfolio_id or "",
                account.currency,
                account.is_active,
                account.include_in_portfolio_value,
                account.updated_at.isoformat(),
            ]
        )
        for movement in CashMovement.objects.filter(bank_account=account).order_by("id"):
            movements.append(
                [
                    movement.id,
                    movement.bank_account_id,
                    movement.movement_type,
                    _money(movement.amount),
                    movement.direction,
                    movement.movement_date.isoformat(),
                    movement.source,
                    movement.is_reversal,
                    movement.reverses_id or "",
                    movement.updated_at.isoformat(),
                ]
            )
        for observation in SavingsStatementObservation.objects.filter(bank_account=account).order_by("id"):
            observations.append(
                [
                    observation.id,
                    observation.movement_id or "",
                    observation.normalized_type,
                    observation.posted,
                    _money(observation.signed_amount),
                    observation.movement_date.isoformat(),
                ]
            )
    for link in (
        SavingsStatementBrokerLink.objects.filter(broker_ledger_entry__portfolio=portfolio)
        .order_by("id")
    ):
        links.append(
            [
                link.id,
                link.observation_id,
                link.broker_ledger_entry_id,
                link.broker_savings_transfer_id or "",
            ]
        )
    return [
        portfolio.id,
        portfolio.user_id,
        bool(portfolio.cash_aware_enabled),
        bool(portfolio.is_active),
        transactions,
        ledger,
        components,
        accounts,
        movements,
        observations,
        links,
        list(SavingsFundingDecision.objects.filter(user=user, movement__bank_account__portfolio=portfolio)
             .order_by('id').values_list('id', 'movement_id', 'classification', 'source_revision')),
    ]


def _history_digest(portfolio: Portfolio, user) -> str:
    return _sha(_history_payload(portfolio, user))


def _blank_row(number: int, action: str, reason: str) -> dict[str, Any]:
    return {
        "row": number,
        "action": action,
        "effect": "rejected",
        "mechanism": "",
        "outcome": "rejected",
        "reason": reason,
        "blocks_apply": True,
        "source": {},
        "before": {},
        "after": {},
        "cash_effects": [],
        "quantity_effects": [],
    }


def _source_body(kind: str, source_id: int, identity: str, **extra: Any) -> dict[str, Any]:
    body = {"kind": kind, "id": source_id, "identity": identity}
    body.update(extra)
    return body


def _ledger_snapshot(entry: CashLedgerEntry) -> dict[str, Any]:
    return {
        "kind": "broker_ledger",
        "id": entry.id,
        "entry_type": entry.entry_type,
        "date": entry.date.isoformat(),
        "currency": entry.currency,
        "amount": _money(entry.amount),
        "effective": not entry.is_reversal,
    }


def _movement_snapshot(movement: CashMovement) -> dict[str, Any]:
    signed = movement.amount if movement.direction == CashMovementDirection.CREDIT else -movement.amount
    return {
        "kind": "savings_movement",
        "id": movement.id,
        "movement_type": movement.movement_type,
        "date": movement.movement_date.isoformat(),
        "currency": movement.currency,
        "amount": _money(signed),
        "effective": not movement.is_reversal,
    }


def _trade_snapshot(txn: Transaction) -> dict[str, Any]:
    return {
        "kind": "transaction",
        "id": txn.id,
        "type": txn.type,
        "asset_symbol": txn.asset_symbol,
        "date": txn.date.isoformat(),
        "quantity": _qty(txn.quantity),
        "price": _money(txn.price_per_share or Decimal("0")),
        "fees": _money(txn.fees),
        "effective": True,
    }


def _component_identity(component: BrokerImportComponent) -> str:
    return (
        f"broker component {component.id} reference {component.provider_reference} "
        f"row {component.source_row} role {component.component_role}"
    )


def _observation_identity(observation: SavingsStatementObservation) -> str:
    return (
        f"savings observation {observation.id} row {observation.source_row} "
        f"type {observation.normalized_type} date {observation.movement_date.isoformat()}"
    )


def _allowed_keys(action: str) -> set[str]:
    if action == "replace_estimated_funding":
        return {"action", "estimated_account", "estimated_id", "source_kind", "source_id"}
    if action == "correct_investment":
        return {"action", "transaction_id", "source_kind", "source_id"}
    if action == "post_retained_source":
        return {"action", "source_kind", "source_id"}
    return {"action"}


def _reject_invented(raw: dict[str, Any], number: int, action: str) -> dict[str, Any] | None:
    invented = sorted(_INVENTED.intersection(raw))
    unknown = sorted(set(raw) - _allowed_keys(action) - _INVENTED)
    if not invented and not unknown:
        return None
    named = ", ".join(invented or unknown)
    return _blank_row(
        number,
        action,
        f"This row includes {named}. Dates, amounts, and quantities come from the "
        "source record. This correction does not invent funding.",
    )


def _broker_component(portfolio: Portfolio, source_id: int | None) -> BrokerImportComponent | None:
    if source_id is None:
        return None
    return (
        BrokerImportComponent.objects.filter(pk=source_id, portfolio=portfolio)
        .select_related("ledger_entry", "transaction")
        .first()
    )


def _plan_replace_broker(portfolio: Portfolio, raw: dict[str, Any], number: int, reason: str, used: set) -> dict[str, Any]:
    action = "replace_estimated_funding"
    source_kind = raw.get("source_kind") or "broker_component"
    if source_kind != "broker_component":
        return _blank_row(number, action, "A broker funding replacement needs a broker component source.")
    entry_id = _int_id(raw.get("estimated_id"))
    source_id = _int_id(raw.get("source_id"))
    if entry_id is None or source_id is None:
        return _blank_row(number, action, "Name the estimated broker deposit and its source component.")
    key = ("broker_ledger", entry_id)
    source_key = ("broker_component", source_id)
    if key in used or source_key in used:
        return _blank_row(number, action, "This estimated deposit or source is already used by an earlier row.")
    entry = CashLedgerEntry.objects.filter(pk=entry_id, portfolio=portfolio).first()
    if entry is None:
        return _blank_row(number, action, "No estimated broker deposit with this id is in this portfolio.")
    if entry.linked_transaction_id or entry.transfer_group_id or entry.entry_type in _PROTECTED_LEDGER:
        return _blank_row(
            number,
            action,
            "Protected settlement and transfer rows are not edited directly. "
            "Name the estimated manual deposit and its source.",
        )
    if entry.broker_import_components.exists():
        return _blank_row(
            number,
            action,
            "This ledger row is already source-backed. Name the estimated manual deposit it replaces.",
        )
    if entry.entry_type != CashEntryType.CASH_DEPOSIT or entry.is_reversal or entry.reversal_rows.filter(is_reversal=True).exists():
        return _blank_row(number, action, "Only an effective manual deposit can be replaced by source funding.")
    component = _broker_component(portfolio, source_id)
    if component is None:
        return _blank_row(number, action, "No broker source component with this id is in this portfolio.")
    if component.component_role != "CASH_DEPOSIT":
        return _blank_row(number, action, "This source is not a deposit, so it cannot replace funding.")
    posted = component.ledger_entry
    if posted is None or posted.portfolio_id != portfolio.id:
        return _blank_row(number, action, "This deposit source has no posted cash in this portfolio.")
    if posted.currency != entry.currency:
        return _blank_row(number, action, "The source deposit currency does not match the estimated deposit.")
    if posted.id == entry.id:
        return _blank_row(number, action, "The source and the estimated deposit are the same row.")
    reused = _applied_funding_proposal(portfolio, "broker_component", component.id)
    if reused is not None:
        return _blank_row(
            number,
            action,
            f"This source already replaced estimated funding in correction {reused}. "
            "One source cannot replace another estimated deposit.",
        )
    used.add(key)
    used.add(source_key)
    identity = _component_identity(component)
    return {
        "row": number,
        "action": action,
        "effect": "supersession",
        "mechanism": "reversal",
        "outcome": "supersession",
        "reason": reason,
        "detail": (
            "The estimated deposit is reversed on its own date. The source deposit stays "
            "effective, and both are not kept."
        ),
        "blocks_apply": False,
        "source": _source_body(
            "broker_component",
            component.id,
            identity,
            provider_reference=component.provider_reference,
            source_row=component.source_row,
            component_role=component.component_role,
        ),
        "before": {
            "estimated": _ledger_snapshot(entry),
            "source": _ledger_snapshot(posted),
        },
        "after": {
            "estimated_effective": False,
            "reversal_date": entry.date.isoformat(),
            "source_effective": True,
            "source": _ledger_snapshot(posted),
        },
        "cash_effects": [
            {
                "account": "broker",
                "date": entry.date.isoformat(),
                "currency": entry.currency,
                "amount": _money(-entry.amount),
                "label": "Estimated deposit stops being effective on its own date",
            }
        ],
        "quantity_effects": [],
        "_op": {
            "op": "reverse_broker",
            "entry_id": entry.id,
            "reversal_date": entry.date.isoformat(),
            "currency": entry.currency,
            "amount": _money(-entry.amount),
        },
    }


def _plan_replace_savings(user, portfolio: Portfolio, raw: dict[str, Any], number: int, reason: str, used: set) -> dict[str, Any]:
    action = "replace_estimated_funding"
    source_kind = raw.get("source_kind") or "savings_observation"
    if source_kind != "savings_observation":
        return _blank_row(number, action, "A savings funding replacement needs a savings observation source.")
    movement_id = _int_id(raw.get("estimated_id"))
    source_id = _int_id(raw.get("source_id"))
    if movement_id is None or source_id is None:
        return _blank_row(number, action, "Name the estimated savings deposit and its statement observation.")
    key = ("savings_movement", movement_id)
    source_key = ("savings_observation", source_id)
    if key in used or source_key in used:
        return _blank_row(number, action, "This estimated deposit or source is already used by an earlier row.")
    movement = (
        CashMovement.objects.filter(pk=movement_id, user=user)
        .select_related("bank_account")
        .first()
    )
    if movement is None or movement.bank_account.portfolio_id != portfolio.id:
        return _blank_row(number, action, "No estimated savings deposit with this id is in this portfolio.")
    if movement.movement_type != CashMovementType.MANUAL_DEPOSIT or movement.source != CashMovementSource.MANUAL:
        return _blank_row(
            number,
            action,
            "Only a manual savings deposit can be replaced. Statement rows and protected movements stay as posted.",
        )
    if movement.is_reversal or movement.reversal_rows.filter(is_reversal=True).exists():
        return _blank_row(number, action, "This savings deposit is already reversed.")
    if movement.savings_statement_observations.exists():
        return _blank_row(number, action, "This savings row is already statement evidence, not estimated funding.")
    observation = (
        SavingsStatementObservation.objects.filter(pk=source_id, user=user)
        .select_related("movement", "bank_account", "broker_link", "broker_link__broker_ledger_entry")
        .first()
    )
    if observation is None or observation.bank_account.portfolio_id != portfolio.id:
        return _blank_row(number, action, "No savings source observation with this id is in this portfolio.")
    if observation.normalized_type != "deposit" or not observation.posted or observation.movement_id is None:
        return _blank_row(number, action, "This source is not a posted savings deposit.")
    posted = observation.movement
    if (
        posted.movement_type != CashMovementType.SAVINGS_DEPOSIT
        or posted.direction != CashMovementDirection.CREDIT
        or posted.is_reversal
    ):
        return _blank_row(number, action, "Interest, fees, and withdrawals are not a funding replacement.")
    if posted.id == movement.id:
        return _blank_row(number, action, "The source and the estimated savings deposit are the same row.")
    if posted.currency != movement.currency:
        return _blank_row(number, action, "The source deposit currency does not match the estimated deposit.")
    try:
        link = observation.broker_link
    except ObjectDoesNotExist:
        link = None
    if link is None:
        return _blank_row(
            number,
            action,
            "This savings deposit is not linked to the broker account. Link the pair before replacing estimated funding.",
        )
    if link.broker_ledger_entry.portfolio_id != portfolio.id:
        return _blank_row(number, action, "The savings link points at a broker account outside this portfolio.")
    reused = _applied_funding_proposal(portfolio, "savings_observation", observation.id)
    if reused is not None:
        return _blank_row(
            number,
            action,
            f"This source already replaced estimated funding in correction {reused}. "
            "One source cannot replace another estimated deposit.",
        )
    used.add(key)
    used.add(source_key)
    identity = _observation_identity(observation)
    return {
        "row": number,
        "action": action,
        "effect": "supersession",
        "mechanism": "reversal",
        "outcome": "supersession",
        "reason": reason,
        "detail": (
            "The estimated savings deposit is reversed on its own date. The linked statement "
            "deposit stays effective."
        ),
        "blocks_apply": False,
        "source": _source_body(
            "savings_observation",
            observation.id,
            identity,
            source_row=observation.source_row,
            normalized_type=observation.normalized_type,
            broker_ledger_entry_id=link.broker_ledger_entry_id,
        ),
        "before": {
            "estimated": _movement_snapshot(movement),
            "source": _movement_snapshot(posted),
        },
        "after": {
            "estimated_effective": False,
            "reversal_date": movement.movement_date.isoformat(),
            "source_effective": True,
            "source": _movement_snapshot(posted),
        },
        "cash_effects": [
            {
                "account": "savings",
                "date": movement.movement_date.isoformat(),
                "currency": movement.currency,
                "amount": _money(-movement.amount),
                "label": "Estimated savings deposit stops being effective on its own date",
            }
        ],
        "quantity_effects": [],
        "_op": {
            "op": "reverse_savings",
            "movement_id": movement.id,
            "reversal_date": movement.movement_date.isoformat(),
            "bank_account_id": movement.bank_account_id,
            "amount": _money(-movement.amount),
        },
    }


def _normalized_trade(component: BrokerImportComponent) -> dict[str, Any] | None:
    payload = component.normalized_json if isinstance(component.normalized_json, dict) else {}
    action = str(payload.get("action") or "")
    if action not in {TransactionType.BUY, TransactionType.SELL}:
        return None
    if not payload.get("date") or payload.get("quantity") in (None, "") or payload.get("price") in (None, ""):
        return None
    return payload


def _plan_investment(portfolio: Portfolio, raw: dict[str, Any], number: int, reason: str, used: set) -> dict[str, Any]:
    action = "correct_investment"
    source_kind = raw.get("source_kind") or "broker_component"
    if source_kind != "broker_component":
        return _blank_row(number, action, "An investment correction needs a broker security component.")
    txn_id = _int_id(raw.get("transaction_id"))
    source_id = _int_id(raw.get("source_id"))
    if txn_id is None or source_id is None:
        return _blank_row(number, action, "Name the trade and the broker source component.")
    key = ("transaction", txn_id)
    source_key = ("broker_component", source_id)
    if key in used or source_key in used:
        return _blank_row(number, action, "This trade or source is already used by an earlier row.")
    txn = Transaction.objects.filter(pk=txn_id, portfolio=portfolio).first()
    if txn is None:
        return _blank_row(number, action, "No trade with this id is in this portfolio.")
    if hasattr(txn, "mutual_fund_detail"):
        return _blank_row(number, action, "Mutual fund trades are outside this statement correction.")
    if txn.type not in _TRADE_TYPES:
        return _blank_row(
            number,
            action,
            "This correction changes a buy or sell to its source values. It does not rewrite a split, delivery, or receipt.",
        )
    component = _broker_component(portfolio, source_id)
    if component is None:
        return _blank_row(number, action, "No broker source component with this id is in this portfolio.")
    if component.component_role != "SECURITY_MOVEMENT":
        return _blank_row(number, action, "This source is not a buy or sell movement.")
    payload = _normalized_trade(component)
    if payload is None:
        return _blank_row(number, action, "This source does not prove a buy or sell date, quantity, and price.")
    if payload["action"] != txn.type:
        return _blank_row(number, action, "The source action does not match this trade.")
    symbol = str(payload.get("asset_symbol") or "")
    if symbol.upper() != txn.asset_symbol.upper():
        return _blank_row(
            number,
            action,
            f"This source is for {symbol or 'another listing'}, not {txn.asset_symbol}.",
        )
    if payload.get("currency") and payload["currency"] != txn.currency:
        return _blank_row(number, action, "The source currency does not match this trade.")
    if component.transaction_id and component.transaction_id != txn.id:
        return _blank_row(
            number,
            action,
            "This source already posts a different trade. Both would stay effective, so the row was rejected.",
        )
    trade_date = _parse_day(str(payload["date"]))
    quantity = _dec(payload["quantity"], _QTY_Q)
    price = _dec(payload["price"], _PRICE_Q)
    fee = _dec(payload.get("fee") or "0", _CASH_Q)
    tax = _dec(payload.get("tax") or "0", _CASH_Q)
    if quantity <= 0 or price < 0:
        return _blank_row(number, action, "The source quantity or price cannot be posted.")
    same = (
        txn.date == trade_date
        and txn.quantity == quantity
        and (txn.price_per_share or Decimal("0")) == price
        and txn.fees == fee
        and (txn.trade_tax or Decimal("0")) == tax
    )
    used.add(key)
    used.add(source_key)
    identity = _component_identity(component)
    before = _trade_snapshot(txn)
    after = {
        **before,
        "date": trade_date.isoformat(),
        "quantity": _qty(quantity),
        "price": _money(price),
        "fees": _money(fee),
    }
    quantity_effects = []
    if txn.date != trade_date:
        quantity_effects.append(
            {
                "symbol": txn.asset_symbol,
                "date": txn.date.isoformat(),
                "before_quantity": _qty(txn.quantity),
                "after_quantity": "0",
            }
        )
    if txn.date != trade_date or txn.quantity != quantity:
        quantity_effects.append(
            {
                "symbol": txn.asset_symbol,
                "date": trade_date.isoformat(),
                "before_quantity": _qty(txn.quantity) if txn.date == trade_date else "0",
                "after_quantity": _qty(quantity),
            }
        )
    cash_effects = _trade_cash_effects(txn, trade_date, quantity, price, fee, tax)
    return {
        "row": number,
        "action": action,
        "effect": "edit",
        "mechanism": "settlement_sync",
        "outcome": "unchanged" if same else "edit",
        "reason": reason if not same else "The trade already matches this source.",
        "detail": "The trade date, quantity, and price become the source values. Settlements are rewritten by the trade service.",
        "blocks_apply": False,
        "source": _source_body(
            "broker_component",
            component.id,
            identity,
            provider_reference=component.provider_reference,
            source_row=component.source_row,
            component_role=component.component_role,
        ),
        "before": before,
        "after": after,
        "cash_effects": [] if same else cash_effects,
        "quantity_effects": [] if same else quantity_effects,
        "_op": None
        if same
        else {
            "op": "edit_trade",
            "transaction_id": txn.id,
            "component_id": component.id,
            "date": trade_date.isoformat(),
            "quantity": _qty(quantity),
            "price": _money(price),
            "fee": _money(fee),
            "tax": _money(tax),
        },
    }


def _trade_cash_effects(txn: Transaction, trade_date: date, quantity: Decimal, price: Decimal, fee: Decimal, tax: Decimal) -> list[dict[str, Any]]:
    old_cost = (txn.quantity * (txn.price_per_share or Decimal("0"))) + txn.fees
    new_cost = (quantity * price) + fee
    if txn.type == TransactionType.SELL:
        old_signed = old_cost
        new_signed = new_cost
    else:
        old_signed = -old_cost
        new_signed = -new_cost
    effects = []
    if txn.date != trade_date or old_signed != new_signed:
        if txn.date != trade_date:
            effects.append(
                {
                    "account": "broker",
                    "date": txn.date.isoformat(),
                    "currency": txn.currency,
                    "amount": _money(-old_signed),
                    "label": "Existing trade cash leaves this date",
                }
            )
            effects.append(
                {
                    "account": "broker",
                    "date": trade_date.isoformat(),
                    "currency": txn.currency,
                    "amount": _money(new_signed),
                    "label": "Source trade cash is effective on the source date",
                }
            )
        else:
            effects.append(
                {
                    "account": "broker",
                    "date": trade_date.isoformat(),
                    "currency": txn.currency,
                    "amount": _money(new_signed - old_signed),
                    "label": "Trade cash changes to the source amount",
                }
            )
    if tax != (txn.trade_tax or Decimal("0")):
        effects.append(
            {
                "account": "broker",
                "date": trade_date.isoformat(),
                "currency": txn.currency,
                "amount": _money(-(tax - (txn.trade_tax or Decimal("0")))),
                "label": "Trade tax follows the source",
            }
        )
    return effects


def _plan_addition(portfolio: Portfolio, raw: dict[str, Any], number: int, reason: str, used: set) -> dict[str, Any]:
    action = "post_retained_source"
    source_kind = raw.get("source_kind") or "broker_component"
    if source_kind != "broker_component":
        return _blank_row(number, action, "A retained addition needs a broker deposit component.")
    source_id = _int_id(raw.get("source_id"))
    if source_id is None:
        return _blank_row(number, action, "Name the retained broker deposit component.")
    source_key = ("broker_component", source_id)
    if source_key in used:
        return _blank_row(number, action, "This source is already used by an earlier row.")
    component = _broker_component(portfolio, source_id)
    if component is None:
        return _blank_row(number, action, "No broker source component with this id is in this portfolio.")
    if component.component_role != "CASH_DEPOSIT":
        return _blank_row(number, action, "Only a retained broker deposit can be added. Other roles stay unchanged.")
    if component.ledger_entry_id:
        return _blank_row(
            number,
            action,
            "This source is already posted. Name it as the replacement for estimated funding instead of adding it again.",
        )
    payload = component.normalized_json if isinstance(component.normalized_json, dict) else {}
    if payload.get("status") != "executed" or payload.get("role") != "CASH_DEPOSIT":
        return _blank_row(number, action, "This source is not an executed deposit, so nothing was added.")
    if not payload.get("date") or payload.get("posted") in (None, "") and payload.get("amount") in (None, ""):
        return _blank_row(number, action, "This source does not prove a deposit date and amount.")
    posted_raw = payload.get("posted") if payload.get("posted") not in (None, "") else payload.get("amount")
    amount = _dec(posted_raw, _CASH_Q)
    if amount <= 0:
        return _blank_row(number, action, "This source does not increase cash, so it was not added.")
    currency = str(payload.get("currency") or "")
    if not currency:
        return _blank_row(number, action, "This source does not name a currency.")
    event_date = _parse_day(str(payload["date"]))
    used.add(source_key)
    identity = _component_identity(component)
    return {
        "row": number,
        "action": action,
        "effect": "addition",
        "mechanism": "source_post",
        "outcome": "addition",
        "reason": reason,
        "detail": "The retained deposit source is posted once. The amount and date are the source values.",
        "blocks_apply": False,
        "source": _source_body(
            "broker_component",
            component.id,
            identity,
            provider_reference=component.provider_reference,
            source_row=component.source_row,
            component_role=component.component_role,
        ),
        "before": {"posted": False},
        "after": {
            "posted": True,
            "date": event_date.isoformat(),
            "currency": currency,
            "amount": _money(amount),
            "effective": True,
        },
        "cash_effects": [
            {
                "account": "broker",
                "date": event_date.isoformat(),
                "currency": currency,
                "amount": _money(amount),
                "label": "Retained source deposit becomes effective",
            }
        ],
        "quantity_effects": [],
        "_op": {
            "op": "add_deposit",
            "component_id": component.id,
            "date": event_date.isoformat(),
            "currency": currency,
            "amount": _money(amount),
        },
    }


def _public_row(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if not key.startswith("_")}


def _chronology_errors(portfolio: Portfolio, rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    edits = [row["_op"] for row in rows if row.get("_op") and row["_op"]["op"] == "edit_trade"]
    reversals = [row["_op"] for row in rows if row.get("_op") and row["_op"]["op"] == "reverse_broker"]
    additions = [row["_op"] for row in rows if row.get("_op") and row["_op"]["op"] == "add_deposit"]
    savings = [row["_op"] for row in rows if row.get("_op") and row["_op"]["op"] == "reverse_savings"]
    edit_ids = {op["transaction_id"] for op in edits}

    points = []
    for entry in CashLedgerEntry.objects.filter(portfolio=portfolio).order_by("id"):
        if entry.linked_transaction_id in edit_ids:
            continue
        points.append(ledger_entry_to_point(entry))
    for op in reversals:
        points.append(CashLedgerPoint(date.fromisoformat(op["reversal_date"]), op["currency"], Decimal(op["amount"])))
    for op in additions:
        points.append(CashLedgerPoint(date.fromisoformat(op["date"]), op["currency"], Decimal(op["amount"])))
    from transactions.cash_settlement import _stock_settlement_specs

    for op in edits:
        txn = Transaction.objects.get(pk=op["transaction_id"], portfolio=portfolio)
        projected = _projected_transaction(txn, op)
        for spec in _stock_settlement_specs(projected):
            if spec.amount is None or spec.ledger_date is None or spec.currency is None:
                continue
            points.append(CashLedgerPoint(spec.ledger_date, spec.currency, spec.amount))
    if points:
        start = min(point.date for point in points)
        end = max(point.date for point in points)
        series = cash_balance_timeseries(points, start, end)
        for currency, days in series.items():
            for day, balance in days:
                if balance < 0:
                    errors.append(
                        {
                            "code": "cash_history",
                            "message": (
                                f"The combined broker history would be negative in {currency} "
                                f"on {day.isoformat()} ({_money(balance)})."
                            ),
                        }
                    )
                    break

    if edits:
        dtos = []
        for txn in Transaction.objects.filter(portfolio=portfolio).order_by("id"):
            match = next((op for op in edits if op["transaction_id"] == txn.id), None)
            if match is None:
                dtos.append(transaction_to_finance_dto(txn))
            else:
                dtos.append(transaction_to_finance_dto(_projected_transaction(txn, match)))
        grouped: dict[str, list] = {}
        for dto in dtos:
            grouped.setdefault(dto.asset_symbol or "", []).append(dto)
        for symbol, group in grouped.items():
            if detect_oversell(group):
                errors.append(
                    {
                        "code": "oversell",
                        "message": f"The combined holding history would oversell {symbol}.",
                    }
                )

    account_ids = {op["bank_account_id"] for op in savings}
    for account_id in sorted(account_ids):
        signed_rows = []
        for movement in CashMovement.objects.filter(bank_account_id=account_id).order_by("id"):
            signed = movement.amount if movement.direction == CashMovementDirection.CREDIT else -movement.amount
            signed_rows.append((movement.movement_date, movement.id, signed))
        for op in savings:
            if op["bank_account_id"] != account_id:
                continue
            signed_rows.append((date.fromisoformat(op["reversal_date"]), 10**12, Decimal(op["amount"])))
        signed_rows.sort(key=lambda item: (item[0], item[1]))
        balance = Decimal("0")
        for day, _identity, signed in signed_rows:
            balance += signed
            if balance < 0:
                errors.append(
                    {
                        "code": "savings_history",
                        "message": f"The combined savings history would be negative on {day.isoformat()}.",
                    }
                )
                break
    return errors


def _projected_transaction(txn: Transaction, op: dict[str, Any]) -> Transaction:
    tax = Decimal(op["tax"])
    actual = None
    if txn.type == TransactionType.SELL:
        actual = Decimal(op["quantity"]) * Decimal(op["price"]) - Decimal(op["fee"]) - tax
    return Transaction(
        portfolio_id=txn.portfolio_id,
        asset_symbol=txn.asset_symbol,
        date=date.fromisoformat(op["date"]),
        type=txn.type,
        quantity=Decimal(op["quantity"]),
        price_per_share=Decimal(op["price"]),
        currency=txn.currency,
        fees=Decimal(op["fee"]),
        trade_tax=None if tax == 0 else tax,
        actual_cash_received=actual,
    )


def _plan(user, portfolio: Portfolio, request_body: dict[str, Any]) -> dict[str, Any]:
    reason = str(request_body.get("reason") or "").strip()
    raw_rows = request_body.get("rows")
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    if not isinstance(raw_rows, list) or not raw_rows:
        errors.append({"code": "rows", "message": "Name at least one source-backed change."})
        raw_rows = []
    used: set[tuple[str, int]] = set()
    for index, raw in enumerate(raw_rows, start=1):
        if not isinstance(raw, dict):
            rows.append(_blank_row(index, "", "This row is not a correction instruction."))
            continue
        action = str(raw.get("action") or "")
        if action not in {"replace_estimated_funding", "correct_investment", "post_retained_source"}:
            rows.append(
                _blank_row(
                    index,
                    action,
                    "Unsupported correction. Use replace_estimated_funding, correct_investment, "
                    "or post_retained_source.",
                )
            )
            continue
        invented = _reject_invented(raw, index, action)
        if invented is not None:
            rows.append(invented)
            continue
        if action == "replace_estimated_funding":
            account = raw.get("estimated_account")
            if account == "broker":
                rows.append(_plan_replace_broker(portfolio, raw, index, reason, used))
            elif account == "savings":
                rows.append(_plan_replace_savings(user, portfolio, raw, index, reason, used))
            else:
                rows.append(_blank_row(index, action, "estimated_account must be broker or savings."))
        elif action == "correct_investment":
            rows.append(_plan_investment(portfolio, raw, index, reason, used))
        else:
            rows.append(_plan_addition(portfolio, raw, index, reason, used))
    if rows and not any(row["blocks_apply"] for row in rows):
        errors.extend(_chronology_errors(portfolio, rows))
    accepted = [row for row in rows if not row["blocks_apply"] and row["outcome"] != "unchanged"]
    can_apply = bool(accepted) and not errors and not any(row["blocks_apply"] for row in rows)
    return {"rows": rows, "errors": errors, "can_apply": can_apply}


def _report(proposal: StatementCorrectionProposal, plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "proposal_id": proposal.id,
        "revision": proposal.revision,
        "portfolio_id": proposal.portfolio_id,
        "reason": proposal.reason,
        "actor_user_id": proposal.user_id,
        "posted": False,
        "can_apply": plan["can_apply"],
        "file_errors": plan["errors"],
        "rows": [_public_row(row) for row in plan["rows"]],
        "status": proposal.status,
    }


def preview_statement_correction(user, *, portfolio_id: Any, reason: Any, rows: Any) -> dict[str, Any]:
    cleaned = str(reason or "").strip()
    if not cleaned:
        raise StatementCorrectionError("A reason is required.", code="reason", status=400)
    portfolio = _owned_portfolio(user, portfolio_id)
    plan = _plan(user, portfolio, {"reason": cleaned, "rows": rows})
    public_rows = [_public_row(row) for row in plan["rows"]]
    proposal = StatementCorrectionProposal.objects.create(
        user=user,
        portfolio=portfolio,
        reason=cleaned,
        revision=1,
        history_digest=_history_digest(portfolio, user),
        plan_digest=_sha({"errors": plan["errors"], "rows": public_rows}),
        request_json={"reason": cleaned, "rows": rows if isinstance(rows, list) else []},
        report_json={},
        status=StatementCorrectionProposal.Status.OPEN,
    )
    report = _report(proposal, plan)
    proposal.report_json = report
    proposal.save(update_fields=["report_json"])
    return report


def _applied_funding_proposal(portfolio: Portfolio, kind: str, source_id: int) -> int | None:
    return (
        StatementCorrectionEffect.objects.filter(
            proposal__portfolio=portfolio,
            proposal__status=StatementCorrectionProposal.Status.APPLIED,
            effect="supersession",
            source_kind=kind,
            source_id=source_id,
        )
        .order_by("id")
        .values_list("proposal_id", flat=True)
        .first()
    )


def _write(user, portfolio: Portfolio, proposal: StatementCorrectionProposal, rows: list[dict[str, Any]]) -> None:
    operations = [row["_op"] for row in rows if row.get("_op")]
    operations.sort(
        key=lambda op: {"add_deposit": 0, "edit_trade": 1, "reverse_broker": 2, "reverse_savings": 3}[op["op"]]
    )
    edited: list[Transaction] = []
    for op in operations:
        if op["op"] == "add_deposit":
            component = BrokerImportComponent.objects.select_for_update().get(
                pk=op["component_id"], portfolio=portfolio
            )
            if component.ledger_entry_id:
                raise StatementCorrectionError(
                    "This source was posted by a concurrent change.",
                    code="identity_conflict",
                    status=409,
                )
            entry = CashLedgerEntry(
                portfolio=portfolio,
                date=date.fromisoformat(op["date"]),
                currency=op["currency"],
                entry_type=CashEntryType.CASH_DEPOSIT,
                amount=Decimal(op["amount"]),
                note=f"Statement correction #{proposal.id}: {proposal.reason}",
            )
            entry.full_clean()
            entry.save()
            component.ledger_entry = entry
            component.save(update_fields=["ledger_entry"])
        elif op["op"] == "edit_trade":
            txn = Transaction.objects.select_for_update().get(pk=op["transaction_id"], portfolio=portfolio)
            tax = Decimal(op["tax"])
            actual = None
            note = txn.settlement_note
            if txn.type == TransactionType.SELL:
                actual = Decimal(op["quantity"]) * Decimal(op["price"]) - Decimal(op["fee"]) - tax
                note = note or "Statement correction trade tax"
            try:
                validated = validate_transaction_payload(
                    txn_type=txn.type,
                    asset_symbol=txn.asset_symbol,
                    date=date.fromisoformat(op["date"]),
                    quantity=Decimal(op["quantity"]),
                    price_per_share=Decimal(op["price"]),
                    fees=Decimal(op["fee"]),
                    currency=txn.currency,
                    split_from=None,
                    split_to=None,
                    actual_cash_received=actual,
                    settlement_note=note,
                )
            except TransactionValidationError as exc:
                raise StatementCorrectionError(str(exc), code="validation", status=400) from exc
            for field, value in validated.items():
                setattr(txn, field, value)
            txn.trade_tax = None if tax == 0 else tax
            txn.save()
            edited.append(txn)
            component = BrokerImportComponent.objects.select_for_update().get(
                pk=op["component_id"], portfolio=portfolio
            )
            if component.transaction_id is None:
                component.transaction = txn
                component.save(update_fields=["transaction"])
        elif op["op"] == "reverse_broker":
            reverse_broker_cash_ledger_entry(
                user,
                op["entry_id"],
                reversal_date=date.fromisoformat(op["reversal_date"]),
                reason=proposal.reason,
                skip_running_balance_check=True,
            )
        elif op["op"] == "reverse_savings":
            reverse_cash_movement(
                user,
                op["movement_id"],
                reversal_date=date.fromisoformat(op["reversal_date"]),
                reason=proposal.reason,
            )
        else:
            raise StatementCorrectionError("Unsupported correction write.", code="blocked", status=409)
    if edited:
        sync_stock_settlement_batch(edited)


def _result(proposal: StatementCorrectionProposal, plan: dict[str, Any], *, replayed: bool, posted: bool) -> dict[str, Any]:
    return {
        "proposal_id": proposal.id,
        "revision": proposal.revision,
        "portfolio_id": proposal.portfolio_id,
        "reason": proposal.reason,
        "actor_user_id": proposal.user_id,
        "applied_at": None if proposal.applied_at is None else proposal.applied_at.isoformat(),
        "replayed": replayed,
        "posted": posted,
        "rows": [_public_row(row) for row in plan["rows"]],
        "file_errors": plan["errors"],
    }


def _ops(rows: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [row["_op"] for row in rows if row.get("_op") and row["_op"]["op"] == name]


def _broker_fingerprint(portfolio: Portfolio, rows: list[dict[str, Any]], *, projected: bool) -> list[list[str]]:
    edits = _ops(rows, "edit_trade") if projected else []
    edit_ids = {op["transaction_id"] for op in edits}
    points: list[tuple[str, str, str]] = []
    for entry in CashLedgerEntry.objects.filter(portfolio=portfolio).order_by("id"):
        if entry.linked_transaction_id in edit_ids:
            continue
        points.append((entry.date.isoformat(), entry.currency, _money(entry.amount)))
    if projected:
        for op in _ops(rows, "reverse_broker"):
            points.append((op["reversal_date"], op["currency"], _money(Decimal(op["amount"]))))
        for op in _ops(rows, "add_deposit"):
            points.append((op["date"], op["currency"], _money(Decimal(op["amount"]))))
        if portfolio.cash_aware_enabled:
            from transactions.cash_settlement import _stock_settlement_specs

            for op in edits:
                txn = Transaction.objects.get(pk=op["transaction_id"], portfolio=portfolio)
                for spec in _stock_settlement_specs(_projected_transaction(txn, op)):
                    if spec.amount is None or spec.ledger_date is None or spec.currency is None:
                        continue
                    points.append((spec.ledger_date.isoformat(), spec.currency, _money(spec.amount)))
    points.sort()
    return [list(point) for point in points]


def _savings_fingerprint(user, portfolio: Portfolio, rows: list[dict[str, Any]], *, projected: bool) -> list[list[str]]:
    account_ids = list(
        BankAccount.objects.filter(user=user, portfolio=portfolio).values_list("id", flat=True)
    )
    lines: list[tuple[str, str, str]] = []
    if account_ids:
        for movement in CashMovement.objects.filter(bank_account_id__in=account_ids).order_by("id"):
            signed = movement.amount if movement.direction == CashMovementDirection.CREDIT else -movement.amount
            lines.append((str(movement.bank_account_id), movement.movement_date.isoformat(), _money(signed)))
    if projected:
        for op in _ops(rows, "reverse_savings"):
            lines.append((str(op["bank_account_id"]), op["reversal_date"], _money(Decimal(op["amount"]))))
    lines.sort()
    return [list(line) for line in lines]


def _tax_key(value: Any) -> str:
    if value in (None, ""):
        return ""
    amount = Decimal(str(value))
    if amount == 0:
        return ""
    return _money(amount)


def _trade_fingerprint(portfolio: Portfolio, rows: list[dict[str, Any]], *, projected: bool) -> list[list[str]]:
    edits = {op["transaction_id"]: op for op in _ops(rows, "edit_trade")} if projected else {}
    lines: list[list[str]] = []
    for txn in Transaction.objects.filter(portfolio=portfolio).order_by("id"):
        op = edits.get(txn.id)
        if op is None:
            lines.append(
                [
                    str(txn.id),
                    txn.date.isoformat(),
                    txn.type,
                    txn.asset_symbol,
                    _qty(txn.quantity),
                    _money(txn.price_per_share or Decimal("0")),
                    _money(txn.fees),
                    _tax_key(txn.trade_tax),
                ]
            )
        else:
            lines.append(
                [
                    str(txn.id),
                    op["date"],
                    txn.type,
                    txn.asset_symbol,
                    op["quantity"],
                    op["price"],
                    op["fee"],
                    _tax_key(op["tax"]),
                ]
            )
    return lines


def _chronology_fingerprint(user, portfolio: Portfolio, rows: list[dict[str, Any]], *, projected: bool) -> dict[str, Any]:
    return {
        "broker": _broker_fingerprint(portfolio, rows, projected=projected),
        "savings": _savings_fingerprint(user, portfolio, rows, projected=projected),
        "trades": _trade_fingerprint(portfolio, rows, projected=projected),
    }


def _assert_persisted_chronology(user, portfolio: Portfolio) -> None:
    currencies = sorted(
        set(CashLedgerEntry.objects.filter(portfolio=portfolio).values_list("currency", flat=True))
    )
    for currency in currencies:
        dates = CashLedgerEntry.objects.filter(portfolio=portfolio, currency=currency).values_list("date", flat=True)
        earliest = min(dates)
        assert_proposed_ledger_non_negative(
            portfolio,
            currency,
            exclude_entry_ids=set(),
            proposed_points=[],
            from_date=earliest,
        )
    grouped: dict[str, list] = {}
    for txn in Transaction.objects.filter(portfolio=portfolio).order_by("id"):
        grouped.setdefault(txn.asset_symbol or "", []).append(transaction_to_finance_dto(txn))
    for symbol, group in grouped.items():
        if detect_oversell(group):
            raise StatementCorrectionError(
                f"The stored holding history would oversell {symbol}.",
                code="oversell",
                status=409,
            )
    account_ids = list(
        BankAccount.objects.filter(user=user, portfolio=portfolio).values_list("id", flat=True)
    )
    for account_id in account_ids:
        balance = Decimal("0")
        movements = CashMovement.objects.filter(bank_account_id=account_id).order_by("movement_date", "id")
        for movement in movements:
            signed = movement.amount if movement.direction == CashMovementDirection.CREDIT else -movement.amount
            balance += signed
            if balance < 0:
                raise StatementCorrectionError(
                    f"The stored savings history would be negative on {movement.movement_date.isoformat()}.",
                    code="savings_history",
                    status=409,
                )


def apply_statement_correction(user, *, proposal_id: Any, portfolio_id: Any, revision: Any) -> dict[str, Any]:
    parsed_proposal = _int_id(proposal_id)
    parsed_portfolio = _int_id(portfolio_id)
    parsed_revision = _int_id(revision)
    if parsed_proposal is None or parsed_portfolio is None or parsed_revision is None:
        raise StatementCorrectionError(
            "proposal_id, portfolio_id, and revision are required integers.",
            code="apply",
            status=400,
        )
    try:
        with db_transaction.atomic():
            proposal = (
                StatementCorrectionProposal.objects.select_for_update()
                .filter(pk=parsed_proposal, user=user)
                .first()
            )
            if proposal is None:
                raise StatementCorrectionError("Correction preview not found.", code="not_found", status=404)
            if proposal.portfolio_id != parsed_portfolio:
                raise StatementCorrectionError(
                    "Account binding does not match this preview.",
                    code="binding_changed",
                    status=409,
                )
            if proposal.revision != parsed_revision:
                raise StatementCorrectionError(
                    "Preview revision does not match.",
                    code="stale_revision",
                    status=409,
                )
            if proposal.status == StatementCorrectionProposal.Status.APPLIED:
                stored = dict(proposal.result_json or {})
                stored["replayed"] = True
                stored["posted"] = False
                return stored
            acquire_contribution_review_locks(user=user, portfolio_ids=[proposal.portfolio_id])
            portfolio = Portfolio.objects.get(pk=proposal.portfolio_id)
            if portfolio.user_id != user.id or not portfolio.is_active or portfolio.name == VIRTUAL_ALL_PORTFOLIOS_NAME:
                raise PortfolioNotFoundError("Portfolio not found")
            if _history_digest(portfolio, user) != proposal.history_digest:
                raise StatementCorrectionError(
                    "Preview is stale because account history or scope changed.",
                    code="stale_proposal",
                    status=409,
                )
            plan = _plan(user, portfolio, proposal.request_json or {})
            public_rows = [_public_row(row) for row in plan["rows"]]
            if _sha({"errors": plan["errors"], "rows": public_rows}) != proposal.plan_digest:
                raise StatementCorrectionError(
                    "Preview is stale because the correction no longer matches this revision.",
                    code="stale_proposal",
                    status=409,
                )
            if not plan["can_apply"]:
                code = plan["errors"][0]["code"] if plan["errors"] else "blocked"
                message = plan["errors"][0]["message"] if plan["errors"] else "This correction is blocked."
                if code == "rows":
                    code = "blocked"
                raise StatementCorrectionError(
                    message,
                    code=code,
                    status=409,
                    rows=public_rows,
                    file_errors=plan["errors"],
                )
            list(
                CashLedgerEntry.objects.select_for_update()
                .filter(portfolio=portfolio)
                .order_by("id")
            )
            list(Transaction.objects.select_for_update().filter(portfolio=portfolio).order_by("id"))
            account_ids = list(
                BankAccount.objects.filter(user=user, portfolio=portfolio).values_list("id", flat=True)
            )
            if account_ids:
                list(
                    CashMovement.objects.select_for_update()
                    .filter(bank_account_id__in=account_ids)
                    .order_by("id")
                )
            expected = _chronology_fingerprint(user, portfolio, plan["rows"], projected=True)
            try:
                _write(user, portfolio, proposal, plan["rows"])
                actual = _chronology_fingerprint(user, portfolio, plan["rows"], projected=False)
                if actual != expected:
                    raise StatementCorrectionError(
                        "The stored chronology does not match the reviewed correction. Nothing was saved.",
                        code="chronology_disagreement",
                        status=409,
                    )
                _assert_persisted_chronology(user, portfolio)
            except (InsufficientCashError, FutureCashImpactError, InsufficientBankBalanceError) as exc:
                raise StatementCorrectionError(str(exc), code="cash_history", status=409) from exc
            for row in plan["rows"]:
                if row["blocks_apply"]:
                    continue
                StatementCorrectionEffect.objects.create(
                    proposal=proposal,
                    row_number=row["row"],
                    effect=row["effect"],
                    mechanism=row["mechanism"],
                    reason=row["reason"],
                    source_kind=row["source"].get("kind", ""),
                    source_id=row["source"].get("id") or 0,
                    source_identity=row["source"].get("identity", ""),
                    before_json=row["before"],
                    after_json=row["after"],
                    cash_effects=row["cash_effects"],
                    quantity_effects=row["quantity_effects"],
                )
            posted = any(row.get("_op") for row in plan["rows"])
            proposal.status = StatementCorrectionProposal.Status.APPLIED
            proposal.applied_at = timezone.now()
            result = _result(proposal, plan, replayed=False, posted=posted)
            proposal.result_json = result
            proposal.report_json = {**result, "status": proposal.status, "can_apply": False}
            proposal.save(update_fields=["status", "applied_at", "result_json", "report_json"])
            return result
    except StatementCorrectionError:
        raise


def _candidate(role: str, record_id: int, label: str, **extra: Any) -> dict[str, Any]:
    body = {"role": role, "id": record_id, "label": label}
    body.update(extra)
    return body


def _broker_estimate_ok(entry: CashLedgerEntry) -> bool:
    if entry.linked_transaction_id or entry.transfer_group_id or entry.entry_type in _PROTECTED_LEDGER:
        return False
    if entry.broker_import_components.exists():
        return False
    if entry.entry_type != CashEntryType.CASH_DEPOSIT or entry.is_reversal:
        return False
    return not entry.reversal_rows.filter(is_reversal=True).exists()


def _retained_amount(component: BrokerImportComponent) -> tuple[date, Decimal, str] | None:
    payload = component.normalized_json if isinstance(component.normalized_json, dict) else {}
    if payload.get("status") != "executed" or payload.get("role") != "CASH_DEPOSIT":
        return None
    if not payload.get("date"):
        return None
    posted_raw = payload.get("posted") if payload.get("posted") not in (None, "") else payload.get("amount")
    if posted_raw in (None, ""):
        return None
    try:
        amount = _dec(posted_raw, _CASH_Q)
        event_date = _parse_day(str(payload["date"]))
    except StatementCorrectionError:
        return None
    currency = str(payload.get("currency") or "")
    if amount <= 0 or not currency:
        return None
    return event_date, amount, currency


def list_statement_correction_candidates(user, *, portfolio_id: Any) -> dict[str, Any]:
    """Owned records a person can choose. Dates and amounts come from stored evidence."""
    portfolio = _owned_portfolio(user, portfolio_id)
    estimates: list[dict[str, Any]] = []
    for entry in CashLedgerEntry.objects.filter(portfolio=portfolio).order_by("date", "id"):
        if not _broker_estimate_ok(entry):
            continue
        amount = _money(entry.amount)
        estimates.append(
            _candidate(
                "estimate",
                entry.id,
                f"{entry.date.isoformat()} · broker · {amount} {entry.currency} · id {entry.id}",
                account="broker",
                date=entry.date.isoformat(),
                amount=amount,
                currency=entry.currency,
                units=None,
                reference="",
            )
        )
    for movement in (
        CashMovement.objects.filter(user=user, bank_account__portfolio=portfolio)
        .select_related("bank_account")
        .order_by("movement_date", "id")
    ):
        if movement.movement_type != CashMovementType.MANUAL_DEPOSIT or movement.source != CashMovementSource.MANUAL:
            continue
        if movement.is_reversal or movement.reversal_rows.filter(is_reversal=True).exists():
            continue
        if movement.savings_statement_observations.exists():
            continue
        amount = _money(movement.amount)
        estimates.append(
            _candidate(
                "estimate",
                movement.id,
                (
                    f"{movement.movement_date.isoformat()} · savings · {movement.bank_account.name} · "
                    f"{amount} {movement.currency} · id {movement.id}"
                ),
                account="savings",
                date=movement.movement_date.isoformat(),
                amount=amount,
                currency=movement.currency,
                units=None,
                reference=movement.bank_account.name,
            )
        )

    posted_sources: list[dict[str, Any]] = []
    retained_sources: list[dict[str, Any]] = []
    investment_sources: list[dict[str, Any]] = []
    components = BrokerImportComponent.objects.filter(portfolio=portfolio).select_related("ledger_entry").order_by("id")
    for component in components:
        reference = component.provider_reference
        if component.component_role == "CASH_DEPOSIT" and component.ledger_entry_id:
            posted = component.ledger_entry
            if posted is None or posted.portfolio_id != portfolio.id:
                continue
            amount = _money(posted.amount)
            posted_sources.append(
                _candidate(
                    "posted_source",
                    component.id,
                    f"{posted.date.isoformat()} · broker · {amount} {posted.currency} · ref {reference} · id {component.id}",
                    account="broker",
                    source_kind="broker_component",
                    date=posted.date.isoformat(),
                    amount=amount,
                    currency=posted.currency,
                    units=None,
                    reference=reference,
                    reuse_proposal_id=_applied_funding_proposal(portfolio, "broker_component", component.id),
                )
            )
        elif component.component_role == "CASH_DEPOSIT" and component.ledger_entry_id is None:
            retained = _retained_amount(component)
            if retained is None:
                continue
            event_date, amount, currency = retained
            retained_sources.append(
                _candidate(
                    "retained_source",
                    component.id,
                    (
                        f"{event_date.isoformat()} · broker · {_money(amount)} {currency} · "
                        f"ref {reference} · id {component.id}"
                    ),
                    account="broker",
                    source_kind="broker_component",
                    date=event_date.isoformat(),
                    amount=_money(amount),
                    currency=currency,
                    units=None,
                    reference=reference,
                )
            )
        elif component.component_role == "SECURITY_MOVEMENT":
            payload = _normalized_trade(component)
            if payload is None:
                continue
            try:
                units = _qty(_dec(payload["quantity"], _QTY_Q))
                event_date = _parse_day(str(payload["date"]))
            except StatementCorrectionError:
                continue
            symbol = str(payload.get("asset_symbol") or "")
            investment_sources.append(
                _candidate(
                    "investment_source",
                    component.id,
                    (
                        f"{event_date.isoformat()} · {payload['action']} {symbol} · {units} · "
                        f"ref {reference} · id {component.id}"
                    ),
                    source_kind="broker_component",
                    date=event_date.isoformat(),
                    amount=None,
                    currency=str(payload.get("currency") or ""),
                    units=units,
                    symbol=symbol,
                    trade_type=payload["action"],
                    reference=reference,
                )
            )

    observations = (
        SavingsStatementObservation.objects.filter(user=user, bank_account__portfolio=portfolio, posted=True)
        .select_related("movement", "bank_account", "broker_link", "broker_link__broker_ledger_entry")
        .order_by("movement_date", "id")
    )
    for observation in observations:
        if observation.normalized_type != "deposit" or observation.movement_id is None:
            continue
        posted = observation.movement
        if (
            posted.movement_type != CashMovementType.SAVINGS_DEPOSIT
            or posted.direction != CashMovementDirection.CREDIT
            or posted.is_reversal
        ):
            continue
        try:
            link = observation.broker_link
        except ObjectDoesNotExist:
            continue
        if link.broker_ledger_entry.portfolio_id != portfolio.id:
            continue
        amount = _money(posted.amount)
        posted_sources.append(
            _candidate(
                "posted_source",
                observation.id,
                (
                    f"{observation.movement_date.isoformat()} · savings · {observation.bank_account.name} · "
                    f"{amount} {posted.currency} · id {observation.id}"
                ),
                account="savings",
                source_kind="savings_observation",
                date=observation.movement_date.isoformat(),
                amount=amount,
                currency=posted.currency,
                units=None,
                reference=observation.bank_account.name,
                reuse_proposal_id=_applied_funding_proposal(portfolio, "savings_observation", observation.id),
            )
        )

    investments: list[dict[str, Any]] = []
    trades = (
        Transaction.objects.filter(portfolio=portfolio, type__in=_TRADE_TYPES)
        .filter(mutual_fund_detail__isnull=True)
        .order_by("date", "id")
    )
    for txn in trades:
        units = _qty(txn.quantity)
        investments.append(
            _candidate(
                "investment",
                txn.id,
                f"{txn.date.isoformat()} · {txn.type} {txn.asset_symbol} · {units} · id {txn.id}",
                date=txn.date.isoformat(),
                amount=None,
                currency=txn.currency,
                units=units,
                symbol=txn.asset_symbol,
                trade_type=txn.type,
                reference="",
            )
        )
    return {
        "portfolio_id": portfolio.id,
        "estimates": estimates,
        "posted_sources": posted_sources,
        "retained_sources": retained_sources,
        "investments": investments,
        "investment_sources": investment_sources,
    }


def get_statement_correction(user, proposal_id: int) -> dict[str, Any]:
    proposal = StatementCorrectionProposal.objects.filter(pk=proposal_id, user=user).first()
    if proposal is None:
        raise StatementCorrectionError("Correction preview not found.", code="not_found", status=404)
    report = dict(proposal.report_json or {})
    report["proposal_id"] = proposal.id
    report["status"] = proposal.status
    report["actor_user_id"] = proposal.user_id
    report["applied_at"] = None if proposal.applied_at is None else proposal.applied_at.isoformat()
    report["effects"] = [
        {
            "row": effect.row_number,
            "effect": effect.effect,
            "mechanism": effect.mechanism,
            "reason": effect.reason,
            "source_identity": effect.source_identity,
            "source_kind": effect.source_kind,
            "source_id": effect.source_id,
            "before": effect.before_json,
            "after": effect.after_json,
            "cash_effects": effect.cash_effects,
            "quantity_effects": effect.quantity_effects,
            "recorded_at": effect.created_at.isoformat(),
        }
        for effect in proposal.effects.all()
    ]
    return report
