# Saved Dashboard changed-date delivery

Local synthetic contract for opt-in changed-date chart updates. This is not hosted Cologne/Ireland acceptance and does not authorize live migrate, backfill, or rollout.

The signed [Dashboard refresh inventory](dashboard-refresh-inventory.md) stays the writer catalog. Linked daily ranges stay on [Saved linked Dashboard ranges](saved-dashboard-linked-ranges.md).

## Supported representation

Delivery stays daily. Weekly aggregation is not used. A patch is computed only from the authorized current publication and the immediately previous retained publication.

The client may ask `POST /api/v1/portfolio/dashboard-valuation-pair/check` for a patch by sending `accept_patch`, the held version, payload format, and active range. The patch kind is `daily-dated`. It carries the base version, target version, ordered dates, and operations:

- `replace` for a changed or added valued observation
- `remove` for a date that left the series
- `unavailable` for an explicit observation whose value is null

Replay must equal the current calculator payload, including warnings and date order. The browser does not interpolate missing dates and does not recalculate returns. Summary remains a full payload and is applied together with default Value History. A linked Metric Sheet remains a full backend replacement.

## When the full payload is returned

The check returns the existing full authorized replacement when the held base is missing or no longer retained, the version, shape, identity, format, or range does not match, the retained range row is absent, the series order cannot be proved, or the patch is not smaller than the full series. Publication and linked-range rows store the owner, scope, portfolio, membership, and display currency that produced them. A same-owner rebind can keep the same date bounds, so matching dates alone cannot authorize a patch. A legacy row without that provenance returns the full payload. After a compatible lookup the handler re-reads the pair set and falls back if the current version changed. A backdated change that rewrites most of the daily series can therefore fall back to the full payload and still match the calculator. A check that does not ask for a patch keeps the previous full response. Independent report endpoints are unchanged.

`freshness` `current` still requires the covered synthetic provenance already used by the saved pair. Older saved, updating, and failed results stay distinct. A patch does not widen writer coverage or enable the flags by default.

## Dashboard apply rules

Dashboard keeps one held base for the default pair and one for the active linked range. Each base is keyed by the exact selection, range, version, and payload format. A patch is applied only when those keys match, the patch range matches, and the versions are strictly increasing integers. After every await the client rechecks the selection, range, and request. A delayed check for a previous range is ignored. If the held base is missing or mismatched, including an `unchanged` delivery with no base, the client makes one independent full read for that chart and does not clobber a correct in-flight linked report. Unchanged point objects stay in place. A patched chart does not animate the whole series. Compatible replacement points may show a small cue. Removals, gaps, and reduced motion show no cue. The existing finite visible check loop stays single and non-overlapping.

## Local verification

Reproduce the disposable signed-in production-build check with:

```bash
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_patch_172.py --self-check
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_patch_172_tests.py
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_patch_172.py --evidence-dir /Users/santhosh/Documents/Projects/Ganesha/KPulla6/.orchestration/runs/kpulla6-172-fix-1/run-<utc>
```

The runner uses loopback ports `18274` and `18275`, disposable shared in-memory SQLite, and a flag-on production build. It records patch and full payload sizes, replay parity, and the full-replacement fallback. `--evidence-dir` keeps a correction rerun from writing into the original `#172` evidence directories. The observer negative control is `saved_dashboard_patch_172_tests.py`. A same-bounds identity rebind is covered by `backend/tests/test_saved_dashboard_patch_172.py`. Protected live ports stay untouched. These local observations are not hosted acceptance.

Identity provenance is additive migration `portfolios.0014_dashboard_publication_identity`. Apply it only on disposable databases. Existing PostgreSQL publication suites remain:

```bash
KPULLA6_168_PG_EVIDENCE=/Users/santhosh/Documents/Projects/Ganesha/KPulla6/.orchestration/runs/kpulla6-172-fix-1/pg-168 backend/.venv/bin/python3 backend/tests/run_saved_dashboard_pair_168_pg.py
KPULLA6_169_PG_EVIDENCE=/Users/santhosh/Documents/Projects/Ganesha/KPulla6/.orchestration/runs/kpulla6-172-fix-1/pg-169 backend/.venv/bin/python3 backend/tests/run_saved_dashboard_pair_169_pg.py
KPULLA6_170_PG_EVIDENCE=/Users/santhosh/Documents/Projects/Ganesha/KPulla6/.orchestration/runs/kpulla6-172-fix-1/pg-170 backend/.venv/bin/python3 backend/tests/run_saved_dashboard_default_170_pg.py
KPULLA6_171_PG_EVIDENCE=/Users/santhosh/Documents/Projects/Ganesha/KPulla6/.orchestration/runs/kpulla6-172-fix-1/pg-171 backend/.venv/bin/python3 backend/tests/run_saved_dashboard_linked_171_pg.py
```
