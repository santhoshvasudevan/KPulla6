"""Unit seams for #124 rehearsal helpers (no Docker, no live DB)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "acceptance"))

from supabase_rehearsal_lib import (  # noqa: E402
    ALLOWED_SAME_MAJOR_CLIENT_IMAGES,
    INITIAL_MIGRATION_FORWARD_MAJORS,
    SUPPORTED_SAME_MAJORS,
    DisposableIdentity,
    RehearsalSafetyError,
    allowlisted_pg_client_image,
    assert_pg_clients_compatible,
    assert_supported_same_major,
    parse_pg_major,
    runtime_grant_sql,
)


def test_parse_pg_major_from_server_version_string():
    assert parse_pg_major("PostgreSQL 16.6 (Debian)") == 16
    assert parse_pg_major("16.4") == 16
    assert parse_pg_major("pg_dump (PostgreSQL) 17.12 (Debian 17.12-1.pgdg13+1)") == 17


def test_assert_pg_clients_compatible_same_major():
    info = assert_pg_clients_compatible(
        source_version="PostgreSQL 16.6",
        destination_version="16.4",
        dump_client_version="pg_dump (PostgreSQL) 16.6",
    )
    assert info == {"source_major": 16, "destination_major": 16, "client_major": 16}


def test_same_major_17_to_17_and_allowlisted_client_images():
    assert SUPPORTED_SAME_MAJORS == frozenset({16, 17})
    assert ALLOWED_SAME_MAJOR_CLIENT_IMAGES == {16: "postgres:16", 17: "postgres:17"}
    assert allowlisted_pg_client_image(16) == "postgres:16"
    assert allowlisted_pg_client_image(17) == "postgres:17"
    assert assert_supported_same_major(17) == 17
    info = assert_pg_clients_compatible(
        source_version="PostgreSQL 17.12",
        destination_version="17.4",
        dump_client_version="pg_dump (PostgreSQL) 17.12",
    )
    assert info == {"source_major": 17, "destination_major": 17, "client_major": 17}
    with pytest.raises(RehearsalSafetyError, match="unsupported PostgreSQL major"):
        allowlisted_pg_client_image(15)
    with pytest.raises(RehearsalSafetyError, match="unsupported PostgreSQL major"):
        assert_supported_same_major(18)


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


def test_assert_initial_migration_forward_16_to_17_with_pg17_clients():
    assert INITIAL_MIGRATION_FORWARD_MAJORS == (16, 17)
    info = assert_pg_clients_compatible(
        source_version="PostgreSQL 16.16",
        destination_version="17.12",
        dump_client_version="pg_dump (PostgreSQL) 17.12",
        restore_client_version="pg_restore (PostgreSQL) 17.12",
        allow_initial_migration_forward=True,
    )
    assert info["source_major"] == 16
    assert info["destination_major"] == 17
    assert info["dump_client_major"] == 17
    assert info["restore_client_major"] == 17
    assert info["initial_migration_forward"] is True


def test_assert_initial_migration_forward_rejects_reverse_17_to_16():
    with pytest.raises(RehearsalSafetyError, match="only allows|initial migration"):
        assert_pg_clients_compatible(
            source_version="PostgreSQL 17.12",
            destination_version="16.16",
            dump_client_version="pg_dump (PostgreSQL) 17.12",
            restore_client_version="pg_restore (PostgreSQL) 17.12",
            allow_initial_migration_forward=True,
        )


def test_assert_initial_migration_forward_rejects_wrong_client_majors():
    with pytest.raises(RehearsalSafetyError, match="requires pg_dump and pg_restore major 17"):
        assert_pg_clients_compatible(
            source_version="16.16",
            destination_version="17.12",
            dump_client_version="pg_dump (PostgreSQL) 16.16",
            restore_client_version="pg_restore (PostgreSQL) 17.12",
            allow_initial_migration_forward=True,
        )
    with pytest.raises(RehearsalSafetyError, match="requires pg_dump and pg_restore major 17"):
        assert_pg_clients_compatible(
            source_version="16.16",
            destination_version="17.12",
            dump_client_version="pg_dump (PostgreSQL) 17.12",
            restore_client_version="pg_restore (PostgreSQL) 16.16",
            allow_initial_migration_forward=True,
        )


def test_assert_initial_migration_forward_rejects_other_cross_major_and_missing_restore():
    with pytest.raises(RehearsalSafetyError, match="only allows|initial migration"):
        assert_pg_clients_compatible(
            source_version="15.8",
            destination_version="16.6",
            dump_client_version="16.6",
            restore_client_version="16.6",
            allow_initial_migration_forward=True,
        )
    with pytest.raises(RehearsalSafetyError, match="requires restore client"):
        assert_pg_clients_compatible(
            source_version="16.16",
            destination_version="17.12",
            dump_client_version="pg_dump (PostgreSQL) 17.12",
            allow_initial_migration_forward=True,
        )


def test_assert_16_to_17_still_blocked_without_initial_migration_flag():
    """#125/#126 same-major path must not gain a silent upgrade override."""
    with pytest.raises(RehearsalSafetyError, match="mismatch"):
        assert_pg_clients_compatible(
            source_version="PostgreSQL 16.16",
            destination_version="17.12",
            dump_client_version="pg_dump (PostgreSQL) 17.12",
            restore_client_version="pg_restore (PostgreSQL) 17.12",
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
    DisposableIdentity(
        container_name="kpulla6_127_src_abcd1234",
        database_name="kpulla6_127_src_db",
        owner_user="kpulla6_127_owner",
        host="127.0.0.1",
        port="15441",
        label="source",
        owned_prefix="kpulla6_127_",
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
    with pytest.raises(RehearsalSafetyError, match="kpulla6_127_"):
        DisposableIdentity(
            container_name="kpulla6_124_src_abcd1234",
            database_name="kpulla6_127_src_db",
            owner_user="kpulla6_127_owner",
            host="127.0.0.1",
            port="15441",
            label="source",
            owned_prefix="kpulla6_127_",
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
