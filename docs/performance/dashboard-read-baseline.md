# Dashboard read-path baseline snapshot

This page records signed-in browser baselines and separate backend-only probes. Compare results within the same measurement type and environment. For backend service-layer timings, re-run the read-only profiler before major releases or when the Dashboard feels slow:

```bash
cd backend
.venv/bin/python scripts/profile_dashboard_read_paths.py --username USERNAME --verbose \
  --json-out tmp/dashboard_read_baseline_postgres.json
```

Use the Django **username** (not email). JSON output stays under `backend/tmp/` (gitignored).

---

## 2026-12-21 — Corrected signed-in saved Dashboard browser timing

**Build:** `DBoptim` at `5203e58`. **Environment:** the same throwaway loopback harness, a fresh `postgres:17` tmpfs container, production Vite builds, and signed-in Chrome at 1440 × 900. Synthetic fixture only. Hosted Cologne/Ireland Direct status remains **unverified**. These local timings are not comparable with the Cologne/Ireland Direct baselines below.

This section replaces the 2026-12-20 browser timings as gate evidence. That earlier section is retained unchanged. Its samples started the source commit before browser launch, reset the readiness clock after navigation, treated the static health list as settled, and measured publication as the later four-range refresh exit.

The corrected observer prepared a signed-in Settings page before each source change. A runner handshake then committed one matched synthetic price, recorded the source revision, started refresh and a default-set publication watcher, and only then started fresh `/dashboard` navigation or a warm in-app transition. Both readiness clocks started before that navigation. Readiness was recorded at committed React DOM and again after a render frame. Default navigation required All Portfolios / EUR, `scrollY` 0, the six genuine sections, reconciliation ready, and transaction review settled. Saved current required a rendered eligible report at the expected source revision, with Current Value and the last chart value changed. Evidence stores those change flags only. Missing, stale, old-range, and no-op states were not counted as passes. Request blocking used the same loopback origin.

Sanitized fixture shape remained 3 users, 4 portfolios, 4 transactions, 7 cash-ledger rows, 5,436 cached price/NAV rows, 3,624 FX rows, and 1 pending redemption. Seeded 1Y / 3Y / 5Y / ALL bundles matched live serialized hashes. Five fresh and five warm samples were recorded for each arm on unchanged and post-change scenarios (40 navigation samples). Later samples observed later absolute prices after the same matched increment. Phase order was unchanged, then post-change; independent, then saved; fresh, then warm.

| Local Dashboard readiness | Saved displayed (s) | All required current (s) |
|---|---|---|
| Independent unchanged, fresh | n/a | 0.841–0.879 |
| Independent unchanged, warm | n/a | 0.810–0.850 |
| Saved unchanged, fresh | 0.208–0.213 | 0.225–0.228 |
| Saved unchanged, warm | 0.187–0.226 | 0.203–0.242 |
| Independent post-change, fresh | n/a | 0.871–1.314 |
| Independent post-change, warm | n/a | 0.876–0.887 |
| Saved post-change, fresh | 0.212–0.252 | 2.247–2.327 |
| Saved post-change, warm | 0.181–0.236 | 2.275–2.314 |

On this corrected local diagnostic run, every saved-arm navigation sample was under 2.000 s for saved display and under 5.000 s for current data, including post-change. There is no post-change exception. Saved post-change samples showed stale data until the newer current bundle rendered, and the rendered revision matched the committed source revision. Commit-to-navigation elapsed time was 0.005–0.026 s. Default-set publication, polled separately from the all-range refresh process, was 2.029–2.507 s after commit.

Linked Value History and Metric Sheet selection clocks started before the range click and required matching rendered Value History and Metric Sheet ranges. 1Y was already selected after the default load, so the observer switched to 3Y first and then measured a real 1Y transition. Each linked selection was repeated twice. Selection moved `scrollY` to 695; default navigation stayed at 0.

| Local selection readiness | Independent current (s) | Saved displayed (s) | Saved current (s) |
|---|---|---|---|
| 1Y | 0.405–0.439 | 0.133–0.135 | 0.149–0.150 |
| 3Y | 0.628–0.664 | 0.217–0.222 | 0.232–0.233 |
| 5Y | 0.822–0.833 | 0.279–0.284 | 0.283–0.298 |
| ALL | 0.998–1.003 | 0.266–0.273 | 0.282–0.284 |

A 7D saved selection had no saved bundle. The adapter fell back to independent reads, the saved gate was not applicable, and current Value History plus Metric Sheet rendered in 0.382 s.

A concurrent synthetic revision write versus an older refresh publication used separate processes and a barrier. The late publish was rejected (`captured_revision` 24 versus live 25). After refresh, the current version matched live revision 25 and did not regress. Independent fallback navigation reached current in 0.858 s and left the source fingerprint unchanged. Changed-date patching and a browser selection guard were not exercised.

Remaining spec gaps include eligible returns and missing observations, hosted long-range delivery, production writer wiring, and hosted Cologne/Ireland Direct gates. Saved Dashboard reports remain unimplemented in production.

An independent repeat with a corrected runner handshake reproduced both local gates across all 40 navigation samples and the 16 linked selections. Saved post-change display took 0.196–0.249 s; current readiness took 2.226–2.351 s versus 0.836–0.922 s for independent reads. The repeat also passed the synthetic late-publication and independent fallback checks. These are still local results, not hosted acceptance.

Ignored local evidence: `.orchestration/runs/kpulla6-135-saved-dashboard-browser-fix-1/` and `.orchestration/runs/kpulla6-135-saved-dashboard-browser-fix-2-rerun/`. Rerun with `backend/.venv/bin/python design-explorations/saved-dashboard-browser-experiment/run.py all --run-dir .orchestration/runs/kpulla6-135-saved-dashboard-browser-local-$(date +%Y%m%d-%H%M%S)`. Use a fresh run directory to preserve previous evidence.

---

## 2026-12-20 — Signed-in production-build saved Dashboard browser experiment

**Build:** `DBoptim` at `5203e58`, including the pinned independent-read implementation. **Environment:** throwaway loopback harness, fresh `postgres:17` tmpfs container, task-specific database and user, and a high port. Two production Vite builds of a disposable frontend copy were served on loopback: independent Django reads, and a scratch saved-report adapter. Signed-in Chrome via Playwright at 1440 × 900, ephemeral context per sample, external requests blocked. Synthetic fixture only. No hosted Supabase connection and no live portfolio data. These local production-build timings are **not** comparable with the Cologne/Ireland Direct browser baselines below. Hosted Cologne/Ireland Direct status remains **unverified**.

The independent arm used genuine `/api/v1` Dashboard routes. The saved arm used full replacement of matching saved bundles captured from the same DRF view serialization, with a visible stale cue and follow-up refresh. Default load required Current Value, Net Contributions, Value History, Metric Sheet, Allocation History, and Portfolio Health, with All Portfolios / EUR and `scrollY` 0. Spinner, shell, error, timeout, and stale states were not counted as current. Login stayed outside the measured interval. Observer readiness times start after navigation commit; elapsed time from immediately before navigation stayed inside the same saved gates. Each navigation sample used one clock for saved-displayed and all-required-current.

Sanitized fixture shape: 3 users, 4 portfolios, 4 transactions, 7 cash-ledger rows, 5,436 cached price/NAV rows, 3,624 FX rows, 1 pending redemption. Seeded saved bundles for 1Y / 3Y / 5Y / ALL matched the live serialized endpoint hashes. Five fresh and five warm samples were recorded for each arm on unchanged and post-change scenarios (40 navigation samples). Post-change samples each committed a new synthetic price before navigation and started an independent background refresh without waiting for publication.

| Local Dashboard readiness | Saved displayed (s) | All required current (s) |
|---|---|---|
| Independent unchanged, fresh | n/a | 0.805–0.867 |
| Independent unchanged, warm | n/a | 0.854–1.026 |
| Saved unchanged, fresh | 0.170–0.189 | 0.184–0.206 |
| Saved unchanged, warm | 0.154–0.170 | 0.169–0.185 |
| Independent post-change, fresh | n/a | 0.847–0.925 |
| Independent post-change, warm | n/a | 0.917–1.072 |
| Saved post-change, fresh | 0.170–0.448 | 1.092–2.370 |
| Saved post-change, warm | 0.155–0.200 | 0.852–1.193 |

On this local diagnostic run, every saved-arm navigation sample was under 2.000 s for saved display and under 5.000 s for current data, including post-change. There is no post-change exception. Saved post-change samples showed stale data until the newer current bundle rendered. Two fresh saved post-change repeats were slower (current 1.506 s and 2.370 s). Independent current samples stayed under 1.072 s.

Linked Value History and Metric Sheet selection clocks were repeated twice after a current default load. The observer clicked the range control, which moved `scrollY` to 695; default navigation stayed at 0. A no-saved selection did not occur because those linked bundles were prepublished.

| Local selection readiness | Independent (s) | Saved current (s) |
|---|---|---|
| 1Y | 0.048 | 0.050 |
| 3Y | 0.620–0.630 | 0.201–0.216 |
| 5Y | 0.804–0.838 | 0.284–0.286 |
| ALL | 0.982–0.992 | 0.259–0.266 |

The recorded commit-to-publication interval started immediately after each committed price change and refresh spawn, then waited until the four-range refresh process exited after the browser sample. Those recorded intervals were 7.952–12.312 s. They are not a publication-only stopwatch and can include overlap with the navigation sample. The earlier storage-experiment single-set refresh was about 1.1 s and is a different measurement.

A concurrent synthetic revision write versus an older refresh publication used separate processes and a barrier. The late publish was rejected (`captured_revision` 24 versus live 25). After refresh, the current version matched live revision 25 and did not regress. Independent fallback navigation reached current in 0.846 s and left the source fingerprint unchanged. Changed-date patching and a browser selection guard were not exercised.

Remaining spec gaps include eligible returns and missing observations, hosted long-range delivery, production writer wiring, and hosted Cologne/Ireland Direct gates. Saved Dashboard reports remain unimplemented in production.

Ignored local evidence: `.orchestration/runs/kpulla6-135-saved-dashboard-browser/`. Rerun with `backend/.venv/bin/python design-explorations/saved-dashboard-browser-experiment/run.py all --run-dir .orchestration/runs/kpulla6-135-saved-dashboard-browser`.

---

## 2026-12-20 — Isolated saved Dashboard storage experiment

**Build:** `DBoptim` at `5203e58`, including the pinned independent-read implementation. **Environment:** throwaway harness on a fresh loopback `postgres:17` container with tmpfs, task-specific database and user, and a high port. Synthetic fixture only. No hosted Supabase connection, no signed-in browser, and no live portfolio data. These isolated Django/PostgreSQL timings are **not** comparable with the Cologne/Ireland Direct browser baselines below.

The harness saved named versioned JSONB reports and compared them with the current independent calculators for Summary, Value History, Metric Sheet, Allocation History, Known Net Contributions, and Portfolio Health inputs. Default All Portfolios / EUR and the 1Y / 3Y / 5Y / ALL calculator bundles matched those calculator outputs, including unavailable fields. Current Value aligned with the eligible last Value History point on the pinned valuation date. One-observation, changed-week, backdated month-end, Pending Redemption receipt, sequential late-build rejection, single-row retry/restart, membership mismatch, unauthorized read, and synthetic matching-base / base-mismatch delivery decisions were exercised on the isolated store. Switching back to independent reads left source-row counts unchanged.

Sanitized fixture shape: 3 users (including one migration-created ownership user), 4 portfolios, 4 transactions, 8 cash-ledger rows, 5,436 cached price/NAV rows, 3,624 FX rows, 1 pending redemption. Observations used real weekday dates from 2020-01-02 through 2026-12-18, with one omitted weekday week and no weekend source rows.

Harness read times below are isolated Django/PostgreSQL measurements. They are diagnostic only. The signed-in 2.000 s saved-display and 5.000 s current-data gates were **not measured**.

| Isolated harness read | Saved warm (s) | Independent warm (s) |
|---|---|---|
| Default unchanged bundle | 0.0147–0.0158 | 1.048–1.074 |
| 1Y selection | 0.0150–0.0155 | 1.059–1.095 |
| 3Y selection | 0.0323–0.0345 | 1.314–1.325 |
| 5Y selection | 0.0497–0.0509 | 1.530–1.680 |
| ALL selection | 0.0681–0.0720 | 1.756–1.813 |

An isolated atomic synthetic price write plus invalidation committed in 0.018 s. The clock for commit-to-publication started immediately after that commit and included the immediate stale saved probe and the subsequent full refresh; that interval was 1.123 s. The immediate stale saved read itself took 0.015 s, and the set was labeled `stale`. After that one publication, five fresh and five warm saved reads and the matching independent reads were repeated; those samples are post-publication repeats, not ten independent commit scenarios or repeated post-change readiness.

Full refresh of the default named JSONB set, meaning calculator rebuild plus publication, took 1.136 s. Timed publication of already-built payloads took 0.027 s and includes serialization and ORM writes; it is not a WAL or write-amplification measurement. The saved payload serialized to 208,266 bytes. That figure is canonical JSON size, not a physical on-disk PostgreSQL size. `pg_column_size` of the JSONB payloads column for the current version was 35,982 bytes. Date-keyed storage was not built. A diagnostic weekly sample of calculator output was much smaller than the daily series; production calculators still emit daily calendar points, including weekends.

Late-build rejection was exercised with a sequential injected revision change, not concurrent write/publication atomicity. The prototype retained 9 prior versions of the default set and did not implement a bounded retention cap. Bulk retries were not demonstrated. Patch, base-mismatch, and late-response decisions used a local simulation function; no actual browser patch or restart was exercised.

Production Value History carried the prior observation across the omitted week rather than emitting explicit null gaps. Remaining gaps include how long-range real dated observations should be presented versus that calculator forward-fill. All Portfolios / EUR XIRR and last return points were unavailable in this fixture while a Pending Redemption remained unqualified; saved reports matched that unavailable calculator output, which is not numeric return parity. Writer families were inventoried and not hooked. Full-page browser readiness, the remaining browser matrix, the 2.000 s saved-display gate, the 5.000 s current-data gate, and hosted Cologne/Ireland Direct status remain **unverified** and belong to follow-up.

Ignored local evidence: `.orchestration/runs/kpulla6-135-saved-dashboard-storage-experiment/`. Rerun with `backend/.venv/bin/python design-explorations/saved-dashboard-storage-experiment/run.py all`.

---

## 2026-12-19 — Signed-in benchmark after #153–#155

**Build:** `DBoptim` at `8a3ee31` plus the uncommitted #153–#155 backend changes and the Transactions review-remount fix. **Environment:** candidate A production frontend on the Cologne localhost app, the same running Django server pointed at Supabase Direct (`eu-west-1`), authorized Chrome/Playwright at 1440 × 900. Saved defaults were already All Portfolios / EUR. Value History and Metric Sheet used 1Y; Allocation History used ALL. One signed-in session: one fresh document for each of the nine routes and one warm in-app transition each for Dashboard and Transactions. No target-page scrolling or selector changes. These are individual samples, not a new repeatability or release acceptance claim.

### Dashboard readiness

Seconds from navigation. The comparison is to the [2026-12-18 production candidate A runs](dashboard-default-fetch-scheduling.md#151-dashboard-candidate-comparison), not the older dev-stack/scroll measurements below.

| Milestone | Before, fresh (2 runs) | After, fresh | Before, warm (2 runs) | After, warm | After API duration (fresh / warm) |
|---|---:|---:|---:|---:|---:|
| Current Value (Summary) | 11.74–12.32 | 9.72 | 11.76–13.66 | 9.32 | 9.21 / 9.22 |
| 1Y Value History | 5.52–5.62 | 5.64 | 4.82–5.89 | 7.00 | 5.16 / 6.92 |
| 1Y Metric Sheet | 11.75–12.01 | 7.64 | 11.48–11.84 | 7.94 | 7.14 / 7.87 |
| ALL Allocation History | 6.08–7.52 | 7.15 | 6.98–7.55 | 6.14 | 6.67 / 6.07 |
| **Last default data ready** | **12.01–12.32** | **9.72** | **11.76–13.66** | **9.32** | — |

All four requests began within 2 ms of each other without scrolling. Summary finished last in both samples. Net Contributions was ready at **3.72 / 3.67 s** and the reconciliation input for Portfolio Health at **5.57 / 5.64 s** (fresh / warm). Metric Sheet reached the screen several seconds sooner, but Summary, both charts, and reconciliation each exceeded five seconds in these samples. Warm Value History was slower than the two comparison samples; one observation does not establish a regression or identify its cause. No candidate B rebuild was tested, so this does not change the scheduling decision.

### Other routes: last default data ready

| Route | Fresh | Warm if measured | Observed result vs `< 5.000 s` |
|---|---:|---:|---|
| Transactions | 4.60 s | 4.45 s | Both under; one reconciliation and one review request each |
| Cash | 2.74 s | — | Under |
| Assets | 5.22 s | — | Over; one Holdings GET (4.83 s) |
| Compare | 5.16 s | — | Over; one Holdings GET (4.77 s); no selected comparison |
| Fixed Deposits | 2.12 s | — | Under |
| Settings | 1.52 s | — | Under |
| Representative Asset Detail | 1.90 s | — | Under |
| Representative Fixed Deposit Detail | 1.02 s | — | Under |

**Six of nine fresh routes were under five seconds** in this session. Dashboard, Assets, and Compare still missed. Both Transactions samples confirm the prior post-fix result; the reconciliation request remains its longest read (**4.20 / 4.40 s**). No live settings, schema, or portfolio data changed. All tracked API requests were GETs and completed with HTTP 200. Redacted request times and milestones are in the ignored local run `.orchestration/runs/kpulla6-152-live-post-153-155-2026-12-19/`.

The [updated data provenance](dashboard-data-provenance.md#2026-12-19-update-after-153155) records separate matched, read-only SQL probes for #153, #154, and #155. Those isolate each backend change; the browser numbers reflect the combined working tree. Next, profile the remaining Summary reads first, with Value History, Allocation History and reconciliation on the watch list. Profile the shared Holdings endpoint separately for the two near-target routes.

---

## 2026-12-15 — Signed-in browser baseline on Supabase

**Recorded:** 2026-12-15, 00:05 CET (2026-12-14 UTC). **Build:** `DBoptim`, with the #133 and #134 changes not yet committed, on base `85beb251`. **Environment:** local Django/Vite dev servers, hosted Supabase PostgreSQL, Chrome via Playwright at 1440 × 900. **Scope:** All Portfolios, EUR. Dashboard, Transactions, Cash, and Assets were run twice; the other page-load results are single observations or are marked otherwise. These timings are not production-build or cold-cache measurements.

### Dashboard milestones

| Visible milestone | Clock starts at | Browser time | Related API duration |
|---|---|---:|---:|
| Portfolio Overview shell | Navigation | 0.76–0.81 s | — |
| Net Contributions | Navigation | 2.76–2.90 s | 1.96–2.00 s |
| Portfolio Health with review inputs loaded | Navigation | 5.35–5.61 s | Reconciliation report: 4.54–4.69 s |
| Current Value, summary cards, Allocation Preview | Navigation | 19.13–19.39 s | Summary: 18.18–18.53 s |
| Value History (1Y) | Navigation | 40.80–40.83 s | Performance: 21.41–21.65 s |
| Metric Sheet and return/drawdown panels (1Y) | Scroll to section | 14.25–14.74 s | 14.03–14.53 s |
| Allocation History (ALL) | Scroll to section | 6.14–6.39 s | 6.00–6.25 s |

Neither deferred request started before scrolling. The two lower sections were approached in quick succession after Value History appeared, so their requests overlapped. Value History started after the summary succeeded. The headline figures and Value History appeared less than 0.1 s after their respective responses completed in both runs; most of the wait was in the API requests, not chart rendering.

### Other pages

| Page | Visible milestone | Browser time |
|---|---|---:|
| Settings | Preferences form | 1.13 s |
| Cash | Overview; ledger | 1.64–1.67 s; 3.25–3.29 s |
| Fixed Deposits | Overview and holdings section | 1.77 s |
| Transactions | Activity ledger | 3.26 s |
| Compare | Asset pickers (two loads) | 7.59–7.93 s |
| Compare | Metric Sheet after selecting two assets (1Y) | 1.52 s; the chart showed a valid empty state, not a plotted series |
| Assets | Holdings; allocation chart | 20.95–21.36 s; chart followed within about 0.05 s |

### Follow-up and comparison method

1. **Summary:** Profile remaining SQL on the same All Portfolios / EUR request. The separate INR backend probe below is useful for understanding #133, but is not this browser baseline.
2. **Assets:** Both loads made three `/portfolio/holdings` requests; the last took 20.1–20.5 s. Compare made one holdings request in about 6.7 s. Check whether the Assets requests are equivalent and whether the duplication persists in a production frontend build before attributing it to a particular cause.
3. **Value History:** Reduce its roughly 21.5 s API cost. If testing an earlier start, measure headline and chart timings together so faster chart loading does not hide a regression in the overview.

For the next comparison, use the same signed-in browser, scope, currency, ranges, viewport, and build mode. Navigate directly to each route, one at a time; measure headline and chart milestones separately. On the Dashboard, wait for Value History, check that neither deferred API has started, then scroll to Metric Sheet and Allocation History in order. Record navigation-to-visible, scroll-to-visible, and API duration separately. Report genuine empty states, errors, or timeouts rather than treating them as successful plots. Repeat the main routes and report individual runs or a range. This run's timing-only JSON is stored locally under `.orchestration/runs/dashboard-live-benchmark-2026-12-14/baseline.json` (gitignored); do not collect or commit response bodies, screenshots with portfolio values, headers, or cookies.

---

## 2026-12-15 — Signed-in browser follow-up (`b27d919`)

**Environment:** same persistent signed-in Chrome profile via Playwright (1440 × 900), local Django/Vite dev mode configured for Supabase, All Portfolios / EUR. Repeat the same navigation and scroll sequence. The prior browser baseline already included #133 and #134, then uncommitted; #132 is their parent spec. This is a repeatability check after committing those changes, not a pre/post attribution test for #133. Dashboard, Transactions, Cash, and Assets each ran twice; Compare pickers were measured on the Compare route pass and the separate selection pass. Settings, Fixed Deposits, and the Compare result are single measurements.

| Screen / milestone | Clock | First baseline | Follow-up | Follow-up API duration if applicable |
|---|---|---:|---:|---:|
| Dashboard shell | Navigation | 0.76–0.81 s | 0.80–0.86 s | — |
| Net Contributions | Navigation | 2.76–2.90 s | 2.83–2.94 s | 1.96–2.01 s |
| Portfolio Health (review inputs complete) | Navigation | 5.35–5.61 s | 5.53–5.62 s | Reconciliation 4.64–4.71 s |
| Current Value, summary cards, Allocation Preview | Navigation | 19.13–19.39 s | 19.06–19.62 s | Summary 18.12–18.71 s |
| Value History (1Y) | Navigation | 40.80–40.83 s | 40.95–41.29 s | 21.64–21.83 s |
| Metric Sheet and return/drawdown panels (1Y) | Scroll | 14.25–14.74 s | 15.26–15.67 s | 15.04–15.43 s |
| Allocation History (ALL) | Scroll | 6.14–6.39 s | 5.76–6.49 s | 5.62–6.34 s |
| Settings preferences form | Navigation | 1.13 s | 1.10 s | — |
| Cash overview | Navigation | 1.64–1.67 s | 1.67–1.68 s | — |
| Cash ledger | Navigation | 3.25–3.29 s | 3.27–3.33 s | — |
| Fixed Deposits overview and holdings section | Navigation | 1.77 s | 1.64 s | — |
| Transactions activity ledger | Navigation | 3.26 s | 3.23–3.25 s | — |
| Compare asset pickers | Navigation | 7.59–7.93 s | 7.65–7.93 s | Holdings 6.80–6.83 s |
| Compare Metric Sheet (1Y); chart showed a valid empty state | Second asset selection | 1.52 s | 1.51 s | Compare 1.46 s |
| Assets holdings | Navigation | 20.95–21.36 s | 21.01–21.20 s | Third holdings request 20.17–20.40 s |
| Assets allocation chart | Navigation | 21.00–21.41 s | 21.07–21.26 s | Same holdings data; no chart API |

Neither deferred Dashboard API started before scrolling. The deferred requests overlapped again. Headline data and Value History each became visible within 0.1 s of their respective API completions. Assets again issued three holdings requests; whether they are equivalent and persist in a production build remains unverified. The timings are descriptive, not a controlled database/build comparison. The table covers top-level signed-in routes, not every asset/FD detail, range, or benchmark selection.

The timing-only local `baseline.json` now retains both comparisons. See the [UI-to-API-to-SQL inventory](dashboard-data-provenance.md) for the separate read-only endpoint trace and how to inspect every captured SQL execution locally.

---

## Real Postgres dev baseline (STAB-5B)

**Captured:** 2026-06-06  
**Environment:** Local Postgres dev database  
**User:** `santhoshkgvasudevan` · **Scope:** `all_active` · **Portfolio IDs:** `[1, 2, 3, 4]` · **Display:** EUR

### Endpoint table

| Endpoint ID | HTTP equivalent | ms | SQL | Points | Warnings |
|-------------|-----------------|----:|----:|-------:|---------:|
| summary | `GET /portfolio/summary?…&include_timeseries=false` | 293.4 | 194 | — | — |
| performance_value_1y | `GET /portfolio/performance?…&metric=value&range=1Y` | 138.1 | 35 | 366 | — |
| performance_value_all | `GET /portfolio/performance?…&metric=value&range=ALL` | 368.0 | 16 | 2432 | — |
| performance_cumulative_return_1y | `GET /portfolio/performance?…&metric=cumulative_return&range=1Y` | 297.4 | 75 | 366 | — |
| performance_twror_1y | `GET /portfolio/performance?…&metric=twror&range=1Y` | 285.5 | 75 | 366 | — |
| metric_sheet_1y | `GET /analytics/performance-metrics?…&range=1Y` | 440.2 | 106 | — | — |
| metric_sheet_all | `GET /analytics/performance-metrics?…&range=ALL` | 762.4 | 87 | — | — |
| holdings | `GET /portfolio/holdings?…` | 64.3 | 35 | — | — |
| **Sequential total** | *(all 8 paths, not one page load)* | **2649.3** | **623** | | |

### Dashboard default load (parallel requests)

The Dashboard fires **three** backend reads on initial load (`metric=value`, `timeRange=1Y`):

| Path | ms | SQL |
|------|---:|----:|
| Summary | 293.4 | 194 |
| Performance value 1Y | 138.1 | 35 |
| Metric Sheet 1Y | 440.2 | 106 |

**Parallel critical path (max of three):** ~**440 ms** backend service time  
**Sequential sum (diagnostic only):** ~**872 ms** · **335 SQL**

All three endpoints are **under the 1 s MVP target** on this dev dataset.

### Top repeated SQL (real Postgres)

| Endpoint | Dominant patterns |
|----------|-------------------|
| **summary** | 97 FX · 57 historical prices · 32 transactions |
| **Metric Sheet 1Y** | 68 historical prices · 21 transactions · 14 FX |
| **cumulative_return / TWROR 1Y** | 52 historical prices · 13 transactions · 8 FX each |

**Observation:** Summary query count (194) is high relative to latency — repeated FX and price lookups, not linear growth with 1Y day count. Value ALL has **2432 points** but only **16 SQL** (good bulk-load pattern).

---

## Synthetic SQLite baseline (STAB-5A reference)

**Environment:** SQLite in-memory (`DJANGO_TEST_USE_SQLITE=1`), synthetic legacy portfolio  
**User:** `profileuser` · **Scope:** `all_active` (1 portfolio) · **Display:** EUR  
**Data:** 3 AAPL BUY rows (~522 calendar days of value history)

| Endpoint ID | ms | SQL | Points |
|-------------|---:|----:|-------:|
| summary | 9.3 | 16 | — |
| performance_value_1y | 4.1 | 5 | 366 |
| performance_value_all | 4.3 | 4 | 522 |
| performance_cumulative_return_1y | 6.5 | 10 | 366 |
| performance_twror_1y | 7.1 | 10 | 366 |
| metric_sheet_1y | 8.9 | 13 | — |
| metric_sheet_all | 10.2 | 12 | — |
| holdings | 2.0 | 4 | 1 |
| **Sequential total** | **52.4** | **74** | |

Use SQLite numbers for **CI / regression shape** only; use Postgres baseline for MVP performance decisions.

---

## MVP targets (STAB-5B decision)

| Target | Real Postgres status |
|--------|----------------------|
| Individual Dashboard endpoint < 1 s | ✅ All measured paths pass |
| Default Dashboard critical path ~< 1 s (parallel) | ✅ ~440 ms max |
| 1Y query count not ∝ range days | ✅ Value 1Y: 35 SQL / 366 points |
| Metric Sheet ALL < 1 s | ✅ 762 ms (acceptable for current data volume) |

See [dashboard-read-paths.md](./dashboard-read-paths.md) for the optimization backlog and **do not optimize yet** guardrails.

---

## Hosted summary probe — pending-redemption bulk load (#133)

**Captured:** 2026-12-14
**Endpoint:** `GET /api/v1/portfolio/summary?portfolio_scope=all&display_currency=INR&include_timeseries=false`
**Mode:** Forced Supabase / read-only PostgreSQL transaction (task probe; not the STAB-5B local Postgres table above)
**Response body:** Unchanged vs pre-change probe (canonical JSON hash matched).

| Measurement | Before (#133) | After (#133) |
|-------------|--------------:|-------------:|
| HTTP | 200 | 200 |
| Wall time (s) | 41.240 | 18.464 |
| SQL calls | 745 | 397 |
| `pending_mutual_fund_redemptions` SELECTs | 361 | 13 |

**Observation:** Summary no longer issues a pending-redemption open/orders query pair per MF holding. Inputs are bulk-loaded once per summary request and reused for holdings, allocation buckets, and XIRR terminal valuation within that request. Remaining redemption SELECTs are bounded reporters (receivable valuation / pending display), not per-holding N+1.
