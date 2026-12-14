"""Wait for PostgreSQL readiness on the caller's real TCP (or TLS) path.

Official ``postgres`` images run a temporary init server that listens on the
Unix socket only. ``docker exec … pg_isready`` (no ``-h``) can report ready
against that socket while the published host port still refuses connections.
Callers that connect from the host must wait for an authenticated ``SELECT 1``
on the exact owned loopback endpoint (and TLS mode) they will use next.

libpq ``hostaddr`` overrides ``host`` for routing. Ambient ``PGHOSTADDR`` /
``PGSSLMODE`` / ``PGGSSENCMODE`` must not redirect disposable probes away from
the owned published loopback route.
"""

from __future__ import annotations

import ipaddress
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

_LOOPBACK_ADDRS = frozenset({"127.0.0.1", "::1"})
_LOOPBACK_HOST_ALIASES = frozenset({"127.0.0.1", "localhost", "::1"})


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
    """Summarize a failure without echoing driver text, secrets, or DSNs."""
    name = type(exc).__name__
    state = _sqlstate(exc)
    if state:
        return f"{name} sqlstate={state}"
    return name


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


def _parse_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def resolve_owned_loopback_route(
    *, host: str, hostaddr: str | None = None
) -> tuple[str, str]:
    """Return ``(host, hostaddr)`` pinned to an owned loopback TCP route.

    - Literal loopback ``host`` (``127.0.0.1`` / ``localhost`` / ``::1``): derive
      matching loopback ``hostaddr`` (override only with the same loopback family).
    - DNS / TLS alias ``host``: require an explicit loopback ``hostaddr``; keep the
      alias as ``host`` for certificate hostname verification.
    - Non-loopback addresses are refused.
    """
    host_s = (host or "").strip()
    addr_s = (hostaddr or "").strip() or None
    if not host_s:
        raise PgTcpReadinessError("host is required")

    host_ip = _parse_ip(host_s)
    if host_ip is not None and not host_ip.is_loopback:
        raise PgTcpReadinessError("refusing non-loopback host")

    if addr_s is not None:
        addr_ip = _parse_ip(addr_s)
        if addr_ip is None or not addr_ip.is_loopback:
            raise PgTcpReadinessError("hostaddr must be loopback")

    if host_s in _LOOPBACK_HOST_ALIASES or (host_ip is not None and host_ip.is_loopback):
        if host_s in {"127.0.0.1", "localhost"} or (
            host_ip is not None and isinstance(host_ip, ipaddress.IPv4Address)
        ):
            derived = "127.0.0.1"
            normalized_host = "127.0.0.1"
        else:
            derived = "::1"
            normalized_host = "::1"
        if addr_s and addr_s != derived:
            raise PgTcpReadinessError("hostaddr must match loopback host")
        return normalized_host, derived

    # Non-literal hostname (TLS DNS alias): require explicit loopback hostaddr.
    if not addr_s:
        raise PgTcpReadinessError(
            "non-loopback hostname requires explicit loopback hostaddr"
        )
    return host_s, addr_s


def build_owned_loopback_connect_kwargs(
    *,
    host: str,
    port: int | str,
    user: str,
    password: str,
    dbname: str,
    connect_timeout: float = 2.0,
    statement_timeout_ms: int | None = 2000,
    sslmode: str | None = None,
    sslrootcert: str | None = None,
    hostaddr: str | None = None,
    gssencmode: str | None = "disable",
) -> dict[str, Any]:
    """Build psycopg kwargs pinned to owned loopback routing and explicit SSL/GSS."""
    if not str(port) or not user or not dbname:
        raise PgTcpReadinessError("port, user, and dbname are required")
    if password is None:
        raise PgTcpReadinessError("password is required")

    pinned_host, pinned_addr = resolve_owned_loopback_route(host=host, hostaddr=hostaddr)
    kwargs: dict[str, Any] = {
        "dbname": dbname,
        "user": user,
        "password": password,
        "host": pinned_host,
        "hostaddr": pinned_addr,
        "port": str(port),
        "connect_timeout": float(connect_timeout),
        "gssencmode": "disable" if gssencmode is None else gssencmode,
    }
    if statement_timeout_ms is not None:
        kwargs["options"] = f"-c statement_timeout={int(statement_timeout_ms)}"

    if sslmode:
        kwargs["sslmode"] = sslmode
        if sslrootcert:
            kwargs["sslrootcert"] = sslrootcert
    else:
        if sslrootcert:
            raise PgTcpReadinessError("sslrootcert requires sslmode")
        # Pin plain mode so ambient PGSSLMODE cannot force TLS.
        kwargs["sslmode"] = "disable"

    return kwargs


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
    """Block until ``SELECT 1`` succeeds on the owned loopback host/port/user/db.

    Retries only operational/timing failures. Auth, missing-database, and other
    identity errors raise immediately. Never logs passwords or raw driver text.
    """
    import psycopg

    kwargs = build_owned_loopback_connect_kwargs(
        host=host,
        port=port,
        user=user,
        password=password,
        dbname=dbname,
        connect_timeout=connect_timeout,
        statement_timeout_ms=statement_timeout_ms,
        sslmode=sslmode,
        sslrootcert=sslrootcert,
        hostaddr=hostaddr,
        gssencmode=gssencmode,
    )
    route = f"{kwargs['host']}|{kwargs['hostaddr']}:{kwargs['port']}/{dbname}"

    deadline = time.monotonic() + float(timeout)
    last_err = "no attempt completed"
    while time.monotonic() < deadline:
        try:
            with psycopg.connect(**kwargs) as conn:
                row = conn.execute("SELECT 1").fetchone()
                if row is not None and row[0] == 1:
                    return
                last_err = "unexpected SELECT 1 result"
        except Exception as exc:  # noqa: BLE001 — classify then retry or raise
            last_err = _credential_safe_message(exc)
            if not _is_retryable(exc):
                # No exception chaining: do not propagate raw driver connect text.
                raise PgTcpReadinessError(
                    f"PostgreSQL readiness failed permanently on "
                    f"{route} as {user}: {last_err}"
                ) from None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(sleep_s, remaining))

    raise PgTcpReadinessError(
        f"PostgreSQL not ready on {route} as {user} "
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
