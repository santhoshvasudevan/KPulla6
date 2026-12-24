"""Saved linked Value History and Metric Sheet ranges (#171).

Default 1Y Value History and Metric Sheet stay on the pair publication.
This module prepares the other supported daily ranges for the same saved
scope and currency. Reads never build. A missing or stale range falls back
independently and does not hide the default pair. Linked publication runs
only after the default pair version is already readable.
"""

from __future__ import annotations

import logging

from django.db import connection, transaction

from market_data.models import BenchmarkIndexConfig
from portfolios import dates as portfolio_dates
from portfolios.models import (
    DashboardLinkedRangeResult,
    DashboardRefreshWork,
    DashboardSourceRevision,
    DashboardValuationPairPublication,
    DashboardValuationPairSet,
    Portfolio,
)
from portfolios.report_payloads import (
    build_metric_sheet_payload,
    build_value_performance_payload,
    nominal_value_history_range,
)
from portfolios.saved_dashboard_groups import GROUP_STATUS_SAVED, GROUP_STATUS_UNAVAILABLE
from portfolios.saved_dashboard_pair import (
    PAIR_METRIC,
    PAIR_RANGE,
    PAYLOAD_FORMAT,
    json_ready,
    membership_key,
    request_matches_identity,
    require_saved_pair_runtime_before_write,
    resolve_saved_pair_identity,
    saved_pair_runtime_allowed,
    _identity_matches_set,
    _publication_complete,
    _scope_for_identity,
)
from portfolios.saved_dashboard_refresh import (
    _digest,
    _reload_active_owner,
    capture_publication_inputs,
    pair_refresh_state,
    uncovered_digest,
)

logger = logging.getLogger(__name__)

SUPPORTED_LINKED_RANGES = ("7D", "30D", "YTD", "1Y", "3Y", "5Y", "ALL")
STORED_LINKED_RANGES = DashboardLinkedRangeResult.LINKED_RANGE_CODES
MAX_LINKED_RANGES_PER_VERSION = len(STORED_LINKED_RANGES)


def _log_omission(range_code: str, reason: str, exc: BaseException | None = None) -> None:
    if exc is None:
        logger.info("saved dashboard linked range %s omitted: %s", range_code, reason)
        return
    logger.warning(
        "saved dashboard linked range %s omitted after %s: %s",
        range_code,
        reason,
        type(exc).__name__,
    )


def _run_in_savepoint(fn):
    with transaction.atomic():
        return fn()


def normalize_linked_range(value) -> str | None:
    code = str(value or "").strip().upper()
    if code in SUPPORTED_LINKED_RANGES:
        return code
    return None


def linked_performance_coverage_digest(user, range_code: str) -> str:
    return _digest(
        {
            "uncovered": uncovered_digest(user),
            "range": range_code,
            "metric": PAIR_METRIC,
            "benchmark": "",
        }
    )


def linked_metric_sheet_coverage_digest(user, range_code: str) -> str:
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
            "uncovered": uncovered_digest(user),
            "benchmark_index_config": benchmarks,
            "range": range_code,
            "benchmark": "",
        }
    )


def performance_payload_valid(payload) -> bool:
    if isinstance(payload, list):
        return True
    return isinstance(payload, dict) and isinstance(payload.get("points"), list)


def metric_sheet_payload_valid(payload, range_code: str) -> bool:
    if not (
        isinstance(payload, dict)
        and isinstance(payload.get("metrics"), dict)
        and isinstance(payload.get("range"), dict)
    ):
        return False
    code = payload["range"].get("code")
    return code in (None, range_code)


def _pair_query_for_identity(identity, query) -> dict:
    data = dict(query.items()) if hasattr(query, "items") else dict(query or {})
    data["metric"] = data.get("metric") or PAIR_METRIC
    data["range"] = PAIR_RANGE
    if identity.display_currency and not data.get("display_currency"):
        data["display_currency"] = identity.display_currency
    return data


def _request_matches_linked(identity, query, range_code: str) -> bool:
    metric = (query.get("metric") or PAIR_METRIC).strip().lower()
    benchmark = (query.get("benchmark") or "").strip()
    requested = normalize_linked_range(query.get("range") or query.get("linked_range"))
    if metric != PAIR_METRIC or benchmark or requested != range_code:
        return False
    return request_matches_identity(identity, _pair_query_for_identity(identity, query))


def _load_eligible_publication(user, query, range_code: str):
    if not saved_pair_runtime_allowed():
        return None
    identity = resolve_saved_pair_identity(user)
    if identity is None or not _request_matches_linked(identity, query, range_code):
        return None
    pair_set = DashboardValuationPairSet.objects.filter(user=user).first()
    if pair_set is None or pair_set.current_version < 1 or not pair_set.serving_enabled:
        return None
    if not _identity_matches_set(pair_set, identity):
        return None
    publication = DashboardValuationPairPublication.objects.filter(
        pair_set=pair_set, version=pair_set.current_version
    ).first()
    if not _publication_complete(publication):
        return None
    if publication.payload_format != identity.payload_format:
        return None
    if publication.valuation_date != identity.valuation_date:
        return None
    refreshed = resolve_saved_pair_identity(user)
    if refreshed != identity:
        return None
    if (
        identity.scope_kind == DashboardValuationPairSet.SCOPE_SINGLE
        and not Portfolio.objects.filter(
            user=user, pk=identity.portfolio_id, is_active=True
        ).exists()
    ):
        return None
    refresh = pair_refresh_state(user, publication)
    if refresh is None:
        return None
    return identity, pair_set, publication, refresh


def _unavailable() -> dict:
    return {"status": GROUP_STATUS_UNAVAILABLE}


def _saved_linked_payload(
    *,
    identity,
    publication,
    refresh,
    range_code: str,
    range_start,
    range_end,
    performance,
    metric_sheet,
) -> dict:
    return {
        "status": "saved",
        "freshness": refresh["freshness"],
        "refresh_status": refresh["refresh_status"],
        "next_check_ms": refresh["next_check_ms"],
        "covered_generation": refresh["covered_generation"],
        "version": publication.version,
        "payload_format": publication.payload_format,
        "valuation_date": publication.valuation_date.isoformat(),
        "range_start": range_start.isoformat()
        if hasattr(range_start, "isoformat")
        else str(range_start),
        "range_end": range_end.isoformat()
        if hasattr(range_end, "isoformat")
        else str(range_end),
        "metric": PAIR_METRIC,
        "range": range_code,
        "benchmark": None,
        "display_currency": identity.display_currency,
        "portfolio_scope": "all"
        if identity.scope_kind == DashboardValuationPairSet.SCOPE_ALL
        else None,
        "portfolio_id": identity.portfolio_id,
        "performance": performance,
        "metric_sheet": metric_sheet,
    }


def _metric_group(payload, *, freshness, version, range_code, display_currency):
    if not metric_sheet_payload_valid(payload, range_code):
        return _unavailable()
    return {
        "status": GROUP_STATUS_SAVED,
        "freshness": freshness,
        "version": version,
        "range": range_code,
        "benchmark": None,
        "display_currency": display_currency,
        "payload": payload,
    }


def lookup_saved_linked_range(user, query) -> dict | None:
    """Return a matching prepared linked range, or None. Never writes or builds."""
    range_code = normalize_linked_range(
        query.get("range") or query.get("linked_range") or PAIR_RANGE
    )
    if range_code is None:
        return None
    loaded = _load_eligible_publication(user, query, range_code)
    if loaded is None:
        return None
    identity, _pair_set, publication, refresh = loaded
    if range_code == PAIR_RANGE:
        from portfolios.saved_dashboard_groups import lookup_metric_sheet_group

        if (
            publication.range_start != identity.range_start
            or publication.range_end != identity.range_end
        ):
            return None
        metric = lookup_metric_sheet_group(
            user,
            publication,
            freshness=refresh["freshness"],
            display_currency=identity.display_currency,
        )
        payload = _saved_linked_payload(
            identity=identity,
            publication=publication,
            refresh=refresh,
            range_code=PAIR_RANGE,
            range_start=publication.range_start,
            range_end=publication.range_end,
            performance=publication.performance_payload,
            metric_sheet=metric,
        )
        if resolve_saved_pair_identity(user) != identity:
            return None
        return payload

    row = DashboardLinkedRangeResult.objects.filter(
        publication=publication, range_code=range_code
    ).first()
    if row is None or row.payload_format != identity.payload_format:
        return None
    if (
        row.valuation_date != publication.valuation_date
        or row.covered_generation != publication.covered_generation
        or row.covered_fingerprint != publication.covered_fingerprint
        or row.uncovered_digest != publication.uncovered_digest
    ):
        return None
    if not row.performance_coverage or not performance_payload_valid(row.performance_payload):
        return None
    try:
        current_perf = _run_in_savepoint(
            lambda: linked_performance_coverage_digest(user, range_code)
        )
    except Exception as exc:
        _log_omission(range_code, "lookup performance coverage failed", exc)
        return None
    if current_perf != row.performance_coverage:
        return None
    metric_sheet = _unavailable()
    if row.metric_sheet_coverage and metric_sheet_payload_valid(
        row.metric_sheet_payload, range_code
    ):
        try:
            current_metric = _run_in_savepoint(
                lambda: linked_metric_sheet_coverage_digest(user, range_code)
            )
        except Exception as exc:
            _log_omission(range_code, "lookup metric coverage failed", exc)
            current_metric = None
        if current_metric == row.metric_sheet_coverage:
            metric_sheet = _metric_group(
                row.metric_sheet_payload,
                freshness=refresh["freshness"],
                version=publication.version,
                range_code=range_code,
                display_currency=identity.display_currency,
            )
    if resolve_saved_pair_identity(user) != identity:
        return None
    return _saved_linked_payload(
        identity=identity,
        publication=publication,
        refresh=refresh,
        range_code=range_code,
        range_start=row.range_start,
        range_end=row.range_end,
        performance=row.performance_payload,
        metric_sheet=metric_sheet,
    )


def attach_linked_range(user, query, pair: dict) -> dict:
    """Attach the active linked range to a pair check. Pair success stays independent."""
    range_code = normalize_linked_range(query.get("linked_range") or PAIR_RANGE)
    if range_code is None or range_code == PAIR_RANGE:
        return pair
    linked_query = dict(query.items()) if hasattr(query, "items") else dict(query or {})
    linked_query["range"] = range_code
    linked = lookup_saved_linked_range(user, linked_query)
    pair["linked_range"] = linked if linked is not None else _unavailable()
    return pair


def _parent_inputs_match(user, publication) -> bool:
    try:
        inputs = _run_in_savepoint(lambda: capture_publication_inputs(user))
    except Exception as exc:
        _log_omission("parent", "parent input capture failed", exc)
        return False
    revision = DashboardSourceRevision.objects.filter(user=user).first()
    if revision is None:
        return False
    return (
        inputs["covered_generation"] == publication.covered_generation
        and inputs["covered_fingerprint"] == publication.covered_fingerprint
        and inputs["uncovered_digest"] == publication.uncovered_digest
        and revision.covered_generation == publication.covered_generation
        and (
            not revision.covered_fingerprint
            or revision.covered_fingerprint == publication.covered_fingerprint
        )
    )


def _bind_parent_publication(user, pair_set, publication, identity) -> bool:
    active = _reload_active_owner(user.id)
    if active is None:
        return False
    if pair_set is None or not pair_set.serving_enabled:
        return False
    if not _publication_complete(publication):
        return False
    if not _identity_matches_set(pair_set, identity):
        return False
    if publication.payload_format != identity.payload_format:
        return False
    if publication.valuation_date != identity.valuation_date:
        return False
    if (
        identity.scope_kind == DashboardValuationPairSet.SCOPE_SINGLE
        and not Portfolio.objects.filter(
            user=user, pk=identity.portfolio_id, is_active=True
        ).exists()
    ):
        return False
    current_scope = _scope_for_identity(user, identity)
    if (
        current_scope is None
        or membership_key(current_scope.portfolio_ids) != identity.membership_key
    ):
        return False
    return _parent_inputs_match(user, publication)


def _lock_linked_publish_rows(user, pair_set):
    locked_set = (
        DashboardValuationPairSet.objects.select_for_update()
        .filter(pk=pair_set.pk)
        .first()
    )
    if locked_set is None:
        return None, None, None
    revision = (
        DashboardSourceRevision.objects.select_for_update().filter(user=user).first()
    )
    work = (
        DashboardRefreshWork.objects.select_for_update()
        .filter(pair_set=locked_set)
        .first()
    )
    return locked_set, revision, work


def _build_one_range(*, user, scope, display_currency, range_code: str) -> dict | None:
    """Build Value History and optional Metric Sheet in isolated savepoints."""
    try:
        perf_before = _run_in_savepoint(
            lambda: linked_performance_coverage_digest(user, range_code)
        )
        performance = _run_in_savepoint(
            lambda: json_ready(
                build_value_performance_payload(
                    user=user,
                    scope=scope,
                    display_currency=display_currency,
                    range_code=range_code,
                )
            )
        )
    except Exception as exc:
        _log_omission(range_code, "history build failed", exc)
        return None
    if not performance_payload_valid(performance):
        _log_omission(range_code, "unsupported performance payload")
        return None

    metric_payload = None
    metric_coverage = ""
    try:
        metric_before = _run_in_savepoint(
            lambda: linked_metric_sheet_coverage_digest(user, range_code)
        )
        candidate = _run_in_savepoint(
            lambda: json_ready(
                build_metric_sheet_payload(
                    user=user,
                    scope=scope,
                    display_currency=display_currency,
                    range_code=range_code,
                    benchmark_symbol=None,
                )
            )
        )
        if metric_sheet_payload_valid(candidate, range_code):
            metric_after = _run_in_savepoint(
                lambda: linked_metric_sheet_coverage_digest(user, range_code)
            )
            if metric_after == metric_before:
                metric_payload = candidate
                metric_coverage = metric_before
            else:
                _log_omission(range_code, "metric coverage changed during build")
        else:
            _log_omission(range_code, "unsupported metric payload")
    except Exception as exc:
        _log_omission(range_code, "metric build failed", exc)

    try:
        perf_after = _run_in_savepoint(
            lambda: linked_performance_coverage_digest(user, range_code)
        )
        range_start, range_end = _run_in_savepoint(
            lambda: nominal_value_history_range(
                user=user,
                scope=scope,
                range_code=range_code,
                today=portfolio_dates.current_date(),
            )
        )
    except Exception as exc:
        _log_omission(range_code, "history verification failed", exc)
        return None
    if perf_after != perf_before:
        _log_omission(range_code, "performance coverage changed during build")
        return None
    return {
        "range_code": range_code,
        "range_start": range_start,
        "range_end": range_end,
        "performance_payload": performance,
        "metric_sheet_payload": metric_payload,
        "performance_coverage": perf_before,
        "metric_sheet_coverage": metric_coverage,
    }


def _build_bound_ranges(*, user, scope, identity, publication) -> tuple[list | None, str | None]:
    """Build ranges against the parent publication. None means refuse publish."""
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        if not _parent_inputs_match(user, publication):
            return None, "parent_mismatch"
        built = []
        for range_code in STORED_LINKED_RANGES:
            if not _parent_inputs_match(user, publication):
                return None, "parent_mismatch"
            row = _build_one_range(
                user=user,
                scope=scope,
                display_currency=identity.display_currency,
                range_code=range_code,
            )
            if not _parent_inputs_match(user, publication):
                return None, "parent_mismatch"
            if row is not None:
                built.append(row)
        if not _parent_inputs_match(user, publication):
            return None, "parent_mismatch"
        return built, None


def publish_linked_ranges(user, *, expected_version: int | None = None) -> dict:
    """Build and store non-default linked ranges after the default pair is readable."""
    require_saved_pair_runtime_before_write()
    active = _reload_active_owner(getattr(user, "id", None))
    if active is None:
        return {"published": 0, "reason": "owner_ineligible"}
    user = active
    identity = resolve_saved_pair_identity(user)
    if identity is None:
        return {"published": 0, "reason": "identity_missing"}
    pair_set = DashboardValuationPairSet.objects.filter(user=user).first()
    if pair_set is None or pair_set.current_version < 1:
        return {"published": 0, "reason": "pair_missing"}
    version = pair_set.current_version
    if expected_version is not None and version != expected_version:
        return {"published": 0, "reason": "superseded"}
    publication = DashboardValuationPairPublication.objects.filter(
        pair_set=pair_set, version=version
    ).first()
    if not _bind_parent_publication(user, pair_set, publication, identity):
        return {"published": 0, "reason": "parent_mismatch"}
    scope = _scope_for_identity(user, identity)
    if scope is None:
        return {"published": 0, "reason": "scope_ineligible"}

    built, build_reason = _build_bound_ranges(
        user=user,
        scope=scope,
        identity=identity,
        publication=publication,
    )
    if built is None:
        return {"published": 0, "reason": build_reason or "parent_mismatch"}

    refreshed = resolve_saved_pair_identity(user)
    if refreshed != identity:
        return {"published": 0, "reason": "identity_changed"}

    published = 0
    with transaction.atomic():
        locked, revision, _work = _lock_linked_publish_rows(user, pair_set)
        if locked is None or not locked.serving_enabled:
            return {"published": 0, "reason": "serving_disabled"}
        if locked.current_version != version:
            return {"published": 0, "reason": "superseded"}
        current_publication = DashboardValuationPairPublication.objects.filter(
            pair_set=locked, version=version
        ).first()
        if current_publication is None or current_publication.pk != publication.pk:
            return {"published": 0, "reason": "publication_changed"}
        active = _reload_active_owner(user.id)
        if active is None:
            return {"published": 0, "reason": "owner_ineligible"}
        final_identity = resolve_saved_pair_identity(active)
        if final_identity != identity:
            return {"published": 0, "reason": "identity_changed"}
        if not _bind_parent_publication(active, locked, current_publication, final_identity):
            return {"published": 0, "reason": "parent_mismatch"}
        if revision is None or revision.covered_generation != current_publication.covered_generation:
            return {"published": 0, "reason": "late_generation"}
        if (
            revision.covered_fingerprint
            and revision.covered_fingerprint != current_publication.covered_fingerprint
        ):
            return {"published": 0, "reason": "parent_mismatch"}
        for row in built:
            try:
                current_perf = _run_in_savepoint(
                    lambda range_code=row["range_code"]: linked_performance_coverage_digest(
                        active, range_code
                    )
                )
            except Exception as exc:
                _log_omission(row["range_code"], "publication coverage check failed", exc)
                continue
            if current_perf != row["performance_coverage"]:
                _log_omission(row["range_code"], "coverage changed after snapshot")
                continue
            metric_payload = row["metric_sheet_payload"]
            metric_coverage = row["metric_sheet_coverage"]
            if metric_coverage:
                try:
                    current_metric = _run_in_savepoint(
                        lambda range_code=row["range_code"]: linked_metric_sheet_coverage_digest(
                            active, range_code
                        )
                    )
                except Exception as exc:
                    _log_omission(row["range_code"], "metric publication coverage failed", exc)
                    metric_payload = None
                    metric_coverage = ""
                else:
                    if current_metric != metric_coverage:
                        _log_omission(row["range_code"], "metric coverage changed after snapshot")
                        metric_payload = None
                        metric_coverage = ""
            DashboardLinkedRangeResult.objects.update_or_create(
                publication=current_publication,
                range_code=row["range_code"],
                defaults={
                    "valuation_date": current_publication.valuation_date,
                    "range_start": row["range_start"],
                    "range_end": row["range_end"],
                    "payload_format": PAYLOAD_FORMAT,
                    "performance_payload": row["performance_payload"],
                    "metric_sheet_payload": metric_payload,
                    "performance_coverage": row["performance_coverage"],
                    "metric_sheet_coverage": metric_coverage,
                    "covered_generation": current_publication.covered_generation,
                    "covered_fingerprint": current_publication.covered_fingerprint,
                    "uncovered_digest": current_publication.uncovered_digest,
                    "owner_id": current_publication.owner_id,
                    "scope_kind": current_publication.scope_kind,
                    "portfolio_id": current_publication.portfolio_id,
                    "membership_key": current_publication.membership_key,
                    "display_currency": current_publication.display_currency,
                    "identity_proven": bool(current_publication.identity_proven),
                },
            )
            published += 1
        extra = DashboardLinkedRangeResult.objects.filter(
            publication__pair_set=locked
        ).exclude(publication__version__gte=locked.current_version - 1)
        extra.delete()
    return {
        "published": published,
        "version": version,
        "bound": MAX_LINKED_RANGES_PER_VERSION,
    }


def try_publish_linked_ranges(user, *, expected_version: int | None = None) -> dict:
    """Best-effort linked publication. Default pair success is preserved."""
    try:
        return publish_linked_ranges(user, expected_version=expected_version)
    except Exception as exc:
        logger.warning("saved dashboard linked ranges omitted after %s", type(exc).__name__)
        return {"published": 0, "reason": type(exc).__name__}
