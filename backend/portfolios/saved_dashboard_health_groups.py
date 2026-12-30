"""Optional saved Known Net Contributions and Portfolio Health input groups (#170).

Contribution coverage reconciliation and transaction review stay separate.
A missing or stale group does not hide the valuation pair or another group.
Unknown coverage is never labeled current.
"""

from __future__ import annotations

from debt.models import SavingsFundingDecision
from portfolios.models import (
    ContributionCoverageCheckpoint,
    ContributionCoverageConfirmation,
    ContributionEvidenceRecord,
    DashboardValuationPairPublication,
)
from portfolios.report_payloads import (
    build_net_contributions_payload,
    build_reconciliation_payload,
    build_transaction_review_payload,
)
from portfolios.saved_dashboard_groups import (
    GROUP_STATUS_SAVED,
    _build_one_group,
    _current_coverage,
    _unavailable_group,
)
from portfolios.saved_dashboard_refresh import _digest, uncovered_digest
from portfolios.scope import ResolvedPortfolioScope
from transactions.models import MutualFundTransactionDetail, StockTransactionIdentity


HEALTH_GROUP_KEYS = (
    "net_contributions_payload",
    "net_contributions_coverage",
    "reconciliation_payload",
    "reconciliation_coverage",
    "transaction_review_payload",
    "transaction_review_coverage",
)


def _empty_health_groups() -> dict:
    return {
        "net_contributions_payload": None,
        "net_contributions_coverage": "",
        "reconciliation_payload": None,
        "reconciliation_coverage": "",
        "transaction_review_payload": None,
        "transaction_review_coverage": "",
    }


def net_contributions_coverage_digest(user, *, uncovered: str | None = None) -> str:
    funding = list(
        SavingsFundingDecision.objects.filter(user=user)
        .order_by("id")
        .values_list(
            "id",
            "movement_id",
            "classification",
            "source_revision",
            "created_at",
        )
    )
    evidence = list(
        ContributionEvidenceRecord.objects.filter(user=user)
        .order_by("id")
        .values_list("id", "classification", "source_identity", "updated_at")
    )
    return _digest(
        {
            "uncovered": uncovered if uncovered is not None else uncovered_digest(user),
            "savings_funding": funding,
            "contribution_evidence": evidence,
        }
    )


def reconciliation_coverage_digest(user, *, uncovered: str | None = None) -> str:
    checkpoints = list(
        ContributionCoverageCheckpoint.objects.filter(user=user)
        .order_by("id")
        .values_list(
            "id",
            "scope_kind",
            "account_kind",
            "checkpoint_date",
            "opening_cash_native",
            "closing_cash_native",
            "superseded_at",
            "updated_at",
        )
    )
    confirmations = list(
        ContributionCoverageConfirmation.objects.filter(user=user)
        .order_by("id")
        .values_list(
            "id",
            "scope_kind",
            "status",
            "reviewed_revision",
            "invalidated_at",
            "created_at",
        )
    )
    evidence = list(
        ContributionEvidenceRecord.objects.filter(user=user)
        .order_by("id")
        .values_list("id", "classification", "source_identity", "updated_at")
    )
    funding = list(
        SavingsFundingDecision.objects.filter(user=user)
        .order_by("id")
        .values_list("id", "movement_id", "classification", "source_revision")
    )
    return _digest(
        {
            "uncovered": uncovered if uncovered is not None else uncovered_digest(user),
            "checkpoints": checkpoints,
            "confirmations": confirmations,
            "contribution_evidence": evidence,
            "savings_funding": funding,
        }
    )


def transaction_review_coverage_digest(user, *, uncovered: str | None = None) -> str:
    portfolio_ids = list(
        user.portfolios.order_by("id").values_list("id", flat=True)
    )
    details = list(
        MutualFundTransactionDetail.objects.filter(
            transaction__portfolio_id__in=portfolio_ids
        )
        .order_by("id")
        .values_list(
            "id",
            "transaction_id",
            "nav_source",
            "nav",
            "nav_date",
            "statement_nav",
            "amount_difference_class",
        )
    )
    identities = list(
        StockTransactionIdentity.objects.filter(
            transaction__portfolio_id__in=portfolio_ids
        )
        .order_by("id")
        .values_list("id", "transaction_id", "price_check_revision")
    )
    return _digest(
        {
            "uncovered": uncovered if uncovered is not None else uncovered_digest(user),
            "mf_details": details,
            "stock_identities": identities,
        }
    )


def net_contributions_payload_valid(payload) -> bool:
    return bool(
        isinstance(payload, dict)
        and "net_contributions" in payload
        and "coverage_status" in payload
        and "currency" in payload
    )


def reconciliation_payload_valid(payload) -> bool:
    return bool(
        isinstance(payload, dict)
        and "status" in payload
        and "revision" in payload
        and "warnings" in payload
    )


def transaction_review_payload_valid(payload) -> bool:
    return bool(
        isinstance(payload, dict)
        and "count" in payload
        and "portfolio_scope" in payload
        and isinstance(payload.get("transactions"), list)
    )


def build_health_groups(*, user, scope: ResolvedPortfolioScope, display_currency: str) -> dict:
    groups = _empty_health_groups()
    net_payload, net_coverage = _build_one_group(
        name="net_contributions",
        user=user,
        digest_fn=net_contributions_coverage_digest,
        build_fn=lambda: build_net_contributions_payload(
            user=user,
            scope=scope,
            display_currency=display_currency,
        ),
        valid_fn=net_contributions_payload_valid,
    )
    groups["net_contributions_payload"] = net_payload
    groups["net_contributions_coverage"] = net_coverage
    recon_payload, recon_coverage = _build_one_group(
        name="reconciliation",
        user=user,
        digest_fn=reconciliation_coverage_digest,
        build_fn=lambda: build_reconciliation_payload(
            user=user,
            scope=scope,
            display_currency=display_currency,
        ),
        valid_fn=reconciliation_payload_valid,
    )
    groups["reconciliation_payload"] = recon_payload
    groups["reconciliation_coverage"] = recon_coverage
    review_payload, review_coverage = _build_one_group(
        name="transaction_review",
        user=user,
        digest_fn=transaction_review_coverage_digest,
        build_fn=lambda: build_transaction_review_payload(user=user, scope=scope),
        valid_fn=transaction_review_payload_valid,
    )
    groups["transaction_review_payload"] = review_payload
    groups["transaction_review_coverage"] = review_coverage
    return groups


def discard_obsolete_health_groups(user, groups: dict) -> dict:
    updated = _empty_health_groups()
    checks = (
        (
            "net_contributions",
            "net_contributions_payload",
            "net_contributions_coverage",
            net_contributions_coverage_digest,
            net_contributions_payload_valid,
        ),
        (
            "reconciliation",
            "reconciliation_payload",
            "reconciliation_coverage",
            reconciliation_coverage_digest,
            reconciliation_payload_valid,
        ),
        (
            "transaction_review",
            "transaction_review_payload",
            "transaction_review_coverage",
            transaction_review_coverage_digest,
            transaction_review_payload_valid,
        ),
    )
    from portfolios.saved_dashboard_groups import _log_group_omission, _run_in_savepoint

    for name, payload_key, coverage_key, digest_fn, valid_fn in checks:
        payload = groups.get(payload_key)
        coverage = groups.get(coverage_key) or ""
        if not coverage or not valid_fn(payload):
            continue
        try:
            current = _run_in_savepoint(lambda digest_fn=digest_fn: digest_fn(user))
        except Exception as exc:
            _log_group_omission(name, "publication coverage check failed", exc)
            continue
        if current != coverage:
            _log_group_omission(name, "coverage changed after snapshot")
            continue
        updated[payload_key] = payload
        updated[coverage_key] = coverage
    return updated


def _lookup_health_group(
    *,
    name: str,
    publication: DashboardValuationPairPublication,
    payload,
    coverage: str,
    digest_fn,
    valid_fn,
    user,
    freshness: str,
    display_currency: str | None,
    uncovered: str | None = None,
) -> dict:
    if not coverage or not valid_fn(payload):
        return _unavailable_group()
    current = _current_coverage(name, digest_fn, user, uncovered=uncovered)
    if current is None or current != coverage:
        return _unavailable_group()
    group = {
        "status": GROUP_STATUS_SAVED,
        "freshness": freshness,
        "version": publication.version,
        "payload": payload,
    }
    if display_currency is not None:
        group["display_currency"] = display_currency
    return group


def lookup_net_contributions_group(
    user,
    publication,
    *,
    freshness: str,
    display_currency: str,
    uncovered: str | None = None,
) -> dict:
    return _lookup_health_group(
        name="net_contributions",
        publication=publication,
        payload=publication.net_contributions_payload,
        coverage=publication.net_contributions_coverage or "",
        digest_fn=net_contributions_coverage_digest,
        valid_fn=net_contributions_payload_valid,
        user=user,
        freshness=freshness,
        display_currency=display_currency,
        uncovered=uncovered,
    )


def lookup_reconciliation_group(
    user,
    publication,
    *,
    freshness: str,
    display_currency: str,
    uncovered: str | None = None,
) -> dict:
    return _lookup_health_group(
        name="reconciliation",
        publication=publication,
        payload=publication.reconciliation_payload,
        coverage=publication.reconciliation_coverage or "",
        digest_fn=reconciliation_coverage_digest,
        valid_fn=reconciliation_payload_valid,
        user=user,
        freshness=freshness,
        display_currency=display_currency,
        uncovered=uncovered,
    )


def lookup_transaction_review_group(
    user, publication, *, freshness: str, uncovered: str | None = None
) -> dict:
    return _lookup_health_group(
        name="transaction_review",
        publication=publication,
        payload=publication.transaction_review_payload,
        coverage=publication.transaction_review_coverage or "",
        digest_fn=transaction_review_coverage_digest,
        valid_fn=transaction_review_payload_valid,
        user=user,
        freshness=freshness,
        display_currency=None,
        uncovered=uncovered,
    )


def attach_health_groups(
    user, publication, pair: dict, *, uncovered: str | None = None
) -> dict:
    freshness = pair.get("freshness") or ""
    display_currency = pair.get("display_currency") or ""
    pair["net_contributions"] = lookup_net_contributions_group(
        user,
        publication,
        freshness=freshness,
        display_currency=display_currency,
        uncovered=uncovered,
    )
    pair["reconciliation"] = lookup_reconciliation_group(
        user,
        publication,
        freshness=freshness,
        display_currency=display_currency,
        uncovered=uncovered,
    )
    pair["transaction_review"] = lookup_transaction_review_group(
        user,
        publication,
        freshness=freshness,
        uncovered=uncovered,
    )
    return pair
