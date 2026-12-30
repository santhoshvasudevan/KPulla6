"""Optional saved Metric Sheet and Allocation History groups (#169).

Groups are additive. A missing or stale group does not block valuation-pair
publication or read. Each group is checked independently and is never labeled
current when coverage is unknown.

Each optional group build and best-effort coverage check runs in its own
savepoint so a database error cannot poison valuation-pair publication.
Coverage is captured before and after the calculator; a mismatch drops that
group only. Publication then drops a group whose coverage changed after the
build snapshot, without refusing the pair or the other group.
"""

from __future__ import annotations

import logging

from django.db import transaction

from market_data.models import Asset, BenchmarkIndexConfig
from portfolios.models import DashboardValuationPairPublication
from portfolios.report_payloads import (
    build_allocation_history_payload,
    build_metric_sheet_payload,
)
from portfolios.saved_dashboard_refresh import (
    SavedLookupUncovered,
    _digest,
    uncovered_digest,
)
from portfolios.scope import ResolvedPortfolioScope

logger = logging.getLogger(__name__)

METRIC_SHEET_RANGE = "1Y"
ALLOCATION_HISTORY_RANGE = "ALL"
GROUP_STATUS_SAVED = "saved"
GROUP_STATUS_UNAVAILABLE = "unavailable"


def _log_group_omission(group: str, reason: str, exc: BaseException | None = None) -> None:
    """Diagnostic without payload, query text, or secrets."""
    if exc is None:
        logger.info("saved dashboard group %s omitted: %s", group, reason)
        return
    logger.warning(
        "saved dashboard group %s omitted after %s: %s",
        group,
        reason,
        type(exc).__name__,
    )


def _run_in_savepoint(fn):
    """Run optional-group SQL inside a savepoint. Re-raise after rollback."""
    with transaction.atomic():
        return fn()


def metric_sheet_coverage_digest(user, *, uncovered: str | None = None) -> str:
    """Pair uncovered inputs plus Metric Sheet-only benchmark catalog."""
    benchmarks = list(
        BenchmarkIndexConfig.objects.order_by("id").values_list(
            "id",
            "symbol",
            "display_name",
            "enabled",
            "currency",
            "source",
            "updated_at",
        )
    )
    return _digest(
        {
            "uncovered": uncovered if uncovered is not None else uncovered_digest(user),
            "benchmark_index_config": benchmarks,
            "range": METRIC_SHEET_RANGE,
            "benchmark": "",
        }
    )


def allocation_history_coverage_digest(user, *, uncovered: str | None = None) -> str:
    """Pair uncovered inputs plus Allocation History display names."""
    names = list(
        Asset.objects.order_by("id").values_list("id", "symbol", "display_name")
    )
    return _digest(
        {
            "uncovered": uncovered if uncovered is not None else uncovered_digest(user),
            "asset_display_names": names,
            "range": ALLOCATION_HISTORY_RANGE,
        }
    )


def metric_sheet_payload_valid(payload) -> bool:
    if not (
        isinstance(payload, dict)
        and isinstance(payload.get("metrics"), dict)
        and isinstance(payload.get("range"), dict)
    ):
        return False
    code = payload["range"].get("code")
    return code in (None, METRIC_SHEET_RANGE)


def allocation_history_payload_valid(payload) -> bool:
    if not (
        isinstance(payload, dict)
        and isinstance(payload.get("points"), list)
        and "range" in payload
        and "currency" in payload
    ):
        return False
    return payload.get("range") in (None, ALLOCATION_HISTORY_RANGE)


def _empty_groups() -> dict:
    from portfolios.saved_dashboard_health_groups import _empty_health_groups

    groups = {
        "metric_sheet_payload": None,
        "metric_sheet_coverage": "",
        "allocation_history_payload": None,
        "allocation_history_coverage": "",
    }
    groups.update(_empty_health_groups())
    return groups


def _build_one_group(
    *,
    name: str,
    user,
    digest_fn,
    build_fn,
    valid_fn,
) -> tuple[dict | None, str]:
    from portfolios.saved_dashboard_pair import json_ready

    def _build():
        before = digest_fn(user)
        payload = json_ready(build_fn())
        if not valid_fn(payload):
            _log_group_omission(name, "unsupported or malformed payload")
            return None, ""
        after = digest_fn(user)
        if after != before:
            _log_group_omission(name, "coverage changed during build")
            return None, ""
        return payload, before

    try:
        return _run_in_savepoint(_build)
    except Exception as exc:
        _log_group_omission(name, "build failed", exc)
        return None, ""


def build_optional_groups(*, user, scope: ResolvedPortfolioScope, display_currency: str) -> dict:
    """Build each default group independently. Failures omit that group only."""
    groups = _empty_groups()
    metric_payload, metric_coverage = _build_one_group(
        name="metric_sheet",
        user=user,
        digest_fn=metric_sheet_coverage_digest,
        build_fn=lambda: build_metric_sheet_payload(
            user=user,
            scope=scope,
            display_currency=display_currency,
            range_code=METRIC_SHEET_RANGE,
            benchmark_symbol=None,
        ),
        valid_fn=metric_sheet_payload_valid,
    )
    groups["metric_sheet_payload"] = metric_payload
    groups["metric_sheet_coverage"] = metric_coverage
    allocation_payload, allocation_coverage = _build_one_group(
        name="allocation_history",
        user=user,
        digest_fn=allocation_history_coverage_digest,
        build_fn=lambda: build_allocation_history_payload(
            user=user,
            scope=scope,
            display_currency=display_currency,
            range_code=ALLOCATION_HISTORY_RANGE,
        ),
        valid_fn=allocation_history_payload_valid,
    )
    groups["allocation_history_payload"] = allocation_payload
    groups["allocation_history_coverage"] = allocation_coverage
    from portfolios.saved_dashboard_health_groups import build_health_groups

    groups.update(
        build_health_groups(
            user=user,
            scope=scope,
            display_currency=display_currency,
        )
    )
    return groups


def discard_obsolete_groups(user, groups: dict) -> dict:
    """Drop only groups whose coverage changed after the build snapshot."""
    updated = _empty_groups()
    checks = (
        (
            "metric_sheet",
            "metric_sheet_payload",
            "metric_sheet_coverage",
            metric_sheet_coverage_digest,
            metric_sheet_payload_valid,
        ),
        (
            "allocation_history",
            "allocation_history_payload",
            "allocation_history_coverage",
            allocation_history_coverage_digest,
            allocation_history_payload_valid,
        ),
    )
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
    from portfolios.saved_dashboard_health_groups import discard_obsolete_health_groups

    updated.update(discard_obsolete_health_groups(user, groups))
    return updated


def _unavailable_group() -> dict:
    return {"status": GROUP_STATUS_UNAVAILABLE}


def _current_coverage(name: str, digest_fn, user, *, uncovered: str | None = None) -> str | None:
    def _check():
        if uncovered is None:
            return digest_fn(user)
        return digest_fn(user, uncovered=uncovered)

    try:
        return _run_in_savepoint(_check)
    except Exception as exc:
        _log_group_omission(name, "lookup coverage check failed", exc)
        return None


def _shared_uncovered_for_lookup(user, shared: SavedLookupUncovered | None) -> str | None:
    if shared is None:
        return None
    if shared.user_id != user.id:
        return None
    return shared.digest


def lookup_metric_sheet_group(
    user,
    publication: DashboardValuationPairPublication,
    *,
    freshness: str,
    display_currency: str,
    uncovered: str | None = None,
) -> dict:
    payload = publication.metric_sheet_payload
    coverage = publication.metric_sheet_coverage or ""
    if not coverage or not metric_sheet_payload_valid(payload):
        return _unavailable_group()
    current = _current_coverage(
        "metric_sheet", metric_sheet_coverage_digest, user, uncovered=uncovered
    )
    if current is None or current != coverage:
        return _unavailable_group()
    return {
        "status": GROUP_STATUS_SAVED,
        "freshness": freshness,
        "version": publication.version,
        "range": METRIC_SHEET_RANGE,
        "benchmark": None,
        "display_currency": display_currency,
        "payload": payload,
    }


def lookup_allocation_history_group(
    user,
    publication: DashboardValuationPairPublication,
    *,
    freshness: str,
    display_currency: str,
    uncovered: str | None = None,
) -> dict:
    payload = publication.allocation_history_payload
    coverage = publication.allocation_history_coverage or ""
    if not coverage or not allocation_history_payload_valid(payload):
        return _unavailable_group()
    current = _current_coverage(
        "allocation_history",
        allocation_history_coverage_digest,
        user,
        uncovered=uncovered,
    )
    if current is None or current != coverage:
        return _unavailable_group()
    return {
        "status": GROUP_STATUS_SAVED,
        "freshness": freshness,
        "version": publication.version,
        "range": ALLOCATION_HISTORY_RANGE,
        "display_currency": display_currency,
        "payload": payload,
    }


def attach_saved_groups(
    user,
    publication,
    pair: dict,
    *,
    uncovered: SavedLookupUncovered | None = None,
) -> dict:
    """Attach independently checked groups. Pair success does not require them."""
    freshness = pair.get("freshness") or ""
    display_currency = pair.get("display_currency") or ""
    shared = _shared_uncovered_for_lookup(user, uncovered)
    pair["metric_sheet"] = lookup_metric_sheet_group(
        user,
        publication,
        freshness=freshness,
        display_currency=display_currency,
        uncovered=shared,
    )
    pair["allocation_history"] = lookup_allocation_history_group(
        user,
        publication,
        freshness=freshness,
        display_currency=display_currency,
        uncovered=shared,
    )
    from portfolios.saved_dashboard_health_groups import attach_health_groups

    return attach_health_groups(
        user, publication, pair, uncovered=shared
    )
