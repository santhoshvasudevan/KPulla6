from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha1

from cash.models import CashLedgerEntry
from debt.models import CashMovement
from portfolios.models import (
    ContributionCoverageCheckpoint,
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
    status = "reconciled_since_date" if checkpoint else "needs_review"
    if checkpoint is None:
        warnings.append("No evidence checkpoints recorded.")
    return ReconciliationReport(
        revision=revision,
        status=status,
        coverage_since=checkpoint.checkpoint_date.isoformat() if checkpoint else None,
        warnings=warnings,
        net_contributions=net_payload,
    )
