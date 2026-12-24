"""Version-matched daily changed-date delivery for saved Dashboard charts.

Patches are computed from the authorized retained publication only. Replay
must equal the current calculator-backed payload. Unsafe or inefficient
cases return the existing full authorized replacement.
"""

from __future__ import annotations

import json
from datetime import date

from portfolios.models import (
    DashboardLinkedRangeResult,
    DashboardValuationPairPublication,
    DashboardValuationPairSet,
)
from portfolios.saved_dashboard_pair import (
    PAIR_RANGE,
    PAYLOAD_FORMAT,
    resolve_saved_pair_identity,
)

PATCH_KIND = "daily-dated"
DELIVERY_FULL = "full"
DELIVERY_PATCH = "patch"
DELIVERY_UNCHANGED = "unchanged"


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _iso_date(value) -> str | None:
    text = str(value or "")
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def performance_points(payload):
    if isinstance(payload, list):
        return payload, "list", None
    if (
        isinstance(payload, dict)
        and isinstance(payload.get("points"), list)
        and set(payload) <= {"points", "warnings"}
    ):
        envelope = {"warnings": payload.get("warnings")}
        return payload["points"], "points", envelope
    return None, None, None


def _ordered_points(points) -> list[dict] | None:
    if not isinstance(points, list):
        return None
    ordered = []
    previous = None
    seen = set()
    for point in points:
        if not isinstance(point, dict):
            return None
        day = _iso_date(point.get("date"))
        if day is None or day in seen:
            return None
        if previous is not None and day <= previous:
            return None
        if "value" not in point or "metric" not in point:
            return None
        seen.add(day)
        previous = day
        ordered.append(point)
    return ordered


def _point_unavailable(point: dict) -> bool:
    return point.get("value") is None


def build_daily_patch(base_payload, current_payload, *, base_version: int, version: int, range_code: str):
    """Return a daily patch, or None when a full replacement is required."""
    base_points, base_shape, base_envelope = performance_points(base_payload)
    current_points, current_shape, current_envelope = performance_points(current_payload)
    if base_shape is None or current_shape is None or base_shape != current_shape:
        return None
    base_ordered = _ordered_points(base_points)
    current_ordered = _ordered_points(current_points)
    if base_ordered is None or current_ordered is None:
        return None

    base_by_date = {point["date"]: point for point in base_ordered}
    operations = []
    for point in current_ordered:
        previous = base_by_date.pop(point["date"], None)
        if previous is not None and _canonical(previous) == _canonical(point):
            continue
        operation = "unavailable" if _point_unavailable(point) else "replace"
        operations.append({"op": operation, "date": point["date"], "point": point})
    for removed in sorted(base_by_date):
        operations.append({"op": "remove", "date": removed})

    patch = {
        "kind": PATCH_KIND,
        "base_version": base_version,
        "version": version,
        "range": range_code,
        "payload_format": PAYLOAD_FORMAT,
        "shape": current_shape,
        "dates": [point["date"] for point in current_ordered],
        "operations": operations,
    }
    if current_shape == "points":
        patch["envelope"] = current_envelope
        if base_envelope != current_envelope:
            patch["envelope_changed"] = True
    replayed = apply_daily_patch(base_payload, patch)
    if replayed != current_payload:
        return None
    patch["efficient"] = patch_is_efficient(patch, current_payload)
    return patch


def apply_daily_patch(base_payload, patch):
    """Replay a daily patch onto an exact base payload. Returns None if unsafe."""
    if not isinstance(patch, dict) or patch.get("kind") != PATCH_KIND:
        return None
    if patch.get("payload_format") != PAYLOAD_FORMAT:
        return None
    points, shape, _envelope = performance_points(base_payload)
    ordered = _ordered_points(points)
    if ordered is None or shape != patch.get("shape"):
        return None
    dates = patch.get("dates")
    operations = patch.get("operations")
    if not isinstance(dates, list) or not isinstance(operations, list):
        return None
    if _ordered_points([{"date": day, "value": 0, "metric": "value"} for day in dates]) is None:
        return None

    by_date = {point["date"]: point for point in ordered}
    applied_dates = set()
    for operation in operations:
        if not isinstance(operation, dict):
            return None
        day = _iso_date(operation.get("date"))
        kind = operation.get("op")
        if day is None or kind not in {"replace", "remove", "unavailable"}:
            return None
        if day in applied_dates and kind == "remove":
            return None
        if kind == "remove":
            if day not in by_date:
                return None
            applied_dates.add(day)
            del by_date[day]
            continue
        point = operation.get("point")
        if not isinstance(point, dict) or _iso_date(point.get("date")) != day:
            return None
        if "metric" not in point or "value" not in point:
            return None
        if day in applied_dates:
            return None
        applied_dates.add(day)
        if kind == "unavailable" and not _point_unavailable(point):
            return None
        if kind == "replace" and _point_unavailable(point):
            return None
        by_date[day] = point
    if set(by_date) != set(dates):
        return None
    rebuilt = [by_date[day] for day in dates]
    if shape == "list":
        return rebuilt
    envelope = patch.get("envelope")
    if not isinstance(envelope, dict) or "warnings" not in envelope:
        return None
    return {"points": rebuilt, "warnings": envelope.get("warnings")}


def patch_is_efficient(patch, current_payload) -> bool:
    return len(_canonical(patch)) < len(_canonical(current_payload))


def _truthy(value) -> bool:
    if value is True:
        return True
    return str(value or "").strip().lower() in {"1", "true", "yes"}


def _held_int(value):
    try:
        if value in (None, ""):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _retained_publication(user, held_version: int):
    pair_set = DashboardValuationPairSet.objects.filter(user=user).first()
    if pair_set is None or held_version < 1:
        return None
    current = pair_set.current_version
    if held_version not in {current, current - 1}:
        return None
    return DashboardValuationPairPublication.objects.filter(
        pair_set=pair_set, version=held_version
    ).first()


def _identity_matches_pair(record, user, identity, pair: dict) -> bool:
    if record is None or identity is None or not getattr(record, "identity_proven", False):
        return False
    if record.owner_id != user.id or record.owner_id != identity.user_id:
        return False
    if record.scope_kind != identity.scope_kind:
        return False
    if record.portfolio_id != identity.portfolio_id:
        return False
    if record.membership_key != identity.membership_key:
        return False
    if record.display_currency != identity.display_currency:
        return False
    if str(pair.get("display_currency") or "").upper() != identity.display_currency:
        return False
    if identity.scope_kind == "all_active":
        return pair.get("portfolio_scope") == "all" and pair.get("portfolio_id") is None
    return pair.get("portfolio_id") == identity.portfolio_id and not pair.get("portfolio_scope")


def _compatible_publication(publication, pair: dict, user, identity) -> bool:
    if publication is None:
        return False
    if not _identity_matches_pair(publication, user, identity, pair):
        return False
    if publication.payload_format != pair.get("payload_format"):
        return False
    if publication.valuation_date.isoformat() != str(pair.get("valuation_date")):
        return False
    if publication.range_start.isoformat() != str(pair.get("range_start")):
        return False
    if publication.range_end.isoformat() != str(pair.get("range_end")):
        return False
    return publication.summary_payload is not None and publication.performance_payload is not None


def _full(target: dict, reason: str) -> dict:
    target["delivery"] = DELIVERY_FULL
    target["fallback_reason"] = reason
    target.pop("performance_patch", None)
    return target


def _patch_performance(target: dict, patch: dict) -> dict:
    target["delivery"] = DELIVERY_PATCH
    target["performance_patch"] = patch
    target.pop("performance", None)
    target.pop("fallback_reason", None)
    return target


def _deliver_series(target: dict, *, base_payload, current_payload, base_version: int, range_code: str, reason_prefix: str):
    current_version = target.get("version")
    if base_payload is None or current_payload is None:
        return _full(target, f"{reason_prefix}missing_retained")
    if base_version == current_version and base_payload == current_payload:
        target["delivery"] = DELIVERY_UNCHANGED
        target.pop("performance_patch", None)
        return target
    patch = build_daily_patch(
        base_payload,
        current_payload,
        base_version=base_version,
        version=current_version,
        range_code=range_code,
    )
    if patch is None:
        return _full(target, f"{reason_prefix}unsafe")
    if not patch.get("efficient"):
        return _full(target, f"{reason_prefix}inefficient")
    patch = dict(patch)
    patch.pop("efficient", None)
    return _patch_performance(target, patch)


def attach_chart_delivery(user, query, pair: dict) -> dict:
    """Add optional patch delivery to an authorized pair check. Never writes."""
    if not isinstance(pair, dict) or pair.get("status") != "saved":
        return pair
    if not _truthy(query.get("accept_patch")):
        return pair

    held_version = _held_int(query.get("held_version"))
    held_format = _held_int(query.get("held_payload_format"))
    held_range = str(query.get("held_range") or PAIR_RANGE).strip().upper()
    active_range = str(query.get("linked_range") or PAIR_RANGE).strip().upper()
    pair["held_range"] = held_range
    pair["held_payload_format"] = held_format

    if held_version is None:
        return _full(pair, "base_missing")
    if held_format != pair.get("payload_format"):
        return _full(pair, "wrong_format")
    if held_range != active_range:
        return _full(pair, "wrong_range")

    identity = resolve_saved_pair_identity(user)
    publication = _retained_publication(user, held_version)
    if publication is not None and not publication.identity_proven:
        return _full(pair, "unproven_identity")
    if not _compatible_publication(publication, pair, user, identity):
        if publication is not None and publication.identity_proven:
            return _full(pair, "wrong_identity")
        if held_version == pair.get("version"):
            return _full(pair, "base_ineligible")
        return _full(pair, "missing_retained")

    pair_set = DashboardValuationPairSet.objects.filter(user=user).first()
    if pair_set is None or pair_set.current_version != pair.get("version"):
        return _full(pair, "version_changed")

    current_version = pair.get("version")
    if held_version == current_version:
        pair["delivery"] = DELIVERY_UNCHANGED
        linked = pair.get("linked_range")
        if isinstance(linked, dict) and linked.get("status") == "saved":
            linked["delivery"] = DELIVERY_UNCHANGED
        return pair

    current_performance = pair.get("performance")
    pair = _deliver_series(
        pair,
        base_payload=publication.performance_payload,
        current_payload=current_performance,
        base_version=held_version,
        range_code=PAIR_RANGE,
        reason_prefix="",
    )

    linked = pair.get("linked_range")
    if not isinstance(linked, dict) or linked.get("status") != "saved":
        return pair
    if active_range == PAIR_RANGE:
        return pair
    base_row = DashboardLinkedRangeResult.objects.filter(
        publication=publication, range_code=active_range
    ).first()
    if (
        base_row is None
        or not _identity_matches_pair(base_row, user, identity, pair)
        or base_row.payload_format != linked.get("payload_format")
        or base_row.valuation_date.isoformat() != str(linked.get("valuation_date"))
        or base_row.range_start.isoformat() != str(linked.get("range_start"))
        or base_row.range_end.isoformat() != str(linked.get("range_end"))
    ):
        return_linked = dict(linked)
        pair["linked_range"] = _full(return_linked, "missing_retained_range")
        return pair
    linked_copy = dict(linked)
    pair["linked_range"] = _deliver_series(
        linked_copy,
        base_payload=base_row.performance_payload,
        current_payload=linked.get("performance"),
        base_version=held_version,
        range_code=active_range,
        reason_prefix="linked_",
    )
    return pair
