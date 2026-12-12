"""Unit seams for #124 rehearsal helpers (no Docker, no live DB)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "acceptance"))

from supabase_rehearsal_lib import (  # noqa: E402
    DisposableIdentity,
    RehearsalSafetyError,
    assert_pg_clients_compatible,
    parse_pg_major,
    runtime_grant_sql,
)


def test_parse_pg_major_from_server_version_string():
    assert parse_pg_major("PostgreSQL 16.6 (Debian)") == 16
    assert parse_pg_major("16.4") == 16


def test_assert_pg_clients_compatible_same_major():
    info = assert_pg_clients_compatible(
        source_version="PostgreSQL 16.6",
        destination_version="16.4",
        dump_client_version="pg_dump (PostgreSQL) 16.6",
    )
    assert info == {"source_major": 16, "destination_major": 16, "client_major": 16}


def test_assert_pg_clients_compatible_rejects_major_mismatch_before_restore():
    with pytest.raises(RehearsalSafetyError, match="mismatch"):
        assert_pg_clients_compatible(
            source_version="PostgreSQL 16.6",
            destination_version="PostgreSQL 15.8",
            dump_client_version="16.6",
        )


def test_assert_pg_clients_compatible_rejects_client_mismatch():
    with pytest.raises(RehearsalSafetyError, match="client major"):
        assert_pg_clients_compatible(
            source_version="PostgreSQL 16.6",
            destination_version="16.6",
            dump_client_version="pg_dump (PostgreSQL) 15.8",
        )


def test_disposable_identity_accepts_owned_loopback_target():
    DisposableIdentity(
        container_name="kpulla6_124_src_abcd1234",
        database_name="kpulla6_124_src_db",
        owner_user="kpulla6_124_owner",
        host="127.0.0.1",
        port="15440",
        label="source",
    ).assert_owned()


def test_disposable_identity_rejects_compose_postgres_and_non_loopback():
    with pytest.raises(RehearsalSafetyError, match="kpulla6_124_"):
        DisposableIdentity(
            container_name="kpulla6_postgres",
            database_name="kpulla6_124_src_db",
            owner_user="kpulla6_124_owner",
            host="127.0.0.1",
            port="5432",
            label="source",
        ).assert_owned()
    with pytest.raises(RehearsalSafetyError, match="loopback"):
        DisposableIdentity(
            container_name="kpulla6_124_src_abcd1234",
            database_name="kpulla6_124_src_db",
            owner_user="kpulla6_124_owner",
            host="db.example.internal",
            port="5432",
            label="source",
        ).assert_owned()


def test_runtime_grant_sql_is_bounded_and_rejects_unsafe_names():
    sql = runtime_grant_sql("kpulla6_124_runtime")
    assert "SELECT, INSERT, UPDATE, DELETE" in sql
    assert "ALL TABLES IN SCHEMA public" in sql
    assert "CREATE ROLE" not in sql.upper()
    assert "CREATE SCHEMA" not in sql.upper()
    assert "anon" not in sql
    assert "service_role" not in sql
    with pytest.raises(RehearsalSafetyError):
        runtime_grant_sql("bad;drop table")
