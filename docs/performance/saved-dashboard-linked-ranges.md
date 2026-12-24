# Saved linked Value History and Metric Sheet ranges

Local synthetic measurement for opt-in saved linked Dashboard ranges. This is not hosted Cologne/Ireland acceptance and does not authorize live migrate, backfill, or rollout.

The signed [Dashboard refresh inventory](dashboard-refresh-inventory.md) stays the writer catalog. Default Dashboard readiness stays on [Saved default Dashboard readiness](saved-dashboard-readiness.md).

## What is stored

The saved pair identity stays `metric=value`, `range=1Y`, and no benchmark. Default 1Y Value History and the default 1Y Metric Sheet stay on that publication.

The same saved scope and currency can also store the other supported daily ranges: `7D`, `30D`, `YTD`, `3Y`, `5Y`, and `ALL`. Each stored row holds the independent Value History payload and, when its own coverage still matches, the linked Metric Sheet with no benchmark. `GET /api/v1/portfolio/dashboard-linked-range` never builds. A missing, stale, unsupported, uncovered, or unauthorized range returns `{ "status": "unavailable" }` and Dashboard falls back to the independent Value History and Metric Sheet reads.

Weekly aggregation is not used. The stored series stay the existing daily calculator output, including observation dates, gaps, warnings, and the eligible latest point.

## Publication order and bounds

Default pair publication commits first. Linked-range publication runs after that commit. A default pair GET can succeed while linked rows are still absent. A linked publication failure does not hide the pair or the default groups.

Linked rows are bound to the parent publication's covered generation, covered fingerprint, uncovered digest, and identity. Publication refuses if a covered write, owner loss, membership change, or valuation-date rollover happens after the pair commit and before or during the linked build. PostgreSQL builds run in a bounded repeatable-read snapshot. The final write uses a short lock in the same pair-set, revision, then refresh-work order as covered refresh, and rechecks that the parent is still serving the same version and publication. A stale competing result does not delete good same-version rows. SQLite uses before/after brackets around each range build because it has no equivalent snapshot isolation.

Value History and the linked Metric Sheet are built in separate savepoints. A Metric Sheet SQL error keeps eligible Value History and leaves that Metric Sheet on the independent path. The tradeoff is that a linked publish can store history without a prepared Metric Sheet for that range.

Storage is bounded to six linked rows per retained publication version. Pair retention stays the current and previous versions, so linked rows older than that window are deleted. Arbitrary benchmark, metric, scope, or currency variants are not precomputed.

On one disposable fixture, pair publication without linked ranges took 0.156 s and the same publication plus the six linked ranges took 0.401 s. The default pair response stayed 81,088 bytes and did not include the linked payloads. Stored linked payloads totaled 256,279 bytes. The `3Y`, `5Y`, and `ALL` linked responses were about 75 KB each. Those sizes are fixture diagnostics, not a production capacity claim.

## Read path

Dashboard keeps one saved-pair check loop. A supported non-default range uses one linked-range GET. A matching check may refresh that same range and does not start a second poll stream. Switching back to `1Y` restores the held pair payloads. A superseded range response cannot replace the current selection. A check whose pair or linked version is older than the held pair cannot apply that linked payload. If the check reports the active linked range unavailable, Dashboard keeps a current independent non-default result or starts that independent path when a held saved range is no longer usable. An unmatched selection, a benchmark, or a non-value metric stays on the independent reads. Pending and unsupported held results are not labeled current.

## Local measurement

Disposable shared in-memory SQLite and a flag-on production frontend on loopback ports `18272`/`18273`. Signed-in All Portfolios / EUR, viewport 1440×900, `scrollY === 0`. The clock is an inert same-session `performance.now` started at the range click. Below-fold Value History and Metric Sheet readiness count without scrolling, matching the default Dashboard rule. The observer activates the range control without moving the page.

Saved-ready requires the selected range, saved Value History, and saved Metric Sheet. Current also requires `Saved result. Current.` Independent fallback is recorded and is not a saved pass. No saved result is **N/A**.

Five real transitions each to `1Y`, `3Y`, `5Y`, and `ALL`, plus one correctness click for each of the seven ranges. `1Y` is measured only after another range.

On the local run `20261224T011435Z`, all 20 transitions rendered the matching saved range and were current. Saved and current clocks were the same because the fixture publication was already current: `0.040`–`0.086` s. Every sample stayed at `scrollY` 0. Non-default clicks issued one linked-range GET, and two of those samples also observed one pair check. Returning to `1Y` issued no report read. All seven ranges rendered saved and current. The no-saved user fell back independently in `0.127` s, and the saved milestone was N/A. These local timings are not hosted acceptance.

After the parent-snapshot correction, local run `20261224T012449Z` again recorded 20/20 saved and current transitions with no misses. Saved and current clocks were `0.040`–`0.100` s. The no-saved independent current clock was `0.093` s. A same-pass #170 default readiness rerun recorded 20/20 samples under the saved and current gates, with post-commit maxima `1.575` s fresh and `1.541` s warm. Those local timings are not hosted acceptance.

Reproduce:

```bash
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_linked_171.py --self-check
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_linked_171_tests.py
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_linked_171.py
```

Protected live/preview ports `8000`, `5173`, `8002`, `18176`, and `18177` stay untouched. The runner refuses `.env` and populated evidence directories.
