"""Saved Dashboard Summary + default 1Y Value History pair (#167).

Publication and paired reads are opt-in and limited to disposable SQLite.
A stored pair is labeled saved; it is not established current because writer
coverage and revision tracking are not implemented in this slice.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import date

from django.conf import settings
from django.db import connection, transaction
from rest_framework.renderers import JSONRenderer

from portfolios import dates as portfolio_dates
from portfolios.holdings_service import validate_display_currency
from portfolios.models import (
    DashboardValuationPairPublication,
    DashboardValuationPairSet,
    Portfolio,
)
from portfolios.report_payloads import (
    build_summary_payload,
    build_value_performance_payload,
    nominal_value_history_range,
)
from portfolios.scope import ResolvedPortfolioScope
from settings_app.models import AppSettings
from settings_app.services import resolve_dashboard_default

PAYLOAD_FORMAT = 1
PAIR_METRIC = "value"
PAIR_RANGE = "1Y"
FRESHNESS_SAVED = "saved_not_established_current"
RETAINED_VERSIONS = 2
_DJANGO_MEMORY_URI = re.compile(
    r"^file:memorydb_[A-Za-z0-9_]+(?:_[A-Za-z0-9]+)?\?mode=memory&cache=shared$"
)


class SavedDashboardPairError(Exception):
    """Build or publication refused."""


@dataclass(frozen=True)
class PairIdentity:
    user_id: int
    scope_kind: str
    portfolio_id: int | None
    membership_key: str
    display_currency: str
    metric: str
    range_code: str
    benchmark: str
    valuation_date: date
    range_start: date
    range_end: date
    payload_format: int


def json_ready(payload):
    return json.loads(JSONRenderer().render(payload))


def synthetic_sqlite_test_env() -> bool:
    return str(os.environ.get("DJANGO_TEST_USE_SQLITE", "")).strip() == "1"


def disposable_sqlite_name(name: str) -> bool:
    if name == ":memory:":
        return True
    return bool(_DJANGO_MEMORY_URI.fullmatch(name))


def _configured_sqlite_names() -> set[str]:
    names = {str(settings.DATABASES["default"]["NAME"])}
    conn_name = connection.settings_dict.get("NAME")
    if conn_name not in (None, ""):
        names.add(str(conn_name))
    return names


def disposable_sqlite_runtime() -> bool:
    engine = settings.DATABASES["default"]["ENGINE"]
    if engine != "django.db.backends.sqlite3":
        return False
    if not synthetic_sqlite_test_env():
        return False
    return all(disposable_sqlite_name(name) for name in _configured_sqlite_names())


def saved_pair_feature_enabled() -> bool:
    return bool(getattr(settings, "SAVED_DASHBOARD_PAIR_ENABLED", False))


def saved_pair_runtime_allowed() -> bool:
    return saved_pair_feature_enabled() and disposable_sqlite_runtime()


def require_disposable_sqlite_before_write() -> None:
    engine = connection.settings_dict.get("ENGINE") or settings.DATABASES["default"]["ENGINE"]
    name = str(connection.settings_dict.get("NAME") or settings.DATABASES["default"]["NAME"])
    if engine != "django.db.backends.sqlite3":
        raise SavedDashboardPairError(
            f"refusing non-sqlite engine before writes: {engine}"
        )
    if not synthetic_sqlite_test_env():
        raise SavedDashboardPairError(
            "refusing writes without DJANGO_TEST_USE_SQLITE=1"
        )
    names = {name, *(_configured_sqlite_names())}
    rejected = [item for item in sorted(names) if not disposable_sqlite_name(item)]
    if rejected:
        raise SavedDashboardPairError(
            f"refusing non-disposable sqlite name before writes: {rejected[0]}"
        )
    if not saved_pair_feature_enabled():
        raise SavedDashboardPairError("saved Dashboard pair flag is off")


def membership_key(portfolio_ids: list[int]) -> str:
    return ",".join(str(pid) for pid in sorted(portfolio_ids))


def _owner_settings(user) -> AppSettings | None:
    return AppSettings.objects.filter(user=user).first()


def resolve_scope_readonly(user, identity_scope: str, portfolio_id: int | None) -> ResolvedPortfolioScope | None:
    """Resolve membership without creating a default Portfolio."""
    if identity_scope == DashboardValuationPairSet.SCOPE_SINGLE:
        if portfolio_id is None:
            return None
        owned = Portfolio.objects.filter(
            user=user, pk=portfolio_id, is_active=True
        ).first()
        if owned is None:
            return None
        return ResolvedPortfolioScope(kind="single", portfolio_ids=[owned.id])
    ids = list(
        Portfolio.objects.filter(user=user, is_active=True)
        .order_by("id")
        .values_list("id", flat=True)
    )
    return ResolvedPortfolioScope(kind="all_active", portfolio_ids=ids)


def resolve_saved_pair_identity(user) -> PairIdentity | None:
    """Re-resolve the signed-in saved default without creating settings rows."""
    owner_settings = _owner_settings(user)
    if owner_settings is None:
        return None
    display_currency = validate_display_currency(owner_settings.display_currency)
    scope_name, portfolio_id = resolve_dashboard_default(owner_settings)
    if scope_name == "portfolio" and portfolio_id is not None:
        scope = resolve_scope_readonly(
            user, DashboardValuationPairSet.SCOPE_SINGLE, portfolio_id
        )
        if scope is None:
            return None
        scope_kind = DashboardValuationPairSet.SCOPE_SINGLE
        stored_portfolio_id = portfolio_id
    else:
        scope = resolve_scope_readonly(user, DashboardValuationPairSet.SCOPE_ALL, None)
        scope_kind = DashboardValuationPairSet.SCOPE_ALL
        stored_portfolio_id = None
    valuation_date = portfolio_dates.current_date()
    range_start, range_end = nominal_value_history_range(
        user=user,
        scope=scope,
        range_code=PAIR_RANGE,
        today=valuation_date,
    )
    return PairIdentity(
        user_id=user.id,
        scope_kind=scope_kind,
        portfolio_id=stored_portfolio_id,
        membership_key=membership_key(scope.portfolio_ids),
        display_currency=display_currency,
        metric=PAIR_METRIC,
        range_code=PAIR_RANGE,
        benchmark="",
        valuation_date=valuation_date,
        range_start=range_start,
        range_end=range_end,
        payload_format=PAYLOAD_FORMAT,
    )


def _scope_for_identity(user, identity: PairIdentity):
    return resolve_scope_readonly(user, identity.scope_kind, identity.portfolio_id)


def _identity_matches_set(pair_set: DashboardValuationPairSet, identity: PairIdentity) -> bool:
    return (
        pair_set.user_id == identity.user_id
        and pair_set.scope_kind == identity.scope_kind
        and pair_set.portfolio_id == identity.portfolio_id
        and pair_set.membership_key == identity.membership_key
        and pair_set.display_currency == identity.display_currency
        and pair_set.metric == identity.metric
        and pair_set.range_code == identity.range_code
        and pair_set.benchmark == identity.benchmark
        and pair_set.payload_format == identity.payload_format
    )


def _publication_complete(publication: DashboardValuationPairPublication | None) -> bool:
    if publication is None:
        return False
    return publication.summary_payload is not None and publication.performance_payload is not None


def request_matches_identity(identity: PairIdentity, query) -> bool:
    metric = (query.get("metric") or PAIR_METRIC).strip().lower()
    range_code = (query.get("range") or PAIR_RANGE).strip().upper()
    benchmark = (query.get("benchmark") or "").strip()
    if metric != PAIR_METRIC or range_code != PAIR_RANGE or benchmark:
        return False
    currency = query.get("display_currency")
    if currency is None or str(currency).strip().upper() != identity.display_currency:
        return False
    portfolio_id_raw = query.get("portfolio_id")
    scope_raw = query.get("portfolio_scope")
    if portfolio_id_raw not in (None, "") and scope_raw not in (None, ""):
        return False
    if identity.scope_kind == DashboardValuationPairSet.SCOPE_ALL:
        if portfolio_id_raw not in (None, ""):
            return False
        return str(scope_raw or "").strip().lower() == "all"
    if scope_raw not in (None, ""):
        return False
    try:
        requested_id = int(portfolio_id_raw)
    except (TypeError, ValueError):
        return False
    return requested_id == identity.portfolio_id


def request_matches_saved_default(user, query) -> bool:
    identity = resolve_saved_pair_identity(user)
    if identity is None:
        return False
    return request_matches_identity(identity, query)


def lookup_saved_pair(user, query) -> dict | None:
    """Return an eligible saved pair, or None. Never writes or builds."""
    if not saved_pair_runtime_allowed():
        return None
    identity = resolve_saved_pair_identity(user)
    if identity is None or not request_matches_identity(identity, query):
        return None
    pair_set = DashboardValuationPairSet.objects.filter(user=user).first()
    if pair_set is None or pair_set.current_version < 1:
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
    if (
        publication.valuation_date != identity.valuation_date
        or publication.range_start != identity.range_start
        or publication.range_end != identity.range_end
    ):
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
    return {
        "status": "saved",
        "freshness": FRESHNESS_SAVED,
        "version": publication.version,
        "payload_format": publication.payload_format,
        "valuation_date": publication.valuation_date.isoformat(),
        "range_start": publication.range_start.isoformat(),
        "range_end": publication.range_end.isoformat(),
        "metric": PAIR_METRIC,
        "range": PAIR_RANGE,
        "benchmark": None,
        "display_currency": identity.display_currency,
        "portfolio_scope": "all" if identity.scope_kind == DashboardValuationPairSet.SCOPE_ALL else None,
        "portfolio_id": identity.portfolio_id,
        "summary": publication.summary_payload,
        "performance": publication.performance_payload,
    }


def publish_saved_dashboard_pair(user) -> dict:
    """Build and publish both named results inside one disposable snapshot.

    Failure rolls back a first-build placeholder and leaves any previous
    complete pair intact. A newer version is never overwritten.
    """
    require_disposable_sqlite_before_write()
    with transaction.atomic():
        identity = resolve_saved_pair_identity(user)
        if identity is None:
            raise SavedDashboardPairError("owner settings are required before publication")
        scope = _scope_for_identity(user, identity)
        if scope is None:
            raise SavedDashboardPairError("saved default scope is no longer eligible")

        existing = (
            DashboardValuationPairSet.objects.select_for_update()
            .filter(user=user)
            .first()
        )
        start_version = existing.current_version if existing is not None else 0

        summary_payload = json_ready(
            build_summary_payload(
                user=user,
                scope=scope,
                display_currency=identity.display_currency,
                include_timeseries=False,
            )
        )
        performance_payload = json_ready(
            build_value_performance_payload(
                user=user,
                scope=scope,
                display_currency=identity.display_currency,
                range_code=PAIR_RANGE,
            )
        )

        refreshed = resolve_saved_pair_identity(user)
        if refreshed != identity:
            raise SavedDashboardPairError("identity changed during build; publication refused")
        current_scope = _scope_for_identity(user, identity)
        if (
            current_scope is None
            or membership_key(current_scope.portfolio_ids) != identity.membership_key
        ):
            raise SavedDashboardPairError("membership or access changed during build")
        if identity.payload_format != PAYLOAD_FORMAT:
            raise SavedDashboardPairError("unsupported payload format")

        if existing is None:
            locked = DashboardValuationPairSet.objects.create(
                user=user,
                scope_kind=identity.scope_kind,
                portfolio_id=identity.portfolio_id,
                membership_key=identity.membership_key,
                display_currency=identity.display_currency,
                metric=identity.metric,
                range_code=identity.range_code,
                benchmark=identity.benchmark,
                payload_format=identity.payload_format,
                current_version=0,
            )
        else:
            locked = DashboardValuationPairSet.objects.select_for_update().get(pk=existing.pk)
            if locked.current_version != start_version:
                raise SavedDashboardPairError("newer publication already exists")

        final_identity = resolve_saved_pair_identity(user)
        if final_identity != identity:
            raise SavedDashboardPairError("identity changed before publication")
        next_version = start_version + 1
        DashboardValuationPairPublication.objects.create(
            pair_set=locked,
            version=next_version,
            valuation_date=identity.valuation_date,
            range_start=identity.range_start,
            range_end=identity.range_end,
            payload_format=PAYLOAD_FORMAT,
            summary_payload=summary_payload,
            performance_payload=performance_payload,
        )
        locked.scope_kind = identity.scope_kind
        locked.portfolio_id = identity.portfolio_id
        locked.membership_key = identity.membership_key
        locked.display_currency = identity.display_currency
        locked.metric = identity.metric
        locked.range_code = identity.range_code
        locked.benchmark = identity.benchmark
        locked.payload_format = identity.payload_format
        locked.current_version = next_version
        locked.save(
            update_fields=[
                "scope_kind",
                "portfolio_id",
                "membership_key",
                "display_currency",
                "metric",
                "range_code",
                "benchmark",
                "payload_format",
                "current_version",
                "updated_at",
            ]
        )
        obsolete = locked.publications.filter(version__lte=next_version - RETAINED_VERSIONS)
        obsolete.delete()
    return {
        "version": next_version,
        "valuation_date": identity.valuation_date.isoformat(),
        "membership_key": identity.membership_key,
    }
