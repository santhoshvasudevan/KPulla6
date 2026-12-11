from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha1

from django.db import transaction
from django.db.models import Q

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


def _checkpoint_report_filter(scope: ResolvedPortfolioScope):
    """Checkpoints this scope may list. Evidence and confirmations stay on `_scope_filter`."""
    from django.db.models import Q

    if scope.kind == "single":
        return Q(scope_kind="single", portfolio_id=scope.portfolio_ids[0])
    return Q(scope_kind="all") & (
        Q(portfolio_id__isnull=True) | Q(portfolio_id__in=scope.portfolio_ids)
    )


def _checkpoint_revision_filter(scope: ResolvedPortfolioScope):
    """Revision input. A named All Portfolios broker checkpoint also stales that portfolio."""
    from django.db.models import Q

    listed = _checkpoint_report_filter(scope)
    if scope.kind == "single":
        portfolio_id = scope.portfolio_ids[0]
        return listed | Q(
            scope_kind="all",
            account_kind="BROKER",
            portfolio_id=portfolio_id,
        )
    return listed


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


_SOURCE_DERIVED_PREFIXES = (
    "source_sum:",
    "derived_closing:",
    "movement_sum:",
    "broker_component:",
    "savings_observation:",
)


def _is_source_derived_balance_reference(reference: str | None) -> bool:
    """A reconstructed movement total is not an independent statement balance."""
    text = (reference or "").strip().lower()
    return any(text.startswith(prefix) for prefix in _SOURCE_DERIVED_PREFIXES)


def reconstructed_closing_identity(component: dict) -> str:
    if component["account_kind"] == "BANK":
        key = f"bank_account:{component['bank_account_id']}"
    else:
        key = f"broker:{component['portfolio_id']}"
    return f"source_sum:{key}:{component['currency']}".lower()


def _opening_evidence_covers_component(row: ContributionEvidenceRecord, component: dict) -> bool:
    if row.classification != "OPENING_CAPITAL" or not row.is_valid:
        return False
    identity = (row.source_identity or "").strip().lower()
    if _is_source_derived_balance_reference(identity):
        return False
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
    if checkpoint.get("aggregate_scope_checkpoint"):
        return False
    if scope.kind == "single":
        return checkpoint.get("portfolio_id") in (None, component["portfolio_id"], scope.portfolio_ids[0])
    return checkpoint.get("portfolio_id") == component["portfolio_id"]


def _fingerprint_rows(rows) -> str:
    """Deterministic hash of ordered row tuples (detects create/edit/delete, not only tips)."""
    materialized = list(rows)
    payload = "|".join(
        ",".join("" if part is None else str(part) for part in row) for row in materialized
    )
    return f"{len(materialized)}:{sha1(payload.encode('utf-8')).hexdigest()}"


def _imported_source_fingerprints(*, user, scope: ResolvedPortfolioScope, includable_account_ids: set[int]) -> list[str]:
    """Fingerprint imported source rows and verified links. Read-only."""
    from django.db.models import Q

    from cash.models import BrokerSavingsTransfer
    from debt.models import SavingsStatementBrokerLink, SavingsStatementObservation
    from transactions.models import (
        BrokerImportComponent,
        BrokerTransferLink,
        StatementCorrectionEffect,
    )

    portfolio_ids = list(scope.portfolio_ids)
    component_fp = _fingerprint_rows(
        BrokerImportComponent.objects.filter(portfolio_id__in=portfolio_ids)
        .order_by("id")
        .values_list(
            "id",
            "portfolio_id",
            "provider_reference",
            "component_role",
            "content_digest",
            "ledger_entry_id",
            "transaction_id",
        )
    )
    link_fp = _fingerprint_rows(
        BrokerTransferLink.objects.filter(
            Q(outgoing_component__portfolio_id__in=portfolio_ids)
            | Q(incoming_component__portfolio_id__in=portfolio_ids)
        )
        .order_by("id")
        .values_list("id", "outgoing_component_id", "incoming_component_id", "user_id")
    )
    observation_fp = _fingerprint_rows(
        SavingsStatementObservation.objects.filter(user=user)
        .filter(
            Q(bank_account_id__in=includable_account_ids)
            | Q(bank_account__portfolio_id__in=portfolio_ids)
        )
        .order_by("id")
        .values_list(
            "id",
            "bank_account_id",
            "movement_date",
            "normalized_type",
            "signed_amount",
            "currency",
            "occurrence_index",
            "movement_id",
            "posted",
        )
    )
    savings_link_fp = _fingerprint_rows(
        SavingsStatementBrokerLink.objects.filter(user=user)
        .filter(
            Q(observation__bank_account_id__in=includable_account_ids)
            | Q(observation__bank_account__portfolio_id__in=portfolio_ids)
            | Q(broker_ledger_entry__portfolio_id__in=portfolio_ids)
        )
        .order_by("id")
        .values_list(
            "id",
            "observation_id",
            "broker_savings_transfer_id",
            "broker_ledger_entry_id",
        )
    )
    correction_fp = _fingerprint_rows(
        StatementCorrectionEffect.objects.filter(
            proposal__user=user,
            proposal__portfolio_id__in=portfolio_ids,
        )
        .order_by("id")
        .values_list("id", "proposal_id", "effect", "source_kind", "source_id", "source_identity")
    )
    broker_savings_fp = _fingerprint_rows(
        BrokerSavingsTransfer.objects.filter(user=user, portfolio_id__in=portfolio_ids)
        .order_by("id")
        .values_list(
            "id",
            "updated_at",
            "transfer_date",
            "amount",
            "currency",
            "bank_account_id",
            "broker_ledger_entry_id",
            "bank_movement_id",
        )
    )
    return [component_fp, link_fp, observation_fp, savings_link_fp, correction_fp, broker_savings_fp]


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
        ContributionCoverageCheckpoint.objects.filter(user=user)
        .filter(_checkpoint_revision_filter(scope))
        .order_by("id")
        .values_list(
            "id",
            "portfolio_id",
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
    # Imported components, verified links, savings observations and correction
    # effects are included so source activity and linking change this revision
    # even when no ledger amount changes.
    from debt.models import SavingsFundingDecision
    funding_fp = _fingerprint_rows(
        SavingsFundingDecision.objects.filter(user=user).filter(
            Q(movement__bank_account__portfolio_id__in=scope.portfolio_ids)
            | Q(movement__bank_account_id__in=includable_account_ids)
        ).order_by('id').values_list('id', 'movement_id', 'classification', 'source_revision', 'reason', 'evidence_reference')
    )
    parts = [
        funding_fp,
        ",".join(str(pid) for pid in sorted(scope.portfolio_ids)),
        ledger_fp,
        bank_fp,
        transfer_fp,
        account_fp,
        portfolio_fp,
        checkpoint_fp,
        evidence_fp,
        *_imported_source_fingerprints(
            user=user,
            scope=scope,
            includable_account_ids=includable_account_ids,
        ),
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
    aggregate_scope_checkpoint = False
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
        aggregate_scope_checkpoint = checkpoint.portfolio_id is None and scope.kind != "single"
        if checkpoint.portfolio_id:
            if checkpoint.portfolio_id not in scope.portfolio_ids:
                movement_total = Decimal("0")
                blockers = ["broker_account_outside_scope"]
            else:
                movement_total = _broker_movements_sum(
                    portfolio_ids=[checkpoint.portfolio_id],
                    currency=checkpoint.currency,
                    opening_date=opening_date,
                    closing_date=checkpoint.checkpoint_date,
                )
                blockers = []
        else:
            movement_total = _broker_movements_sum(
                portfolio_ids=scope.portfolio_ids,
                currency=checkpoint.currency,
                opening_date=opening_date,
                closing_date=checkpoint.checkpoint_date,
            )
            blockers = []
        recorded_expected = Decimal(str(checkpoint.opening_cash_native)) + movement_total

    unexplained = Decimal(str(checkpoint.closing_cash_native)) - recorded_expected
    matched = abs(unexplained) <= Decimal("0.0001")
    reference = checkpoint.evidence_reference or ""
    source_derived = _is_source_derived_balance_reference(reference)
    independent_closing = bool(reference.strip()) and not source_derived
    closing_blockers: list[str] = []
    if source_derived:
        closing_blockers.extend(["source_derived_closing", "missing_checkpoint_evidence"])
    elif not independent_closing:
        closing_blockers.append("missing_checkpoint_evidence")
    if source_derived:
        closing_evidence = "source_derived"
    elif independent_closing:
        closing_evidence = "independent"
    else:
        closing_evidence = "missing"
    return {
        "id": checkpoint.id,
        "account_kind": account_kind,
        "bank_account_id": checkpoint.bank_account_id,
        "portfolio_id": checkpoint.portfolio_id,
        "aggregate_scope_checkpoint": aggregate_scope_checkpoint,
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
        "closing_evidence": closing_evidence,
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
        + closing_blockers,
    }


def _parse_identity(identity: str) -> tuple[str, str]:
    raw = (identity or "").strip()
    if ":" not in raw:
        raise EvidenceValidationError(
            "source_identity must look like broker_ledger:<id>, bank_movement:<id>, "
            "bank_account:<id>, transfer_group:<id>, broker_transfer_link:<id>, "
            "savings_broker_link:<id>, or broker_savings_transfer:<id>"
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


def _evidence_result(
    *,
    classification: str,
    source_identity: str,
    counterpart_identity: str,
    evidence_reference: str,
    note: str,
    resolves: list[str],
) -> dict:
    return {
        "classification": classification,
        "source_identity": source_identity,
        "counterpart_identity": counterpart_identity,
        "evidence_reference": evidence_reference or "",
        "note": note or "",
        "is_valid": True,
        "resolves": resolves,
    }


def _link_in_scope(portfolio_ids: list[int], scope: ResolvedPortfolioScope) -> bool:
    return any(portfolio_id in scope.portfolio_ids for portfolio_id in portfolio_ids)


def _owned_broker_transfer_link(*, user, link_id: int):
    from transactions.models import BrokerTransferLink

    try:
        link = BrokerTransferLink.objects.select_related(
            "outgoing_component__portfolio",
            "incoming_component__portfolio",
            "outgoing_component__ledger_entry",
            "incoming_component__ledger_entry",
        ).get(pk=link_id)
    except BrokerTransferLink.DoesNotExist as exc:
        raise EvidenceValidationError(f"Broker transfer link {link_id} was not found") from exc
    if link.user_id != user.id:
        raise EvidenceValidationError("Broker transfer link belongs to another owner")
    if (
        link.outgoing_component.portfolio.user_id != user.id
        or link.incoming_component.portfolio.user_id != user.id
    ):
        raise EvidenceValidationError("Broker transfer link belongs to another owner")
    return link


def _owned_savings_broker_link(*, user, link_id: int):
    from debt.models import SavingsStatementBrokerLink

    try:
        link = SavingsStatementBrokerLink.objects.select_related(
            "observation__bank_account",
            "broker_ledger_entry__portfolio",
        ).get(pk=link_id)
    except SavingsStatementBrokerLink.DoesNotExist as exc:
        raise EvidenceValidationError(f"Savings broker link {link_id} was not found") from exc
    if link.user_id != user.id:
        raise EvidenceValidationError("Savings broker link belongs to another owner")
    return link


def _owned_broker_savings_transfer(*, user, transfer_id: int):
    from cash.models import BrokerSavingsTransfer

    try:
        transfer = BrokerSavingsTransfer.objects.select_related(
            "portfolio",
            "bank_account",
            "broker_ledger_entry",
        ).get(pk=transfer_id)
    except BrokerSavingsTransfer.DoesNotExist as exc:
        raise EvidenceValidationError(
            f"Broker savings transfer {transfer_id} was not found"
        ) from exc
    if transfer.user_id != user.id or transfer.portfolio.user_id != user.id:
        raise EvidenceValidationError("Broker savings transfer belongs to another owner")
    return transfer


def _reject_amount_only_transfer(source_kind: str, counterpart_kind: str) -> None:
    movement_kinds = {"broker_component", "savings_observation"}
    if source_kind in movement_kinds or counterpart_kind in movement_kinds:
        raise EvidenceValidationError(
            "Transfer evidence must cite a verified link "
            "(broker_transfer_link:<id>, savings_broker_link:<id>, or "
            "broker_savings_transfer:<id>). Matching amounts are not a pair, "
            "and this write does not post cash."
        )


def _same_identity(kind: str, value: str, other_kind: str, other_value: str) -> bool:
    return kind == other_kind and value == other_value


def _validated_link_evidence(
    *,
    user,
    scope: ResolvedPortfolioScope,
    classification: str,
    source_identity: str,
    counterpart_identity: str,
    evidence_reference: str,
    note: str,
    source_kind: str,
    source_value: str,
    counterpart_kind: str,
    counterpart_value: str,
) -> dict | None:
    """Accept an already recorded transfer identity. Does not post cash."""
    link_kinds = {"broker_transfer_link", "savings_broker_link", "broker_savings_transfer"}
    if source_kind not in link_kinds and counterpart_kind not in link_kinds:
        return None
    if source_kind in link_kinds and counterpart_kind in link_kinds and not _same_identity(
        source_kind, source_value, counterpart_kind, counterpart_value
    ):
        raise EvidenceValidationError("Transfer pair counterparts must cite the same verified link")

    if source_kind == "broker_transfer_link" or counterpart_kind == "broker_transfer_link":
        raw_id = source_value if source_kind == "broker_transfer_link" else counterpart_value
        link = _owned_broker_transfer_link(user=user, link_id=_parse_numeric_id("broker_transfer_link", raw_id))
        portfolio_ids = [
            link.outgoing_component.portfolio_id,
            link.incoming_component.portfolio_id,
        ]
        if not _link_in_scope(portfolio_ids, scope):
            raise EvidenceValidationError("Broker transfer link is outside the selected portfolio scope")
        component_ids = {link.outgoing_component_id, link.incoming_component_id}
        for kind, value in ((source_kind, source_value), (counterpart_kind, counterpart_value)):
            if kind == "broker_component":
                component_id = _parse_numeric_id("broker_component", value)
                if component_id not in component_ids:
                    raise EvidenceValidationError(
                        "Broker component is not a leg of this verified transfer link"
                    )
            elif kind not in {"broker_transfer_link", "broker_component"}:
                raise EvidenceValidationError(
                    "Broker transfer evidence must cite broker_transfer_link:<id> "
                    "and that link or one of its components"
                )
        if _evidence_cites_identity(user=user, scope=scope, identity=f"broker_transfer_link:{link.id}"):
            raise EvidenceValidationError("Duplicate transfer pair evidence already exists for this scope")
        return _evidence_result(
            classification=classification,
            source_identity=source_identity,
            counterpart_identity=counterpart_identity,
            evidence_reference=evidence_reference,
            note=note,
            resolves=["unresolved_transfer"],
        )

    if source_kind == "savings_broker_link" or counterpart_kind == "savings_broker_link":
        raw_id = source_value if source_kind == "savings_broker_link" else counterpart_value
        link = _owned_savings_broker_link(user=user, link_id=_parse_numeric_id("savings_broker_link", raw_id))
        portfolio_ids = []
        if link.observation.bank_account.portfolio_id:
            portfolio_ids.append(link.observation.bank_account.portfolio_id)
        if link.broker_ledger_entry_id:
            portfolio_ids.append(link.broker_ledger_entry.portfolio_id)
        if not _link_in_scope(portfolio_ids, scope):
            raise EvidenceValidationError("Savings broker link is outside the selected portfolio scope")
        for kind, value in ((source_kind, source_value), (counterpart_kind, counterpart_value)):
            if kind == "broker_ledger":
                entry_id = _parse_numeric_id("broker_ledger", value)
                if entry_id != link.broker_ledger_entry_id:
                    raise EvidenceValidationError(
                        "Broker ledger counterpart is not the verified savings link"
                    )
            elif kind not in {"savings_broker_link", "broker_ledger"}:
                raise EvidenceValidationError(
                    "Savings transfer evidence must cite savings_broker_link:<id>"
                )
        if _evidence_cites_identity(user=user, scope=scope, identity=f"savings_broker_link:{link.id}"):
            raise EvidenceValidationError("Duplicate transfer pair evidence already exists for this scope")
        return _evidence_result(
            classification=classification,
            source_identity=source_identity,
            counterpart_identity=counterpart_identity,
            evidence_reference=evidence_reference,
            note=note,
            resolves=["unresolved_transfer"],
        )

    raw_id = source_value if source_kind == "broker_savings_transfer" else counterpart_value
    transfer = _owned_broker_savings_transfer(
        user=user,
        transfer_id=_parse_numeric_id("broker_savings_transfer", raw_id),
    )
    if transfer.portfolio_id not in scope.portfolio_ids:
        raise EvidenceValidationError("Broker savings transfer is outside the selected portfolio scope")
    for kind, value in ((source_kind, source_value), (counterpart_kind, counterpart_value)):
        if kind == "broker_ledger":
            entry_id = _parse_numeric_id("broker_ledger", value)
            if entry_id != transfer.broker_ledger_entry_id:
                raise EvidenceValidationError(
                    "Broker ledger counterpart is not this broker savings transfer"
                )
        elif kind not in {"broker_savings_transfer", "broker_ledger"}:
            raise EvidenceValidationError(
                "Broker savings evidence must cite broker_savings_transfer:<id>"
            )
    if _evidence_cites_identity(
        user=user, scope=scope, identity=f"broker_savings_transfer:{transfer.id}"
    ):
        raise EvidenceValidationError("Duplicate transfer pair evidence already exists for this scope")
    return _evidence_result(
        classification=classification,
        source_identity=source_identity,
        counterpart_identity=counterpart_identity,
        evidence_reference=evidence_reference,
        note=note,
        resolves=["unresolved_transfer"],
    )


def _evidence_cites_identity(*, user, scope, identity: str) -> bool:
    needle = identity.strip().lower()
    rows = ContributionEvidenceRecord.objects.filter(
        user=user,
        classification="TRANSFER_PAIR",
        is_valid=True,
        **_scope_filter(scope),
    )
    for row in rows:
        for cited in (row.source_identity, row.counterpart_identity or ""):
            if (cited or "").strip().lower() == needle:
                return True
    return False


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
    verified = _validated_link_evidence(
        user=user,
        scope=scope,
        classification=classification,
        source_identity=source_identity,
        counterpart_identity=counterpart_identity,
        evidence_reference=evidence_reference,
        note=note,
        source_kind=source_kind,
        source_value=source_value,
        counterpart_kind=counterpart_kind,
        counterpart_value=counterpart_value,
    )
    if verified is not None:
        return verified
    _reject_amount_only_transfer(source_kind, counterpart_kind)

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
    from django.db.models import Q

    from cash.models import BrokerSavingsTransfer
    from debt.models import SavingsStatementBrokerLink
    from transactions.models import BrokerTransferLink

    portfolio_ids = list(scope.portfolio_ids)
    for link in (
        BrokerTransferLink.objects.filter(user=user)
        .filter(
            Q(outgoing_component__portfolio_id__in=portfolio_ids)
            | Q(incoming_component__portfolio_id__in=portfolio_ids)
        )
        .order_by("-id")[:50]
    ):
        candidates.append(
            {
                "identity": f"broker_transfer_link:{link.id}",
                "label": (
                    f"Verified broker transfer link {link.id} "
                    f"({link.outgoing_component_id} → {link.incoming_component_id}). "
                    "Citing this link posts no cash."
                ),
                "kind": "broker_transfer_link",
            }
        )
    for link in (
        SavingsStatementBrokerLink.objects.filter(user=user)
        .filter(
            Q(broker_ledger_entry__portfolio_id__in=portfolio_ids)
            | Q(observation__bank_account__portfolio_id__in=portfolio_ids)
        )
        .order_by("-id")[:50]
    ):
        candidates.append(
            {
                "identity": f"savings_broker_link:{link.id}",
                "label": (
                    f"Verified savings link {link.id} to broker ledger "
                    f"{link.broker_ledger_entry_id}. Citing this link posts no cash."
                ),
                "kind": "savings_broker_link",
            }
        )
    for transfer in (
        BrokerSavingsTransfer.objects.filter(user=user, portfolio_id__in=portfolio_ids)
        .order_by("-id")[:50]
    ):
        candidates.append(
            {
                "identity": f"broker_savings_transfer:{transfer.id}",
                "label": (
                    f"Verified broker-to-savings transfer {transfer.id} "
                    f"({transfer.amount} {transfer.currency}). Citing this identity posts no cash."
                ),
                "kind": "broker_savings_transfer",
            }
        )
    return candidates


def _cited_transfer_identities(evidence_rows) -> set[str]:
    cited: set[str] = set()
    for row in evidence_rows:
        if row.classification != "TRANSFER_PAIR" or not row.is_valid:
            continue
        for identity in (row.source_identity, row.counterpart_identity or ""):
            text = (identity or "").strip().lower()
            if text:
                cited.add(text)
    return cited


def _imported_transfer_items(*, user, scope: ResolvedPortfolioScope, evidence_rows) -> list[dict]:
    """Posted imported transfer legs in scope, with verified-link state.

    Equal amounts are not a link. This read does not post cash.
    """
    from django.db.models import Q

    from cash.models import BrokerSavingsTransfer
    from debt.models import SavingsStatementBrokerLink
    from transactions.models import BrokerImportComponent, BrokerTransferLink

    components = list(
        BrokerImportComponent.objects.filter(
            portfolio_id__in=scope.portfolio_ids,
            portfolio__user=user,
            component_role__in=["TRANSFER_IN", "TRANSFER_OUT"],
            ledger_entry__isnull=False,
        )
        .select_related("portfolio", "ledger_entry")
        .order_by("id")
    )
    if not components:
        return []
    component_ids = [row.id for row in components]
    entry_ids = [row.ledger_entry_id for row in components]
    links_by_component: dict[int, BrokerTransferLink] = {}
    for link in BrokerTransferLink.objects.filter(
        Q(outgoing_component_id__in=component_ids) | Q(incoming_component_id__in=component_ids)
    ):
        links_by_component[link.outgoing_component_id] = link
        links_by_component[link.incoming_component_id] = link
    savings_by_entry = {
        row.broker_ledger_entry_id: row
        for row in SavingsStatementBrokerLink.objects.filter(broker_ledger_entry_id__in=entry_ids)
    }
    posted_by_entry = {
        row.broker_ledger_entry_id: row
        for row in BrokerSavingsTransfer.objects.filter(broker_ledger_entry_id__in=entry_ids)
    }
    cited = _cited_transfer_identities(evidence_rows)
    items: list[dict] = []
    for component in components:
        entry = component.ledger_entry
        link = links_by_component.get(component.id)
        savings_link = savings_by_entry.get(component.ledger_entry_id)
        posted = posted_by_entry.get(component.ledger_entry_id)
        if link is not None:
            identity = f"broker_transfer_link:{link.id}"
            verified = True
        elif savings_link is not None:
            identity = f"savings_broker_link:{savings_link.id}"
            verified = True
        elif posted is not None:
            identity = f"broker_savings_transfer:{posted.id}"
            verified = True
        else:
            identity = f"broker_component:{component.id}"
            verified = False
        account = component.portfolio.name
        currency = (entry.currency or "").upper()
        if not verified:
            state = "unmatched"
            reason = (
                f"{component.component_role} {identity} on {account} {currency} "
                f"dated {entry.date.isoformat()} for {entry.amount} {currency} has no verified "
                "transfer link. Choose the posted counterpart. An equal amount is not a pair, "
                "and linking posts no cash."
            )
        elif identity.lower() not in cited:
            state = "needs_evidence"
            reason = (
                f"Verified link {identity} for {component.component_role} on {account} "
                f"{currency} still needs TRANSFER_PAIR evidence citing that link. "
                "Recording the evidence posts no cash."
            )
        else:
            state = "evidenced"
            reason = (
                f"Verified link {identity} on {account} {currency} is cited as transfer evidence."
            )
        items.append(
            {
                "identity": identity,
                "state": state,
                "reason": reason,
                "account_kind": "BROKER",
                "portfolio_id": component.portfolio_id,
                "bank_account_id": None,
                "currency": currency,
                "component_identity": f"broker_component:{component.id}",
                "role": component.component_role,
                "amount": str(entry.amount),
                "date": entry.date.isoformat(),
            }
        )
    return items


def _component_checkpoint(checkpoint_payloads: list[dict], component: dict, scope: ResolvedPortfolioScope):
    for payload in checkpoint_payloads:
        if _checkpoint_covers_component(payload, component, scope):
            return payload
    return None


def _aggregate_broker_checkpoint(checkpoint_payloads: list[dict], component: dict):
    if component["account_kind"] != "BROKER":
        return None
    for payload in checkpoint_payloads:
        if not payload.get("aggregate_scope_checkpoint"):
            continue
        if (payload.get("currency") or "").upper() == component["currency"]:
            return payload
    return None


def _build_account_findings(
    *,
    scope: ResolvedPortfolioScope,
    components: list[dict],
    checkpoint_payloads: list[dict],
    evidence_rows,
    transfer_items: list[dict],
) -> list[dict]:
    """Per account and currency. Differences are not netted across accounts."""
    findings: list[dict] = []
    for component in components:
        label = component["label"]
        currency = component["currency"]
        checkpoint = _component_checkpoint(checkpoint_payloads, component, scope)
        opening_rows = [
            row
            for row in evidence_rows
            if row.classification == "OPENING_CAPITAL" and row.is_valid
        ]
        covered_opening = any(_opening_evidence_covers_component(row, component) for row in opening_rows)
        derived_openings = [
            row.source_identity
            for row in opening_rows
            if _is_source_derived_balance_reference(row.source_identity)
        ]
        required: list[str] = []
        if covered_opening:
            opening_status = "supported"
        else:
            opening_status = "missing"
            if component["account_kind"] == "BANK":
                expected = f"bank_opening:{component['bank_account_id']}"
            else:
                expected = "broker_opening:<statement date>"
            required.append(
                f"Opening evidence is missing for {label}. Record OPENING_CAPITAL as {expected}. "
                "A source_sum or imported movement id is not an opening balance."
            )
        for identity in derived_openings:
            required.append(
                f"Opening record {identity} is a source-derived total and does not cover {label}."
            )
        transfers = [
            item
            for item in transfer_items
            if item["account_kind"] == component["account_kind"]
            and item["currency"] == currency
            and (
                component["account_kind"] == "BANK"
                or item["portfolio_id"] == component["portfolio_id"]
                or scope.kind != "single"
            )
        ]
        if checkpoint is None:
            closing_status = "missing_checkpoint"
            unexplained = None
            required.append(
                f"No checkpoint covers {label}. Record opening cash, the statement closing balance, "
                f"and an independent closing reference for this account and {currency}."
            )
            if _aggregate_broker_checkpoint(checkpoint_payloads, component):
                required.append(
                    f"The All Portfolios {currency} broker total is not proof for {label}. "
                    "Record a checkpoint that names this broker portfolio."
                )
        else:
            unexplained = checkpoint["unexplained_difference"]
            if checkpoint.get("closing_evidence") == "source_derived":
                closing_status = "source_derived"
                required.append(
                    f"Closing evidence for {label} cites {checkpoint.get('evidence_reference')}. "
                    f"The reconstructed total is {reconstructed_closing_identity(component)}. "
                    "That sum of imported movements is not an independent statement balance."
                )
            elif not checkpoint.get("matched"):
                closing_status = "unexplained"
                required.append(
                    f"{label} closing differs from opening plus movements by "
                    f"{unexplained} {currency}. Another account's difference does not clear this one."
                )
            elif checkpoint.get("closing_evidence") == "independent":
                closing_status = "independent"
            else:
                closing_status = "missing"
                required.append(
                    f"Independent closing evidence is missing for {label}. "
                    "Name the statement balance. Do not cite a source-derived closing sum."
                )
        for item in transfers:
            if item["state"] != "evidenced":
                required.append(item["reason"])
        findings.append(
            {
                "account_kind": component["account_kind"],
                "portfolio_id": component["portfolio_id"],
                "bank_account_id": component["bank_account_id"],
                "currency": currency,
                "label": label,
                "opening_status": opening_status,
                "closing_status": closing_status,
                "unexplained_difference": unexplained,
                "stated_closing_native": None if checkpoint is None else checkpoint["closing_cash_native"],
                "expected_closing_native": None if checkpoint is None else checkpoint["expected_closing_native"],
                "reconstructed_closing_identity": reconstructed_closing_identity(component),
                "unmatched_transfers": [item for item in transfers if item["state"] != "evidenced"],
                "required_evidence": required,
            }
        )
    return findings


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
    account_findings: list[dict]
    savings_funding_review: dict


def build_reconciliation_report(*, user, scope: ResolvedPortfolioScope, display_currency: str) -> ReconciliationReport:
    revision = compute_reconciliation_revision(user=user, scope=scope)
    sf = _scope_filter(scope)
    # Active set is complete — never truncate to a "latest 20" window.
    checkpoint_scope = _checkpoint_report_filter(scope)
    active_checkpoints = list(
        ContributionCoverageCheckpoint.objects.filter(
            user=user, superseded_at__isnull=True
        ).filter(checkpoint_scope).order_by("-checkpoint_date", "-id")
    )
    history_checkpoints = list(
        ContributionCoverageCheckpoint.objects.filter(
            user=user, superseded_at__isnull=False
        ).filter(checkpoint_scope).order_by("-superseded_at", "-id")[:100]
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
            user=user, supersedes_id__isnull=False
        ).filter(checkpoint_scope).only("supersedes_id", "correction_reason")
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
            if "source_derived_closing" in payload.get("blockers", []):
                warnings.append(
                    f"{payload['account_kind']} {payload['currency']} closing reference is a "
                    "source-derived total, not an independent statement balance."
                )
            if payload.get("aggregate_scope_checkpoint"):
                warnings.append(
                    f"{payload['account_kind']} {payload['currency']} checkpoint "
                    f"{payload['opening_date']}→{payload['checkpoint_date']} is an All Portfolios total. "
                    "It remains on record and is not proof for an individual broker portfolio."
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

    transfer_items = _imported_transfer_items(user=user, scope=scope, evidence_rows=evidence_rows)
    open_transfer_items = [item for item in transfer_items if item["state"] != "evidenced"]
    if open_transfer_items:
        blockers.append("unresolved_transfer")
        warnings.append(
            "Imported transfers still need a verified link and transfer-pair evidence. "
            "An equal amount is not a pair."
        )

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

    from debt.savings_funding import list_review
    savings_funding_review = list_review(user, scope)
    if savings_funding_review['unresolved_count']:
        blockers.append('unresolved_savings_funding')
        warnings.append('Imported savings funding has unresolved provenance. Review the existing movements; do not post duplicate cash.')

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
        savings_funding_review=savings_funding_review,
        account_findings=_build_account_findings(
            scope=scope,
            components=required_components,
            checkpoint_payloads=checkpoint_payloads,
            evidence_rows=evidence_rows,
            transfer_items=transfer_items,
        ),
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
            "source_derived_closing",
            "missing_opening_evidence",
            "missing_bank_account",
            "missing_component_checkpoint",
            "missing_component_opening_evidence",
            "unresolved_transfer",
            "unresolved_adjustment",
            "unresolved_savings_funding",
            "excluded_account_funding",
            "broker_account_outside_scope",
        }
        return sorted(blocking & required)
    if status == "complete_from_inception":
        required = {
            "missing_checkpoint",
            "unexplained_cash_difference",
            "missing_checkpoint_evidence",
            "source_derived_closing",
            "missing_opening_evidence",
            "incomplete_inception_funding",
            "missing_evidence",
            "missing_bank_account",
            "missing_component_checkpoint",
            "missing_component_opening_evidence",
            "unresolved_transfer",
            "unresolved_adjustment",
            "unresolved_savings_funding",
            "excluded_account_funding",
            "broker_account_outside_scope",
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


def _invalidate_checkpoint_confirmations(
    *,
    user,
    scope: ResolvedPortfolioScope,
    portfolio_id: int | None,
    account_kind: str,
) -> None:
    """A named All Portfolios broker checkpoint reopens that portfolio and All Portfolios."""
    _invalidate_scope_confirmations(user=user, scope=scope)
    if (
        scope.kind != "single"
        and (account_kind or "").upper() == "BROKER"
        and portfolio_id is not None
    ):
        _invalidate_scope_confirmations(
            user=user,
            scope=ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio_id]),
        )


def _broker_checkpoint_portfolio_id(*, user, scope: ResolvedPortfolioScope, account_kind: str, requested):
    """Single-portfolio checkpoints stay bound to that portfolio. All Portfolios must name one."""
    from portfolios.models import Portfolio

    if scope.kind == "single":
        if account_kind == "BROKER" and requested not in (None, scope.portfolio_ids[0]):
            raise ValueError("portfolio_id must match the selected portfolio")
        return scope.portfolio_ids[0]
    if account_kind != "BROKER":
        return None
    if requested is None:
        raise ValueError(
            "portfolio_id is required for an All Portfolios broker checkpoint. "
            "Name the broker portfolio. A scope total is not account evidence."
        )
    portfolio_id = int(requested)
    if portfolio_id not in scope.portfolio_ids:
        raise ValueError("portfolio_id is outside the selected portfolio scope")
    if not Portfolio.objects.filter(pk=portfolio_id, user=user, is_active=True).exists():
        raise ValueError("portfolio_id was not found as an owned active portfolio")
    return portfolio_id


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
        portfolio_id = _broker_checkpoint_portfolio_id(
            user=user,
            scope=scope,
            account_kind=account_kind,
            requested=validated.get("portfolio_id"),
        )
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
        _invalidate_checkpoint_confirmations(
            user=user,
            scope=scope,
            portfolio_id=portfolio_id,
            account_kind=account_kind,
        )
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

    with transaction.atomic():
        acquire_locks_for_scope(user=user, scope=scope)
        try:
            original = (
                ContributionCoverageCheckpoint.objects.select_for_update()
                .filter(pk=checkpoint_id, user=user)
                .filter(_checkpoint_report_filter(scope))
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
        requested_portfolio_id = validated.get("portfolio_id")
        if requested_portfolio_id is not None and requested_portfolio_id != original.portfolio_id:
            raise CheckpointSupersessionError(
                "Replacement broker portfolio must match the checkpoint being corrected"
            )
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
        _invalidate_checkpoint_confirmations(
            user=user,
            scope=scope,
            portfolio_id=original.portfolio_id,
            account_kind=account_kind,
        )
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
