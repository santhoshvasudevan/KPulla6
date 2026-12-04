from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha1

from cash.models import CashLedgerEntry
from debt.models import CashMovement
from portfolios.models import (
    ContributionCoverageCheckpoint,
    ContributionCoverageConfirmation,
    ContributionEvidenceRecord,
)
from portfolios.net_contributions_service import build_net_contributions_report
from portfolios.scope import ResolvedPortfolioScope


def _scope_filter(scope: ResolvedPortfolioScope) -> dict:
    if scope.kind == "single":
        return {"scope_kind": "single", "portfolio_id": scope.portfolio_ids[0]}
    return {"scope_kind": "all", "portfolio__isnull": True}


def compute_reconciliation_revision(*, user, scope: ResolvedPortfolioScope) -> str:
    latest_parts: list[str] = []
    latest_ledger = (
        CashLedgerEntry.objects.filter(portfolio_id__in=scope.portfolio_ids)
        .order_by("-updated_at")
        .values_list("updated_at", flat=True)
        .first()
    )
    latest_bank = (
        CashMovement.objects.filter(user=user, portfolio_id__in=scope.portfolio_ids)
        .order_by("-updated_at")
        .values_list("updated_at", flat=True)
        .first()
    )
    sf = _scope_filter(scope)
    latest_checkpoint = (
        ContributionCoverageCheckpoint.objects.filter(user=user, **sf)
        .order_by("-updated_at")
        .values_list("updated_at", flat=True)
        .first()
    )
    latest_evidence = (
        ContributionEvidenceRecord.objects.filter(user=user, **sf)
        .order_by("-updated_at")
        .values_list("updated_at", flat=True)
        .first()
    )
    for stamp in (latest_ledger, latest_bank, latest_checkpoint, latest_evidence):
        latest_parts.append(stamp.isoformat() if stamp else "-")
    digest = sha1("|".join(latest_parts).encode("utf-8")).hexdigest()
    return digest


def _broker_native_balance_through(*, portfolio_ids: list[int], currency: str, as_of) -> Decimal:
    # Broker CashLedgerEntry amounts are already signed (credits +, withdrawals -).
    total = Decimal("0")
    for amount in CashLedgerEntry.objects.filter(
        portfolio_id__in=portfolio_ids,
        currency=currency,
        date__lte=as_of,
    ).values_list("amount", flat=True):
        total += Decimal(str(amount))
    return total


def _checkpoint_payload(checkpoint: ContributionCoverageCheckpoint | None, *, scope: ResolvedPortfolioScope) -> dict | None:
    if checkpoint is None:
        return None
    recorded_close = _broker_native_balance_through(
        portfolio_ids=scope.portfolio_ids,
        currency=checkpoint.currency,
        as_of=checkpoint.checkpoint_date,
    )
    unexplained = Decimal(str(checkpoint.closing_cash_native)) - recorded_close
    return {
        "id": checkpoint.id,
        "checkpoint_date": checkpoint.checkpoint_date.isoformat(),
        "currency": checkpoint.currency,
        "opening_cash_native": float(checkpoint.opening_cash_native),
        "closing_cash_native": float(checkpoint.closing_cash_native),
        "evidence_reference": checkpoint.evidence_reference or None,
        "note": checkpoint.note or None,
        "recorded_closing_cash_native": float(recorded_close),
        "unexplained_difference": float(unexplained),
    }


@dataclass(frozen=True)
class ReconciliationReport:
    revision: str
    status: str
    coverage_since: str | None
    warnings: list[str]
    net_contributions: dict
    checkpoint: dict | None
    evidence: list[dict]
    blockers: list[str]


def build_reconciliation_report(*, user, scope: ResolvedPortfolioScope, display_currency: str) -> ReconciliationReport:
    revision = compute_reconciliation_revision(user=user, scope=scope)
    sf = _scope_filter(scope)
    checkpoint = (
        ContributionCoverageCheckpoint.objects.filter(user=user, **sf)
        .order_by("-checkpoint_date", "-id")
        .first()
    )
    confirmation = (
        ContributionCoverageConfirmation.objects.filter(user=user, **sf)
        .order_by("-created_at", "-id")
        .first()
    )
    evidence_rows = list(
        ContributionEvidenceRecord.objects.filter(user=user, **sf).order_by("-created_at", "-id")[:50]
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
    checkpoint_payload = _checkpoint_payload(checkpoint, scope=scope)
    if checkpoint is None:
        warnings.append("No evidence checkpoints recorded.")
        blockers.append("missing_checkpoint")
    elif checkpoint_payload and abs(checkpoint_payload["unexplained_difference"]) > 0.0001:
        warnings.append("Checkpoint closing cash does not match recorded ledger movements.")
        blockers.append("unexplained_cash_difference")
    if net.coverage_status != "known_from_inception":
        blockers.append("incomplete_inception_funding")
    if not evidence_rows:
        blockers.append("missing_evidence")

    status = "needs_review"
    if confirmation and confirmation.reviewed_revision == revision and confirmation.invalidated_at is None:
        status = confirmation.status
    elif checkpoint and "unexplained_cash_difference" not in blockers:
        status = "reconciled_since_date"

    evidence_payload = [
        {
            "id": row.id,
            "classification": row.classification,
            "source_identity": row.source_identity,
            "evidence_reference": row.evidence_reference or None,
            "note": row.note or None,
            "reviewed_by_id": row.reviewed_by_id,
            "created_at": row.created_at.isoformat(),
        }
        for row in evidence_rows
    ]
    return ReconciliationReport(
        revision=revision,
        status=status,
        coverage_since=checkpoint.checkpoint_date.isoformat() if checkpoint else None,
        warnings=warnings,
        net_contributions=net_payload,
        checkpoint=checkpoint_payload,
        evidence=evidence_payload,
        blockers=blockers,
    )


def create_coverage_confirmation(
    *,
    user,
    scope: ResolvedPortfolioScope,
    status: str,
    reviewed_revision: str,
    evidence_summary: str,
    display_currency: str = "EUR",
) -> ContributionCoverageConfirmation:
    current_revision = compute_reconciliation_revision(user=user, scope=scope)
    if current_revision != reviewed_revision:
        raise ValueError("stale_review_revision")

    report = build_reconciliation_report(
        user=user,
        scope=scope,
        display_currency=display_currency,
    )
    if status == "complete_from_inception":
        if "incomplete_inception_funding" in report.blockers or "missing_evidence" in report.blockers:
            raise ValueError("complete_from_inception_requires_evidenced_inception")
        if "unexplained_cash_difference" in report.blockers:
            raise ValueError("complete_from_inception_blocked_by_cash_mismatch")

    sf = _scope_filter(scope)
    now = datetime.now(timezone.utc)
    ContributionCoverageConfirmation.objects.filter(user=user, **sf, invalidated_at__isnull=True).update(
        invalidated_at=now
    )
    return ContributionCoverageConfirmation.objects.create(
        user=user,
        portfolio_id=scope.portfolio_ids[0] if scope.kind == "single" else None,
        scope_kind="single" if scope.kind == "single" else "all",
        status=status,
        reviewed_revision=reviewed_revision,
        evidence_summary=evidence_summary or "",
        confirmed_by=user,
    )
