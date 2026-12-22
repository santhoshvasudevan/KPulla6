# Dashboard read-path performance — design and decision record

**Status:** The maintainer chose saved Dashboard reports (Option C) as the design direction. The schema below is a proposal, not implemented. Sections 1–9 preserve the earlier STAB-5B decision and local measurements.

**Related:** [Wayfinder #135](https://github.com/santhoshvasudevan/KPulla6/issues/135) · [dashboard-read-baseline.md](./dashboard-read-baseline.md) · [workflows.md](../workflows.md) · [product-rules.md](../product-rules.md)

## Wayfinder: saved Dashboard reports and partial updates

Show saved report results for the current authorized Portfolio scope, display currency and report selections. Include Summary, Value History, Metric Sheet, Allocation History and the inputs needed for Portfolio Health and Known Net Contributions in the readiness check. Keep the valuation date distinct from the version of the inputs used to calculate the reports. Show normal refresh progress next to the valuation date or last update time, not in a warning banner or in Portfolio Health. The design to test is a small, neutral **Updating** indicator with an accessible text equivalent; keep existing data warnings and distinguish a failed update from one in progress.

**Calculation rule:** Start at the earliest affected date and recalculate only the affected range **where the report rules allow it**. Load the earlier state needed for that calculation and carry the effect forward for as long as it changes results. When the effect cannot be bounded safely, recalculate the whole report. Check the result against a full calculation. Preserve gaps, estimates, coverage, pending activity and the alignment of Current Value with an eligible Value History point. Pending Redemption receipt replaces the receivable once on its actual receipt date. Pending Investment completion reuses its payment.

**Delivery rule:** Send the changed date range when it is safe to apply it to the browser’s saved version. For example, if only the last week of Value History changes, send that week, not the rest of the series. Use the same rule for a change that touches one point. Include date and version information and make replacements, removals and any new gaps explicit. Keep unchanged points and ranges in place. Animate the changed part of the graph without replaying the whole chart; with reduced motion, apply the same update without animation. Use a full replacement for the affected report when the browser base version does not match or a partial update is not safe. The browser does not calculate financial results. These delivery rules apply even if the backend had to recalculate the whole report.

**Measure two milestones on one clock, starting at navigation:**

1. **Saved Dashboard displayed:** All default sections show saved results or genuine empty states, including below the fold without scrolling. A correctly labeled older result counts here. A shell, error or spinner alone does not count.
2. **Current Dashboard ready:** All default sections show results current against the applicable committed source data and cached market observations. The target remains **less than 5.000 seconds**. An older result never counts here. If the first navigation after a change exceeds five seconds, report it as a miss, not as an under-five-second result. There is no first-navigation refresh exception. Also record source-commit-to-publication time as a diagnostic, not as a second navigation allowance.

**Prototype result:** The synthetic Dashboard demonstrated the normal refresh cue, changed-range delivery without replaying the chart, version mismatch recovery, Portfolio isolation in the browser, and rejection of an older build at publication. It did not use Django or PostgreSQL and does not prove freshness or either readiness time in production.

### Proposed storage: save report results, not page copies

Use Django-managed derived tables as the first design to evaluate, not a PostgreSQL `MATERIALIZED VIEW` for each user, page, chart, or metric. Django already calculates these reports. Derived results are rebuildable; transactions, cash, review evidence and cached prices, NAV and FX remain the sources of truth.

Group results under a **report set** for one authorized owner, Portfolio scope, display currency and named set of report options. The default Dashboard is the first report set. Keep named results within it: Summary, 1Y Value History, 1Y Metric Sheet, ALL Allocation History, Known Net Contributions and the inputs to Portfolio Health. Metric Sheet cards and charts use one report result, not one row type per statistic. Summary and Value History publish together where Current Value and the eligible last point must agree. Keep review and coverage distinct. All Portfolios uses its actual owned membership and its own reporting rules; do not sum separately saved returns or other non-additive metrics.

| Logical record | Stores |
|---|---|
| Report set | Owner, Portfolio scope, display currency, report options and current published version. Enforce one set per supported identity in the database. Resolve access and applicable scope again on every read. Do not serve an old All Portfolios result if it includes a Portfolio no longer in scope. |
| Published result | An immutable version with valuation date, source revisions, payload format version and named report sections including warnings and gaps. Start by comparing typed lookup fields plus JSONB sections with date-keyed history storage if measured rewrite or transfer cost justifies it. Publish related sections by changing the current version together; do not mix incompatible versions. Retain only the prior results needed for supported partial updates and recovery. |
| Source revision and pending refresh | Track which source inputs changed and durable work to bring the set up to date. Coalesce work for the same set. Keep retry and recovery state so a restart does not lose a refresh. These are responsibilities, not a fixed table count. |

A relevant source change must advance its revision in the same commit, including changes made by imports, corrections and market-data jobs. Include access and membership changes, report settings and valuation-date rollover where they affect the result. A job builds against consistent inputs. In a short publication transaction, compare the input revisions again before changing the current version. An older calculation cannot overwrite a newer one. If the browser has a supported starting version, Django compares the results and sends changed dates; otherwise send the full current report for the current authorized selection. Partial delivery is independent of whether stored history uses one payload or dated rows.

Add a future feature as a new named report or an explicitly supported report set. Do not warm all combinations of page, Portfolio, currency, range and benchmark. Keep derived records behind Django authorization and out of the browser-facing database surface. The schema decision must cover source-change paths, recovery after missed work, cleanup after membership or user changes, and storage growth. Verify rollback to the existing independent reads without changing source records.

**Before the spec:** Agree on the first report set and draft the logical schema. In a separately approved isolated experiment, test publication, retry and recovery against deterministic reports. Measure both milestones for unchanged data and immediately after a change, and measure storage and write cost as well as read and refresh time. Keep Cologne and Ireland fixed, use Direct, and leave the transaction pooler last. Keep Assets and Compare separate.

Candidate responsibilities: `portfolios` owns Portfolio scope and valuation reports; `analytics` owns Metric Sheet; `backend/finance/` keeps calculations framework-independent. The spec must name the Django owner of storage and refresh, the report-update contract, and updates to [architecture](../architecture.md), the [database schema catalog](../reference/database-schema.md) and relevant API references. Update the schema catalog when there are actual models and migrations to document. No table name, migration, production endpoint or deployment is approved by this note.

---

## 1. STAB-5B decision

**Current Dashboard backend performance is acceptable for MVP.**

Real Postgres dev profiling (4 active portfolios, `portfolio_scope=all`, EUR display) shows all critical Dashboard endpoints **under 1 second**. The default Dashboard load runs three parallel backend reads; the slowest (Metric Sheet 1Y) is ~**440 ms** — within the ~1 s perceived backend wait target.

**No shared-series refactor will be implemented now.** Endpoints meet targets; duplicate query work is avoidable but not blocking release.

**Revisit optimization when:**

- Any single Dashboard-critical endpoint exceeds **1 s** on dev Postgres, or
- Portfolio count, transaction history, or multi-currency holdings grow materially, or
- Users report Dashboard slowness after data import / sync backfill.

Profiler:

```bash
cd backend
.venv/bin/python scripts/profile_dashboard_read_paths.py --username USERNAME --verbose \
  --json-out tmp/dashboard_read_baseline_postgres.json
```

Use Django **username** (not email). Compare against [dashboard-read-baseline.md](./dashboard-read-baseline.md).

---

## 2. Frontend → backend mapping

| UI area | Frontend call | Backend service |
|---------|---------------|-----------------|
| Headline cards (value, P/L, XIRR) | `fetchDashboardSummary` | `build_portfolio_summary` |
| Value / return chart | `fetchPortfolioPerformance` | `build_portfolio_performance` |
| Quantitative Statistics / **Metric Sheet** | `getPortfolioMetricSheet` | `build_portfolio_performance_metrics` |
| Assets allocation table | `fetchHoldings` (Assets page) | `build_holdings` |

**Dashboard default:** `metric=value`, `timeRange=1Y`, `portfolio_scope=all`, user display currency. Benchmark is optional (cumulative return / TWROR + user selection only).

**Default fetch scheduling (#151):** Summary and Value History start when settings/scope are ready; Metric Sheet and Allocation History also start automatically (no scroll / Load gate). Candidate A starts all four in one wave; candidate B uses one lower-panel slot (Metric Sheet, then Allocation after current-key settlement). See [dashboard-default-fetch-scheduling.md](./dashboard-default-fetch-scheduling.md). Hosted page-target acceptance remains Orcha-owned.

---

## 3. Real Postgres dev baseline (2026-06-06)

User `santhoshkgvasudevan` · portfolios `[1, 2, 3, 4]` · display EUR. Full table in [dashboard-read-baseline.md](./dashboard-read-baseline.md).

| Path | ms | SQL | Notes |
|------|---:|----:|-------|
| Summary | 293.4 | 194 | Highest SQL; repeated FX + prices |
| Performance value 1Y | 138.1 | 35 | 366 points; early range emit |
| Performance value ALL | 368.0 | 16 | 2432 points; low SQL despite long series |
| Performance cumulative_return 1Y | 297.4 | 75 | Duplicates return-series work |
| Performance TWROR 1Y | 285.5 | 75 | Same family as cumulative_return |
| Metric Sheet 1Y | 440.2 | 106 | Heaviest default Dashboard path |
| Metric Sheet ALL | 762.4 | 87 | Under 1 s; acceptable |
| Holdings | 64.3 | 35 | Assets page |

**Default Dashboard (parallel):** max ~**440 ms** · **335 SQL** (sequential diagnostic sum ~872 ms).

Synthetic SQLite baseline (STAB-5A) remains in [dashboard-read-baseline.md](./dashboard-read-baseline.md) for CI shape checks only.

---

## 4. MVP performance targets

| Target | Rationale | Postgres status |
|--------|-----------|-----------------|
| Individual Dashboard endpoints **< 1 s** | Interactive dev UX | ✅ All pass |
| Default critical path **~< 1 s** (parallel max) | Summary + value 1Y + Metric Sheet 1Y | ✅ ~440 ms |
| **1Y SQL not ∝ calendar days** | B2B bootstrap intent | ✅ 35 SQL for 366 points (value) |
| **Metric Sheet ALL < 1 s** | Acceptable for current data | ✅ 762 ms |
| **No per-day FX queries** (all-scope) | B1 bulk maps | ⚠️ Summary still shows many FX SELECTs — backlog P1 |
| **1Y value not slower than ALL** | Early slicing should help latency | ✅ 138 ms vs 368 ms (ALL does more valuation work) |

Targets are **dev Postgres** guidelines, not hard SLA. Sequential profiler total (~2.6 s / 623 SQL) is **not** a Dashboard page metric — the browser runs the three default reads in parallel.

---

## 5. Observed bottlenecks (real data)

### 5.1 Summary — repeated FX, prices, transactions

194 SQL on dev Postgres; profiler shows **97 FX**, **57 historical price**, **32 transaction** queries. All-scope headline aggregation reloads per-portfolio inputs (holdings, XIRR, display conversion) without cross-portfolio bulk reuse.

### 5.2 Metric Sheet — duplicates value and flow work

106 SQL (1Y); **68 historical price** queries. Rebuilds cash-inclusive value series and external flows already computed on the same request cycle by performance endpoints (separate HTTP calls, no shared context).

### 5.3 cumulative_return and TWROR — duplicate return construction

75 SQL each (1Y); **52 historical price** queries each. Same external-flow + value-series family; late slicing for cumulative_return vs early emit for value.

### 5.4 ALL range — points vs queries

Value ALL: **2432 points**, **16 SQL** — query count does **not** scale with emitted days (desired). Latency (368 ms) reflects valuation work, not N+1 DB loops.

### 5.5 Cross-request duplication (Dashboard session)

Three parallel calls on load do not share work. Navigating metric/range changes re-hit performance + Metric Sheet. Acceptable for MVP; addressed by backlog P2 if needed later.

---

## 6. Optimization backlog (ranked — not scheduled)

Implement **only** when targets are exceeded or data volume forces it. See §8 guardrails.

| Priority | Item | Scope | Target / outcome | Risk |
|----------|------|-------|------------------|------|
| **P1** | **Summary read-path bulk loading** | `summary_service.py`, FX/price lookup | Cut repeated FX + latest-price queries; **summary SQL < 80** on same dev dataset | Low / medium |
| **P2** | **Shared portfolio read context** | New orchestration consumed by performance + Metric Sheet (optionally summary) | Load once: scope, transactions, cash ledger, value series, external flow maps | Medium / **high** (formula sensitivity) |
| **P3** | **Earlier range slicing for cumulative_return** | `performance_service.py` | Reduce full-history work when `range=1Y`; align with value early emit | Medium |
| **P4** | **Metric Sheet warning input reuse** | `analytics/services.py` | Split / NAV / cash warning inputs loaded once per request | Low / medium |
| **P5** | **Optional short-lived cache** | Request or process scope | Only after P1–P4 measured; TTL + invalidation on writes | Medium (invalidation) |
| **P6** | **Dashboard bundle API** | New HTTP surface + frontend | Defer — changes API and client flow | High (API) |

**Deferred from STAB-5A option list:** P2 subsumes shared timeseries + external flows; P6 replaces premature bundle work.

---

## 7. Do not optimize yet

**Avoid major performance refactors while endpoints remain below MVP targets.** Current Postgres numbers justify shipping without deduplication work.

When optimization is undertaken, each change must prove **unchanged results** via:

| Area | Verification |
|------|----------------|
| Summary `current_value` | `test_portfolio_summary_api.py`, `diagnose_summary_vs_performance.py` |
| Latest value history point | Performance value metric tests |
| `cumulative_return` | `test_portfolio_performance_api.py`, finance return tests |
| `twror` | Same + cash-aware external flow tests |
| `xirr` | Summary + Metric Sheet XIRR scope tests |
| **Metric Sheet** metrics / warnings | `test_analytics_performance_metrics_api.py` |
| Warnings (split, NAV, FX) | Analytics split / MF freshness tests |
| All-scope mixed cash-aware / legacy | `test_portfolio_summary_api.py`, cash-aware return tests |

Run **`make test-critical`** before and after any optimization. Re-profile with `profile_dashboard_read_paths.py` on the **same** Postgres database; update [dashboard-read-baseline.md](./dashboard-read-baseline.md).

### Semantics that must not change

- Cash-aware vs legacy rules ([product-rules.md](../product-rules.md))
- FIX-2 all-scope headline aggregation
- Cash-inclusive value, allocation, XIRR, TWROR, cumulative return definitions
- Full-scope Metric Sheet XIRR (`metrics.return.xirr_scope: full_scope`)
- TWROR vs XIRR external flow sign conventions
- Display FX: bulk maps, 7-day fill, no live FX on read paths
- FIFO / split-adjusted valuation invariants

---

## 8. Recommended next phase (STAB-5C+)

When triggers in §1 fire:

1. **P1 only first** — summary bulk FX/price loading; re-profile; stop if summary < 80 SQL and latency acceptable.
2. **P2 behind feature flag or internal API** — shared read context for performance + Metric Sheet; golden diff tests on all metrics.
3. Add profiler **`--compare tmp/dashboard_read_baseline_postgres.json`** for regression gates (optional tooling).
4. **P6 (bundle API)** only if parallel requests still exceed targets after P1–P4.

Until then: monitor via optional release checklist performance step; no code changes required.

---

## 9. Profiler maintenance

| Component | Path |
|-----------|------|
| CLI | `backend/scripts/profile_dashboard_read_paths.py` |
| Helper | `backend/diagnostics/dashboard_read_profile.py` |

Arguments: `--username`, `--portfolio-id`, `--portfolio-scope=all`, `--display-currency`, `--json-out`, `--verbose`

See [workflows.md § Performance profiling](../workflows.md).
