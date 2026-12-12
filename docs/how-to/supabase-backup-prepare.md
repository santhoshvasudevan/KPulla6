# Prepare a verified Supabase recovery backup (no local replace)

Operator command for **#125**: build and verify a private Supabase recovery dump without replacing the local Docker fallback. Local replacement, three-set retention, and prune belong to **#126** — see [Replace the local fallback from a verified prepare artifact](supabase-backup-replace.md) (`make backup-supabase REPLACE_PREPARED=…`).

## Prerequisites

- `#123` Supabase connection fields available locally (`KPULLA6_SUPABASE_*` + readable **normal-file** CA; symlinked CA paths are rejected).
- `#124` setup/roles guidance; prefer a **separate read-only backup role** for prepare dumps.
- Docker available (disposable verifier + `postgres:16` `pg_dump` client image). Client major must match source/verifier (same conservative rule as `#124`).
- Ordinary DNS reachability from the dump client to the Supabase host (no host-gateway rewriting of cloud names).

## What `make backup-supabase` does

1. Resolves the dump **source explicitly as Supabase** from `KPULLA6_SUPABASE_*` (and optional backup-role overrides). It **ignores** `KPULLA6_DB_TARGET` and `DJANGO_TEST_USE_SQLITE`. Incomplete/invalid config fails closed; there is no fallback to local.
2. Forces driver-effective `sslmode=verify-full`, `gssencmode=disable`, and a readable CA. Ambient libpq routing vars are cleared for the dump client. Never prints passwords, connection URLs, portfolio rows, or raw tool stderr.
3. Opens a **`REPEATABLE READ READ ONLY`** source transaction, verifies TLS via libpq, exports a snapshot (`pg_export_snapshot`), and keeps that exporter open while `pg_dump --snapshot=…` runs so dump + source evidence share one snapshot.
4. Before dump, enforces an **exact** Django application public-table inventory (managed models, auto-M2M, `django_migrations`, related sequences) and **refuses** unexpected public views/functions/foreign tables/procedures (because `pg_dump --schema=public` would include them). Provider/managed schemas may exist but are excluded.
5. Runs one real dump transport: `docker run --rm postgres:16 pg_dump …` with ordinary DNS and a **single-file** CA mount (never the CA parent directory). Optional owned `kpulla6_125_*` Docker network is only for synthetic harness DNS. Archive text is checked for forbidden `CREATE VIEW` / `CREATE FUNCTION` / etc.
6. Starts an owned disposable verifier from the **captured container id** (`kpulla6_125_*`, loopback publish, tmpfs PGDATA — never Compose `kpulla6_postgres` or bind/app volumes), checks version compatibility, restores, and compares scoped digests (schema-qualified table counts/digests, migrations, cash by portfolio/currency, FK pairs, sequences, Django portfolio valuations under the **same pinned as-of date**). Source Django valuation imports the exported snapshot (`SET TRANSACTION SNAPSHOT`) while the exporter stays open. Sparse/empty sides must agree; totals are not invented.
7. Writes `manifest.json` under `backups/supabase-prepare/<stamp>/` (stamp dir `0700`, files `0600`) with status **`prepared_not_completed_set`**, `completed_backup_set: false`, `ready_for_replace: false`, `dump_sha256`, and a minimal `#126` handoff. Artifact roots outside that private tree are rejected.
8. Removes only the captured owned verifier id after re-checking identity. Does **not** prune prior artifacts, replace local, or start Compose postgres.

Interrupted or failed runs write `status: failed` (or an `INCOMPLETE` marker) and **never** publish prepared status.

## Read-only backup identity

Recommended (separate from the Django runtime role):

```bash
# KPULLA6_SUPABASE_BACKUP_DB_USER=kpulla6_backup
# KPULLA6_SUPABASE_BACKUP_DB_PASSWORD=   # private only
```

Grant shape (SELECT-only): `scripts/acceptance/supabase_backup_prepare_lib.backup_role_grant_sql`. Justify CONNECT + USAGE + SELECT on `public` tables/sequences so snapshot + `pg_dump --schema=public` can run without elevating the runtime role.

If omitted, prepare uses `KPULLA6_SUPABASE_DB_USER` under a forced read-only session. Prefer the dedicated role in real use.

## Run

```bash
make backup-supabase
```

Credential-safe stdout reports relative artifact path and `prepared_not_completed_set`. Artifacts live under ignored `backups/supabase-prepare/`.

Optional harness-only knobs (not required for real Supabase DNS):

| Variable | Purpose |
|----------|---------|
| `KPULLA6_SUPABASE_BACKUP_STAMP` | Fixed `YYYYMMDD_HHMMSS` stamp |
| `KPULLA6_SUPABASE_BACKUP_DOCKER_NETWORK` | Owned `kpulla6_125_*` network for synthetic DNS |
| `KPULLA6_SUPABASE_BACKUP_DUMP_HOST` / `_DUMP_PORT` | Dump endpoint when Docker DNS uses alias:5432 |
| `KPULLA6_SUPABASE_BACKUP_HOSTADDR` | Loopback `hostaddr` for verify-full DNS names on published ports |
| `KPULLA6_SUPABASE_BACKUP_POST_EXPORT_GATE` | Harness-only file gate after snapshot export (unset in production) |
| `KPULLA6_SUPABASE_BACKUP_SKIP_DOTENV` | Acceptance: do not load host `.env` |

## Explicit limitations

- Not a completed backup set; `#126` owns approval, local replacement, and three-set retention/prune via `REPLACE_PREPARED`.
- Does not migrate data to Supabase, cut over the app (`#127`), or change frontend/schema.
- Does not use live market-data providers during verification.
- Sequence values are non-MVCC; prepare records sequence observations on the snapshot session and fails closed if verifier restore disagrees. Concurrent `nextval` on the live source after export is outside the row snapshot.
- Synthetic acceptance uses disposable TLS PostgreSQL + Docker DNS only — never a real project, never host `.env` secrets in tests.

## Verification (synthetic)

```bash
cd backend && DJANGO_TEST_USE_SQLITE=1 .venv/bin/python -m pytest \
  tests/test_supabase_backup_prepare_lib.py \
  tests/test_supabase_backup_prepare.py -q
```

## Related

- [Secure Supabase setup and migration rehearsal](secure-supabase-setup-and-migration-rehearsal.md)
- [Database target selection](../database.md)
- [Make commands](../reference/make-commands.md)
- [Data safety](../data-safety.md)
