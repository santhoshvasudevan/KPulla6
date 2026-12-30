# Development Workflow — KPulla6

**Documentation index:** [Home](index.md)

## Prerequisites
- Python 3.11+
- Node.js 20+
- Docker (for PostgreSQL only)

## Quick start
```bash
cp .env.example .env
make dev
```
- Backend: http://127.0.0.1:8000
- Frontend: http://127.0.0.1:5173
- Docs: http://127.0.0.1:8002 (or http://docs.kpulla6.com:8002 with local hosts — see [local-docs-domain.md](how-to/local-docs-domain.md))
- API health: http://127.0.0.1:8000/api/v1/health

## Start and stop

| Action | Command |
|--------|---------|
| Start full dev stack | `make dev` |
| Isolated Staging Django + Vite | `make staging` |
| Optional read-only Staging identity check | `make staging-check` |
| Stop verified Staging supervisor | `make stop-staging` |
| Read-only Stable preflight | `make stable-check` |
| Stable Django + Vite from `../KPulla6-stable` | `make stable` |
| Stop verified Stable supervisor | `make stop-stable` |
| Stop backend + frontend + docs | `make stop-dev` |
| Stop backend, frontend, and Postgres | `make stop-all` |
| Check occupied dev ports | `make ports` |
| Clean stop + port check | `make clean-dev` |

Override ports: `BACKEND_PORT=8001 FRONTEND_PORT=5174 make dev`

Do **not** use `docker compose down -v` unless you intend to delete local database volumes. Normal stop (`make stop-all` or `make db-stop`) preserves DB data.

See **`docs/data-safety.md`** for the 2026-05-26 incident, forbidden commands, and backup/restore workflow.

## Two-checkout model

A **branch** is a Git ref. A **checkout** is a folder with its own checked-out files. The **running app** is the processes bound to the fixed development ports.

Worktrees share Git history: commits, refs, and objects. Each checkout keeps separate files. A change in one folder does not appear in another folder until that other checkout is updated.

**Roles**

- Primary `KPulla6` is the shared Staging and implementation checkout. Pi/Orcha and Cursor share this folder. Cursor is the only active implementation writer. Pi/Orcha reviews.
- Keep one dedicated `KPulla6-stable` worktree for approved `main` commits. Edit in Staging, not in Stable.
- Per-task branches may be used in the same Staging folder. One task still means one reviewable diff.
- Stop before dispatch if Cursor's workspace is not the authorized checkout.
- Create extra or per-task worktrees, or implement in another checkout, only with explicit user approval.
- Cursor session rotation starts a new session in the same checkout. It does not create a worktree.

**Fixed ports, one app at a time.** Backend, frontend, and docs use the ports in [Start and stop](#start-and-stop). Run one app on those ports at a time. Stopping Staging stops those processes. Staging file edits remain in the Staging checkout.

**Handoff, merge, and Stable rollout are separate.** Implementation handoff and review approval record a tip commit. Merge publishes that tip onto the target branch. Stable rollout updates the Stable checkout and verifies the running app there. Handoff or approval is not merge, and is not Stable rollout. Operator approval must name the exact Staging candidate SHA. A changed candidate needs recheck and reapproval. See [Release rehearsal and approval gates](#release-rehearsal-and-approval-gates).

**Later slices.** Isolated Staging launch and the dedicated Staging database are available on this checkout; see [Isolated Staging launch](#isolated-staging-launch). Dedicated Stable launch is documented in [Stable launch](#stable-launch). Same-ports switching and the release gates are documented in [Release rehearsal and approval gates](#release-rehearsal-and-approval-gates). `make dev` still uses the selected application database (`KPULLA6_DB_TARGET`). Do not run `make dev` or `make db` from the Stable checkout: approved `main` still declares PostgreSQL 16 and a different volume.

Existing data-safety, test, and release rules in this file still apply. Do not edit tracked files in the Stable checkout.

## Isolated Staging launch

Use this path to review the current checkout with synthetic data. It does not start Stable, does not run ordinary `make dev`, and does not use the selected application database.

```bash
make staging
```

`make staging` may start or create only the dedicated Staging PostgreSQL 17 resources, then prints Staging mode, the exact HEAD, the launched loopback ports, and a credential-safe database target before any migration. A missing, unverified, Stable, hosted, or ambient target is refused. There is no fallback to the existing portfolio database.

`make staging-check` is optional diagnostics. It is read-only: it does not create, start, or stop containers, and it does not migrate. It expects the Staging database to already be running and the app ports to be free, then verifies Compose labels, the owned volume mount, the exact loopback publication, and authenticated TCP identity.

The app binds `127.0.0.1:8000` and `127.0.0.1:5173` in Staging mode. If either port is already in use, Staging refuses and leaves the owner running. Vite uses `--strictPort` and Staging pins `VITE_API_BASE_URL` empty so a frontend dotenv cannot redirect the API. Docs are not started.

Sign in with username `staging`. The launcher writes the local login file path; the password stays in the ignored Staging runtime directory and is not printed. The review portfolio is **Staging Review**, with a synthetic AAPL buy and a cached price. No live market-data refresh is required.

Verify:

```bash
git rev-parse HEAD
curl -fsS http://127.0.0.1:8000/api/v1/health
curl -fsS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:5173/
```

The health payload reports service status and database connectivity. It does not report Staging mode. Confirm the checkout with the printed HEAD or `git rev-parse HEAD`, and confirm the database target from the launcher banner.

Stop the foreground Staging launcher with Ctrl-C in the same terminal, or from another terminal:

```bash
make stop-staging
```

`make stop-staging` signals only the verified live supervisor in this checkout. That supervisor stops its own child sessions, stops only the verified Staging container, and removes its owned state. The Staging volume is preserved. Stable, ordinary `make dev`, and unrelated listeners stay running. Do not use `make stop-dev`, `make stop-all`, or `docker compose down -v` for Staging.

### Release and local rollout

Before committing to a local rollout, confirm the expected GitHub branch and commit. Run `git status --short --branch`, `git rev-parse HEAD`, and `git ls-remote origin refs/heads/<branch>`. Check write access to the checkout and its Git metadata, and check Docker access with `docker compose ps`. Record local work that needs preserving before changing branches. Use `make ports` to identify the backend, frontend, and docs processes. On macOS, `lsof -a -p <pid> -d cwd` identifies which checkout each process is serving.

Update the intended checkout to the approved commit and verify `git rev-parse HEAD`. Follow the database safety steps below before pending migrations. `make dev` applies migrations as part of startup. Restart the stack from the updated checkout and verify the process working directories, `curl -fsS http://127.0.0.1:8000/api/v1/health`, and the frontend at `http://127.0.0.1:5173`. Check the affected workflow in the running app. Use synthetic data for acceptance scenarios that write records.

Record three results independently: **published commit**, **local checkout commit**, and **running app verified**. For the last result, include the health and feature checks and identify any blocked or unverified steps.

## Stable launch

Use this path to run the approved `main` commit from the dedicated sibling worktree `../KPulla6-stable`. Launch from the primary checkout. Do not edit tracked files in Stable, and do not copy `.env`, secrets, or Staging files into Stable. Ignored installed dependencies in Stable are allowed.

Approved pin for this slice: `255a4c62fb702e49edf2f39713d37bdb51123fd6` on branch `main`. The launcher reads exact `KPULLA6_DB_TARGET=local|supabase` from the primary checkout `.env` and loads only the runtime fields for that target. `local` keeps the existing PostgreSQL 17 database `portfolio_insight_kpulla6`, container `kpulla6_postgres`, and volume `kpulla6_postgres17_data`. `supabase` uses the verified Ireland direct endpoint `db.kaixdstiwauzkvbwtbga.supabase.co` with TLS `verify-full` and a validated certificate. The launcher reads that selector before ambient target checks, so a matching ambient `KPULLA6_DB_TARGET` is allowed. Missing, invalid, or conflicting ambient routing, and SSL settings that do not match the selected target, are refused with no fallback. Backup credentials are not loaded.

```bash
make stable-check
make stable
```

`make stable-check` is a read-only compatibility preflight. It verifies the designated worktree, exact approved commit, clean tracked Stable checkout, shared Git metadata, and absent Stable dotenv. It then reads `KPULLA6_DB_TARGET` from the primary `.env`, so a matching ambient selector is allowed, and refuses missing, invalid, or conflicting ambient routing and ambient `PG*` misrouting before any Docker start or SQL. For `local`, it requires the existing PostgreSQL 17 container name and ID, named volume identity, and `5432` mapping, and may start only that verified container ID. After the container is running it reinspects live publication, connects only on `127.0.0.1`, and compares applied `django_migrations` names, in a read-only transaction, with the approved release disk graph. For `supabase`, it does not inspect, start, or stop Docker and does not touch the local database. It resolves a relative certificate path against the primary checkout, requires the Ireland direct host and `verify-full`, then compares migration history in a read-only TLS session. Both targets refuse pending, unknown, or newer history, a host or certificate mismatch, and a connection failure, without printing secrets. It does not migrate, seed, or start the app. If a `local` check started a previously stopped container, it restores that stopped state after the check.

`make stable` repeats those gates, refuses occupied `8000`/`5173` before any `local` database container start, prints a credential-safe Stable banner that names the selected target, and starts Django and Vite from the Stable checkout on `127.0.0.1`. The backend receives only that target's discrete runtime parameters. The frontend process does not receive the database password. For Google sign-in, the launcher loads only `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and optional `GOOGLE_OAUTH_CALLBACK_URL` from the primary checkout `.env` and forwards a complete approved pair to the backend process. The callback must be exactly `http://localhost:8000/accounts/google/login/callback/`. Missing credentials leave password sign-in available; a partial, placeholder, or non-approved callback is not forwarded. Vite uses `--strictPort` and an empty `VITE_API_BASE_URL` so the approved proxy to `http://localhost:8000` stays in effect. The launcher never runs Compose reconciliation, never applies migrations, and never falls back to another database. See [Configure Google OAuth](how-to/configure-google-oauth.md).

Stop the foreground Stable launcher with Ctrl-C in the same terminal, or from another terminal:

```bash
make stop-stable
```

`make stop-stable` signals only the verified live Stable supervisor: same PID start identity, command `stable_launch.py start`, and working directory in the primary checkout or its `backend/` directory. That supervisor stops its own child sessions. If this `local` run started the previously stopped PostgreSQL container and no other owner remains, it restores the stopped container and preserves the volume. A `supabase` run does not start or stop Docker. A stale or reused PID is not signaled. Do not use `make stop-dev`, `make stop-all`, or port-based kills for Stable. Staging files and the Staging database stay unchanged.

Verify after a successful start:

```bash
git -C ../KPulla6-stable rev-parse HEAD
curl -fsS http://127.0.0.1:8000/api/v1/health
curl -fsS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:5173/
curl -fsS http://127.0.0.1:5173/api/v1/health
```

Confirm the process working directories are the Stable backend and frontend. Do not sign in or run write flows for this smoke. If preflight reports a migration or identity mismatch, leave Stable stopped and do not repair the database automatically.

## Release rehearsal and approval gates

This section documents the switching and approval gate. It does not record a completed live rehearsal. The existing Staging and Stable launchers remain authoritative and unchanged. Use `make staging`, `make staging-check`, `make stop-staging`, `make stable-check`, `make stable`, and `make stop-stable`. There is no separate rehearsal Make target.

Backend and frontend stay on the fixed loopback ports `8000` and `5173`. Run one app on those ports at a time. Do not use `make dev`, `make stop-dev`, `make stop-all`, `make db` from Stable, port-based kills, or `docker compose down -v` to switch apps.

### Same-ports rehearsal

Rehearse **Staging → Stable → Staging**, then restore the starting service. Use the existing isolated Staging database and the existing approved Stable pin. Check checkout identity, database identity, and unfinished Staging changes before each start. Writes during the rehearsal use synthetic Staging data only. Stable smoke stays read-only: do not sign in or write records.

Before the first switch, record:

- Starting service and the processes on `8000`/`5173` (`make ports`; on macOS, `lsof -a -p <pid> -d cwd`).
- Staging checkout `git rev-parse HEAD` and unfinished work from `git status --short --branch`. Stopping Staging does not discard those edits.
- Staging database identity from the Staging launcher banner: dedicated database `kpulla6_staging` on `127.0.0.1:55486`.
- Stable checkout `git -C ../KPulla6-stable rev-parse HEAD` against the approved pin in [Stable launch](#stable-launch), and the selected Stable database target from that launcher.

Then:

1. If Staging is not already the running app, stop the current owner with its verified stop command. After that verified stop, wait until ports `8000`/`5173` are genuinely bindable. A listener can disappear before bind succeeds. Do not kill ports.
2. Start Staging with `make staging`. Confirm printed HEAD, Staging banner, `GET /api/v1/health`, and the frontend on `5173`. Confirm the process working directories are the Staging checkout. If Staging provisioning fails, record that failure as a blocker. Do not start Docker by hand as the standard workflow.
3. Stop Staging with `make stop-staging`. Confirm Staging is stopped and the Staging volume is preserved. Wait until the ports are genuinely bindable.
4. Run `make stable-check`, then `make stable`. Confirm the Stable pin, selected database target, health, frontend, and Stable process working directories.
5. Stop Stable with `make stop-stable`. Confirm Stable is stopped. Wait until the ports are genuinely bindable.
6. Start Staging again and repeat the Staging identity and health checks.
7. Restore the starting service with the matching verified stop and start commands. Confirm that service's checkout, database identity, and health.

If any identity, port, provisioning, or health check fails, stop and record the blocker. Do not fall back to `make dev`, another checkout, another database, or manual Docker startup. This procedure does not claim a clean cold-start rehearsal.

### Release gates

A Staging candidate is not merged or rolled out until all of the following are recorded against the same SHA:

1. Cursor checks on that candidate.
2. Independent verification of that candidate.
3. Operator approval of the exact Staging candidate SHA.
4. Passing PR checks.
5. Explicit merge approval.

If the candidate SHA changes, recheck the affected acceptance criteria and obtain a new operator approval for the new SHA.

### Local rollout

Local Stable rollout is a separate approval after merge. Record the **published SHA**, the **local Stable SHA**, and **running-app verification** independently. Do not apply migrations, seed, or repair the Stable database as part of launch.

The exact sequence is:

1. Verify that `origin/main` is the approved published SHA, and that the dedicated Stable checkout is clean.
2. Stop the current owner with its verified stop command.
3. Wait until ports `8000`/`5173` are genuinely bindable. A listener can disappear before bind succeeds. Do not kill ports.
4. Update the primary launcher approval pin as needed, and fast-forward Stable only to that approved published SHA.
5. Confirm the local Stable SHA.
6. Run `make stable-check` as the safe read-only migration preflight.
7. Only then run `make stable` and the Stable smoke checks: health, frontend, Stable HEAD, and process working directories.

If any of those steps fails, leave the failed service stopped. Do not fall back, bypass preflight, or start Stable before `make stable-check` passes.

### Checklist and evidence template

Copy this template for a rehearsal or rollout. Leave a step unmarked when it was not run.

```text
Date:
Operator:
Starting service:
Unfinished Staging changes:
Staging HEAD:
Staging DB identity:
Approved Stable pin:
Local Stable SHA:
Published SHA (rollout only):

Rehearsal (Staging → Stable → Staging, then restore starting service):
[ ] Starting identity, unfinished changes, and ports recorded
[ ] Staging start, checkout/DB identity, and health
[ ] Staging provisioning failure recorded as blocker if it occurred
[ ] make stop-staging; wait until ports are bindable; Staging volume preserved
[ ] make stable-check then make stable; pin/DB identity and health
[ ] make stop-stable; wait until ports are bindable
[ ] Staging start again; checkout/DB identity and health
[ ] Starting service restored and verified
Writes used synthetic Staging data only: yes/no

Release gates for candidate SHA ________:
[ ] Cursor checks
[ ] Independent verification
[ ] Operator approval of this exact SHA
[ ] Passing PR checks
[ ] Explicit merge approval
[ ] Recheck and reapproval if the candidate SHA changed

Local rollout (separate approval):
[ ] Published SHA recorded
[ ] origin/main is the approved published SHA
[ ] Dedicated Stable checkout is clean
[ ] Stop current owner; wait until ports are bindable
[ ] Primary launcher pin updated as needed; Stable fast-forwarded only to the approved published SHA
[ ] Local Stable SHA recorded
[ ] Read-only migration preflight (make stable-check)
[ ] make stable, then smoke
[ ] No fallback or bypass after failure
Running app verified: yes/no; blocked or unverified steps:
```

## Data-sensitive phases

Before migration-heavy work, schema experiments, or any task that might touch live transaction data:

```bash
make backup-db
make db-safety-check
```

After the phase completes:

```bash
make db-safety-check
```

Compare transaction and portfolio counts to the pre-phase snapshot. If counts dropped unexpectedly, stop and restore from `backups/` (see `docs/data-safety.md`).

## Cash ledger work

Cash ledger changes can affect **transaction validity** (BUY sufficiency, settlements, future running balances) and portfolio analytics once Cash-6+ lands.

Before bulk cash ledger writes, bulk enable, migration-heavy ledger schema work, or any script that mutates `cash_ledger_entries` / linked settlements on the live dev database:

1. Run `make backup-db` and `make db-safety-check` (record counts).
2. Obtain **explicit user approval** for bulk or destructive steps.

**Policy:**

- Do **not** bulk-flip existing portfolios to `cash_aware_enabled=true` without per-portfolio user confirmation (Settings enable or Cash page status).
- Do **not** delete users, profiles, or portfolios as part of cash feature work.
- Unit tests: `make test-backend` (SQLite). Ad-hoc scripts: scratch DB or `DJANGO_TEST_USE_SQLITE=1` — not default dev Postgres unless the user asks.

Agent rules: `.cursor/rules/320-cash-ledger.mdc` · design: [cash-ledger.md](./cash-ledger.md).

## Make targets
| Target | Description |
|--------|-------------|
| `make db` | Start PostgreSQL container |
| `make db-stop` | Stop PostgreSQL |
| `make db-logs` | Follow Postgres logs |
| `make db-shell` | `psql` in container |
| `make backup-db` | `pg_dump` to `backups/kpulla6_YYYYMMDD_HHMMSS.sql` |
| `make db-safety-check` | Print DB name, row counts, last 5 transactions |
| `make migrate` | Django migrations (requires db) |
| `make backend` | Run Django dev server |
| `make frontend` | Run Vite dev server |
| `make test` | Backend pytest + frontend Vitest (SQLite, no Docker) |
| `make test-backend` | Backend pytest only (`DJANGO_TEST_USE_SQLITE=1`; never the selected live/cloud DB; does not source `.env`) |
| `make test-frontend` | Frontend Vitest only (`npm test -- --run`) |
| `make test-fast` | Finance unit + cash service pytest subset (~1 min) |
| `make test-critical` | Golden-flow backend APIs + key frontend page tests |
| `make test-all` | Full `make test` + frontend production build |
| `make setup-docs` | Install MkDocs Material into backend venv (`requirements-docs.txt`) |
| `make docs-serve` | Browse docs at http://127.0.0.1:8002 (MkDocs Material) |
| `make docs-build` | Build static site to `site/` |
| `make docs-check` | Strict MkDocs build + `scripts/check_docs_consistency.py` |
| `make graphify` | Regenerate code graph (`graphify update .`) — see § Graphify Usage |
| `make dev` | Selected application DB (see `KPULLA6_DB_TARGET`) + migrate + backend + frontend + docs; prints credential-safe target banner. Local Compose is started only when the selector needs it. Not an isolated SQLite session. |
| `make ports` | Show processes on backend/frontend/docs dev ports |
| `make stop-backend` | Stop process on `BACKEND_PORT` (default 8000) |
| `make stop-frontend` | Stop process on `FRONTEND_PORT` (default 5173) |
| `make stop-docs` | Stop process on `DOCS_PORT` (default 8002) |
| `make stop-dev` | Stop backend, frontend, and docs |
| `make stop-all` | Stop backend, frontend, and Postgres container |
| `make clean-dev` | `stop-all` then `ports` |
| `make stable-check` | Read-only Stable preflight against approved `main` and the primary `.env` target |
| `make stable` | Stable Django + Vite from `../KPulla6-stable` on loopback `:8000` / `:5173`; no migrations or fallback |
| `make stop-stable` | Signal the verified live Stable supervisor |

## Market data sync (manual)

Cached stock prices, benchmark indices, FX rates, and mutual fund NAVs live in PostgreSQL. Read APIs (holdings, dashboard, summary, performance) use the DB cache only — they do not call external providers. Refresh cache explicitly:

| Target | Description |
|--------|-------------|
| `make refresh` | **All valuation data:** stocks + benchmarks + FX + mutual fund NAVs (runs `sync_market_data`) |
| `make sync-market-data` | Same as `refresh` without the completion banner |
| `make sync-prices` | Stock `HistoricalPrice` rows only |
| `make sync-benchmarks` | Benchmark index prices only |
| `make sync-fx` | FX rate pairs only |
| `make sync-mutual-fund-navs` | Mutual fund NAV rows only (`asset_type=MUTUAL_FUND`) |

HTTP equivalents: `POST /api/v1/prices/refresh` (stocks), `POST /api/v1/nav/refresh` (MF NAVs), `POST /api/v1/portfolio/force-sync` (combined, same as `sync_market_data`).

`sync_market_data` accepts `--skip-fx` and `--skip-mutual-funds` to opt out of FX or MF NAV sync. Per-scheme MF failures are logged and counted (`failed=N`); the batch continues and the command prints a warning when `failed > 0`.

### Incremental sync behavior (`make refresh`)

`make refresh` runs `python manage.py sync_market_data` → `sync_all_market_data()` in order: **stocks → benchmarks → FX → mutual fund NAVs**. Read APIs never trigger sync; they use cached DB rows only.

| Cache type | First run (no rows) | Warm cache (up to date) | Coverage gap |
|------------|---------------------|-------------------------|--------------|
| **Stocks** | Earliest stock/ETF transaction date per symbol | Latest stock price + 1 day through today; provider skipped if already current | Backfill from earliest stock transaction when cache starts later |
| **Benchmarks** | Earliest **non-MF** transaction date (portfolio anchor) | Latest index price + 1 day; skipped if current | Backfill from anchor when cached index rows start later |
| **FX** | Earliest required valuation date per pair | Latest FX row + 1 day | Backfill from required date when cache starts later |
| **MF NAVs** | Earliest MF `nav_date` / transaction date per scheme | Latest cached NAV + 1 day | Separate AMFI/MFAPI path; MF scheme codes never sent to yfinance |

**Mutual funds:** stock/yfinance sync collects symbols from stock/ETF transactions only. AMFI scheme codes sync via `sync_mutual_fund_navs` only.

**Repeat refresh:** when all caches are current for a symbol/pair/scheme, `start > today` and that provider call is skipped (no full-history re-download).

## Access from iPad / home LAN (frontend only)

Use the **full app** on another device on the same Wi‑Fi without opening Django port 8000 in the browser. Vite serves the UI on the LAN; `/api` requests are proxied to Django on the Mac.

| Step | Action |
|------|--------|
| Start stack | `make dev` on the Mac mini |
| Mac LAN IP | `ipconfig getifaddr en0` (Wi‑Fi; IP may change after DHCP) |
| iPad URL | `http://<mac-lan-ip>:5173` — not `localhost`, not `:8000` |
| `.env` | Keep `VITE_API_BASE_URL` **empty** (see `.env.example`) |
| Firewall | Allow incoming for Node (Vite) if macOS prompts |
| Network | Same Wi‑Fi; avoid guest/isolated VLAN |

Smoke check on iPad: app loads; network requests go to `http://<mac-ip>:5173/api/v1/...` only.

Dev-only; do not expose to the public internet.

## Generic feature workflow
Same discipline as KPulla5 (`../KPulla5/docs/workflows.md`):

1. Read `AGENTS.md`, `docs/current-state.md`, `docs/architecture.md`, `docs/api-design.md`
2. Define behavior, API, DB, and test impact
3. Protect existing features / contracts
4. Add tests first where practical
5. Minimal implementation; finance logic in `backend/finance/`
6. Run `make test`, frontend tests, `make dev` smoke check
7. Update docs and `docs/changelog.md`

### Implementation and review handoffs

Include the issue IDs, worktree path, branch, base commit, and tip commit. State which actions are authorized: implementation in the worktree, publication, merge, or local rollout. Review the pinned diff (`git diff <base>...<tip>`) and attach the acceptance results, exact commands, and any open findings to that tip. If the tip changes, identify the new commit and recheck the affected acceptance criteria.

### Cursor implementation in Herdr

When the local Pi orchestration package is installed, use `/orchestrate` for authorized new work and `/orchestrate-resume` for an existing run. Pi/Orcha writes the bounded contract and verifies the result; Cursor CLI implements and tests it. Keep one active implementation per checkout. Prefer `herdr-app` with `hc`; discover the worker at dispatch and verify its checkout, PID, and session. Send the task once, then wait on Herdr events. An idle pane is not acceptance: verify the structured result, actual diff, and required checks independently.

Between tasks, reuse the previous healthy, settled Cursor pane in the same checkout when its live context is **below 75%**. At **75% or higher**, or with a context-limit warning or repeated compaction, start a fresh session in a new pane. If occupancy is unknown, use a fresh session for a distinct ticket; a bounded same-ticket correction can reuse a healthy pane without signs of pressure. Recover working, blocked, or unresolved runs instead of replacing them. Check the live meter with `hc read <terminal> --lines 0`; `hc get` verifies identity but does not show context occupancy.

For a fresh pane, use `hc run --bg --name <new-pane-name> --cwd <repo-root> -- cursor-agent --session-id <new-UUID>` without `--resume` or `--continue`. Resolve and verify the new worker before dispatch. Record the pane, session, and reuse/rotation reason in the new run. The local `.pi/team.json`, `.pi/agents/cursor-implementer.md`, and `.pi/skills/cursor-orchestration/` define the task handoff and recovery details.

### Morecharts delivery batch (#84/#85, tickets #86–#119)

The user explicitly selected **Morecharts** as the implementation, verification and delivery branch for this batch. Reuse an existing clean checkout of that branch where available. Start from its latest published tip, preserve earlier ticket commits, and follow native blockers. Keep focused per-ticket commits/diffs on Morecharts; the ordinary one-ticket/one-branch convention does not apply to this batch. Use one active writer per checkout/branch.

Push completed ticket commits to Morecharts so later tickets inherit them. Do not independently branch each ticket from main or merge tickets into main. The full batch is intended for a later Morecharts-to-main PR after combined final acceptance and explicit merge authorization. Existing test, migration and live-data safety requirements remain mandatory. See the [ticket map](specifications/implementation-tickets.md).

## Graphify Usage

Graphify is an **optional navigation aid**, not source of truth. Code, tests, migrations, and docs are authoritative.

**When to regenerate**

- After **significant** changes: new Django apps, large service refactors, API flow changes, model/migration changes, frontend routing or page-structure changes, architecture shifts.
- **Do not** regenerate for: small one-file bug fixes, UI copy/style tweaks, docs-only edits, or test-only changes.

**Command**

```bash
graphify update .
# or
make graphify
```

AST-only rebuild; no LLM/API cost.

**Inspect**

- `graphify-out/GRAPH_REPORT.md` — broad architecture review
- `graphify-out/graph.json` — machine-readable graph (gitignored locally)
- `graphify-out/graph.html` — interactive view (gitignored locally)
- `graphify query "<question>"` — scoped subgraph for specific questions

**Commit policy:** `graphify-out/GRAPH_REPORT.md` is tracked; commit it after significant structural changes. Do not commit large ignored artifacts (`graph.json`, `graph.html`, `cache/`) unless project convention changes.

## TDD / test workflow

1. Read `docs/product-rules.md` and affected contract docs before coding.
2. Define test impact alongside API/DB behavior.
3. **Backend** logic, API, or calculation changes → add or update **pytest** (`backend/tests/`).
4. **Frontend** UI or `api.js` changes → add or update **Vitest**.
5. **Calculation changes** → deterministic regression tests (finance unit tests or API golden cases).
6. **Data-sensitive work** → SQLite tests only; `make backup-db` + `make db-safety-check` before live DB mutations.
7. Run relevant suites before marking work complete:
   - `make test-backend` or targeted `pytest tests/test_….py`
   - `cd frontend && npm test -- --run`
   - `cd frontend && npm run build` when UI changes affect build
8. Every Cursor implementation summary must **report tests run and pass/fail**.

For accounting changes, check the same synthetic event at the ledger, API, and rendered UI boundaries that the change touches. For FD rollovers, include a partial reinvestment, a display currency different from the deposit currency, and an explicit zero versus an unavailable value. Assert amounts, currency labels, and warnings.

Pull requests run `make test-all` and `make docs-check` in GitHub Actions. Ordinary backend tests still use SQLite (`DJANGO_TEST_USE_SQLITE=1`) and need no project secrets. `make test-backend` does not source `.env`. Incomplete DB-target subprocess checks use a disposable project root so a checkout dotenv cannot satisfy missing Supabase fields; production Django and the banner still load the real project-root `.env` and fail closed when that config is incomplete. The test-only replace launcher refuses missing harness identity or any script other than this checkout's replace CLI, and it proves an owned disposable tmpfs destination before hiding runserver PIDs that were already visible at test start. Production `make backup-supabase REPLACE_PREPARED=…` stays unfiltered, still refuses any visible `manage.py runserver`, and still refuses active writers. A runserver that appears after a disposable test starts is still refused. The workflow also pulls `postgres:16` and `postgres:17` so disposable Supabase backup/replace and PG17 rehearsal suites are not silently skipped for missing images. Those suites wait for authenticated `SELECT 1` on the owned published loopback TCP path (not socket-only `pg_isready` inside the container).

### Test Makefile targets (STAB-3)

| Target | When to use |
|--------|-------------|
| `make test-fast` | Daily dev — pure `backend/finance/` + `test_cash_services.py` |
| `make test-critical` | Before major merges — cash, summary, performance, analytics, transactions, CSV cash preview + key frontend pages |
| `make test-all` | Release — full suites + `npm run build` |
| `make test` / `make test-backend` / `make test-frontend` | Full backend and/or frontend as before |

**Fixture hygiene (cash-aware default):** New portfolios default to `cash_aware_enabled=true`. Tests that only need historical BUY/MF setup (filters, holdings, splits, MF NAV) should use the `legacy_seeded` fixture. Tests that assert cash-aware enforcement or deposit-funded BUY behavior should use `seeded` plus explicit `CASH_DEPOSIT` rows in the transaction currency. See `backend/tests/conftest.py`.

### Contribution-review PostgreSQL contention tests

`backend/tests/test_review_scope_concurrency_pg.py` and
`backend/tests/test_savings_funding_concurrency_pg.py` use separate connections and real
lock waits to cover confirmation, source writers, component creation, portfolio
activation/deactivation and first-use guards, plus funding confirmation versus
transfer claims and competing funding confirmations. SQLite skips this file; it does not
establish PostgreSQL lock behavior.

Use a dedicated memory-backed container with no development volumes mounted:

```bash
docker run --rm -d --name kpulla6_review_acceptance --tmpfs /var/lib/postgresql/data \
  -p 127.0.0.1:15439:5432 -e POSTGRES_DB=kpulla6_acceptance_review \
  -e POSTGRES_USER=acceptance -e POSTGRES_PASSWORD=synthetic_acceptance postgres:16
docker exec kpulla6_review_acceptance pg_isready -U acceptance -d kpulla6_acceptance_review
KPULLA6_REVIEW_DATABASE_URL=postgres://acceptance:synthetic_acceptance@127.0.0.1:15439/kpulla6_acceptance_review \
  backend/.venv/bin/python scripts/acceptance/run_review_concurrency_pg.py
docker stop kpulla6_review_acceptance
```

Wait for `pg_isready` to report accepting connections before running the tests.
The runner requires the explicit acceptance URL, validates the host, port,
role and database name before initialization, checks the connected database,
and creates only its `test_kpulla6_acceptance_*` test database. It never falls
back to the development `.env`. Stop only the disposable container you created;
`--rm` removes its synthetic memory-backed data. These tests do not authorize a
live migration or rollout.

Release checklist: [mvp-release-checklist.md](./mvp-release-checklist.md).

## Diagnostics

Read-only scripts for local investigation against dev Postgres or SQLite scratch data. **They never mutate data** (no saves, deletes, or external market-data calls). Run from `backend/` with the project venv.

| Script | Purpose |
|--------|---------|
| `manage.py sync_cash_settlements` | Backfill missing historical BUY/SELL settlements (dry-run default; `--apply` after backup) |
| `scripts/diagnose_cash_aware_returns.py` | Cash-aware summary, performance, XIRR, external flows, balances |
| `scripts/diagnose_settlement_integrity.py` | Cash-aware BUY/SELL settlement orphans, duplicates, amount/date mismatches |
| `scripts/diagnose_negative_cash.py` | Per-portfolio/currency chronological running balance below zero |
| `scripts/diagnose_summary_vs_performance.py` | Summary `current_value` vs latest performance `metric=value` (cash-inclusive) |
| `scripts/diagnose_fx_coverage.py` | Cached FX gaps for ledger/transaction → display currency conversion |
| `scripts/diagnose_nav_coverage.py` | Held MF scheme NAV missing/stale rows (cached DB only) |
| `scripts/profile_dashboard_read_paths.py` | Dashboard read-path timing + SQL query baseline (STAB-5A) |

See [performance/dashboard-read-paths.md](./performance/dashboard-read-paths.md) and [performance/dashboard-read-baseline.md](./performance/dashboard-read-baseline.md).

**When to use**

| Situation | Script |
|-----------|--------|
| After enabling cash-aware on an existing portfolio, or odd BUY/SELL errors | `diagnose_settlement_integrity.py`; if `missing_settlement`, run `sync_cash_settlements` (see [cash-ledger.md](./cash-ledger.md) § CASH-HIST-1) |
| Cash page shows unexpected balances or “future negative” errors | `diagnose_negative_cash.py` |
| Dashboard headline value disagrees with value chart | `diagnose_summary_vs_performance.py` |
| Holdings/summary show `fx_unavailable` or wrong display-currency totals | `diagnose_fx_coverage.py` then `make sync-fx` if gaps are confirmed |
| MF holdings show zero value or NAV warnings | `diagnose_nav_coverage.py` then `make sync-mutual-fund-navs` if gaps are confirmed |
| Return metric debugging (TWROR/XIRR/external flows) | `diagnose_cash_aware_returns.py` |
| Dashboard latency or SQL regressions (before/after optimization) | `profile_dashboard_read_paths.py` |

**Example commands** (Postgres dev DB — omit `DJANGO_TEST_USE_SQLITE`):

```bash
cd backend
.venv/bin/python scripts/diagnose_settlement_integrity.py --username demo
.venv/bin/python scripts/diagnose_negative_cash.py --portfolio-id 1 --currency EUR
.venv/bin/python scripts/diagnose_summary_vs_performance.py --portfolio-scope=all --display-currency EUR --tolerance 0.01
.venv/bin/python scripts/diagnose_fx_coverage.py --display-currency EUR --as-json
.venv/bin/python scripts/diagnose_nav_coverage.py --stale-days 5
.venv/bin/python scripts/profile_dashboard_read_paths.py --username demo --verbose \
  --json-out tmp/dashboard_read_baseline.json
```

Exit codes: integrity scripts exit `1` when issues found; profiler exits `0` (measurement only). JSON: `--as-json` on diagnostics; `--json-out` on profiler.

SQLite scratch run: prefix with `DJANGO_TEST_USE_SQLITE=1` only when intentionally using the test database.

See [data-safety.md](./data-safety.md) and [mvp-release-checklist.md](./mvp-release-checklist.md) § B2 Optional diagnostics.

## Performance profiling (STAB-5A)

Before optimizing Dashboard read paths (STAB-5B), capture a baseline on the **same** database you care about:

```bash
cd backend
.venv/bin/python scripts/profile_dashboard_read_paths.py --username YOUR_USER --verbose
```

Interpret results using [performance/dashboard-read-paths.md](./performance/dashboard-read-paths.md). Refresh [performance/dashboard-read-baseline.md](./performance/dashboard-read-baseline.md) when re-profiling on representative Postgres dev data. **STAB-5B decision:** current latency is MVP-acceptable; do not optimize until targets are exceeded (see decision record in that doc).

## Release readiness

- Before releases or major merges to `main`, follow [mvp-release-checklist.md](./mvp-release-checklist.md).
- For endpoint → frontend client → test lookup, use [api-contracts.md](./api-contracts.md) (detail remains in [api-design.md](./api-design.md)).

## KPulla6-specific rules
- Do not modify `../KPulla5/`
- Use Django migrations for all schema changes
- Port finance logic into `backend/finance/` without Django imports
- Frontend remains API-driven only
