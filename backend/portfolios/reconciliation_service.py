from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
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


@dataclass(frozen=True)
class ReconciliationReport:
    revision: str
    status: str
    coverage_since: str | None
    warnings: list[str]
    net_contributions: dict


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
    status = "needs_review"
    if confirmation and confirmation.reviewed_revision == revision and confirmation.invalidated_at is None:
        status = confirmation.status
    elif checkpoint:
        status = "reconciled_since_date"
    if checkpoint is None:
        warnings.append("No evidence checkpoints recorded.")
    return ReconciliationReport(
        revision=revision,
        status=status,
        coverage_since=checkpoint.checkpoint_date.isoformat() if checkpoint else None,
        warnings=warnings,
        net_contributions=net_payload,
    )


def create_coverage_confirmation(
    *,
    user,
    scope: ResolvedPortfolioScope,
    status: str,
    reviewed_revision: str,
    evidence_summary: str,
) -> ContributionCoverageConfirmation:
    current_revision = compute_reconciliation_revision(user=user, scope=scope)
    if current_revision != reviewed_revision:
        raise ValueError("stale_review_revision")
    sf = _scope_filter(scope)
    now = datetime.now(timezone.utc)
    ContributionCoverageConfirmation.objects.filter(user=user, **sf, invalidated_at__isnull=True).update(invalidated_at=now)
    return ContributionCoverageConfirmation.objects.create(
        user=user,
        portfolio_id=scope.portfolio_ids[0] if scope.kind == "single" else None,
        scope_kind="single" if scope.kind == "single" else "all",
        status=status,
        reviewed_revision=reviewed_revision,
        evidence_summary=evidence_summary or "",
        confirmed_by=user,
    )
