"""Unit seams for #125 fix-1 prepare helpers (no Docker, no live DB)."""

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
    assert_destination_has_no_provider_schema,
    assert_dump_excludes_provider_schemas,
    assert_prepare_versions_compatible,
    assert_public_schema_matches_django_app,
    backup_role_grant_sql,
    classify_source_schemas,
    compare_prepare_evidence,
    create_prepare_artifact_dir,
    expected_django_public_tables,
    operator_message,
    redact_secrets,
    resolve_prepare_artifact_root,
    resolve_prepare_client_image,
    resolve_supabase_backup_source,
    write_prepare_manifest,
)


def test_prepared_status_is_not_completed_backup_set():
    assert PREPARED_STATUS == "prepared_not_completed_set"
    assert "not_completed" in PREPARED_STATUS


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
    assert source.options["sslmode"] == "verify-full"
    assert source.options["gssencmode"] == "disable"


def test_resolve_prefers_dedicated_backup_role(tmp_path):
    ca = tmp_path / "ca.crt"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    source = resolve_supabase_backup_source(
        {
            "KPULLA6_SUPABASE_DB_NAME": "postgres",
            "KPULLA6_SUPABASE_DB_USER": "runtime",
            "KPULLA6_SUPABASE_DB_PASSWORD": "runtime-secret",
            "KPULLA6_SUPABASE_DB_HOST": "db.example.supabase.co",
            "KPULLA6_SUPABASE_DB_PORT": "5432",
            "KPULLA6_SUPABASE_SSL_ROOT_CERT": str(ca),
            "KPULLA6_SUPABASE_BACKUP_DB_USER": "kpulla6_backup",
            "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD": "backup-secret",
        }
    )
    assert source.user == "kpulla6_backup"
    assert source.read_only_role is True


def test_resolve_accepts_dotted_pooler_username(tmp_path):
    ca = tmp_path / "ca.crt"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    source = resolve_supabase_backup_source(
        {
            "KPULLA6_SUPABASE_DB_NAME": "postgres",
            "KPULLA6_SUPABASE_DB_USER": "kpulla6_runtime.abcdefghijklmnopqrst",
            "KPULLA6_SUPABASE_DB_PASSWORD": "runtime-secret",
            "KPULLA6_SUPABASE_DB_HOST": "aws-0-eu-central-1.pooler.supabase.com",
            "KPULLA6_SUPABASE_DB_PORT": "5432",
            "KPULLA6_SUPABASE_SSL_ROOT_CERT": str(ca),
            "KPULLA6_SUPABASE_BACKUP_DB_USER": "kpulla6_backup.abcdefghijklmnopqrst",
            "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD": "backup-secret",
        }
    )
    assert source.user == "kpulla6_backup.abcdefghijklmnopqrst"
    assert source.host.endswith("pooler.supabase.com")


def test_backup_endpoint_override_all_or_none(tmp_path):
    direct_ca = tmp_path / "direct-ca.crt"
    pooler_ca = tmp_path / "pooler-ca.crt"
    direct_ca.write_text("-----BEGIN CERTIFICATE-----\nDIRECT\n-----END CERTIFICATE-----\n")
    pooler_ca.write_text("-----BEGIN CERTIFICATE-----\nPOOLER\n-----END CERTIFICATE-----\n")
    base = {
        "KPULLA6_SUPABASE_DB_NAME": "postgres",
        "KPULLA6_SUPABASE_DB_USER": "kpulla6_runtime",
        "KPULLA6_SUPABASE_DB_PASSWORD": "runtime-secret",
        "KPULLA6_SUPABASE_DB_HOST": "db.abcdefghijklmnop.supabase.co",
        "KPULLA6_SUPABASE_DB_PORT": "5432",
        "KPULLA6_SUPABASE_SSL_ROOT_CERT": str(direct_ca),
    }
    with pytest.raises(BackupPrepareError, match="Incomplete backup endpoint override"):
        resolve_supabase_backup_source(
            {
                **base,
                "KPULLA6_SUPABASE_BACKUP_DB_HOST": "aws-0-eu-central-1.pooler.supabase.com",
                "KPULLA6_SUPABASE_BACKUP_DB_PORT": "5432",
            }
        )
    # Managed pooler requires paired dotted backup credentials (not Direct runtime).
    with pytest.raises(BackupPrepareError, match="explicit paired|role.project-ref"):
        resolve_supabase_backup_source(
            {
                **base,
                "KPULLA6_SUPABASE_BACKUP_DB_HOST": "aws-0-eu-central-1.pooler.supabase.com",
                "KPULLA6_SUPABASE_BACKUP_DB_PORT": "5432",
                "KPULLA6_SUPABASE_BACKUP_SSL_ROOT_CERT": str(pooler_ca),
            }
        )
    with pytest.raises(BackupPrepareError, match="port 5432"):
        resolve_supabase_backup_source(
            {
                **base,
                "KPULLA6_SUPABASE_BACKUP_DB_HOST": "aws-0-eu-central-1.pooler.supabase.com",
                "KPULLA6_SUPABASE_BACKUP_DB_PORT": "6543",
                "KPULLA6_SUPABASE_BACKUP_SSL_ROOT_CERT": str(pooler_ca),
                "KPULLA6_SUPABASE_BACKUP_DB_USER": "kpulla6_backup.abcdefghijklmnop",
                "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD": "backup-secret",
            }
        )
    with pytest.raises(BackupPrepareError, match="cross-project|project-ref"):
        resolve_supabase_backup_source(
            {
                **base,
                "KPULLA6_SUPABASE_BACKUP_DB_HOST": "aws-0-eu-central-1.pooler.supabase.com",
                "KPULLA6_SUPABASE_BACKUP_DB_PORT": "5432",
                "KPULLA6_SUPABASE_BACKUP_SSL_ROOT_CERT": str(pooler_ca),
                "KPULLA6_SUPABASE_BACKUP_DB_USER": "kpulla6_backup.otherprojectref01",
                "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD": "backup-secret",
            }
        )
    source = resolve_supabase_backup_source(
        {
            **base,
            "KPULLA6_SUPABASE_BACKUP_DB_HOST": "aws-0-eu-central-1.pooler.supabase.com",
            "KPULLA6_SUPABASE_BACKUP_DB_PORT": "5432",
            "KPULLA6_SUPABASE_BACKUP_SSL_ROOT_CERT": str(pooler_ca),
            "KPULLA6_SUPABASE_BACKUP_DB_USER": "kpulla6_backup.abcdefghijklmnop",
            "KPULLA6_SUPABASE_BACKUP_DB_PASSWORD": "backup-secret",
        }
    )
    assert source.host == "aws-0-eu-central-1.pooler.supabase.com"
    assert source.port == "5432"
    assert source.user == "kpulla6_backup.abcdefghijklmnop"
    assert source.options["sslrootcert"] == str(pooler_ca.resolve())
    assert source.options["backup_endpoint_override"] is True
    assert source.options["managed_session_pooler"] is True
    assert source.host != base["KPULLA6_SUPABASE_DB_HOST"]
    # Synthetic non-pooler aliases remain all-or-none only (no managed pooler gates).
    synth = resolve_supabase_backup_source(
        {
            **base,
            "KPULLA6_SUPABASE_BACKUP_DB_HOST": "db.kpulla6-127-recovery.test",
            "KPULLA6_SUPABASE_BACKUP_DB_PORT": "15432",
            "KPULLA6_SUPABASE_BACKUP_SSL_ROOT_CERT": str(pooler_ca),
        }
    )
    assert synth.host == "db.kpulla6-127-recovery.test"
    assert synth.port == "15432"
    assert synth.options.get("managed_session_pooler") is False


def test_resolve_fails_closed_when_incomplete():
    with pytest.raises(BackupPrepareError, match="Incomplete|missing"):
        resolve_supabase_backup_source({"KPULLA6_DB_TARGET": "supabase"})


def test_pgbouncer_admitted_only_with_exact_owner():
    expected = {"auth_user", "django_migrations", "transactions"}
    classified = classify_source_schemas(
        ["public", "auth", "pgbouncer"],
        schema_owners={"pgbouncer": "pgbouncer", "public": "postgres"},
    )
    assert "pgbouncer" in classified["excluded_provider"]
    assert_public_schema_matches_django_app(
        public_tables=sorted(expected),
        public_sequences=["transactions_id_seq"],
        schemas=["public", "auth", "pgbouncer"],
        expected_tables=expected,
        schema_owners={"pgbouncer": "pgbouncer"},
    )
    with pytest.raises(BackupPrepareError, match="requires owner"):
        classify_source_schemas(
            ["public", "pgbouncer"],
            schema_owners={"pgbouncer": "postgres"},
        )
    with pytest.raises(BackupPrepareError, match="looks like admitted"):
        classify_source_schemas(["public", "pgbouncer_evil"], schema_owners={})
    assert_destination_has_no_provider_schema(["public", "pg_catalog"])
    with pytest.raises(BackupPrepareError, match="provider schema"):
        assert_destination_has_no_provider_schema(["public", "pgbouncer"])
    assert_dump_excludes_provider_schemas("CREATE TABLE public.transactions (id int);\n")
    with pytest.raises(BackupPrepareError, match="provider schema"):
        assert_dump_excludes_provider_schemas("CREATE SCHEMA pgbouncer;\n")


def test_prepare_client_image_follows_verified_server_major():
    assert resolve_prepare_client_image("PostgreSQL 16.6") == "postgres:16"
    assert resolve_prepare_client_image("17.12") == "postgres:17"
    info = assert_prepare_versions_compatible(
        source_version="17.12",
        verifier_version="PostgreSQL 17.4",
        dump_client_version="pg_dump (PostgreSQL) 17.12",
    )
    assert info["client_image"] == "postgres:17"
    assert info["source_major"] == 17
    with pytest.raises(BackupPrepareError, match="unsupported|mismatch"):
        assert_prepare_versions_compatible(
            source_version="15.8",
            verifier_version="15.8",
            dump_client_version="pg_dump (PostgreSQL) 15.8",
        )
    with pytest.raises(BackupPrepareError, match="mismatch"):
        assert_prepare_versions_compatible(
            source_version="17.12",
            verifier_version="16.6",
            dump_client_version="pg_dump (PostgreSQL) 17.12",
        )


def test_resolve_rejects_symlink_ca(tmp_path):
    real = tmp_path / "ca.crt"
    real.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    link = tmp_path / "ca-link.crt"
    link.symlink_to(real)
    with pytest.raises(BackupPrepareError, match="symlink"):
        resolve_supabase_backup_source(
            {
                "KPULLA6_SUPABASE_DB_NAME": "postgres",
                "KPULLA6_SUPABASE_DB_USER": "u",
                "KPULLA6_SUPABASE_DB_PASSWORD": "p",
                "KPULLA6_SUPABASE_DB_HOST": "db.example.supabase.co",
                "KPULLA6_SUPABASE_DB_PORT": "5432",
                "KPULLA6_SUPABASE_SSL_ROOT_CERT": str(link),
            }
        )


def test_disposable_verifier_requires_captured_id_and_125_prefix():
    DisposableVerifierIdentity(
        container_id="a" * 64,
        container_name="kpulla6_125_verify_abcd1234",
        database_name="kpulla6_125_verify_abcd1234",
        owner_user="kpulla6_125_own_abcd1234",
        host="127.0.0.1",
        port="15450",
    ).assert_owned()
    with pytest.raises(BackupPrepareError, match="container id"):
        DisposableVerifierIdentity(
            container_id="short",
            container_name="kpulla6_125_verify_x",
            database_name="kpulla6_125_verify_x",
            owner_user="kpulla6_125_own_x",
            host="127.0.0.1",
            port="5432",
        ).assert_owned()
    with pytest.raises(BackupPrepareError, match="kpulla6_125_"):
        DisposableVerifierIdentity(
            container_id="a" * 64,
            container_name="kpulla6_postgres",
            database_name="kpulla6_125_verify_x",
            owner_user="kpulla6_125_own_x",
            host="127.0.0.1",
            port="5432",
        ).assert_owned()


def test_exact_django_inventory_rejects_unknown_and_missing():
    expected = {"auth_user", "django_migrations", "transactions"}
    assert_public_schema_matches_django_app(
        public_tables=sorted(expected),
        public_sequences=["transactions_id_seq"],
        schemas=["public", "auth", "storage"],
        expected_tables=expected,
    )
    with pytest.raises(BackupPrepareError, match="Unknown public"):
        assert_public_schema_matches_django_app(
            public_tables=["auth_user", "django_migrations", "transactions", "evil"],
            public_sequences=["transactions_id_seq"],
            schemas=["public"],
            expected_tables=expected,
        )
    with pytest.raises(BackupPrepareError, match="missing"):
        assert_public_schema_matches_django_app(
            public_tables=["auth_user", "django_migrations"],
            public_sequences=[],
            schemas=["public"],
            expected_tables=expected,
        )
    with pytest.raises(BackupPrepareError, match="views"):
        assert_public_schema_matches_django_app(
            public_tables=sorted(expected),
            public_sequences=["transactions_id_seq"],
            schemas=["public"],
            expected_tables=expected,
            public_views=["leak_view"],
        )
    with pytest.raises(BackupPrepareError, match="functions"):
        assert_public_schema_matches_django_app(
            public_tables=sorted(expected),
            public_sequences=["transactions_id_seq"],
            schemas=["public"],
            expected_tables=expected,
            public_functions=["leak_fn"],
        )


def test_dump_archive_scope_rejects_views_and_functions():
    from supabase_backup_prepare_lib import assert_dump_archive_is_app_table_scope

    assert_dump_archive_is_app_table_scope("CREATE TABLE public.transactions (id int);\n")
    with pytest.raises(BackupPrepareError, match="forbidden"):
        assert_dump_archive_is_app_table_scope("CREATE VIEW public.v AS SELECT 1;\n")
    with pytest.raises(BackupPrepareError, match="forbidden"):
        assert_dump_archive_is_app_table_scope(
            "CREATE FUNCTION public.f() RETURNS int AS $$ SELECT 1 $$ LANGUAGE sql;\n"
        )


def test_expected_django_public_tables_includes_migrations_and_m2m():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    os.environ["DJANGO_TEST_USE_SQLITE"] = "1"
    tables = expected_django_public_tables()
    assert "django_migrations" in tables
    assert "auth_user" in tables
    assert "transactions" in tables
    assert "auth_user_groups" in tables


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


def test_compare_prepare_evidence_is_generic_not_symbol_hardcoded():
    source = {
        "migration_names": ["cash.0001"],
        "table_row_counts": {"transactions": 1},
        "table_row_digests": {"transactions": "abc"},
        "cash_by_portfolio_currency": [[1, "EUR", "1000.00"]],
        "fk_linked_transaction_pairs": [[2, 1]],
        "sequence_last_values": {"transactions_id_seq": 1},
        "portfolio_valuations": [[1, "EUR", "1500.00", "2024-06-01"]],
        "valuation_as_of": "2024-06-01",
    }
    assert compare_prepare_evidence(source, dict(source))["ok"] is True
    with pytest.raises(BackupPrepareError, match="mismatch"):
        compare_prepare_evidence(
            source,
            dict(source, portfolio_valuations=[[1, "EUR", "1499.00", "2024-06-01"]]),
        )


def test_artifact_root_rejects_escape_and_stamp_is_private(tmp_path):
    # Simulate repo layout under tmp_path.
    repo = tmp_path / "repo"
    (repo / "backups" / "supabase-prepare").mkdir(parents=True)
    root = resolve_prepare_artifact_root(repo, None)
    assert root == (repo / "backups" / "supabase-prepare").resolve()
    with pytest.raises(BackupPrepareError, match="under backups/supabase-prepare"):
        resolve_prepare_artifact_root(repo, str(tmp_path / "escape"))
    stamp_dir = create_prepare_artifact_dir(root, stamp="20260101_120000")
    assert stat.S_IMODE(stamp_dir.stat().st_mode) == 0o700
    path = write_prepare_manifest(
        stamp_dir,
        {
            "status": PREPARED_STATUS,
            "completed_backup_set": False,
            "ready_for_replace": False,
            "phase": "prepare",
            "password": "must-not-appear",
            "dump_sha256": "abc",
        },
        secrets=["must-not-appear"],
    )
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "must-not-appear" not in path.read_text()
    assert json.loads(path.read_text())["status"] == PREPARED_STATUS


def test_failed_manifest_never_publishes_prepared(tmp_path):
    repo = tmp_path / "repo"
    root = repo / "backups" / "supabase-prepare"
    root.mkdir(parents=True)
    stamp_dir = create_prepare_artifact_dir(root, stamp="20260101_130000")
    path = write_prepare_manifest(
        stamp_dir,
        {
            "status": "failed",
            "completed_backup_set": False,
            "ready_for_replace": False,
            "phase": "prepare",
            "error": "verification mismatch",
        },
        secrets=[],
    )
    assert json.loads(path.read_text())["status"] != PREPARED_STATUS


def test_operator_message_hides_raw_exceptions():
    assert "secret" not in operator_message(
        BackupPrepareError("boom secret"), secrets=["secret"]
    )
    assert "traceback" not in operator_message(RuntimeError("pg_dump stderr boom"), secrets=[]).lower()
    assert operator_message(RuntimeError("x"), secrets=[]) == (
        "prepare aborted (see private artifact manifest if present)"
    )


def test_redact_secrets_strips_passwords():
    text = redact_secrets("password=cloud-secret PGPASSWORD=other", ["cloud-secret", "other"])
    assert "cloud-secret" not in text
    assert "other" not in text
