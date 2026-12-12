"""Unit seams for #125 Supabase backup prepare helpers (no Docker, no live DB)."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "acceptance"))

from supabase_backup_prepare_lib import (  # noqa: E402
    PREPARED_STATUS,
    BackupPrepareError,
    DisposableVerifierIdentity,
    assert_public_schema_is_app_only,
    backup_role_grant_sql,
    compare_prepare_evidence,
    create_prepare_artifact_dir,
    redact_secrets,
    resolve_supabase_backup_source,
    write_prepare_manifest,
)
from supabase_rehearsal_lib import assert_pg_clients_compatible  # noqa: E402


def test_prepared_status_is_not_completed_backup_set():
    assert PREPARED_STATUS == "prepared_not_completed_set"
    assert "completed" not in PREPARED_STATUS or "not_completed" in PREPARED_STATUS
    assert PREPARED_STATUS != "completed_backup_set"


def test_resolve_supabase_backup_source_ignores_app_selector_and_sqlite(tmp_path):
    ca = tmp_path / "ca.crt"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    env = {
        "KPULLA6_DB_TARGET": "local",
        "DJANGO_TEST_USE_SQLITE": "1",
        "KPULLA6_LOCAL_DB_NAME": "local_db",
        "KPULLA6_LOCAL_DB_USER": "local_user",
        "KPULLA6_LOCAL_DB_PASSWORD": "local-secret",
        "KPULLA6_LOCAL_DB_HOST": "127.0.0.1",
        "KPULLA6_LOCAL_DB_PORT": "5432",
        "KPULLA6_SUPABASE_DB_NAME": "postgres",
        "KPULLA6_SUPABASE_DB_USER": "kpulla6_runtime",
        "KPULLA6_SUPABASE_DB_PASSWORD": "cloud-secret",
        "KPULLA6_SUPABASE_DB_HOST": "db.example.supabase.co",
        "KPULLA6_SUPABASE_DB_PORT": "5432",
        "KPULLA6_SUPABASE_SSL_ROOT_CERT": str(ca),
    }
    source = resolve_supabase_backup_source(env)
    assert source.mode == "supabase_backup"
    assert source.name == "postgres"
    assert source.user == "kpulla6_runtime"
    assert source.host == "db.example.supabase.co"
    assert source.options["sslmode"] == "verify-full"
    assert source.options["gssencmode"] == "disable"
    assert source.options["sslrootcert"] == str(ca)
    assert source.password == "cloud-secret"


def test_resolve_supabase_backup_source_prefers_dedicated_backup_role(tmp_path):
    ca = tmp_path / "ca.crt"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    env = {
        "KPULLA6_SUPABASE_DB_NAME": "postgres",
        "KPULLA6_SUPABASE_DB_USER": "kpulla6_runtime",
        "KPULLA6_SUPABASE_DB_PASSWORD": "runtime-secret",
        "KPULLA6_SUPABASE_DB_HOST": "db.example.supabase.co",
        "KPULLA6_SUPABASE_DB_PORT": "5432",
        "KPULLA6_SUPABASE_SSL_ROOT_CERT": str(ca),
        "KPULLA6_SUPABASE_BACKUP_DB_USER": "kpulla6_backup",
        "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD": "backup-secret",
    }
    source = resolve_supabase_backup_source(env)
    assert source.user == "kpulla6_backup"
    assert source.password == "backup-secret"
    assert source.read_only_role is True


def test_resolve_supabase_backup_source_fails_closed_when_incomplete():
    with pytest.raises(BackupPrepareError, match="Incomplete|missing|No automatic fallback"):
        resolve_supabase_backup_source({"KPULLA6_DB_TARGET": "supabase"})


def test_disposable_verifier_identity_requires_125_prefix_and_loopback():
    DisposableVerifierIdentity(
        container_name="kpulla6_125_verify_abcd1234",
        database_name="kpulla6_125_verify_abcd1234",
        owner_user="kpulla6_125_own_abcd1234",
        host="127.0.0.1",
        port="15450",
        label="verifier",
    ).assert_owned()
    with pytest.raises(BackupPrepareError, match="kpulla6_125_"):
        DisposableVerifierIdentity(
            container_name="kpulla6_postgres",
            database_name="kpulla6_125_verify_x",
            owner_user="kpulla6_125_own_x",
            host="127.0.0.1",
            port="5432",
            label="verifier",
        ).assert_owned()
    with pytest.raises(BackupPrepareError, match="loopback"):
        DisposableVerifierIdentity(
            container_name="kpulla6_125_verify_abcd1234",
            database_name="kpulla6_125_verify_abcd1234",
            owner_user="kpulla6_125_own_abcd1234",
            host="10.0.0.2",
            port="5432",
            label="verifier",
        ).assert_owned()


def test_assert_public_schema_is_app_only_rejects_provider_objects():
    classified = assert_public_schema_is_app_only(
        public_tables=["auth_user", "transactions", "django_migrations"],
        schemas=["public", "pg_catalog", "information_schema", "auth", "storage"],
    )
    assert classified["excluded_provider"] == ["auth", "storage"]
    with pytest.raises(BackupPrepareError, match="unexpected|provider|managed"):
        assert_public_schema_is_app_only(
            public_tables=["auth_user", "supabase_migrations"],
            schemas=["public", "auth"],
        )
    with pytest.raises(BackupPrepareError, match="Unexpected non-public schema"):
        assert_public_schema_is_app_only(
            public_tables=["auth_user"],
            schemas=["public", "custom_extension_schema"],
        )


def test_backup_role_grant_sql_is_select_only():
    sql = backup_role_grant_sql("kpulla6_backup")
    grant_lines = [
        line for line in sql.splitlines() if line.strip().upper().startswith("GRANT")
    ]
    joined = "\n".join(grant_lines).upper()
    assert "SELECT" in joined
    assert "INSERT" not in joined
    assert "UPDATE" not in joined
    assert "DELETE" not in joined
    assert "CREATE" not in joined
    with pytest.raises(BackupPrepareError):
        backup_role_grant_sql("bad;drop")


def test_compare_prepare_evidence_requires_more_than_counts():
    source = {
        "transaction_count": 1,
        "cash_ledger_count": 2,
        "migration_names": ["cash.0001", "transactions.0001"],
        "cash_eur": "1000.00",
        "current_value": "1500.00",
        "fk_buy_settlement_txn_id": 7,
        "transactions_seq_last": 7,
        "aapl_price": "50.00",
    }
    good = dict(source)
    assert compare_prepare_evidence(source, good)["ok"] is True
    bad_value = dict(source, current_value="1499.00")
    with pytest.raises(BackupPrepareError, match="mismatch|verification"):
        compare_prepare_evidence(source, bad_value)
    # Matching counts alone must not pass when other fields diverge.
    counts_only_match = dict(
        source,
        cash_eur="999.00",
        current_value="1500.00",
    )
    with pytest.raises(BackupPrepareError, match="mismatch|verification"):
        compare_prepare_evidence(source, counts_only_match)


def test_artifact_dir_and_manifest_are_private_and_mark_prepared_not_completed(tmp_path):
    artifact_dir = create_prepare_artifact_dir(tmp_path, stamp="20260101_120000")
    mode = stat.S_IMODE(artifact_dir.stat().st_mode)
    assert mode == 0o700
    manifest_path = write_prepare_manifest(
        artifact_dir,
        {
            "status": PREPARED_STATUS,
            "completed_backup_set": False,
            "ready_for_replace": False,
            "phase": "prepare",
            "artifact_relpath": "backups/supabase-prepare/20260101_120000",
            "password": "must-not-appear",
            "dump_bytes": 1234,
        },
        secrets=["must-not-appear", "cloud-secret"],
    )
    mode_file = stat.S_IMODE(manifest_path.stat().st_mode)
    assert mode_file == 0o600
    payload = json.loads(manifest_path.read_text())
    assert payload["status"] == PREPARED_STATUS
    assert payload["completed_backup_set"] is False
    assert payload["ready_for_replace"] is False
    assert "must-not-appear" not in manifest_path.read_text()
    assert "cloud-secret" not in manifest_path.read_text()


def test_failed_manifest_never_publishes_prepared_status(tmp_path):
    artifact_dir = create_prepare_artifact_dir(tmp_path, stamp="20260101_130000")
    path = write_prepare_manifest(
        artifact_dir,
        {
            "status": "failed",
            "completed_backup_set": False,
            "ready_for_replace": False,
            "phase": "prepare",
            "error": "verification mismatch",
        },
        secrets=[],
    )
    payload = json.loads(path.read_text())
    assert payload["status"] == "failed"
    assert payload["status"] != PREPARED_STATUS


def test_redact_secrets_strips_passwords_from_text():
    text = redact_secrets(
        "pg_dump failed: password=cloud-secret PGPASSWORD=other",
        ["cloud-secret", "other"],
    )
    assert "cloud-secret" not in text
    assert "other" not in text
    assert "password=[REDACTED]" in text or "[REDACTED]" in text


def test_version_compat_reused_from_124():
    with pytest.raises(Exception, match="mismatch|incompatible"):
        assert_pg_clients_compatible(
            source_version="PostgreSQL 16.6",
            destination_version="15.8",
            dump_client_version="16.6",
        )
