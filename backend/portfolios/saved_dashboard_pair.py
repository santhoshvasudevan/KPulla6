"""Saved Dashboard Summary + default 1Y Value History pair (#167/#168).

Publication and paired reads are opt-in. Disposable SQLite remains the default
synthetic runtime. Disposable PostgreSQL is allowed only after a pinned
loopback Docker harness proof. Matching synthetic fingerprints may be labeled
current. Older saved, updating, and failed results stay distinct, and
unavailable inputs fall back independently.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import date
from pathlib import Path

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
_DISPOSABLE_PG_NAME = re.compile(r"^kpulla6_168(?:_[A-Za-z0-9_]+)?$")
_FORBIDDEN_PG_PORTS = {5432, 5433}
_DOCKER_INSPECT_CACHE: dict[str, dict] = {}
_LIBPQ_REDIRECT_ENV = ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGSYSCONFDIR")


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


def publication_identity_fields(owner, identity: PairIdentity) -> dict:
    """Immutable identity stamped onto a publication or linked-range row."""
    return {
        "owner_id": owner.id,
        "scope_kind": identity.scope_kind,
        "portfolio_id": identity.portfolio_id,
        "membership_key": identity.membership_key,
        "display_currency": identity.display_currency,
        "identity_proven": True,
    }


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


def _pg_settings() -> dict:
    return connection.settings_dict or settings.DATABASES["default"]


def _harness_payload() -> dict | None:
    path = str(os.environ.get("KPULLA6_SAVED_PAIR_PG_HARNESS_FILE", "")).strip()
    token = str(os.environ.get("KPULLA6_SAVED_PAIR_PG_TOKEN", "")).strip()
    if not path or not token:
        return None
    harness_path = Path(path)
    if not harness_path.is_file():
        return None
    try:
        payload = json.loads(harness_path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    if payload.get("token") != token:
        return None
    return payload


def _payload_types_valid(payload: dict) -> bool:
    string_fields = ("token", "container_id", "container_name", "host", "database", "user")
    if not all(isinstance(payload.get(field), str) and payload.get(field) for field in string_fields):
        return False
    if type(payload.get("port")) is not int:
        return False
    if payload.get("tmpfs") is not True:
        return False
    if payload.get("persistent_mounts") is not False:
        return False
    binds = payload.get("binds")
    return isinstance(binds, list) and binds == []


def _remote_docker_context() -> bool:
    docker_host = str(os.environ.get("DOCKER_HOST") or "").strip().lower()
    return docker_host.startswith(("tcp://", "ssh://", "http://", "https://"))


def _libpq_redirect_present(cfg: dict) -> bool:
    if any(str(os.environ.get(key) or "").strip() for key in _LIBPQ_REDIRECT_ENV):
        return True
    pghost = str(os.environ.get("PGHOST") or "").strip()
    if pghost and pghost != "127.0.0.1":
        return True
    options = cfg.get("OPTIONS") or {}
    if not isinstance(options, dict):
        return True
    return any(options.get(key) for key in ("host", "hostaddr", "service"))


def _docker_inspect(container_id: str) -> dict | None:
    cached = _DOCKER_INSPECT_CACHE.get(container_id)
    if cached is not None:
        return cached
    if _remote_docker_context():
        return None
    try:
        raw = subprocess.check_output(
            ["docker", "inspect", container_id],
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        rows = json.loads(raw.decode())
    except json.JSONDecodeError:
        return None
    if not rows:
        return None
    _DOCKER_INSPECT_CACHE[container_id] = rows[0]
    return rows[0]


def disposable_postgres_runtime() -> bool:
    """True only for a proven loopback tmpfs harness, never a hosted server."""
    cfg = _pg_settings()
    engine = cfg.get("ENGINE") or settings.DATABASES["default"]["ENGINE"]
    if engine != "django.db.backends.postgresql":
        return False
    host = str(cfg.get("HOST") or "")
    if host != "127.0.0.1":
        return False
    try:
        port = int(cfg.get("PORT") or 0)
    except (TypeError, ValueError):
        return False
    if port in _FORBIDDEN_PG_PORTS or port <= 0:
        return False
    name = str(cfg.get("NAME") or "")
    user = str(cfg.get("USER") or "")
    logical_name = name[5:] if name.startswith("test_") else name
    if not _DISPOSABLE_PG_NAME.fullmatch(logical_name) or not _DISPOSABLE_PG_NAME.fullmatch(user):
        return False
    if _libpq_redirect_present(cfg) or _remote_docker_context():
        return False
    payload = _harness_payload()
    if payload is None or not _payload_types_valid(payload):
        return False
    if (
        payload.get("host") != "127.0.0.1"
        or payload.get("port") != port
        or payload.get("database") != logical_name
        or payload.get("user") != user
        or not str(payload.get("container_name") or "").startswith("kpulla6_168_")
    ):
        return False
    inspected = _docker_inspect(str(payload["container_id"]))
    if inspected is None:
        return False
    container_name = str(inspected.get("Name") or "").lstrip("/")
    if container_name != payload.get("container_name"):
        return False
    if not container_name.startswith("kpulla6_168_"):
        return False
    host_config = inspected.get("HostConfig") or {}
    tmpfs = host_config.get("Tmpfs") or {}
    if "/var/lib/postgresql/data" not in tmpfs:
        return False
    if host_config.get("Binds"):
        return False
    mounts = inspected.get("Mounts") or []
    if any(mount.get("Type") in {"bind", "volume"} for mount in mounts):
        return False
    data_mounts = [
        mount
        for mount in mounts
        if mount.get("Destination") == "/var/lib/postgresql/data"
    ]
    if data_mounts and any(mount.get("Type") != "tmpfs" for mount in data_mounts):
        return False
    ports = ((inspected.get("NetworkSettings") or {}).get("Ports") or {}).get("5432/tcp") or []
    if not any(
        binding.get("HostIp") == "127.0.0.1" and str(binding.get("HostPort")) == str(port)
        for binding in ports
    ):
        return False
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user")
            current_db, current_user = cursor.fetchone()
    except Exception:
        return False
    current_logical = current_db[5:] if str(current_db).startswith("test_") else current_db
    if current_logical != logical_name or current_user != user:
        return False
    return True


def saved_pair_runtime_allowed() -> bool:
    if not saved_pair_feature_enabled():
        return False
    return disposable_sqlite_runtime() or disposable_postgres_runtime()


def require_saved_pair_runtime_before_write() -> None:
    if not saved_pair_feature_enabled():
        raise SavedDashboardPairError("saved Dashboard pair flag is off")
    if disposable_sqlite_runtime():
        return
    if disposable_postgres_runtime():
        return
    engine = connection.settings_dict.get("ENGINE") or settings.DATABASES["default"]["ENGINE"]
    raise SavedDashboardPairError(
        f"refusing non-disposable saved-pair runtime before writes: {engine}"
    )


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
    require_saved_pair_runtime_before_write()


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
    if not pair_set.serving_enabled:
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
    from portfolios.saved_dashboard_refresh import pair_refresh_lookup

    refresh, shared_uncovered = pair_refresh_lookup(
        user, publication, defer_unused_work_read=True
    )
    if refresh is None:
        return None
    pair = {
        "status": "saved",
        "freshness": refresh["freshness"],
        "refresh_status": refresh["refresh_status"],
        "next_check_ms": refresh["next_check_ms"],
        "covered_generation": refresh["covered_generation"],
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
    from portfolios.saved_dashboard_groups import attach_saved_groups

    pair = attach_saved_groups(
        user, publication, pair, uncovered=shared_uncovered
    )
    if resolve_saved_pair_identity(user) != identity:
        return None
    from portfolios.saved_dashboard_refresh import shared_uncovered_still_matches

    if not shared_uncovered_still_matches(user, shared_uncovered):
        return None
    return pair


def publish_saved_dashboard_pair(user) -> dict:
    """Build and publish both named results inside one disposable snapshot.

    Failure rolls back a first-build placeholder and leaves any previous
    complete pair intact. A newer version is never overwritten.
    """
    require_saved_pair_runtime_before_write()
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
        from portfolios.saved_dashboard_refresh import capture_publication_inputs

        inputs = capture_publication_inputs(user)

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
        from portfolios.saved_dashboard_groups import (
            build_optional_groups,
            discard_obsolete_groups,
        )

        groups = build_optional_groups(
            user=user,
            scope=scope,
            display_currency=identity.display_currency,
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
        latest_inputs = capture_publication_inputs(user)
        if latest_inputs != inputs:
            raise SavedDashboardPairError("source inputs changed during publication")
        groups = discard_obsolete_groups(user, groups)
        DashboardValuationPairPublication.objects.create(
            pair_set=locked,
            version=next_version,
            valuation_date=identity.valuation_date,
            range_start=identity.range_start,
            range_end=identity.range_end,
            payload_format=PAYLOAD_FORMAT,
            summary_payload=summary_payload,
            performance_payload=performance_payload,
            metric_sheet_payload=groups["metric_sheet_payload"],
            allocation_history_payload=groups["allocation_history_payload"],
            metric_sheet_coverage=groups["metric_sheet_coverage"],
            allocation_history_coverage=groups["allocation_history_coverage"],
            net_contributions_payload=groups["net_contributions_payload"],
            reconciliation_payload=groups["reconciliation_payload"],
            transaction_review_payload=groups["transaction_review_payload"],
            net_contributions_coverage=groups["net_contributions_coverage"],
            reconciliation_coverage=groups["reconciliation_coverage"],
            transaction_review_coverage=groups["transaction_review_coverage"],
            covered_generation=latest_inputs["covered_generation"],
            covered_fingerprint=latest_inputs["covered_fingerprint"],
            uncovered_digest=latest_inputs["uncovered_digest"],
            **publication_identity_fields(user, identity),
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
        from portfolios.models import DashboardRefreshWork, DashboardSourceRevision

        revision = DashboardSourceRevision.objects.select_for_update().get(user=user)
        revision.published_generation = latest_inputs["covered_generation"]
        revision.covered_fingerprint = latest_inputs["covered_fingerprint"]
        revision.uncovered_digest = latest_inputs["uncovered_digest"]
        revision.save(
            update_fields=[
                "published_generation",
                "covered_fingerprint",
                "uncovered_digest",
                "updated_at",
            ]
        )
        DashboardRefreshWork.objects.get_or_create(
            pair_set=locked,
            defaults={"status": DashboardRefreshWork.STATUS_IDLE},
        )
    from portfolios.saved_dashboard_linked_ranges import try_publish_linked_ranges

    try_publish_linked_ranges(user, expected_version=next_version)
    return {
        "version": next_version,
        "valuation_date": identity.valuation_date.isoformat(),
        "membership_key": identity.membership_key,
    }
