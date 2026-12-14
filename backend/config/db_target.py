"""Explicit database target resolution for KPulla6 (#123).

Operator-facing selection is ``KPULLA6_DB_TARGET``:
- unset/empty → legacy local Docker settings (``DATABASE_URL`` or ``POSTGRES_*``)
- ``local`` → explicit local settings only (``KPULLA6_LOCAL_DB_*``)
- ``supabase`` → explicit Supabase settings only (``KPULLA6_SUPABASE_*``)

``DJANGO_TEST_USE_SQLITE=1`` always wins, even when cloud config is missing
or invalid. There is no automatic fallback between targets.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, MutableMapping
from urllib.parse import urlparse


class DatabaseTargetError(ValueError):
    """Invalid or incomplete database target configuration."""


@dataclass(frozen=True)
class DatabaseTarget:
    mode: str
    engine: str
    name: str
    user: str = ""
    password: str = ""
    host: str = ""
    port: str = ""
    options: dict = field(default_factory=dict)

    def as_django_database(self) -> dict:
        if self.engine == "django.db.backends.sqlite3":
            return {"ENGINE": self.engine, "NAME": self.name}
        config = {
            "ENGINE": self.engine,
            "NAME": self.name,
            "USER": self.user,
            "PASSWORD": self.password,
            "HOST": self.host,
            "PORT": self.port,
        }
        if self.options:
            config["OPTIONS"] = dict(self.options)
        return config


_REQUIRED_LOCAL = (
    "KPULLA6_LOCAL_DB_NAME",
    "KPULLA6_LOCAL_DB_USER",
    "KPULLA6_LOCAL_DB_PASSWORD",
    "KPULLA6_LOCAL_DB_HOST",
    "KPULLA6_LOCAL_DB_PORT",
)

_REQUIRED_SUPABASE = (
    "KPULLA6_SUPABASE_DB_NAME",
    "KPULLA6_SUPABASE_DB_USER",
    "KPULLA6_SUPABASE_DB_PASSWORD",
    "KPULLA6_SUPABASE_DB_HOST",
    "KPULLA6_SUPABASE_DB_PORT",
    "KPULLA6_SUPABASE_SSL_ROOT_CERT",
)

# Ambient libpq variables that can redirect or weaken an explicit destination.
_LIBPQ_AMBIENT_KEYS = (
    "PGHOST",
    "PGHOSTADDR",
    "PGPORT",
    "PGDATABASE",
    "PGUSER",
    "PGPASSWORD",
    "PGPASSFILE",
    "PGSERVICE",
    "PGSERVICEFILE",
    "PGSSLMODE",
    "PGREQUIRESSL",
    "PGSSLROOTCERT",
    "PGSSLCERT",
    "PGSSLKEY",
    "PGSSLCRL",
    "PGCHANNELBINDING",
    "PGGSSENCMODE",
    "PGGSSLIB",
    "PGKRBSRVNAME",
    "PGSSPI",
)

_PORT_RE = re.compile(r"^[0-9]{1,5}$")


def _require(environ: Mapping[str, str], keys: tuple[str, ...], mode: str) -> dict[str, str]:
    missing = [key for key in keys if not str(environ.get(key, "")).strip()]
    if missing:
        raise DatabaseTargetError(
            f"Incomplete {mode} database configuration; missing: {', '.join(missing)}. "
            "No automatic fallback to another target."
        )
    return {key: str(environ[key]).strip() for key in keys}


def _looks_like_url_or_credential(value: str) -> bool:
    lowered = value.lower()
    if "://" in lowered:
        return True
    if "@" in value:
        return True
    if lowered.startswith("postgres") and "/" in value:
        return True
    return False


def _validate_discrete_field(kind: str, value: str, mode: str) -> str:
    text = value.strip()
    if not text:
        raise DatabaseTargetError(
            f"Incomplete {mode} database configuration; {kind} is empty. "
            "No automatic fallback to another target."
        )
    if _looks_like_url_or_credential(text):
        raise DatabaseTargetError(
            f"Invalid {mode} {kind}: URLs and credential-bearing strings are not allowed. "
            "Use discrete host/name/user/port fields only."
        )
    if kind == "port":
        if not _PORT_RE.fullmatch(text) or not (1 <= int(text) <= 65535):
            raise DatabaseTargetError(
                f"Invalid {mode} port: expected an integer TCP port. "
                "No automatic fallback to another target."
            )
    if kind == "host" and ("/" in text or " " in text):
        raise DatabaseTargetError(
            f"Invalid {mode} host: hostname must not contain path separators. "
            "No automatic fallback to another target."
        )
    if kind == "name" and ("/" in text or " " in text):
        raise DatabaseTargetError(
            f"Invalid {mode} name: database name must not look like a URL path. "
            "No automatic fallback to another target."
        )
    return text


def _validate_ssl_root_cert(path_text: str) -> str:
    path = Path(path_text).expanduser()
    try:
        if not path.is_file() or path.is_dir():
            raise DatabaseTargetError(
                "Invalid Supabase SSL root certificate: path must be a readable normal file. "
                "No automatic fallback to local."
            )
        if not os.access(path, os.R_OK):
            raise DatabaseTargetError(
                "Invalid Supabase SSL root certificate: path must be a readable normal file. "
                "No automatic fallback to local."
            )
    except OSError as exc:
        raise DatabaseTargetError(
            "Invalid Supabase SSL root certificate: path must be a readable normal file. "
            "No automatic fallback to local."
        ) from exc
    return str(path)


def _legacy_from_url(database_url: str) -> DatabaseTarget:
    parsed = urlparse(database_url)
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise DatabaseTargetError(
            "DATABASE_URL must use postgres:// or postgresql:// for legacy mode."
        )
    return DatabaseTarget(
        mode="legacy",
        engine="django.db.backends.postgresql",
        name=(parsed.path or "").lstrip("/"),
        user=parsed.username or "",
        password=parsed.password or "",
        host=parsed.hostname or "localhost",
        port=str(parsed.port or 5432),
        options={},
    )


def resolve_database_target(environ: Mapping[str, str] | None = None) -> DatabaseTarget:
    env = environ if environ is not None else {}

    if str(env.get("DJANGO_TEST_USE_SQLITE", "")).strip() == "1":
        return DatabaseTarget(
            mode="sqlite",
            engine="django.db.backends.sqlite3",
            name=":memory:",
        )

    raw_target = str(env.get("KPULLA6_DB_TARGET", "")).strip().lower()
    if raw_target in {"", "legacy"}:
        database_url = str(env.get("DATABASE_URL", "")).strip()
        if database_url:
            return _legacy_from_url(database_url)
        return DatabaseTarget(
            mode="legacy",
            engine="django.db.backends.postgresql",
            name=str(env.get("POSTGRES_DB", "portfolio_insight_kpulla6")).strip()
            or "portfolio_insight_kpulla6",
            user=str(env.get("POSTGRES_USER", "santhosh_admin")).strip() or "santhosh_admin",
            password=str(env.get("POSTGRES_PASSWORD", "kpulla6")),
            host=str(env.get("POSTGRES_HOST", "localhost")).strip() or "localhost",
            port=str(env.get("POSTGRES_PORT", "5432")).strip() or "5432",
            options={},
        )

    if raw_target == "local":
        values = _require(env, _REQUIRED_LOCAL, "local")
        return DatabaseTarget(
            mode="local",
            engine="django.db.backends.postgresql",
            name=_validate_discrete_field("name", values["KPULLA6_LOCAL_DB_NAME"], "local"),
            user=_validate_discrete_field("user", values["KPULLA6_LOCAL_DB_USER"], "local"),
            password=values["KPULLA6_LOCAL_DB_PASSWORD"],
            host=_validate_discrete_field("host", values["KPULLA6_LOCAL_DB_HOST"], "local"),
            port=_validate_discrete_field("port", values["KPULLA6_LOCAL_DB_PORT"], "local"),
            options={},
        )

    if raw_target == "supabase":
        values = _require(env, _REQUIRED_SUPABASE, "supabase")
        sslmode_override = str(env.get("KPULLA6_SUPABASE_SSLMODE", "")).strip().lower()
        if sslmode_override and sslmode_override != "verify-full":
            raise DatabaseTargetError(
                "Supabase connections require sslmode verify-full; "
                "insecure override is rejected. No automatic fallback to local."
            )
        cert = _validate_ssl_root_cert(values["KPULLA6_SUPABASE_SSL_ROOT_CERT"])
        return DatabaseTarget(
            mode="supabase",
            engine="django.db.backends.postgresql",
            name=_validate_discrete_field("name", values["KPULLA6_SUPABASE_DB_NAME"], "supabase"),
            user=_validate_discrete_field("user", values["KPULLA6_SUPABASE_DB_USER"], "supabase"),
            password=values["KPULLA6_SUPABASE_DB_PASSWORD"],
            host=_validate_discrete_field("host", values["KPULLA6_SUPABASE_DB_HOST"], "supabase"),
            port=_validate_discrete_field("port", values["KPULLA6_SUPABASE_DB_PORT"], "supabase"),
            options={
                "sslmode": "verify-full",
                "sslrootcert": cert,
                # Force certificate verification even when GSS encryption would
                # otherwise take precedence in libpq negotiation.
                "gssencmode": "disable",
            },
        )

    raise DatabaseTargetError(
        "Invalid KPULLA6_DB_TARGET; allowed values are empty/legacy, local, or supabase."
    )


def apply_explicit_target_libpq_isolation(
    target: DatabaseTarget,
    environ: MutableMapping[str, str] | None = None,
) -> MutableMapping[str, str]:
    """Clear ambient libpq vars that could steer an explicit local/supabase destination."""
    env: MutableMapping[str, str] = environ if environ is not None else os.environ
    if target.mode not in {"local", "supabase"}:
        return env
    for key in _LIBPQ_AMBIENT_KEYS:
        env.pop(key, None)
    return env


def format_target_banner(target: DatabaseTarget) -> str:
    """Credential-safe operator banner (never password or full URL)."""
    lines = [
        "=== KPulla6 database target ===",
        f"mode: {target.mode}",
        f"engine: {target.engine.rsplit('.', 1)[-1]}",
        f"name: {target.name or '(none)'}",
    ]
    if target.mode != "sqlite":
        lines.extend(
            [
                f"host: {target.host or '(none)'}",
                f"port: {target.port or '(none)'}",
                f"user: {target.user or '(none)'}",
            ]
        )
        sslmode = target.options.get("sslmode")
        if sslmode:
            lines.append(f"sslmode: {sslmode}")
        gssencmode = target.options.get("gssencmode")
        if gssencmode:
            lines.append(f"gssencmode: {gssencmode}")
        rootcert = target.options.get("sslrootcert")
        if rootcert:
            lines.append(f"sslrootcert: {rootcert}")
    lines.append("===============================")
    return "\n".join(lines)


def needs_local_docker(target: DatabaseTarget) -> bool:
    """Whether application commands should ensure the local Compose Postgres is up."""
    return target.mode in {"legacy", "local"}
