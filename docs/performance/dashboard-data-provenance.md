# What each KPulla6 screen reads

**Inventory snapshot:** 2026-12-15, `DBoptim` at `b27d919`. Counts in the original tables are historical; see [the post-#153–#155 update](#2026-12-19-update-after-153155) for the current paths and matched probes. This is a read-path inventory: it lists visible data and information groups, including conditional panels, not an item count that grows with the number of holdings or rows. It covers the seven signed-in top-level routes plus a representative Asset Detail and Fixed Deposit Detail path. Public auth forms, write actions, imports, exports, mutations, live data sync, and permutations of scopes, tabs, symbols, and ranges are not profiled. See the [signed-in browser comparison](dashboard-read-baseline.md) for what was actually timed on screen.

**How to read it:** React requests JSON over HTTP; it does not issue SQL. Some JSON fields are selected or aggregated in SQL, many finance values are derived in Django/Python from several sets of rows, and one response often feeds several cards. React formats numbers, picks labels and tones, arranges tables, selects existing data for tooltips/readouts, and renders charts from the API data. A local UI action such as hovering, changing table sort, or switching the grouping of already-loaded Assets data does not by itself imply a database query. Changing report scope/range may request a new payload.

## Dashboard inventory

GET paths are relative to `/api/v1/`. SQL counts are **per isolated request**, not per visible item. A repeated path below shares its count; do not add it once per row.

| On screen | Source payload | Where the result comes from |
|---|---|---|
| Portfolio name/scope, display currency, navigation and help labels | `portfolios`, `settings`, frontend UI | Django resolves portfolio ownership and preferences; React renders selectors, labels, and section links. No SQL for static copy. |
| **Current Value** and last market-data refresh status | `portfolio/summary` | Django combines holdings, included cash/FDs and pending valuation, supported by transactions, cached prices/NAV, FX, cash and debt rows. React formats the API value and timestamp. |
| **Total P/L, Realized P/L, Unrealized P/L, XIRR** | same summary | Backend valuation/FIFO, income/fees/tax and cash-flow calculations. The Realized P/L breakdown renders the supplied classifications and amounts; it is not one SQL call per line. |
| **Total Invested** and **Portfolio cash accounts** | same summary | Remaining FIFO cost and included FD principal; cash account inclusion and native/display values come from the backend. |
| **Pending valuation details** and provisional NAV/FX/price warnings | same summary | Pending-redemption rows and cached valuation evidence feed amounts, missing-data and estimate flags. React explains these flags. No new query when expanding the details. |
| **Allocation Preview**, cash allocation percentage/buckets | same summary | Backend calculates bucket values and provides allocation/cash status. React presents the mix and bar. |
| **Invested vs Current** chart | same summary | React charts the two already-returned totals. No separate SQL or HTTP request. |
| **Net Contributions** (gross and net flows, opening capital/coverage qualifiers, withdrawal warning when applicable) | `portfolio/net-contributions` | Django classifies recorded external versus internal flows, applies historical FX and calculates coverage-qualified amounts. |
| **Portfolio Health** (reconciliation/coverage and transaction warnings, cash/FX/price/NAV/FD warnings, review links) | `portfolio/reconciliation-report`, `transactions/review`, summary, chart and Metric Sheet warnings | The reconciliation report and review queue come from dedicated APIs. React combines that data with warnings already returned for other panels. Review links navigate; they do not prove review completion. |
| **Performance Center:** Value History, Cumulative Return or TWROR; benchmark lines (when supported), latest value/date, tooltips, range labels | `portfolio/performance`, `benchmarks/indices` | Django computes selected series from owned transaction, valuation, cash and optional cached benchmark data. React draws the selected series and computes presentation details such as latest displayed point. Only default Value/1Y was traced. |
| **Metric Sheet headline figures:** cumulative return, CAGR, TWROR and XIRR | `analytics/performance-metrics` | Four cards from one backend payload; no individual query for CAGR vs XIRR. XIRR follows API return-scope rules. |
| **Metric Sheet risk and period tables:** annualized volatility, downside deviation, Sharpe, Sortino; max/longest drawdown, Calmar; best/worst day, win rate, average daily return | same Metric Sheet | Backend derives related statistics from return observations; React formats and groups them. |
| **Benchmark statistics:** paired count/coverage, correlation, beta, alpha, active return, tracking error, information ratio, Treynor | same Metric Sheet, conditional benchmark | Derived from paired cached observations on the backend. Not a separate SQL query for each statistic; this optional path was not traced. |
| **Calendar-year chart, monthly/yearly returns grid, drawdown table, cumulative-return/drawdown/daily-return panels** | same Metric Sheet | Derived series, period rows and quality qualifiers arrive together. React draws tracks, lines and readouts; opening a tooltip does not fetch another series. |
| **Allocation History:** Equity, Debt, Cash, Other and applicable Pending percentage bands; current and historical-observation values, estimated/unavailable gaps | `portfolio/allocation-history` | Django creates sampled valuation points from cash, holdings, prices/NAV, FX and pending inputs. React renders the chart, inspected date and current allocation table from those same points. |

## Other signed-in routes

| Route / visible item groups | GET source and observed SQL where profiled | Where the work happens |
|---|---|---|
| **Transactions:** activity ledger, recorded trade/dividend/settlement detail, pagination and record count | `transactions` (5) | DB filters/counts/selects rows including scoped relations; React renders badges, columns, pagination, and dialogs. |
| **Transactions:** portfolio, symbol and date filters; transactions requiring review; pending purchase/redemption details; contribution coverage and evidence | `portfolios` (2), `transactions/filter-options` (8), `transactions/review` (10), `portfolio/reconciliation-report` (118) | Filter options, queue membership and coverage outcomes come from the APIs. Applying filters/pages may request data again. |
| **Cash:** overview totals, broker and linked bank cash by account/currency, included bank cash, visibility | `cash/overview` (13); shared scope/settings | Django reads broker ledger, bank movements, FDs, scope and FX; React lays out the overview and account sections. |
| **Cash:** broker cash ledger, types/dates/native amounts, running balances, review indicators and filter/paging controls | `cash/ledger` (65) | Backend ledger queries and per-entry data; frontend formatting/controls. The higher count is for data enrichment, not one SQL call per header. |
| **Assets:** overview totals; filters/views and previous positions; cash and bank balance tables; Holdings rows (identity, units, average cost, price/NAV, current value, unrealized P/L, warnings); allocation chart/legend | `portfolio/holdings` (177 per isolated request) | Django builds valuations and holdings/bank/cash payloads. React presents the allocation chart from holdings, filters/sorts data already loaded, and links to detail. No standalone SQL for drawing the pie chart. |
| **Asset Detail:** position/cost basis, quantity, current/market and latest price, realized/unrealized P/L, warning cards, transaction history | `portfolio/assets/{symbol}` (8, representative); `portfolio/holdings` fallback for some asset/scope cases | Backend derives position/valuation from holdings inputs and provides history; React formats it. Folio selection can change the request. |
| **Asset Detail:** fund/asset return and risk Metric Sheet, personal holding metrics where applicable, periodic/monthly/yearly returns, drawdown, benchmark | `analytics/assets/{symbol}/performance-metrics` (10, representative stock, 1Y); `benchmarks/indices` (1) | Backend returns analytic metrics (NAV basis and personal holdings are distinct for funds). Frontend draws tables and series from payload. |
| **Fixed Deposits:** overview count/status cards, holdings/history tables, account/portfolio, term/dates/rate/principal, expected payout and status | `fixed-deposits` (10, current), `portfolios` (2), `bank-accounts` (14) | Backend returns deposits and calculated/qualified values; React presents the list and counts for its current view. |
| **Fixed Deposits:** pending maturity payouts, payout discrepancies, interest report detail/summary | `fixed-deposit-pending-payouts` (4 in default probe), `reports/fixed-deposit-interest` (28 in default probe) | Dedicated payout and reporting reads. Report aggregate/detail, discrepancy and financial-year variants can make more requests. No mutation or CSV path profiled. |
| **Fixed Deposit Detail:** principal, expected interest, actual gross/net, tax and paid/reinvested split, FD terms, FY filter, expected/actual schedules, calculation detail and final payout | `fixed-deposits/{id}/detail` (11, representative) | Backend supplies estimate basis, schedules, settlements, interest and FY data. Selecting a different FY can query again; expanding the existing calculation does not generate its own SQL. |
| **Compare:** asset pickers, range and benchmark setup | `portfolio/holdings` (177), `benchmarks/indices` (1) | Backend provides selectable holdings and cached benchmark choices. No comparison metrics until two assets are selected. |
| **Compare:** subject return/common-point cards, normalized cumulative return chart, risk/return/benchmark side-by-side, periodic returns and drawdown sections | `analytics/compare` (17, representative pair, 1Y) | Backend aligns series and calculates statistics; frontend renders common points and the comparative series or valid empty state. |
| **Settings:** display currency/tax, portfolio details and cash mode, bank account configuration and balances, data-sync guidance | `settings` (1), `portfolios` (2), `bank-accounts` (14) | API returns preferences and lists; informational sync copy and form controls are frontend. Submitting forms or refresh actions is not part of this read inventory. |

## 2026-12-19 update after #153–#155

The visible data groups still use the same APIs. These changes narrowed or reused backend inputs, not the response contracts:

| On screen | Current backend read path | Matched isolated Supabase evidence |
|---|---|---|
| Summary / Realized P&L (#153) | Broker income reads withholding-relevant component fields and fetches source evidence once per needed proposal. It no longer transfers a full proposal alongside each matched component. | Targeted serialized output **4,593 → 58 kB** and driver time **1,460 → 89 ms**. Total Summary SQL **204 → 205** (84 exact repeats in both); endpoint wall **11.03 → 9.36 s**. |
| 1Y Portfolio Metric Sheet cash inputs (#154) | Compatible bank accounts, cash movements, transaction and cash-ledger inputs are shared across child Portfolios within the request. Scope/date-specific reads and inception-to-today XIRR inputs are kept separate where the rules differ. | Cash/bank reads **91 → 21**, returned rows **2,611 → 477**, total SQL **230 → 146**, exact repeats **95 → 36**. Supplemental endpoint wall **10.98 → 8.07 s**. |
| 1Y Portfolio Metric Sheet market inputs (#155) | Overlapping historical price, NAV, and FX windows are batched where their lookup rules match. The opening observation, missing data, and FX lookback rules still apply. | Compared with #154: market reads **50 → 27**, returned rows **21,682 → 17,320**, serialized output **2,941 → 2,346 kB**, total SQL **146 → 125**, exact repeats **36 → 30**. Endpoint wall **8.07 → 6.50 s**. |

These are aggregate, sequential, read-only endpoint results for All Portfolios/EUR, not SQL counts from one browser navigation. Serialized sizes are diagnostic output sizes, not HTTP payload sizes. Local evidence: `.orchestration/runs/kpulla6-153/`, `kpulla6-154-fix-1/`, and `kpulla6-155-fix-1/` under the same run root. See the [post-change signed-in browser comparison](dashboard-read-baseline.md#2026-12-19-signed-in-benchmark-after-153155) for actual readiness and remaining bottlenecks.

## Historical SQL behind the Dashboard

Sequential, authenticated Django API calls against Supabase, in PostgreSQL transactions verified `READ ONLY`, using All Portfolios/EUR and the default dashboard ranges. Timings are summed Django driver execution time including network waits, not SQL server CPU. Force-authenticated APIClient bypasses browser-session lookup. Counts include downstream route work and scope resolution, not browser retries, duplicated fetches, connection setup, probe statements, or cross-endpoint sharing. Endpoint parameters for other-page probes are representative and may differ from a visible filter or report variant. The trace account and subjects are not recorded here.

| Request | SQL executions | Exact repeats within request | Inside SQL calls | Largest reads by table (count) |
|---|---:|---:|---:|---|
| Summary | **408** | **261** | **16.46 s** | Historical prices 136; FX 68; transactions 31; broker cash ledger 29; broker import components 11 |
| Value History (1Y) | **486** | **290** | **19.81 s** | Historical prices 168; FX 72; pending redemptions 44; broker cash ledger 32; broker import components 12 |
| Metric Sheet (1Y) | **342** | **157** | **13.27 s** | Pending redemptions 81; historical prices 76; bank cash movements 28; broker cash ledger 26; FX 18 |
| Allocation History (ALL) | 71 | 8 | 4.51 s | Historical prices 32; pending redemptions 16; FX 3 |
| Net Contributions | 43 | 25 | 1.55 s | Bank cash movements 28; FX 1 |
| Reconciliation report | 118 | 54 | 3.98 s | Bank cash movements 65; broker cash ledger 7; broker/savings transfers 7 |
| Transaction review | 10 | 1 | 0.34 s | Portfolios 3; historical prices 2; stock identities 2 |
| Benchmark index list | 1 | 0 | 0.03 s | Benchmark index configuration 1 |

**How the counts fit together:** one call each to summary, net contributions, reconciliation, transaction review, and benchmark list totals **580** SQL executions in this replay. After Value History that is **1,066**, and after both deferred sections it is **1,479**; **796** were repeat executions within their respective requests. These are replay totals, not a count instrumented from an actual browser navigation. They omit auth-session queries, app settings/portfolio bootstrapping (one settings and two portfolio SQL calls per isolated fetch), duplicate frontend fetches, and any extra panels. The previous #133 headline figure of 397 used a separate INR probe; compare like-for-like by currency, scope, date, and route.

### Why queries repeat

These are simplified query shapes; the local appendix has the complete parameter-redacted templates and Django callsites.

| Read family | Simplified SQL shape | Consumers and observed cost |
|---|---|---|
| Latest stock/cached NAV | `SELECT … FROM historical_prices WHERE asset_symbol = ? AND asset_type = ? ORDER BY date DESC, id DESC LIMIT ?` | Latest-price helpers are called by holdings and valuation. Several stock queries use case-insensitive symbol matching or allow an untyped price; history lookups also have date predicates. Summary used 136 price reads (~4.81 s). |
| Exact-date and bulk FX | `SELECT … FROM fx_rates WHERE date = ? AND from_currency = ? AND to_currency = ?` | Display, historic contributions and cost/value conversion. Some code already fetches a date range/currency pairs in bulk. Summary made 68 FX reads (~2.32 s). |
| Folio redemption context and completed-sale order | `SELECT … FROM pending_mutual_fund_redemptions WHERE folio_id IN (…) AND completed_transaction_id IS NULL`, or lookup by completed transaction | #133 uses bulk inputs for the summary, not every consumer. Holdings still made **112** of these reads (~3.65 s) within **177** SQL executions; Metric Sheet made 81. |
| Broker proof/income lookup | `SELECT … FROM broker_import_components JOIN broker_trade_import_proposals … WHERE ledger_entry_id IN (…)` | Supplies evidence for the realized P/L breakdown; one summary call of this shape took about 1.94 s in this sample. A few slow calls remain alongside many repeated small reads. |
| Cash and contributions | `SELECT … FROM cash_movements WHERE …`, or `SELECT … FROM cash_ledger_entries … WHERE portfolio_id IN (…) AND date <= ?` | Bank and broker balances, aggregate contributions and reconciliation evidence. Distinct scopes and date windows may legitimately require different reads; identical SQL with identical binds is a lead, not proof it is safe to remove. |

**Historical finding, addressed by #144:** Value History used to rebuild Summary to align the terminal point. A separate instrumented replay counted **394 of 486** SQL executions and **16.16 seconds of driver time** inside the alignment call. The default Value History now computes the shared Current Value without rebuilding Summary and starts independently of it.

Both historical dev-stack Assets loads issued three Holdings requests and the final one took about 20 seconds. The subsequent [signed-in production comparison](dashboard-default-fetch-scheduling.md#150-initial-assets-holdings-request) after #150 verified one request at the established scope/currency. The **177 SQL** figure is from the old isolated Holdings probe; #148 changed that path, so it is not a current total.

### Local per-execution appendix

The gitignored directory `.orchestration/runs/dashboard-live-benchmark-2026-12-14/followup/` contains:

- `sql-executions.csv`: all **1,852** executions in successful endpoint probes, one row per execution, in order within an endpoint; includes duration and whether the same statement and binds ran earlier in that request.
- `sql-groups.csv`: join by **endpoint + group** to see a redacted SQL template, tables, call count, aggregate duration, and Django call chain. Filter `endpoint=summary` to inspect the 408 executions underlying the headline responses.
- `sql.jsonl`: structured capture, including an invalid-parameter rehearsal (ignored in CSVs and report). `value-alignment.jsonl` is the separate focused replay, not added to the 1,852 total.

Bind values, response bodies, cookies, headers, identifiers of selected holdings/accounts, and credentials are not retained in the report or CSVs. No code change, database migration, or portfolio mutation was needed for the measurement.
