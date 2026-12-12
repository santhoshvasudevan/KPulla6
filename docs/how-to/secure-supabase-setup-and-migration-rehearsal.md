# Secure Supabase setup and migration rehearsal

Owner-facing checklist for trying Supabase as KPulla6's PostgreSQL while Django stays on the Mac. This guide does **not** authorize live provisioning, live migration, or cutover.

## Use this when

- You have `#123` target selection (`KPULLA6_DB_TARGET`) available locally.
- You want a secure setup plan and a **synthetic** dump/restore rehearsal before any real cloud work.
- You are **not** yet running `#125`/`#126` backup retention or `#127` cutover.

## Authorization boundaries (read first)

Two later steps need **separate, explicit** owner authorization. Completing this guide is not enough.

1. **Real migration authorization** — copying the live local portfolio database into a provisioned Supabase project (counts, cash, and portfolio totals under cached inputs). Deferred; not this ticket.
2. **Cutover authorization (`#127`)** — switching the running app (`KPULLA6_DB_TARGET=supabase`) after verified import. Deferred; not this ticket.

Until both exist, keep the **legacy/unset** selector (ordinary local Docker via `DATABASE_URL` / `POSTGRES_*`) and treat any cloud project as empty trial infrastructure only.

## Official documentation checked (public pages)

Rechecked while writing this guide (no login or cloud account actions):

| Topic | Official page |
|-------|----------------|
| Direct vs session/transaction pooler, IPv4/IPv6 | [Connect to your database](https://supabase.com/docs/guides/database/connecting-to-postgres) |
| SSL enforcement + `verify-full` | [Postgres SSL Enforcement](https://supabase.com/docs/guides/platform/ssl-enforcement) |
| Disable Data API | [Securing your API](https://supabase.com/docs/guides/api/securing-your-api) § Disable the Data API |
| Network restrictions (optional later) | [Network Restrictions](https://supabase.com/docs/guides/platform/network-restrictions) |
| Provider backups (context); KPulla6 prepare workflow | [Prepare a verified Supabase recovery backup](supabase-backup-prepare.md) · [Database Backups](https://supabase.com/docs/guides/platform/backups) |

**Unverified without a live project (do not assume):** exact dashboard labels after UI moves, your project's Postgres minor version, whether your Mac path is IPv4-only today, and whether the IPv4 add-on is enabled. Confirm those during authorized provisioning.

## Empty project vs moving existing records

| Situation | What to do |
|-----------|------------|
| **Empty Django setup** | Create the Supabase project, configure `#123` vars, run Django migrations on the **selected** target only after you intentionally point at it. Schema comes only from Django migrations — never from the Table Editor. |
| **Moving existing app records** | Preserve the local original throughout the trial. Take a consistent snapshot (`pg_dump` of Django-managed application schema including `django_migrations`, relationships, and sequences). Restore into Supabase. Verify against an independent oracle. Outstanding migrations apply **deliberately after** import verification. |

Never manually recreate application tables. Never ingest provider-managed schemas (`auth`, `storage`, Realtime, etc.) into Docker or vice versa.

## Setup checklist (cloud console — when authorized)

1. **Project + region** — choose a region close to the Mac; record the project ref (not secrets).
2. **Account MFA** — enable MFA on the Supabase account that owns the project.
3. **Strong unique database password** — store only in private backend config (see credentials below). Dashboard will not show the password again after creation.
4. **Endpoint for persistent Django on a Mac**
   - Prefer **direct** `db.<project-ref>.supabase.co:5432` when the Mac/network can reach the project's IP version (direct is IPv6 by default; IPv4 add-on swaps to IPv4 — not dual-stack).
   - If the Mac is **IPv4-only** without the add-on, use the **shared pooler in session mode** (`…pooler.supabase.com:5432`, username form `role.<project-ref>`).
   - **Do not** use **transaction** pooling for this persistent Django process unless you have an explicit compatibility plan (prepared statements / session state limitations).
   - Use **direct** for `pg_dump` / restore / migrations when possible (official guidance for native Postgres tools).
5. **CA + SSL** — download the project CA from Database Settings → SSL Configuration. Enforce SSL on the server. KPulla6 `#123` forces driver `sslmode=verify-full` and `gssencmode=disable` with `KPULLA6_SUPABASE_SSL_ROOT_CERT` pointing at a readable CA file. `require` alone is not enough (encrypts without verifying the server).
6. **Data API off** — Integrations → Data API → turn **Enable Data API** off. KPulla6 uses Django APIs only; PostgREST must not expose portfolio tables.
7. **Roles** — create a dedicated **runtime** role for Django (DML on application tables/sequences only). Keep **owner/migration** credentials separate. After migrations that create new tables, apply bounded grants (see below) so the runtime role keeps access. The app process must never use the owner password.
8. **No initial IP allowlist** — accepted for this trial. That leaves a reachable PostgreSQL endpoint: authentication is “credential holder”, not “Django executable”. Anyone or any process with the password can connect. Network restrictions remain optional later hardening ([docs](https://supabase.com/docs/guides/platform/network-restrictions)).
9. **VPN / network diagnosis** — if connect fails: check IPv4 vs IPv6, VPN split tunneling, DNS for `db.` vs `pooler.`, SSL CA path, and whether SSL enforcement is on. Prefer session pooler on IPv4-only networks before changing app code.

## Redacted `#123` settings example

Store in private `.env` (never commit, never paste into issues/chat). Restart Django after any selector or credential change.

**Keep running on local until cutover is authorized** — prefer the legacy/unset selector (no `KPULLA6_DB_TARGET`, or empty/`legacy`) so existing `DATABASE_URL` / `POSTGRES_*` keep working. Do **not** set `KPULLA6_DB_TARGET=local` unless you also set all five `KPULLA6_LOCAL_DB_*` fields.

```bash
# Selector — leave unset/legacy until cutover (#127) is explicitly authorized
# KPULLA6_DB_TARGET=

# Prepared for a future authorized supabase trial (values redacted).
# Normal runtime .env should use the dedicated runtime role only — never the owner.
# KPULLA6_DB_TARGET=supabase
# KPULLA6_SUPABASE_DB_NAME=postgres
# KPULLA6_SUPABASE_DB_USER=kpulla6_runtime
# KPULLA6_SUPABASE_DB_PASSWORD=  # private only
# KPULLA6_SUPABASE_DB_HOST=db.YOUR_PROJECT_REF.supabase.co   # or session pooler host
# KPULLA6_SUPABASE_DB_PORT=5432
# KPULLA6_SUPABASE_SSL_ROOT_CERT=/absolute/path/to/prod-ca-2021.crt
```

Credential-safe banners print mode/host/port/name/user/sslmode — never passwords or full URLs.

### Owner migrations vs runtime app start

- Run **schema migrations** as a **separately invoked** one-off with owner/migration credentials (for example a temporary shell env or a private one-off env file). Do **not** put owner credentials in the normal runtime `.env`.
- After migrations and grants succeed, start the app with the **runtime** role via `make backend` (runtime user in `KPULLA6_SUPABASE_DB_*` / selected target).
- `make dev` and `make refresh` both run **migrate first**. Do **not** use them while the selected target is configured with the runtime role if pending DDL remains — migrate would fail or tempt you to put owner credentials into the runtime env. This ticket does not change that Make behavior; use one-off owner migrate, then `make backend` with runtime.

## Bounded post-migration grants (runtime role)

**Stop condition:** before any `GRANT … ON ALL TABLES IN SCHEMA public` (or matching `ALTER DEFAULT PRIVILEGES`), inventory `public` as the **verified migration owner**. Proceed with the blanket form below only when that inventory shows **only** KPulla6 application objects. If provider-managed objects, extensions, or unknown tables share `public`, **stop** and grant only an explicitly reviewed list of application tables/sequences — never blanket grants across shared/provider schemas.

When the inventory is clean, run as the migration owner (not the runtime role):

```sql
-- Replace kpulla6_runtime with your dedicated runtime role.
GRANT CONNECT ON DATABASE postgres TO kpulla6_runtime;
GRANT USAGE ON SCHEMA public TO kpulla6_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO kpulla6_runtime;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO kpulla6_runtime;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO kpulla6_runtime;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO kpulla6_runtime;
```

This does **not** grant `CREATE`, role admin, or managed-schema access. The synthetic harness regenerates the same shape via `scripts/acceptance/supabase_rehearsal_lib.runtime_grant_sql`.

## PostgreSQL version compatibility and safe stop

Before any real dump/restore:

1. Record source, destination, `pg_dump`, and restore-client (`psql` / `pg_restore`) **major** versions.
2. If majors differ, or a client major does not match the servers — **stop**. Do not restore. Do not recreate the local Docker volume to “match” a newer cloud major as part of this trial.
3. Engine upgrades are a separate approved operation.

Synthetic proof: `test_version_mismatch_stops_before_restore_mutation` refuses restore when destination is Postgres 15 and source is 16.

## Consistent snapshot / no-write window (plan)

For a future authorized migration:

1. `make backup-db` and `make db-safety-check` on local (private `backups/`; not git).
2. Stop writers (stop Django / refresh) or use a documented consistent-snapshot procedure so local and import cannot diverge mid-copy.
3. `pg_dump` **application schema only** (Django `public` tables including `django_migrations`). Exclude provider-managed schemas.
4. Restore into the empty application area on Supabase with owner/migration credentials.
5. Apply bounded runtime grants (inventory gate above); confirm the app would use the runtime role only.
6. Verify with an independent oracle (row counts, cash per account, representative portfolio summary under the **same cached** prices/FX — no live market calls), using the **runtime** identity.
7. Keep the local original untouched for the whole trial.
8. Rollback = remain on local/legacy selector; do not delete local data to “make room” for an unverified cloud copy.

Private backup artifacts stay under ignored paths (`backups/`, `tmp/`). Validate dump size/contents before restore. Never store real credentials in dumps committed to git.

## Private owner verification checklist (not a live script)

Use privately when you have separate authorization for real work. Do not paste secrets or live totals into git/issues.

- [ ] MFA on; Data API off; SSL enforced; CA path set for `verify-full`.
- [ ] Endpoint chosen: direct (IPv6/add-on) or session pooler (IPv4-only) — not transaction pooler for Django.
- [ ] Source / destination / `pg_dump` / restore-client majors recorded and matched.
- [ ] Local backup + safety-check recorded; no-write window held during copy.
- [ ] Dump is application-schema only; managed schemas excluded.
- [ ] `public` inventory is app-only **or** grants are explicitly scoped — no blanket shared-schema grants.
- [ ] One-off owner migrate/grants done; normal `.env` still uses **runtime** only.
- [ ] App started with `make backend` as runtime; `current_user` / DB name match the intended non-owner target.
- [ ] Oracle: transaction counts, cash balances, representative summary vs independent cached inputs.
- [ ] Local original retained; cutover (`#127`) still separately authorized.

## Synthetic acceptance harness (run anytime)

Proves dump/restore, role separation, managed-schema exclusion, sequences/FKs, and summary oracle on **owned disposable** Postgres only — including Django portfolio summary under **runtime** credentials with `current_user` / `current_database` identity checks.

```bash
cd backend
# Uses docker tmpfs containers named kpulla6_124_*; never Compose kpulla6_postgres
.venv/bin/python -m pytest \
  tests/test_supabase_rehearsal_lib.py \
  tests/test_supabase_migration_rehearsal.py -q
```

Or: `./scripts/acceptance/run_supabase_migration_rehearsal.sh -q`

Observed synthetic oracle (fixed fixture): EUR cash `1000.00`, AAPL `10 × 50.00`, portfolio current value `1500.00`, one transaction, two cash ledger rows. Runtime can `SELECT`/`UPDATE` app data and use sequences; runtime cannot `CREATE TABLE` / `CREATE ROLE` or read `supabase_managed_sentinel` (`InsufficientPrivilege`). Version mismatch aborts before restore. Source app row counts and migration history are unchanged across dump (archive invariance); a later deliberate synthetic runtime write on source is separate from that archive check.

Helpers: `scripts/acceptance/supabase_rehearsal_lib.py`.

## Future Django host move

If Django later leaves the Mac, re-evaluate endpoint choice (direct vs session pooler vs IPv4 add-on), connection pooling, SSL CA distribution, and secret storage for that host. Do not treat Mac session-pooler choices as automatically correct for a new network.

## Verify

- [ ] Guide read; both authorization boundaries understood.
- [ ] Synthetic pytest above passed on this machine.
- [ ] No live Supabase project required for this ticket.
- [ ] Local Compose database not used by the harness.

## Related

- [Database target selection](../database.md) (`#123`)
- [Environment variables](../reference/environment-variables.md)
- [Back up and restore (local)](backup-restore-database.md)
- [Data safety](../data-safety.md)
- Parent design: GitHub `#121` · this ticket `#124` · cutover `#127`
