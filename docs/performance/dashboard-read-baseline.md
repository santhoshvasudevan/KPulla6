# Dashboard read-path baseline snapshot

This page records signed-in browser baselines and separate backend-only probes. Compare results within the same measurement type and environment. For backend service-layer timings, re-run the read-only profiler before major releases or when the Dashboard feels slow:

```bash
cd backend
.venv/bin/python scripts/profile_dashboard_read_paths.py --username USERNAME --verbose \
  --json-out tmp/dashboard_read_baseline_postgres.json
```

Use the Django **username** (not email). JSON output stays under `backend/tmp/` (gitignored).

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
