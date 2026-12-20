# Dashboard default-fetch scheduling (#151)

**Status:** Signed-in production-frontend measurements run against the Cologne localhost app and Ireland Supabase. The [post-#153–#155 follow-up](dashboard-read-baseline.md#2026-12-19-signed-in-benchmark-after-153155) improved candidate A to 9.32–9.72 s, still over the five-second target. B was not re-run. Both schedules remain review-only.

**Related:** [dashboard-read-paths.md](./dashboard-read-paths.md) · [dashboard-read-baseline.md](./dashboard-read-baseline.md) · parent [#152](https://github.com/santhoshvasudevan/KPulla6/issues/152) · ticket [#151](https://github.com/santhoshvasudevan/KPulla6/issues/151)

---

## Behavior

Once Portfolio selection and display currency are ready:

1. **Summary** and **Value History** (`metric=value`) start independently. Value History does not wait for Summary completion or success. Cumulative return / TWROR remain Summary-gated.
2. **Metric Sheet** and **Allocation History** start automatically. They do **not** wait for viewport intersection, a Load click, or Summary completion/success.
3. Selection-required reports (for example Compare after picking assets) stay selection-gated.
4. Panel failures stay local. A genuine empty ready payload counts as completion; a shell, spinner, or error does not.

## Candidates

| Candidate | Build control | Request wave |
|-----------|---------------|--------------|
| **A** (tentative review-only default) | unset or `VITE_DASHBOARD_DEFAULT_FETCH_CANDIDATE=A` | All four default reads may start in the same settings-ready wave |
| **B** | `VITE_DASHBOARD_DEFAULT_FETCH_CANDIDATE=B` | Summary + Value History start first. Lower panels use **one shared slot**: Metric Sheet starts after the primary wave; Allocation History starts automatically only when that slot frees on Metric Sheet success, genuine empty, or failure for the **current** Metric Sheet request key. Stale Metric Sheet completions do not unlock another key. An already-settled Allocation panel is not cleared or refetched when only an unrelated Metric Sheet selector (for example chart range) changes. No arbitrary wall-clock delay and no wait on Summary |

**Tradeoff (B):** a stalled or very slow Metric Sheet delays Allocation History because the single lower slot stays occupied. That is intentional for the limited-overlap experiment; there is no timeout bypass.

Code: `frontend/src/components/dashboard/dashboardDefaultFetchSchedule.js`, `useDashboardSecondaryDefaultFetchReady.js`, wired from `Dashboard.jsx`.

Do **not** treat Vitest or synthetic fixture order as proof that either candidate meets the five-second page target.

## Signed-in localhost benchmark — 2026-12-18

**Build and environment:** `DBoptim` at `8a3ee31`. The maintainer confirmed the Cologne app is the local machine. Two Vite production frontend builds were served by isolated preview servers, both proxying to the same existing loopback Django server. Its running selector was `supabase`; the configured Supabase Direct endpoint resolved to a network prefix published by AWS for `eu-west-1` (Ireland). No public deployment was tested. Both origins returned HTTP 200 for session verification using an existing authorized Chrome profile.

**Method:** 1440 × 900 viewport, default 1Y Value History and Metric Sheet, ALL Allocation History. The signed-in saved defaults already resolved to All Portfolios / EUR, so the two requested scenarios coincide; non-EUR live behavior was not tested. Fresh means a new document in the same authenticated profile, not a cold database or a cleared cache. Warm means an in-app transition with the layout already initialized. For detail pages, the warm clock starts when selecting a row on the already-loaded parent page; the fresh clock starts on a new document for the same detail. Time starts at navigation; data is ready after the required reads succeed and the relevant UI renders, or shows a genuine empty state. Below-fold default data counts without scrolling the target page. Compare stops at its picker data, not an unselected report. Browser wall times are separate from isolated SQL/Django timings.

**Evidence:** Timing-only requests and milestones are in the local, ignored run directory `.orchestration/runs/kpulla6-152-live-col-ire-8a3ee31/`. The observer did not record credentials, response bodies, headers, portfolio IDs, or detail URLs. No settings, schema, or portfolio data were changed.

### #150 — Initial Assets Holdings request

Each production-build run issued **one** Holdings GET (HTTP 200), with the same redacted key `portfolio_scope=all, display_currency=EUR`. In both fresh runs, the request started after Settings finished; warm transitions reused the layout's established settings without refetching Settings. No guessed-currency request or equivalent duplicate was observed.

| Build | Navigation | Run | Settings finished | Holdings started | Last default data |
|-------|------------|----:|------------------:|-----------------:|------------------:|
| A | Fresh | 1 | 336 ms | 338 ms | 5.51 s |
| A | Fresh | 2 | 333 ms | 336 ms | 5.01 s |
| A | Warm | 1 | Already ready | 26 ms | 4.78 s |
| A | Warm | 2 | Already ready | 15 ms | 4.93 s |
| B | Warm | 1 | Already ready | 24 ms | 4.75 s |

This verifies the initial request behavior for the observed default configuration, not retry or deliberate selection changes. The earlier dev-stack observation of three requests is not a matched production before/after; [#150](https://github.com/santhoshvasudevan/KPulla6/issues/150) has separate controlled-production evidence of 2 → 1 for both EUR and INR. The remaining Assets wait in this run was dominated by the single Holdings read, not duplicate starts.

### #151 — Dashboard candidate comparison

Seconds from navigation; each row is an individual run. No Dashboard scroll or selection change. All four requested data endpoints succeeded in every run.

| Candidate | Navigation | Run | Current Value | 1Y Value History | 1Y Metric Sheet | ALL Allocation History | Last default data |
|-----------|------------|----:|--------------:|-----------------:|----------------:|-----------------------:|------------------:|
| A | Fresh | 1 | 11.74 | 5.62 | 12.01 | 7.52 | 12.01 |
| A | Fresh | 2 | 12.32 | 5.52 | 11.75 | 6.08 | 12.32 |
| A | Warm | 1 | 13.66 | 5.89 | 11.84 | 6.98 | 13.66 |
| A | Warm | 2 | 11.76 | 4.82 | 11.48 | 7.55 | 11.76 |
| B | Fresh | 1 | 12.50 | 5.18 | 11.36 | 16.17 | 16.17 |
| B | Fresh | 2 | 12.83 | 5.73 | 11.83 | 16.32 | 16.32 |
| B | Warm | 1 | 10.84 | 5.18 | 12.09 | 16.45 | 16.45 |
| B | Warm | 2 | 11.71 | 4.87 | 10.92 | 14.78 | 14.78 |

- **A:** The four requests began within 2 ms of one another in each run. Summary or Metric Sheet finished last.
- **B:** Value History and Metric Sheet started 0–5 ms after Summary started, not after it completed. Allocation History started 31–38 ms after Metric Sheet completed, including while Summary was still in flight on warm run 2. Allocation History finished last every time.
- **Decision:** A finished all default data sooner in every matched run, but **neither candidate qualifies**. B showed no consistent Current Value advantage across fresh and warm modes, and serializing the lower panels pushed Allocation History onto the critical path. Keep both review-only. Profile Summary and Metric Sheet first; changing fetch order alone did not get either candidate close to five seconds.

### #152 — Navigation to last default data ready

Candidate A, two runs per navigation mode, seconds. A page meets the observed target only if **every** run is strictly under 5.000 s. The Dashboard table above also covers candidate B.

| Page | Last default data counted | Fresh (runs 1 / 2) | Warm (runs 1 / 2) | Under target |
|------|---------------------------|-------------------:|------------------:|--------------|
| Dashboard | Summary, both history charts, Metric Sheet, health and contribution reads | 12.01 / 12.32 | 13.66 / 11.76 | 0/4 |
| Transactions | Ledger, filter options, Transaction Review, Contribution Coverage Review | 9.32 / 9.42 | 9.72 / 8.63 | 0/4 |
| Cash | Cash overview and ledger | 2.65 / 2.73 | 2.40 / 2.43 | 4/4 |
| Assets | Holdings and Allocation | 5.51 / 5.01 | 4.78 / 4.93 | 2/4 (warm only) |
| Compare | Asset picker choices and benchmark options; no selected comparison | 5.12 / 5.20 | 4.76 / 4.69 | 2/4 (warm only) |
| Fixed Deposits | Holdings, pending payouts, discrepancies and Interest & Tax report | 2.00 / 2.15 | 1.65 / 1.64 | 4/4 |
| Settings | Preferences, portfolios and bank accounts | 1.36 / 1.44 | 1.08 / 1.13 | 4/4 |
| Representative Asset Detail | Asset overview and Metric Sheet with benchmark options | 1.93 / 1.84 | 1.41 / 1.50 | 4/4 |
| Representative Fixed Deposit Detail | Detail view and its default sections | 1.09 / 1.08 | 0.75 / 0.72 | 4/4 |

**Batch target not met.** Five of nine routes were under five seconds in all four runs. On Transactions the ledger rendered in 0.76–1.98 s, but the page mounted review components again after the ledger loaded. Two requests per review endpoint were observed; the second reconciliation response supplied the last default data on every run. Compare and Assets were just over the target on both fresh runs; Holdings was their longest request.

**Subsequent follow-up:** The Transactions remount fix reduced both review endpoints to one request and brought the two latest observations under five seconds (4.60 s fresh, 4.45 s warm). #153–#155 reduced Summary and Metric Sheet costs; Summary still finished last in both candidate A samples. See the [latest browser results](dashboard-read-baseline.md#2026-12-19-signed-in-benchmark-after-153155) and [matched SQL probes](dashboard-data-provenance.md#2026-12-19-update-after-153155). Keep the #150 readiness fix; before proposing a new Compare endpoint, quantify the remaining shared Holdings cost and which fields the picker needs.

## Synthetic diagnostic (not acceptance)

Isolated production-build fixture observers under `.orchestration/runs/kpulla6-151/` (initial) and `.orchestration/runs/kpulla6-151-fix-1/` (one-slot B correction) record redacted request start order and readiness only. No cookies, credentials, or response bodies. Not a substitute for hosted acceptance.
