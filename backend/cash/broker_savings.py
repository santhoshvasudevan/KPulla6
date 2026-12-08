"""Same-currency broker cash to linked savings inside one portfolio.

Both legs share one ``BrokerSavingsTransfer`` identity. The transfer date is
the value date of both legs and is not rewritten. It must be on or before
``portfolios.dates.current_date``. A later date is rejected so savings are not
credited in Current Value before the broker debit counts. The savings account must
already be linked, active, and opted into portfolio value. This path does not
link accounts, change inclusion, enable cash-aware mode, convert currency, or
invent a deposit.

Savings-to-broker, cross-currency, unlinked, inactive, opted-out, and
ambiguous multi-portfolio savings activity are rejected. A savings account
with an existing ledger is accepted only when that ledger is already inside
this portfolio's value boundary, so the transfer does not pull other cash in
or push included cash out. A first movement onto an opted-in linked account
is accepted: afterwards the savings balance equals the amount that left
broker cash.

An explicit ``savings_observation_id`` uses that posted, unclaimed statement
deposit as the savings credit and does not create a second one. The deposit
keeps its date and source. Omitting the id still records a new savings credit.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import AbstractBaseUser
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction as db_transaction

from cash.models import (
    BROKER_TO_SAVINGS,
    BrokerSavingsTransfer,
    CashEntryType,
    CashLedgerEntry,
)
from portfolios.constants import VIRTUAL_ALL_PORTFOLIOS_NAME

REQUEST_KEY_MAX_LENGTH = 64


class BrokerSavingsTransferConflict(Exception):
    """The request key already identifies a different economic operation."""


@dataclass(frozen=True)
class BrokerSavingsTransferResult:
    transfer: BrokerSavingsTransfer
    replayed: bool


def broker_savings_broker_entry_ids(entry_ids) -> set[int]:
    ids = [entry_id for entry_id in entry_ids if entry_id]
    if not ids:
        return set()
    from debt.models import SavingsStatementBrokerLink
    return set(
        BrokerSavingsTransfer.objects.filter(
            broker_ledger_entry_id__in=ids
        ).values_list("broker_ledger_entry_id", flat=True)
    ) | set(SavingsStatementBrokerLink.objects.filter(
        broker_ledger_entry_id__in=ids
    ).values_list('broker_ledger_entry_id', flat=True))


def broker_savings_bank_movement_ids(movement_ids) -> set[int]:
    ids = [movement_id for movement_id in movement_ids if movement_id]
    if not ids:
        return set()
    return set(
        BrokerSavingsTransfer.objects.filter(bank_movement_id__in=ids).values_list(
            "bank_movement_id", flat=True
        )
    )


def broker_savings_funding_for_bank_warning(
    *,
    portfolio_id: int,
    bank_account_id: int,
    currency: str,
    on_or_before: date,
) -> Decimal:
    """Principal already moved in from broker cash, for excess-withdrawal review.

    This is not a new external contribution. It keeps a later savings
    withdrawal from looking unfunded when the money was contributed on the
    broker ledger and then moved internally.
    """
    total = Decimal("0")
    amounts = BrokerSavingsTransfer.objects.filter(
        portfolio_id=portfolio_id,
        bank_account_id=bank_account_id,
        currency=currency,
        direction=BROKER_TO_SAVINGS,
        transfer_date__lte=on_or_before,
    ).values_list("amount", flat=True)
    for amount in amounts:
        total += amount
    return total


def broker_savings_transfer_payload(
    transfer: BrokerSavingsTransfer, *, replayed: bool | None = None
) -> dict:
    entry = transfer.broker_ledger_entry
    movement = transfer.bank_movement
    payload = {
        "id": transfer.id,
        "identity": f"broker_savings_transfer:{transfer.id}",
        "direction": transfer.direction,
        "classification": "internal",
        "counts_as_external_contribution": False,
        "date_policy": (
            "broker_leg_uses_transfer_date_savings_credit_kept"
            if movement.movement_type == "SAVINGS_DEPOSIT"
            else "both_legs_use_transfer_date"
        ),
        "savings_credit": (
            "existing_statement_deposit"
            if movement.movement_type == "SAVINGS_DEPOSIT"
            else "new_transfer_in"
        ),
        "inclusion_policy": "linked_active_opted_in_savings",
        "portfolio_id": transfer.portfolio_id,
        "bank_account_id": transfer.bank_account_id,
        "bank_account_name": transfer.bank_account.name,
        "date": transfer.transfer_date.isoformat(),
        "currency": transfer.currency,
        "amount": float(transfer.amount),
        "note": transfer.note or None,
        "request_key": transfer.request_key,
        "broker_ledger_entry_id": entry.id,
        "bank_movement_id": movement.id,
        "legs": [
            {
                "ledger": "broker",
                "id": entry.id,
                "entry_type": entry.entry_type,
                "amount": float(entry.amount),
                "currency": entry.currency,
                "date": entry.date.isoformat(),
            },
            {
                "ledger": "savings",
                "id": movement.id,
                "movement_type": movement.movement_type,
                "direction": movement.direction,
                "amount": float(movement.amount),
                "currency": movement.currency,
                "date": movement.movement_date.isoformat(),
            },
        ],
    }
    if replayed is not None:
        payload["replayed"] = replayed
    return payload


def _payload_digest(
    *,
    portfolio_id: int,
    bank_account_id: int,
    transfer_date: date,
    currency: str,
    amount: Decimal,
    note: str,
    direction: str,
    savings_observation_id: int | None = None,
) -> str:
    body = {
        "portfolio_id": int(portfolio_id),
        "bank_account_id": int(bank_account_id),
        "date": transfer_date.isoformat(),
        "currency": currency,
        "amount": format(amount.quantize(Decimal("0.0001")), "f"),
        "note": note,
        "direction": direction,
    }
    if savings_observation_id is not None:
        body["savings_observation_id"] = int(savings_observation_id)
    canonical = json.dumps(
        body,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _normalize_request_key(request_key: str) -> str:
    key = (request_key or "").strip()
    if not key:
        raise _validation("request_key is required.")
    if len(key) > REQUEST_KEY_MAX_LENGTH:
        raise _validation(
            f"request_key must be at most {REQUEST_KEY_MAX_LENGTH} characters."
        )
    return key


def _validation(message: str):
    from cash.services import CashValidationError

    return CashValidationError(message)


def _load_for_response(transfer_id: int) -> BrokerSavingsTransfer:
    return BrokerSavingsTransfer.objects.select_related(
        "bank_account",
        "broker_ledger_entry",
        "bank_movement",
        "portfolio",
    ).get(pk=transfer_id)


def list_broker_savings_transfers(
    user: AbstractBaseUser,
    *,
    portfolio_id: int | None = None,
    limit: int = 20,
):
    qs = BrokerSavingsTransfer.objects.filter(user=user).select_related(
        "bank_account",
        "broker_ledger_entry",
        "bank_movement",
    )
    if portfolio_id is not None:
        qs = qs.filter(portfolio_id=portfolio_id)
    qs = qs.order_by("-transfer_date", "-id")
    total = qs.count()
    bounded = max(1, min(int(limit), 50))
    return list(qs[:bounded]), total


def get_broker_savings_transfer(
    user: AbstractBaseUser, transfer_id: int
) -> BrokerSavingsTransfer:
    transfer = (
        BrokerSavingsTransfer.objects.filter(user=user, pk=transfer_id)
        .select_related(
            "bank_account",
            "broker_ledger_entry",
            "bank_movement",
            "portfolio",
        )
        .first()
    )
    if transfer is None:
        raise _not_found(transfer_id)
    return transfer


def _not_found(transfer_id: int):
    from portfolios.services import PortfolioNotFoundError

    return PortfolioNotFoundError(f"Broker-to-savings transfer {transfer_id} not found.")


def create_broker_savings_transfer(
    user: AbstractBaseUser,
    *,
    portfolio_id: int,
    bank_account_id: int,
    entry_date: date | str,
    currency: str,
    amount,
    note: str = "",
    request_key: str,
    direction: str = BROKER_TO_SAVINGS,
    savings_observation_id: int | None = None,
) -> BrokerSavingsTransferResult:
    from cash.services import (
        parse_ledger_date,
        parse_positive_request_amount,
        validate_cash_currency,
    )
    from portfolios import dates as portfolio_dates

    if direction != BROKER_TO_SAVINGS:
        raise _validation(
            "Only Broker-to-savings transfers are supported. "
            "Savings-to-broker is not available."
        )
    key = _normalize_request_key(request_key)
    parsed_date = parse_ledger_date(entry_date)
    if parsed_date > portfolio_dates.current_date():
        raise _validation(
            "Transfer date cannot be after today. A future date would credit "
            "savings in Current Value before the matching broker debit counts. "
            "Use today or an earlier date."
        )
    ccy = validate_cash_currency(currency)
    requested = parse_positive_request_amount(amount)
    note_text = (note or "").strip()
    digest = _payload_digest(
        portfolio_id=portfolio_id,
        bank_account_id=bank_account_id,
        transfer_date=parsed_date,
        currency=ccy,
        amount=requested,
        note=note_text,
        direction=direction,
        savings_observation_id=savings_observation_id,
    )
    try:
        with db_transaction.atomic():
            transfer, replayed = _create_locked(
                user,
                portfolio_id=portfolio_id,
                bank_account_id=bank_account_id,
                parsed_date=parsed_date,
                currency=ccy,
                amount=requested,
                note=note_text,
                request_key=key,
                direction=direction,
                digest=digest,
                savings_observation_id=savings_observation_id,
            )
    except IntegrityError as exc:
        existing = (
            BrokerSavingsTransfer.objects.filter(user=user, request_key=key)
            .select_related("bank_account", "broker_ledger_entry", "bank_movement")
            .first()
        )
        if existing is None:
            raise
        if existing.payload_digest == digest:
            return BrokerSavingsTransferResult(transfer=existing, replayed=True)
        raise BrokerSavingsTransferConflict(
            "This request key was already used for a different transfer."
        ) from exc
    return BrokerSavingsTransferResult(transfer=transfer, replayed=replayed)


def _create_locked(
    user: AbstractBaseUser,
    *,
    portfolio_id: int,
    bank_account_id: int,
    parsed_date: date,
    currency: str,
    amount: Decimal,
    note: str,
    request_key: str,
    direction: str,
    digest: str,
    savings_observation_id: int | None = None,
) -> tuple[BrokerSavingsTransfer, bool]:
    from cash.services import (
        CashLedgerPoint,
        InsufficientCashError,
        cash_balance_on_date,
        list_ledger_points_for_portfolio,
        validate_non_negative_cash_after_change,
    )
    from debt.bank_account_portfolio import bank_account_associated_portfolio_ids
    from debt.bank_ledger_services import (
        bank_account_has_ledger,
        create_cash_movement,
        lock_bank_account_for_update,
    )
    from debt.models import CashMovementDirection, CashMovementSource, CashMovementType
    from debt.portfolio_value import bank_account_includable_in_scope
    from portfolios.review_locks import acquire_contribution_review_locks
    from portfolios.scope import ResolvedPortfolioScope
    from portfolios.services import PortfolioNotFoundError, get_portfolio

    # Bank account before portfolio, matching other Bank Cash writers.
    account = lock_bank_account_for_update(user, bank_account_id)
    try:
        portfolio = get_portfolio(user, portfolio_id)
    except PortfolioNotFoundError:
        raise
    acquire_contribution_review_locks(
        user=user,
        portfolio_ids=[portfolio.id],
        include_bank_accounts=False,
    )
    portfolio.refresh_from_db()
    account.refresh_from_db()

    existing = (
        BrokerSavingsTransfer.objects.select_for_update()
        .filter(user=user, request_key=request_key)
        .select_related("bank_account", "broker_ledger_entry", "bank_movement")
        .first()
    )
    if existing is not None:
        if existing.payload_digest == digest:
            return existing, True
        raise BrokerSavingsTransferConflict(
            "This request key was already used for a different transfer."
        )

    if portfolio.name == VIRTUAL_ALL_PORTFOLIOS_NAME:
        raise _validation(
            "Choose one real portfolio. All Portfolios cannot record this transfer."
        )
    if not portfolio.is_active:
        raise _validation("Portfolio is inactive.")
    if not account.is_active:
        raise _validation("Savings account must be active.")
    if account.portfolio_id != portfolio.id:
        raise _validation(
            "Savings account must already be linked to this portfolio. "
            "Linking is not part of a transfer."
        )
    if not account.include_in_portfolio_value:
        raise _validation(
            "Savings account must already be included in portfolio value. "
            "This transfer does not change inclusion."
        )
    if account.currency != currency:
        raise _validation(
            "Transfer currency must match the savings account. "
            "Implicit FX is not supported."
        )
    associated = bank_account_associated_portfolio_ids(account.id)
    if associated - {portfolio.id}:
        raise _validation(
            "Savings account activity spans more than this portfolio. "
            "Resolve that before transferring."
        )
    if bank_account_has_ledger(account):
        scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio.id])
        if not bank_account_includable_in_scope(account, scope):
            raise _validation(
                "Savings account is not currently inside this portfolio's value "
                "boundary. A transfer would change combined eligible value, so it "
                "is not supported."
            )

    existing_credit = None
    if savings_observation_id is not None:
        from debt.savings_statement_import import lock_existing_savings_credit

        existing_credit = lock_existing_savings_credit(
            user,
            account,
            amount,
            int(savings_observation_id),
        )

    points = list_ledger_points_for_portfolio(
        portfolio, currency=currency, as_of_date=parsed_date
    )
    available = (
        cash_balance_on_date(points, parsed_date).get(currency, Decimal("0"))
        if points
        else Decimal("0")
    )
    if available < amount:
        raise InsufficientCashError(
            "Insufficient broker cash for this transfer.",
            required=amount,
            available=available,
            shortfall=amount - available,
            currency=currency,
        )
    validate_non_negative_cash_after_change(
        portfolio,
        currency,
        proposed_point=CashLedgerPoint(
            date=parsed_date, currency=currency, amount=-amount
        ),
        from_date=parsed_date,
    )

    leg_note = f"Internal transfer to {account.name}"
    if note:
        leg_note = f"{leg_note}. {note}"
    out_entry = CashLedgerEntry(
        portfolio=portfolio,
        date=parsed_date,
        currency=currency,
        entry_type=CashEntryType.TRANSFER_OUT,
        amount=-amount,
        note=leg_note,
    )
    out_entry.full_clean()
    out_entry.save()

    if existing_credit is None:
        movement = create_cash_movement(
            user,
            bank_account_id=account.id,
            movement_type=CashMovementType.TRANSFER_IN,
            amount=amount,
            movement_date=parsed_date,
            direction=CashMovementDirection.CREDIT,
            portfolio_id=portfolio.id,
            description=f"Internal transfer from broker cash. {note}".strip(),
            source=CashMovementSource.SYSTEM,
        )
    else:
        movement = existing_credit.movement

    transfer = BrokerSavingsTransfer(
        user=user,
        portfolio=portfolio,
        bank_account=account,
        transfer_date=parsed_date,
        currency=currency,
        amount=amount,
        direction=direction,
        request_key=request_key,
        payload_digest=digest,
        note=note,
        broker_ledger_entry=out_entry,
        bank_movement=movement,
    )
    try:
        transfer.save()
    except DjangoValidationError as exc:
        message = "; ".join(exc.messages) if getattr(exc, "messages", None) else str(exc)
        raise _validation(message) from exc
    if existing_credit is not None:
        from debt.savings_statement_import import record_savings_credit_claim

        record_savings_credit_claim(user, existing_credit, transfer)
    return _load_for_response(transfer.id), False
