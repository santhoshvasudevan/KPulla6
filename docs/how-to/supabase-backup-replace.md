# Replace the local fallback from a verified Supabase prepare artifact

Operator command for **#126**: after an explicit TTY approval, refresh the existing local Docker Compose PostgreSQL fallback from a verified `#125` prepare artifact, keep a recoverable pre-replacement local dump, publish one completed backup set, and retain only the latest **three** completed sets.

This ticket builds and rehearses the workflow. It does **not** authorize replacing any real local portfolio data.

## Prerequisites

- A successful `#125` prepare artifact under `backups/supabase-prepare/<stamp>/` with status `prepared_not_completed_set`, private permissions, and matching `dump_sha256`.
- Local Compose Postgres running (`kpulla6_postgres`) when operating for real. PGDATA must be the **exact** named volume at `/var/lib/postgresql/data`: legacy **`kpulla6_postgres_data`** (PostgreSQL 16) or separate **`kpulla6_postgres17_data`** (PostgreSQL 17). Verified server major must match that volume class before local dumps/writes. Prepared archive major must also match (16→16 or 17→17). Bind/tmpfs/unknown/lookalike volume names refuse. No automatic volume upgrade or reset; never reattach the PG16 volume to a PG17 engine; no free-form client-image override.
- A real TTY for intentional approval. Noninteractive `--yes` / env auto-approval is refused.
- No visible local Django `manage.py runserver` on this Mac (`make backend` / `make dev` / any checkout or worktree, any port or DB target). The Compose postgres volume is shared across KPulla6 worktrees, so replacement conservatively refuses **any** matching runserver even when it holds no database session between requests and even when launched from a different clone path. Stop with `make stop-backend` (or stop the runserver) before retrying. The guard inspects the host process table for typical Django runserver argv only; it does not use cwd/lsof classification, read process environments, or print command lines. If process discovery fails, replacement fails closed. Port-only checks are not used as an allow path.
- No admin sessions or other clients connected to the fallback database. Sessions are never force-terminated. Database idle checks remain in addition to the host Django process guard. After the committed `ALLOW_CONNECTIONS=false` fence, a backend that appears later still cannot open new DB sessions.
- No concurrent `make backup-supabase` prepare/replace (exclusive lock).

## What `make backup-supabase REPLACE_PREPARED=…` does

1. Ignores `KPULLA6_DB_TARGET` / SQLite / Supabase host credentials when choosing the **destination**. Destination is positively identified Compose `postgres` (`kpulla6_postgres`) or, in synthetic acceptance only, an owned `kpulla6_126_*` harness database.
2. Verifies the prepared artifact path (under `backups/supabase-prepare`, no symlinks, digest/format/status checks) and refuses prepared↔destination major mismatches using manifest `compatibility` majors + verified destination `SHOW server_version` (before any local dump).
3. Takes a private pre-replacement dump of the current local fallback (destination container tools) and records identity, counts, and a content revision fingerprint (distinguishes same-count changed data). Public, scratch, incoming, and outgoing SQL probes reuse the same canonical table-row digest helper as prepare (`scripts/acceptance/canonical_table_digest.py`): collation-independent byte order, pinned lossless type-output GUCs, built-in SHA-256 fixed-width row fingerprints (no pgcrypto), table identifiers validated before any COUNT/digest SQL; scope/count/FK/sequence/cash/valuation/Django-idle guards stay fully enforced.
4. Prints an approval challenge bound to the prepared dump digest, local-pre digest, destination identity, and pre-counts. Type the exact `REPLACE <database> <12-hex>` token. Empty/wrong/stale approval leaves local unchanged.
5. Re-checks idle sessions and content revision. Stages into an owned `kpulla6_126_incoming_*` schema via an owned scratch DB (schema rename + `pg_dump` — never rewriting COPY payloads), verifies against an independent scratch restore, then fences new connections with committed `ALLOW_CONNECTIONS=false` (never force-terminates sessions). Swaps `public` in **one transaction** via `ALTER SCHEMA` (PostgreSQL 16 cannot run `ALTER DATABASE RENAME` inside a transaction). Keeps the fence active through post-swap SQL verification (held owner connection) and durable completed publication; Django valuations reuse the already-verified scratch evidence when SQL digests and swap identity match. Late writers between staging/swap/manifest are refused. Retains the outgoing schema until publication; post-swap/manifest failures roll public back **under the fence**, then open connections only after confirmed old restore (or keep fenced with `recovery_journal.json` on uncertainty).
6. Publishes a completed set under `backups/supabase-completed/<stamp>/` containing **both** the cloud dump and the local-pre dump plus `manifest.json` (`completed_backup_set: true`). Opens the fence only after that durable accept, proves owner/app SQL login, then prunes only positively identified older completed sets down to three by `success_time_utc`. Publication success with incomplete outgoing cleanup is journaled separately and skips prune. Failed/incomplete attempts never evict last-good sets and never write to Supabase.

## Run

```bash
# 1) Prepare (default; does not replace local)
make backup-supabase

# 2) Review the prepare artifact, then replace only with explicit approval.
# REPLACE_PREPARED is exported via Make $(value …) into the process environment
# (no recursive Make $(shell …) expansion; not shell-quoted argv interpolation).
make backup-supabase REPLACE_PREPARED=backups/supabase-prepare/YYYYMMDD_HHMMSS
```

Credential-safe stdout reports relative completed-set path and retention kept/pruned stamps. Artifacts live under ignored `backups/`.

## Destination publish shape

Production pins Compose `kpulla6_postgres` by container/service/project labels, the **exact** PGDATA named volume (`kpulla6_postgres_data` or `kpulla6_postgres17_data`), and connects explicitly over `127.0.0.1` to the inspected published port. The repo `docker-compose.yml` already uses `5432:5432` (engine wildcard / empty HostIp) — that existing publication is accepted after socket-vs-TCP `system_identifier` + database OID proof on the captured container. Synthetic harness destinations still require an explicit loopback publish + tmpfs and never touch Compose.

## Staged PG17 Compose fallback

Repo `docker-compose.yml` now defaults the single Compose identity to **postgres:17** on exact Docker named volume **`kpulla6_postgres17_data`** (pinned with Compose `name:`). Daily `make db` / `docker compose` commands therefore select this PG17 fallback shape. This is **Compose staging only**: the new volume stays empty until Orcha separately starts it, initializes schema, takes the pre-replacement backup, and receives exact restore approval. Do **not** treat staging as evidence that live restore, `REPLACE_PREPARED`, or cutover has occurred. Django remains on Supabase until a separate app-selector restart. `#127` cutover remains separate.

`#126` production replace still pins **exact** Compose identity: service label `postgres`, container `kpulla6_postgres`, the expected Compose project, the inspected published host port, and the exact Docker named volume at `/var/lib/postgresql/data`. A side service named `postgres17` / container `kpulla6_postgres17` (or any other non-production name) is **not** an eligible `#126` destination. Temporary scratch/staged harness names (`kpulla6_125_*`, `kpulla6_126_*`, disposable rehearsal containers) are synthetic-only and likewise ineligible.

### Staged YAML shape (identity-preserving)

Same service / container / project / publish / credentials policy as the prior PG16 fallback; only engine + PGDATA volume class change:

```yaml
services:
  postgres:
    image: postgres:17
    container_name: kpulla6_postgres
    ports:
      - "5432:5432"
    volumes:
      - kpulla6_postgres17_data:/var/lib/postgresql/data
volumes:
  kpulla6_postgres17_data:
    name: kpulla6_postgres17_data
```

Never mount the legacy PG16 volume on a PG17 engine. Never delete either volume as part of activation or rollback. For this checkout, the preserved PG16 Docker volume Name is **`kpulla6_kpulla6_postgres_data`** (Compose project-prefixed Name for legacy key `kpulla6_postgres_data`).

### Operator activation sequence (Orcha-owned live steps)

Because service/container names must stay `postgres` / `kpulla6_postgres`, do **not** run duplicate active Compose identities with those names at once. Controlled stop → start of the staged PG17 identity is required:

1. **Preserve PG16.** Confirm `kpulla6_kpulla6_postgres_data` remains intact; take any separately approved local safety backups first. Leave last-good completed sets untouched.
2. **Stop the current Compose postgres identity** if it is still bound to the PG16 volume, under explicit approval. Do not start a second container claiming the same name or publish port while the first is up.
3. **Start only the staged PG17 Compose identity** (exact volume `kpulla6_postgres17_data` via `name:`, same service/project/container/port pattern). No duplicate persistent services.
4. **Positively identify** the new empty PG17 destination the same way `#126` will: container `kpulla6_postgres`, service `postgres`, expected project, inspected publish port, exact volume `kpulla6_postgres17_data`, verified server major **17**.
5. **Initialize Django schema only** on that empty DB with an **isolated, explicitly local migration-owner** config (point migrations at the identified local Compose DB). Do **not** use the active Supabase `.env` selector / cloud credentials for this step. `#126` fingerprints and verifies prior local state against the expected Django application inventory — a blank PGDATA without that schema is not a valid replace destination.
6. **Take the PG17 pre-replacement backup** and verify `#126` prerequisites (prepared artifact major **17**, idle clients, no visible Django runserver, exclusive lock, volume↔major match, etc.).
7. **Pause for separate exact restore approval.** Only then run `make backup-supabase REPLACE_PREPARED=backups/supabase-prepare/<stamp>` and type the bound `REPLACE …` token. Do **not** run `REPLACE_PREPARED` against blank/unmigrated PGDATA.

### Manual rollback (no deletes, no failover, no sync-back)

Rollback is an explicit manual paired engine/volume switch back to **postgres:16** mounting the preserved PG16 volume (**`kpulla6_kpulla6_postgres_data`** for this checkout; Compose key `kpulla6_postgres_data`), same service/container/project/port pattern — or restore from a last-good completed set. Never delete either volume, never automatic failover, and never sync-back from Supabase.

## After a successful replace

- Switch the app manually with `KPULLA6_DB_TARGET=local` (or legacy local) and **restart Django**. There is no automatic failover or sync-back to Supabase.
- Local recovery is only as current as the last successful completed set.
- Keep `#123` TLS/selector guidance; `#127` cutover remains separate.

## Explicit limitations

- Never autostarts, resets, or upgrades the real Compose volume.
- Never derives the destination from the app selector or cloud hostname.
- Never uses production `TRUNCATE`, bulk user deletes, `flush`, `db-reset`, or `down -v`.
- Never recovers a PG17 archive into a PG16 engine (or the reverse); same-major only.
- Synthetic acceptance uses owned disposable PostgreSQL + PTY approval only — never a real project, never host `.env` secrets in tests. Acceptance runs only isolated bind/tmpfs harness containers; it does not replace or recreate Compose.

## Verification (synthetic)

Operator replacement still requires stopping every visible `manage.py runserver`. The unfiltered production command is the only operator path. The pytest launcher is not an operator wrapper: it refuses unless the caller names this checkout's replace script and supplies explicit disposable `kpulla6_126_*` harness identity, then proves the owned tmpfs destination with the production command's existing checks. After that proof, disposable success tests hide only runserver PIDs that were already visible when the invocation started, so `make test-backend` can run while a dev app stays up. A runserver started during the test, and tests that start their own runserver, still hit the real process-table refusal.

```bash
cd backend && DJANGO_TEST_USE_SQLITE=1 .venv/bin/python -m pytest \
  tests/test_supabase_backup_replace_lib.py \
  tests/test_supabase_backup_replace.py -q

# PG17→17 disposable prepare/replace + retention (fails loudly if docker/images missing):
./scripts/acceptance/run_supabase_pg17_recovery.sh -q
```

## Related

- [Prepare a verified Supabase recovery backup](supabase-backup-prepare.md)
- [Secure Supabase setup and migration rehearsal](secure-supabase-setup-and-migration-rehearsal.md) (PG17 Compose fallback strategy)
- [Database target selection](../database.md)
- [Make commands](../reference/make-commands.md)
- [Data safety](../data-safety.md)
