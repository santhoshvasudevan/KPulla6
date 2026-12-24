"""Bounded resumable derive-only saved Dashboard bootstrap (#170).

Detached from normal GETs. Never writes source ledgers. Reuses the existing
publication and refresh kernel. Concurrency, retention, and fan-out stay capped.

Lock order: bootstrap cursor, then each owner's pair set, owner revision, and
refresh work. The cursor row stays locked for the bounded batch so a second
session waits instead of deriving the same owners or rewriting an older cursor.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db import transaction

from portfolios.models import DashboardBootstrapCursor, DashboardValuationPairSet
from portfolios.saved_dashboard_pair import (
    SavedDashboardPairError,
    publish_saved_dashboard_pair,
    require_saved_pair_runtime_before_write,
    resolve_saved_pair_identity,
    saved_pair_runtime_allowed,
)

CURSOR_NAME = "saved_default"
MAX_OWNERS = 8
MAX_CONCURRENCY = 1
MAX_FANOUT = 8
RETAINED_VERSIONS = 2


def _ensure_cursor() -> DashboardBootstrapCursor:
    cursor, _created = DashboardBootstrapCursor.objects.get_or_create(name=CURSOR_NAME)
    return cursor


def rollback_saved_dashboard_reads() -> dict:
    """Disable saved reads. Source ledgers stay untouched. Derived rows remain."""
    require_saved_pair_runtime_before_write()
    updated = DashboardValuationPairSet.objects.filter(serving_enabled=True).update(
        serving_enabled=False
    )
    return {"serving_enabled": False, "disabled_sets": updated}


def _resume_after(cursor: DashboardBootstrapCursor, after_user_id: int | None) -> int:
    """Resume from the stored cursor. An older explicit restart cannot rewind it."""
    stored = int(cursor.last_user_id or 0)
    if after_user_id is None:
        return stored
    requested = int(after_user_id)
    if stored == 0:
        return requested
    return stored


def bootstrap_saved_dashboard(
    *,
    max_owners: int = 1,
    after_user_id: int | None = None,
) -> dict:
    """Derive saved defaults for a bounded owner batch. GET paths never call this."""
    require_saved_pair_runtime_before_write()
    if not saved_pair_runtime_allowed():
        raise SavedDashboardPairError("saved dashboard runtime is not allowed")
    bound = max(1, min(int(max_owners), MAX_OWNERS, MAX_FANOUT))
    with transaction.atomic():
        _ensure_cursor()
        cursor = (
            DashboardBootstrapCursor.objects.select_for_update()
            .filter(name=CURSOR_NAME)
            .get()
        )
        start_after = _resume_after(cursor, after_user_id)
        User = get_user_model()
        owners = list(
            User.objects.filter(is_active=True, pk__gt=start_after)
            .order_by("id")
            .values_list("id", flat=True)[:bound]
        )
        processed = 0
        published = 0
        failed = 0
        last_user_id = start_after
        last_error = ""
        for user_id in owners:
            user = User.objects.filter(pk=user_id, is_active=True).first()
            if user is None:
                last_user_id = user_id
                processed += 1
                continue
            if resolve_saved_pair_identity(user) is None:
                last_user_id = user_id
                processed += 1
                continue
            try:
                publish_saved_dashboard_pair(user)
                published += 1
                last_user_id = user_id
                processed += 1
            except SavedDashboardPairError as exc:
                failed += 1
                last_error = str(exc)[:2000]
                break
            except Exception as exc:
                failed += 1
                last_error = type(exc).__name__
                break
        cursor.last_user_id = last_user_id
        cursor.processed = cursor.processed + processed
        cursor.last_status = "failed" if failed else ("idle" if not owners else "progress")
        cursor.last_error = last_error
        cursor.save(
            update_fields=[
                "last_user_id",
                "processed",
                "last_status",
                "last_error",
                "updated_at",
            ]
        )
    remaining = User.objects.filter(is_active=True, pk__gt=last_user_id).exists()
    status = "failed" if failed else ("idle" if not owners else "progress")
    return {
        "processed": processed,
        "published": published,
        "failed": failed,
        "last_user_id": last_user_id,
        "max_owners": bound,
        "max_concurrency": MAX_CONCURRENCY,
        "max_fanout": MAX_FANOUT,
        "retained_versions": RETAINED_VERSIONS,
        "remaining": remaining,
        "status": status,
        "error": last_error,
    }
