# Environment variables

Key variables (see `.env.example` in repo root):

| Variable | Purpose |
|----------|---------|
| `KPULLA6_DB_TARGET` | Database selector: empty/`legacy`, `local`, or `supabase` (restart Django after change) |
| `DATABASE_URL` | Legacy Postgres URL (ignored for explicit `local` / `supabase`) |
| `POSTGRES_*` | Legacy discrete local Docker settings |
| `KPULLA6_LOCAL_DB_*` | Explicit local mode settings (`NAME`/`USER`/`PASSWORD`/`HOST`/`PORT`) |
| `KPULLA6_SUPABASE_DB_*` | Explicit Supabase connection settings |
| `KPULLA6_SUPABASE_SSL_ROOT_CERT` | Trusted CA path for Supabase (`verify-full`) |
| `KPULLA6_SUPABASE_BACKUP_DB_USER` / `_PASSWORD` | Optional SELECT-only role for `make backup-supabase` (#125); dotted pooler usernames allowed |
| `KPULLA6_SUPABASE_BACKUP_DB_HOST` / `_PORT` / `_SSL_ROOT_CERT` | Optional all-or-none backup-only endpoint; managed `*.pooler.supabase.com` requires port 5432 + paired `role.project-ref` backup user matching Direct project-ref when known |
| `KPULLA6_SUPABASE_BACKUP_STAMP` | Optional prepare stamp `YYYYMMDD_HHMMSS` |
| `KPULLA6_SUPABASE_BACKUP_DOCKER_NETWORK` | Optional owned `kpulla6_125_*` dump-client network (synthetic DNS) |
| `KPULLA6_SUPABASE_BACKUP_HOSTADDR` | Optional loopback hostaddr for verify-full DNS-on-loopback harness |
| `DJANGO_TEST_USE_SQLITE` | `1` forces in-memory SQLite (wins over live/cloud config) |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | OAuth |
| `GOOGLE_OAUTH_CALLBACK_URL` | Must match Google Console |
| `FRONTEND_URL` | Post-login redirect |
| `DJANGO_SITE_DOMAIN` | django-allauth Sites |
| `VITE_API_BASE_URL` | Empty for local proxy; set for custom API host |
| `VITE_DASHBOARD_DEFAULT_FETCH_CANDIDATE` | Optional build-time Dashboard fetch schedule for #151 review: `A` (all immediate, default) or `B` (primary then limited overlap). Not a user setting. |
| `KPULLA6_SAVED_DASHBOARD_PAIR` | Server kill switch for the saved Summary/1Y Value History pair, optional default groups, and linked daily Value History/Metric Sheet ranges. Off unless `1`/`true`. Reads, publication, refresh, bootstrap, and rollback also require disposable in-memory SQLite (`DJANGO_TEST_USE_SQLITE=1` and `:memory:` or the standard Django named in-memory URI) or a proven loopback tmpfs PostgreSQL harness with exact data-dir tmpfs, no persistent mounts, typed harness proof, and no libpq redirect. Live Compose Postgres and hosted servers are refused. |
| `VITE_SAVED_DASHBOARD_PAIR` | Client kill switch for requesting the saved pair. Off unless set at build time. |

Database target behavior: [database.md](../database.md) § Database target selection.

Supabase setup / synthetic migration rehearsal (no live cutover): [Secure Supabase setup and migration rehearsal](../how-to/secure-supabase-setup-and-migration-rehearsal.md).

Supabase recovery-backup prepare (no local replace): [Prepare a verified Supabase recovery backup](../how-to/supabase-backup-prepare.md). Approved local replace + three-set retention: [Replace the local fallback](../how-to/supabase-backup-replace.md) (`REPLACE_PREPARED`; destination never follows `KPULLA6_DB_TARGET`).

OAuth setup: [Configure Google OAuth](../how-to/configure-google-oauth.md)

Full auth doc: [auth.md](../auth.md)
