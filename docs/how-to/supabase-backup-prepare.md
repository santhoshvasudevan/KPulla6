# Prepare a verified Supabase recovery backup (no local replace)

Operator command for **#125**: build and verify a private Supabase recovery dump without replacing the local Docker fallback. Local replacement, three-set retention, and prune belong to **#126** — see [Replace the local fallback from a verified prepare artifact](supabase-backup-replace.md) (`make backup-supabase REPLACE_PREPARED=…`).

## Prerequisites

- `#123` Supabase connection fields available locally (`KPULLA6_SUPABASE_*` + readable **normal-file** CA; symlinked CA paths are rejected).
- `#124` setup/roles guidance; prefer a **separate read-only backup role** for prepare dumps.
- Docker available (disposable verifier + allowlisted `pg_dump` client image). Client/verifier image is chosen from the **verified source major** (`postgres:16` or `postgres:17` only — no free-form override). Source, verifier, and client majors must match (same conservative rule as `#124`). The verifier readiness probe is authenticated `SELECT 1` on the owned published loopback TCP port (not socket-only `pg_isready` inside the container).
- Ordinary DNS reachability from the dump client to the Supabase host (no host-gateway rewriting of cloud names).

## What `make backup-supabase` does

1. Resolves the dump **source explicitly as Supabase** from `KPULLA6_SUPABASE_*` (and optional backup-role / backup-endpoint overrides). It **ignores** `KPULLA6_DB_TARGET` and `DJANGO_TEST_USE_SQLITE`. Incomplete/invalid config fails closed; there is no fallback to local.
2. Forces driver-effective `sslmode=verify-full`, `gssencmode=disable`, and a readable CA. Ambient libpq routing vars are cleared for the dump client. Never prints passwords, connection URLs, portfolio rows, or raw tool stderr.
3. Probes the source major, selects the allowlisted client/verifier image (`postgres:16` or `postgres:17`), then opens a **`REPEATABLE READ READ ONLY`** source transaction, verifies TLS via libpq, exports a snapshot (`pg_export_snapshot`), and keeps that exporter open while `pg_dump --snapshot=…` runs so dump + source evidence share one snapshot. Exporter, dump, and source Django valuation must use the **same** verified endpoint (do not mix Direct and session pooler in one run).
4. Before dump, enforces an **exact** Django application public-table inventory (managed models, auto-M2M, `django_migrations`, related sequences) and **refuses** unexpected public views/functions/foreign tables/procedures (because `pg_dump --schema=public` would include them). Provider/managed schemas may exist but are excluded. Exact non-public schema `pgbouncer` owned by role `pgbouncer` is admitted and excluded; wrong ownership or lookalikes stop.
5. Runs one real dump transport: `docker run --rm postgres:<major> pg_dump …` with ordinary DNS and a **single-file** CA mount (never the CA parent directory). Optional owned `kpulla6_125_*` Docker network is only for synthetic harness DNS. Archive text is checked for forbidden `CREATE VIEW` / `CREATE FUNCTION` / provider-schema leaks.
6. Starts an owned disposable verifier from the **captured container id** (`kpulla6_125_*`, loopback publish, tmpfs PGDATA — never Compose `kpulla6_postgres` or bind/app volumes) on the **same major** image, checks version compatibility, restores, refuses provider schemas on the verifier, and compares scoped digests (schema-qualified table counts/digests, migrations, cash by portfolio/currency, FK pairs, sequences, Django portfolio valuations under the **same pinned as-of date**). Table row digests are **canonical and collation-independent**: `SET LOCAL` pins UTC/`ISO`/`extra_float_digits=3`/`bytea_output=hex`, rows are ordered by UTF-8 bytes (not text collation), and fixed-width per-row SHA-256 hex (built-in `sha256(bytea)`, no pgcrypto) avoids delimiter ambiguity — so Session-pooler PG17 vs disposable verifier PG16/17 settings cannot false-mismatch identical data. Evidence checks are not weakened. Source Django valuation imports the exported snapshot (`SET TRANSACTION SNAPSHOT`) while the exporter stays open. Sparse/empty sides must agree; totals are not invented. Local archive paths, permissions (`0700`/`0600`), and prepare-only status gates are unchanged.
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

### Backup-only session pooler endpoint (optional)

When Django keeps **Direct** `KPULLA6_SUPABASE_DB_*` (reachable on the Mac) but Colima/dump clients need the **session pooler** (`…pooler.supabase.com:5432`, username `role.<project-ref>`), set **all three** backup-only overrides (all-or-none; partial sets fail closed):

| Variable | Purpose |
|----------|---------|
| `KPULLA6_SUPABASE_BACKUP_DB_HOST` | Backup/dump/exporter/valuation host (session pooler) |
| `KPULLA6_SUPABASE_BACKUP_DB_PORT` | Backup port (**must be `5432`** for managed `*.pooler.supabase.com`) |
| `KPULLA6_SUPABASE_BACKUP_SSL_ROOT_CERT` | CA for that endpoint (`verify-full`; no TLS downgrade) |

For managed `*.pooler.supabase.com` hosts, also set **paired** `KPULLA6_SUPABASE_BACKUP_DB_USER` / `_PASSWORD` in `role.<project-ref>` form. When Direct `KPULLA6_SUPABASE_DB_HOST` is `db.<project-ref>.supabase.co`, the pooler username suffix must match that ref — cross-project mismatches refuse **before** connect. Do **not** send Direct runtime credentials to the pooler. Synthetic non-pooler aliases (harness DNS) are not subject to the managed-pooler gates. Do **not** change Django’s selector or mix Direct + pooler inside one prepare run. Transaction pooler is unsupported for this dump path.

Optional harness-only knobs (not required for real Supabase DNS):

| Variable | Purpose |
|----------|---------|
| `KPULLA6_SUPABASE_BACKUP_STAMP` | Fixed `YYYYMMDD_HHMMSS` stamp |
| `KPULLA6_SUPABASE_BACKUP_DOCKER_NETWORK` | Owned `kpulla6_125_*` network for synthetic DNS |
| `KPULLA6_SUPABASE_BACKUP_DUMP_HOST` / `_DUMP_PORT` | Dump endpoint when Docker DNS uses alias:5432 |
| `KPULLA6_SUPABASE_BACKUP_HOSTADDR` | Loopback `hostaddr` for verify-full DNS-on-loopback harness |
| `KPULLA6_SUPABASE_BACKUP_POST_EXPORT_GATE` | Harness-only file gate after snapshot export (unset in production) |
| `KPULLA6_SUPABASE_BACKUP_SKIP_DOTENV` | Acceptance: do not load host `.env` |

## Explicit limitations

- Not a completed backup set; `#126` owns approval, local replacement, and three-set retention/prune via `REPLACE_PREPARED`.
- Does not migrate data to Supabase, cut over the app (`#127`), or change frontend/schema.
- Does not use live market-data providers during verification.
- Sequence values are non-MVCC; prepare records sequence observations on the snapshot session and fails closed if verifier restore disagrees. Concurrent `nextval` on the live source after export is outside the row snapshot.
- Synthetic acceptance uses disposable TLS PostgreSQL + Docker DNS only — never a real project, never host `.env` secrets in tests. Owned synthetic TLS/DNS models a session-style path; a managed Supabase pooler is **not** verified here.

## Verification (synthetic)

```bash
cd backend && DJANGO_TEST_USE_SQLITE=1 .venv/bin/python -m pytest \
  tests/test_supabase_backup_prepare_lib.py \
  tests/test_supabase_backup_prepare.py -q

# PG17→17 disposable prepare/replace recovery (fails loudly if docker/images missing):
./scripts/acceptance/run_supabase_pg17_recovery.sh -q
```

## Related

- [Secure Supabase setup and migration rehearsal](secure-supabase-setup-and-migration-rehearsal.md)
- [Database target selection](../database.md)
- [Make commands](../reference/make-commands.md)
- [Data safety](../data-safety.md)
