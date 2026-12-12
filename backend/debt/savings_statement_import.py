"""Reviewed import of a sparse savings statement.

The file is comma-separated ``type,date,amount`` with day-month-year dates and
decimal-point amounts. It has no account, currency, or stable reference.
Preview stores a proposal only. Apply posts accepted rows once, or links a
deposit the user selected to an existing broker transfer without a second cash
posting. A Deposit label is not an external contribution.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import IntegrityError, transaction as db_transaction
from django.utils import timezone

from cash.models import BrokerSavingsTransfer, CashEntryType, CashLedgerEntry
from debt.bank_ledger_services import (
    InsufficientBankBalanceError,
    create_cash_movement,
)
from debt.models import (
    BankAccount,
    CashMovement,
    CashMovementDirection,
    CashMovementSource,
    CashMovementType,
    SavingsStatementBrokerLink,
    SavingsStatementObservation,
    SavingsStatementProposal,
)
from portfolios.dates import current_date

_Q = Decimal("0.0001")
_TYPES = {
    "deposit": ("deposit", "positive", CashMovementType.SAVINGS_DEPOSIT, CashMovementDirection.CREDIT),
    "withdrawal": ("withdrawal", "negative", CashMovementType.SAVINGS_WITHDRAWAL, CashMovementDirection.DEBIT),
    "interest": ("interest", "positive", CashMovementType.SAVINGS_INTEREST, CashMovementDirection.CREDIT),
    "movement": ("movement", "signed", CashMovementType.SAVINGS_MOVEMENT, None),
}
_HEADERS = frozenset({"type", "date", "amount"})
_DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y")


class SavingsStatementError(Exception):
    def __init__(self, message: str, *, code: str, status: int, **payload: Any):
        super().__init__(message)
        self.code = code
        self.status = status
        self.payload = payload


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _money(value: Decimal) -> str:
    return format(value.quantize(_Q), "f")


def _owned_account(user, bank_account_id: int | None) -> BankAccount:
    if bank_account_id is None:
        raise SavingsStatementError(
            "bank_account_id is required. A file name is not an account.",
            code="account",
            status=400,
        )
    account = BankAccount.objects.filter(pk=bank_account_id, user=user, is_active=True).first()
    if account is None:
        raise SavingsStatementError("Savings account not found.", code="not_found", status=404)
    return account


def _parse_date(raw: str) -> date:
    text = (raw or "").strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError("Date must be day-month-year, such as 15-01-2026.")


def _parse_amount(raw: str) -> Decimal:
    text = (raw or "").strip()
    if not text or "," in text or text.count(".") > 1:
        raise ValueError("Amount must use a decimal point and no thousands separator.")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("Amount is not a decimal number.") from exc
    if amount != amount.quantize(_Q):
        raise ValueError("Amount does not fit the cash precision.")
    if amount == 0:
        raise ValueError("Amount must be the non-zero posted cash.")
    return amount.quantize(_Q)


def _parse_file(csv_text: str) -> tuple[str, list[dict[str, Any]], list[str]]:
    text = csv_text.lstrip("\ufeff")
    digest = _sha(text)
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        return digest, [], ["A header row type,date,amount is required."]
    names = [(name or "").strip().lower() for name in reader.fieldnames]
    if set(names) != _HEADERS or len(names) != 3:
        return digest, [], ["The header must be exactly type,date,amount."]
    rows = []
    errors = []
    for offset, raw in enumerate(reader, start=2):
        if any(not isinstance(value, str) for value in raw.values()):
            rows.append(
                {
                    "source_row": offset,
                    "source_line": "",
                    "statement_type": "",
                    "rejected": True,
                    "reason": "Each row must be exactly type, date, and amount.",
                }
            )
            continue
        item = {((key or "").strip().lower()): (value or "").strip() for key, value in raw.items()}
        if not any(item.values()):
            continue
        label = item.get("type") or ""
        key = label.strip().lower().replace(" ", "_")
        spec = _TYPES.get(key)
        source_line = ",".join(item.get(column, "") for column in ("type", "date", "amount"))
        if spec is None:
            rows.append(
                {
                    "source_row": offset,
                    "source_line": source_line,
                    "statement_type": label,
                    "rejected": True,
                    "reason": f"Unsupported statement type {label!r}.",
                }
            )
            continue
        try:
            event_date = _parse_date(item.get("date") or "")
            amount = _parse_amount(item.get("amount") or "")
        except ValueError as exc:
            rows.append(
                {
                    "source_row": offset,
                    "source_line": source_line,
                    "statement_type": label,
                    "rejected": True,
                    "reason": str(exc),
                }
            )
            continue
        normalized, sign, movement_type, direction = spec
        if sign == "positive" and amount <= 0:
            reason = "This statement type must increase savings cash."
        elif sign == "negative" and amount >= 0:
            reason = "This statement type must decrease savings cash."
        elif event_date > current_date():
            reason = "A statement date cannot be in the future."
        else:
            reason = ""
        if reason:
            rows.append(
                {
                    "source_row": offset,
                    "source_line": source_line,
                    "statement_type": label,
                    "rejected": True,
                    "reason": reason,
                }
            )
            continue
        if direction is None:
            direction = CashMovementDirection.CREDIT if amount > 0 else CashMovementDirection.DEBIT
        rows.append(
            {
                "source_row": offset,
                "source_line": source_line,
                "statement_type": label,
                "normalized_type": normalized,
                "movement_type": movement_type,
                "direction": direction,
                "movement_date": event_date,
                "signed_amount": amount,
                "rejected": False,
                "reason": "",
            }
        )
    if not rows and not errors:
        errors.append("The file has no savings row that can be reviewed.")
    return digest, rows, errors


def _decisions(raw: Any) -> dict[int, dict[str, Any]]:
    if raw in (None, ""):
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SavingsStatementError(
                "decisions must be a JSON list.",
                code="decisions",
                status=400,
            ) from exc
    if not isinstance(raw, list):
        raise SavingsStatementError("decisions must be a JSON list.", code="decisions", status=400)
    by_row: dict[int, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict) or "source_row" not in item:
            raise SavingsStatementError(
                "Each decision needs a source_row.",
                code="decisions",
                status=400,
            )
        try:
            source_row = int(item["source_row"])
        except (TypeError, ValueError) as exc:
            raise SavingsStatementError(
                "source_row must be an integer.",
                code="decisions",
                status=400,
            ) from exc
        by_row[source_row] = item
    return by_row


def _history_digest(account: BankAccount) -> str:
    movements = [
        {
            "id": row.id,
            "type": row.movement_type,
            "date": row.movement_date.isoformat(),
            "amount": _money(row.amount),
            "direction": row.direction,
        }
        for row in CashMovement.objects.filter(bank_account=account).order_by("id")
    ]
    observations = [
        {
            "id": row.id,
            "date": row.movement_date.isoformat(),
            "type": row.normalized_type,
            "amount": _money(row.signed_amount),
            "movement_id": row.movement_id,
            "posted": row.posted,
        }
        for row in SavingsStatementObservation.objects.filter(bank_account=account).order_by("id")
    ]
    return _sha(
        _canonical(
            {
                "currency": account.currency,
                "movements": movements,
                "observations": observations,
            }
        )
    )


def _broker_counterpart_ids(entry_ids: list[int]) -> set[int]:
    if not entry_ids:
        return set()
    from transactions.models import BrokerTransferLink

    return set(
        BrokerTransferLink.objects.filter(
            outgoing_component__ledger_entry_id__in=entry_ids,
            outgoing_component__component_role="TRANSFER_OUT",
        ).values_list("outgoing_component__ledger_entry_id", flat=True)
    )


def _savings_claim_taken(entry_id: int, *, observation_id: int | None) -> bool:
    claimed = SavingsStatementBrokerLink.objects.filter(broker_ledger_entry_id=entry_id)
    if observation_id is not None:
        claimed = claimed.exclude(observation_id=observation_id)
    return claimed.exists()


def _candidate_row(*, kind: str, identity: int, event_date, amount: Decimal, currency: str, posted: bool) -> dict[str, Any]:
    return {
        "kind": kind,
        "id": identity,
        "date": event_date.isoformat(),
        "amount": _money(amount),
        "currency": currency,
        "savings_already_posted": posted,
    }


def _candidates(account: BankAccount, amount: Decimal) -> list[dict[str, Any]]:
    """One row per outgoing broker leg. A #87 transfer and its ledger entry are one leg."""
    absolute = abs(amount)
    claimed = set(
        SavingsStatementBrokerLink.objects.filter(
            user_id=account.user_id,
            broker_ledger_entry_id__isnull=False,
        ).values_list("broker_ledger_entry_id", flat=True)
    )
    transfers = list(
        BrokerSavingsTransfer.objects.filter(
            user_id=account.user_id,
            bank_account=account,
            currency=account.currency,
            amount=absolute,
            portfolio_id=account.portfolio_id,
        ).order_by("id")
    )
    represented = {transfer.broker_ledger_entry_id for transfer in transfers}
    bare_entries = []
    if account.portfolio_id:
        bare_entries = list(
            CashLedgerEntry.objects.filter(
                portfolio_id=account.portfolio_id,
                portfolio__user_id=account.user_id,
                currency=account.currency,
                entry_type=CashEntryType.TRANSFER_OUT,
                amount=-absolute,
            )
            .exclude(pk__in=represented)
            .order_by("id")
        )
        owned_elsewhere = set(
            BrokerSavingsTransfer.objects.filter(
                broker_ledger_entry_id__in=[entry.id for entry in bare_entries]
            ).values_list("broker_ledger_entry_id", flat=True)
        )
        bare_entries = [entry for entry in bare_entries if entry.id not in owned_elsewhere]
    unavailable = claimed | _broker_counterpart_ids(
        [transfer.broker_ledger_entry_id for transfer in transfers] + [entry.id for entry in bare_entries]
    )
    rows = []
    for transfer in transfers:
        if transfer.broker_ledger_entry_id in unavailable:
            continue
        rows.append(
            _candidate_row(
                kind="broker_savings_transfer",
                identity=transfer.id,
                event_date=transfer.transfer_date,
                amount=transfer.amount,
                currency=transfer.currency,
                posted=transfer.bank_movement_id is not None,
            )
        )
    for entry in bare_entries:
        if entry.id in unavailable:
            continue
        rows.append(
            _candidate_row(
                kind="broker_ledger_entry",
                identity=entry.id,
                event_date=entry.date,
                amount=abs(entry.amount),
                currency=entry.currency,
                posted=False,
            )
        )
    return rows


def _public_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_row": row["source_row"],
        "statement_type": row.get("statement_type") or "",
        "normalized_type": row.get("normalized_type") or "",
        "date": row["movement_date"].isoformat() if row.get("movement_date") else "",
        "amount": _money(row["signed_amount"]) if row.get("signed_amount") is not None else "",
        "currency": row.get("currency") or "",
        "outcome": row.get("outcome") or "",
        "reason": row.get("reason") or "",
        "blocks_apply": bool(row.get("blocks_apply")),
        "occurrence_index": row.get("occurrence_index"),
        "needs_occurrence_choice": bool(row.get("needs_occurrence_choice")),
        "needs_broker_choice": bool(row.get("needs_broker_choice")),
        "broker_candidates": row.get("broker_candidates") or [],
    }


def _classify(account: BankAccount, parsed_rows: list[dict[str, Any]], decisions: dict[int, dict[str, Any]], *, exact_file: bool) -> list[dict[str, Any]]:
    counts: dict[tuple, list] = defaultdict(list)
    if not exact_file:
        for observation in SavingsStatementObservation.objects.filter(bank_account=account).order_by("id"):
            key = (
                observation.movement_date,
                observation.normalized_type,
                _money(observation.signed_amount),
            )
            counts[key].append(observation)
    incoming_counts: dict[tuple, int] = defaultdict(int)
    used_outgoing: set[int] = set()
    classified = []
    for row in parsed_rows:
        if row.get("rejected"):
            classified.append(
                {
                    **row,
                    "outcome": "rejected",
                    "blocks_apply": True,
                    "occurrence_index": None,
                    "needs_occurrence_choice": False,
                    "needs_broker_choice": False,
                    "broker_candidates": [],
                    "post": False,
                    "currency": account.currency,
                }
            )
            continue
        key = (row["movement_date"], row["normalized_type"], _money(row["signed_amount"]))
        incoming_counts[key] += 1
        occurrence = incoming_counts[key]
        existing = counts.get(key) or []
        decision = decisions.get(row["source_row"]) or {}
        choice = str(decision.get("occurrence") or "").strip().lower()
        candidates = (
            _candidates(account, row["signed_amount"])
            if row["normalized_type"] == "deposit"
            else []
        )
        needs_occurrence = not exact_file and len(existing) > 0
        broker_target = _broker_target(decision)
        needs_broker = (
            not exact_file
            and row["normalized_type"] == "deposit"
            and bool(candidates)
            and choice != "existing"
        )
        outcome = "new"
        reason = ""
        blocks = False
        post = True
        matched_movement_id = None
        if exact_file:
            outcome = "unchanged"
            reason = "This exact file was already applied."
            post = False
            needs_occurrence = False
            needs_broker = False
        elif needs_occurrence and choice not in {"existing", "new"}:
            outcome = "ambiguous"
            reason = (
                "This date, type, and amount already appears on the account. "
                "Choose whether this row is already recorded or an additional occurrence."
            )
            blocks = True
            post = False
        elif needs_occurrence and choice == "existing":
            used = sum(1 for earlier in classified if earlier.get("consumes_existing") == key)
            if used >= len(existing):
                outcome = "rejected"
                reason = "More rows were marked already recorded than exist for this amount."
                blocks = True
                post = False
            else:
                outcome = "unchanged"
                reason = "Reviewed as an observation already on this account. No cash is posted."
                post = False
                matched_movement_id = existing[used].movement_id
                needs_broker = False
        elif broker_target is not None and broker_target.get("unlinked"):
            outcome = "new"
            reason = "Reviewed as savings cash that is not the outgoing broker transfer."
            post = True
            needs_broker = False
        elif broker_target is not None:
            resolved = _resolve_broker_target(account, row["signed_amount"], broker_target)
            entry_id = resolved.get("broker_ledger_entry_id")
            if resolved.get("error"):
                outcome = "rejected"
                reason = resolved["error"]
                blocks = True
                post = False
            elif entry_id in used_outgoing:
                outcome = "rejected"
                reason = "This outgoing transfer is already chosen for another row in this file."
                blocks = True
                post = False
            elif resolved.get("movement_id"):
                used_outgoing.add(entry_id)
                outcome = "linked"
                reason = "Linked to the broker transfer that already posted this savings cash."
                post = False
                matched_movement_id = resolved["movement_id"]
                broker_target = resolved
            else:
                used_outgoing.add(entry_id)
                outcome = "linked"
                reason = "Linked to the outgoing broker transfer. Savings cash is posted once."
                post = True
                broker_target = resolved
        elif needs_broker:
            outcome = "ambiguous"
            reason = (
                "An outgoing broker transfer has this amount. "
                "Select that transfer or mark the deposit unlinked. Nothing is selected automatically."
            )
            blocks = True
            post = False
        occurrence_choice = needs_occurrence and outcome == "ambiguous" and choice not in {"existing", "new"}
        classified.append(
            {
                **row,
                "currency": account.currency,
                "occurrence_index": occurrence,
                "outcome": outcome,
                "reason": reason,
                "blocks_apply": blocks,
                "needs_occurrence_choice": occurrence_choice,
                "needs_broker_choice": needs_broker and outcome == "ambiguous" and not occurrence_choice,
                "broker_candidates": candidates,
                "post": post,
                "matched_movement_id": matched_movement_id,
                "broker_target": broker_target if outcome == "linked" else None,
                "consumes_existing": key if outcome == "unchanged" and choice == "existing" else None,
            }
        )
    return classified


def _broker_target(decision: dict[str, Any]) -> dict[str, Any] | None:
    if decision.get("unlinked") is True:
        return {"unlinked": True}
    transfer_id = decision.get("broker_savings_transfer_id")
    entry_id = decision.get("broker_ledger_entry_id")
    if transfer_id not in (None, "") and entry_id not in (None, ""):
        return {"error": "Choose one broker transfer, not two."}
    if transfer_id not in (None, ""):
        try:
            return {"broker_savings_transfer_id": int(transfer_id)}
        except (TypeError, ValueError):
            return {"error": "broker_savings_transfer_id must be an integer."}
    if entry_id not in (None, ""):
        try:
            return {"broker_ledger_entry_id": int(entry_id)}
        except (TypeError, ValueError):
            return {"error": "broker_ledger_entry_id must be an integer."}
    return None


def _canonical_claim(account: BankAccount, absolute: Decimal, entry: CashLedgerEntry, transfer: BrokerSavingsTransfer | None, *, observation_id: int | None) -> dict[str, Any]:
    if transfer is not None and transfer.bank_account_id != account.id:
        return {
            "error": "This broker transfer belongs to a different savings account.",
            "code": "broker_link",
        }
    if transfer is not None and (
        transfer.user_id != account.user_id
        or transfer.currency != account.currency
        or transfer.amount != absolute
        or transfer.portfolio_id != account.portfolio_id
        or transfer.broker_ledger_entry_id != entry.id
    ):
        return {"error": "Broker savings transfer not found for this account and amount."}
    if entry.id in _broker_counterpart_ids([entry.id]):
        return {
            "error": "This outgoing transfer is already matched to a broker counterpart.",
            "code": "already_linked",
        }
    if _savings_claim_taken(entry.id, observation_id=observation_id):
        return {
            "error": "This outgoing transfer is already linked to another savings deposit.",
            "code": "already_linked",
        }
    movement_id = None
    transfer_id = None
    if transfer is not None and transfer.bank_account_id == account.id:
        transfer_id = transfer.id
        movement_id = transfer.bank_movement_id
    return {
        "broker_ledger_entry_id": entry.id,
        "broker_savings_transfer_id": transfer_id,
        "movement_id": movement_id,
    }


def _resolve_broker_target(
    account: BankAccount,
    signed_amount: Decimal,
    target: dict[str, Any],
    *,
    observation_id: int | None = None,
) -> dict[str, Any]:
    if target.get("error"):
        return target
    if target.get("unlinked"):
        return {"unlinked": True}
    absolute = abs(signed_amount)
    transfer_id = target.get("broker_savings_transfer_id")
    if transfer_id is not None:
        transfer = (
            BrokerSavingsTransfer.objects.filter(pk=transfer_id, user_id=account.user_id)
            .select_related("broker_ledger_entry", "bank_movement")
            .first()
        )
        if transfer is None or transfer.broker_ledger_entry_id is None:
            return {"error": "Broker savings transfer not found for this account and amount."}
        if transfer.bank_account_id != account.id:
            return {"error": "This broker transfer belongs to a different savings account."}
        if (
            transfer.currency != account.currency
            or transfer.amount != absolute
            or transfer.portfolio_id != account.portfolio_id
        ):
            return {"error": "Broker savings transfer not found for this account and amount."}
        return _canonical_claim(
            account,
            absolute,
            transfer.broker_ledger_entry,
            transfer,
            observation_id=observation_id,
        )
    if not account.portfolio_id:
        return {"error": "Outgoing broker transfer not found for this portfolio and amount."}
    entry = (
        CashLedgerEntry.objects.filter(
            pk=target.get("broker_ledger_entry_id"),
            portfolio_id=account.portfolio_id,
            portfolio__user_id=account.user_id,
            currency=account.currency,
            entry_type=CashEntryType.TRANSFER_OUT,
            amount=-absolute,
        ).first()
    )
    if entry is None:
        return {"error": "Outgoing broker transfer not found for this portfolio and amount."}
    transfer = (
        BrokerSavingsTransfer.objects.filter(broker_ledger_entry=entry)
        .select_related("bank_movement")
        .first()
    )
    return _canonical_claim(account, absolute, entry, transfer, observation_id=observation_id)


def _running_balance_ok(account: BankAccount, rows: list[dict[str, Any]]) -> str:
    points = []
    for movement in CashMovement.objects.filter(bank_account=account).order_by("movement_date", "id"):
        signed = movement.amount if movement.direction == CashMovementDirection.CREDIT else -movement.amount
        points.append((movement.movement_date, movement.id, signed))
    for row in rows:
        if row.get("post"):
            points.append((row["movement_date"], row["source_row"], row["signed_amount"]))
    points.sort(key=lambda item: (item[0], item[1]))
    balance = Decimal("0")
    for day, _identity, signed in points:
        balance += signed
        if balance < 0:
            return f"Import would make the savings balance negative on {day.isoformat()}."
    return ""


def _unknown_decision_error(parsed: list[dict[str, Any]], chosen: dict[int, dict[str, Any]]) -> str:
    known = {row["source_row"] for row in parsed}
    unknown = sorted(row for row in chosen if row not in known)
    if not unknown:
        return ""
    return f"Decision source_row {unknown[0]} is not a row in this file."


def preview_savings_statement(
    user,
    *,
    csv_text: str,
    bank_account_id: int | None,
    currency: str | None,
    decisions: Any = None,
) -> dict[str, Any]:
    if len(csv_text or "") > 1_000_000:
        raise SavingsStatementError("The file is too large.", code="file", status=400)
    account = _owned_account(user, bank_account_id)
    requested = (currency or "").strip().upper()
    if not requested:
        raise SavingsStatementError(
            "currency is required and must be the savings account currency.",
            code="currency",
            status=400,
        )
    if requested != account.currency:
        raise SavingsStatementError(
            f"Currency {requested} does not match the savings account ({account.currency}).",
            code="currency",
            status=409,
        )
    file_sha, parsed, file_errors = _parse_file(csv_text)
    chosen = _decisions(decisions)
    unknown = _unknown_decision_error(parsed, chosen)
    if unknown:
        file_errors.append(unknown)
    exact = SavingsStatementProposal.objects.filter(
        user=user,
        bank_account=account,
        currency=account.currency,
        file_sha256=file_sha,
        status=SavingsStatementProposal.Status.APPLIED,
    ).exists()
    rows = _classify(account, parsed, chosen, exact_file=exact)
    balance_error = ""
    if rows and not any(row["blocks_apply"] for row in rows) and not file_errors:
        balance_error = _running_balance_ok(account, rows)
        if balance_error:
            file_errors.append(balance_error)
    can_apply = bool(rows) and not file_errors and not any(row["blocks_apply"] for row in rows)
    public_rows = [_public_row(row) for row in rows]
    proposal = SavingsStatementProposal.objects.create(
        user=user,
        bank_account=account,
        currency=account.currency,
        file_sha256=file_sha,
        history_digest=_history_digest(account),
        plan_digest=_sha(_canonical(public_rows)),
        source_text=csv_text.lstrip("\ufeff"),
        decisions_json=list(chosen.values()),
        plan_json=public_rows,
        status=SavingsStatementProposal.Status.OPEN,
    )
    return {
        "proposal_id": proposal.id,
        "revision": proposal.revision,
        "bank_account_id": account.id,
        "currency": account.currency,
        "posted": False,
        "can_apply": can_apply,
        "file_errors": file_errors,
        "rows": public_rows,
    }


def _apply_rows(user, account: BankAccount, proposal: SavingsStatementProposal, rows: list[dict[str, Any]]) -> dict[str, Any]:
    created_ids = []
    linked_ids = []
    ordered = sorted(
        [row for row in rows if not row.get("rejected")],
        key=lambda row: (row["movement_date"], row["source_row"]),
    )
    observation_ids = []
    for row in ordered:
        if row["outcome"] == "unchanged":
            continue
        movement = None
        if row.get("post"):
            movement = create_cash_movement(
                user,
                bank_account_id=account.id,
                movement_type=row["movement_type"],
                amount=abs(row["signed_amount"]),
                movement_date=row["movement_date"],
                direction=row["direction"],
                portfolio_id=account.portfolio_id,
                description=f"Savings statement {row['normalized_type']}",
                source=CashMovementSource.SYSTEM,
            )
            created_ids.append(movement.id)
        elif row.get("matched_movement_id"):
            movement = CashMovement.objects.filter(
                pk=row["matched_movement_id"],
                bank_account=account,
                user=user,
            ).first()
        if movement is not None and (row.get('broker_target') or {}).get('broker_ledger_entry_id'):
            _assert_no_external_funding(movement)
        observation = SavingsStatementObservation.objects.create(
            user=user,
            bank_account=account,
            proposal=proposal,
            source_row=row["source_row"],
            source_line=row["source_line"],
            statement_type=row["statement_type"],
            normalized_type=row["normalized_type"],
            movement_date=row["movement_date"],
            signed_amount=row["signed_amount"],
            currency=account.currency,
            occurrence_index=row["occurrence_index"] or 1,
            movement=movement,
            posted=bool(row.get("post")),
        )
        target = row.get("broker_target") or {}
        if target.get("broker_ledger_entry_id"):
            SavingsStatementBrokerLink.objects.create(
                user=user,
                observation=observation,
                broker_savings_transfer_id=target.get("broker_savings_transfer_id"),
                broker_ledger_entry_id=target["broker_ledger_entry_id"],
            )
            linked_ids.append(observation.id)
        observation_ids.append(observation.id)
    return {
        "proposal_id": proposal.id,
        "revision": proposal.revision,
        "bank_account_id": account.id,
        "currency": account.currency,
        "replayed": False,
        "posted": bool(created_ids),
        "created_movement_ids": created_ids,
        "observation_ids": observation_ids,
        "linked_observation_ids": linked_ids,
    }


def apply_savings_statement(
    user,
    *,
    proposal_id: int,
    bank_account_id: int,
    currency: str,
    revision: int,
) -> dict[str, Any]:
    try:
        bank_account_id = int(bank_account_id)
        proposal_id = int(proposal_id)
        revision = int(revision)
    except (TypeError, ValueError) as exc:
        raise SavingsStatementError(
            "proposal_id, bank_account_id, and revision are required integers.",
            code="apply",
            status=400,
        ) from exc
    requested = (currency or "").strip().upper()
    with db_transaction.atomic():
        proposal = (
            SavingsStatementProposal.objects.select_for_update()
            .filter(pk=proposal_id, user=user)
            .first()
        )
        if proposal is None:
            raise SavingsStatementError("Import preview not found.", code="not_found", status=404)
        if proposal.bank_account_id != bank_account_id or proposal.currency != requested:
            raise SavingsStatementError(
                "Account or currency binding does not match this preview.",
                code="binding_changed",
                status=409,
            )
        if proposal.revision != revision:
            raise SavingsStatementError("Preview revision does not match.", code="stale_revision", status=409)
        if proposal.status == SavingsStatementProposal.Status.APPLIED:
            stored = dict(proposal.result_json or {})
            stored["replayed"] = True
            stored["posted"] = False
            return stored
        account = BankAccount.objects.select_for_update().filter(pk=proposal.bank_account_id, user=user).first()
        if account is None or not account.is_active:
            raise SavingsStatementError("Savings account not found.", code="not_found", status=404)
        if account.currency != proposal.currency:
            raise SavingsStatementError(
                "The savings account currency changed after the preview.",
                code="currency_changed",
                status=409,
            )
        if _history_digest(account) != proposal.history_digest:
            raise SavingsStatementError(
                "Preview is stale because the savings history changed.",
                code="stale_proposal",
                status=409,
            )
        file_sha, parsed, file_errors = _parse_file(proposal.source_text)
        unknown = _unknown_decision_error(parsed, _decisions(proposal.decisions_json))
        if unknown:
            file_errors.append(unknown)
        exact = SavingsStatementProposal.objects.filter(
            user=user,
            bank_account=account,
            currency=account.currency,
            file_sha256=file_sha,
            status=SavingsStatementProposal.Status.APPLIED,
        ).exists()
        rows = _classify(account, parsed, _decisions(proposal.decisions_json), exact_file=exact)
        public_rows = [_public_row(row) for row in rows]
        if _sha(_canonical(public_rows)) != proposal.plan_digest:
            raise SavingsStatementError(
                "Preview is stale because classification no longer matches this revision.",
                code="stale_proposal",
                status=409,
            )
        balance_error = _running_balance_ok(account, rows) if not any(row["blocks_apply"] for row in rows) else ""
        if file_errors or balance_error or any(row["blocks_apply"] for row in rows):
            raise SavingsStatementError(
                balance_error or (file_errors[0] if file_errors else "Import is blocked."),
                code="blocked",
                status=409,
            )
        _relock_outgoing_claims(account, rows)
        try:
            with db_transaction.atomic():
                result = _apply_rows(user, account, proposal, rows)
        except InsufficientBankBalanceError as exc:
            raise SavingsStatementError(str(exc), code="insufficient_balance", status=409) from exc
        except IntegrityError as exc:
            raise SavingsStatementError(
                "This outgoing transfer is already linked to another savings deposit.",
                code="already_linked",
                status=409,
            ) from exc
        proposal.status = SavingsStatementProposal.Status.APPLIED
        proposal.result_json = result
        proposal.applied_at = timezone.now()
        proposal.save(update_fields=["status", "result_json", "applied_at"])
        return result


def lock_existing_savings_credit(user, account: BankAccount, amount: Decimal, observation_id: int):
    """Lock one posted, unclaimed statement deposit on this account.

    The caller already holds the bank-account row lock. This does not post cash.
    """
    observation = (
        SavingsStatementObservation.objects.select_for_update()
        .filter(pk=observation_id, user=user)
        .first()
    )
    if observation is None or observation.bank_account_id != account.id:
        raise SavingsStatementError(
            "That savings deposit was not found on this account.",
            code="existing_credit",
            status=404,
        )
    if observation.normalized_type != "deposit" or observation.currency != account.currency:
        raise SavingsStatementError(
            "That savings deposit was not found on this account.",
            code="existing_credit",
            status=404,
        )
    if observation.signed_amount != amount:
        raise SavingsStatementError(
            "The selected savings deposit amount does not match this transfer.",
            code="existing_credit",
            status=409,
        )
    if not observation.posted or observation.movement_id is None:
        raise SavingsStatementError(
            "This statement row did not post a savings credit. "
            "Leave the existing deposit unset to record a new savings credit.",
            code="existing_credit",
            status=409,
        )
    movement = (
        CashMovement.objects.select_for_update()
        .filter(pk=observation.movement_id)
        .first()
    )
    if (
        movement is None
        or movement.movement_type != CashMovementType.SAVINGS_DEPOSIT
        or movement.direction != CashMovementDirection.CREDIT
        or movement.amount != amount
        or movement.currency != account.currency
        or movement.bank_account_id != account.id
        or movement.user_id != user.id
        or movement.portfolio_id != account.portfolio_id
    ):
        raise SavingsStatementError(
            "The selected row is not an unclaimed savings deposit credit on this account.",
            code="existing_credit",
            status=409,
        )
    if SavingsStatementBrokerLink.objects.filter(observation=observation).exists():
        raise SavingsStatementError(
            "This savings deposit is already linked to an outgoing transfer.",
            code="already_linked",
            status=409,
        )
    if BrokerSavingsTransfer.objects.filter(bank_movement=movement).exists():
        raise SavingsStatementError(
            "This savings deposit is already the credit for a broker transfer.",
            code="already_linked",
            status=409,
        )
    _assert_no_external_funding(movement)
    return observation


def _assert_no_external_funding(movement):
    from debt.savings_funding import assert_not_external, FundingReviewError
    try:
        assert_not_external(movement)
    except FundingReviewError as exc:
        raise SavingsStatementError(exc.detail, code=exc.code, status=exc.status) from exc


def record_savings_credit_claim(user, observation: SavingsStatementObservation, transfer: BrokerSavingsTransfer) -> None:
    """Claim the outgoing leg for a deposit that is already the savings credit."""
    try:
        with db_transaction.atomic():
            SavingsStatementBrokerLink.objects.create(
                user=user,
                observation=observation,
                broker_savings_transfer=transfer,
                broker_ledger_entry=transfer.broker_ledger_entry,
            )
    except IntegrityError as exc:
        raise SavingsStatementError(
            "This savings deposit is already linked to an outgoing transfer.",
            code="already_linked",
            status=409,
        ) from exc


def _both_credits_already_posted(observation: SavingsStatementObservation, target: dict[str, Any]) -> bool:
    own = observation.movement_id
    theirs = target.get("movement_id")
    return bool(own and theirs and own != theirs)


def _resolve_posted_link_target(
    account: BankAccount,
    observation: SavingsStatementObservation,
    requested: dict[str, Any],
) -> dict[str, Any]:
    if observation.normalized_type == "deposit":
        return _resolve_broker_target(
            account, observation.signed_amount, requested, observation_id=observation.id
        )
    # This is evidence for two existing postings, not a savings-to-broker
    # transfer creation path. A signed Movement may carry an internal debit.
    movement = observation.movement
    if (
        observation.normalized_type not in {"withdrawal", "movement"}
        or observation.signed_amount >= 0
        or not observation.posted
        or movement is None
        or movement.user_id != account.user_id
        or movement.bank_account_id != account.id
        or movement.portfolio_id != account.portfolio_id
        or movement.currency != account.currency
        or observation.currency != account.currency
        or movement.movement_type not in {
            CashMovementType.SAVINGS_WITHDRAWAL,
            CashMovementType.SAVINGS_MOVEMENT,
        }
        or movement.direction != CashMovementDirection.DEBIT
        or movement.amount != -observation.signed_amount
        or movement.movement_date != observation.movement_date
        or movement.is_reversal
        or movement.reversal_rows.exists()
        or not account.is_active
        or not account.include_in_portfolio_value
        or requested.get("broker_savings_transfer_id") is not None
    ):
        return {"error": "Choose an effective posted savings withdrawal and an incoming broker transfer."}
    entry = CashLedgerEntry.objects.filter(
        pk=requested.get("broker_ledger_entry_id"),
        portfolio_id=account.portfolio_id,
        portfolio__user_id=account.user_id,
        currency=account.currency,
        entry_type=CashEntryType.TRANSFER_IN,
        amount=-observation.signed_amount,
        is_reversal=False,
        broker_import_components__component_role="TRANSFER_IN",
        broker_import_components__portfolio_id=account.portfolio_id,
        broker_import_components__proposal__status="APPLIED",
    ).first()
    if entry is None or entry.reversal_rows.exists() or entry.transfer_group_id:
        return {"error": "Incoming imported broker transfer not found for this portfolio and amount."}
    return _canonical_claim(
        account, abs(observation.signed_amount), entry, None, observation_id=observation.id
    )


def link_savings_statement_broker_transfer(
    user,
    *,
    observation_id: int,
    broker_savings_transfer_id: int | None = None,
    broker_ledger_entry_id: int | None = None,
) -> dict[str, Any]:
    """Link existing opposite account postings. Never create or rewrite cash."""
    if (broker_savings_transfer_id is None) == (broker_ledger_entry_id is None):
        raise SavingsStatementError(
            "Choose one outgoing broker transfer.",
            code="broker_link",
            status=400,
        )
    with db_transaction.atomic():
        # Bank account before the observation, matching broker-to-savings creation.
        peeked = (
            SavingsStatementObservation.objects.filter(pk=observation_id, user=user)
            .only("id", "bank_account_id")
            .first()
        )
        if peeked is None:
            raise SavingsStatementError("Statement row not found.", code="not_found", status=404)
        account = (
            BankAccount.objects.select_for_update()
            .filter(pk=peeked.bank_account_id, user=user)
            .first()
        )
        if account is None:
            raise SavingsStatementError("Statement row not found.", code="not_found", status=404)
        observation = (
            SavingsStatementObservation.objects.select_for_update()
            .filter(pk=observation_id, user=user, bank_account=account)
            .select_related("bank_account")
            .first()
        )
        if observation is None:
            raise SavingsStatementError("Statement row not found.", code="not_found", status=404)
        from portfolios.review_locks import acquire_contribution_review_locks

        review_portfolio_ids = []
        if account.portfolio_id:
            review_portfolio_ids.append(account.portfolio_id)
        if broker_ledger_entry_id:
            entry_portfolio_id = (
                CashLedgerEntry.objects.filter(pk=broker_ledger_entry_id)
                .values_list("portfolio_id", flat=True)
                .first()
            )
            if entry_portfolio_id:
                review_portfolio_ids.append(entry_portfolio_id)
        if broker_savings_transfer_id:
            from cash.models import BrokerSavingsTransfer

            transfer_portfolio_id = (
                BrokerSavingsTransfer.objects.filter(pk=broker_savings_transfer_id, user=user)
                .values_list("portfolio_id", flat=True)
                .first()
            )
            if transfer_portfolio_id:
                review_portfolio_ids.append(transfer_portfolio_id)
        # The savings account row is already locked. Do not lock bank accounts again.
        acquire_contribution_review_locks(
            user=user,
            portfolio_ids=review_portfolio_ids,
            include_bank_accounts=False,
        )
        if observation.movement_id:
            _assert_no_external_funding(observation.movement)
        requested = {
            "broker_savings_transfer_id": broker_savings_transfer_id,
            "broker_ledger_entry_id": broker_ledger_entry_id,
        }
        target = _resolve_posted_link_target(account, observation, requested)
        if target.get("error"):
            raise SavingsStatementError(
                target["error"],
                code=target.get("code") or "broker_link",
                status=409,
            )
        CashLedgerEntry.objects.select_for_update().get(pk=target["broker_ledger_entry_id"])
        target = _resolve_posted_link_target(account, observation, requested)
        if target.get("error"):
            raise SavingsStatementError(
                target["error"],
                code=target.get("code") or "already_linked",
                status=409,
            )
        existing = SavingsStatementBrokerLink.objects.filter(observation=observation).first()
        if existing is not None:
            if existing.broker_ledger_entry_id == target["broker_ledger_entry_id"]:
                return {
                    "link_id": existing.id,
                    "replayed": True,
                    "posted": False,
                    "created_movement_ids": [],
                    "observation_id": observation.id,
                }
            raise SavingsStatementError(
                "This statement row is already linked to a different transfer.",
                code="already_linked",
                status=409,
            )
        if _both_credits_already_posted(observation, target):
            raise SavingsStatementError(
                "This savings deposit and this broker transfer are already both posted. "
                "Both credits stay in Current Value. This link does not remove either credit. "
                "A correction is later work.",
                code="both_already_posted",
                status=409,
            )
        before = CashMovement.objects.filter(bank_account=account).count()
        broker_before = CashLedgerEntry.objects.filter(portfolio_id=account.portfolio_id).count()
        try:
            with db_transaction.atomic():
                link = SavingsStatementBrokerLink.objects.create(
                    user=user,
                    observation=observation,
                    broker_savings_transfer_id=target.get("broker_savings_transfer_id"),
                    broker_ledger_entry_id=target["broker_ledger_entry_id"],
                )
        except IntegrityError as exc:
            winner = SavingsStatementBrokerLink.objects.filter(
                broker_ledger_entry_id=target["broker_ledger_entry_id"]
            ).first()
            if winner is not None and winner.observation_id == observation.id:
                return {
                    "link_id": winner.id,
                    "replayed": True,
                    "posted": False,
                    "created_movement_ids": [],
                    "observation_id": observation.id,
                }
            raise SavingsStatementError(
                "This outgoing transfer is already linked to another savings deposit.",
                code="already_linked",
                status=409,
            ) from exc
        after = CashMovement.objects.filter(bank_account=account).count()
        broker_after = CashLedgerEntry.objects.filter(portfolio_id=account.portfolio_id).count()
        if after != before or broker_after != broker_before:
            raise SavingsStatementError(
                "Linking changed the cash ledger.",
                code="broker_link",
                status=409,
            )
        return {
            "link_id": link.id,
            "replayed": False,
            "posted": False,
            "created_movement_ids": [],
            "observation_id": observation.id,
        }


def _relock_outgoing_claims(account: BankAccount, rows: list[dict[str, Any]]) -> None:
    entry_ids = sorted(
        {
            row["broker_target"]["broker_ledger_entry_id"]
            for row in rows
            if (row.get("broker_target") or {}).get("broker_ledger_entry_id")
        }
    )
    if not entry_ids:
        return
    locked = list(
        CashLedgerEntry.objects.select_for_update().filter(pk__in=entry_ids).order_by("id")
    )
    if len(locked) != len(entry_ids):
        raise SavingsStatementError(
            "Outgoing broker transfer not found for this portfolio and amount.",
            code="broker_link",
            status=409,
        )
    for row in rows:
        target = row.get("broker_target") or {}
        if not target.get("broker_ledger_entry_id"):
            continue
        again = _resolve_broker_target(
            account,
            row["signed_amount"],
            {
                "broker_savings_transfer_id": target.get("broker_savings_transfer_id"),
                "broker_ledger_entry_id": target.get("broker_ledger_entry_id"),
            },
        )
        if again.get("error") or again.get("broker_ledger_entry_id") != target.get("broker_ledger_entry_id"):
            raise SavingsStatementError(
                again.get("error") or "This outgoing transfer is already linked to another savings deposit.",
                code="already_linked",
                status=409,
            )
        if again.get("movement_id"):
            row["post"] = False
            row["matched_movement_id"] = again["movement_id"]
        row["broker_target"] = again


def list_unlinked_savings_deposits(user, *, bank_account_id: int | None) -> dict[str, Any]:
    """Owned applied deposits that are not yet linked. Does not post cash."""
    account = _owned_account(user, bank_account_id)
    rows = []
    observations = SavingsStatementObservation.objects.filter(
        user=user,
        bank_account=account,
        normalized_type="deposit",
        broker_link__isnull=True,
    ).order_by("movement_date", "id")
    for observation in observations:
        rows.append(
            {
                "observation_id": observation.id,
                "date": observation.movement_date.isoformat(),
                "amount": _money(observation.signed_amount),
                "currency": observation.currency,
                "statement_type": observation.statement_type,
                "posted": bool(observation.posted and observation.movement_id),
                "broker_candidates": _candidates(account, observation.signed_amount),
            }
        )
    return {
        "bank_account_id": account.id,
        "currency": account.currency,
        "rows": rows,
    }
