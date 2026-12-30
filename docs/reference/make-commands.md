# Make commands

Exhaustive index of Makefile targets. Daily copy-paste subset: [Common commands](../getting-started/common-commands.md). Contributor detail: [workflows.md](../workflows.md).

## Dev stack

| Command | Purpose | Typical result |
|---------|---------|----------------|
| `make dev` | Postgres + migrate + Django + Vite + MkDocs | App :5173, API :8000, docs :8002 |
| `make stop-dev` | Stop Django, Vite, docs | Postgres still running |
| `make stop-all` | `stop-dev` + stop Postgres container | Volume preserved |
| `make ports` | List listeners on 8000, 5173, 8002 | PIDs or `(none)` |
| `make clean-dev` | `stop-all` then `ports` | All dev ports free |
| `make staging` | Isolated Staging Django + Vite on loopback `:8000` / `:5173` with synthetic data | Dedicated Staging DB; refuses collisions and Stable targets |
| `make staging-check` | Optional read-only Staging identity check | Expects a running Staging DB and free app ports; does not start or stop containers |
| `make stop-staging` | Signal the verified live Staging supervisor | Supervisor stops its own children and Staging container; volume preserved |
| `make stable-check` | Read-only Stable preflight against approved `main` and the primary `.env` target | `local` may start only the verified PG17 container; `supabase` uses Ireland `verify-full` and does not touch Docker or the local database |
| `make stable` | Stable Django + Vite from `../KPulla6-stable` on loopback `:8000` / `:5173` | Requires the approved commit, clean Stable worktree, and `KPULLA6_DB_TARGET=local\|supabase` from the primary `.env`; no migrations or fallback |
| `make stop-stable` | Signal the verified live Stable supervisor | Requires matching PID start identity, `stable_launch.py start`, and primary checkout cwd; supervisor stops its own children and restores a local container this run started |

Override ports: `BACKEND_PORT=8001 FRONTEND_PORT=5174 DOCS_PORT=8003 make dev`

Staging always uses the standard loopback ports and refuses if they are occupied. See [workflows.md](../workflows.md) § Isolated Staging launch.

Stable launch uses the sibling `../KPulla6-stable` worktree. Do not run `make dev` or `make db` from Stable. See [workflows.md](../workflows.md) § Stable launch.

Same-ports Staging → Stable → Staging rehearsal, release gates, and local Stable rollout use these existing commands. There is no separate rehearsal target. See [workflows.md](../workflows.md) § Release rehearsal and approval gates.

| Command | Purpose |
|---------|---------|
| `make backend` | Django only (`:8000`) |
| `make frontend` | Vite only (`:5173`) |
| `make setup-backend` | Create venv + `pip install -r requirements.txt` |
| `make setup-frontend` | `npm install` |

## Database

Application commands (`migrate`, `seed`, `backend`, `dev`, `refresh`, sync-*) honor `KPULLA6_DB_TARGET` and print a credential-safe target banner. See [database.md](../database.md) § Database target selection.

| Command | Purpose | Typical result |
|---------|---------|----------------|
| `make db-target` | Print selected application DB banner only | mode/host/port/name/user |
| `make db` | Start **local** Compose Postgres | `kpulla6_postgres` running (local maintenance; ignores selector) |
| `make db-stop` | Stop local Postgres container | Container stopped |
| `make db-logs` | Follow Postgres logs | Streaming log output |
| `make db-shell` | `psql` in local container | Interactive SQL |
| `make migrate` | Apply Django migrations on **selected** target | Banner + `Applying … OK` |
| `make seed` | `seed_initial_data` on selected target | Default user/portfolios |
| `make bootstrap` | `migrate` + `seed` (local Docker only if target needs it) | Selected DB ready |
| `make backup-db` | Local Docker `pg_dump` to `backups/` | Local maintenance only — not Supabase backup |
| `make backup-supabase` | Prepare + verify private Supabase dump (disposable verifier) | Default `#125` prepare-only (`prepared_not_completed_set`) |
| `make backup-supabase REPLACE_PREPARED=…` | Explicit approved local fallback replace + 3-set retention | `#126`; TTY approval; destination is Compose postgres (not app selector) |
| `make db-safety-check` | Local Docker counts + last 5 transactions | Printed safety snapshot |

**Dangerous (avoid on real dev data):** `make db-reset` — wipes Docker volume.

Safety: [Data safety](../concepts/data-safety.md)

## Market data sync

Market-data refresh is **not** a backup command. Sync writes reach only the selected application database.

| Command | Purpose |
|---------|---------|
| `make refresh` | Stocks + benchmarks + FX + MF NAVs on selected target |
| `make sync-market-data` | Same combined sync |
| `make sync-prices` | Stocks only |
| `make sync-benchmarks` | Benchmark indices only |
| `make sync-fx` | FX rates only |
| `make sync-mutual-fund-navs` | MF NAVs only |

## Tests

| Command | Purpose |
|---------|---------|
| `make test` | Backend pytest + frontend Vitest |
| `make test-backend` | pytest with SQLite; does not source `.env` |
| `make test-frontend` | `npm test -- --run` |
| `make test-fast` | Finance + cash unit subset (~1 min) |
| `make test-critical` | Golden-flow APIs + key UI tests |
| `make test-all` | Full test + `npm run build` |

## Documentation

| Command | Purpose | Typical result |
|---------|---------|----------------|
| `make setup-docs` | Install MkDocs into backend venv | `requirements-docs.txt` installed |
| `make docs-serve` | MkDocs on `127.0.0.1:8002` | http://127.0.0.1:8002 |
| `make docs-build` | Static site | Output in `site/` |
| `make docs-check` | Strict build + consistency script | `docs-check: OK` |

## Other

| Command | Purpose |
|---------|---------|
| `make graphify` | Regenerate code graph (`graphify update .`) |
