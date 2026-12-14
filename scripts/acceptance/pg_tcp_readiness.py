"""Wait for PostgreSQL readiness on the caller's real TCP (or TLS) path.

Official ``postgres`` images run a temporary init server that listens on the
Unix socket only. ``docker exec … pg_isready`` (no ``-h``) can report ready
against that socket while the published host port still refuses connections.
Callers that connect from the host must wait for an authenticated ``SELECT 1``
on the exact owned loopback endpoint (and TLS mode) they will use next.
"""

from __future__ import annotations

import time
from typing import Any

# Auth / identity failures must fail closed — do not treat them as "not ready".
_NON_RETRYABLE_SQLSTATES = frozenset(
    {
        "28P01",  # invalid_password
        "28000",  # invalid_authorization_specification
        "3D000",  # invalid_catalog_name
    }
)


class PgTcpReadinessError(RuntimeError):
    """Disposable PostgreSQL was not ready on the expected TCP path in time."""


def _sqlstate(exc: BaseException) -> str | None:
    state = getattr(exc, "sqlstate", None)
    if state:
        return str(state)
    diag = getattr(exc, "diag", None)
    if diag is not None:
        state = getattr(diag, "sqlstate", None)
        if state:
            return str(state)
    return None


def _credential_safe_message(exc: BaseException) -> str:
    """Summarize a connection failure without echoing secrets or full DSNs."""
    name = type(exc).__name__
    state = _sqlstate(exc)
    raw = str(exc).strip().splitlines()[0] if str(exc).strip() else name
    # Drop anything that looks like a password assignment if a driver embeds it.
    lowered = raw.lower()
    if "password" in lowered or "pwd=" in lowered:
        raw = name
    if state:
        return f"{name} sqlstate={state}: {raw}"
    return f"{name}: {raw}"


def _is_retryable(exc: BaseException) -> bool:
    import psycopg

    state = _sqlstate(exc)
    if state in _NON_RETRYABLE_SQLSTATES:
        return False
    # Permanent auth failures sometimes arrive without sqlstate on older paths.
    text = str(exc).lower()
    if "password authentication failed" in text:
        return False
    if "permission denied" in text and "pg_" in text:
        return False
    if isinstance(exc, (psycopg.OperationalError, TimeoutError, OSError)):
        return True
    # Unexpected errors: fail closed rather than spinning.
    return False


def wait_for_authenticated_select1(
    *,
    host: str,
    port: int | str,
    user: str,
    password: str,
    dbname: str,
    timeout: float = 60.0,
    connect_timeout: float = 2.0,
    statement_timeout_ms: int = 2000,
    sslmode: str | None = None,
    sslrootcert: str | None = None,
    hostaddr: str | None = None,
    gssencmode: str | None = "disable",
    sleep_s: float = 0.4,
) -> None:
    """Block until ``SELECT 1`` succeeds on the given host/port/user/db.

    Retries only operational/timing failures. Auth, missing-database, and other
    identity errors raise immediately. Never logs passwords.
    """
    import psycopg

    if not host or not str(port) or not user or not dbname:
        raise PgTcpReadinessError("host, port, user, and dbname are required")
    if password is None:
        raise PgTcpReadinessError("password is required")

    deadline = time.monotonic() + float(timeout)
    last_err = "no attempt completed"
    kwargs: dict[str, Any] = {
        "dbname": dbname,
        "user": user,
        "password": password,
        "host": host,
        "port": str(port),
        "connect_timeout": float(connect_timeout),
        "options": f"-c statement_timeout={int(statement_timeout_ms)}",
    }
    if hostaddr:
        kwargs["hostaddr"] = hostaddr
    if sslmode:
        kwargs["sslmode"] = sslmode
        if sslrootcert:
            kwargs["sslrootcert"] = sslrootcert
        if gssencmode is not None:
            kwargs["gssencmode"] = gssencmode
    elif sslrootcert:
        raise PgTcpReadinessError("sslrootcert requires sslmode")

    while time.monotonic() < deadline:
        try:
            with psycopg.connect(**kwargs) as conn:
                row = conn.execute("SELECT 1").fetchone()
                if row is not None and row[0] == 1:
                    return
                last_err = f"unexpected SELECT 1 result: {row!r}"
        except Exception as exc:  # noqa: BLE001 — classify then retry or raise
            last_err = _credential_safe_message(exc)
            if not _is_retryable(exc):
                raise PgTcpReadinessError(
                    f"PostgreSQL readiness failed permanently on "
                    f"{host}:{port}/{dbname} as {user}: {last_err}"
                ) from exc
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(sleep_s, remaining))

    raise PgTcpReadinessError(
        f"PostgreSQL not ready on {host}:{port}/{dbname} as {user} "
        f"within {timeout:.0f}s ({last_err})"
    )


def docker_exec_socket_pg_isready(
    *,
    docker: str,
    container: str,
    user: str,
    dbname: str,
) -> bool:
    """Legacy socket probe: ``pg_isready`` inside the container (no ``-h``).

    Useful only to demonstrate the false-ready race against the temporary init
    server. Production readiness must use :func:`wait_for_authenticated_select1`.
    """
    import subprocess

    probe = subprocess.run(
        [docker, "exec", container, "pg_isready", "-U", user, "-d", dbname],
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0
