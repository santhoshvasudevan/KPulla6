# Prepare a verified Supabase recovery backup (no local replace)

Operator command for **#125**: build and verify a private Supabase recovery dump without replacing the local Docker fallback. Local replacement, three-set retention, and prune belong to **#126** and are not performed here.

## Prerequisites

- `#123` Supabase connection fields available locally (`KPULLA6_SUPABASE_*` + readable CA).
- `#124` setup/roles guidance followed for a dedicated runtime role; prefer a **separate read-only backup role** for prepare dumps.
- Docker available (disposable verifier + `pg_dump` client image `postgres:16`).
- PostgreSQL major versions compatible across source, verifier, and `pg_dump` (same conservative rule as `#124`).

## What `make backup-supabase` does

1. Resolves the dump **source explicitly as Supabase** from `KPULLA6_SUPABASE_*` (and optional backup-role overrides). It **ignores** `KPULLA6_DB_TARGET` and `DJANGO_TEST_USE_SQLITE`. Incomplete/invalid config fails closed; there is no fallback to local.
2. Forces driver-effective `sslmode=verify-full`, `gssencmode=disable`, and a readable CA. Never prints passwords or connection URLs.
3. Inventories schemas: dumps **`public` only**. Provider/managed schemas (for example `auth`, `storage`, `supabase_*`) are excluded. Unexpected provider tables in `public`, or unexpected non-public/non-provider schemas, stop prepare.
4. Takes a read-only / `REPEATABLE READ` source snapshot, writes a private dump under `backups/supabase-prepare/<stamp>/` (directory `0700`, files `0600`, gitignored).
5. Starts an owned disposable verifier (`kpulla6_125_*`, loopback, tmpfs — never Compose `kpulla6_postgres` or app volumes), checks version compatibility, restores the dump, and compares evidence beyond counts (migrations, FK relationship, sequences, cash total, representative portfolio current value under cached prices).
6. Writes `manifest.json` with status **`prepared_not_completed_set`**, `completed_backup_set: false`, `ready_for_replace: false`, plus a minimal handoff block for `#126`.
7. Removes only the owned verifier container. Does **not** prune prior artifacts, does **not** replace local, does **not** start Compose postgres.

Interrupted or failed runs write `status: failed` (or an `INCOMPLETE` marker) and **never** publish prepared status.

## Read-only backup identity

Recommended (separate from the Django runtime role):

```bash
# KPULLA6_SUPABASE_BACKUP_DB_USER=kpulla6_backup
# KPULLA6_SUPABASE_BACKUP_DB_PASSWORD=   # private only
```

Grant shape (SELECT-only; no INSERT/UPDATE/DELETE/CREATE; no managed-schema access) — see `scripts/acceptance/supabase_backup_prepare_lib.backup_role_grant_sql`. Justify CONNECT + USAGE + SELECT on `public` tables/sequences so `pg_dump --schema=public` can run without elevating the runtime role.

If the dedicated backup user is omitted, prepare uses `KPULLA6_SUPABASE_DB_USER` under a forced read-only session. Prefer the dedicated role in real use.

## Run

```bash
make backup-supabase
```

Credential-safe stdout reports relative artifact path and `prepared_not_completed_set`. Artifacts live under ignored `backups/supabase-prepare/` (not a completed retention set).

## Explicit limitations

- Not a completed backup set; `#126` owns approval, local replacement, and three-set retention/prune.
- Does not migrate data to Supabase, cut over the app (`#127`), or change frontend/schema.
- Does not use live market-data providers during verification.
- Synthetic acceptance uses disposable TLS PostgreSQL only — never a real project, never host `.env` secrets in tests (`KPULLA6_SUPABASE_BACKUP_SKIP_DOTENV=1`).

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
