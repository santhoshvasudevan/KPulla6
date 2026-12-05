from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha1

from django.db import transaction

from cash.models import CashEntryType, CashLedgerEntry, CashTransferGroup
from debt.models import BankAccount, CashMovement
from finance.bank_cash import signed_movement_amount
from portfolios.models import (
    ContributionCoverageCheckpoint,
    ContributionCoverageConfirmation,
    ContributionEvidenceRecord,
)
from portfolios.net_contributions_service import (
    _effective_bank_movements,
    _effective_broker_entries,
    build_net_contributions_report,
)
from portfolios.review_locks import acquire_locks_for_scope
from portfolios.scope import ResolvedPortfolioScope


class EvidenceValidationError(ValueError):
    """Raised when evidence cannot be accepted as qualifying review evidence."""


def _scope_filter(scope: ResolvedPortfolioScope) -> dict:
    if scope.kind == "single":
        return {"scope_kind": "single", "portfolio_id": scope.portfolio_ids[0]}
    return {"scope_kind": "all", "portfolio__isnull": True}


def _excluded_account_funding_fingerprint(*, user, account_id: int, scope: ResolvedPortfolioScope) -> str:
    """Fingerprint effective portfolio-linked funding on an excluded account at review time."""
    rows = _effective_bank_movements(
        list(
            CashMovement.objects.filter(
                user=user,
                bank_account_id=account_id,
                portfolio_id__in=scope.portfolio_ids,
            ).order_by("id")
        )
    )
    return _fingerprint_rows(
        (
            row.id,
            row.movement_date,
            row.movement_type,
            row.amount,
            row.direction,
            row.currency,
            row.portfolio_id,
        )
        for row in rows
    )


def _required_coverage_components(*, user, scope: ResolvedPortfolioScope) -> list[dict]:
    """Account/currency components that must be evidenced for complete coverage."""
    from debt.portfolio_value import bank_account_includable_in_scope

    components: list[dict] = []
    broker_entries = _effective_broker_entries(
        list(CashLedgerEntry.objects.filter(portfolio_id__in=scope.portfolio_ids))
    )
    broker_keys: set[tuple[int, str]] = {
        (entry.portfolio_id, (entry.currency or "").upper()) for entry in broker_entries
    }
    for portfolio_id, currency in sorted(broker_keys):
        components.append(
            {
                "account_kind": "BROKER",
                "bank_account_id": None,
                "currency": currency,
                "portfolio_id": portfolio_id,
                "label": f"broker portfolio={portfolio_id} {currency}",
            }
        )

    accounts = list(
        BankAccount.objects.filter(user=user, is_active=True).select_related("portfolio")
    )
    for account in accounts:
        if not bank_account_includable_in_scope(account, scope):
            continue
        linked = _effective_bank_movements(
            list(
                CashMovement.objects.filter(
                    user=user,
                    bank_account_id=account.id,
                )
            )
        )
        # Eligibility is account-scoped, just as in contribution reporting. A
        # supported bank movement need not carry its own portfolio tag.
        if not linked:
            continue
        currency = (account.currency or "").upper()
        components.append(
            {
                "account_kind": "BANK",
                "bank_account_id": account.id,
                "currency": currency,
                "portfolio_id": account.portfolio_id,
                "label": f"bank_account:{account.id} {currency}",
            }
        )
    return components


def _opening_evidence_covers_component(row: ContributionEvidenceRecord, component: dict) -> bool:
    if row.classification != "OPENING_CAPITAL" or not row.is_valid:
        return False
    identity = (row.source_identity or "").strip().lower()
    if component["account_kind"] == "BROKER":
        return identity.startswith("broker_opening") or identity.startswith("broker:")
    bank_id = component["bank_account_id"]
    return identity in {
        f"bank_opening:{bank_id}",
        f"bank_account:{bank_id}",
    } or identity.startswith(f"bank_opening:{bank_id}:")


def _checkpoint_covers_component(checkpoint: dict, component: dict, scope: ResolvedPortfolioScope) -> bool:
    if (checkpoint.get("account_kind") or "").upper() != component["account_kind"]:
        return False
    if (checkpoint.get("currency") or "").upper() != component["currency"]:
        return False
    if component["account_kind"] == "BANK":
        return checkpoint.get("bank_account_id") == component["bank_account_id"]
    # Broker checkpoints cover the scope; single-scope checkpoints are portfolio-bound.
    if scope.kind == "single":
        return checkpoint.get("portfolio_id") in (None, component["portfolio_id"], scope.portfolio_ids[0])
    return True


def _fingerprint_rows(rows) -> str:
    """Deterministic hash of ordered row tuples (detects create/edit/delete, not only tips)."""
    materialized = list(rows)
    payload = "|".join(
        ",".join("" if part is None else str(part) for part in row) for row in materialized
    )
    return f"{len(materialized)}:{sha1(payload.encode('utf-8')).hexdigest()}"


def compute_reconciliation_revision(*, user, scope: ResolvedPortfolioScope) -> str:
    """Fingerprint reporting boundary and all relevant source/evidence rows (read-only)."""
    from debt.models import BankAccount
    from debt.portfolio_value import bank_account_includable_in_scope
    from portfolios.models import Portfolio

    includable_account_ids = {
        account.id
        for account in BankAccount.objects.filter(user=user, is_active=True).select_related(
            "portfolio"
        )
        if bank_account_includable_in_scope(account, scope)
    }

    ledger_fp = _fingerprint_rows(
        CashLedgerEntry.objects.filter(portfolio_id__in=scope.portfolio_ids)
        .order_by("id")
        .values_list(
            "id",
            "updated_at",
            "date",
            "entry_type",
            "amount",
            "currency",
            "is_reversal",
            "reverses_id",
            "portfolio_id",
        )
    )
    bank_fp = _fingerprint_rows(
        CashMovement.objects.filter(user=user)
        .filter(
            models_q_portfolio_or_includable(
                scope_portfolio_ids=scope.portfolio_ids,
                includable_account_ids=includable_account_ids,
            )
        )
        .order_by("id")
        .values_list(
            "id",
            "updated_at",
            "movement_date",
            "movement_type",
            "amount",
            "direction",
            "currency",
            "is_reversal",
            "reverses_id",
            "bank_account_id",
            "portfolio_id",
        )
    )
    transfer_fp = _fingerprint_rows(
        CashTransferGroup.objects.filter(
            models_q_transfer_in_scope(scope.portfolio_ids)
        )
        .order_by("id")
        .values_list(
            "id",
            "updated_at",
            "date",
            "source_portfolio_id",
            "target_portfolio_id",
            "source_amount",
            "target_amount",
            "source_currency",
            "target_currency",
        )
    )
    account_fp = _fingerprint_rows(
        BankAccount.objects.filter(user=user)
        .order_by("id")
        .values_list(
            "id",
            "updated_at",
            "include_in_portfolio_value",
            "is_active",
            "portfolio_id",
            "currency",
        )
    )
    portfolio_fp = _fingerprint_rows(
        Portfolio.objects.filter(id__in=scope.portfolio_ids)
        .order_by("id")
        .values_list("id", "updated_at", "is_active", "base_currency")
    )
    sf = _scope_filter(scope)
    checkpoint_fp = _fingerprint_rows(
        ContributionCoverageCheckpoint.objects.filter(user=user, **sf)
        .order_by("id")
        .values_list(
            "id",
            "updated_at",
            "opening_date",
            "checkpoint_date",
            "currency",
            "opening_cash_native",
            "closing_cash_native",
            "account_kind",
            "bank_account_id",
            "superseded_at",
            "superseded_by_id",
        )
    )
    evidence_fp = _fingerprint_rows(
        ContributionEvidenceRecord.objects.filter(user=user, **sf)
        .order_by("id")
        .values_list(
            "id",
            "updated_at",
            "classification",
            "source_identity",
            "counterpart_identity",
            "evidence_reference",
            "is_valid",
        )
    )
    # Confirmations are deliberately omitted: they bind to a source revision rather
    # than participating in it (including them would invalidate every confirmation).
    parts = [
        ",".join(str(pid) for pid in sorted(scope.portfolio_ids)),
        ledger_fp,
        bank_fp,
        transfer_fp,
        account_fp,
        portfolio_fp,
        checkpoint_fp,
        evidence_fp,
    ]
    return sha1("|".join(parts).encode("utf-8")).hexdigest()


def models_q_portfolio_or_includable(*, scope_portfolio_ids, includable_account_ids):
    from django.db.models import Q

    return Q(portfolio_id__in=scope_portfolio_ids) | Q(
        bank_account_id__in=includable_account_ids
    )


def models_q_transfer_in_scope(portfolio_ids: list[int]):
    from django.db.models import Q

    return Q(source_portfolio_id__in=portfolio_ids) | Q(target_portfolio_id__in=portfolio_ids)


def _broker_movements_sum(*, portfolio_ids: list[int], currency: str, opening_date, closing_date) -> Decimal:
    total = Decimal("0")
    rows = CashLedgerEntry.objects.filter(
        portfolio_id__in=portfolio_ids,
        currency=currency,
        date__gt=opening_date,
        date__lte=closing_date,
    ).values_list("amount", flat=True)
    for amount in rows:
        total += Decimal(str(amount))
    return total


def _bank_movements_sum(*, user, bank_account_id: int, currency: str, opening_date, closing_date) -> Decimal:
    # Native balance reconciliation includes each dated posting, including the
    # opposite posting of an audited reversal (even across coverage boundaries).
    total = Decimal("0")
    rows = CashMovement.objects.filter(
        user=user,
        bank_account_id=bank_account_id,
        currency=currency,
        movement_date__gt=opening_date,
        movement_date__lte=closing_date,
    ).only("amount", "direction")
    for row in rows:
        total += signed_movement_amount(Decimal(str(row.amount)), row.direction)
    return total


def evaluate_checkpoint(checkpoint: ContributionCoverageCheckpoint, *, user, scope: ResolvedPortfolioScope) -> dict:
    opening_date = checkpoint.opening_date or checkpoint.checkpoint_date
    account_kind = (checkpoint.account_kind or "BROKER").upper()
    if account_kind == "BANK":
        if checkpoint.bank_account_id is None:
            movement_total = Decimal("0")
            recorded_expected = Decimal(str(checkpoint.opening_cash_native))
            blockers = ["missing_bank_account"]
        else:
            movement_total = _bank_movements_sum(
                user=user,
                bank_account_id=checkpoint.bank_account_id,
                currency=checkpoint.currency,
                opening_date=opening_date,
                closing_date=checkpoint.checkpoint_date,
            )
            recorded_expected = Decimal(str(checkpoint.opening_cash_native)) + movement_total
            blockers = []
    else:
        movement_total = _broker_movements_sum(
            portfolio_ids=scope.portfolio_ids,
            currency=checkpoint.currency,
            opening_date=opening_date,
            closing_date=checkpoint.checkpoint_date,
        )
        recorded_expected = Decimal(str(checkpoint.opening_cash_native)) + movement_total
        blockers = []

    unexplained = Decimal(str(checkpoint.closing_cash_native)) - recorded_expected
    matched = abs(unexplained) <= Decimal("0.0001")
    has_evidence_ref = bool((checkpoint.evidence_reference or "").strip())
    return {
        "id": checkpoint.id,
        "account_kind": account_kind,
        "bank_account_id": checkpoint.bank_account_id,
        "portfolio_id": checkpoint.portfolio_id,
        "currency": checkpoint.currency,
        "opening_date": opening_date.isoformat(),
        "checkpoint_date": checkpoint.checkpoint_date.isoformat(),
        "opening_cash_native": float(checkpoint.opening_cash_native),
        "closing_cash_native": float(checkpoint.closing_cash_native),
        "covered_period_movements_native": float(movement_total),
        "expected_closing_native": float(recorded_expected),
        "unexplained_difference": float(unexplained),
        "matched": matched,
        "evidence_reference": checkpoint.evidence_reference or None,
        "note": checkpoint.note or None,
        "is_active": checkpoint.superseded_at is None,
        "supersedes_id": checkpoint.supersedes_id,
        "superseded_by_id": checkpoint.superseded_by_id,
        "superseded_at": checkpoint.superseded_at.isoformat() if checkpoint.superseded_at else None,
        "superseded_by_user_id": checkpoint.superseded_by_user_id,
        "correction_reason": checkpoint.correction_reason or None,
        "created_by_id": checkpoint.created_by_id,
        "created_at": checkpoint.created_at.isoformat() if checkpoint.created_at else None,
        "blockers": blockers
        + ([] if matched else ["unexplained_cash_difference"])
        + ([] if has_evidence_ref else ["missing_checkpoint_evidence"]),
    }


def _parse_identity(identity: str) -> tuple[str, str]:
    raw = (identity or "").strip()
    if ":" not in raw:
        raise EvidenceValidationError(
            "source_identity must look like broker_ledger:<id>, bank_movement:<id>, "
            "bank_account:<id>, or transfer_group:<id>"
        )
    kind, value = raw.split(":", 1)
    kind = kind.strip().lower()
    value = value.strip()
    if not kind or not value:
        raise EvidenceValidationError("source_identity is incomplete")
    return kind, value


def _parse_numeric_id(kind: str, value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise EvidenceValidationError(f"{kind} identity must use a numeric id, got {value!r}") from exc


def _owned_broker_ledger(*, user, entry_id: int) -> CashLedgerEntry:
    try:
        entry = CashLedgerEntry.objects.select_related("portfolio", "transfer_group").get(pk=entry_id)
    except CashLedgerEntry.DoesNotExist as exc:
        raise EvidenceValidationError(f"Broker ledger entry {entry_id} was not found") from exc
    if entry.portfolio.user_id != user.id:
        raise EvidenceValidationError("Broker ledger entry belongs to another owner")
    return entry


def _owned_bank_movement(*, user, movement_id: int) -> CashMovement:
    try:
        movement = CashMovement.objects.select_related("bank_account", "portfolio").get(pk=movement_id)
    except CashMovement.DoesNotExist as exc:
        raise EvidenceValidationError(f"Bank movement {movement_id} was not found") from exc
    if movement.user_id != user.id:
        raise EvidenceValidationError("Bank movement belongs to another owner")
    return movement


def _owned_transfer_group(*, user, group_id: int) -> CashTransferGroup:
    try:
        group = CashTransferGroup.objects.select_related("source_portfolio", "target_portfolio").get(pk=group_id)
    except CashTransferGroup.DoesNotExist as exc:
        raise EvidenceValidationError(f"Transfer group {group_id} was not found") from exc
    if group.source_portfolio.user_id != user.id or group.target_portfolio.user_id != user.id:
        raise EvidenceValidationError("Transfer group belongs to another owner")
    return group


def validate_evidence_payload(
    *,
    user,
    scope: ResolvedPortfolioScope,
    classification: str,
    source_identity: str,
    counterpart_identity: str = "",
    evidence_reference: str = "",
    note: str = "",
) -> dict:
    classification = (classification or "").strip().upper()
    source_identity = (source_identity or "").strip()
    counterpart_identity = (counterpart_identity or "").strip()

    if classification == "PROVENANCE_NOTE":
        if not source_identity:
            raise EvidenceValidationError("Provenance notes require a source identity label")
        return {
            "classification": classification,
            "source_identity": source_identity,
            "counterpart_identity": counterpart_identity,
            "evidence_reference": evidence_reference or "",
            "note": note or "",
            "is_valid": True,
            "resolves": [],
        }

    if classification == "OPENING_CAPITAL":
        if not source_identity:
            raise EvidenceValidationError("Opening capital evidence requires a source identity")
        if not (evidence_reference or "").strip() and not (note or "").strip():
            raise EvidenceValidationError("Opening capital evidence requires an evidence reference or note")
        return {
            "classification": classification,
            "source_identity": source_identity,
            "counterpart_identity": counterpart_identity,
            "evidence_reference": evidence_reference or "",
            "note": note or "",
            "is_valid": True,
            "resolves": ["missing_opening_evidence"],
        }

    if classification == "EXCLUDED_FUNDING":
        if not source_identity:
            raise EvidenceValidationError("Excluded funding evidence requires a source identity")
        resolves: list[str] = []
        # Optional explicit ledger/bank identity can resolve a matching unresolved adjustment.
        if ":" in source_identity:
            kind, value = _parse_identity(source_identity)
            if kind == "broker_ledger":
                entry = _owned_broker_ledger(user=user, entry_id=_parse_numeric_id("broker_ledger", value))
                if entry.entry_type != CashEntryType.ADJUSTMENT:
                    raise EvidenceValidationError(
                        "Excluded funding ledger identity must reference an ADJUSTMENT row"
                    )
                if entry.portfolio_id not in scope.portfolio_ids:
                    raise EvidenceValidationError("Adjustment is outside the selected portfolio scope")
                resolves.append("unresolved_adjustment")
            elif kind == "bank_movement":
                movement = _owned_bank_movement(user=user, movement_id=_parse_numeric_id("bank_movement", value))
                if movement.movement_type != "ADJUSTMENT":
                    raise EvidenceValidationError(
                        "Excluded funding bank identity must reference an ADJUSTMENT movement"
                    )
                resolves.append("unresolved_adjustment")
            elif kind == "bank_account":
                from debt.portfolio_value import bank_account_includable_in_scope

                account_id = _parse_numeric_id("bank_account", value)
                account = (
                    BankAccount.objects.filter(pk=account_id, user=user)
                    .select_related("portfolio")
                    .first()
                )
                if account is None:
                    raise EvidenceValidationError(
                        f"Excluded funding bank_account:{account_id} was not found for this owner"
                    )
                if bank_account_includable_in_scope(account, scope):
                    raise EvidenceValidationError(
                        "Excluded funding evidence requires an account outside portfolio value"
                    )
                linked = _effective_bank_movements(
                    list(
                        CashMovement.objects.filter(
                            user=user,
                            bank_account_id=account.id,
                            portfolio_id__in=scope.portfolio_ids,
                        )
                    )
                )
                if not linked:
                    raise EvidenceValidationError(
                        "Excluded funding evidence must reference an excluded account with "
                        "portfolio-linked activity in this scope"
                    )
                # Bind clearance to the reviewed funding set (not all future activity).
                counterpart_identity = (
                    "funding_fp:"
                    + _excluded_account_funding_fingerprint(
                        user=user, account_id=account.id, scope=scope
                    )
                )
                resolves.append("excluded_account_funding")
            else:
                raise EvidenceValidationError(
                    "Excluded funding source_identity must be bank_account:<id>, "
                    "broker_ledger:<id>, or bank_movement:<id>"
                )
        else:
            raise EvidenceValidationError(
                "Excluded funding evidence requires a concrete source_identity "
                "(bank_account:<id>, broker_ledger:<id>, or bank_movement:<id>)"
            )
        return {
            "classification": classification,
            "source_identity": source_identity,
            "counterpart_identity": counterpart_identity,
            "evidence_reference": evidence_reference or "",
            "note": note or "",
            "is_valid": True,
            "resolves": resolves,
        }

    if classification != "TRANSFER_PAIR":
        raise EvidenceValidationError(f"Unsupported classification: {classification}")

    source_kind, source_value = _parse_identity(source_identity)
    if not counterpart_identity:
        raise EvidenceValidationError("Transfer pair evidence requires an explicit counterpart identity")
    counterpart_kind, counterpart_value = _parse_identity(counterpart_identity)

    # Prefer transfer_group validation when either side names the group.
    if source_kind == "transfer_group" or counterpart_kind == "transfer_group":
        if source_kind == "transfer_group" and counterpart_kind == "transfer_group":
            source_group_id = _parse_numeric_id("transfer_group", source_value)
            counterpart_group_id = _parse_numeric_id("transfer_group", counterpart_value)
            if source_group_id != counterpart_group_id:
                raise EvidenceValidationError("Transfer pair counterparts must reference the same transfer group")
            group_id = source_group_id
        elif source_kind == "transfer_group":
            group_id = _parse_numeric_id("transfer_group", source_value)
        else:
            group_id = _parse_numeric_id("transfer_group", counterpart_value)
        group = _owned_transfer_group(user=user, group_id=group_id)
        # Scope boundary: at least one portfolio in selected scope.
        if group.source_portfolio_id not in scope.portfolio_ids and group.target_portfolio_id not in scope.portfolio_ids:
            raise EvidenceValidationError("Transfer group is outside the selected portfolio scope")
        # Optional broker_ledger counterpart must belong to the same group.
        for kind, value in ((source_kind, source_value), (counterpart_kind, counterpart_value)):
            if kind == "broker_ledger":
                leg = _owned_broker_ledger(user=user, entry_id=_parse_numeric_id("broker_ledger", value))
                if leg.transfer_group_id != group.id:
                    raise EvidenceValidationError("Broker ledger counterpart does not belong to the transfer group")
            elif kind not in {"transfer_group", "broker_ledger"}:
                raise EvidenceValidationError(
                    "Transfer pairs must reference transfer_group:<id> or paired broker_ledger:<id> identities"
                )
        if _existing_transfer_pair_for_group(user=user, scope=scope, group_id=group.id):
            raise EvidenceValidationError("Duplicate transfer pair evidence already exists for this scope")
        return {
            "classification": classification,
            "source_identity": source_identity,
            "counterpart_identity": counterpart_identity,
            "evidence_reference": evidence_reference or "",
            "note": note or "",
            "is_valid": True,
            "resolves": ["unresolved_transfer"],
            "transfer_group_id": group.id,
            "source_currency": group.source_currency,
            "target_currency": group.target_currency,
            "source_amount": float(group.source_amount),
            "target_amount": float(group.target_amount),
        }

    if source_kind != "broker_ledger" or counterpart_kind != "broker_ledger":
        raise EvidenceValidationError(
            "Transfer pairs must reference transfer_group:<id> or paired broker_ledger:<id> identities"
        )

    source_entry = _owned_broker_ledger(user=user, entry_id=_parse_numeric_id("broker_ledger", source_value))
    counterpart_entry = _owned_broker_ledger(user=user, entry_id=_parse_numeric_id("broker_ledger", counterpart_value))
    if source_entry.id == counterpart_entry.id:
        raise EvidenceValidationError("Transfer pair counterpart must be a different ledger row")
    if source_entry.transfer_group_id is None or counterpart_entry.transfer_group_id is None:
        raise EvidenceValidationError("Both ledger rows must belong to an explicit transfer group")
    if source_entry.transfer_group_id != counterpart_entry.transfer_group_id:
        raise EvidenceValidationError("Ledger rows do not share the same transfer group")
    if {source_entry.entry_type, counterpart_entry.entry_type} != {
        CashEntryType.TRANSFER_OUT,
        CashEntryType.TRANSFER_IN,
    }:
        raise EvidenceValidationError("Transfer pair must include TRANSFER_OUT and TRANSFER_IN legs")
    if source_entry.portfolio_id not in scope.portfolio_ids and counterpart_entry.portfolio_id not in scope.portfolio_ids:
        raise EvidenceValidationError("Transfer legs are outside the selected portfolio scope")

    if _existing_transfer_pair_for_group(user=user, scope=scope, group_id=source_entry.transfer_group_id):
        raise EvidenceValidationError("Duplicate transfer pair evidence already exists for this scope")

    group = source_entry.transfer_group
    return {
        "classification": classification,
        "source_identity": source_identity,
        "counterpart_identity": counterpart_identity,
        "evidence_reference": evidence_reference or "",
        "note": note or "",
        "is_valid": True,
        "resolves": ["unresolved_transfer"],
        "transfer_group_id": group.id if group else None,
        "source_currency": group.source_currency if group else source_entry.currency,
        "target_currency": group.target_currency if group else counterpart_entry.currency,
        "source_amount": float(group.source_amount) if group else float(abs(source_entry.amount)),
        "target_amount": float(group.target_amount) if group else float(abs(counterpart_entry.amount)),
    }



def _existing_transfer_pair_for_group(*, user, scope, group_id: int) -> bool:
    rows = ContributionEvidenceRecord.objects.filter(
        user=user,
        classification="TRANSFER_PAIR",
        is_valid=True,
        **_scope_filter(scope),
    )
    for row in rows:
        for identity in (row.source_identity, row.counterpart_identity or ""):
            if not identity:
                continue
            try:
                kind, value = _parse_identity(identity)
            except EvidenceValidationError:
                continue
            if kind == "transfer_group":
                try:
                    if _parse_numeric_id("transfer_group", value) == group_id:
                        return True
                except EvidenceValidationError:
                    continue
            elif kind == "broker_ledger":
                try:
                    entry = CashLedgerEntry.objects.filter(
                        pk=_parse_numeric_id("broker_ledger", value)
                    ).only("transfer_group_id").first()
                except EvidenceValidationError:
                    continue
                if entry and entry.transfer_group_id == group_id:
                    return True
    return False

def list_evidence_candidates(*, user, scope: ResolvedPortfolioScope) -> list[dict]:
    candidates: list[dict] = []
    groups = CashTransferGroup.objects.filter(
        source_portfolio_id__in=scope.portfolio_ids
    ) | CashTransferGroup.objects.filter(target_portfolio_id__in=scope.portfolio_ids)
    for group in groups.distinct().order_by("-date", "-id")[:50]:
        candidates.append(
            {
                "identity": f"transfer_group:{group.id}",
                "label": (
                    f"Transfer {group.source_portfolio.name}→{group.target_portfolio.name} "
                    f"on {group.date} ({group.source_amount} {group.source_currency} → "
                    f"{group.target_amount} {group.target_currency})"
                ),
                "kind": "transfer_group",
            }
        )
    ledger_rows = (
        CashLedgerEntry.objects.filter(
            portfolio_id__in=scope.portfolio_ids,
            entry_type__in=[CashEntryType.TRANSFER_OUT, CashEntryType.TRANSFER_IN],
        )
        .select_related("portfolio")
        .order_by("-date", "-id")[:50]
    )
    for row in ledger_rows:
        candidates.append(
            {
                "identity": f"broker_ledger:{row.id}",
                "label": (
                    f"{row.entry_type} {row.amount} {row.currency} on {row.date} "
                    f"({row.portfolio.name})"
                ),
                "kind": "broker_ledger",
                "transfer_group_id": row.transfer_group_id,
            }
        )
    return candidates


@dataclass(frozen=True)
class ReconciliationReport:
    revision: str
    status: str
    coverage_since: str | None
    warnings: list[str]
    net_contributions: dict
    checkpoint: dict | None
    checkpoints: list[dict]
    checkpoint_history: list[dict]
    evidence: list[dict]
    blockers: list[str]
    evidence_candidates: list[dict]
    unresolved_adjustments: list[dict]


def build_reconciliation_report(*, user, scope: ResolvedPortfolioScope, display_currency: str) -> ReconciliationReport:
    revision = compute_reconciliation_revision(user=user, scope=scope)
    sf = _scope_filter(scope)
    # Active set is complete — never truncate to a "latest 20" window.
    active_checkpoints = list(
        ContributionCoverageCheckpoint.objects.filter(user=user, **sf, superseded_at__isnull=True).order_by(
            "-checkpoint_date", "-id"
        )
    )
    history_checkpoints = list(
        ContributionCoverageCheckpoint.objects.filter(user=user, **sf, superseded_at__isnull=False).order_by(
            "-superseded_at", "-id"
        )[:100]
    )
    confirmation = (
        ContributionCoverageConfirmation.objects.filter(user=user, **sf)
        .order_by("-created_at", "-id")
        .first()
    )
    evidence_rows = list(
        ContributionEvidenceRecord.objects.filter(user=user, **sf, is_valid=True).order_by("-created_at", "-id")[:50]
    )
    net = build_net_contributions_report(scope=scope, display_currency=display_currency, user=user)
    net_payload = {
        "currency": net.currency,
        "gross_contributions": net.gross_contributions,
        "gross_withdrawals": net.gross_withdrawals,
        "net_contributions": net.net_contributions,
        "opening_capital": net.opening_capital,
        "coverage_status": net.coverage_status,
    }
    warnings = list(net.warnings)
    blockers: list[str] = []
    checkpoint_payloads = [evaluate_checkpoint(cp, user=user, scope=scope) for cp in active_checkpoints]
    history_payloads = [evaluate_checkpoint(cp, user=user, scope=scope) for cp in history_checkpoints]
    # Attach correction reason onto superseded history rows from their successor when stored there.
    successor_reasons = {
        row.supersedes_id: row.correction_reason
        for row in ContributionCoverageCheckpoint.objects.filter(
            user=user, **sf, supersedes_id__isnull=False
        ).only("supersedes_id", "correction_reason")
        if row.supersedes_id and row.correction_reason
    }
    for payload in history_payloads:
        if not payload.get("correction_reason") and payload["id"] in successor_reasons:
            payload["correction_reason"] = successor_reasons[payload["id"]]
    latest = checkpoint_payloads[0] if checkpoint_payloads else None

    if not checkpoint_payloads:
        warnings.append("No evidence checkpoints recorded.")
        blockers.append("missing_checkpoint")
    else:
        for payload in checkpoint_payloads:
            blockers.extend(payload["blockers"])
            if not payload["matched"]:
                warnings.append(
                    f"{payload['account_kind']} {payload['currency']} checkpoint "
                    f"{payload['opening_date']}→{payload['checkpoint_date']} has unexplained difference "
                    f"{payload['unexplained_difference']}."
                )

    opening_evidence = any(row.classification == "OPENING_CAPITAL" for row in evidence_rows)
    if not opening_evidence:
        blockers.append("missing_opening_evidence")
        warnings.append("Opening capital evidence is required before coverage can be confirmed.")

    if not evidence_rows:
        blockers.append("missing_evidence")

    required_components = _required_coverage_components(user=user, scope=scope)
    missing_checkpoint_components: list[str] = []
    missing_opening_components: list[str] = []
    covered_opening_dates: list = []
    for component in required_components:
        matched_checkpoint = next(
            (
                payload
                for payload in checkpoint_payloads
                if _checkpoint_covers_component(payload, component, scope)
                and payload.get("matched")
                and "missing_checkpoint_evidence" not in payload.get("blockers", [])
            ),
            None,
        )
        if matched_checkpoint is None:
            missing_checkpoint_components.append(component["label"])
        else:
            if matched_checkpoint.get("opening_date"):
                covered_opening_dates.append(matched_checkpoint["opening_date"])
        if not any(_opening_evidence_covers_component(row, component) for row in evidence_rows):
            missing_opening_components.append(component["label"])
    if missing_checkpoint_components:
        blockers.append("missing_component_checkpoint")
        warnings.append(
            "Coverage checkpoints are missing or incomplete for: "
            + "; ".join(missing_checkpoint_components)
        )
    if missing_opening_components:
        blockers.append("missing_component_opening_evidence")
        warnings.append(
            "Opening provenance is missing for: " + "; ".join(missing_opening_components)
        )

    transfer_groups = CashTransferGroup.objects.filter(
        source_portfolio_id__in=scope.portfolio_ids
    ) | CashTransferGroup.objects.filter(target_portfolio_id__in=scope.portfolio_ids)
    transfer_groups = list(transfer_groups.distinct())
    evidenced_transfer_ids: set[int] = set()
    for row in evidence_rows:
        if row.classification != "TRANSFER_PAIR":
            continue
        for identity in (row.source_identity, row.counterpart_identity or ""):
            try:
                kind, value = _parse_identity(identity)
            except EvidenceValidationError:
                continue
            if kind == "transfer_group":
                try:
                    evidenced_transfer_ids.add(_parse_numeric_id("transfer_group", value))
                except EvidenceValidationError:
                    continue
            elif kind == "broker_ledger":
                try:
                    entry = CashLedgerEntry.objects.filter(pk=_parse_numeric_id("broker_ledger", value)).first()
                except EvidenceValidationError:
                    continue
                if entry and entry.transfer_group_id:
                    evidenced_transfer_ids.add(entry.transfer_group_id)
    if transfer_groups and not evidenced_transfer_ids.issuperset({g.id for g in transfer_groups}):
        blockers.append("unresolved_transfer")
        warnings.append("Internal transfers still need validated transfer-pair evidence.")

    if net.coverage_status != "known_from_inception":
        blockers.append("incomplete_inception_funding")

    evidenced_adjustment_ids: set[int] = set()
    evidenced_bank_adjustment_ids: set[int] = set()
    for row in evidence_rows:
        if row.classification != "EXCLUDED_FUNDING":
            continue
        try:
            kind, value = _parse_identity(row.source_identity)
        except EvidenceValidationError:
            continue
        if kind == "broker_ledger":
            try:
                evidenced_adjustment_ids.add(_parse_numeric_id("broker_ledger", value))
            except EvidenceValidationError:
                continue
        elif kind == "bank_movement":
            try:
                evidenced_bank_adjustment_ids.add(_parse_numeric_id("bank_movement", value))
            except EvidenceValidationError:
                continue

    unresolved_adjustments: list[dict] = []
    for entry in CashLedgerEntry.objects.filter(
        portfolio_id__in=scope.portfolio_ids,
        entry_type=CashEntryType.ADJUSTMENT,
    ).order_by("date", "id"):
        if entry.id in evidenced_adjustment_ids:
            continue
        unresolved_adjustments.append(
            {
                "id": entry.id,
                "ledger": "broker",
                "identity": f"broker_ledger:{entry.id}",
                "date": entry.date.isoformat(),
                "currency": entry.currency,
                "amount": float(entry.amount),
                "note": entry.note or None,
            }
        )
    for movement in CashMovement.objects.filter(
        user=user,
        portfolio_id__in=scope.portfolio_ids,
        movement_type="ADJUSTMENT",
        is_reversal=False,
    ).order_by("movement_date", "id"):
        if movement.id in evidenced_bank_adjustment_ids:
            continue
        unresolved_adjustments.append(
            {
                "id": movement.id,
                "ledger": "bank",
                "identity": f"bank_movement:{movement.id}",
                "date": movement.movement_date.isoformat(),
                "currency": movement.currency,
                "amount": float(movement.amount),
                "note": movement.description or None,
            }
        )
    if unresolved_adjustments:
        blockers.append("unresolved_adjustment")
        warnings.append(
            f"{len(unresolved_adjustments)} unclassified adjustment(s) require reviewed funding classification."
        )

    from debt.portfolio_value import bank_account_includable_in_scope
    from portfolios.net_contributions_service import _effective_bank_movements

    excluded_account_ids: set[int] = set()
    for movement in _effective_bank_movements(
        list(
            CashMovement.objects.filter(
                user=user,
                portfolio_id__in=scope.portfolio_ids,
            ).select_related("bank_account")
        )
    ):
        account = movement.bank_account
        if account is not None and not bank_account_includable_in_scope(account, scope):
            excluded_account_ids.add(account.id)

    evidenced_excluded_account_ids: set[int] = set()
    for row in evidence_rows:
        if row.classification != "EXCLUDED_FUNDING" or not row.is_valid:
            continue
        try:
            kind, value = _parse_identity(row.source_identity)
        except EvidenceValidationError:
            continue
        if kind != "bank_account":
            continue
        try:
            account_id = _parse_numeric_id("bank_account", value)
        except EvidenceValidationError:
            continue
        account = (
            BankAccount.objects.filter(pk=account_id, user=user)
            .select_related("portfolio")
            .first()
        )
        if account is None:
            continue
        if bank_account_includable_in_scope(account, scope):
            continue
        current_fp = _excluded_account_funding_fingerprint(
            user=user, account_id=account.id, scope=scope
        )
        bound = (row.counterpart_identity or "").strip()
        # Evidence clears only the exact funding set reviewed; new/changed activity reopens.
        if bound == f"funding_fp:{current_fp}":
            evidenced_excluded_account_ids.add(account.id)
        elif bound.startswith("funding_fp:"):
            warnings.append(
                f"Excluded-funding evidence for bank_account:{account.id} is stale relative to "
                "current portfolio-linked activity and must be re-reviewed."
            )

    if excluded_account_ids - evidenced_excluded_account_ids:
        blockers.append("excluded_account_funding")
        unresolved = sorted(excluded_account_ids - evidenced_excluded_account_ids)
        warnings.append(
            "Excluded-account funding requires reviewed classification for account(s): "
            + ", ".join(f"bank_account:{aid}" for aid in unresolved)
        )

    # Deduplicate blockers while preserving order
    blockers = list(dict.fromkeys(blockers))

    status = "needs_review"
    if (
        confirmation
        and confirmation.reviewed_revision == revision
        and confirmation.invalidated_at is None
    ):
        status = confirmation.status
    # Never auto-promote from a closing match alone.

    # Conservative aggregate coverage date: only when every required component is covered.
    coverage_since = None
    if (
        required_components
        and not missing_checkpoint_components
        and not missing_opening_components
        and covered_opening_dates
    ):
        coverage_since = min(covered_opening_dates)
    elif not required_components and latest:
        coverage_since = latest["opening_date"]

    evidence_payload = [
        {
            "id": row.id,
            "classification": row.classification,
            "source_identity": row.source_identity,
            "counterpart_identity": row.counterpart_identity or None,
            "evidence_reference": row.evidence_reference or None,
            "note": row.note or None,
            "is_valid": row.is_valid,
            "reviewed_by_id": row.reviewed_by_id,
            "created_at": row.created_at.isoformat(),
        }
        for row in evidence_rows
    ]
    return ReconciliationReport(
        revision=revision,
        status=status,
        coverage_since=coverage_since,
        warnings=warnings,
        net_contributions=net_payload,
        checkpoint=latest,
        checkpoints=checkpoint_payloads,
        checkpoint_history=history_payloads,
        evidence=evidence_payload,
        blockers=blockers,
        evidence_candidates=list_evidence_candidates(user=user, scope=scope),
        unresolved_adjustments=unresolved_adjustments,
    )


def _confirmation_blockers_for_status(status: str, report: ReconciliationReport) -> list[str]:
    if status == "needs_review":
        return []
    blocking = set(report.blockers)
    if status == "reconciled_since_date":
        required = {
            "missing_checkpoint",
            "unexplained_cash_difference",
            "missing_checkpoint_evidence",
            "missing_opening_evidence",
            "missing_bank_account",
            "missing_component_checkpoint",
            "missing_component_opening_evidence",
            "unresolved_transfer",
            "unresolved_adjustment",
            "excluded_account_funding",
        }
        return sorted(blocking & required)
    if status == "complete_from_inception":
        required = {
            "missing_checkpoint",
            "unexplained_cash_difference",
            "missing_checkpoint_evidence",
            "missing_opening_evidence",
            "incomplete_inception_funding",
            "missing_evidence",
            "missing_bank_account",
            "missing_component_checkpoint",
            "missing_component_opening_evidence",
            "unresolved_transfer",
            "unresolved_adjustment",
            "excluded_account_funding",
        }
        return sorted(blocking & required)
    return sorted(blocking)


def create_coverage_confirmation(
    *,
    user,
    scope: ResolvedPortfolioScope,
    status: str,
    reviewed_revision: str,
    evidence_summary: str,
    display_currency: str = "EUR",
) -> ContributionCoverageConfirmation:
    """Confirm coverage against the exact reviewed revision inside one write transaction.

    Shared BankAccount → Portfolio → ContributionReviewGuard locks serialize confirmation
    with source writers that acquire the same guards. SQLite proves mismatch rejection and
    same-connection atomicity; multi-connection PostgreSQL race proof remains a separate
    disposable-database exercise.
    """
    sf = _scope_filter(scope)
    with transaction.atomic():
        acquire_locks_for_scope(user=user, scope=scope)
        if scope.kind == "all_active":
            from portfolios.models import Portfolio

            # The request may have resolved its scope before a membership writer
            # committed. Under the shared guard, reject that obsolete boundary.
            active_ids = set(
                Portfolio.objects.filter(user=user, is_active=True).values_list("id", flat=True)
            )
            if active_ids != set(scope.portfolio_ids):
                raise ValueError("stale_review_revision")
        list(
            ContributionCoverageConfirmation.objects.select_for_update()
            .filter(user=user, **sf)
            .order_by("id")
        )
        current_revision = compute_reconciliation_revision(user=user, scope=scope)
        if current_revision != reviewed_revision:
            raise ValueError("stale_review_revision")

        report = build_reconciliation_report(
            user=user,
            scope=scope,
            display_currency=display_currency,
        )
        blockers = _confirmation_blockers_for_status(status, report)
        if blockers:
            raise ValueError(f"confirmation_blocked:{','.join(blockers)}")

        if compute_reconciliation_revision(user=user, scope=scope) != reviewed_revision:
            raise ValueError("stale_review_revision")

        now = datetime.now(timezone.utc)
        ContributionCoverageConfirmation.objects.filter(
            user=user, **sf, invalidated_at__isnull=True
        ).update(invalidated_at=now)
        return ContributionCoverageConfirmation.objects.create(
            user=user,
            portfolio_id=scope.portfolio_ids[0] if scope.kind == "single" else None,
            scope_kind="single" if scope.kind == "single" else "all",
            status=status,
            reviewed_revision=reviewed_revision,
            evidence_summary=evidence_summary or "",
            confirmed_by=user,
        )


class CheckpointSupersessionError(ValueError):
    """Raised when a checkpoint cannot be superseded."""


def _checkpoint_coverage_key(checkpoint: ContributionCoverageCheckpoint) -> tuple:
    return (
        checkpoint.scope_kind,
        checkpoint.portfolio_id,
        (checkpoint.account_kind or "BROKER").upper(),
        checkpoint.bank_account_id,
        (checkpoint.currency or "").upper(),
        checkpoint.opening_date or checkpoint.checkpoint_date,
        checkpoint.checkpoint_date,
    )


def _invalidate_scope_confirmations(*, user, scope: ResolvedPortfolioScope) -> None:
    sf = _scope_filter(scope)
    now = datetime.now(timezone.utc)
    ContributionCoverageConfirmation.objects.filter(user=user, **sf, invalidated_at__isnull=True).update(
        invalidated_at=now
    )


def _validate_bank_account(*, user, account_kind: str, bank_account_id):
    if account_kind != "BANK":
        return None
    if bank_account_id is None:
        raise ValueError("bank_account_id is required for BANK checkpoints")
    bank = BankAccount.objects.filter(pk=bank_account_id, user=user).first()
    if bank is None:
        raise ValueError("bank_account_id was not found for this owner")
    return bank_account_id


def create_checkpoint(
    *,
    user,
    scope: ResolvedPortfolioScope,
    validated: dict,
) -> ContributionCoverageCheckpoint:
    with transaction.atomic():
        acquire_locks_for_scope(user=user, scope=scope)
        account_kind = (validated.get("account_kind") or "BROKER").upper()
        bank_account_id = _validate_bank_account(
            user=user,
            account_kind=account_kind,
            bank_account_id=validated.get("bank_account_id"),
        )
        portfolio_id = scope.portfolio_ids[0] if scope.kind == "single" else None
        scope_kind = "single" if scope.kind == "single" else "all"
        opening_date = validated["opening_date"]
        checkpoint_date = validated["checkpoint_date"]
        currency = validated["currency"].upper()

        # Independent new coverage is allowed; correcting an existing active slot requires supersession.
        existing_active = ContributionCoverageCheckpoint.objects.filter(
            user=user,
            scope_kind=scope_kind,
            portfolio_id=portfolio_id,
            account_kind=account_kind,
            bank_account_id=bank_account_id,
            currency=currency,
            opening_date=opening_date,
            checkpoint_date=checkpoint_date,
            superseded_at__isnull=True,
        ).exists()
        if existing_active:
            raise ValueError(
                "An active checkpoint already exists for this account, currency and coverage period. "
                "Use Correct checkpoint to supersede it."
            )

        obj = ContributionCoverageCheckpoint.objects.create(
            user=user,
            portfolio_id=portfolio_id,
            scope_kind=scope_kind,
            account_kind=account_kind,
            bank_account_id=bank_account_id,
            currency=currency,
            opening_date=opening_date,
            checkpoint_date=checkpoint_date,
            opening_cash_native=validated["opening_cash_native"],
            closing_cash_native=validated["closing_cash_native"],
            evidence_reference=validated.get("evidence_reference") or "",
            note=validated.get("note") or "",
            created_by=user,
        )
        _invalidate_scope_confirmations(user=user, scope=scope)
        return obj


def supersede_checkpoint(
    *,
    user,
    scope: ResolvedPortfolioScope,
    checkpoint_id: int,
    validated: dict,
) -> ContributionCoverageCheckpoint:
    correction_reason = (validated.get("correction_reason") or "").strip()
    if not correction_reason:
        raise CheckpointSupersessionError("correction_reason is required")

    sf = _scope_filter(scope)
    with transaction.atomic():
        acquire_locks_for_scope(user=user, scope=scope)
        try:
            original = (
                ContributionCoverageCheckpoint.objects.select_for_update()
                .filter(pk=checkpoint_id, user=user, **sf)
                .get()
            )
        except ContributionCoverageCheckpoint.DoesNotExist as exc:
            raise CheckpointSupersessionError("Checkpoint was not found in this scope") from exc

        if original.superseded_at is not None or original.superseded_by_id is not None:
            raise CheckpointSupersessionError("checkpoint_already_superseded")

        if ContributionCoverageCheckpoint.objects.filter(supersedes_id=original.id).exists():
            raise CheckpointSupersessionError("checkpoint_already_superseded")

        account_kind = (validated.get("account_kind") or "BROKER").upper()
        bank_account_id = validated.get("bank_account_id")
        currency = validated["currency"].upper()
        opening_date = validated["opening_date"]
        checkpoint_date = validated["checkpoint_date"]

        # Identity must match the superseded checkpoint — no silent retargeting.
        if account_kind != (original.account_kind or "BROKER").upper():
            raise CheckpointSupersessionError("Replacement account_kind must match the checkpoint being corrected")
        if bank_account_id != original.bank_account_id:
            raise CheckpointSupersessionError("Replacement bank account must match the checkpoint being corrected")
        if currency != (original.currency or "").upper():
            raise CheckpointSupersessionError("Replacement currency must match the checkpoint being corrected")
        original_opening = original.opening_date or original.checkpoint_date
        if opening_date != original_opening or checkpoint_date != original.checkpoint_date:
            raise CheckpointSupersessionError(
                "Replacement coverage period must match the checkpoint being corrected"
            )
        _validate_bank_account(user=user, account_kind=account_kind, bank_account_id=bank_account_id)

        replacement = ContributionCoverageCheckpoint.objects.create(
            user=user,
            portfolio_id=original.portfolio_id,
            scope_kind=original.scope_kind,
            account_kind=account_kind,
            bank_account_id=bank_account_id,
            currency=currency,
            opening_date=opening_date,
            checkpoint_date=checkpoint_date,
            opening_cash_native=validated["opening_cash_native"],
            closing_cash_native=validated["closing_cash_native"],
            evidence_reference=validated.get("evidence_reference") or "",
            note=validated.get("note") or "",
            correction_reason=correction_reason,
            supersedes=original,
            created_by=user,
        )
        now = datetime.now(timezone.utc)
        original.superseded_at = now
        original.superseded_by = replacement
        original.superseded_by_user = user
        original.save(
            update_fields=[
                "superseded_at",
                "superseded_by",
                "superseded_by_user",
                "updated_at",
            ]
        )
        _invalidate_scope_confirmations(user=user, scope=scope)
        return replacement


def create_evidence(
    *,
    user,
    scope: ResolvedPortfolioScope,
    classification: str,
    source_identity: str,
    counterpart_identity: str = "",
    evidence_reference: str = "",
    note: str = "",
) -> ContributionEvidenceRecord:
    with transaction.atomic():
        acquire_locks_for_scope(user=user, scope=scope)
        validated = validate_evidence_payload(
            user=user,
            scope=scope,
            classification=classification,
            source_identity=source_identity,
            counterpart_identity=counterpart_identity,
            evidence_reference=evidence_reference,
            note=note,
        )
        obj = ContributionEvidenceRecord.objects.create(
            user=user,
            portfolio_id=scope.portfolio_ids[0] if scope.kind == "single" else None,
            scope_kind="single" if scope.kind == "single" else "all",
            classification=validated["classification"],
            source_identity=validated["source_identity"],
            counterpart_identity=validated.get("counterpart_identity") or "",
            evidence_reference=validated.get("evidence_reference") or "",
            note=validated.get("note") or "",
            is_valid=True,
            reviewed_by=user,
        )
        _invalidate_scope_confirmations(user=user, scope=scope)
        return obj
