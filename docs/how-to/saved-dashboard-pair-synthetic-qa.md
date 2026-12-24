# Saved Dashboard pair synthetic QA

Use this only for the opt-in #167/#168/#169/#170/#171/#172 demo. It does not authorize live migrate, backfill, hosted setup, or rollout.

The signed [Dashboard refresh inventory](../performance/dashboard-refresh-inventory.md) stays the writer catalog. This page supplements that inventory with the covered-writer and freshness contract for the saved pair.

## What this slice does

On a disposable synthetic runtime, an explicit publish stores one Summary (`include_timeseries=false`) and default 1Y Value History (`metric=value`, no benchmark) as one version. The same publication may also store optional default 1Y Metric Sheet, ALL Allocation History, Known Net Contributions, contribution coverage reconciliation, and transaction-review groups. Group build failure does not block the valuation pair. The signed-in Dashboard can read that pair when both flags are on and the current selection still matches the saved default, currency, membership, and valuation date. A verified group hit skips the competing default read for that panel. A group is used only when its freshness is one of the pair enums. Group coverage is captured around the calculator and rechecked at publication; a group-only change drops that group without refusing the pair. Each group build runs in its own savepoint. A group miss falls back independently and does not cancel an unrelated independent panel request. Contribution coverage and transaction review stay separate. Non-default Allocation History and a Metric Sheet benchmark stay on independent reads.

Matching synthetic fingerprints may be labeled **current**. Older saved results stay labeled not established current. Independent Summary, Value History, Metric Sheet, Allocation History, Known Net Contributions, reconciliation, and transaction-review reads remain available.

After the default pair is committed, the same synthetic publication may store prepared daily Value History and linked Metric Sheet rows for `7D`, `30D`, `YTD`, `3Y`, `5Y`, and `ALL`. Those rows are bound to the parent publication generation and fingerprints. A covered write, owner loss, or membership change between the pair commit and linked publish refuses the linked write and leaves the default pair readable. `GET /api/v1/portfolio/dashboard-linked-range` never builds. A linked miss falls back independently and does not hide the default pair. Weekly aggregation is not part of this slice.

## Covered writer

Only public `POST /api/v1/transactions` through `transactions.services.create_transaction` is covered. That path includes stock identity and, when the portfolio is cash-aware, the linked BUY/SELL settlement.

A committed covered write, in the same database transaction:

1. Locks the pair set, then the owner revision, then the refresh row.
2. Captures the pre-write covered fingerprint and compares it with the trusted revision. A gap refuses the saved path and leaves the real write successful.
3. Advances `covered_generation` only when the pre-write fingerprint still matches.
4. Coalesces one `DashboardRefreshWork` row, keeps the earliest dirty date, and resets the generation-scoped retry budget.

A rolled-back write advances neither the revision nor the work row. Reads never enqueue. A later covered commit does not bless an earlier untracked edit.

## Uncovered changes

These changes do not enqueue refresh. Lookup recomputes the uncovered digest and the covered fingerprint. A mismatch returns `{ "status": "unavailable" }` so Dashboard falls back independently:

- prices, FX, assets, and last sync. Disposable synthetic signatures hash the fixture market tables in full so a covered insert of a new symbol does not change which cached rows are captured.
- cash ledger rows other than trade-linked BUY/SELL settlements
- banks, cash movements, Fixed Deposit material fields, interest payments, settlements, and pending payouts
- pending mutual-fund purchases and redemptions, including paid value, units, and NAV fields
- settings, membership, and portfolio flags
- transaction inserts or edits that skip `create_transaction`
- transaction update/delete and other public writers

This digest is a guarded synthetic slice. It is not a production catalog claim.

## Freshness

| Condition | Pair GET / check | Dashboard |
|-----------|------------------|-----------|
| Covered generation and fingerprints match the publication and trusted revision | `current` | Show the pair with “Saved result. Current.” |
| An older saved publication that is still identity-matched but not proven current | `saved_not_established_current` | Show the pair with the saved, not established current label |
| Covered commit pending, current fingerprint matches the authorized revision, prior pair still identity-matched | `updating` | Keep the prior pair, show “Updating saved result.” |
| Refresh retries exhausted and the current fingerprint still matches the authorized revision | `update_failed` | Keep the prior pair, show the failure wait label, then fall back |
| Uncovered digest mismatch, untracked fingerprint gap, identity change, or missing fingerprints | `{ "status": "unavailable" }` | Independent Summary and Value History |

`POST /api/v1/portfolio/dashboard-valuation-pair/check` is a version-aware read. It never builds or enqueues. When the client holds the exact retained base and asks for a patch, the check may return daily dated replacements, removals, and unavailable observations. Otherwise it returns the full authorized payload. `POST /api/v1/portfolio/dashboard-valuation-pair/retry` requeues failed work only.

## Dashboard observation window

After a verified pair hit, Dashboard runs one finite check loop for that navigation or selection:

- The window is 8,000 ms from the verified hit. Result versions, inactivity, and visibility changes do not restart it. A later selection or a return to the saved default starts a new window.
- Checks run only while the document is visible. Hidden time still counts against the window. In-flight checks abort on hide, cleanup, or window timeout.
- Cadence is 400 ms until the server sends `next_check_ms`, then the advised value clamped to 400–2,000 ms. Checks never overlap.
- A matching-shaped lower version is ignored. Summary and Value History still apply together.
- Covered commits inside the window keep the prior pair visible as Updating, then replace both results.
- When the window ends, a stable `current` or `saved_not_established_current` result stays labeled as returned. There is no later automatic check and no per-panel poll. Updating, `update_failed`, or an unknown in-flight outcome falls back to independent reads. A saved group that later misses coverage falls back on that panel only.
- Browser commit-to-publish and commit-to-render timings are diagnostic only. Waiting past a five-second gate is not a pass.

## Refresh worker

`refresh_saved_dashboard_pair` claims at most eight eligible jobs, default one. Eligibility is pending work or a claimed row whose lease has expired; unexpired leases are excluded in SQL before the bound. PostgreSQL claims use `SELECT … FOR UPDATE SKIP LOCKED`. A claim writes a lease token and a 30-second lease. Interrupted work can be reclaimed after the lease expires. Failed builds retry up to five times, then mark the row `failed`. A failure from an obsolete generation does not increment or acknowledge the newer generation.

The worker reloads an active owner and binds the job to the original pair-set identity, publication dates, and uncovered digest. It does not re-resolve a newer saved default and publish that scope. Obsolete selection, date, membership, or owner eligibility abandons the job without replacing the stored identity.

Publication recomputes both named valuation results from one consistent snapshot, then independently attempts the optional Metric Sheet, Allocation History, Known Net Contributions, reconciliation, and transaction-review groups, then locks pair set → owner revision → refresh work. Publish requires an unexpired lease, the exact claimed token, and exact covered-fingerprint equality with the calculator snapshot. Late work cannot publish, downgrade a newer pair, or mark newer work idle. Successful idle work clears the dirty date. Only the latest and prior versions are retained.

## Bootstrap and rollback

`bootstrap_saved_dashboard --max-owners N` derives saved defaults for a bounded owner batch. GET never calls it. The cursor is named `saved_default`. The batch locks that singleton cursor before reading owners or publishing, so a second session waits instead of deriving the same owners or rewriting an older cursor. An older explicit `--after-user-id` cannot rewind a later stored cursor. Owners without a saved identity are skipped. A failed owner does not advance the cursor past that owner. `max-owners`, fan-out, and concurrency stay at most 8, 8, and 1. Retention stays two versions.

`rollback_saved_dashboard_reads` sets `serving_enabled` false on saved pair sets. Source ledgers stay untouched. Later publication and refresh keep that disable; they do not re-enable saved reads.

Lock order for bootstrap: cursor, then each owner's pair set, owner revision, and refresh work. Other writers: pair set, owner revision, refresh work. A claim locks the work row only.

## Guards

- `KPULLA6_SAVED_DASHBOARD_PAIR` must be on for publication, paired reads, and refresh.
- Disposable SQLite requires `DJANGO_TEST_USE_SQLITE=1` and `:memory:` or the standard Django named in-memory URI (`file:memorydb_<alias>?mode=memory&cache=shared`, including the worker suffix). Arbitrary paths that merely contain `mode=memory` are refused.
- Disposable PostgreSQL is allowed only after a pinned loopback tmpfs Docker harness proof (`127.0.0.1`, not ports 5432/5433, database/user names `kpulla6_168` or `kpulla6_168_*`, container names `kpulla6_168_*`, typed harness file plus token, exact `/var/lib/postgresql/data` tmpfs, no bind or volume mounts, no remote `DOCKER_HOST`, no libpq redirect such as `PGHOSTADDR`, cached `docker inspect`, and `current_database()` / `current_user`). An env boolean or database name alone is not proof.
- Flag-off or non-synthetic requests stay on independent reads. Live Compose Postgres and hosted servers are refused.
- `GET /api/v1/portfolio/dashboard-valuation-pair` never builds a pair.

## Local checks

```bash
cd backend
DJANGO_TEST_USE_SQLITE=1 .venv/bin/python -m pytest -q tests/test_saved_dashboard_linked_171.py tests/test_saved_dashboard_default_170.py tests/test_saved_dashboard_pair_169.py tests/test_saved_dashboard_pair_168.py tests/test_saved_dashboard_pair_167.py tests/test_dashboard_default_settings_174.py tests/test_portfolio_summary_api.py tests/test_portfolio_performance_api.py tests/test_analytics_performance_metrics_api.py tests/test_allocation_history_api.py tests/test_transactions_api.py
DJANGO_TEST_USE_SQLITE=1 .venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python tests/run_saved_dashboard_default_170_pg.py
.venv/bin/python tests/run_saved_dashboard_linked_171_pg.py
```

Local production-build measurement, disposable only:

```bash
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_readiness_170.py --self-check
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_readiness_170_tests.py
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_readiness_170.py
```

The readiness method, including the on-commit anchor, same-evaluation post-commit navigation, and stage brackets, is recorded in [Saved default Dashboard readiness](../performance/saved-dashboard-readiness.md).

Linked-range click measurement, disposable only:

```bash
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_linked_171.py --self-check
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_linked_171_tests.py
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_linked_171.py
```

The linked-range method is recorded in [Saved linked Dashboard ranges](../performance/saved-dashboard-linked-ranges.md). Changed-date delivery, including the identity-provenance correction and the evidence-dir rerun recipe, is recorded in [Saved Dashboard changed-date delivery](../performance/saved-dashboard-changed-dates.md).

Do not run `publish_saved_dashboard_pair` or `refresh_saved_dashboard_pair` against the live Postgres database, Compose Postgres, or hosted Supabase.

## Flags

| Flag | Default | Role |
|------|---------|------|
| `KPULLA6_SAVED_DASHBOARD_PAIR` | off | Server read, synthetic publish, and refresh |
| `VITE_SAVED_DASHBOARD_PAIR` | off | Client request for the pair |

Turn either flag off to return to independent reads without source edits.
