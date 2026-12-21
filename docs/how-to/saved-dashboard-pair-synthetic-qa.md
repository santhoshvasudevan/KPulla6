# Saved Dashboard pair synthetic QA

Use this only for the opt-in #167 demo. It does not authorize live migrate, backfill, hosted setup, or rollout.

## What this slice does

On disposable in-memory SQLite, an explicit publish stores one Summary (`include_timeseries=false`) and default 1Y Value History (`metric=value`, no benchmark) as one version. The signed-in Dashboard can read that pair when both flags are on and the current selection still matches the saved default, currency, membership, and valuation date.

A saved pair is **not** established current. Writer coverage, revision tracking, and refresh are out of scope. Independent Summary and Value History reads remain available.

## Guards

- `KPULLA6_SAVED_DASHBOARD_PAIR` must be on for publication and paired reads.
- Publication and paired reads also require `DJANGO_TEST_USE_SQLITE=1`.
- The database engine must be SQLite and the name must be `:memory:` or the standard Django named in-memory URI (`file:memorydb_<alias>?mode=memory&cache=shared`, including the worker suffix). Arbitrary paths that merely contain `mode=memory` are refused.
- The publish command checks the engine, test env, and name **before** writes. Compute and publish run in one disposable SQLite transaction so a failed first build leaves no placeholder set and a later failure keeps the previous complete pair.
- Stored `range_start`/`range_end` use the independent Value History range helper. The saved series can still cover a shorter actual window.
- `GET /api/v1/portfolio/dashboard-valuation-pair` never builds a pair.
- Production and other non-synthetic requests stay on independent reads.

## Local checks

```bash
cd backend
DJANGO_TEST_USE_SQLITE=1 .venv/bin/python -m pytest -q tests/test_saved_dashboard_pair_167.py tests/test_dashboard_default_settings_174.py tests/test_portfolio_summary_api.py tests/test_portfolio_performance_api.py
DJANGO_TEST_USE_SQLITE=1 .venv/bin/python manage.py makemigrations --check --dry-run
```

Do not run `publish_saved_dashboard_pair` against the live Postgres database, Compose Postgres, or hosted Supabase.

## Flags

| Flag | Default | Role |
|------|---------|------|
| `KPULLA6_SAVED_DASHBOARD_PAIR` | off | Server read and synthetic publish |
| `VITE_SAVED_DASHBOARD_PAIR` | off | Client request for the pair |

Turn either flag off to return to independent reads without source edits.
