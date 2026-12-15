"""#130 canonical table digests: unit seams + disposable PG cross-setting proof.

Never touches Compose ``kpulla6_postgres``, host ``.env``, or live Supabase.
"""

from __future__ import annotations

import importlib.util
import shutil
import socket
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ACC_DIR = REPO_ROOT / "scripts" / "acceptance"
sys.path.insert(0, str(ACC_DIR))

from canonical_table_digest import (  # noqa: E402
    ROW_DIGEST_HEX_LEN,
    CanonicalDigestError,
    apply_canonical_row_formatting,
    compute_table_row_digest,
    require_safe_table_idents,
    table_row_digest_sql,
    validate_digest_ident,
)

DOCKER = shutil.which("docker")

# No PRIMARY KEY: two identical tuples must be true byte duplicates for multiset proof.
PROBE_DDL = (
    "CREATE TABLE probe_rows ("
    "label text, "
    "seen_at timestamptz, "
    "amount double precision, "
    "payload bytea, "
    "note text)"
)

# Mixed text (collation-sensitive order), separators, nulls, floats, timestamptz, bytea.
# Last two rows are byte-identical duplicates.
PROBE_ROWS = [
    ("café", "2024-06-01 12:00:00+00", 1.1, bytes([0x00, 0xFF]), None),
    ("Cafe", "2024-06-01 12:00:00+02", 1.1000000000000001, b"a|b", ""),
    ("äpfel", "2024-01-01 00:00:00+00", float("1e-7"), b"", "pipe|sep"),
    ("Apfel", "2024-12-31 23:59:59-05", 3.141592653589793, None, "dup"),
    ("Apfel", "2024-12-31 23:59:59-05", 3.141592653589793, None, "dup"),
]


def test_validate_digest_ident_accepts_safe_and_rejects_unsafe():
    assert validate_digest_ident("cash_ledger_entries") == "cash_ledger_entries"
    assert validate_digest_ident("public", kind="schema") == "public"
    with pytest.raises(CanonicalDigestError, match="invalid table"):
        validate_digest_ident('evil"; drop')
    with pytest.raises(CanonicalDigestError, match="unsafe schema"):
        validate_digest_ident("public-x", kind="schema")


def test_require_safe_table_idents_rejects_before_caller_sql():
    assert require_safe_table_idents(["transactions", "cash_ledger_entries"]) == [
        "transactions",
        "cash_ledger_entries",
    ]
    with pytest.raises(CanonicalDigestError, match="invalid table"):
        require_safe_table_idents(["transactions", "evil;drop"])


def test_table_row_digest_sql_uses_builtin_sha256_byte_order():
    sql = table_row_digest_sql(schema="public", table="transactions")
    assert 'FROM "public"."transactions" AS t' in sql
    assert "ORDER BY row_bytes" in sql
    assert "convert_to(CAST(t AS text), 'UTF8')" in sql
    assert "encode(sha256(" in sql
    assert "md5(" not in sql
    assert "ORDER BY row_text" not in sql
    assert "'|'" not in sql


def test_table_row_digest_sql_rejects_injection_idents():
    with pytest.raises(CanonicalDigestError):
        table_row_digest_sql(schema="public", table="t;select")
    with pytest.raises(CanonicalDigestError):
        table_row_digest_sql(schema="pg_catalog;--", table="transactions")


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _RecordingConn:
    def __init__(self):
        self.calls: list[str] = []

    def execute(self, sql, params=None):  # noqa: ARG002
        self.calls.append(str(sql))
        if "SHOW client_encoding" in sql:
            return _FakeResult([("UTF8",)])
        if str(sql).startswith("SET LOCAL"):
            return _FakeResult([])
        pytest.fail(f"unsafe or unexpected SQL reached execute: {sql!r}")


def _load_replace_module():
    path = REPO_ROOT / "scripts" / "supabase_backup_replace.py"
    name = f"supabase_backup_replace_130_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_collect_sql_evidence_in_schema_rejects_unsafe_table_before_sql():
    """Table idents validated at collector entry — never interpolated into COUNT."""
    mod = _load_replace_module()
    conn = _RecordingConn()
    with pytest.raises(mod.BackupReplaceError, match="invalid table"):
        mod._collect_sql_evidence_in_schema(
            conn,
            schema="public",
            tables=["cash_ledger_entries", 'evil";drop'],
        )
    assert conn.calls, "formatting SET LOCAL should run before table validation"
    assert all("COUNT" not in sql for sql in conn.calls)
    assert all("evil" not in sql for sql in conn.calls)
    assert all("drop" not in sql.lower() for sql in conn.calls)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _image_present(image: str) -> bool:
    if not DOCKER:
        return False
    probe = subprocess.run(
        [DOCKER, "image", "inspect", image],
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0


def _wait_select1(*, port: int, user: str, password: str, db: str) -> None:
    from pg_tcp_readiness import wait_for_authenticated_select1

    wait_for_authenticated_select1(
        host="127.0.0.1",
        port=port,
        user=user,
        password=password,
        dbname=db,
        timeout=60.0,
    )


def _legacy_collation_sensitive_digest(conn, *, schema: str, table: str) -> str:
    """Pre-#130 fingerprint: text collation ORDER BY + '|' join."""
    rows = conn.execute(
        f"SELECT md5(COALESCE(string_agg(row_text, '|' ORDER BY row_text), '')) "
        f'FROM (SELECT CAST(t AS text) AS row_text FROM "{schema}"."{table}" AS t) s'
    ).fetchone()
    return rows[0] if rows and rows[0] else ""


def _insert_probe_rows(conn, *, schema: str, reverse: bool) -> None:
    qualified = f'"{schema}".probe_rows'
    ordered = list(reversed(PROBE_ROWS)) if reverse else list(PROBE_ROWS)
    with conn.cursor() as cur:
        for row in ordered:
            cur.execute(
                f"INSERT INTO {qualified} "
                "(label, seen_at, amount, payload, note) "
                "VALUES (%s, %s::timestamptz, %s, %s, %s)",
                row,
            )


def _create_probe_table(conn, *, schema: str) -> None:
    if schema != "public":
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    conn.execute(f'DROP TABLE IF EXISTS "{schema}".probe_rows')
    conn.execute(
        f'CREATE TABLE "{schema}".probe_rows ('
        "label text, seen_at timestamptz, "
        "amount double precision, payload bytea, note text)"
    )


def _start_disposable_pg(*, image: str, name: str, user: str, password: str, db: str, port: int):
    """Start owned disposable PG. Fail (do not skip) when Docker+image exist but start fails."""
    run = subprocess.run(
        [
            DOCKER,
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "--tmpfs",
            "/var/lib/postgresql/data",
            "-e",
            f"POSTGRES_PASSWORD={password}",
            "-e",
            f"POSTGRES_USER={user}",
            "-e",
            f"POSTGRES_DB={db}",
            "-e",
            "LANG=en_US.UTF-8",
            "-e",
            "POSTGRES_INITDB_ARGS=--locale=en_US.UTF-8 --encoding=UTF8",
            "-p",
            f"127.0.0.1:{port}:5432",
            image,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode != 0:
        pytest.fail(
            f"disposable postgres start failed for available image {image}: "
            f"{run.stderr or run.stdout}"
        )


def _read_digests(
    *,
    port: int,
    user: str,
    password: str,
    dbname: str,
    schema: str,
    timezone: str,
    extra_float: int,
) -> tuple[str, str]:
    import psycopg

    with psycopg.connect(
        host="127.0.0.1",
        port=port,
        user=user,
        password=password,
        dbname=dbname,
    ) as conn:
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.execute(f"SET LOCAL TimeZone TO '{timezone}'")
        conn.execute(f"SET LOCAL extra_float_digits TO {int(extra_float)}")
        legacy = _legacy_collation_sensitive_digest(conn, schema=schema, table="probe_rows")
        apply_canonical_row_formatting(conn)
        canonical = compute_table_row_digest(conn, schema=schema, table="probe_rows")
        conn.execute("COMMIT")
        return legacy, canonical


@pytest.mark.skipif(not DOCKER, reason="docker required for disposable digest proof")
@pytest.mark.parametrize("image", ["postgres:16", "postgres:17"])
def test_canonical_digest_equal_across_opposite_settings_and_order(image: str) -> None:
    if not _image_present(image):
        pytest.skip(f"{image} image required")

    import psycopg

    token = uuid.uuid4().hex[:8]
    name = f"kpulla6_130_digest_{token}"
    assert name != "kpulla6_postgres"
    user = f"u130_{token}"
    password = f"Digest!{token}"
    db = f"db130_{token}"
    port = _free_port()

    _start_disposable_pg(
        image=image, name=name, user=user, password=password, db=db, port=port
    )

    try:
        _wait_select1(port=port, user=user, password=password, db=db)
        with psycopg.connect(
            host="127.0.0.1",
            port=port,
            user=user,
            password=password,
            dbname=db,
            autocommit=True,
        ) as admin:
            admin.execute(
                "CREATE DATABASE db_c TEMPLATE template0 LC_COLLATE 'C' LC_CTYPE 'C'"
            )
            admin.execute(
                "CREATE DATABASE db_en TEMPLATE template0 "
                "LC_COLLATE 'en_US.UTF-8' LC_CTYPE 'en_US.UTF-8'"
            )

        with psycopg.connect(
            host="127.0.0.1", port=port, user=user, password=password, dbname="db_c"
        ) as conn:
            conn.autocommit = True
            _create_probe_table(conn, schema="public")
            _insert_probe_rows(conn, schema="public", reverse=False)

        with psycopg.connect(
            host="127.0.0.1", port=port, user=user, password=password, dbname="db_en"
        ) as conn:
            conn.autocommit = True
            _create_probe_table(conn, schema="public")
            _insert_probe_rows(conn, schema="public", reverse=True)

        legacy_c, canon_c = _read_digests(
            port=port,
            user=user,
            password=password,
            dbname="db_c",
            schema="public",
            timezone="America/New_York",
            extra_float=0,
        )
        legacy_en, canon_en = _read_digests(
            port=port,
            user=user,
            password=password,
            dbname="db_en",
            schema="public",
            timezone="Asia/Tokyo",
            extra_float=3,
        )

        # Opposite TimeZone/extra_float_digits make legacy composite text diverge reliably.
        assert legacy_c != legacy_en
        assert canon_c == canon_en
        assert canon_c and len(canon_c) == ROW_DIGEST_HEX_LEN

        # Incoming/replacement schema variant shares the same helper path.
        with psycopg.connect(
            host="127.0.0.1", port=port, user=user, password=password, dbname="db_en"
        ) as conn:
            conn.autocommit = True
            _create_probe_table(conn, schema="kpulla6_130_incoming")
            _insert_probe_rows(conn, schema="kpulla6_130_incoming", reverse=True)

        _, canon_incoming = _read_digests(
            port=port,
            user=user,
            password=password,
            dbname="db_en",
            schema="kpulla6_130_incoming",
            timezone="UTC",
            extra_float=1,
        )
        assert canon_incoming == canon_c

        # Prove probe table actually holds identical-byte duplicates before removal.
        with psycopg.connect(
            host="127.0.0.1", port=port, user=user, password=password, dbname="db_en"
        ) as conn:
            dup_count = conn.execute(
                "SELECT COUNT(*) FROM probe_rows WHERE note = 'dup'"
            ).fetchone()[0]
            assert dup_count == 2
            distinct = conn.execute(
                "SELECT COUNT(DISTINCT CAST(probe_rows AS text)) "
                "FROM probe_rows WHERE note = 'dup'"
            ).fetchone()[0]
            assert distinct == 1

        # Changed value fails.
        with psycopg.connect(
            host="127.0.0.1", port=port, user=user, password=password, dbname="db_c"
        ) as conn:
            conn.autocommit = True
            conn.execute("UPDATE probe_rows SET label = 'CHANGED' WHERE label = 'café'")

        _, canon_changed = _read_digests(
            port=port,
            user=user,
            password=password,
            dbname="db_c",
            schema="public",
            timezone="UTC",
            extra_float=3,
        )
        assert canon_changed != canon_en

        # Dropping one identical-byte duplicate fails (multiset, not set).
        with psycopg.connect(
            host="127.0.0.1", port=port, user=user, password=password, dbname="db_en"
        ) as conn:
            conn.autocommit = True
            before = conn.execute("SELECT COUNT(*) FROM probe_rows").fetchone()[0]
            conn.execute(
                "DELETE FROM probe_rows WHERE ctid = ("
                "SELECT ctid FROM probe_rows WHERE note = 'dup' LIMIT 1)"
            )
            after = conn.execute("SELECT COUNT(*) FROM probe_rows").fetchone()[0]
            assert after == before - 1
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM probe_rows WHERE note = 'dup'"
                ).fetchone()[0]
                == 1
            )

        _, canon_dedup = _read_digests(
            port=port,
            user=user,
            password=password,
            dbname="db_en",
            schema="public",
            timezone="UTC",
            extra_float=3,
        )
        assert canon_dedup != canon_incoming

        # SET LOCAL / digest must not commit caller transaction.
        with psycopg.connect(
            host="127.0.0.1", port=port, user=user, password=password, dbname="db_en"
        ) as conn:
            conn.execute("BEGIN")
            conn.execute(
                "INSERT INTO probe_rows (label, seen_at, amount, payload, note) "
                "VALUES ('txn', '2020-01-01+00', 0, NULL, NULL)"
            )
            apply_canonical_row_formatting(conn)
            _ = compute_table_row_digest(conn, schema="public", table="probe_rows")
            conn.execute("ROLLBACK")
            leftover = conn.execute(
                "SELECT COUNT(*) FROM probe_rows WHERE label = 'txn'"
            ).fetchone()[0]
            assert leftover == 0

    finally:
        subprocess.run(
            [DOCKER, "rm", "-f", name], capture_output=True, text=True, check=False
        )


@pytest.mark.skipif(not DOCKER, reason="docker required for disposable digest proof")
def test_legacy_digest_red_before_across_collations_when_sortable_text_diverges() -> None:
    """Legacy ORDER BY text diverges under C vs en_US; canonical agrees."""
    image = "postgres:16"
    if not _image_present(image):
        pytest.skip(f"{image} image required")

    import psycopg

    token = uuid.uuid4().hex[:8]
    name = f"kpulla6_130_legacy_{token}"
    user = f"u130l_{token}"
    password = f"Legacy!{token}"
    db = f"db130l_{token}"
    port = _free_port()

    _start_disposable_pg(
        image=image, name=name, user=user, password=password, db=db, port=port
    )

    try:
        _wait_select1(port=port, user=user, password=password, db=db)
        with psycopg.connect(
            host="127.0.0.1",
            port=port,
            user=user,
            password=password,
            dbname=db,
            autocommit=True,
        ) as admin:
            admin.execute(
                "CREATE DATABASE db_c TEMPLATE template0 LC_COLLATE 'C' LC_CTYPE 'C'"
            )
            admin.execute(
                "CREATE DATABASE db_en TEMPLATE template0 "
                "LC_COLLATE 'en_US.UTF-8' LC_CTYPE 'en_US.UTF-8'"
            )

        rows = [("ä",), ("a",), ("z",), ("A",)]
        for dbname in ("db_c", "db_en"):
            with psycopg.connect(
                host="127.0.0.1",
                port=port,
                user=user,
                password=password,
                dbname=dbname,
                autocommit=True,
            ) as conn:
                conn.execute("CREATE TABLE t (label text)")
                with conn.cursor() as cur:
                    for row in rows:
                        cur.execute("INSERT INTO t (label) VALUES (%s)", row)

        def _legacy(dbname: str) -> str:
            with psycopg.connect(
                host="127.0.0.1",
                port=port,
                user=user,
                password=password,
                dbname=dbname,
            ) as conn:
                return _legacy_collation_sensitive_digest(
                    conn, schema="public", table="t"
                )

        left, right = _legacy("db_c"), _legacy("db_en")
        assert left != right

        def _canon(dbname: str) -> str:
            with psycopg.connect(
                host="127.0.0.1",
                port=port,
                user=user,
                password=password,
                dbname=dbname,
            ) as conn:
                conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
                apply_canonical_row_formatting(conn)
                digest = compute_table_row_digest(conn, schema="public", table="t")
                conn.execute("COMMIT")
                return digest

        assert _canon("db_c") == _canon("db_en")
    finally:
        subprocess.run(
            [DOCKER, "rm", "-f", name], capture_output=True, text=True, check=False
        )
