"""Unit seams for #126 approved local-fallback replacement helpers."""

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
    create_prepare_artifact_dir,
    sha256_file,
    write_prepare_manifest,
)
from supabase_backup_replace_lib import (  # noqa: E402
    COMPLETED_STATUS,
    LEGACY_PG16_VOLUME,
    PG17_FALLBACK_VOLUME,
    RETENTION_LIMIT,
    ApprovalChallenge,
    BackupReplaceError,
    LocalFallbackDestination,
    assert_harness_cannot_target_production,
    assert_prepared_matches_destination_major,
    assert_production_volume_matches_major,
    build_approval_challenge,
    content_revision_fingerprint,
    create_completed_set_dir,
    list_completed_sets,
    load_prepared_artifact,
    parse_production_pgdata_volume,
    prune_completed_sets,
    resolve_completed_artifact_root,
    resolve_replace_client_image,
    verify_approval_response,
    write_completed_manifest,
)


def _dest(**overrides) -> LocalFallbackDestination:
    base = dict(
        container_id="a" * 64,
        container_name="kpulla6_postgres",
        database_name="portfolio_insight_kpulla6",
        owner_user="santhosh_admin",
        host="127.0.0.1",
        port="5432",
        volume_name="kpulla6_postgres_data",
        server_system_identifier="1234567890",
        database_oid="16384",
        compose_project="kpulla6",
        compose_service="postgres",
        harness_owned=False,
        pgdata_kind="named_volume",
    )
    base.update(overrides)
    return LocalFallbackDestination(**base)


def _harness_dest(**overrides) -> LocalFallbackDestination:
    return _dest(
        container_name="kpulla6_126_fb_abc",
        database_name="kpulla6_126_fb_abc",
        owner_user="kpulla6_126_own_abc",
        volume_name="tmpfs",
        harness_owned=True,
        compose_project="",
        compose_service="",
        pgdata_kind="tmpfs",
        **overrides,
    )


def _write_prepared(
    repo: Path,
    stamp: str = "20260101_120000",
    *,
    major: int = 16,
) -> Path:
    root = repo / "backups" / "supabase-prepare"
    root.mkdir(parents=True, exist_ok=True)
    stamp_dir = create_prepare_artifact_dir(root, stamp=stamp)
    dump = stamp_dir / "app_public.dump.sql"
    dump.write_text("-- synthetic dump\nCREATE TABLE public.t (id int);\n", encoding="utf-8")
    os.chmod(dump, 0o600)
    digest = sha256_file(dump)
    write_prepare_manifest(
        stamp_dir,
        {
            "status": PREPARED_STATUS,
            "completed_backup_set": False,
            "ready_for_replace": False,
            "phase": "prepare",
            "dump_sha256": digest,
            "compatibility": {
                "source_major": major,
                "destination_major": major,
                "client_major": major,
                "client_image": f"postgres:{major}",
            },
        },
        secrets=[],
    )
    return stamp_dir


def test_completed_root_rejects_escape(tmp_path):
    repo = tmp_path / "repo"
    (repo / "backups" / "supabase-completed").mkdir(parents=True)
    root = resolve_completed_artifact_root(repo, None)
    assert root == (repo / "backups" / "supabase-completed").resolve()
    with pytest.raises(BackupReplaceError, match="under backups/supabase-completed"):
        resolve_completed_artifact_root(repo, str(tmp_path / "escape"))


def test_load_prepared_artifact_happy_and_digest_mismatch(tmp_path):
    repo = tmp_path / "repo"
    stamp_dir = _write_prepared(repo)
    prepared = load_prepared_artifact(repo, stamp_dir)
    assert prepared.dump_sha256
    assert prepared.relpath.endswith("20260101_120000")

    # Tamper dump after manifest write.
    dump = stamp_dir / "app_public.dump.sql"
    dump.write_text("-- tampered\n", encoding="utf-8")
    os.chmod(dump, 0o600)
    with pytest.raises(BackupReplaceError, match="digest mismatch"):
        load_prepared_artifact(repo, stamp_dir)


def test_parse_production_pgdata_volume_exact_names_and_negatives():
    pg16_mounts = [
        {
            "Type": "volume",
            "Name": LEGACY_PG16_VOLUME,
            "Source": "/var/lib/docker/volumes/kpulla6_postgres_data/_data",
            "Destination": "/var/lib/postgresql/data",
        }
    ]
    name, kind = parse_production_pgdata_volume(mounts_json=pg16_mounts, tmpfs_json={})
    assert name == LEGACY_PG16_VOLUME
    assert kind == "named_volume"
    assert assert_production_volume_matches_major(
        volume_name=name, server_major=16
    )["expected_major"] == 16

    pg17_mounts = [
        {
            "Type": "volume",
            "Name": PG17_FALLBACK_VOLUME,
            "Destination": "/var/lib/postgresql/data",
        }
    ]
    name17, _ = parse_production_pgdata_volume(mounts_json=pg17_mounts)
    assert name17 == PG17_FALLBACK_VOLUME
    assert_production_volume_matches_major(volume_name=name17, server_major=17)

    # Substring / lookalike Names must not satisfy the exact volume class.
    with pytest.raises(BackupReplaceError, match="exactly"):
        parse_production_pgdata_volume(
            mounts_json=[
                {
                    "Type": "volume",
                    "Name": f"prefix_{LEGACY_PG16_VOLUME}_suffix",
                    "Destination": "/var/lib/postgresql/data",
                }
            ]
        )
    with pytest.raises(BackupReplaceError, match="bind-mounted|named volume"):
        parse_production_pgdata_volume(
            mounts_json=[
                {
                    "Type": "bind",
                    "Name": "",
                    "Source": "/tmp/data",
                    "Destination": "/var/lib/postgresql/data",
                }
            ]
        )
    with pytest.raises(BackupReplaceError, match="tmpfs"):
        parse_production_pgdata_volume(
            mounts_json=[],
            tmpfs_json={"/var/lib/postgresql/data": "rw"},
        )
    with pytest.raises(BackupReplaceError, match="mismatch|PostgreSQL 16 class"):
        assert_production_volume_matches_major(
            volume_name=LEGACY_PG16_VOLUME, server_major=17
        )
    with pytest.raises(BackupReplaceError, match="mismatch|PostgreSQL 17 class"):
        assert_production_volume_matches_major(
            volume_name=PG17_FALLBACK_VOLUME, server_major=16
        )

    # Production destination identity accepts either exact volume class.
    _dest(volume_name=LEGACY_PG16_VOLUME).assert_safe()
    _dest(volume_name=PG17_FALLBACK_VOLUME).assert_safe()
    with pytest.raises(BackupReplaceError, match="exact named volume"):
        _dest(volume_name="kpulla6_postgres_data_evil").assert_safe()


def test_prepared_major_gate_accepts_17_to_17_and_refuses_17_to_16(tmp_path):
    repo = tmp_path / "repo"
    prepared17 = load_prepared_artifact(repo, _write_prepared(repo, major=17))
    gate = assert_prepared_matches_destination_major(
        prepared17, destination_version="PostgreSQL 17.12"
    )
    assert gate["destination_major"] == 17
    assert gate["client_image"] == "postgres:17"
    assert resolve_replace_client_image("17.4") == "postgres:17"
    with pytest.raises(BackupReplaceError, match="incompatible with destination major 16"):
        assert_prepared_matches_destination_major(
            prepared17, destination_version="PostgreSQL 16.6"
        )
    prepared16 = load_prepared_artifact(
        repo, _write_prepared(repo, stamp="20260101_130000", major=16)
    )
    with pytest.raises(BackupReplaceError, match="incompatible with destination major 17"):
        assert_prepared_matches_destination_major(
            prepared16, destination_version="17.12"
        )


def test_load_prepared_rejects_symlink_and_wrong_status(tmp_path):
    repo = tmp_path / "repo"
    stamp_dir = _write_prepared(repo)
    link = repo / "backups" / "supabase-prepare" / "linky"
    link.symlink_to(stamp_dir)
    with pytest.raises(BackupReplaceError, match="symlink"):
        load_prepared_artifact(repo, link)

    manifest = json.loads((stamp_dir / "manifest.json").read_text())
    manifest["status"] = "failed"
    # rewrite by replacing file (manifest was O_EXCL)
    (stamp_dir / "manifest.json").unlink()
    (stamp_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    os.chmod(stamp_dir / "manifest.json", 0o600)
    with pytest.raises(BackupReplaceError, match="prepared_not_completed_set"):
        load_prepared_artifact(repo, stamp_dir)


def test_approval_challenge_binds_exact_token_and_rejects_stale(tmp_path):
    repo = tmp_path / "repo"
    prepared = load_prepared_artifact(repo, _write_prepared(repo))
    dest = _harness_dest()
    pre_counts = {"transactions": 1, "portfolios": 1}
    revision = content_revision_fingerprint(
        table_row_counts=pre_counts,
        table_row_digests={"transactions": "abc"},
        sequence_last_values={"transactions_id_seq": 1},
    )
    challenge = build_approval_challenge(
        prepared=prepared,
        local_backup_sha256="f" * 64,
        destination=dest,
        pre_counts=pre_counts,
        content_revision=revision,
    )
    assert isinstance(challenge, ApprovalChallenge)
    assert challenge.expected_response == f"REPLACE {dest.database_name} {'f' * 12}"
    verify_approval_response(challenge, challenge.expected_response)

    with pytest.raises(BackupReplaceError, match="unchanged"):
        verify_approval_response(challenge, "")
    with pytest.raises(BackupReplaceError, match="unchanged"):
        verify_approval_response(challenge, "yes")
    with pytest.raises(BackupReplaceError, match="unchanged"):
        verify_approval_response(
            challenge, f"REPLACE {dest.database_name} {'a' * 12}"
        )


def test_content_revision_changes_when_same_count_digest_changes():
    counts = {"transactions": 2}
    a = content_revision_fingerprint(
        table_row_counts=counts,
        table_row_digests={"transactions": "aaa"},
        sequence_last_values={"transactions_id_seq": 2},
    )
    b = content_revision_fingerprint(
        table_row_counts=counts,
        table_row_digests={"transactions": "bbb"},
        sequence_last_values={"transactions_id_seq": 2},
    )
    assert a != b


def test_harness_cannot_target_compose_postgres():
    with pytest.raises(BackupReplaceError, match="owned kpulla6_126_"):
        assert_harness_cannot_target_production(
            harness_enabled=True,
            destination=_dest(harness_owned=True),
        )
    with pytest.raises(BackupReplaceError, match="refuses non-harness"):
        assert_harness_cannot_target_production(
            harness_enabled=True,
            destination=_dest(),
        )
    assert_harness_cannot_target_production(
        harness_enabled=True,
        destination=_harness_dest(),
    )
    assert_harness_cannot_target_production(
        harness_enabled=False,
        destination=_dest(),
    )


def test_retention_keeps_latest_three_and_skips_incomplete(tmp_path):
    repo = tmp_path / "repo"
    root = resolve_completed_artifact_root(repo, None)
    times = [
        ("20260101_010000", "2026-01-01T01:00:00+00:00"),
        ("20260101_020000", "2026-01-01T02:00:00+00:00"),
        ("20260101_030000", "2026-01-01T03:00:00+00:00"),
        ("20260101_040000", "2026-01-01T04:00:00+00:00"),
        ("20260101_050000", "2026-01-01T05:00:00+00:00"),
    ]
    for stamp, success in times:
        set_dir = create_completed_set_dir(root, stamp=stamp)
        write_completed_manifest(
            set_dir,
            {
                "status": COMPLETED_STATUS,
                "completed_backup_set": True,
                "success_time_utc": success,
                "cloud_dump_sha256": "c" * 64,
                "local_pre_sha256": "l" * 64,
            },
            secrets=[],
        )
    incomplete = create_completed_set_dir(root, stamp="20260101_000000")
    (incomplete / "INCOMPLETE").write_text("failed mid-flight\n", encoding="utf-8")
    write_completed_manifest(
        incomplete,
        {
            "status": "failed",
            "completed_backup_set": False,
            "success_time_utc": "",
            "cloud_dump_sha256": "c" * 64,
            "local_pre_sha256": "l" * 64,
        },
        secrets=[],
    )

    listed = list_completed_sets(root)
    assert len(listed) == 5
    assert RETENTION_LIMIT == 3
    result = prune_completed_sets(root, keep=RETENTION_LIMIT)
    assert result["pruned"] == ["20260101_010000", "20260101_020000"]
    assert result["kept"] == ["20260101_030000", "20260101_040000", "20260101_050000"]
    assert result["errors"] == []
    assert (root / "20260101_000000").exists()  # incomplete preserved
    assert not (root / "20260101_010000").exists()
    assert (root / "20260101_050000").exists()
    assert len(list_completed_sets(root)) == 3


def test_django_runserver_guard_refuses_any_checkout(tmp_path):
    from supabase_backup_replace_lib import (
        assert_no_running_kpulla6_django_backend,
        is_django_runserver_arg_line,
    )

    repo = tmp_path / "kpulla6"
    backend = repo / "backend"
    backend.mkdir(parents=True)
    other = tmp_path / "other-worktree" / "backend" / "manage.py"
    other.parent.mkdir(parents=True)
    other.write_text("# synthetic\n", encoding="utf-8")

    assert is_django_runserver_arg_line(
        f"{backend}/.venv/bin/python manage.py runserver 127.0.0.1:18099"
    )
    assert is_django_runserver_arg_line(
        f"python {other} runserver 0.0.0.0:8000"
    )
    assert not is_django_runserver_arg_line("python manage.py migrate")
    assert not is_django_runserver_arg_line("node server.js")
    assert not is_django_runserver_arg_line(
        "/bin/sh -c cd backend && .venv/bin/python3 manage.py runserver 0.0.0.0:8000"
    )

    # Any manage.py runserver refuses — including a different worktree path.
    with pytest.raises(BackupReplaceError, match="runserver"):
        assert_no_running_kpulla6_django_backend(
            repo,
            list_processes=lambda: [
                (99, f"python {other} runserver 127.0.0.1:18104")
            ],
        )
    with pytest.raises(BackupReplaceError, match="runserver"):
        assert_no_running_kpulla6_django_backend(
            repo,
            list_processes=lambda: [
                (98, "python manage.py runserver 127.0.0.1:18105")
            ],
        )
    with pytest.raises(BackupReplaceError, match="unable to inspect"):
        assert_no_running_kpulla6_django_backend(repo, list_processes=lambda: [])
    # Non-runserver Django commands are not treated as a live backend.
    assert_no_running_kpulla6_django_backend(
        repo,
        list_processes=lambda: [
            (1, "/sbin/launchd"),
            (2, "python manage.py migrate"),
            (3, "python manage.py test"),
        ],
    )


def test_rewrite_public_dump_preserves_copy_payload_and_quoted_public():
    from supabase_backup_replace_lib import rewrite_public_dump_to_schema

    schema = "kpulla6_126_incoming_abcd1234"
    dump = "\n".join(
        [
            "SET search_path = public, pg_catalog;",
            "CREATE TABLE public.cash_ledger_entries (id int, note text);",
            "COPY public.cash_ledger_entries (id, note) FROM stdin;",
            "1\tkeep public. schema and COPY public.foo; SELECT 1",
            "2\tSQL-like text: ALTER SCHEMA public RENAME TO x",
            "\\.",
            "ALTER TABLE ONLY public.cash_ledger_entries ADD CONSTRAINT c PRIMARY KEY (id);",
            "COMMENT ON COLUMN public.cash_ledger_entries.note IS 'mentions public. in quote';",
            "",
        ]
    )
    out = rewrite_public_dump_to_schema(dump, schema)
    assert f"SET search_path = {schema}, pg_catalog;" in out
    assert f"CREATE TABLE {schema}.cash_ledger_entries" in out
    assert f"COPY {schema}.cash_ledger_entries" in out
    assert "keep public. schema and COPY public.foo; SELECT 1" in out
    assert "ALTER SCHEMA public RENAME TO x" in out
    assert "public.cash_ledger_entries" not in out.split("COPY")[0]  # quals rewritten
    # Payload lines must retain literal public.
    payload = out.split("FROM stdin;")[1].split("\\.")[0]
    assert "public. schema" in payload
    assert "COPY public.foo" in payload
    assert f"COMMENT ON COLUMN {schema}.cash_ledger_entries.note IS 'mentions public. in quote'" in out


def test_rewrite_public_dump_refuses_unknown_statement_with_public():
    from supabase_backup_replace_lib import rewrite_public_dump_to_schema

    schema = "kpulla6_126_incoming_abcd1234"
    with pytest.raises(BackupReplaceError, match="unrecognized statement"):
        rewrite_public_dump_to_schema("WIDGET public.foo;\n", schema)


def test_prune_not_invoked_on_failed_attempt_leaves_last_good(tmp_path):
    repo = tmp_path / "repo"
    root = resolve_completed_artifact_root(repo, None)
    for i, stamp in enumerate(
        ["20260101_010000", "20260101_020000", "20260101_030000"], start=1
    ):
        set_dir = create_completed_set_dir(root, stamp=stamp)
        write_completed_manifest(
            set_dir,
            {
                "status": COMPLETED_STATUS,
                "completed_backup_set": True,
                "success_time_utc": f"2026-01-01T0{i}:00:00+00:00",
                "cloud_dump_sha256": "c" * 64,
                "local_pre_sha256": "l" * 64,
            },
            secrets=[],
        )
    # Simulate failed attempt directory that is NOT a completed set.
    failed = create_completed_set_dir(root, stamp="20260101_099999")
    (failed / "INCOMPLETE").write_text("approval declined\n", encoding="utf-8")
    # Do not prune on failure — last good sets remain.
    assert len(list_completed_sets(root)) == 3
    assert (root / "20260101_010000").exists()
