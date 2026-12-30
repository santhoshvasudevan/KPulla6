# Changelog — KPulla6

## 2026-12-30 — #187: dedicated Stable launch on the DBoptim review branch

- `make stable-check`, `make stable`, and `make stop-stable` launch the approved `main` pin `255a4c62fb702e49edf2f39713d37bdb51123fd6` from sibling `../KPulla6-stable`. Launch verifies the designated worktree, exact pin, clean tracked Stable checkout, and selected database target before any app start. `local` keeps the existing PostgreSQL 17 identity; `supabase` requires the Ireland direct host and TLS `verify-full`. Launch never migrates, seeds, or falls back to another database. A complete approved Google OAuth pair may be forwarded from the primary checkout `.env` to the Stable backend only. Isolated Staging commands and ordinary `make dev` are unchanged. This note does not record a live Stable start, CI run, or rollout.

## 2026-12-30 — #187: All Portfolios FX totals

- All Portfolios Summary no longer adds unconverted native amounts when display-currency FX is missing. Current Value, Unrealized P/L, Realized P/L, and Total P/L become unavailable (`null`) with `fx_status=fx_unavailable` and a warning. Valid FX totals, single-portfolio Summary, Known Net Contributions, cash partial-value behavior, and credited-income FX handling are unchanged.
- All Portfolios `total_invested` is `null` when remaining-cost display FX is missing, including when Current Value is zero. Unrealized P/L is also `null` in that case. A zero Realized P/L that needed no conversion stays available when only current-value or cost FX is missing.

## 2026-12-30 — #186: isolated Staging launch with synthetic data

- `make staging` starts the current checkout on loopback ports 8000 and 5173 against a dedicated PostgreSQL 17 Staging container, volume, and database. It prints Staging mode, HEAD, launched ports, and a credential-safe target, then refuses before migrate or app start if that target is missing, unverified, Stable, hosted, or ambient. Occupied standard ports are refused and left running. `make staging-check` is optional read-only diagnostics and expects an already running Staging database with free app ports. `make stop-staging` signals only the verified live supervisor; that supervisor stops its own child sessions and the verified Staging container, and keeps the Staging volume. Ordinary `make dev` and the default Compose project are unchanged. Sign in as `staging` and review the synthetic **Staging Review** portfolio.

## 2026-12-26 — #184: reuse uncovered inputs inside one saved Dashboard lookup

- An unchanged saved Dashboard lookup now computes the uncovered digest once for pair freshness, reuses that request-local value for optional Metric Sheet, Allocation History, and health-group coverage checks, and recomputes the digest after those checks. If that shared digest changed, or the recheck cannot be completed, the saved response is unavailable and Dashboard falls back independently. A group-only coverage difference still drops only that group. Build, publication, and later requests still recompute their own digests. Freshness, owner, membership, and valuation rechecks are unchanged.

## 2026-12-24 — #172-fix-1: pin saved patch identity and localize chart motion

- Saved publications and linked-range rows now store the owner, scope, portfolio, membership, and display currency that produced them. A changed-date patch is allowed only when that stamped identity still matches the authorized lookup and the current pair version. A same-owner rebind with equal date bounds, or a legacy row without provenance, returns the full authorized payload.
- Dashboard keeps separate held bases for the default pair and the active linked range, each keyed by selection, range, version, and payload format. A delayed or mismatched check is ignored, a missing base uses one independent full read, and an `unchanged` delivery is not kept when the held base is absent.
- A patched chart does not animate the whole series. Compatible replacement points may show a small cue. Reduced motion shows no cue. Additive migration `portfolios.0014_dashboard_publication_identity` is authored for isolated databases only.

## 2026-12-24 — #172: apply version-matched changed-date chart updates

- An opt-in saved Dashboard check can return a daily dated patch when the browser holds the exact retained base version for the active scope, currency, range, and payload format. Replay equals the current calculator payload, including replacements, removals, and explicit unavailable observations. Summary and default Value History still apply together. A linked Metric Sheet stays a backend full replacement.
- A missing or ineligible base, wrong version, shape, identity, format, or range, an inefficient patch, or an unprovable series falls back to the existing full authorized replacement. Checks that do not ask for a patch keep the previous full response. Independent Summary, Value History, and Metric Sheet endpoints are unchanged. Weekly mode is not used.
- Dashboard applies a patch only for the active saved selection and a newer version, keeps unchanged point objects, and uses one full authorized read if the held base cannot be reconstructed. Reduced motion disables chart animation. One finite non-overlapping check loop remains.

## 2026-12-24 — #171-fix-1: bind linked ranges to the parent publication

- Linked-range publication now refuses unless the current covered fingerprint, revision generation, uncovered digest, active owner, membership, and identity still match the already committed parent pair. PostgreSQL builds use a bounded repeatable-read snapshot; the final write takes the same pair-set, revision, and refresh-work lock order as covered refresh. A stale competing publish does not delete good same-version rows. The default pair stays readable if linked publication fails.
- Value History and linked Metric Sheet builds use isolated savepoints. A Metric Sheet SQL failure keeps eligible Value History and falls back that Metric Sheet independently. Publication metric-digest checks use the same isolation.
- Dashboard ignores a pair check whose linked range belongs to an older version or an obsolete selection. A linked miss on a non-default range keeps or starts the independent path and does not hide a still-valid pair. One finite check loop remains. Pending or unsupported held results are not labeled current.

## 2026-12-24 — #171: save linked Value History and Metric Sheet ranges

- The opt-in saved Dashboard can store prepared daily Value History and linked Metric Sheet payloads for `7D`, `30D`, `YTD`, `3Y`, `5Y`, and `ALL` on the same saved scope and currency. Default `1Y` stays on the pair publication. Reads never build. A missing, stale, unsupported, uncovered, or unauthorized range falls back to the independent calculators. Weekly mode is not used.
- `GET /api/v1/portfolio/dashboard-linked-range` returns one matching range. The existing pair check may attach that active range and does not start another poll stream. Dashboard uses a matching saved range for both panels, ignores a superseded range response, and restores the held `1Y` pair when the selection returns to `1Y`.
- Linked publication runs after the default pair commit. A linked failure does not hide the default pair. Storage stays at six linked rows per retained version. Flags stay off by default. Additive migration `portfolios.0013_dashboard_linked_ranges` is authored for isolated databases only. The signed refresh inventory bytes are unchanged.
- A local production-build measurement records range-click clocks separately from Dashboard navigation. Method and bounds are in `docs/performance/saved-dashboard-linked-ranges.md`.

## 2026-12-24 — #170-fix-2: record actual commit-to-navigation and stage clocks

- Post-commit fresh and warm Dashboard samples now perform the covered write and the following navigation in one ready browser evaluation. Fresh uses a signed-in document goto/reload. Warm still clicks the in-app Dashboard link and requires the same document. Navigation does not wait for publication.
- Commit-to-navigation is an observed interval. The runner records navigation wall and inert-page monotonic timestamps and no longer copies HTTP confirmation onto navigation. Source commit is the disposable server `on_commit` timestamp. HTTP `201` is confirmation only. Claim, build, and publication stages bind to the same covered generation on the server monotonic clock. Cross-process stages are bracketed or labeled with wall-clock uncertainty. Fabricated zeros, clipped negatives, and dropped samples are rejected.
- Clock honesty checks live in the readiness runner self-check and `scripts/acceptance/saved_dashboard_readiness_170_tests.py`. The exact method is in `docs/performance/saved-dashboard-readiness.md`.

## 2026-12-24 — #170-fix-1: observe per-group readiness and serialize bootstrap

- Warm Dashboard measurement now uses an in-app Dashboard link and requires the same document. Post-commit warm samples finish Settings warm-up before the covered commit, then click immediately after HTTP confirmation. Saved and current clocks require each default group’s matching version, freshness, and rendered marker. Independent reports count as current only after matching completed reads. Missing, malformed, stale, and partial-shell controls cannot count as saved.
- Optional saved groups include the publication `version`. Dashboard readiness markers report actual saved or independent provenance and drop obsolete selection state. Transaction review must complete successfully, including a genuine empty count.
- Bootstrap locks the singleton cursor before reading owners or publishing. An older explicit restart cannot rewind a later cursor. Concurrent disposable PostgreSQL sessions serialize. Rollback leaves `serving_enabled` false; publication and the refresh worker do not re-enable saved reads or edit source ledgers. Current labels still require covered fingerprint provenance; absent provenance and untracked writers fall back independently.

## 2026-12-24 — #170: save default Known Net Contributions and Portfolio Health inputs

- The opt-in saved Dashboard pair can also store Known Net Contributions plus the two separate Portfolio Health inputs: contribution coverage reconciliation and transaction review. Each group is checked independently. A missing, malformed, or coverage-mismatched group returns `{ "status": "unavailable" }` for that group only and does not hide the valuation pair, Metric Sheet, Allocation History, or the other health input.
- Matching synthetic covered generation, covered fingerprint, uncovered digest, identity, membership, settings, and valuation date now return `freshness` `current`. `updating`, `update_failed`, and `saved_not_established_current` stay distinct. Older or stale saved results are not labeled current. Shared market-table changes and valuation-date rollover invalidate the saved read so Dashboard falls back independently. Covered refresh remains limited to `transactions.services.create_transaction`.
- Dashboard reuses the existing pair GET and one finite check loop. On a verified group hit it skips the competing Known Net Contributions, reconciliation, or transaction-review read. A group miss falls back on that panel only. Contribution coverage and transaction review stay separate.
- `bootstrap_saved_dashboard` derives saved defaults in bounded resumable batches, detached from GET. It skips owners without a saved identity, fail-stops without advancing past a failed owner, and caps owners/fan-out at 8 with concurrency 1. `rollback_saved_dashboard_reads` sets `serving_enabled` false so clients fall back independently without editing source ledgers. Additive migration `portfolios.0012_dashboard_default_health_bootstrap` is authored for isolated databases only. Flags stay off by default. The signed refresh inventory bytes are unchanged.
- A local production-build synthetic measurement runner records saved-ready and current clocks. Independent current requires rendered contribution coverage. Post-commit navigation starts immediately and can observe Updating, then Current. Local timings are not hosted acceptance. Observer, bootstrap lock, and rollback persistence were later corrected in #170-fix-1.

## 2026-12-24 — #169-fix-1: isolate optional saved groups and keep their coverage snapshot

- Optional Metric Sheet and Allocation History groups now capture coverage before and after each calculator, drop only that group on a mismatch, and recheck group coverage at publication so a group-only source change cannot attach a stale payload to a newer digest. A group-only change after the snapshot drops that group without refusing the valuation pair or the other group.
- Each optional group build and best-effort coverage check runs in its own savepoint. A real database error inside one group does not poison valuation-pair publication. Diagnostics name the group and failure class without payload or secrets.
- Dashboard validates saved-group freshness against the same enums as the pair, ignores a lower check version for groups, and on fallback clears only the group that was actually held. An independent in-flight Metric Sheet or a selected non-ALL Allocation History result is kept. Flags stay off by default. No new migration.

## 2026-12-24 — #169: save default 1Y Metric Sheet and ALL Allocation History

- The opt-in saved Dashboard pair can also store the default 1Y Metric Sheet (`GET /analytics/performance-metrics`, no benchmark) and default ALL Allocation History as optional additive groups. Group success is not required to publish or read the Summary and 1Y Value History pair. Each group is checked independently for identity, coverage, and payload shape. A missing, malformed, or coverage-mismatched group returns `{ "status": "unavailable" }` for that group only and does not hide a matching pair or the other group.
- Metric Sheet coverage includes the pair uncovered digest plus `BenchmarkIndexConfig`. Allocation History coverage includes the pair uncovered digest plus asset display names. Unknown or changed group coverage is never labeled current. Default saved groups do not include a Metric Sheet benchmark or a non-ALL Allocation History range; those choices stay on independent reads. Supported cash-aware Metric Sheet behavior, empty scopes, missing observations, and warnings match the independent calculators. No finance formulas changed.
- Dashboard reuses the existing pair GET and the one finite check loop. On a verified group hit it skips the competing default Metric Sheet or ALL Allocation History read. A group miss falls back independently. Non-default Allocation History stays independent. Older versions and obsolete selections cannot apply a saved group over a current independent result. Flags stay off by default. Additive migration `portfolios.0011_dashboard_pair_report_groups` is authored for isolated databases only.

## 2026-12-24 — #168-fix-2: bound the saved-pair check loop

- Dashboard now observes a verified saved pair for one finite visible window of 8,000 ms, anchored to the current navigation or selection. Result versions, inactivity, and visibility changes do not restart that window. Checks run only while the document is visible, never overlap, and abort on cleanup or window timeout. The client uses a 400 ms default cadence before advice and clamps `next_check_ms` to 400–2,000 ms. Obsolete or decreasing versions are ignored. Summary and Value History still replace together.
- When the window ends, a stable synthetically saved result stays labeled saved and is not automatically checked again. Updating, failed, or unknown outcomes cannot claim current and fall back to independent Summary and Value History reads. Covered commits inside the window still keep the prior pair visible as Updating and then replace both results. Browser timings remain diagnostic; a delay after a five-second gate is not treated as a pass.

## 2026-12-24 — #168: refresh the saved valuation pair after a covered commit

- The opt-in saved Summary and default 1Y Value History pair can refresh after one covered public write: `POST /api/v1/transactions` through `transactions.services.create_transaction`. That commit locks pair set → owner revision → refresh work, checks the pre-write covered fingerprint against the trusted revision, then advances generation and coalesces one durable refresh row with the earliest dirty date. A rolled-back write advances neither. An untracked edit is not blessed by a later covered commit. Reads still never build, write, or enqueue.
- A matching stored pair stays visible while refresh is pending (`freshness: updating`) or after bounded retries fail (`update_failed`) only when the current covered fingerprint still matches the authorized revision. Uncovered source changes, including prices, FX, cash, Fixed Deposit rates and linked payouts, pending mutual-fund inputs, settings, membership, and untracked transaction inserts or edits, fail closed to independent Summary and Value History reads. A published pair is still labeled saved and is not a full Dashboard readiness claim. This remains a guarded synthetic slice, not production coverage.
- `POST /api/v1/portfolio/dashboard-valuation-pair/check` is a private, no-store version check. `POST /api/v1/portfolio/dashboard-valuation-pair/retry` requeues failed work only. `refresh_saved_dashboard_pair` claims eligible pending or expired work before the bound of eight, binds the job to the original pair identity, and publishes only with an unexpired lease and exact token. Late, obsolete, or superseded work cannot publish, downgrade, acknowledge a newer generation, or increment that generation's retry budget. Coalescence resets the generation-scoped retry budget. Idle work clears the dirty date. Latest and prior pair versions are retained.
- Dashboard keeps one non-overlapping check loop for the active saved selection, shows a neutral Updating cue, replaces both named results together, and falls back independently after an uncovered miss or the bounded observation window. Flags stay off by default. Publication and refresh remain limited to disposable in-memory SQLite or a proven loopback tmpfs PostgreSQL harness with no persistent mounts, remote Docker context, or libpq redirect. Live and hosted databases are refused. Additive migration `portfolios.0010_dashboard_pair_refresh` is authored for isolated databases only.

## 2026-12-22 — Dashboard summary cache no longer survives an account switch

- After logout, login, register, or session loss, the in-memory Dashboard Summary cache is cleared and in-flight reads from the previous identity cannot become the next session's cached All/EUR overview. A newly signed-in empty account therefore loads its own current value, realized P/L, invested amount, cash accounts, and allocation instead of reusing the previous user's settled Summary. Same-session Summary reuse is unchanged.

## 2026-12-21 — #165: batch cached market inputs in Holdings

- Authenticated `GET /api/v1/portfolio/holdings` still returns the same Assets and Compare payload after the authorized scope is resolved. Only that Holdings view opts into grouped cached stock/bond closes, mutual-fund NAVs, and the FX windows those closes need. Summary allocation, diagnostics, and other `build_holdings` callers keep the previous lookup path. Current NAV remains unrestricted; personal XIRR still uses the as-of-today NAV, and as-of NAV cache reuse stays on the opt-in Holdings path. Direct, inverse, and filled FX keep the existing point-lookup precedence. Folio identity, pending redemption, provisional NAV, bond purchase-price estimates, cash, bank cash, Fixed Deposits, and categories are unchanged. No new picker endpoint, persistent cache, or frontend request change.
- Local SQLite Holdings probe (synthetic All Portfolios / EUR fixture; not browser acceptance). Before: small/expanded `historical_prices` **7/23** (all `LIMIT 1`), `fx_rates` **3/7**, SQL **23/43**. After: **3/3** grouped price/NAV reads, `fx_rates` **2/2**, SQL **18/18**. Whole public Holdings responses matched pinned HEAD on the same small and expanded fixtures, All/owned scopes, and EUR/USD. Query-growth and payload cases: `test_holdings_market_inputs_165.py`. Evidence: `docs/performance/holdings-market-inputs.md`. Original-candidate local synthetic production-build Assets/Compare samples on a six-holding fixture stayed under five seconds; this correction did not remeasure those timings. Hosted readiness and fresh owned-scope navigation remain unverified.

## 2026-12-21 — #175: isolated backend verification while the dev app stays up

- `make test-backend` no longer shell-sources the maintainer `.env`. Incomplete Supabase DB-target probes run Django settings and the banner script from a disposable project root with no `.env`, so a checkout dotenv cannot fill missing cloud fields. Production settings and the banner still load the real project-root `.env`.
- Disposable backup/replace success and in-process cutover tests hide only `manage.py runserver` PIDs that were already visible when the test invocation started. A runserver started during the test, including the existing refusal cases, still hits the real host process-table guard. Production replacement, destination identity, writer-session fences, approval, rollback, and cleanup are unchanged. Maintainers do not need to stop the dev app to run the backend gate.
- The test-only replace launcher refuses before the CLI runs unless the caller names this checkout's replace script and presents explicit disposable `kpulla6_126_*` harness identity on loopback with a valid port. It then uses the production command's existing destination checks to prove an owned tmpfs target, and it refuses Compose or missing inputs. Operator `make backup-supabase REPLACE_PREPARED=…` stays unfiltered and still refuses any visible runserver. A runserver that appears after a disposable test invocation starts is still refused.

## 2026-12-21 — #176-fix-2: portable local readiness runner defaults

- Made the `#176` readiness runner safe to rerun from any checkout: default evidence is a unique ignored worktree `.orchestration/runs/signed-in-route-readiness-176/run-<stamp>/`, the Bowser session is unique per run, populated output directories are refused, and protected listeners are compared by discovered listening presence rather than hard-coded host PIDs. Measurement gates and the historical `#176-fix-1` baseline numbers are unchanged. Hosted Cologne/Ireland Direct remains unverified. See `docs/performance/signed-in-route-readiness.md`.

## 2026-12-21 — #176-fix-1: corrected signed-in readiness clock and gates

- Corrected the local `#176` readiness observer so Transactions review and contribution coverage wait for completed report-owned state and successful All/EUR reads, Fixed Deposit pending/discrepancy omission waits for those GETs, Asset Metric Sheet requires nonempty 1Y values, and `lastDefaultReadyMs` is the first full conjunction on an inert same-session `performance.now` clock. The corrected six-route matrix recorded 60/60 samples under 5.000 s on the same local synthetic fixture. Original `#176` Date.now evidence is retained separately. Hosted Cologne/Ireland Direct remains unverified. See `docs/performance/signed-in-route-readiness.md`.

## 2026-12-21 — #176: local signed-in readiness for the remaining six routes

- Recorded a repeatable local synthetic signed-in readiness baseline for Transactions, Cash, Fixed Deposits, Settings, representative Asset Detail, and representative Fixed Deposit Detail. The production frontend and disposable SQLite `:memory:` fixture ran on loopback only, All Portfolios / EUR, 1440×900, with five fresh and five warm samples per route. All 60 last-section times were under 5.000 s on this small local fixture. Hosted Cologne/Ireland Direct remains unverified. See `docs/performance/signed-in-route-readiness.md`.

## 2026-12-21 — #167: saved Summary and default 1Y Value History pair

- An explicitly enabled synthetic Dashboard can show one published Summary and default 1Y Value History pair for the signed-in saved default, display currency, membership, and valuation date. The pair is labeled saved and is not established current: writer coverage and refresh are not part of this slice. Independent Summary and Value History reads remain the default and the fallback.
- `GET /api/v1/portfolio/dashboard-valuation-pair` is authenticated, private, and `no-store`. It never builds or writes. A miss, mismatch, incomplete publication, or disabled flag returns no owner or scope payload. `KPULLA6_SAVED_DASHBOARD_PAIR` and `VITE_SAVED_DASHBOARD_PAIR` stay off unless set. Publication is limited to disposable in-memory SQLite through `publish_saved_dashboard_pair`. No live migration, backfill, worker, or refresh is included.
- Lookup binds the request to one resolved saved identity and fails closed if that identity changes before the response. Publication computes and stores both named results in one disposable SQLite snapshot, leaves no first-build placeholder on failure, and keeps the previous complete pair. Nominal `range_start`/`range_end` use the independent Value History range helper; actual series coverage can be shorter. The disposable guard requires `DJANGO_TEST_USE_SQLITE=1` and `:memory:` or the standard Django named in-memory URI. Dashboard pair reads verify response identity, cancel or time out, and ignore stale independent Summary or Value History responses after a later pair hit.

## 2026-12-21 — #174: remember the signed-in Dashboard default Portfolio

- Signed-in users can save All Portfolios or one owned active Portfolio as the Dashboard default in Settings. Fresh Dashboard loads wait for settings and the owned Portfolio list, then use that saved scope with the saved display currency for the first scoped report requests. No saved preference uses All Portfolios. Header browsing still changes only the current view and does not write the Dashboard preference. Other routes still start on All Portfolios. Applying the saved Dashboard scope does not rewrite display currency or re-save settings.
- `GET/PUT /api/v1/settings` now include `dashboard_default_scope` and `dashboard_default_portfolio_id`. Currency/tax-only updates write only the supplied fields and preserve the saved default. PUT requires an explicit Dashboard scope when a Portfolio id is supplied, rejects another user's, missing, or inactive Portfolio with 404, and leaves the previous preference unchanged. GET hides an ineligible saved id and falls back to All Portfolios. Additive migration `settings_app.0004_appsettings_dashboard_default` is authored for isolated databases only; this note does not authorize live migrate or rollout. Saved Dashboard reports remain unimplemented (#167).
- A successful Settings save updates the in-memory Dashboard preference from the PUT response. The next Dashboard visit uses that saved default without a second settings write. Tax/currency-only saves omit Dashboard default fields and keep the current header selection. If `GET /settings` fails, unrelated signed-in routes keep the prior All/EUR fallback; Dashboard shows an explicit error and does not issue guessed scoped reads. A Portfolio-list transport error while validating a saved single-Portfolio default is also an explicit Dashboard error; a successful list that no longer contains that Portfolio still falls back to All Portfolios.

## 2026-12-18 — #152: keep Transactions review panels mounted as the ledger settles

- Transactions no longer remounts Contribution coverage review or Transactions requiring review when the activity ledger moves from loading to ready/empty/error. Those panels stay one stable instance for the page lifetime, so default navigation with an established portfolio scope/currency issues one same-key reconciliation-report GET and one same-key transaction-review GET unless the scope actually changes or an explicit mutation refresh runs. Reviews can finish while the ledger is still pending. Hash links, review errors, non-default scope, and ledger behavior are unchanged. No global request cache/deduper and no serializing reviews behind the ledger. Dashboard scheduling is unchanged.
- Vitest covers the formerly-red deferred same-key assertion (reviews complete while ledger pending; still one GET after ledger settle) and a genuine portfolio-scope change refetch. Hosted signed-in browser re-measure is left to Orcha; no post-fix wall-time claim here.

## 2026-12-18 — #151: start default Dashboard data without scroll

- Dashboard starts Summary and Value History independently when settings/scope are ready, and starts Metric Sheet and Allocation History automatically without viewport gating, Load clicks, or waiting on Summary completion/success. Cumulative return / TWROR stay Summary-gated; selection-required reports stay selection-gated; panel-local failures, stale isolation, and genuine empty completion are preserved.
- Two build-time scheduling candidates for review: **A** all-immediate (tentative review-only default) and **B** primary-first with a **single lower-panel slot** (`VITE_DASHBOARD_DEFAULT_FETCH_CANDIDATE=A|B`): Metric Sheet after the primary wave, then Allocation History only when that slot frees on current-key Metric Sheet success/empty/failure (#151 fix-1). Stale Metric Sheet completions do not unlock another key; settled Allocation is not refetched on unrelated Metric Sheet range changes. Vitest covers both orderings, no-scroll starts, Summary pending/fail, scope/range, empty vs error, and B slot behavior. Hosted signed-in production-build acceptance was not run (no authorized Playwright session); five-second page target is not claimed. See `docs/performance/dashboard-default-fetch-scheduling.md`.

## 2026-12-18 — #150: wait for established scope before Assets Holdings

- Assets no longer calls Holdings with guessed defaults while display settings are still loading. It waits for the established Portfolio selection and display currency, then issues one necessary initial Holdings request. Genuine selection changes and explicit retry still refetch; stale in-flight completions cannot replace a newer selection. Compare is unchanged. No persistent Holdings cache and no in-flight sharing were added (production-build synthetic overlap was the pre-ready guessed request, not identical concurrent overlap after readiness).
- Synthetic timing-only production-build fixture observer (not signed-in hosted acceptance; no cookies/headers/bodies retained): delayed settings vs Holdings GET. Before: **2** holdings starts (guessed `all`/`EUR` then established currency). After: **1** holdings start with the established currency for All/EUR and saved non-EUR. Evidence under `.orchestration/runs/kpulla6-150/evidence/`. Live signed-in Playwright session was unavailable at preflight — hosted browser acceptance remains blocked for Orcha.

## 2026-12-18 — #149: reuse Pending Redemption inputs in Portfolio Metric Sheet

- Portfolio Metric Sheet reuses one request-scoped `#133` `PendingRedemptionInputs` bulk load for return-value series and inception-to-today XIRR (authorized scope/date/folio/timing) instead of repeating open/orders SELECTs per mutual-fund holding. Independent `RedemptionValuations` dated reports stay separate. Numbers, gaps, estimate/review warnings, unavailable return qualifications, FIFO, and receipt timing are unchanged; selected history window remains distinct from full-history XIRR.
- Hosted read-only Metric Sheet probe (All Portfolios / EUR / 1Y; existing diagnostic harness; PostgreSQL transaction forced READ ONLY; not browser acceptance). Before: redemption SELECTs **81** / SQL **298** / wall **12.61 s**. After: redemption SELECTs **13** / SQL **230** / wall **9.39 s** (exact repeats **151→95**). HTTP 200. Evidence under `.orchestration/runs/kpulla6-149/`. Retained regressions: query growth with holdings, folio isolation across portfolios, Monday 20×INR10 estimate → Thursday INR195 receipt (`test_portfolio_metric_sheet_pending_redemption_queries.py`, `test_pending_redemption_reporting_api.py`).

## 2026-12-18 — #148: reuse Pending Redemption inputs in Holdings

- Holdings (and MF Asset Detail) reuse the request-scoped `#133` `PendingRedemptionInputs` bulk loader for authorized portfolio scope instead of repeating open/orders SELECTs per mutual-fund holding. Folio identity, FIFO units, estimate/review warnings, and pending vs received cash rules are unchanged; Metric Sheet propagation remains `#149`.
- Hosted read-only Holdings probe (All Portfolios / EUR; existing diagnostic harness; PostgreSQL transaction forced READ ONLY; not browser acceptance). Before: redemption SELECTs **112** / SQL **245** / wall **8.70 s**. After: redemption SELECTs **2** / SQL **135** / wall **4.88 s** (exact repeats **177→79**). HTTP 200. Evidence under `.orchestration/runs/kpulla6-148/`. Retained regressions: Monday 20×INR10 estimate → Thursday INR195 receipt (delta INR5), statement-amount priority, and unavailable-value warnings (`test_portfolio_holdings_pending_redemption_queries.py`, `test_pending_redemption_reporting_api.py`).

## 2026-12-18 — #147: batch Value History range and starting price/NAV observations

- Value History loads chart-range HistoricalPrice rows and one earlier eligible starting observation per instrument with bounded multi-instrument queries (windowed as-of for stock/bond/MF; single MF range IN-list), not one SQL call per holding and not a full-history scan to find the start. Existing date boundaries (including the seven-day load lookback), eligible observations on the emit boundary, missing starts, stable latest-row selection, Scheme Code identity, case normalization, stock legacy-untyped and verified bond types, estimates/gaps/warnings are preserved. Matching range/as-of reads reuse the request-scoped observation cache within a request (including All Portfolios child series); unlimited latest remains separate (#146).
- Hosted read-only backend probe (All Portfolios / EUR / 1Y Value History; existing diagnostic harness; PostgreSQL transaction forced READ ONLY; not browser acceptance). Predecessor `#146` Orcha after: Value History price/NAV **36** (**8** range / **24** as-of-or-bootstrap / **4** unlimited latest), SQL **116**, wall **5.27 s**. After #147: price/NAV **12** (**4** range / **4** as-of-or-bootstrap / **4** unlimited latest unchanged), SQL **92**, wall **6.06 s** (wall variance; SQL count is the ticket metric). HTTP 200. Evidence under `.orchestration/runs/kpulla6-147/`.

## 2026-12-18 — #146: batch latest price and NAV reads for Summary and Current Value

- Latest stock/bond closes and mutual-fund NAVs for Summary and shared Current Value (including Value History’s current-value caller) load with bounded `HistoricalPrice` queries via windowed latest-per-instrument selection, not one SQL call per holding and not a full history scan. Within one request, identical eligibility rules reuse a request-scoped observation cache so allocation holdings do not repeat valuation lookups; as-of and chart-range/starting observations stay separate (#147). Bond vs stock/legacy-untyped eligibility, Scheme Code identity, ordering/tie-break, missing observations, and purchase-price bond estimates are preserved.
- Hosted read-only backend probe (All Portfolios / EUR; existing diagnostic harness; PostgreSQL transaction forced READ ONLY; not browser acceptance). Predecessor `#145` fix-1 after: Summary **104** price/NAV calls (**97** unlimited latest / **7** as-of), SQL **297**, wall **12.33 s**; Value History **56** price/NAV (**24** unlimited latest / **24** as-of-or-bootstrap / **8** range), SQL **136**, wall **5.42 s**. After #146: Summary price/NAV **11** (**4** unlimited latest / **7** as-of unchanged), SQL **204**, wall **9.86 s**, exact repeats **157→84**; Value History price/NAV **36** (**4** unlimited latest / **24** as-of-or-bootstrap / **8** range), SQL **116**, wall **5.42 s**. HTTP 200 both endpoints.

## 2026-12-17 — #145: batch repeated FX reads for Summary and Current Value

- Summary, shared Current Value, and Value History reuse request-scoped FX lookups for former point-conversion paths: `load_fx_rate_maps_direct_for_dates` (direct-preference; sparse fill windows only, merge overlapping/adjacent, skip intervening history) plus memoized point/fill results. Existing `load_fx_rate_maps` consumers (including Realized P/L and `RedemptionValuations.reports`) keep legacy last-observation inverse assignment and do not seed the exact point cache from map rows. Missing rates stay unavailable (not zero); no future rates.
- Hosted read-only backend probe (All Portfolios / EUR, existing diagnostic harness; PostgreSQL transaction forced READ ONLY; not browser acceptance). Post-#144 reference was Summary **122 FX / 102 exact repeats**, Value History **18 FX**. Original #145 before: Summary FX **130** / exact **108**, SQL **410**, wall **17.39 s**, driver **15.60 s**; Value History FX **22** / exact **10**, SQL **152**, wall **6.88 s**, driver **6.07 s**. Fix-1 after (legacy maps restored, direct sparse helper only on point paths): Summary FX **17** / exact **2**, SQL **297**, wall **13.98 s**, driver **12.08 s** (FX driver **0.77 s**); Value History FX **6** / exact **1**, SQL **136**, wall **6.14 s**, driver **5.25 s** (FX driver **0.31 s**). HTTP 200 both endpoints.

## 2026-12-16 — #144: share Current Value between Summary and Value History

- Summary and Value History use one `compute_scope_current_value` for the same authorized scope, valuation date, and display currency (remaining investments, broker/bank cash, FDs, and pending amounts counted once). Value History terminal alignment no longer rebuilds full Summary; it gates on valuation FX only (missing Realized P/L income FX still warns in Summary but does not block today-only chart alignment). Gaps are not filled; older points are unchanged; unavailable Current Value still writes null on a non-gap today point.
- Dashboard starts Value History (`metric=value`) when settings/scope are ready without waiting for Summary; cumulative return/TWROR keep the Summary-ready gate. Overview and chart failures stay local. All-scope Summary keeps cash-only empty totals, sale_gains without bank realized, float aggregation order, pending FX that may gate chart valuation without rewriting Summary aggregate FX/warnings, timeseries reuse of child valuations, and named per-child XIRR warnings on the Summary path only (never on Current Value / Value History).
- Hosted read-only Value History backend probe (All Portfolios / EUR / 1Y, existing diagnostic harness; not browser/page acceptance; database conditions/date can differ): baseline `b27d919` snapshot **486 SQL / 22.05 s**; local changed code against hosted DB **148 SQL / 5.84 s**. That backend check preceded this warning-only Summary correction, which does not touch the Value History path. Further full-page verification remains. Do not treat preliminary Summary timings as final.

## 2026-12-15 — #131: stage separately named PG17 Compose fallback

- Default `docker-compose.yml` now uses `postgres:17` on exact Docker named volume `kpulla6_postgres17_data` (Compose `name:`), keeping service `postgres` / container `kpulla6_postgres` / publish `5432:5432` / local DB credentials policy unchanged. It does not mount the legacy PG16 volume.
- Docs record empty-until-restored staging, Orcha-owned start/migrate/pre-backup/exact-restore pause, preserved checkout PG16 volume `kpulla6_kpulla6_postgres_data`, and manual paired engine/volume rollback with no deletes, failover, or Supabase sync-back. Live restore is not claimed here; Django remains on Supabase until separately restarted.

## 2026-12-15 — #130: canonical collation-independent backup table digests

- Prepare and replace SQL evidence now share `scripts/acceptance/canonical_table_digest.py`: pin UTC/ISO/`extra_float_digits=3`/`bytea_output=hex` via `SET LOCAL`, order rows by UTF-8 bytes (not text collation), and aggregate fixed-width per-row SHA-256 hex (built-in `sha256(bytea)`, no pgcrypto) so identical data matches across PG16/PG17 and opposite session formatting without weakening scope, count, FK, sequence, cash, valuation, or idle guards. Table identifiers are validated before COUNT/digest SQL on public and incoming-schema collectors.
- Disposable PostgreSQL regressions cover opposite collations/insert order/GUCs (asserting legacy divergence), incoming-schema path, true identical-byte duplicate removal, value failures, unsafe-table rejection before SQL, and no caller-transaction commit. Operator runbooks note the fingerprint change; live Session-pooler re-verify and #131 remain Orcha-gated.

## 2026-12-14 — #134: progressive dashboard overview-first loading

- Dashboard renders the shell, section nav, and honest headline placeholders (not zeros or prior-scope values) while settings/summary load; headline KPIs paint from summary without waiting on Value History, Metric Sheet, or Allocation History.
- Value History starts only after a successful summary for the current scope/display currency. Metric Sheet and Allocation History fetch when their panels approach the viewport (IntersectionObserver with a small root margin) or via an explicit Load control when the observer is unavailable.
- Chart and secondary-panel failures stay local; overview, Portfolio Health review links/warnings, and navigation remain usable. Selection-bound results (including metric/range/benchmark, Net Contributions, and reconciliation status) are keyed to the current request identity so the first render after a control or scope change does not show a prior success or error; in-flight responses for other identities are ignored.

## 2026-12-14 — #133: bulk-load pending-redemption inputs on portfolio summary

- Portfolio summary reuses one request-scoped pending-redemption load for MF holdings, allocation buckets, and XIRR terminal valuation instead of repeating open/orders SELECTs per holding.
- Observable summary values and pending-receivable behavior are unchanged; hosted all-scope summary probe dropped pending-redemption SELECTs from 361 to 13 and wall time from ~41 s to ~18 s (see `docs/performance/dashboard-read-baseline.md`).

## 2026-12-14 — PR #129 fix-1: pin readiness to owned loopback despite ambient libpq

- Readiness/plain verifier connects now always set explicit loopback `hostaddr` (derive from literal loopback `host`; require it for TLS DNS aliases), pin `sslmode`/`gssencmode`, and refuse non-loopback routes so ambient `PGHOSTADDR`/`PGSSLMODE` cannot hijack disposable probes.
- Prepare inspect-only publish/tmpfs checks run before the readiness login; diagnostics omit raw driver connect text. Unit/mock + poisoned-`PGHOSTADDR` Docker regression added beside the held-init proof.

## 2026-12-14 — PR #129: wait for usable PostgreSQL TCP on disposable fixtures

- Disposable backup/replace and related startup probes now wait for authenticated `SELECT 1` on the owned published loopback port (same TLS mode as the caller) instead of socket-only `docker exec pg_isready`, which can pass against the official image temporary init server while host TCP still fails.
- Shared helper: `scripts/acceptance/pg_tcp_readiness.py`. Regression holds init open to prove the socket false-ready race. CI `verification.yml` preloads `postgres:16` and `postgres:17` so PG17 cases are not skipped for missing images. Ordinary SQLite test behavior unchanged.

## 2026-12-13 — #127 fix-2: correct proposed PG17 Compose activation runbook (docs only)

- Proposed future PG17 fallback docs now match `#126` production identity: service `postgres`, container `kpulla6_postgres`, expected Compose project, inspected publish port, and exact named volume `kpulla6_postgres17_data` via Compose `name:` (not a side `postgres17` / `kpulla6_postgres17` service, not a project-prefixed volume lookalike).
- Activation sequence is separately approved controlled stop → switch → start (no simultaneous duplicate active names); preserve untouched PG16 volume; initialize Django schema on the empty PG17 DB with isolated local migration-owner config before any `REPLACE_PREPARED`; scratch/staged harness names remain ineligible. Manual rollback without deletes; production Compose unchanged.

## 2026-12-13 — #127 fix-1: bind replacement to exact PG16/PG17 volume classes

- Production replace PGDATA identity now parses the exact Docker named volume mounted at `/var/lib/postgresql/data` (no substring match). Allowed classes: legacy `kpulla6_postgres_data` (PG16) and separate `kpulla6_postgres17_data` (PG17). Bind/tmpfs/unknown/conflicting mounts refuse. Verified server major must match the volume class before local dumps/writes.
- Managed `*.pooler.supabase.com` backup endpoint overrides require port `5432`, explicit paired `role.project-ref` backup credentials, and matching Direct `db.<ref>.supabase.co` project-ref when known (cross-project refused before connect). Synthetic non-pooler aliases unchanged.
- Docs: proposed future Compose PG17 service on `kpulla6_postgres17_data` (production `docker-compose.yml` unchanged), bootstrap/import under separate approval, rollback to untouched PG16 volume. Disposable owned named-volume mount-shape proof + unit negatives.

## 2026-12-13 — #127 PG17→17 recovery rehearsal (prepare/replace)

- `#125`/`#126` same-major prepare/replace now admit **16→16 and 17→17**: allowlisted client/verifier image chosen from the verified server major (`postgres:16` / `postgres:17`); mismatches and unsupported majors stop before replacement writes. Prepared manifest `compatibility` majors gate replace (refuses 17 archive → 16 destination).
- Exact non-public provider schema `pgbouncer` owned by role `pgbouncer` is admitted and excluded from dump/destination; wrong ownership and lookalikes refuse. Optional all-or-none backup-only endpoint override (`KPULLA6_SUPABASE_BACKUP_DB_HOST` / `_PORT` / `_SSL_ROOT_CERT`) for session-pooler dump source without changing Django Direct settings; dotted pooler usernames accepted.
- Disposable PG17 prepare+replace + retention proof: `./scripts/acceptance/run_supabase_pg17_recovery.sh`. Runbook documents separately approved PG17 Compose fallback on a **new uniquely identified volume** (never reattach PG16 volume to PG17; no automatic failover). Production Compose / selector / cutover unchanged.

## 2026-12-13 — #127 fix-1: optional disposable skip + nonsuperuser restore owner

- Disposable 16→17 fixtures skip under ordinary pytest/`make test-backend` when Docker, venv, or `postgres:16`/`17` are missing; `run_supabase_pg16_to_17_rehearsal.sh` fails loudly and sets `KPULLA6_127_REQUIRE_DISPOSABLE=1`.
- Destination restore now uses a dedicated nonsuperuser migration-owner (not `POSTGRES_USER` bootstrap): `NOSUPERUSER`/`NOCREATEDB`/`NOCREATEROLE`/`NOREPLICATION`, bootstrap-owned provider sentinel, migration/table inventory equality, runtime DML + privilege denials.

## 2026-12-13 — #127 disposable PG16→17 initial-migration rehearsal

- Added an explicit **initial-migration-only** compatibility path: precisely PostgreSQL **16→17** when both `pg_dump` and `pg_restore` are major **17** (`allow_initial_migration_forward` on `assert_pg_clients_compatible`). Default same-major criteria and `#125`/`#126` prepare/replace checks stay unchanged; reverse 17→16, other cross-major pairs, and wrong client majors still stop before restore.
- Disposable proof on owned `kpulla6_127_*` tmpfs containers + bridge network: PG17 dump client → PG16 source, PG17 `pg_restore` as separate migration-owner, runtime oracle (cash EUR `1000.00` / CV `1500.00`), managed-sentinel exclusion, source preserved. Runbook documents required 17 tools, stop conditions, `#125`/`#126` lack of PG17→PG16 recovery, and that fallback strategy + cutover remain separately approved. No live DB/Compose/selector changes.

## 2026-12-13 — #126 fix-4: refuse Django runserver from any worktree

- Host Django guard no longer scopes to the current checkout: any visible `manage.py runserver` on the Mac refuses replacement (Compose postgres is shared across worktrees). Removed cwd/lsof classification; still no process-environ reads or cmdline printing; fail closed on inspection errors.

## 2026-12-13 — #126 fix-3: refuse running local Django without a DB session

- Replacement now fails closed when a KPulla6 `manage.py runserver` / `make backend|dev` process is present on the host, independent of `pg_stat_activity` and `KPULLA6_DB_TARGET` (Django may be healthy with no open DB connection between requests). Rechecked before approval and near the fence; does not read process environments or print command lines; discovery failure refuses. Database session idle checks and the server fence remain. Stop with `make stop-backend` before retrying.

## 2026-12-13 — #126 fix-2: keep fence until durable accept; Compose wildcard bind; safe dump/Make

- Cutover keeps `ALLOW_CONNECTIONS=false` from pre-swap through post-swap SQL verification and durable completed publication; held owner connection verifies public SQL + schema OID while fenced; Django valuations reuse verified scratch evidence. Late writers refused; rollback stays under the fence until old public is confirmed; fsynced `recovery_journal.json` distinguishes publication success vs still-fenced/cleanup failure (prune only after open + cleanup).
- Production accepts the repo’s existing Compose `5432:5432` wildcard publish while connecting only via `127.0.0.1` after socket/TCP identity proof; harness still requires explicit loopback + tmpfs. Non-local HostIp refused.
- Incoming restore stages via owned scratch schema-rename + `pg_dump` (no COPY-payload `public.` rewrite). Make exports `REPLACE_PREPARED` with `$(value …)` so `$(shell …)` / `$` are not recursively expanded.

## 2026-12-12 — #126 fix-1: identity pin, transactional schema cutover, safe Make path

- Destination identity now requires inspected loopback publish port, Compose service label exactly `postgres`, named volume `kpulla6_postgres_data` (or harness tmpfs), and matching `system_identifier` + database OID from container local-socket `docker exec` vs host TCP (no ambient `POSTGRES_PORT` / libpq steering). Harness claimed port must equal inspected port.
- Cutover uses owned-schema staging + committed `ALLOW_CONNECTIONS` fence + one transactional `ALTER SCHEMA` swap (PG16 cannot run `ALTER DATABASE RENAME` in a transaction). Retains outgoing schema until completed publication; post-swap/manifest failures roll back; `recovery_journal.json` on interrupt; no `pg_terminate_backend`. Local-pre archive verified by scratch restore before approval; staged digests rechecked; production `REPLACE_FAULT` env removed.
- Make passes `REPLACE_PREPARED` via exported env (`_backup-supabase-replace`) without shell-quoting the path (hostile metacharacters cannot inject).

## 2026-12-12 — Approved local fallback replace + three completed sets (#126)

- Extended `make backup-supabase` with optional `REPLACE_PREPARED=<prepare-stamp-path>`: default remains `#125` prepare-only. Replacement consumes a verified prepare artifact, dumps the current local fallback first, requires exact TTY approval bound to prepared/local digests + destination identity + pre-counts, restores into an owned temp DB, verifies, then advisory-locked rename-swaps onto positively identified Compose `kpulla6_postgres` (or owned `kpulla6_126_*` harness only). Destination never follows `KPULLA6_DB_TARGET` / cloud credentials; Supabase is never written.
- Publishes completed sets under `backups/supabase-completed/` (cloud + local-pre + manifest); retains latest three by `success_time_utc`; declined/failed attempts leave local unchanged and never prune last-good sets. Shared exclusive prepare/replace lock; idle-session and content-revision drift guards. Docs: replace how-to + make/database updates. Synthetic disposable PostgreSQL + PTY acceptance only.

## 2026-12-12 — #125 fix-2: snapshot-tied Django valuation and public object scope

- Source Django portfolio valuation now begins `REPEATABLE READ READ ONLY` and imports the exported snapshot (`SET TRANSACTION SNAPSHOT`) while the exporter stays open; source and verifier share a pinned as-of date. Concurrent post-export writes are gated so valuation + dump still see the pre-mutation state.
- Inventory refuses unexpected public views/functions/foreign tables/procedures; dump archive text is validated against those statements. Verifier checks positively assert loopback publish + tmpfs PGDATA before restore. Added fail-closed pg_dump and restore regressions without pruning sibling artifacts.

## 2026-12-12 — #125 fix-1: real dump transport, exported snapshot, exact inventory

- Dump uses one `postgres:16` `pg_dump` client with ordinary DNS and single-file CA mount (no host-gateway cloud rewrite; no source-container/`docker exec` or production fallback-watch bypasses). Source evidence + dump share an exported `REPEATABLE READ READ ONLY` snapshot (`pg_dump --snapshot`); concurrent post-snapshot writes are proven ignored.
- Exact Django public-table/sequence inventory before dump; verifier cleanup by captured container id; private artifact root under `backups/supabase-prepare` with `dump_sha256`; credential-safe terminal output. Acceptance exercises real `make backup-supabase` on synthetic TLS + Docker DNS with unrelated app selector and nontrivial password/CA path.

## 2026-12-12 — Supabase recovery-backup prepare only (#125)

- Added `make backup-supabase` (prepare phase): explicit Supabase source validation independent of `KPULLA6_DB_TARGET` / SQLite, `verify-full` + read-only/`REPEATABLE READ` dump of application `public` schema, disposable owned verifier (`kpulla6_125_*` tmpfs/loopback; never Compose `kpulla6_postgres`), evidence compare beyond counts (migrations, FK, sequences, cash, portfolio CV under cached prices), private `backups/supabase-prepare/` artifacts marked `prepared_not_completed_set` (not a completed retention set; no local replace/prune — `#126`).
- Optional dedicated SELECT-only backup role (`KPULLA6_SUPABASE_BACKUP_DB_*`); fail-closed incomplete config and fault paths (dump/privilege/archive/version/verification). Docs: how-to + make/env/database references. Synthetic TLS acceptance only; no live Supabase/`.env`/market calls.

## 2026-12-12 — #124 review: runtime Django identity and runbook precision (fix-1)

- Disposable rehearsal now serves the restored portfolio summary under **runtime** credentials and asserts `current_user` / `current_database`; admin denials use `InsufficientPrivilege`; distinct destination managed-schema marker is created before restore and left untouched; dump vs restore client majors compared before restore writes; source archive invariance anchored pre/post dump before the deliberate runtime DML probe.
- Guide keeps legacy/unset selector for day-to-day local use; documents one-off owner migrate then `make backend` with runtime; warns that `make dev`/`make refresh` migrate first; conditions blanket `public` GRANTs on an app-only inventory; adds a short private owner verification checklist.

## 2026-12-12 — Secure Supabase setup guide and synthetic migration rehearsal (#124)

- Added owner-facing how-to for Supabase setup (region/MFA, direct vs session pooler for persistent Django / Mac IPv4, CA + `verify-full`, runtime vs migration roles, Data API off, no initial IP allowlist / credential-holder risk, VPN diagnosis, future host move) with redacted `KPULLA6_*` examples, version-compatibility safe-stop, consistent-snapshot plan, rollback, and two explicit authorization boundaries for real migration and cutover (`#127`).
- Added disposable PostgreSQL acceptance: owned source/destination tmpfs containers, app-only `pg_dump`/`restore` (managed-schema sentinel excluded), runtime role DML vs admin denial, bounded post-migration grants, FK/sequence checks, independent cash/summary oracle (EUR cash 1000 + AAPL 500 → CV 1500), and major-version mismatch abort before restore. Helpers in `scripts/acceptance/supabase_rehearsal_lib.py`.
- No live Supabase provisioning, no Compose/`kpulla6_postgres` use in the harness, no application schema/models/frontend/Compose changes, no `#125`/`#126` backup feature, no cutover.

## 2026-12-12 — Database target review corrections (#123 fix-3)

- Top-level `make refresh` acceptance (both selector directions) replaces the wrapper-only seam; durable AAPL price counts logged before/after.
- `make dev` preserves `VITE_API_BASE_URL` absence when unset in root/process so frontend Vite dotenv is not masked; explicit empty root/process values still forward.

## 2026-12-12 — Database target review corrections (#123 fix-2)

- `make dev` restores `VITE_API_BASE_URL` from the project dotenv into the frontend process only (process overrides still win); backend secrets from `.env` are not forwarded to npm.
- Disposable two-database acceptance proves operator-facing refresh writes cached prices only to the selected target (local and supabase/TLS directions) with stubbed providers and no Compose postgres.

## 2026-12-12 — Database target review corrections (#123 fix-1)

- `make dev` now aborts when migrate fails (no backend/docs/frontend start). Application Make wrappers load dotenv only via Python (`load_dotenv`), so process overrides (including SQLite) stay aligned with Django and are not overwritten by shell-sourcing `.env`.
- Supabase options set `gssencmode=disable`, require a readable CA file, reject URL/credential-shaped discrete fields, omit invalid selector/sslmode values from errors, and clear ambient libpq routing vars such as `PGHOSTADDR` for explicit targets. Refresh routing covered by a synthetic selected-target seam; disposable TLS fixture re-run.

## 2026-12-12 — Explicit database target and safe command banners (#123)

- Added `KPULLA6_DB_TARGET` (`legacy` default / `local` / `supabase`) with fail-closed resolution in `backend/config/db_target.py`. Explicit modes use only their own settings; SQLite (`DJANGO_TEST_USE_SQLITE=1`) still wins over incomplete cloud config; no automatic fallback.
- Supabase connections force psycopg `sslmode=verify-full` with an explicit CA path; insecure sslmode overrides are rejected. Disposable loopback TLS tests cover trusted CA accept and untrusted/mismatched rejection.
- `make dev`, migrate, seed, market-data sync/`make refresh`, and related app commands print a credential-safe target banner via `scripts/with_db_target.sh` / `manage.py`. Local Compose maintenance (`make db`, `backup-db`, …) stays explicitly local and does not follow the cloud selector. `make refresh` remains market-data refresh only.
- Documented selector variables, restart requirement, local-command boundaries, TLS/no-fallback, and `make dev` vs SQLite tests in `docs/database.md`, env/make references, and `.env.example`. No provisioning, live migration, schema/API/frontend changes, or #124–127 backup/cutover work.

## 2026-12-11 — Bond purchase-price estimates

- Verified bonds now use fixed remaining FIFO purchase prices, excluding fees, when an applicable cached market price is absent. Holdings, summaries, Allocation History and value/performance history qualify the estimate. Actual cached prices take precedence without rewriting earlier observations; fully redeemed bonds contribute no value. No synthetic price-cache rows or financial postings are created.

## 2026-12-11 — Explain allocation gaps and reveal funding review

- Allocation History names each held asset with missing cached prices and the affected observation dates/count. Gaps remain explicit; transaction cost is not substituted for historical market value.
- Review funding scrolls to and focuses the selected cash record editor, explains its purpose, offers Close, and keeps an already external record selected as external until the user explicitly chooses revocation.

## 2026-12-11 — Savings withdrawal transfer evidence

- Contribution review can now recognize a verified link between an existing imported savings debit and an explicitly selected imported broker credit. Linking validates the postings and exclusive claim without creating cash or changing balances. Opening/closing balance evidence and revision-bound coverage confirmation remain required.


## 2026-12-09 — Combined final acceptance evidence gaps (#119 fix-1)

- Closed remaining #119 gaps on the same pinned tip `61245211402171c70508314faa485efd76ce8944` without application code changes: Chrome clicked Pending 119 MF completion, redemption receipt, and NAV verification (cash ₹1,750 / 25 units / CV ₹2,000·€20 vs independent oracle); disposable PostgreSQL pending-purchase, redemption, and completion locks (2+2+2) on identity-asserted tmpfs containers stopped by captured container id; strengthened read-path provider-ban with sentinel counts on authenticated summary/allocation/history before and after explicit mocked stock-price fetch failure.
- Prior `#119` disposable SQLite and Bowser evidence retained; fix-1 uses new `acceptance-fix1.sqlite3` and harness under `.orchestration/runs/kpulla6-119-fix-1/`. Acceptance docs updated; rollout checklist still not executed. No live DB read/correction, commit, parent closure, or main merge.

## 2026-12-09 — Combined final acceptance gate (#119)

- Reran full SQLite backend (2040 passed / 45 skipped), Vitest (871), build, docs, and migration-drift checks on pinned Morecharts tip `61245211402171c70508314faa485efd76ce8944`.
- Disposable PostgreSQL concurrency proved review/funding confirmation (17), import/apply (3), transfer (3), correction (2), and unit consumption (2) on identity-asserted tmpfs containers, then tore them down.
- Isolated Chrome via Bowser on `127.0.0.1:5180`→`:8019` reused the synthetic broker/savings oracle (CV €1,518.45 / NC €1,480), Portfolio Health coverage navigation, checkpoint supersession, stale 409 / missing 404 refresh, pending estimated scope, linked charts, portfolio boundary 404, and mocked provider failure with outbound deny.
- Acceptance report and non-executed rollout/correction-preview checklist: [morecharts-119-2026-12-09.md](acceptance/morecharts-119-2026-12-09.md), [morecharts-119-rollout-checklist.md](acceptance/morecharts-119-rollout-checklist.md). No live correction, schema change, commit, parent closure, or main merge.

## 2026-12-09 — Final Scalable Chrome evidence gaps (#118 fix-1)

- Extended `test_morecharts_118_scalable_gate.py` with audited statement correction of an owned synthetic source and per-account broker/bank checkpoints whose opening/closing cash is derived from the imported statements.
- Bowser harness under `.orchestration/runs/kpulla6-118-fix-1/` activates the Portfolio Health coverage link, exercises checkpoint supersession and stale/404 confirmation refresh in Chrome, and demonstrates linked performance hover/range plus Allocation History range (not chart-node counts).
- Acceptance report updated: [morecharts-118-2026-12-09.md](acceptance/morecharts-118-2026-12-09.md). No live correction, schema change, or #119 work.

## 2026-12-09 — Final Scalable acceptance gate (#118)

- Recorded Final Scalable gate acceptance on synthetic broker/savings statements with an independent hand oracle (Current Value 1518.45, Net Contributions 1480, Realized 18.45 after bond coupon). Transfers, migration, and principal stay out of contributions/income; costs/tax/refunds net once.
- Added focused regression `test_morecharts_118_scalable_gate.py` and a rerunnable Bowser harness under `.orchestration/runs/kpulla6-118/` (isolated SQLite `:8001` / Vite `:5174`, mocked providers, disposable PostgreSQL locking). Chrome evidence covers dashboard cards, contribution-coverage navigation, allocation history, and performance charts.
- Acceptance report: [morecharts-118-2026-12-09.md](acceptance/morecharts-118-2026-12-09.md). No live correction, schema change, or parent/#119 closure.

## 2026-12-08 — Pending dashboard and imported funding integration (#117)

- Combined regression coverage follows native broker/savings funding, pending purchase completion, redemption receipt/verification and source revisions across selected and All Portfolios scopes with cached FX. Cash, units, contributions and income are counted once; unsupported profit/returns stay unavailable.
- Synchronized performance panels retain the dated statement-supported, estimated or unavailable pending-proceeds qualifier alongside independently valued money and null unsupported returns.
- Pending panel FX is loaded once per date range, including missing-rate results; purchase-only dated values carry an Estimated qualifier. Mixed-currency cash history replays all events in date order so current allocation and summary agree.
- Completed purchases retain Estimated on historical performance panel dates from payment up to (excluding) the NAV recognition date, using the same pending-cost interval as valuation. Completion does not erase historical qualifiers or change the values/returns.
- Bounded performance panels (including the default 1Y) retain earlier cash funding history when the first pending purchase completes or the first completed holding is added. ALL and bounded ranges share the cash-aware inception; legacy investment-only boundaries remain unchanged.
- After redemption cash arrives, Dashboard now says final transaction details remain under review instead of claiming an outstanding receivable remains.

## 2026-12-08 — Review existing savings funding without posting cash (#116)

- Transactions Contribution Coverage Review lists imported deposits/withdrawals, source lines, classification history and permitted actions for the selected value scope. Preview shows unchanged cash and dated contribution impact; confirm records actor, timestamp, evidence and reason. Revocation preserves history. Funding review alone does not confirm contribution coverage.
- Proven external funding is shared by Known Net Contributions and dated XIRR/TWROR with cached historical FX. Unresolved or changed evidence qualifies returns. Reversals preserve proven historic flows and their dated offsets. Interest and profit definitions remain unchanged.
- Revision-bound confirmations, safe retries and account/review locks prevent stale writes and conflicting internal-transfer claims. Additive migration `debt.0018_savingsfundingdecision` creates audit storage; no live migration, correction or provider fetch was performed. Disposable PostgreSQL contention tests cover both transfer/classification orderings and competing confirmations.

## 2026-12-08 — Compatible cached OHLC price plausibility (#114)

- New identified stock entries preview and persist Within range, Price mismatch or Verification unavailable. The comparison uses per-share price inclusively against Low–High only for compatible listing, quote currency, exact trading date, execution session and trade-date unadjusted basis. Quantity and display FX never enter this check.
- A mismatch or unavailable reference permits an otherwise valid save and retains the recorded price and reference provenance in the scoped review queue. Existing cash, quantity and ownership checks still apply; stock warnings do not disable supported financial calculations.
- `StockPriceReference` stores OHLC evidence independently of `HistoricalPrice` valuation closes. No provider fetch occurs during entry previews, autocomplete or dashboard reads. Controlled reference fetching and reviewed exceptions are #115.
- Additive migrations: `market_data.0010_stock_price_reference_checks` and `transactions.0017_stock_price_reference_checks`. Prior transactions are not silently repriced or retroactively treated as verified.


## 2026-12-08 — Stock Name selection from the stored catalog (#113)

- Add transaction replaces Asset Symbol with Stock Name. Stored company names, aliases and tickers are ranked deterministically; known short tickers work, comparable matches favor the user's history, and a name query never selects an instrument by itself.
- Suggestions identify company, symbol, quote currency and stored listing. Selecting one retains its catalog identity. Search performs no provider calls and does not claim a complete global catalog.
- Advanced manual entry requires a statement ticker, company, quote currency, listing and review reason. Its identity stays private to the transaction, appears in the owned review queue, and never creates a shared catalog entry. Existing completed stock API payloads remain supported.
- Additive migrations: `market_data.0009_stock_name_selection` and `transactions.0016_stock_name_selection`. No live database migration or data correction was performed.


## 2026-12-08 — Dated redemption receivables and reporting qualification (#112)

- Current Value and Pending allocation count an awaiting redemption once, preferring statement net proceeds and otherwise estimating known units from the latest cached INR NAV on or before execution. Future/post-sale NAVs never reprice that receivable. Responses disclose basis, source date, estimate status and unavailable support.
- The receipt date ends the receivable interval and replaces it with actual cash. Retained source amounts keep pre-receipt histories stable after receipt and NAV completion. Legacy receipt handling creates no ledger cash. Bounded histories load the opening pending amount, and display FX is applied once.
- Unsupported receivables leave Current Value unavailable rather than zero. Unverified redemptions qualify portfolio profit/return totals and affected return dates; unaffected holdings and earlier dates remain reportable. Shared fund NAV-only metrics retain their provider-only inputs.
- Dashboard disclosure and Transactions review explain estimated/unavailable amounts. Allocation history includes Pending separately from Equity/Debt and cash. Full chart interaction integration remains #117.


## 2026-12-08 — Executed pending mutual-fund redemptions (#111)

- Transactions can record an already executed redemption with known units and an execution date while NAV or proceeds remain unknown. The shared dated folio guard removes those units once and rejects overselling and backdated changes that would leave later sales short.
- Awaiting payment retains a statement net receivable separately from cash. Payment received posts the actual amount once on its receipt date in cash-aware portfolios. Legacy portfolios do not gain a fabricated ledger settlement. Exact-date cached NAV verification replaces the pending unit effect with one sale and reuses the recorded receipt.
- Transactions review provides receipt and NAV previews, stale-safe confirmation, retained errors and an audit history. Source corrections require a reason and revalidate the complete unit history; they cannot change identity, reverse receipt cash or edit a verified sale through the pending form.
- Migrations: `cash.0009_pending_mf_redemption` and `transactions.0015_pending_mf_redemption`. Apply only through the documented backup and rollout workflow. No live portfolio migration or data correction was performed as acceptance. Receivable estimates and integrated reporting remain #112/#117 work.


## 2026-12-08 — Pending purchase save and completion leave the ledger usable (#110 fix)

- Saving a paid-only purchase closes the form and shows "Pending purchase recorded." A failed save, including a cash shortfall, leaves the form open and keeps the same request so a retry does not post a second payment.
- Confirming that purchase from the review list reloads the current transaction page with the same portfolio, filters, and selection. The completed row appears when those filters include it, and the review count refreshes. The confirmation is not sent again.

## 2026-12-08 — Pending completion asks for the NAV date and the payment difference (#109 fix)

- The review form collects the NAV date, statement units, and an optional statement NAV. It shows the original payment and payment date, then the cached NAV, signed difference, class, and fees from the preview. Changing those inputs or the portfolio scope drops the previous preview so it cannot be confirmed. A non-zero difference stays unready until the class and, for charges, the fee match that preview.
- The preview revision binds the portfolio, payment, NAV date, cached or provisional NAV, units, normalized statement NAV, class, fees, and provisional confirmations. The same `client_request_id` with those same reviewed details returns the original buy. The same id with different details is **409** `completion_conflict` and does not post cash again. A NAV date after today is refused, and the pending value stays. The form uses exact cached NAV. Provisional completion remains the existing API path and does not call a provider from this screen.

## 2026-12-08 — Confirm a pending mutual-fund purchase without posting cash again (#109)

- From the review row, statement units and the original payment produce a read-only completion preview. The preview does not divide the payment by the NAV and does not write a holding. Confirming it creates one buy and keeps the original cash row: the same id, amount, and payment date become `BUY_SETTLEMENT`. An exact retry of the same `client_request_id` and reviewed details returns that buy. A different request is **409** `already_completed`. The same request with different reviewed details is **409** `completion_conflict`. A changed cache, cash row, units, or class is **409** `stale_revision` and writes nothing.
- While the purchase is open, its cost stays in portfolio value. After confirmation, that explicit pending point stops and the existing half-open settlement interval carries the payment until the NAV date. Same-day confirmation does not count the payment twice. When the allotted value equals the payment, portfolio value stays flat. A real NAV gap is the classified charge or an unresolved review reason, not a temporary drop. A clean completion removes that pending row from the review count. An unresolved difference stays as the completed transaction. Missing display FX stays `fx_unavailable` and is not stored as zero.
- Exact cached NAV is used. A provisional NAV is accepted only through the existing unsuccessful exact-date fetch and confirmations, and only while that date is still missing from the cache. NAV arriving in the cache does not complete the row by itself. Deleting the completed holding is refused so the original cash posting remains. Migration `transactions.0014` was not applied to the live database.

## 2026-12-08 — Record a paid mutual-fund purchase before NAV and units (#108)

- `POST /api/v1/transactions/pending-purchases` saves an owned purchase when the scheme, folio, payment, and dates are known and the NAV or units are not. It does not create a transaction, a holding, or a sellable quantity, and it does not invent a price. A request that includes a NAV or units is rejected. The scheme must already be stored, and the folio keeps leading zeros.
- A cash-aware portfolio debits native INR once on the payment date as `PENDING_MF_PURCHASE`. The debit uses the existing sufficiency and future-impact checks. It does not create a deposit, enable cash-aware mode, or count as a contribution. The same `client_request_id` returns the original row. A mismatched observed cash balance is **409** and writes nothing. A non-cash-aware portfolio keeps the review row and does not add cash or wealth.
- The recorded cost is an estimated Pending allocation and is added back to portfolio value from the payment date. It is not remaining invested cost and not spendable cash. A completed delayed buy keeps its existing half-open settlement interval. The explicit row is not a buy settlement, so the same payment is not counted twice. A missing display FX rate leaves the value unavailable rather than zero. The review queue counts the row once, with units and NAV still unknown, and does not open it in the completed-transaction editor. Completion is later work. Migrations `transactions.0013` and `cash.0008` were not applied to the live database.

## 2026-12-08 — Stored mutual-fund oversells stay visible (#107 fix)

- A mutual fund holding whose stored sale comes before its only same-date purchase, in transaction id order, is marked oversold on holdings and asset detail. Personal XIRR for that holding is withheld. Summary reports the same oversell. The stored rows are not rewritten, and the unit and NAV math for a funded holding is unchanged. A same-date purchase stored before the sale still funds it. Stock oversell detection is unchanged. No migration.

## 2026-12-08 — Mutual fund sales must fit the dated folio (#107)

- A mutual fund create, edit, delete, or CSV import is saved only when every affected portfolio, scheme, and folio still has enough units on each NAV date. Rows on one NAV date are applied in stored transaction id order, the same order holdings replay uses. A buy funds a same-date sale only when that buy's id is earlier. A new sale is ordered after rows already stored. Replacing a row keeps its id. Another folio, another portfolio, another user, and a later purchase do not supply units. Exact full redemption is accepted; one extra fractional unit is not. Payment date does not change this order.
- Replacing a transaction does not count its old units. Moving it checks both folios. A sale that would leave a later sale short is rejected, and nothing from that request is kept.
- `POST` and `PUT /api/v1/transactions` return **400** `insufficient_units` with `requested`, `available`, `date`, and `scope` (`portfolio_id`, `scheme_code`, `folio_number`). CSV import keeps **200** `success: false` and puts the same fields on the row error. The form shows that message. Competing sales lock the folio row; disposable PostgreSQL accepts exactly one when both cannot be funded.
- An oversold history already stored is still shown. An edit that leaves that sale unchanged, or that brings it within the units held, is allowed. A sale that is still over the balance is not. NAV, proceeds, and cash rules are unchanged. No migration.

## 2026-12-08 — Scoped transaction review from Portfolio Health (#106)

- `GET /api/v1/transactions/review` lists the signed-in user's mutual-fund transactions that still have a required NAV-review, statement-NAV, or unresolved-amount reason. The count is distinct transactions. One transaction keeps every remaining reason. Stocks, charges, tax, and rounding are not queue reasons. The read does not write the transaction, the NAV cache, or contribution coverage.
- Portfolio Health shows that count as a link to `/transactions#transaction-review` for the selected portfolio or All Portfolios. A failed review load is a separate health item and does not invent a count. Contribution coverage stays on `#contribution-coverage-review`.
- An existing transaction edit that clears a NAV discrepancy keeps statement NAV and an unresolved class. The transaction stays in the queue while another required reason remains. No migration.

## 2026-12-08 — Classified mutual fund amounts stay explicit (#105 fix)

- A completed mutual fund write that sends `amount_difference_class` checks that class against the current cached NAV times units. Tax, rounding, and unresolved do not become a fee: an omitted or zero fee stays zero, and a positive fee is rejected. Charges require an explicit fee equal to the current positive gap. A class that no longer matches that gap, including after the cached NAV changes, is rejected.
- A completed write that omits the class still infers fees from paid value minus the posted market value. A provisional NAV still requires an entered fee and does not infer one.
- `PUT` that omits `statement_nav` and `amount_difference_class` keeps the stored evidence when the scheme and NAV date are unchanged. Changing the scheme or NAV date drops that evidence. The form drops a transaction-value preview when its NAV is not the cached NAV just looked up, and it does not save a class from that preview.

## 2026-12-08 — Exact NAV dates and confirmed amount differences (#105)

- Investment date fills NAV date until the NAV date is edited, including when it is cleared. A saved NAV date stays when the investment date changes.
- `POST /api/v1/nav/amount-preview` returns the cached NAV times units and the signed payment or proceeds difference. It does not call a provider, write the cache, or infer a fee. A negative difference is not offered as a charge.
- The form shows that transaction-date value, which is not the current holding value. A non-zero difference must be classified as charges, tax, rounding, or unresolved before save. Provisional NAV still requires an entered fee and does not take one from the difference.
- A statement NAV that differs from the cache is stored on the transaction for review. The saved NAV and the shared cache stay on the cached value. Units, paid value, and market value are not rewritten. Omitting fees on a completed write that does not send a difference class still uses the existing paid-minus-market rule. CSV import is unchanged. Migration `transactions.0012` adds the statement NAV and the difference class and was not applied to the live database.

## 2026-12-08 — Owned mutual fund folio suggestions (#104)

- The mutual fund form lists the signed-in user's folio numbers for the selected scheme. Numbers in the selected portfolio come first and are labeled This portfolio. Numbers in the user's other active portfolios are labeled Elsewhere with that portfolio's name.
- Choosing a suggestion fills the folio number only. It does not change the selected portfolio or copy units and history. Typing a new number, including leading zeros, is still saved as entered. Changing the scheme clears the folio. Changing the portfolio clears a suggested or previously saved folio and keeps a number the user just typed. A late suggestion list cannot put a cleared number back.
- `GET /api/v1/mutual-funds/folios` requires a scheme code and one owned portfolio. `portfolio_scope` is rejected. The prefix and the selected portfolio are applied before the 20-row cap, so a matching number stays available when that scheme has more than 500 folios. A portfolio id larger than a signed 64-bit value is rejected. The response does not include units, aliases, transaction history, or another user's folios. No migration.

## 2026-12-08 — Mutual fund scheme search (#103)

- The mutual fund form searches stored schemes after three characters. Results show the scheme name, code, and any stored plan, option, fund house, type, and category. Similar names stay separate.
- A scheme is selected only by click or keyboard. The scheme code is read-only and stays tied to that name. Editing the name, clearing it, or leaving the mutual fund form drops the code. A late search result cannot put it back.
- `GET /api/v1/mutual-funds/schemes?q=` reads active `MutualFundProfile` rows. It does not call a market provider and does not return folio numbers. Short and overlong queries are rejected. Completed mutual fund create and edit still post the selected code and name. No migration.

## 2026-12-08 — Synchronized performance panels (#102)

- The dashboard Metric Sheet replaces its standalone drawdown chart with three aligned panels: cumulative return, drawdown, and daily return. They share the selected range. Hover, focus, touch, and arrow keys inspect one date across the panels.
- The inspection shows portfolio value in the display currency and the three returns as percentages. A missing day stays on that date and is unavailable. Portfolio value is the cached valuation, not a starting balance times the return index.
- `GET /api/v1/analytics/performance-metrics` adds `performance_panels` for a portfolio. Returns stay fractions. Existing Metric Sheet fields are unchanged. Asset Metric Sheet does not add this block. No migration.

## 2026-12-08 — Taller Allocation History and dated inspection (#101)

- Allocation History on the dashboard is about 480 px tall on a desktop width and shorter below 960 px and 720 px. The range control is unchanged. The Inspect observation date menu is gone.
- The Bucket, Percentage, and Amount table stays on `as_of`, which is the last sampled date, including when that observation is unavailable. Hover, focus, touch, and arrow keys inspect another date in a separate readout. A gap stays a gap. Other and Pending appear when that observation includes them. An estimate qualifier is the text the API sent.
- `GET /api/v1/portfolio/allocation-history` adds `as_of`. It is the last point's date, or null when there are no points. No migration.

## 2026-12-08 — Compact dashboard cards (#100)

- The dashboard header keeps Current Value and the market-data refresh time. The headline row is Net Contributions, Total P/L, Realized P/L, Unrealized P/L, and XIRR. Total Invested and the cash-account rows sit below that row and still use the summary values.
- Data status is no longer a headline card. Provisional NAV, missing prices, FX, cash-allocation gaps, and contribution-coverage review stay in Portfolio Health and the existing warning banners. The Net Contributions qualifier stays on that card.
- Allocation Preview keeps the bar and each bucket's display amount, share, and native amount when the summary sends one. It no longer shows a standalone Cash Allocation % line. Metric definitions open one tooltip, kept inside the viewport. No summary field was added or removed.

## 2026-12-08 — Broker fee refunds post as fee refunds (#99)

- A native broker `fee_refund` row posts one positive `FEE_REFUND` ledger entry and component role `FEE_REFUND`. Broker cash increases by that amount once. Realized P/L includes it once. It is not a contribution.
- A negative fee refund, an unknown action, a deposit, and a tax refund are not fee refunds. `tax_refund` stays `TAX_RELEASED` with role `TAX_REFUND`. Replaying the file does not post the fee refund again. Migration `cash.0007` adds the ledger choice and was not applied to the live database.

## 2026-12-08 — Net profit after recorded costs and refunds (#99)

- Realized P/L now subtracts recorded purchase fees, sale fees, and standalone service fees once, subtracts sale withholding and other recorded tax once, and adds a proven refund once. Sale gains stay the gross FIFO result. A fee or tax already inside a net dividend, coupon, or interest credit is not deducted again.
- A service-fee refund counts only when its source role is `FEE_REFUND`. A tax refund counts when its source role is `TAX_REFUND`, or when a sale or purchase settlement posts `TAX_RELEASED`. A deposit, an unclassified adjustment, and a tax release with no proven role and no trade link are not refunds and are not treated as new funding by this total.
- `realized_breakdown` adds Trading costs, Sale withholding, Taxes, and Refunds. One missing FX rate leaves the converted amounts of that line in the total and marks the line partial. A line with nothing converted stays null. A charge with no rate on its own date uses the cached reporting-date rate when one exists. Total Invested still excludes fees. Mutual-fund asset performance stays NAV-only. No new ledger type and no migration.

## 2026-12-08 — Known realized income stays usable (#98)

- A stored dividend gross with no withholding stays in Realized P/L with withholding null. An explicit zero still shows as zero. A native import whose tax cell was blank stays unknown even when the stored tax figure is zero; the posted net remains.
- One income event with no cached FX rate no longer removes other events of the same kind. The converted net stays in Realized P/L, that line is partial, and a line with no convertible event stays null. Total P/L remains realized plus unrealized. No FX rate is inferred. No migration.

## 2026-12-08 — Earned income in realized performance (#98)

- Realized P/L now includes sale gains plus net credited dividends, bond coupons, broker cash interest, savings cash interest, and recognized fixed-deposit income. Each credit is counted once. A dividend transaction and its linked cash are one amount. An FD interest payment or settlement is the FD return; the bank movement that carries it is not income again. Reversed rows are omitted. Savings interest counts only for a bank account included in the selected scope.
- `GET /api/v1/portfolio/summary` adds `realized_breakdown`. Sale gains, dividends, bond coupons, broker cash interest, savings cash interest, and fixed-deposit income use those labels. Gross and withholding are present only when the source supplied them. A posted net amount is not reduced by that withholding again. An unconverted line is `null` and is left out of the realized total. Cash principal, bond redemption principal, fees, standalone tax, and tax refunds are not income lines.
- Total P/L remains realized plus unrealized. Total Invested is unchanged: remaining FIFO cost plus included fixed-deposit principal, without broker or bank cash. The dashboard shows the breakdown under the existing Realized P/L card and does not add a Cash Interest card. Trading costs, sale withholding, and refunds are not deducted here. No migration.

## 2026-12-08 — Named broker checkpoints for All Portfolios (#96)

- An All Portfolios broker checkpoint now names one owned active broker portfolio and reconciles only that portfolio's cash. Two broker portfolios in the same currency keep their own differences.
- A previously stored All Portfolios broker total stays in the checkpoint list and history. It is not proof for an individual broker portfolio, and coverage stays incomplete until each broker portfolio has its own checkpoint.
- Correcting a checkpoint cannot move it to a different broker portfolio. Changing one named checkpoint reopens All Portfolios and that portfolio's own review. A one-portfolio checkpoint is unchanged. No ledger rows are written.

## 2026-12-08 — Imported account evidence in contribution coverage (#96)

- The Transactions contribution coverage review now lists each included broker portfolio and bank account, with its currency, opening status, closing status, unexplained difference, and the evidence still required. An offset on another account does not clear that difference.
- A closing reference that cites `source_sum:`, `derived_closing:`, `movement_sum:`, a broker component, or a savings observation is a reconstructed total. It does not count as an independent statement balance. `complete_from_inception` and `reconciled_since_date` stay separate: an opening balance can support reconciled-since-date and still block complete-from-inception.
- Transfer evidence can cite an existing `broker_transfer_link:<id>`, `savings_broker_link:<id>`, or `broker_savings_transfer:<id>`. Two imported movement ids are not a pair. Writing that evidence does not post cash. Linking those movements also posts no cash, and it takes the existing contribution-review locks so a stale confirmation is rejected.
- The review revision now includes imported broker components, transfer links, savings observations, savings links, broker-to-savings transfers, and applied statement-correction effects. A source change, a link, a relevant inclusion change, or a correction reopens coverage. No migration was added.

## 2026-12-08 — Statement correction choices and combined trade apply (#94)

- `GET /api/v1/statement-corrections/candidates` lists the signed-in portfolio's estimated deposits, posted sources, retained deposits, and trades. Each choice shows the date, account, amount or units, reference, and id. It does not return the raw statement line. The correction screen starts with no choice selected.
- One posted source cannot replace a second estimated deposit, in the same preview or after an earlier correction used it.
- Trades in one correction are saved together, then their settlements are written together. A later check compares the stored cash, savings, and trades with the reviewed chronology and rolls back if they differ. A single trade edit still checks cash as it is saved.

## 2026-12-07 — Audited historical statement correction (#94)

- `POST /api/v1/statement-corrections/preview` reviews one owned portfolio. Each row names a source record. The report shows an addition, an edit, or a supersession by reversal, with the source identity, the reason, the before and after dates, and the dated cash or quantity effect. Preview posts nothing.
- A broker or linked savings manual deposit can be replaced by an already posted source deposit. The estimate is reversed on its own date through the existing reversal service, so it does not stay effective beside the source. The original row, the reversal, the actor, and the reason remain inspectable. A retained broker deposit component that has no ledger row can be posted once from its stored amount and date. A buy or sell can take its date, quantity, and price from its broker source. Settlements are rewritten by the trade service.
- Apply is bound to the preview revision. A changed history or account scope, another portfolio, or another user writes nothing. Repeating an applied preview posts nothing again. The combined broker cash, savings balance, and holding chronology is checked before any write. A failure during the write rolls the whole correction back. Protected settlement rows, invented amounts, and a source that does not prove the account are rejected with a row reason. Generic CSV rows and ordinary trades stay editable. A trade linked to broker source evidence stays locked on the generic transaction API.
- Transactions → **Correct statement history** sends the reason and the source ids and renders the report. It does not calculate cash or holdings. Migration `transactions.0011` is code-only and was not applied to the live database. This does not apply a correction to live portfolio data. Contribution coverage confirmation remains later work.

## 2026-12-07 — Bond purchase, coupon, and principal redemption (#92)

- The native broker preview and apply accept instrument type `bond` for `buy`, `sell`, `coupon`, `retirement`, `redemption`, `principal`, and `principal_payment`. The listing must already be an active `BOND` asset in the row currency, classified `DEBT`. A name, a stock listing, or a price does not identify it. No historical price is written. A missing bond close stays `price_missing`.
- A purchase posts one buy. The fee and signed tax follow the existing trade rules and are counted once. A coupon's amount is the net cash credited as `COUPON`. Signed withholding is stored as gross detail and is not posted again, including a negative withholding. A coupon is not a dividend and is not an external contribution. Adding that income to realized profit remains later work.
- A retirement or redemption removes units only when the user pairs it with one principal or principal-payment row. Equal amounts are not paired. The pair must be the same bond, currency, listing, and date. Apply posts one sale: the units retire once and the principal is one `SELL_SETTLEMENT`. It is not a dividend, a second cash row, or a contribution. Different dates, an uneven principal, or a reported price that disagrees with principal divided by units block the file and write nothing.
- Reimport of the same rows posts nothing. A stale preview, a changed account, another user's portfolio, an unfunded purchase, or an oversell writes nothing. Migration `transactions.0010`, `cash.0006`, and `market_data.0008` are code-only and were not applied to the live database.
- A verified bond is valued only from cached bond closes. A stock close for the same symbol, and the transaction price, stay unused. Holdings, summary, allocation history, and analytics share that rule. A symbol already used by a different security blocks the import and leaves that holding unchanged.

## 2026-12-07 — Broker corporate actions and security migration (#91)

- The native broker preview and apply now accept `split`, `receipt`, `cancellation`, `replacement`, `migration_delivery`, and `migration_receipt` on the same stock and ETF file. Ordinary buys, sells, and nontrade cash are unchanged. Bonds and unknown actions still block the file.
- A split posts one `STOCK_SPLIT` and no cash. Quantity is `split_from` and price is `split_to`. A receipt with price, fee, and tax all zero posts a zero-cost buy and no cash. A price or fee on a receipt is rejected; a paid purchase stays `BUY`.
- A cancellation in the same unposted file keeps the original and the cancellation as source evidence and posts neither. A replacement with its own reference posts once. A cancellation of an already posted event is refused and writes nothing. An audited correction is later work.
- A security migration posts only when the user pairs one negative `migration_delivery` with one positive `migration_receipt` of the same absolute quantity in that portfolio. Nothing is paired from equal quantities. The receipt keeps the delivered FIFO cost, realized profit does not change, and the reported notional, fee, and tax are not cash. The receipt date must be on or after the delivery date.
- `POST` and `PUT /api/v1/transactions`, and generic stock or mutual-fund CSV import and cash preview, reject `SECURITY_DELIVERY` and `SECURITY_RECEIPT` with **400** `security_migration_import_only`. Those types stay available to the verified native pair. Ordinary CSV actions are unchanged. A later file that repeats a retained, unposted cancellation writes nothing. A cancellation of an already posted event does not create an offsetting sell.
- Transactions → **Import broker trades** shows the source action and a receipt choice that starts empty. Migration `transactions.0009` is code-only and was not applied to the live database.

## 2026-12-07 — One savings credit when a transfer arrives later (#90)

- Move to savings can use one already posted, unclaimed statement deposit on the selected account as the savings credit. The user chooses that deposit. The broker leg is still recorded, and the deposit keeps its date and source. No second savings credit is posted. Leaving the choice unset still records a new savings credit.
- If the statement deposit and the broker transfer were already both posted, linking them is refused. Both credits stay in Current Value. This does not delete or rewrite either row. A correction is later work.

## 2026-12-07 — One savings claim per outgoing transfer (#90)

- A broker-to-savings transfer and its outgoing ledger entry are one transfer. Preview lists that transfer once. Choosing either id records the same claim. A second savings deposit cannot claim it, including a direct link call and two claims at the same time. The same deposit and the same outgoing transfer can be submitted again and post no cash.
- An outgoing transfer already matched to a broker counterpart, or posted to a different savings account, is not a candidate and is rejected. Linking an applied deposit from Cash → **Import savings statement** uses that same list and posts no cash.

## 2026-12-07 — Savings statement preview and apply (#90)

- `POST /api/v1/savings-statement-import/preview` reviews a comma-separated `type,date,amount` file for one owned active savings account and that account's currency. Dates are day-month-year. Amounts use a decimal point. The file name is not an account. Preview stores a proposal and posts no cash.
- `POST /api/v1/savings-statement-import/apply` posts accepted rows once. The same proposal returns the stored result and posts nothing again. A changed account, currency, or savings history is **409** and writes nothing. The whole file is rejected when a row is invalid or the balance would go negative.
- Identical date, type, and amount rows in one file stay separate. The same file bytes applied again are a no-op. A different file that repeats an observation stays blocked until the user marks that row already recorded or an additional occurrence. Marking it already recorded does not post cash and does not delete the earlier row.
- `Deposit`, `Withdrawal`, `Interest`, and `Movement` keep their dates and signs. A Deposit is savings cash, not an external contribution. Interest is income for bank-flow classification and is not a contribution. It is not added to realized profit here. Statement rows are not manual deposits and cannot be posted through the manual cash-movement API.
- If an outgoing broker transfer has the same amount, the user must select that transfer or mark the deposit unlinked. Nothing is selected automatically. Selecting a transfer that already posted the savings leg links the statement and posts no extra cash. Selecting a broker transfer that has no savings leg posts the savings credit once. `POST /api/v1/savings-statement-import/broker-links` can attach that evidence after the statement row exists and also posts no cash.
- Cash → **Import savings statement** sends the account, currency, file, and explicit choices. It does not change portfolio inclusion or calculate a balance. Generic CSV import and broker transfer recording are unchanged. Migration `debt.0016` is code-only.

## 2026-12-07 — Native broker nontrade cash preview and apply (#89)

- The same native broker preview and apply now posts deposits, withdrawals, dividends or distributions, interest, fees, tax, and tax refunds for one owned cash-aware portfolio. The amount column is the posted cash. On an income row, fee and tax are kept as source detail and are not subtracted again. A tax refund is a `TAX_RELEASED` row, not a deposit.
- An explicit transfer in or transfer out is posted and stays unmatched for review. It is not an external contribution or withdrawal, and equal amounts are not paired by themselves. `GET /transactions/broker-stock-import/transfer-components` lists the caller's posted unmatched movements with the component id, account, date, reference, signed amount, and currency. It includes a counterpart posted by an earlier apply on another account the caller owns, and it does not return proposal text or another person's rows. `POST /transactions/broker-stock-import/transfer-links` links one chosen transfer out to one chosen transfer in when the currency and amount match. The link is idempotent and creates no cash. Transactions → **Import broker trades** loads that list, sends the selected ids, and shows success, replay, or the failure.
- An apply that posts a new deposit or withdrawal takes the same contribution-review locks as a manual deposit, including the bank-account locks, before it locks the portfolio row. Reapplying an already applied preview, and an apply that does not post a new deposit or withdrawal, does not take those locks.
- A provider reference may be shared by a security movement and a separate cash event. An unknown action still blocks the file. Generic CSV import and stock BUY/SELL behavior stay in place. Imported cash rows cannot be edited or deleted through the generic ledger API. An audited correction is not part of this import.
- Contribution-coverage transfer evidence is not created by this import. Fee refunds that are not tax refunds are not given a separate ledger type and still block when the action is unrecognized. Migration `transactions.0008` is code-only.

## 2026-12-07 — Native broker stock trade preview and apply (#88)

- `POST /api/v1/transactions/broker-stock-import/preview` reads a semicolon, ISO-date, German-number broker file for one owned cash-aware portfolio. It stores a review proposal only. It does not create trades, settlements, or listing mappings.
- `POST /api/v1/transactions/broker-stock-import/apply` posts executed stock and ETF BUY/SELL rows through the existing transaction and settlement path. Reapplying the same proposal returns the original trades. A changed account history, listing map, or portfolio binding is rejected and writes nothing.
- Identity is the portfolio, provider reference, and component role. One executed reference creates one trade and its linked settlement rows once. Cancelled BUY/SELL rows are excluded. Other financial actions block the file. A company name, reference, or price does not choose the listing; the user selects an active listing, or a previously verified ISIN mapping is used when it is unique.
- Trade cash is quantity × price, plus fee, plus signed tax, once. The amount column must match the notional, the fee-included figure, or that net (or its sign). Purchase tax is a separate `TAX` or `TAX_RELEASED` leg. Sale tax uses the existing withheld or released settlement. Generic stock and mutual-fund CSV import is unchanged.
- Transactions → **Import broker trades** shows the preview and sends the explicit listing symbol. It does not calculate cash or units.
- An applied broker trade cannot be changed or removed with generic `PUT` or `DELETE /transactions/{id}`. Both return **409** `broker_import_locked` and leave the trade, its settlements, and its source identity unchanged. The response says an audited correction is not part of this import. Generic CSV rows and ordinary transactions stay editable.
- Migration `transactions.0007` is code-only and was not applied to the live database. Deposits, withdrawals, dividends, savings files, corporate actions, and bonds remain later tickets.

## 2026-12-07 — Paired Broker-to-savings transfers (#87)

- `POST /api/v1/cash/broker-savings-transfers` records one same-currency move from broker cash to a savings account already linked to that portfolio. `GET` on the collection and `GET /cash/broker-savings-transfers/{id}` inspect the pair. The response identity is `broker_savings_transfer:<id>`.
- Both legs use the submitted date, which must be today or earlier (`portfolios.dates.current_date`). A future date is **400** and writes nothing, so Current Value cannot credit savings before the broker debit counts. The broker leg is `TRANSFER_OUT`. The savings leg is a system `TRANSFER_IN` credit. They are created together and are not editable, deletable, or reversible on their own. Inter-portfolio `POST /cash/transfers` is unchanged.
- The savings account must already be active, explicitly linked, and included in portfolio value. A transfer does not link an account, change that inclusion, enable cash-aware mode, convert currency, or create a deposit. Savings cash still does not fund a securities BUY. Legacy portfolios still accept a BUY without a settlement.
- An existing savings ledger is accepted only when it is already inside this portfolio's value boundary. The first movement onto an opted-in linked account is accepted. Unlinked, inactive, opted-out, cross-currency, ambiguous multi-portfolio, and savings-to-broker requests are rejected and write nothing.
- Broker cash must cover the amount on the transfer date, and every later broker balance must stay non-negative. `request_key` retries of the same payload return the original pair. A different payload for that key is a 409 `idempotency_conflict`. The pair is internal: combined eligible value, external contributions, and investment profit stay unchanged.
- Cash → **Move to savings** records and lists these transfers. It does not calculate balances.

## 2026-12-07 — Investment cost excludes cash principal (#97)

- `total_invested` is remaining FIFO stock and mutual-fund purchase cost, excluding fees and sold lots, plus included fixed-deposit principal. Broker cash and opted-in bank cash are no longer part of that cost.
- `unrealized_pl` is the value of those remaining investments minus that cost. Moving principal between broker cash and included bank cash does not change invested cost or unrealized profit. `current_value` and Cash Allocation still include each eligible cash balance once.
- Bank-cash holding rows keep the ledger balance as current value and report invested cost and unrealized P/L as zero. Fixed-deposit principal behavior is unchanged. Income and trading-cost recognition are unchanged.

## 2026-12-07 — Contribution coverage review on Transactions (#95)

- The existing Contribution Coverage Review workspace now lives on Transactions at `#contribution-coverage-review`. Checkpoints, evidence, differences, confirmation, and correction history are unchanged.
- Portfolio Health shows **Contribution coverage — Needs review** only when the report status is `needs_review`, and that link keeps the selected portfolio or All Portfolios.
- `/dashboard#dashboard-reconciliation` and the previous review links open the Transactions section. The Known Net Contributions qualifier stays on the dashboard. The separate coverage status banner is not repeated there.

## 2026-12-06 — Separate broker and savings accounts in one portfolio (#86)

- `GET /cash/overview` now includes an additive `accounts` list. `GET /portfolio/summary` includes additive `cash_accounts`. Each row names the existing broker ledger or bank account, states whether that account is included in the selected portfolio, and reports its native-currency balance.
- Cash and the dashboard render those rows. They do not calculate balances. Combined portfolio value still uses the existing broker cash plus opted-in bank cash rules, and each included account is counted once.
- Same-currency securities BUY funding still uses broker cash only. Linked savings cash does not fund a BUY. Legacy portfolios still accept a BUY without a settlement. Linking or unlinking a bank account changes inclusion only and writes no ledger movement.
- No new account records, migrations, or transfer workflow. Imports, reconciliation, and profit-definition changes remain later tickets.
- Review fix: `counts_in_combined_value` is false when display-currency FX is missing and that balance is skipped. Portfolio summary lists opted-in unlinked or ambiguous bank accounts that valuation already counts, with `included_in_portfolio` false. Cash overview `include_unassigned` behavior is unchanged.

## 2026-12-06 — Approved specifications for account reconciliation and transaction entry (documentation only)

- Converted the two approved decision records into [Scalable account imports/reconciliation/dashboard](specifications/scalable-import-reconciliation-dashboard.md) and [name-first transaction entry/pending investment](specifications/transaction-entry-pending-investments.md) specifications, including extensive user stories, accounting contracts, acceptance boundaries and out-of-scope limits.
- Added a Specifications documentation section and links from relevant product, cash, MF, API, CSV and route documentation. Clarified the relationship with the earlier pending-purchase interval specification.
- Published the specifications as [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) and [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85), both ready-for-agent.
- After approval of the breakdown, published [34 implementation and verification tickets](specifications/implementation-tickets.md) (#86–#119), all ready-for-agent with native parent/blocking relationships. Midpoint gates are #93 and #110; stream-final gates are #116 and #118; combined acceptance is #119. Parent issue bodies and states were preserved; no implementation or live-data correction was performed.
- The user subsequently selected Morecharts for the entire #84/#85 delivery batch. Specifications, workflow guidance and ticket instructions use focused per-ticket commits on that branch, followed by a later accepted and explicitly authorized batch merge to main.
- Financial acceptance uses authenticated API workflows plus UI and isolated Chrome verification on synthetic data; concurrency proofs require disposable PostgreSQL. These are approved targets, not released behavior or permission to correct live data.

## 2026-12-05 — Complete bank coverage and serialized scope membership (#76/#77)

- Included bank accounts require their own checkpoint and opening evidence even when current bank movements have no portfolio tag. Bank checkpoints reconcile all dated postings, including audited reversals; supplying genuine bank evidence can then confirm coverage.
- Portfolio creation, activation/deactivation and bank-account creation/deactivation participate in shared contribution-review locks. Confirmation rejects an aggregate scope resolved before its membership changed.
- First-use aggregate guards and default portfolios are created under a shared owner lock, preventing duplicate nullable-scope guards during concurrent requests. Existing review/audit and financial records are preserved; no schema change or live migration is required for these fixes.
- Added durable SQLite acceptance tests and PostgreSQL multi-connection contention tests covering both transaction orderings, new components, membership changes and first use.

## 2026-12-05 — Component coverage, funding-bound evidence, shared review locks, summary cache (#76/#77)

- **#76 evidence reuse:** `EXCLUDED_FUNDING` for `bank_account:<id>` binds to a `funding_fp:` fingerprint of the reviewed portfolio-linked movements; later deposits/edits reopen `excluded_account_funding` while retaining prior evidence for audit.
- **#76/#77 completeness:** Complete-from-inception (and reconciled-since-date) require checkpoints and opening provenance for every required broker/bank component in scope; broker-only evidence cannot clear an included bank.
- **#77 atomicity:** Confirmation and relevant source writers share BankAccount → Portfolio → `ContributionReviewGuard` locks so confirmation is not serialized only against confirmation rows.
- **Dashboard cache:** Bank cash create/reverse and bank-account create/update/delete (plus broker cash mutations via `cashRequestWithHandling`) invalidate `fetchDashboardSummary` cache so returning to Dashboard shows current values without reload.

## 2026-12-05 — Reversal-aware funding, source-bound evidence, full revision fingerprints (#75–#78)

- **#75:** Known Net Contributions exclude reversed bank/broker funding rows (and their reversal counterparts) so effective funding reflects audited corrections without mutating ledger history.
- **#76:** `EXCLUDED_FUNDING` evidence validates `bank_account:<id>` existence, ownership, excluded status and scope-linked activity; unrelated/nonexistent identities are rejected and cannot clear other accounts’ blockers.
- **#77:** Reconciliation revisions fingerprint all relevant source/evidence rows (not only latest `updated_at`), so deleting a non-latest cash row changes the revision and stale confirmation is rejected inside an atomic write.
- **#78:** Excess-withdrawal `review_warning` clears on reversed bank/broker withdrawals and uses effective (unreversed) funding totals consistent with the net-contributions report.

## 2026-12-05 — Acceptance-gap fixes for #73–#78

- **#73:** Dashboard KPI strip shows backend `cash_allocation` percentage (or Unavailable) with the shared MetricLabel definition control; preview and card stay consistent.
- **#74:** Allocation History defaults to `ALL` (inception→today) via an independent range control; Performance Center remains on its own 1Y default. API omitted-`range` default is now `ALL`.
- **#75:** Known Net Contributions respect bank-account inclusion boundaries; excluded-account deposits are not counted as portfolio contributions and emit review warnings.
- **#76:** Reconciliation reports expose `unresolved_adjustments` and an `unresolved_adjustment` blocker; `EXCLUDED_FUNDING` with a concrete ledger/bank identity clears the matching adjustment, while generic notes do not.
- **#77:** Review revision fingerprint includes bank inclusion/link/active state and portfolio membership so inclusion flips invalidate previously reviewed coverage; confirmation still rejects stale revisions.
- **#78:** Individual-scope withdrawal review warnings treat `TRANSFER_IN` as external contributions (and `TRANSFER_OUT` as withdrawals), removing false excess warnings on transfer-funded withdrawals while preserving genuine profit-funded excess warnings and insufficient-cash rejection.

## 2026-12-05 — Audited checkpoint supersession for coverage corrections (#81)

- Owners can correct a mistaken reconciliation checkpoint via `POST /api/v1/portfolio/reconciliation/checkpoints/{id}/supersede` without deleting audit history or mutating financial ledgers.
- Reports evaluate the complete active checkpoint set and keep superseded rows in `checkpoint_history`; superseded blockers no longer block confirmation.
- Dashboard review UI adds Correct checkpoint (with required reason) and a read-only superseded history section.

## 2026-12-05 — Validate reconciliation evidence sources and counterparts (#82)

- Transfer-pair evidence now requires owned, existent source/counterpart identities (`transfer_group:<id>` or paired `broker_ledger:<id>` legs) and rejects duplicates, wrong owners, and inconsistent pairs.
- Reconciliation reports expose selectable `evidence_candidates` and keep provenance notes from clearing unresolved transfer blockers.

## 2026-12-05 — Checkpoint opening reconciliation and coverage gates (#81)

- Checkpoints now reconcile opening native cash plus covered-period movements against closing evidence per broker/bank account and currency.
- Coverage status no longer auto-promotes from a closing match alone; confirmation requires matched evidenced checkpoints and opening evidence.

## 2026-12-05 — Allocation History from dated holdings (#80)

- Historical allocation points now value each sample date from actual dated quantities, balances and cached prices/NAV/FX under current classification/inclusion policy.
- Missing required valuations remain unavailable gaps and are not normalized from partial buckets or today’s class weights.

## 2026-12-05 — Allocation History chart rendering fix (#79)

- Allocation History now uses a stacked `AreaChart` with legend, date/amount/percentage inspection, and an accessible observation table.
- Unavailable observations remain gaps (`connectNulls=false`) and are labeled in the keyboard inspection control.

## 2026-12-05 — Contribution review UI and excess-withdrawal surfaces (#76–#78)

- Dashboard now includes a contribution coverage review panel for checkpoints, evidence classifications, confirmation, and revision-bound status.
- Reconciliation report responses include checkpoint differences, evidence rows and blockers; complete-from-inception confirmation is rejected without evidenced inception funding.
- Broker cash ledger and bank manual withdrawals surface server-derived excess-withdrawal review warnings with reconciliation links.
- Glossary documents Cash Allocation %, Allocation History, Known Net Contributions, Opening Capital, Contribution Coverage Status and Excess Withdrawal Review Warning.

## 2026-12-04 — Excess-withdrawal review warnings without weakening cash checks (#78)

- Cash withdrawal entries now include a server-derived `review_warning` when cumulative withdrawals exceed recorded contributions for that portfolio/currency/date.
- Warning text explicitly frames this as a funding review condition (possible profit withdrawal or incomplete history), not an overdraft/invalid-transaction loss state.
- Existing insufficient-cash protection remains authoritative: withdrawals that exceed available native cash still return 400 and create no new ledger row.

## 2026-12-04 — Coverage confirmation and stale-review invalidation (#77)

- Added `POST /api/v1/portfolio/reconciliation/confirm` with atomic reviewed-revision validation. Confirmation returns **409** for stale revisions when source/evidence changed since report load.
- Reconciliation report status now surfaces confirmed coverage only when confirmation revision still matches current source/evidence revision; otherwise status falls back to `needs_review` or `reconciled_since_date`.
- Dashboard now shows contribution coverage status banner from the reconciliation report payload.

## 2026-12-04 — Reconciliation evidence checkpoints and review report (#76)

- Added additive reconciliation schema in `portfolios` for coverage checkpoints and reviewed evidence records (no ledger mutation side effects).
- Added read/write review endpoints:
  - `GET /api/v1/portfolio/reconciliation-report`
  - `POST /api/v1/portfolio/reconciliation/checkpoints`
  - `POST /api/v1/portfolio/reconciliation/evidence`
- Reconciliation report is read-only and returns revision, status (`needs_review` / `reconciled_since_date`), coverage date, known net-contributions snapshot, and warnings.

## 2026-12-04 — Known Net Contributions report and dashboard card (#75)

- Added `GET /api/v1/portfolio/net-contributions` for since-inception gross contributions, gross withdrawals, signed known net contributions, opening-capital signal, and coverage status per scope/currency.
- Report uses cached historical-date FX conversion and returns explicit unavailable converted totals with warnings when required FX is missing.
- Dashboard KPI strip now displays backend-computed **Known Net Contributions** and coverage context (`known_from_inception` / `partial_known`) instead of deriving this metric in React.

## 2026-12-04 — Allocation History panel with visible data gaps (#74)

- Added `GET /api/v1/portfolio/allocation-history` for scope-aware historical allocation snapshots by range. Response points include dated bucket values/percentages (`equity`, `debt`, `cash`, `other`) or explicit `status: "unavailable"` rows when total valuation is missing/nonpositive.
- Dashboard now renders an Allocation History stacked chart from backend data and preserves null points as visible gaps (`connectNulls=false`) instead of bridging unknown periods.
- Long ranges sample month-end plus today; short ranges keep daily sampling. The endpoint emits a restatement warning clarifying that history uses current classification/inclusion policy.

## 2026-12-04 — Cash Allocation % and current allocation bucket consistency (#73)

- `GET /api/v1/portfolio/summary` allocation payloads now return a backend-computed `allocation_buckets.cash_allocation` object (`cash_value`, cash-inclusive `total_value`, `percentage`, `status`, optional unavailable reason/warnings) so React only formats and displays status.
- Current allocation classification is now consistent across summary and dashboard preview: broker cash and eligible bank cash are counted under **Cash / Bank Cash**, not **Other**. Debt/liquid funds and FD principal stay in **Debt**; hybrid/commodity/unclassified assets remain **Other**.
- Cash allocation keeps missing/unknown distinct from zero: nonpositive totals, missing required FX, or incomplete valuation set `status: "unavailable"` instead of fabricating `0%` or `100%`.

## 2026-12-04 — Dashboard P/L and metric definitions

- Replace clipped/duplicate metric tooltips with larger top-right information buttons: click to keep definitions open, click again, Escape or click outside to dismiss. Definitions render outside the clipped card strip.
- Show the recorded market-data refresh timestamp beneath the overview value, with an explicit unavailable state. This is sync time, not the observation date of every price.

- Exclude broker cash balances from Unrealized P/L and Total P/L in single and All Portfolios summaries; bank cash remains profit-neutral. Cash stays in portfolio value and cash-aware returns.
- Add hover and keyboard-focus information icons to dashboard KPI cards and define canonical reporting terms in `GLOSSARY.md`.
- Preserve the `total_invested` API contract, including eligible bank-cash basis; it is not lifetime contributions.

## 2026-12-03 — Correct portfolio history after broker reversals and FD renewals (#69 / #70)

- Historical valuation and cash-aware performance omit both entries of an audited manual broker correction. The ledger preserves the original and the reversal.
- Direct FD rollovers recognize the successor from its recorded renewal date and reject mismatched dates on new renewals. Historical valuation can use the predecessor settlement date for older renewals without a renewal group.

## 2026-11-26 — Protect Bank Cash on FD interest correction (#64)

- `PUT`/`PATCH /fixed-deposit-interest-payments/{id}` now validates the proposed dated Bank Cash running balance (exclude original `FD_INTEREST` credit, include the corrected credit) from the earlier of the old/new dates through the last movement. Incompatible reductions or date moves return **409** with `earliest_negative_date`, `lowest_balance`, and `affected_entries`; payment, linked credit, and stored bank balance stay unchanged.
- Valid corrections still update the payment and linked credit atomically and refresh `BankAccount.current_balance`.
- Bank Cash writers share one lock order: bank account → interest payment → linked credit. Withdrawals and interest corrections both lock the bank account before reading balances. Future-impact validation sweeps movement dates (plus the validation start date) instead of every calendar day, so endpoint boundary dates do not HTTP 500.
- Interest edit UI keeps the entered correction and surfaces the structured future-impact rejection.
- Tests: SQLite API regressions for reduce/move/valid/boundary dates; disposable PostgreSQL contention proofs wait for an ungranted lock before release (edit↔reverse both orders, correction vs withdrawal).
## 2026-11-26 — Keep FD interest report current after payment changes (#63)

- Interest & Tax Report ignores stale fetches: only the latest request may update rows, totals, warnings, errors, or loading state after overlapping refresh, filter, or portfolio changes.
- Successful record, edit, and reverse of interest payments already bump `refreshRevision`; regressions now assert that refresh and out-of-order resolution keep corrected totals and the latest selection.

## 2026-11-26 — Unavailable portfolio valuation release correction (#55 / #62)

- Portfolio XIRR now preserves an unavailable holdings terminal value through currency conversion and aggregate scopes. All Portfolios in EUR no longer raises HTTP 500 when an active MF has missing or conflicting NAV observations. Unknown is not zero; XIRR stays unavailable with a valuation warning instead of a false missing-FX warning.
- Value History terminal alignment preserves a null current value without attempting to convert it to a number. Earlier historical points are unchanged.
- Added SQLite regressions across single/All scopes, INR/EUR, legacy/cash-aware modes, missing/conflicting NAVs, read-only data preservation and recovery after a cached provider observation. No migration, transaction rewrite or provider-on-read behavior added.

## 2026-11-25 — MF NAV corrective main-integration gate (#61)

- Merged `origin/main` (`25419fa`) into the #56–#60 corrective tip on branch `codex/61-main-integration-candidate`; resolved `docs/changelog.md` by keeping both FD payment-correction and MF corrective entries.
- Added [corrected release handoff](./maintenance/mf-nav-55-release.md) with quiesce-before-migrate rollout ordering, probe regression index, and frozen verification table (1652 backend, 735 frontend, build/docs/migrations, 112/112 browser checks on ports 18100/15174).
- Extended `scripts/acceptance/` with #55 API probes, fixed acceptance valuation date, and EUR-base smoke fixture without breaking #48 missing-EUR FX scenario.

## 2026-11-25 — Valuation-date FX for carried provisional MF NAV (#58)

- Fix: Summary MF current value in a non-INR portfolio base now converts with the portfolio valuation date (today), not the provisional NAV observation date. Carrying a per-unit provisional NAV no longer freezes headline FX. Cost basis and realized amounts still convert on the observation/investment dates.
- MF INR conversion in Summary treats eligible seven-day FX lookback as usable (`filled`) instead of `fx_unavailable`, including current value and value-history days. True missing FX still surfaces `fx_unavailable` and null history points.
- New HTTP regressions cover varying INR/EUR (0.010 → 0.012), single and All scopes, holdings/allocation reconciliation, and valuation-date lookback without future rates.

## 2026-11-25 — Unavailable provisional MF valuation surfaces (#57)

- Fix: open mutual-fund holdings with conflicting provisional NAVs (or otherwise unvalued active positions) now serialize `current_value`, `unrealized_pl`, and dependent summary totals as `null` instead of `0`. Genuine closed or zero-unit positions stay `0`. Invested amounts and realized P/L remain available; portfolio totals and allocation mark `incomplete` when any active component is unknown. Same-date history continues to emit `null` `portfolio_value` so current and history agree. No frontend finance math added.

## 2026-11-25 — Unified personal Holding XIRR terminal valuation (#59)

- Fix: holdings, Asset Detail, Metric Sheet and Compare now share `scoped_mutual_fund_holding_xirr`, which values open units at the same scoped per-folio NAV as holdings valuation (provider cache plus provisional overlay), not cached-only on analytics surfaces. Conflicted or missing active NAV makes personal XIRR unavailable on every surface. Fund NAV performance, heatmaps and Compare fund series remain provider-cache-only.
- Tests: `test_personal_xirr_cashflow_scope.py` adds an independent pyxirr oracle for a provisional-overlay vs stale-cache mismatch and conflict unavailable parity.

## 2026-11-25 — Scoped MF valuation arithmetic moved to finance (#56)

- Per-folio unit replay, provider/provisional NAV resolution, NAV × units, scoped current value and the daily value series now live in framework-independent `finance/mutual_fund_valuation.py` (`value_scoped_mutual_fund_holding`, `daily_mutual_fund_values`, both built on `valuation_legs`). `portfolios/mf_valuation.py` only adapts loaded transactions and formats warnings. Holdings, Summary and value history consume the same result instead of recomputing it. Unavailable scoped values propagate as `null` on read APIs (#57).
- Behavior-preserving prefactor: no API, schema, FX, XIRR or fetch change. The only arithmetic difference is in a pathological case: a holding with a provisional NAV in which one portfolio's folio sells more units than it holds while another portfolio holds the same folio number. Its holdings value now matches Summary and history (per-folio units) instead of whole-holding FIFO units.

## 2026-11-25 — Fence stale successful MF NAV fetch finalization (#60)

- Fix: a `POST /api/v1/nav/fetch-missing` request whose 30-second claim expired and was replaced no longer writes its late provider result. Previously, a late success overwrote the replacement's cached NAV (for example NAV 20 replaced by 10). Success and failure finalization now both require the current claim token under the state-row lock. A superseded request leaves the cache row, claim, cooldown, and attempt evidence unchanged and returns the current `cache_hit`, `in_flight`, or `cooldown` state. It returns `in_flight` with `retry_after_seconds: 1` when the replacement's claim also lapsed. A late failure now returns that state instead of `provider_failure` and never issues an `attempt_id`. No new outcome values, migration, or frontend change. See [fetch-missing contract](./reference/api-transactions.md#post-navfetch-missing).

## 2026-11-25 — Release evidence for cache-first provisional MF NAV (#54)

- New [release note](./maintenance/mf-nav-48-release.md) pins the strict-NAV baseline `9d5237f` and the five ticket commits #49 `8e2eecf`, #50 `28dff3a`, #51 `c73e188`, #52 `c9b3553`, and #53 `49a3fd3` (integration branch `codex/mf-nav-48`). It records the integration diff and how it relates to `main`: the baseline is not on `main`, and a trial merge conflicts only in this changelog. It also records frozen-tree results for the backend, frontend, build, docs, and migrations, an API/security review, and rollout and rollback steps for `market_data.0007` and `transactions.0006`. Code older than #50 cannot write MF rows once `transactions.0006` is applied.
- New synthetic acceptance harness `scripts/acceptance/`. The server wrapper uses a fresh SQLite file database, a file-driven MF NAV provider stub with a call log, and blocks non-loopback network access. It refuses to start when `DATABASE_URL` is set. A Vite launcher points the proxy at that backend, and a Playwright driver checks cache hit, fetch success, unavailable/timeout with cooldown, provisional BUY/SELL/edit, later cached valuation and review, scope/FX quality, provider-only analytics, and auth/CSRF/cross-user isolation. The driver also verifies the served PIDs' working directories and commit. No application code, migration, or API change.

## 2026-11-24 — Provider-only fund analytics, historical NAV review, strict CSV (#53)

- Fund NAV performance on Asset Detail and Compare remains provider-cache-only: returns, risk, drawdowns, monthly/yearly heatmaps, benchmark pairing, and normalized series. New HTTP tests prove that adding, editing, or deleting a provisional transaction leaves them unchanged and creates no fund or benchmark history, and that Compare and Asset Detail use the same series. Additive `fund_nav_source: "PROVIDER_CACHE"`. `personal_metrics.nav_provisional` and a warning flag positions that include provisional rows. No formula changes.
- MF transaction rows add read-only `nav_review` (`provisional`, `legacy`, `missing`, `cached_discrepancy`, with `cached_nav`/`nav_difference`). `preview_mf_nav_corrections` emits the same classes plus `nav_source`, `reviewable`, and `nav_difference`, and its summary now counts each class. Provisional rows stay listed until explicitly re-saved from the cache. Refresh and reads never rewrite recorded NAV, units, fees, Paid Value, provenance, or settlements. There is still no apply mode.
- CSV import and cash preview reject provisional/consent columns (`Provisional NAV`, `Confirm Paid Value`, `NAV Source`, `Attempt ID`, …) with a row-1 `headers` error, even when the cache exists. A row that fails after parsing, including after confirmed cash-funding deposits, now returns `200` `success: false` with its row number instead of a server error. The batch still rolls back fully.
- Asset Detail and Compare state that fund performance uses provider NAV history only and badge **Includes provisional NAV** on Your Position. Compare labels the basis **Fund NAV (provider)**. The Transactions list and edit form show review states; the form shows the cached provider NAV without changing recorded values.

## 2026-11-24 — Provisional MF valuation across scopes, folios, and currencies (#52)

- Fix: holdings and Asset Detail no longer fall back to an older cached NAV when a folio's newest provisional observation is a same-date conflict. The folio is unavailable (`nav_missing`, `latest_nav: null`, `xirr: null`), as in Summary and value history.
- Fix: the Summary headline loads cached FX for provisional NAV dates. A provisionally valued fund in a non-INR base portfolio is no longer reported `fx_unavailable` and zero when its NAV date fell outside the FX window loaded for provider NAV dates (for example a first-time fund with no cached NAV and a provisional NAV older than 7 days).
- `GET /api/v1/portfolio/holdings` adds top-level `nav_provisional: true` when an open holding uses a provisional NAV (additive).
- Portfolio performance (value, cumulative return, TWROR, benchmark comparison) and the portfolio Metric Sheet add a provisional-NAV quality warning when a point in the selected range used one. Return formulas are unchanged.
- Dashboard shows a provisional-NAV banner and marks Data status **Review**. Assets shows a banner, a per-row **Provisional NAV** badge, and **Mixed NAVs** (instead of "Price unavailable") for merged all-scope rows.
- New HTTP suite `test_mf_provisional_valuation_scopes_api.py` covers boundaries, leading gaps, weekends, range starts, BUY/SELL timing, closed folios, user/portfolio/folio isolation, conflicts, cash/pending/FD components, native/display currency, missing FX, and read-only reads.

## 2026-11-24 — Provisional mutual-fund SELLs and transaction edits (#51)

- Manual MF **SELL** may use a provisional NAV under the same eligibility as BUY: attempt-bound, same user/scheme/date, cache still missing, explicit confirmations and fees. `confirm_paid_value` confirms the actual redemption proceeds. Backend calculates `market_value`. Proceeds and `TAX_WITHHELD`/`TAX_RELEASED` reuse the existing SELL path, and a zero `paid_value` falls back to units × the provisional NAV − fees. CSV import stays strict.
- Edits keep the transaction id and update linked cash rows in place. Stored provisional authority is reused only while type, scheme, NAV date, and NAV are unchanged; other changes need a fresh attempt. A cache-path edit of a provisional row sets `PROVIDER_CACHE` and clears `provisional_*` provenance.
- Cash-aware MF edits that change linked cash rows now recheck every affected portfolio/currency from the earliest old or new row date. That includes the source portfolio on a move. A negative later balance returns **409** future impact and rolls back. Previously, lowering SELL proceeds, increasing withheld tax, or moving a SELL later or to another portfolio was not rechecked. The NAV-only BUY exception is unchanged.
- `POST /api/v1/nav/provisional-preview` accepts optional `type` (`BUY` default). For SELL with `paid_value`/`fees` (optional `actual_cash_received`), it also returns `calculated_proceeds`, `tax_withheld`, and `tax_released`. Existing-row reuse requires the same type.
- Valuation overlay also uses provisional SELL NAVs for that folio's remaining units until the next cached NAV.
- Transaction form: provisional entry for SELL, with server-calculated proceeds and tax gap and SELL-specific proceeds confirmation. Type changes need a fresh fetch. A hint appears when a provisional row's cache has arrived. Rejected edits stay in the form.

## 2026-11-24 — Confirmed provisional mutual-fund BUY (#50)

- Manual MF **BUY** may be saved with a user-entered provisional NAV after the same user's unsuccessful exact-date fetch (`date_unavailable`, `timeout`, `provider_failure`) for that scheme/date, while the exact-date cache is still missing. Requires `provisional_attempt_id`, explicit `confirm_provisional_nav` and `confirm_paid_value`, and explicit fees. Forged, stale (>24h), superseded, other-user, wrong scheme/date attempts and an available cache are rejected. CSV import, bulk refresh, and SELL stay strict.
- Backend calculates `market_value` (NAV × units, half-up 4 dp); units, fees, and paid value are stored as entered. Normal cash sufficiency and atomic settlement apply; the NAV-only correction exception never applies to provisional payloads.
- Additive migration `transactions.0006`: `nav_source` (`UNKNOWN` default, no backfill), `provisional_confirmed_at`, `provisional_confirmed_by`, `provisional_failure_reason`, `provisional_attempt_id`. Transaction responses add `nav_source`, `nav_provisional`, and provisional provenance fields.
- New `POST /api/v1/nav/provisional-preview` returns the backend market value; read-only.
- Holdings, summary, allocation, XIRR terminal value, and value history value the folio with the provisional NAV from its date until the next cached NAV and flag it (`nav_provisional`, warnings). Provisional NAVs never enter `historical_prices` or fund metrics; other folios/portfolios/users are not repriced; same-date conflicts are reported, not averaged.
- Transaction form: provisional NAV entry, **Get market value**, and both confirmations after an unsuccessful fetch; market value shown from the server.

## 2026-11-24 — Exact-date missing mutual-fund NAV fetch (#49)

- Added authenticated, CSRF-protected `POST /api/v1/nav/fetch-missing`. It rechecks the exact-date cache, then fetches only the selected scheme/date from MFAPI and caches only a positive exact-date INR NAV. Outcomes: `cache_hit`, `fetched`, `date_unavailable`, `timeout`, `provider_failure`, `in_flight`, `cooldown`. Never writes transactions or cash.
- New `MutualFundNavFetchState` model (migration `market_data.0007`) holds a DB-backed in-flight claim (30s expiry), a 60-second cooldown after unsuccessful attempts, and user-bound attempt evidence (`attempt_id`) for a later provisional-entry phase. Cache hits win during cooldown. Added `AmfiNavTimeoutError` (subclass of `AmfiNavFetchError`) for timeout classification.
- Transaction form shows **Fetch missing NAV** only after a confirmed `missing` lookup (not a lookup error), with progress, outcome messages, and a cooldown countdown. Manual NAV entry stays disabled and save stays blocked without cached NAV. See [API contract](./reference/api-transactions.md#post-navfetch-missing).

## 2026-11-24 — Strict cached mutual-fund NAV writes

- MF create/update/import require positive exact-date INR cached NAV, used canonically without override or provider reads. Missing cache blocks saving until explicit refresh supplies the date. Statement units/fees/market/paid values and `VALUE_MISMATCH` are preserved; history is not silently rewritten.
- Added authenticated DB-only `GET /api/v1/nav/lookup` and read-only, user-scoped `preview_mf_nav_corrections --user-id ID` (no apply; output must stay private). Only a NAV-changing BUY correction with no linked cash and all statement/cash fields unchanged skips historical settlement backfill; other writes retain cash validation. See [MF rules](./mutual-funds.md#nav-validation-strategy) and [troubleshooting](./troubleshooting/mf-cached-nav-writes.md).

## 2026-11-23 — Fixed deposit payment corrections and release verification

- Open **Interest payments** on a current fixed deposit to edit or reverse an eligible payment by row. Reversed payments stay visible for audit. The interest report refreshes after a successful correction.
- Pull requests run the full test suites, frontend build, and documentation consistency checks. The development workflow now describes release preflight and pinned review handoffs.

## 2026-11-23 — FD detail maturity interest and renewal split reporting (#43 review)

- `GET /fixed-deposits/{id}/detail` term totals and financial-year summary include confirmed maturity settlement / renewal interest on the originating term once (event date drives FY attribution). Pending estimates stay out of actuals; confirmed delayed payouts remain once-only.
- Detail and interest-report UIs show **Interest paid to bank** and **Interest reinvested** from backend `interest_cash_amount` / `reinvested_interest_amount` (null → Unavailable, distinct from confirmed zero). Total net interest remains cash + reinvested.
- Interest report payout and reinvestment amounts use each deposit’s native currency, including when the report totals use a different display currency.
- Renewal form no longer client-checks allocation with floating-point tolerance; submits decimal strings and surfaces the backend allocation error without closing the form.

## 2026-11-22 — Read-only FD renewal audit (#44)

- New `python manage.py audit_fd_renewals [--user-id N] [--json]` and `GET /api/v1/reports/fixed-deposit-renewal-audit` (owner-scoped, `portfolio_id` / `portfolio_scope`, optional `start_date` / `end_date`). Each recorded renewal is `CONSISTENT`, `INCONSISTENT` (recorded data contradicts the #43 allocation rules, settlement, or linked bank credits), or `INCOMPLETE` (missing or ambiguous evidence such as pending final interest, an unreviewed payout discrepancy, or a payout with no linked credit), with a reason per finding, reviewable totals, and term references.
- Pending interest estimates are excluded from settled proceeds. The audit only reads: no repair, ledger backfill, or bank movement; the command runs in an always-rolled-back transaction.
- Added an integrated #40 acceptance test: renew with pending interest, Current/History split, delayed ₹1,850 payout against a ₹2,000 estimate, resolve, and value history across the renewal boundary.
- Guide: [Audit FD renewals](how-to/audit-fd-renewals.md).

## 2026-11-22 — Review and resolve FD maturity payout discrepancies (#46)

- New `POST /fixed-deposit-pending-payouts/{id}/resolve-discrepancy` (`{ comment }`, required, ≤ 1000 chars). Only an `OPEN` discrepancy moves to `RESOLVED`, recording `resolution_comment` and `resolved_at`. Confirmed amounts, payment date, the bank credit, interest report totals, and the completed term are unchanged. **409** when there is no open discrepancy (none, still pending, or already resolved); **404** for another user's payout.
- Discrepancy detection stays net vs net: flagged only when both a suggested and an actual net exist and differ (a different gross/tax split with the same net is not flagged).
- `GET /fixed-deposit-pending-payouts` accepts optional `discrepancy_status=none|open|resolved`. The FD list/detail `pending_payout` summary now includes `resolution_comment` and `resolved_at`.
- Fixed Deposits page: **Payout discrepancies to review** panel (estimated net, actual net, shortfall/excess) with **Resolve**, plus **Discrepancy open / resolved** badges and **Resolve discrepancy** on History terms. FD detail adds a **Final maturity payout** card with the same review state and resolve flow.
- Test fix: `test_cannot_cancel_renewed_fd` now renews at the matured principal so it satisfies the #43 direct-rollover allocation.

## 2026-11-22 — Pending FD maturity payouts (#45)

- Settle and Renew accept **Final interest pending** (`final_interest_pending`, optional `pending_expected_date`). Entered interest becomes a suggestion on a new `FixedDepositPendingPayout` for the completed term: no bank credit, no realized interest, and excluded from renewal proceeds (`old principal = new principal + cash payout`).
- New `GET /fixed-deposit-pending-payouts` (portfolio-scoped, with originating term) and `POST /fixed-deposit-pending-payouts/{id}/confirm`. Confirmation is atomic, posts exactly one linked maturity/closure interest credit on the actual date (net > 0), and is retry-safe via `client_request_id`; a second confirm returns **409**.
- Mismatches never block confirmation; suggested and actual amounts are kept with `discrepancy_status=OPEN` and a signed `discrepancy_amount` (resolve workflow deferred to #46).
- FD list/detail expose `pending_payout`; detail term/FY totals and the interest report count confirmed actuals once on the originating term (`PENDING_PAYOUT` source) and exclude pending estimates.
- Fixed Deposits page: pending checkbox + expected date in Settle/Renew modals, a scoped **Pending maturity payouts** panel, and a **Payout pending** badge with **Confirm payout** on History terms (other History actions stay read-only). Migration `debt.0015_fd_pending_payout`.

## 2026-11-22 — Direct FD rollover allocation and maturity payouts (#43)

- Direct renewal requires `old principal + final net interest = new principal + cash payout`. Bank cash is posted only for the cash payout (interest attributed first, then principal).
- Full rollover reinvests interest with no bank credit; principal-only rollover plus interest payout posts the interest credit once. Inconsistent allocations fail atomically.
- Renewal API/report responses expose `interest_cash_amount` and `reinvested_interest_amount`.

## 2026-11-22 — Unify periodic FD interest entry (#42)

- Shared actual-payment form for Fixed Deposits list row and detail schedule; forecast amounts stay display-only until Save.
- `POST /fixed-deposits/{id}/interest-payments` accepts optional `client_request_id` for retry-safe posting (unique per user); replays return the existing payment and bank credit without duplicating.

## 2026-11-22 — Separate Current and History fixed deposit terms (#41)

- Fixed Deposits page defaults to a **Current** list (`ACTIVE` / `MATURED`) and adds a **History** list for completed terms (`MATURED_SETTLED` / `CLOSED`), with a **Renewed** label and previous/next term links.
- `GET /fixed-deposits` accepts optional `lifecycle_view=current|history`; omitting it keeps the legacy all soft-active list. Additive response fields: `lifecycle_view`, `is_renewed`, `next_term_id`.
- Renewal does not clear `is_active` on the predecessor; Value History boundaries remain settlement-exclusive / investment-inclusive.

## 2026-11-22 — FD/bank valuation review corrections (#35)

- Native-currency FD-only / bank-cash-only reporting no longer requires FX for a zero investment subtotal (avoids false `fx_unavailable` on INR→INR).
- Headline `fx_status` is derived from current holdings conversion only; historical timeseries gap days no longer rewrite the headline status.
- Value History terminal alignment with Current Value now requires the matched valuation date, so a settled/ended series is not overwritten by today's zero headline.
- Integrated acceptance now seeds real dual valuation currencies via investment transactions, broker-cash ledger balances, FDs, and opted-in bank cash, with precise missing-FX monetary/status/warning assertions (compatibility fallback preserved).

## 2026-11-22 — FD/bank valuation consistency release evidence (#39)

- Integrated HTTP acceptance covers multi-FD, opted-in/excluded/shared bank cash, dual portfolios, component-before-aggregate checks, headline/history parity, and native-equals-display controls for specification #35.

## 2026-11-22 — Preserve FX lookback at FD/bank history range openings (#38)

- Value History for FD and opted-in bank cash preloads the seven-calendar-day FX window before the first emitted date, so bounded ranges keep opening values that ALL already had.
- Future observations and rates older than seven days remain unavailable; non-terminal overlapping points agree between bounded ranges and ALL.

## 2026-11-22 — Consistent opted-in bank-cash FX valuation (#37)

- Opted-in bank cash summary and holdings preload the seven-calendar-day cached FX lookback (same-day, prior-day, exact-seven, inverse-only; eight-day/future/absent stay unavailable).
- Bank display amounts continue to be added after investment conversion so they are not converted twice; excluded/inactive/ambiguous accounts remain excluded and All Portfolios counts each eligible bank once.

## 2026-11-22 — Correct current FD valuation FX lookback and conversion (#36)

- Current FD summary, holdings, and Debt allocation preload the seven-calendar-day cached FX lookback so eligible prior rates cover weekends and holidays.
- Investment subtotals convert to display currency before FD display amounts are added, so already-converted FD principal is not converted again.
- Synthetic oracle: INR 100,000 FD + INR 100 investment at INR→EUR 0.01 → EUR 1,001 (native INR 100,100) with same-day or Friday-only FX on Sunday.

## 2026-11-21 — Responsive header nav no longer overlaps brand or controls

- Sticky app header primary navigation scrolls horizontally at desktop widths so all seven links remain reachable without painting under the brand subtitle/data-note or portfolio/currency controls.
- Brand copy stays constrained inside the brand column. Narrow stacked layouts keep the existing intentional nav scroll.

## 2026-11-20 — Folio navigation authorization and encoding

- Asset Detail ignores superseded requests so late folio errors cannot overwrite the current authorization result. Added Assets URL, decoded-detail and API-client special-character folio coverage, alongside query-preservation tests (#34).

## 2026-11-20 — Pending-purchase valuation edge cases

- Added bounded-range, missing-NAV, direct/filled/missing-FX and legacy-mode regressions (#33). Historical display conversion now loads the opening FX lookback; recognized fund units without cached NAV remain unavailable instead of showing a cash-only portfolio value. All Portfolios preserves an unknown child valuation even beside known holdings, including cumulative-return and TWROR history.

## 2026-11-20 — Compare personal folio scope

- Compare now honors an explicit folio filter for personal XIRR instead of silently using all folios. Unknown folios return 404; fund NAV performance is unchanged. Distinct-return folio fixtures prevent false parity checks.

## 2026-11-20 — Personal XIRR validation and finance extraction

- Moved native-INR holding settlement/XIRR math into `finance/personal_holding_xirr.py` (Django adapter remains thin). Added pure-finance oracle/NPV coverage, paid-value-zero sell fallback HTTP coverage, and shared UI helper-text selection for review-required vs calculated states.

## 2026-11-20 — Personal XIRR cash-flow and scope regressions

- Added HTTP regressions for investment-date cash flows, fee-inclusive paid value (no double count), actual redemption receipts, partial/same-day flows, missing/nonpositive/oversold unavailable states, folio/portfolio scope, display-currency/range independence, and holdings/Asset Detail/Metric Sheet/Compare parity.

## 2026-11-20 — Exclude future NAV from personal XIRR

- Personal mutual-fund XIRR values remaining units with the latest cached NAV on or before the valuation date. Later cache rows cannot change that date's return; open positions without eligible NAV are unavailable; fully redeemed positions still use realized cash flows.

## 2026-11-20 — Native-INR personal XIRR for mutual fund holdings

- **Personal XIRR:** Asset Detail header, holdings, Metric Sheet and Compare share one native-INR money-weighted return (`personal_metrics.basis: native_inr`, status `calculated`/`unavailable`). Investment dates, paid values / net redemption proceeds, and remaining units at cached NAV replace the legacy EUR-mixed estimate (~491.67% on the 958-day fixture → ~6.54%).
- **Fund metrics unchanged:** NAV-only fund performance stays separate; `metrics.return.xirr` remains unavailable for MF subjects. Display currency does not affect the INR personal return. Portfolio XIRR formulas are unchanged.
- **UI/docs:** Your Holding XIRR helper copy and Cumulative NAV Return labeling; contract docs updated in `17-mf-nav-performance.md` and API references.

## 2026-11-11 — Sortable classification and folio breakdowns

- Assets Breakdowns adds editable Equity, Debt and Hybrid classification, a scheme Actions column, sorting, and a folio view across portfolios. Personal classification affects Breakdowns only.

## 2026-11-11 — Assets allocation and fund breakdowns

- Assets allocation shows readable holding names and supports scheme or folio grouping, with a drill-down into Holdings.
- The Breakdowns view shows AMC and category exposure, distinct scheme and folio counts, and scheme-level units.

## 2026-11-11 — Assets overview and holdings layout

- Assets shows scoped Equity, Debt, and Cash totals, with investment-type filters for active holdings. Allocation appears above a full-width Holdings table. Hybrid funds count toward Equity in this overview and retain their source classification.

## 2026-11-10 — Native-INR fund performance and personal-position separation

- **MF analytics:** Asset Detail and Compare share NAV-only fund returns/risk/drawdown inputs, independent of purchase/folio timing and display currency. Added explicit coverage, missing-gap/partial-period handling and currency-compatible comparison checks. Stock/portfolio formulas are unchanged.
- **Personal context:** Your Position and Your Holding XIRR are separate. Audits confirmed legacy personal XIRR currency inconsistency and portfolio settlement-timing artifacts; warnings and findings are recorded, with corrections still requiring separate approval.
- **Safety/verification:** No migrations, live portfolio mutations or provider-on-read changes. Regression/API/UI tests and a two-axis review cover specification #3 and its approved phases.

## 2026-11-09 — Current NAV verification and accurate refresh outcomes

- **Transactions:** API verification reflects the current exact-date cached NAV instead of a stale saved import-time snapshot. Reads remain provider-free and do not alter transaction values or stored snapshots. Missing dates and mismatches remain visible.
- **NAV refresh:** Include missing historical transaction NAV dates even when newer cache rows exist. Count valid empty/up-to-date results as skipped rather than synced; keep provider errors and malformed payloads as failures. No schema or API field changes.
- **Tests/docs:** Added SQLite regressions for stale verification, exact-date gaps, refresh-to-list behavior, historical backfill, and refresh outcomes; documented diagnosis and safe recovery.

## 2026-08-01 — Market data refresh skips invalid provider prices

- **Fix:** `make refresh` no longer fails when yfinance returns `NaN` or infinite adjusted-close values; invalid provider rows are skipped before writing `HistoricalPrice.close_price`.
- **Tests:** `cd backend && DJANGO_TEST_USE_SQLITE=1 .venv/bin/python -m pytest tests/test_market_data_sync.py -q`.

## 2026-11-11 — Mutual fund folio navigation

- Assets holdings open the selected mutual fund folio. A scheme link with several folios offers a picker while fund NAV performance remains available.
- Folio picker updates preserve other Asset Detail query parameters.

## 2026-11-11 — More room for Assets allocation and fund categories

- Assets uses a larger allocation donut with names and weights on hover and a collapsed holding list for keyboard and touch selection.
- The fund category breakdown aligns values, weights, counts and scheme units in columns. Missing category metadata is reported once per view and marked on affected schemes.

## 2026-11-10 — Agent workflow configuration

- **Workflow:** Configured GitHub Issues for specifications and implementation tickets, the five default triage labels, and single-context domain documentation guidance. Added agent entry-point references without replacing existing product rules or backlog guidance.
- **Scope:** Documentation and GitHub label setup only; no runtime behavior or portfolio data changes.

## 2026-11-11 — Pending mutual fund purchases in portfolio history

- Cash-aware historical valuations carry a linked fund purchase from its cash settlement date through the day before units enter holdings. This prevents artificial portfolio returns and drawdowns during allotment gaps. Pending amounts are unavailable to spend. No API or schema changes.

## 2026-11-09 — Dashboard reconciliation and allocation currency

- **Fix:** Convert native stock/MF values with cached FX before building dashboard allocation buckets. Previously INR amounts could be labelled EUR despite correct headline conversion. Missing FX remains explicitly partial rather than leaking unconverted values.
- **Clarity:** KPI hover definitions explain current cached valuation versus remaining FIFO cost basis. Existing headline formulas and transaction values are unchanged; gross BUY payments are a different measure.
- **Tests/docs:** Added allocation-currency and missing-FX regressions, KPI tooltip coverage, and a dedicated dashboard totals troubleshooting page linked from the symptom index.

## 2026-10-09 — Stock close prices and cash dividends

- **Prices:** Stock sync stores Yahoo’s market close (`auto_adjust=False`), which is split-adjusted and not dividend-adjusted. Benchmarks still use adjusted closes. Existing cached stock rows stay dividend-adjusted until stock history is rebuilt.
- **Dividends:** A cash-aware `DIVIDEND` with `dividend_gross` and `dividend_tax_withheld` writes `DIVIDEND_CASH` for the gross amount and `TAX` for the withholding. Net broker cash is gross minus tax. Share count does not change. The add-transaction form asks for those amounts instead of quantity and price.

## 2026-10-07 — Zero-cost stock receipts

- **Fix:** A cash-aware BUY with price and fees of 0 (spin-off, bonus shares, demerger allocation) is saved without a cash ledger row. Previously settlement tried to write amount 0 and the request returned HTTP 500.

## 2026-10-07 — SELL cash above calculated proceeds

- **Cash:** A SELL may record `actual_cash_received` above calculated proceeds (`qty × price − fees`, or mutual-fund proceeds). The extra cash is a positive `TAX_RELEASED` ledger row (released withheld tax, such as capital-gains tax returned on a loss). `SELL_SETTLEMENT` stays at calculated proceeds. Net cash is the actual amount received.
- **Frontend:** The transaction modal previews “Withheld tax released” when actual cash is higher than calculated proceeds.

## 2026-10-06 — Google sign-in from 127.0.0.1

- **Fix:** Sign in with Google now starts on `http://localhost:<port>` when the app is opened at `127.0.0.1` or `::1`. The OAuth callback is `localhost:8000`, and a session cookie set on `127.0.0.1` is not sent there, which made django-allauth return **Third-Party Login Failure** (HTTP 401).
- **Docs:** `docs/troubleshooting/google-oauth-errors.md`.

## 2026-08-01 — Transaction modal corporate-action guidance

- **Frontend:** Add Transaction now explains when to use `STOCK_SPLIT` versus a zero-price `BUY` for bonus shares, spin-offs, demergers, or new tickers allocated from an existing holding.
- **Tests:** Added frontend coverage for the guidance and zero-price stock allocation submission; added backend API coverage that zero-price stock `BUY` remains accepted.

## 2026-11-09 — CSV cash funding precision

- **Fix:** CSV cash previews round simulated BUY/SELL cash effects to the ledger's four decimal places (`ROUND_HALF_UP`), matching settlement writes. Previously high-precision amounts could produce invalid proposed deposits and HTTP 500 after confirmation, leaving the cash dialog open.
- **Safety:** SQLite regression tests cover confirmed MF imports, preview precision, and rollback of deposits, transactions, and settlements after failures. No schema or API shape changes.
- **Troubleshooting:** Added a dedicated CSV cash funding import page with confirmation diagnosis and safe retry guidance, linked from the symptom index and documentation navigation.

## 2026-08-02 — Debt migration alignment for maturity value source

- **Fix:** Added the missing debt migration so `FixedDeposit.maturity_value_source` matches the Django model width (`max_length=32`), resolving the `make refresh` warning about unapplied model changes in the `debt` app.
- **Validation:** `makemigrations debt --check --dry-run`, targeted fixed-deposit API tests, `make refresh`, and docs checks.

## 2026-07-02 — Logout redirects to landing page

- **Frontend:** Log out navigates to `/` (public landing) instead of `/login`.

## 2026-07-02 — Public landing page (`/`)

- **Routing:** Unauthenticated `/` shows a public KPulla company/landing page; authenticated `/` redirects to `/dashboard`. Dashboard primary route is now `/dashboard` (was `/`). Protected routes unchanged.
- **Frontend:** `Landing.jsx` + `Landing.css` — editorial hero, story, snapshot, philosophy, feature cards, static mock dashboard preview; no portfolio API calls.
- **Auth:** Login/register success navigates to `/dashboard`; public-only auth routes redirect authenticated users to `/dashboard`.
- **Tests:** `Landing.test.jsx`, updated `App.test.jsx`, `AppRoutes.inventory.test.jsx`, login/register navigate tests.
- **Docs:** `page-layouts.md`, `frontend-design.md`, `current-state.md`.

## 2026-06-30 — FD-PERF-2: Portfolio-attributed FD payout income for performance

- **Product model:** Payout FD interest belongs to the FD’s portfolio (`FixedDeposit.portfolio`), not bank visibility. External/excluded bank does not block return recognition.
- **Service:** `debt/fd_attributed_income.py` — attributed income events; cumulative merge into return PV series; XIRR positive flows when bank cash not in scope PV.
- **Metrics:** `metric=value` / summary `current_value` unchanged (principal + included bank only). `twror`, `cumulative_return`, and XIRR include net attributed income when bank excluded; no double count when bank included.
- **Tax:** Performance uses `net_interest`; gross/tax in FD detail/tax reports only. Gross-of-tax performance deferred.
- **Tests:** `test_fd_attributed_income.py`.

## 2026-06-30 — FD-DETAIL-CALC-1: Fixed Deposit detail page with interest schedule

- **Route:** `/fixed-deposits/:id` — detail page with FD summary, KPIs, expected interest schedule, actual credit recording/editing, Indian FY filter, detailed calculation.
- **API:** `GET /fixed-deposits/{id}/detail`; `PATCH /fixed-deposit-interest-payments/{id}` updates payment + linked bank cash movement.
- **Schedule:** Read-only forecast from FD terms (Actual/365); payout FDs get per-period rows; compounded FDs get single maturity accrual row.
- **Tests:** `test_fd_detail_api.py`, `test_finance_fd_interest_schedule.py`, `FixedDepositDetail.test.jsx`.

## 2026-06-30 — FD-INTEREST-MATURITY-LOGIC-1: Compounded vs payout FD estimates

- **Compounded FD:** estimated maturity value = principal + compounded interest (Actual/365 fractional years).
- **Payout FD (monthly/quarterly/half-yearly/annual):** maturity value = principal; `estimated_total_interest` and `estimated_periodic_interest` for payout schedule.
- **API:** `estimate_type`, `estimated_total_interest`, `estimated_periodic_interest`, `estimate_message`; `maturity_value_source` adds `AUTO_PRINCIPAL` for payout FDs.
- **UI:** Separate preview headings and holdings display; payout rows show "Principal returned" not inflated maturity.
- **Legacy:** Payout FDs with inflated stored auto values display/correct to principal dynamically; `recalculate_fd_maturity_estimates --apply` persists fix.

## 2026-06-30 — FD edit: allow investment date correction on ledger-backed FDs

- **Edit FD:** Investment date and maturity date are editable after `FD_OPENING`; changing investment date moves the linked opening bank debit to the same date and recalculates maturity estimates.
- **Still locked after opening:** principal, currency, funding bank account, portfolio.
- **Validation:** Funding balance as of new investment date (excluding the FD opening debit); rejects if interest payments exist before the new date.

## 2026-06-30 — FD-HOLDINGS-UX-1: Maturity value in holdings + action strip UX

- **API:** `resolve_maturity_display()` on FD list/detail returns dynamic maturity estimates when stored fields are null (legacy rows); never overwrites user-confirmed semantics in DB.
- **Command:** `python manage.py recalculate_fd_maturity_estimates` (dry-run default; `--apply` persists estimate fields only).
- **UI:** Holdings table shows maturity value with Auto estimate / User confirmed badge; full-width action strip below each FD row (grouped: common, lifecycle, maintenance).
- **Not changed:** Settlement accounting; estimates are display-only, not auto-settlement proceeds.

## 2026-06-30 — Diátaxis docs site + `make dev` integration

- **Navigation:** MkDocs reorganized by reader intent (Getting Started, Tutorials, How-to, Concepts, Reference, Maintenance, Troubleshooting, Decisions, Changelog). Detailed legacy specs remain in `docs/` and are linked from summary pages.
- **Dev stack:** `make dev` now starts MkDocs on port **8002** alongside Postgres, Django, and Vite. `make stop-dev` / `make stop-all` stop the docs server; `make ports` includes :8002.
- **Local domain:** `site_url` and `dev_addr` set for `docs.kpulla6.com` — see `docs/how-to/local-docs-domain.md`.
- **Checks:** `make docs-check` runs `mkdocs build --strict` plus `scripts/check_docs_consistency.py` (required Diátaxis pages, nav, links, API paths, stale phrases).
- **Hooks:** `scripts/mkdocs_hooks.py` debounces live reload during `docs-serve`.

## 2026-06-30 — MkDocs documentation portal + maintenance checks

- **Portal:** MkDocs Material site (`mkdocs.yml`, `docs/index.md`); browse with `make docs-serve` (port 8002).
- **Commands:** `make setup-docs`, `make docs-build`, `make docs-check` (strict MkDocs + `scripts/check_docs_consistency.py`).
- **Deps:** `requirements-docs.txt` installed into backend venv (no production dependency changes).
- **Maintenance:** `docs/maintenance/obsolete-code-audit.md` — conservative backend dead-code report (no deletions).
- **Build output:** `site/` gitignored.

## 2026-06-30 — Docs consistency audit (rules/docs/code alignment)

- **current-state.md:** Removed stale MF “Not wired” notes (MF-1..MF-11b are implemented); updated MF summary table; aligned app-shell wording with Executive Portfolio OS top-nav layout (no permanent left sidebar).
- **api-design.md:** Renamed cash-unification section from “Planned” to “Implemented”.
- **auth.md**, **frontend-design.md**, **page-layouts.md:** Replaced outdated “sidebar” references with header/top-nav where the shell uses sticky header controls.
- **320-cash-ledger.mdc:** Updated Cash-6 phase gate — cash in portfolio analytics is implemented, not future work.
- **No code or API behavior changes.**

## 2026-06-29 — FD-MATURITY-VALUE-1: Estimated and user-confirmed maturity value

- **Model:** `estimated_maturity_value`, `expected_maturity_value`, `maturity_value_source` (`AUTO_ESTIMATE` \| `USER_CONFIRMED`), `maturity_estimate_method`, `maturity_value_note` on `FixedDeposit`.
- **Estimate:** `finance/fixed_deposits.py` — annual compounding Actual/365 for `COMPOUNDED`; simple interest Actual/365 for payout frequencies; supports non-whole terms.
- **API:** `GET /fixed-deposits/maturity-estimate` preview; create/update accept optional `expected_maturity_value`, `use_auto_maturity_estimate`, `maturity_value_note`; list/detail include estimated/expected values and interest deltas.
- **UI:** FD form live estimate from API; user override toggle; holdings table maturity value column with source badge.
- **Not changed:** Settlement/closure accounting; estimated value is not auto-used as realized proceeds.

## 2026-06-29 — FD-FUNDING-MODEL-1B: Historical FD seed-and-create flow fix

- **Funding balance:** FD validation and `GET .../balance?as_of=` use funding-aware as-of balance that ignores reversed bank movements (e.g. cancelled FD openings) so backdated FD recreation works after cancellation.
- **FD opening debit:** `FD_OPENING` creation uses the same funding balance check as FD create pre-validation.
- **Seed defaults:** Suggested/historical seed date defaults to **investment date − 1 day** (UTC-safe) to avoid same-day ordering ambiguity; same-day deposits still count when dated on investment date.
- **Seed API:** Returns funding `balance_as_of_date`; rejects duplicate seed (same bank/date/amount/reason) with `409` + existing movement id.
- **Insufficient balance errors:** Include `bank_account_id`, `suggested_seed_date`, `suggested_seed_amount`.
- **FD create UI:** Seed panel uses suggested date/amount; disables while seeding; success refreshes as-of balance and shows movement summary without auto-submitting FD.
- **Diagnostic:** `python manage.py bank_balance_timeline --bank-account-id <id> --from YYYY-MM-DD --to YYYY-MM-DD`.

## 2026-06-29 — FD-FUNDING-MODEL-1: FD funding decoupling + historical bank balance seed

- **FD create:** Explicit `portfolio_id` + `bank_account_id`; bank portfolio link optional (extends CASH-MODEL-REFINE-1).
- **Historical seed:** `POST /api/v1/bank-accounts/{id}/seed-balance` creates audited `MANUAL_DEPOSIT` for backdated FD funding; no FD or portfolio holdings created.
- **FD create UI:** Insufficient as-of balance shows missing amount + inline “Seed missing balance” panel; seed then refresh balance; user submits FD separately.
- **Deferred:** Broker-funded FD, partial mixed funding, broker-bank transfer.

## 2026-06-29 — CASH-MODEL-REFINE-1: Decouple bank accounts from FD portfolio linking

- **Product model:** Bank accounts are external funding sources; `BankAccount.portfolio` is **cash visibility only** and does not control FD creation.
- **FD create API:** Requires explicit `portfolio_id` and `bank_account_id`; rejects missing portfolio with clear validation message; unlinked bank accounts may fund FDs; FD portfolio is the selected portfolio, not derived from bank link.
- **FD create UI:** Explicit portfolio selector; funding-source copy; unlinked bank no longer blocks create.
- **Legacy:** Existing FD rows unchanged; `portfolio_mismatch_warning` remains read-only when FD portfolio differs from bank cash visibility link.
- **Deferred:** Broker-funded FD, partial mixed funding, bank account portfolio field removal.

## 2026-06-26 — MILESTONE-CLOSEOUT-1: Cash unification + FD tax reporting closeout

- **Docs audit:** Aligned `current-state`, `project-summary`, `decisions`, `cash-unification`, `cash-ledger`, `fixed-deposits*`, `api-design`, `api-contracts`, `database`, `frontend-design`, `page-layouts`, and backlog index with implemented behavior.
- **Cash stream (complete):** CASH-UNIFY-0..4B, CASH-UNIFY-4A stabilization, CASH-CORR-1A broker reversal — two-ledger model, `/cash/overview`, Cash page Broker/Bank split, bank link/delink (inclusion only), FD portfolio from bank link, display-currency auto-select, diagnostics command.
- **FD tax stream (complete):** FD-TAX-1 report, FD-TAX-1A polish, FD-TAX-2 CSV export — read-only; not tax advice; no accounting changes.
- **Deferred (indexed):** CASH-UNIFY-5 transfer, FD-FUND-BROKER, broader CASH-CORR-1 reclassification, FX-1/FX-2, FD-ACC-10C/10D, FD-ANALYTICS-1/2.
- **Graphify:** `make graphify` (`graphify update .`) when tooling available.
- **No runtime/code changes** unless Graphify output refreshed.

## 2026-06-26 — FD-TAX-2: FD Interest & Tax report CSV export

- **API:** `GET /api/v1/reports/fixed-deposit-interest/export.csv` — read-only CSV export; same filters/exclusions as JSON report; detail rows only (`group_by` ignored).
- **CSV:** UTF-8; `Content-Disposition` filename `fd-interest-tax-{start}-to-{end}.csv`; 16 documented columns including display-currency fields when requested.
- **Frontend:** **Export CSV** button on Interest & Tax report; uses current portfolio scope, dates, and display currency; helper text; inline export errors.
- **Tests:** CSV API tests in `test_fixed_deposit_interest_report_api.py`; `exportFixedDepositInterestReportCsv` + component export tests.
- **Deferred:** PDF/email/scheduled reports; tax advice.

## 2026-06-26 — FD-TAX-1A: FD Interest & Tax report UI polish

- **Filters:** `group_by=bank` exposed in UI; **Reset filters** restores current-calendar-year default range and `group_by=none`.
- **Defaults:** Date range defaults to Jan 1 of current year through today (unchanged intent, documented).
- **Copy:** Notes for reversed-payment exclusion, zero-interest settlement/renewal exclusion, and not-tax-advice disclaimer.
- **Totals:** Row count KPI; FX/mixed-currency warnings shown near summary cards.
- **Table:** Clearer columns (Source, Bank / Institution, FD account, display currency when converted); readable source labels.
- **Grouped totals:** User-readable group labels (e.g. “Grouped by Bank account”).
- **Empty state:** Explains dependency on recorded interest, settlement, or renewal interest.
- **Tests:** `FixedDepositInterestReport.test.jsx`; `FixedDeposits.test.jsx` updates.
- **Deferred:** CSV export (FD-TAX-2); no accounting/API changes.

## 2026-06-26 — CASH-UNIFY-4A: Cash unification audit and stabilization

- **Audit:** Verified broker/bank cash separation, link/delink (no movements/balance change), All Portfolios no double-count, FD portfolio derivation, broker reversal (bank unaffected), display-currency auto-switch (portfolio base / All Portfolios preserve / unsupported unchanged).
- **Diagnostics:** Read-only `manage.py cash_overview_diagnostics [--portfolio-id ID] [--username USER] [--json]` — broker/bank summaries, unlinked accounts, heuristic same-date/same-amount broker+bank duplicate hints.
- **UI polish:** Cash page copy warns not to add duplicate bank cash when reversing mistaken broker entries; Settings → Bank Accounts uses **Linked portfolio** terminology throughout.
- **Docs:** Cash unification stream marked **stabilized**; deferred items indexed (CASH-UNIFY-5, FD-FUND-BROKER, CASH-CORR-1, FX-1/FX-2, FD-TAX-1A).
- **Tests:** `test_cash_overview_diagnostics.py`; `portfolioContext` All Portfolios / unsupported base currency; `Cash.test.jsx` duplicate-bank-cash warning.

## 2026-06-26 — CASH-UNIFY-4B: Bank link modal fix + portfolio display currency auto-select

- **Bank link UI fix:** “Link to portfolio” / “Change linked portfolio” now open a dedicated modal with portfolio selector (CASH-UNIFY-4 had wired these to the full edit form at the bottom of the page — invisible without scrolling).
- **Link modal:** Save sends `portfolio_id` only; delink unchanged (`portfolio_id=null`); FD warning in modal; inline API errors; empty portfolio state.
- **Display currency:** Selecting a specific portfolio auto-sets Display Currency to that portfolio’s `base_currency` when supported (EUR/USD/INR/GBP/CHF). **All Portfolios** preserves current display currency. Unsupported/missing base currency leaves display currency unchanged. Manual currency change on same portfolio is not overwritten until portfolio changes again.
- **Deferred:** CASH-UNIFY-5 transfer, broker-funded FD.

## 2026-06-26 — CASH-UNIFY-4: Bank account link/delink UX and portfolio inclusion

- **Settings → Bank Accounts:** **Linked portfolio** column; **Link to portfolio**, **Change linked portfolio**, and **Delink from portfolio** actions; optional link on create; helper text that link/delink does not create cash movements or change balance.
- **API:** `PUT /api/v1/bank-accounts/{id}` with `portfolio_id` (set or `null`) — FK update only; response includes `portfolio_id`, `portfolio_name`, `portfolio_assignment_status`, `active_fixed_deposit_count`. FD warning when changing link on account with active FDs (UI only; not blocked).
- **Cash overview:** Linked bank cash appears in selected portfolio Bank Cash; relink moves inclusion without balance or movement changes; delinked banks excluded unless `include_unassigned=true`. Warning copy uses “portfolio link” terminology.
- **FD create:** Unchanged CASH-UNIFY-2 behavior; helper copy references linked portfolio derivation.
- **Tests:** `test_bank_accounts_api` link/delink/no-movement/balance; `test_cash_overview_api` relink/delink scope; `test_fixed_deposits_api` relink FD derivation; `BankAccountManagement.test.jsx`, `FixedDeposits.test.jsx`.
- **Deferred:** CASH-UNIFY-5 broker-bank transfer, broker-funded FD, CASH-CORR-1 reclassification.

## 2026-06-26 — CASH-CORR-1A: Safe broker cash ledger reversal

- **Broker cash reversal:** `POST /api/v1/cash/ledger/{id}/reverse` with `reversal_date` and `reason` creates an opposite manual broker entry (`CASH_DEPOSIT` ↔ `CASH_WITHDRAWAL`) linked via `reverses` / `is_reversal` / `reversal_reason`. Original row preserved (no silent delete).
- **Eligibility:** Manual `CASH_DEPOSIT` / `CASH_WITHDRAWAL` only; not linked, transfer, system, already reversed, or reversal rows.
- **Management command:** `reverse_broker_cash_entry --entry-id … --reason …` (dry-run default; `--apply` to write).
- **Cash page:** Reverse action on eligible broker ledger rows with confirmation; bank cash unaffected.
- **Migration:** `cash/0003_cashledgerentry_reversal_fields`.
- **Deferred:** Cross-ledger reclassification, bank movement changes, broker-bank transfer, auto-fix of entry #103.

## 2026-06-25 — CASH-UNIFY-3A: Cash page attribution, diagnostics, and broker actions

- **Root cause (manual QA):** CASH-UNIFY-3 WIP mapped `/cash/balances` (broker-only) into the unified Broker/Bank layout, so bank cash (e.g. ~1.1M INR on IndianInvestments) could appear under Broker Cash KPI/rows. Fix: Cash page consumes only `GET /api/v1/cash/overview`, filters rows by `ledger_type`, and uses `totals.broker_cash*` / `totals.bank_cash*` (never `fetchCashBalances` for the split).
- **Broker Cash:** Section and KPI from `BROKER_CASH` rows only; per-row ledger type + source (`cash_ledger_entries` → CashLedgerEntry). **Broker Cash actions** (deposit, withdrawal, bulk, transfer) remain in page header.
- **Bank Cash:** Section and KPI from `BANK_CASH` rows only; read-only; source (`cash_movements` → CashMovement); assignment status and include-in-portfolio-value columns.
- **Visibility:** Always-on toggle **Show unassigned / ambiguous bank accounts** (`include_unassigned=true` refetch). Diagnostic copy explains source columns and defers correction to CASH-CORR-1.
- **Tests:** Vitest attribution/KPI/IndianInvestments fixture; pytest `test_overview_totals_not_swapped_broker_zero_bank_positive`.
- **Deferred:** broker-funded FD, CASH-CORR-1 reclassification, ~~CASH-UNIFY-4 link/delink UX~~ (done in CASH-UNIFY-4).

## 2026-06-24 — CASH-MODEL-REFINE-0: Bank account portfolio link & FD funding semantics (docs only)

- **Model refinement:** `BankAccount` is an independent real-world cash account; `BankAccount.portfolio` is a **current portfolio link** / **default investment portfolio**, not absolute ownership.
- **Link/delink:** Changing the portfolio link reclassifies portfolio inclusion only — **no cash movements**, balances unchanged.
- **Unlinked bank cash:** Remains **external/unassigned** bank cash; visible via `include_unassigned` on Cash overview; not attributed to a single portfolio scope.
- **FD funding (target product rules):** FD create requires **one clear funding source** — either (1) a **linked** bank account, or (2) **broker cash** from the selected portfolio. **Partial bank + broker funding is not supported.** Unlinked bank accounts cannot fund an FD until linked.
- **FD funding (runtime today):** Only **linked bank account** path is implemented (`FD_OPENING` debit on bank ledger). Broker-cash-funded FD is **not implemented** — documented for future phase.
- **Distinctions documented:** link/delink (classification) vs **CASH-UNIFY-5** transfer (actual movement) vs **CASH-CORR-1** correction/reclassification (audited fix for mistaken entries).
- **Backlog reprioritized:** CASH-UNIFY-3A (Cash page verification/fix), CASH-UNIFY-4 (link/delink UX + inclusion stabilization), CASH-CORR-1 (safe reclassification).
- **No runtime, API, migration, or frontend changes.**

## 2026-06-24 — CASH-UNIFY-3: Unified Cash / Liquid Holdings page UI

- **Cash page (`/cash`):** Retitled **Cash / Liquid Holdings**; consumes `GET /api/v1/cash/overview` via `fetchCashOverview` for KPI strip (Total / Broker / Bank Cash) and separate Broker Cash + Bank Cash tables.
- **Broker Cash:** Existing deposit/withdrawal/transfer/bulk actions and broker ledger unchanged; actions labeled as broker-cash-specific.
- **Bank Cash:** Read-only rows (assignment status, include-in-portfolio-value, display/native balances); link to Settings → Bank Accounts; optional **Show unassigned bank accounts** toggle (`include_unassigned`).
- **Warnings:** FX partial/unavailable, API `warnings`, excluded unassigned/ambiguous bank account counts.
- **Unchanged:** No ledger merge, no bank movement CRUD on Cash page, no summary/performance/accounting changes. Display-currency edge-case polish deferred to CASH-UNIFY-4.

## 2026-06-24 — CASH-UNIFY-2: FD portfolio derived from bank account

- **FD create:** `POST /api/v1/fixed-deposits` derives `FixedDeposit.portfolio` from `bank_account.portfolio`. Optional `portfolio_id` must match or is omitted; conflicting or unassigned/ambiguous bank accounts return **400** with structured fields (`bank_account_id`, `bank_account_portfolio_id`, `portfolio_assignment_status`, `hint`, …).
- **FD update:** When `bank_account_id` or `portfolio_id` is editable (no opening movement), portfolio must align with the selected bank account.
- **Renewal:** Unchanged accounting; new FD portfolio must match bank account portfolio (rejects legacy mismatch).
- **Read API:** `portfolio_mismatch_warning` on FD list/detail when legacy `fd.portfolio_id ≠ bank_account.portfolio_id` (no auto-rewrite).
- **Frontend:** FD create modal shows derived portfolio read-only; blocks unassigned/ambiguous bank accounts.
- **Deferred:** Display-currency cash totals stabilization (CASH-UNIFY-4).

## 2026-06-24 — CASH-UNIFY-1: Bank account portfolio ownership + cash overview API

### Added
- **`BankAccount.portfolio`** — nullable FK to `Portfolio` (migration `debt/0009_bankaccount_portfolio`); exposed on bank account CRUD as `portfolio_id`, `portfolio_name`, `portfolio_assignment_status` (`ASSIGNED` / `UNASSIGNED` / `AMBIGUOUS`).
- **`manage.py infer_bank_account_portfolios`** — dry-run default; `--apply` sets portfolio when FD/movement signals are unambiguous; never creates cash movements.
- **`GET /api/v1/cash/overview`** — read-only unified broker + bank cash rows (`ledger_type`: `BROKER_CASH` | `BANK_CASH`); optional `display_currency`, `include_unassigned`; exclusion counts/warnings for unassigned/ambiguous bank accounts.
- **Frontend:** `fetchCashOverview` in `api.js`.

### Unchanged
- FD create portfolio selection (CASH-UNIFY-2). **Done (CASH-UNIFY-2).**
- Cash page UI (CASH-UNIFY-3). **Done (CASH-UNIFY-3).**
- `/cash/balances`, ledger writes, summary/performance valuation.
- No ledger merge or auto-created movements.

## 2026-06-24 — CASH-UNIFY-0: Unified cash domain model (design only)

- **Design doc:** [cash-unification.md](./cash-unification.md) — portfolio cash holdings taxonomy (broker + bank; physical deferred), two-ledger separation, future `BankAccount.portfolio` ownership, FD portfolio derivation from bank account, future Cash tab layout, backfill strategy, safety rules, implementation phases CASH-UNIFY-1..6.
- **ADR:** [decisions.md](./decisions.md) § CASH-UNIFY-0.
- **Backlog aligned:** [002](./backlog/002-cash-unify-1.md)–[005](./backlog/005-cash-unify-4.md) scopes updated to match roadmap (ownership → FD derivation → UI → terminology/display-currency).
- **No runtime, API, migration, or frontend behavior changes.**

## 2026-06-24 — FD-CASH-ASOF-1: FD create as-of bank balance diagnostics and UX

- **Root cause:** FD create validates **bank ledger balance as of `investment_date`**; create form showed **current** ledger balance only, which can exceed as-of balance when deposits are dated after the FD investment date.
- **API:** richer `400` on insufficient balance (`available_as_of_date`, `current_balance`, `investment_date`, `shortfall`, `hint`, `latest_ledger_balance_date`); new `GET /api/v1/bank-accounts/{id}/balance?as_of=YYYY-MM-DD`.
- **Frontend:** create modal shows current vs as-of balances; structured error panel; auto-scroll/focus on create failure; Cash tab vs Bank Ledger helper text.
- **Clarified:** Portfolio Cash (broker `CashLedgerEntry`) ≠ Bank Ledger (`CashMovement`); reference `opening_balance` is not ledger cash until seeded.
- **No accounting rule changes.**

## 2026-06-24 — FD-CASH-ASOF-1: FD create as-of bank balance diagnostics and UX

- **Root cause:** FD create validates **bank ledger balance as of `investment_date`**; create form showed **current** ledger balance only, which can exceed as-of balance when deposits are dated after the FD investment date.
- **API:** richer `400` on insufficient balance (`available_as_of_date`, `current_balance`, `investment_date`, `shortfall`, `hint`, `latest_ledger_balance_date`); new `GET /api/v1/bank-accounts/{id}/balance?as_of=YYYY-MM-DD`.
- **Frontend:** create modal shows current vs as-of balances; structured error panel; auto-scroll/focus on create failure; Cash tab vs Bank Ledger helper text.
- **Clarified:** Portfolio Cash (broker `CashLedgerEntry`) ≠ Bank Ledger (`CashMovement`); reference `opening_balance` is not ledger cash until seeded.
- **No accounting rule changes.**

## 2026-06-24 — FD-TAX-1: Fixed Deposit interest and tax withheld report

### Added
- **`GET /api/v1/reports/fixed-deposit-interest`** — read-only report of FD gross interest, tax withheld, and net interest.
- Sources: non-reversed `FixedDepositInterestPayment`, settlement final interest (non-renewal), renewal interest (`FixedDepositRenewalGroup`); zero-interest rows excluded; cancelled FD rows excluded; renewal settlements not double-counted.
- Query: `portfolio_scope` / `portfolio_id`, `start_date`, `end_date`, `display_currency`, `group_by` (`year`, `portfolio`, `bank`, `fd`, `source`, `none`).
- Frontend: **Interest & Tax report** section on Fixed Deposits page (summary KPIs, filters, table, grouped totals).

### Notes
- Reporting only — no accounting, ledger, or performance changes.
- Not tax advice. CSV/export deferred to FD-TAX-2.

---

## 2026-06-24 — FD-ACC-10A-FX-TERMINAL-FIX: All Portfolio value-history terminal alignment

### Problem
- After the prior all-scope aggregation fix, **All Portfolios INR** value history could still show a sudden drop while **EUR** looked fine.
- Latest `metric=value` point did not match summary `current_value` (e.g. ~7.1M vs ~16.8M INR on dev DB).
- Root cause: bulk FX map loader queried only the direct pair direction (`EUR→INR`) and missed inverse-only rows (`INR→EUR`), so EUR portfolios were excluded from INR performance history after the last direct rate date. Secondary gap: daily timeseries holdings vs summary terminal valuation differed slightly.

### Fixed
- `fx/lookup.py` — `load_fx_rate_maps` loads both directions of each requested pair (matches `get_fx_rate_on_date` inverse semantics).
- `portfolios/performance_service.py` — `_align_terminal_value_with_summary()` sets the terminal value point from summary KPI when FX is available/filled (same scope, currency, date).

### Tests
- `backend/tests/test_all_scope_fx_terminal_alignment.py` (new)
- `backend/tests/test_fx_sync.py` — inverse-only bulk map regression

### Notes
- Cancelled FD was not the root cause of this mismatch.
- Historical all-scope dates may still be partial/null when FX is unavailable; terminal date aligns with summary when conversion succeeds.

---

## 2026-06-24 — All Portfolios value chart: cancelled-FD / cash-only drop fix

### Problem
- After FD-ACC-10A-REPAIR, **All Portfolios** value history could drop to a single portfolio’s broker cash (e.g. 1,109,389 INR) when another child portfolio had `portfolio_value: null` (FX unavailable).
- Root cause: all-scope aggregation poisoned the sum when any child was `null`; `merge_cash_into_value_timeseries` then substituted broker cash as the total.

### Fixed
- `portfolios/summary_service.py` — `_aggregate_timeseries_lists` sums known child values; one child’s `null` no longer nulls the entire all-scope row.
- `cash/services.py` — `merge_cash_into_value_timeseries` no longer replaces unknown investment value with cash-only totals.
- `debt/portfolio_value.py` — `merge_fd_bank_into_value_timeseries` forward-fills investment value on FD/bank union dates instead of starting from zero.

### Tests
- `backend/tests/test_cancelled_fd_all_scope_value_history.py` — cancelled repaired FD excluded; FX-gap child does not collapse to cash-only; active FD still included.

---

## 2026-06-24 — FD-ACC-10A-REPAIR: one-time repair for pre-10A deactivated FDs

### Added
- **`python manage.py repair_deactivated_fd_openings`** — dry-run by default; `--apply` creates `FD_OPENING_REVERSAL` and sets `status=CANCELLED` for eligible inactive FDs deactivated before Cancel FD workflow.
- Filters: `--fd-id`, `--user-id`, `--reason`.
- Unsafe cases (interest, settlement, renewal, already cancelled) skipped with report.

### Notes
- Do **not** manually add a deposit to fix this — use the repair command.
- Public Cancel FD API unchanged.

---

## 2026-06-24 — FD-ACC-10B: General reversal / correction framework

### Added
- **`POST /api/v1/cash-movements/{id}/reverse`** — reverses eligible manual movements (`MANUAL_DEPOSIT`, `MANUAL_WITHDRAWAL`, `ADJUSTMENT`, `OPENING_BALANCE`) via `REVERSAL` SYSTEM movement; original retained and linked.
- **`POST /api/v1/fixed-deposit-interest-payments/{id}/reverse`** — reverses interest payment via `FD_INTEREST_REVERSAL` DEBIT; marks payment `is_reversed`.
- **Classifier** — reversal rows offset original external-flow classification; income reversals stay income (not external withdrawal); internal reversals stay internal.
- **UI** — Reverse action on eligible cash movements; Reverse interest on active FD payments; status labels (Reversed / Reversal).
- **Audit fields** — `CashMovement.reversal_reason`; `FixedDepositInterestPayment.is_reversed`, `reversed_at`.

### Migration
- `debt.0007_reversal_framework` — `REVERSAL`, `FD_INTEREST_REVERSAL` types; reversal/interest-reversal fields.

### Tests
- `test_cash_movement_reversals_api.py`, `test_fixed_deposit_interest_reversals_api.py` (new); classifier and cancellation regression tests updated.

### Deferred (FD-ACC-10C)
- Settlement reversal, renewal reversal, cancel-FD reversal.

---

## 2026-06-24 — FD-ACC-10A: FD cancel / deactivate accounting fix

### Problem
- `DELETE /fixed-deposits/{id}` soft-deactivated ledger-backed FDs without reversing `FD_OPENING` bank debit.
- Bank cash stayed reduced; portfolio value dropped FD principal but cash was not restored.

### Fixed
- **`POST /fixed-deposits/{id}/cancel`** — reverses unreversed `FD_OPENING` via `FD_OPENING_REVERSAL` CREDIT; sets `status=CANCELLED`, `is_active=false`; row retained (not deleted).
- **`DELETE /fixed-deposits/{id}`** — **409** when unreversed `FD_OPENING` exists; legacy FDs without opening movement still deactivate.
- **Classifier** — `FD_OPENING_REVERSAL` treated as internal (not external flow).
- **UI** — ledger-backed FDs show **Cancel FD** with explainer; legacy FDs show **Deactivate**.
- **Docs** — lifecycle table distinguishes Cancel vs Deactivate vs Settle vs Renew; historical PV limitation documented (FD-ACC-10B deferred).

### Migration
- `debt.0006_fd_cancellation` — `CANCELLED` status; `FD_OPENING_REVERSAL` movement type.

### Tests
- `test_fixed_deposit_cancellation_accounting.py` (new); updates to summary/API/classifier tests.

### Deferred
- Full correction/reversal framework → **FD-ACC-10B**.

---

## 2026-06-23 — P11: Final frontend redesign audit

### Audit
- Verified all 11 routed pages redesigned (P4–P10): Dashboard, Transactions, Cash, Assets, Asset Detail, Fixed Deposits, Compare, Settings, Login, Register, Forgot Password.
- Verified single top nav, no permanent left sidebar, auth shell isolation, API/CSRF/session preservation, and no new frontend finance calculations.
- Aligned `docs/page-layouts.md` and `docs/frontend-design.md` with implemented shell, primitives, and phase status.

### Changed (minor)
- `Settings.jsx` — display currency hint label: “Header selector” (was “Sidebar selector”).

### Tests
- No test weakening; `make test-frontend` 534/534 at audit time.

### Notes
- Executive Portfolio OS frontend redesign **complete**. Deferred items documented in `page-layouts.md` §17.

---

## 2026-06-23 — P10: Auth pages and global polish

### Changed
- **Auth pages** — Executive Portfolio OS `AuthShell`: KPulla6 brand mark, elevated auth panel, token-based form fields, primary submit buttons, alert/status roles for errors and success.
- **Global responsive** — sticky section-nav horizontal scroll on small screens; header nav scrollbar styling; KPI grid gap tightening on mobile.
- **Global dark-mode** — refined card/chart/table shell borders in dark theme; shared `focus-visible` on links and section nav.

### Tests
- `Login.test.jsx` — KPulla6 brand identity on login shell.
- `Register.test.jsx` — registration form fields and actions.
- `ForgotPassword.test.jsx` — KPulla6 brand on reset page.
- `AuthShell.test.jsx` — brand identity and panel title.

### Notes
- No route, API, backend, database, auth/session, or finance-calculation changes.
- Business pages unchanged structurally (CSS polish only).

---

## 2026-06-23 — P9: Settings page redesign

### Changed
- **Settings** — Executive Portfolio OS workspace: `PageHeader` with subtitle, sticky Display/Portfolios/Bank Accounts/Data Sync section nav, full-width `AppCard` sections replacing `SectionCard`, responsive display/tax form grid.
- **Settings.css** — centered column layout, section nav, form grid; child component table styles preserved.

### Tests
- `Settings.test.jsx` — page header, section nav, main section headings.

### Notes
- No route, API, backend, database, auth/session, or finance-calculation changes.
- Portfolio, bank account, and cash movement child components unchanged in behavior.
- P4R left-heavy layout deferred item resolved.

---

## 2026-06-23 — P8: Compare page redesign

### Changed
- **Compare** — Executive Portfolio OS analytics layout: `AppCard` setup panel with asset pickers, selected-subject chips, and `ChartControls`; sticky section nav; `KpiCard` summary strip from backend metrics; `ChartFrame` + `ChartLegend` wrapping `CompareNormalizedChart`; `AppCard` metric comparison section.
- **compareDisplay** — Display-only helpers: `compareOptionLabel`, `compareBenchmarkLabel`, `compareChartLegendItems`, `compareSubjectSummaryKpis`.
- **CompareNormalizedChart** — Optional `hideLegend` prop for external `ChartLegend`.

### Tests
- `Compare.test.jsx` — setup panel, section nav, subject chips, chart frame, KPI summary.
- `compareDisplay.test.js` — label resolution, legend items, KPI extraction.

### Notes
- No route, API, backend, database, auth/session, or finance-calculation changes.
- Dashboard, Transactions, Cash, Assets, Fixed Deposits, Settings, and auth pages unchanged.

---

## 2026-06-23 — P7: Fixed Deposits redesign

### Changed
- **Fixed Deposits** — Executive Portfolio OS layout: `KpiCard` overview counts (backend status only), sticky Overview/Deposits section nav, `DataTableShell` + `AppTable` holdings table with `StatusBadge` lifecycle labels, right-aligned currency/rate columns, readable maturity dates and payout labels.
- **fdDisplay** — Display-only helpers: `fdStatusBadgeProps`, `fdPayoutLabel`, `fdStatusCounts`.

### Tests
- `FixedDeposits.test.jsx` — page header, KPI overview, section nav, status badge, payout label.
- `fdDisplay.test.js` — status badge mapping, payout labels, status counts.

### Notes
- No route, API, backend, database, auth/session, or finance-calculation changes.
- Dashboard, Transactions, Cash, Assets, Compare, Settings, and auth pages unchanged.

---

## 2026-06-23 — P6: Assets and Asset Detail redesign

### Changed
- **Assets** — Holdings hub layout: `KpiCard` overview counts, sticky Holdings/Allocation section nav, `DataTableShell` + `AppTable` holdings table with `AssetClassPill` and sortable columns, cash balances table, `ChartCard` allocation donut, `AppCard` previous holdings.
- **Asset Detail** — Tear-sheet layout: `AssetClassPill` header eyebrow, `KpiCard` hero strip, sticky Overview/Metrics/Details/Transactions nav, `AppCard` detail grid, `DataTableShell` transaction history.
- **transactionDisplay** — `holdingAssetClassVariant()` display-only helper for asset class pills.

### Tests
- `Assets.test.jsx` — page header, section nav, asset class pills, Holdings section heading.
- `AssetDetail.test.jsx` — tear-sheet header, section nav, transaction history section.
- `transactionDisplay.test.js` — asset class variant mapping.

### Notes
- No route, API, backend, database, auth/session, or finance-calculation changes.
- Dashboard, Transactions, Cash, and other pages unchanged.

---

## 2026-06-23 — P5: Transactions and Cash redesign

### Changed
- **Transactions** — Premium activity ledger layout: `AppCard` filter section, `DataTableShell` + `AppTable` for the transaction table, right-aligned numeric columns, preserved type/NAV badges, filters, pagination, CSV import/cash preview, bulk assign, and CRUD flows.
- **Cash** — Cash ledger/overview layout: header primary actions, `KpiCard` balance overview from backend totals, `DataTableShell` balances table, `AppCard` ledger section with `StatusBadge` entry types and `AppTable` ledger rows.
- **TransactionFilterBar** — `embedded` mode for use inside `AppCard` without duplicate chrome.
- **cashDisplay** — `cashEntryBadgeStatus()` display-only helper for ledger type badges.

### Tests
- `Transactions.test.jsx` — page header and Activity ledger section coverage.
- `Cash.test.jsx` — updated for KpiCard overview and premium section structure.

### Notes
- No route, API, backend, database, auth/session, or finance-calculation changes.
- Dashboard, Assets, Settings, and other pages unchanged.

---

## 2026-06-22 — P4R: Dashboard anchor scroll offset and shell review

### Changed
- **Dashboard** — Section anchor targets use `--dashboard-anchor-offset` (`scroll-margin-top`) to clear sticky header and sticky section nav; Metric Sheet anchor moved to `MetricSheetSection` so its heading is the scroll target.
- **Layout** — Shell CSS variables `--shell-sticky-offset` and `--dashboard-anchor-offset` for consistent anchor behavior.

### Notes
- Settings page left-heavy layout deferred to Settings redesign (P9); no Settings page redesign in P4R.
- No route, API, backend, database, or auth/session behavior changes.

---

## 2026-06-22 — P4.4: Navigation architecture unified

### Changed
- **Layout** — Removed permanent left context sidebar (`CONTEXT_NAV`); single global top navigation for all routes.
- **Layout** — Main content centered globally with max-width ~1520px; cached-data note moved to compact header line.
- **Dashboard** — Section nav is in-page anchors only (Overview, Performance, Allocation, Health, Metric Sheet); no cross-route duplicate labels.

### Notes
- No route, API, backend, database, or auth/session behavior changes.
- Future Settings/Assets section navigation can be added during those page redesign phases.

---

## 2026-06-21 — Docs: Frontend redesign PRD

### Added
- `docs/frontend-redesign-references.md` — Product Requirement Document for the future **KPulla6 Executive Portfolio OS**, based on Ghostfolio UI benchmarking, chart benchmarking, and Direction 5 exploration.

### Changed
- `docs/dashboard-redesign-directions.md` — added a short note that Direction 5 is the preferred reference direction.

### Notes
- Documentation only; no runtime behavior changes.
- No frontend code, backend code, API client code, tests, migrations, database data, or KPulla5 files changed.

---

## 2026-06-19 — Docs: Frontend redesign readiness governance

### Updated
- `docs/page-layouts.md` — expanded app shell, auth pages, Compare, Cash, Fixed Deposits, Transactions, and frontend API preservation contracts for future redesign work.
- `docs/frontend-design.md` — resolved Dashboard chart documentation conflict; current Invested vs Current chart remains preserved unless a future `page-layouts.md` proposal is approved.
- `.cursor/rules/200-frontend-design.mdc` — added redesign preservation, auth/session, and optional `DataTable` guidance.

### Notes
- Documentation/rules only; no runtime behavior changes.
- No app code, backend code, tests, API client code, migrations, or database data changed.

---

## 2026-06-14 — FD-ACC-9: FD accounting stabilization and audit

### Added
- `backend/tests/test_fixed_deposit_end_to_end_accounting.py` — five E2E scenario audits (full lifecycle, renewal, excluded bank cash, unseeded balance, portfolio scope)

### Verified (no product feature changes)
- End-to-end FD accounting: opening debit, interest/TDS, mark matured, settlement, renewal
- Bank cash ledger vs manual/reference balance; as-of-date validation
- Portfolio summary, holdings, allocation, `metric=value`, XIRR, TWROR, Metric Sheet alignment
- API user/portfolio scoping; immutable ledger rows; dashboard banner copy
- Frontend: Bank Accounts, Fixed Deposits, Dashboard, Assets smoke/regression tests

### Documentation
- `current-state.md`, `fixed-deposits.md`, `fixed-deposits-accounting.md`, `database.md`, `decisions.md` — removed outdated “design only” / “not implemented” FD accounting statements
- Graphify refreshed via `make graphify`

### Deferred (unchanged)
- Reversals/corrections, transfer workflows, tax reporting, standalone FD IRR, accrued interest valuation, automatic bank cash inclusion, portfolio-specific bank sub-balances, via-bank renewal path

---

### Added
- `backend/debt/cash_ledger_flows.py` — classifies bank `CashMovement` rows for return metrics
- XIRR terminal includes FD principal + opt-in included bank cash ledger balance
- TWROR/cumulative return daily PV extended via FD-ACC-8B merge; bank external flows merged
- Backend tests: `test_fd_cash_flow_classification.py` (9 cases)

### Changed
- `portfolios/xirr_service.py` — wealth-pool terminal + bank XIRR flows (FD-ACC-8C)
- `portfolios/external_flows_service.py` — bank TWROR external flows when user scoped
- `portfolios/performance_service.py` — return timeseries includes FD/bank; flow maps extended
- `analytics/services.py` + views — pass `user` for Metric Sheet alignment
- Dashboard banner updated: return metrics now include FD/bank cash

### Cash-flow classification (included bank accounts)
- **Internal:** `FD_OPENING`, settlement principal, renewals, transfers
- **Income/return:** `FD_INTEREST`, settlement interest (PV increase, not external flow)
- **External contribution:** `MANUAL_DEPOSIT`, `OPENING_BALANCE` seed, `ADJUSTMENT` CREDIT
- **External withdrawal:** `MANUAL_WITHDRAWAL`, `ADJUSTMENT` DEBIT

### Unchanged / deferred
- Accrued interest valuation, standalone FD IRR, transfer/reversal workflows, tax reporting
- Bank excluded from portfolio value: FD open/settle remain step-based PV changes only

---

## 2026-06-14 — FD-ACC-8B: FD principal + included bank cash in value history

### Added
- `build_fd_value_timeseries`, `build_bank_cash_value_timeseries`, `merge_fd_bank_into_value_timeseries` in `debt/portfolio_value.py`
- `metric=value` performance series and summary timeseries (when requested) include FD principal + opt-in ledger bank cash
- Backend tests: `test_fd_performance_timeseries_api.py` (17 cases)

### Changed
- `portfolios/performance_service.py` — merge FD/bank into value metric only; pass `user` from performance view
- `portfolios/summary_service.py` — FD/bank merge on single-portfolio and all-scope timeseries
- Dashboard value-chart info banner: value chart includes FD/bank cash; return metrics note for FD-ACC-8C
- `test_fixed_deposit_summary_api.py` — performance value aligns with summary for FD principal

### Unchanged
- XIRR, TWROR, cumulative return formulas, analytics Metric Sheet flows, external-flow classification (deferred **FD-ACC-8C**)
- No accrued-interest FD valuation; no standalone FD IRR

### Date rules (value series)
- FD principal: inclusive from `investment_date`; exclusive from `settlement_date` when settled
- Bank cash: ledger balance as-of each date; FD-ACC-7 scope attribution

---

## 2026-06-14 — FD-ACC-8A: FD / bank cash performance design review

### Added
- **FD-ACC-8 performance/timeseries design** section in `fixed-deposits-accounting.md` — answers contribution vs internal transfer, settlement, interest, accrued interest, API scope, options A/B/C, risks, 8B test plan
- Phase split: **FD-ACC-8B** (value history) · **FD-ACC-8C** (XIRR/TWROR cashflow classification)

### Changed
- `architecture.md`, `decisions.md`, `current-state.md`, `fixed-deposits.md` — cross-links and status updates

### Unchanged
- **No runtime code** — performance API, XIRR, TWROR, summary behavior identical to FD-ACC-7

### Recommendation
- **Option B** for 8B: align `metric=value` with summary (FD principal + included bank cash) before touching external-flow maps

---

## 2026-06-14 — FD-ACC-7: Optional bank cash in portfolio value

### Added
- Opt-in `include_in_portfolio_value` wiring: ledger-derived bank balance in summary `current_value`, holdings, and **Cash / Bank Cash** allocation bucket
- Portfolio scope rules: included accounts once in `all`; single portfolio only when FD/movement associations resolve to that portfolio alone
- Settings → Bank accounts: include toggle with ledger-seed warning
- Backend tests in `test_fixed_deposit_summary_api.py` (FD create/settle/interest stability, scope, FX)
- Frontend tests: `BankAccountManagement`, `Assets`, `Dashboard`

### Changed
- `debt/portfolio_value.py` — bank cash aggregation, attribution, allocation bucket
- Summary/holdings services merge included bank cash when `include_in_portfolio_value=true` and ledger exists

### Unchanged
- FD accounting movements, stock/MF valuation, FD performance/XIRR (FD-ACC-8), transfer/reversal workflows
- Manual/reference `current_balance` excluded until seeded into ledger

### Documentation
- `fixed-deposits-accounting.md`, `fixed-deposits.md`, `database.md`, `api-design.md`, `current-state.md`, `decisions.md`, `frontend-design.md`, `page-layouts.md`

---

## 2026-06-14 — FD-ACC-6: Fixed Deposit renewal workflow

### Added
- `FixedDepositRenewalGroup` model — renewal audit trail (old/new FD, settlement, payout breakdown)
- API: `POST /fixed-deposits/{id}/renew` — direct rollover + partial cash payout
- Renewed FD created without `FD_OPENING` debit; normal FD create unchanged
- Fixed Deposits UI: Renew modal for `ACTIVE`/`MATURED`; `has_renewal` on FD list
- Backend tests: `test_fixed_deposit_renewals_api.py` (17 cases)
- Frontend tests: renewal actions, modal, payload, validation in `FixedDeposits.test.jsx`; `renewFixedDeposit` in `api.test.js`

### Changed
- Portfolio Debt allocation swaps old settled principal for new renewed principal (no double count)

### Unchanged
- Bank cash in portfolio value (FD-ACC-7), FD performance/XIRR (FD-ACC-8), transfer/reversal workflows

### Documentation
- `fixed-deposits.md`, `fixed-deposits-accounting.md`, `database.md`, `api-design.md`, `current-state.md`, `decisions.md`, `frontend-design.md`

---

## 2026-06-14 — FD-ACC-5: Fixed Deposit maturity / closure settlement

### Added
- `MATURED_SETTLED` FD status; `FixedDepositSettlement` model with principal/interest ledger credits
- Cash movement types: `FD_MATURITY_PRINCIPAL`, `FD_MATURITY_INTEREST`, `FD_CLOSURE_PRINCIPAL`, `FD_CLOSURE_INTEREST`
- APIs: `POST /fixed-deposits/{id}/mark-matured`, `POST /fixed-deposits/{id}/settle`, `GET /fixed-deposits/{id}/settlements`, `GET /fixed-deposit-settlements/{id}`; **405** on update/delete
- Fixed Deposits UI: Mark matured, Settle/Close modal, settlement movement labels
- Backend tests: `test_fixed_deposit_settlements_api.py`

### Changed
- Portfolio summary excludes `MATURED_SETTLED` and `CLOSED` FD principal; bank proceeds still excluded from portfolio value

### Unchanged
- Renewal, bank cash in portfolio value, FD performance/XIRR, transfer/reversal workflows

### Documentation
- `fixed-deposits.md`, `fixed-deposits-accounting.md`, `database.md`, `api-design.md`, `current-state.md`, `decisions.md`, `frontend-design.md`, `page-layouts.md`

---

## 2026-06-14 — FD-ACC-4: Fixed Deposit interest payments

### Added
- `FixedDepositInterestPayment` model — gross interest, tax withheld, net interest, linked `CashMovement`
- `CashMovementType.FD_INTEREST` — SYSTEM CREDIT for net interest received into linked bank account
- APIs: `GET/POST /fixed-deposits/{id}/interest-payments`, `GET /fixed-deposit-interest-payments/{payment_id}`; **405** on PUT/PATCH/DELETE
- COMPOUNDED FD soft `warning` on POST (does not block)
- Fixed Deposits page: Record interest modal, expandable interest payments list
- `CashMovementManagement` labels `FD_INTEREST` as “FD interest”
- Backend tests: `test_fixed_deposit_interest_payments_api.py`

### Unchanged
- FD portfolio value remains **principal-only**; interest does not increase summary `current_value`
- Bank cash still excluded from portfolio value
- Maturity/closure/renewal still deferred

### Documentation
- `fixed-deposits.md`, `fixed-deposits-accounting.md`, `database.md`, `api-design.md`, `current-state.md`, `decisions.md`, `frontend-design.md`

---

## 2026-06-14 — FD-ACC-3.1: FD opening balance as-of-date UX

### Changed
- Fixed Deposits create modal explains that bank balance is validated **as of the FD investment date**
- Backdated FD guidance when ledger exists and investment date is set
- Insufficient-balance errors label API `available` as as-of investment date and include backdated FD hint
- Backend FD create insufficient-balance response includes backdated hint when ledger exists but balance is short

### Documentation
- `fixed-deposits.md`, `fixed-deposits-accounting.md`, `current-state.md` — seed/movement dates vs backdated FD investment dates

---

## 2026-06-14 — FD-ACC-3 fix: unseeded opening balance UI mismatch

### Fixed
- Fixed Deposits create modal now shows **ledger balance available for FD** (0 when no cash movements), not misleading manual `current_balance`
- Warning when `opening_balance > 0` but not seeded; Create disabled until ledger balance covers principal
- FD create insufficient-balance API response includes `hint` when opening balance is not seeded

---

## 2026-06-14 — FD-ACC-3: Mandatory FD opening bank cash outflow

### Added
- `CashMovementType.FD_OPENING` — system DEBIT on new fixed deposit create
- `create_fd_opening_cash_movement` service; atomic FD + opening movement in `create_fixed_deposit`
- FD API fields: `has_opening_cash_movement`, `opening_cash_movement_id`
- Immutable FD fields after opening movement: `principal_amount`, `bank_account_id`, `currency`, `investment_date`, `portfolio_id`
- Backend tests in `test_fixed_deposits_api.py`; `tests/debt_test_helpers.py` (`fund_bank_account`)
- Frontend: FD create modal debit explainer, bank balance display, immutable field disable on edit

### Changed
- New FD creation requires sufficient linked bank account balance; returns structured 400 on shortfall
- Existing legacy FDs without opening movement remain valid and editable

### Deferred
- FD interest payments (FD-ACC-4), maturity/closure proceeds (FD-ACC-5), renewal, bank cash in portfolio value, backfill wizard

---

## 2026-06-14 — FD-ACC-2: Manual cash movement UI

### Added
- `CashMovementManagement.jsx` — per-bank-account movement history and create modal (Settings → Bank accounts)
- Manual movement types in UI: `MANUAL_DEPOSIT`, `MANUAL_WITHDRAWAL`, `ADJUSTMENT`
- Frontend API client tests for `fetchCashMovements` / `createCashMovement`
- Component tests: `CashMovementManagement.test.jsx`; extended `BankAccountManagement.test.jsx`

### Changed
- Settings → Bank accounts: **View movements** expands ledger panel; seed opening balance refreshes movement list when expanded
- Docs: `fixed-deposits-accounting.md`, `frontend-design.md`, `page-layouts.md`, `current-state.md`

### Notes
- Ledger rows are immutable in UI (no edit/delete)
- Bank cash remains excluded from portfolio value
- FD interest, FD opening movements, maturity/closure, renewal, transfer/reversal workflows remain deferred

---

## 2026-06-14 — FD-ACC-1: Bank CashMovement ledger foundation

### Added
- `CashMovement` model + migration `debt/migrations/0002_cash_movement.py`
- `finance/bank_cash.py`, `debt/bank_ledger_services.py`
- APIs: `GET/POST /api/v1/cash-movements`, `GET /api/v1/cash-movements/{id}`, `POST /api/v1/bank-accounts/{id}/seed-opening-balance`
- Bank account API fields: `has_ledger_entries`, `opening_balance_seeded`, `balance_source`
- Settings UI: ledger-derived balance display, seed opening balance action
- Tests: `test_cash_movements_api.py`, `test_bank_ledger_services.py`, `test_finance_bank_cash.py`, `BankAccountManagement.test.jsx`

### Changed
- `PUT /bank-accounts/{id}` rejects manual `current_balance` when ledger exists

### Deferred
- FD interest/open/mature/renewal, bank cash in portfolio value, cash movement list UI (FD-ACC-2+)

---

## 2026-06-14 — FD-ACC-0.1: FD Accounting approved product decisions (design only)

### Updated
- `docs/fixed-deposits-accounting.md` — resolved open questions: status lifecycle (`MATURED` → settle → `MATURED_SETTLED`), direct rollover partial payout, negative balance rule, opening balance opt-in, `current_balance` PUT rejection, `COMPOUNDED` warning, `include_in_portfolio_value` multi-portfolio restrictions
- `docs/fixed-deposits.md`, `docs/database.md`, `docs/api-design.md`, `docs/current-state.md`, `docs/architecture.md`, `docs/decisions.md`

### Runtime
- **No code, migrations, API, UI, or test changes** — documentation only

---

## 2026-06-14 — FD-ACC-0: Fixed Deposit Accounting Phase 1 (design only)

### Added
- `docs/fixed-deposits-accounting.md` — bank cash ledger, interest payments, maturity/closure/renewal workflows, API proposal, phased implementation plan (FD-ACC-1..7)

### Updated
- `docs/fixed-deposits.md` — link to accounting design; clarify MVP vs future accounting
- `docs/database.md` — planned FD accounting tables (design only)
- `docs/api-design.md` — planned FD accounting endpoints (not implemented)
- `docs/current-state.md` — FD-ACC-0 status
- `docs/architecture.md` — debt / bank ledger module note
- `docs/decisions.md` — FD-ACC-0 architecture decisions

### Runtime
- **No code, migrations, API, UI, or test changes** — documentation only

---

## 2026-06-14 — FD: Fixed Deposits / Debt investments MVP

### Added
- `debt` Django app — `BankAccount`, `FixedDeposit` models and migration `0001_initial`
- APIs: `GET/POST/PUT/DELETE /api/v1/bank-accounts`, `GET/POST/PUT/DELETE /api/v1/fixed-deposits`
- Pure helper `finance/fixed_deposits.py` — principal-only value + optional maturity estimate
- Portfolio summary/holdings integration (principal-only; FD unrealized P/L = 0)
- Summary `allocation_buckets` (Equity / Debt / Other) for dashboard pie chart
- Settings bank account management; `/fixed-deposits` page and sidebar nav
- `docs/fixed-deposits.md`

### Updated
- `docs/database.md`, `docs/api-design.md`, `docs/current-state.md`, `docs/frontend-design.md`, `docs/page-layouts.md`

### Tests
- Backend: `test_bank_accounts_api.py`, `test_fixed_deposits_api.py`, `test_finance_fixed_deposits.py`, `test_fixed_deposit_summary_api.py`
- Frontend: `FixedDeposits.test.jsx`, `Dashboard.test.jsx` (allocation chart), `api.test.js`

### Deferred
- Interest payments, cash movements, maturity/closure accounting, renewal accounting
- Bank account cash balance in portfolio value; accrued interest in portfolio value

---

## 2026-06-08 — CASH-SELL-1B: Actual SELL proceeds + TAX_WITHHELD ledger row

### Added
- Transaction fields `actual_cash_received` (optional, SELL only) and `settlement_note`
- Cash ledger entry type `TAX_WITHHELD` — negative amount linked to SELL when actual broker cash is below calculated proceeds
- Accounting-style SELL settlement: `SELL_SETTLEMENT` = calculated proceeds; `TAX_WITHHELD` = −(calculated − actual); net cash = actual received
- Transaction modal SELL fields: calculated proceeds preview, actual cash received, withheld preview, settlement note
- Cash ledger displays `TAX_WITHHELD` rows (protected; type label “Tax withheld”)

### Updated
- `docs/product-rules.md`, `docs/cash-ledger.md`, `docs/api-contracts.md`, `docs/api-design.md`, `docs/frontend-design.md`, `docs/page-layouts.md`, `docs/current-state.md`
- `backend/transactions/cash_settlement.py`, serializers, `cash/ledger_details.py`, `portfolios/cash_ledger_flows.py`
- `frontend/src/components/TransactionModal.jsx`, `frontend/src/utils/cashDisplay.js`

### Tests
- `backend/tests/test_cash_sell_tax_withheld.py`, updates to cash-aware / performance / XIRR tests
- Frontend: `TransactionModal.test.jsx`, `Cash.test.jsx`

---

## 2026-06-07 — UX: Cash page full-width layout + ledger details (CASH-UI-1)

### Fixed
- Cash Balances and Cash Ledger `SectionCard` sections now span full content width (override global 480px `SectionCard` max-width on `/cash` only)

### Added
- Backend `details` field on `GET /cash/ledger` items — human-readable context for deposits, settlements, transfers, and system rows (`cash/ledger_details.py`)
- Cash ledger **Details** column (replaces separate Source/Note columns); React displays API value only

### Updated
- `docs/page-layouts.md`, `docs/api-contracts.md`, `docs/cash-ledger.md`, `docs/current-state.md`
- `backend/tests/test_cash_api.py`, `frontend/src/pages/Cash.test.jsx`

### Tests
- Backend: `pytest tests/test_cash_api.py` — ledger details cases
- Frontend: `npm test -- --run src/pages/Cash.test.jsx` — full-width + details column

---

## 2026-06-07 — FIX: Historical cash settlement sync (CASH-HIST-1)

### Root cause
- Enabling `cash_aware_enabled` on a legacy portfolio does not backfill `BUY_SETTLEMENT` / `SELL_SETTLEMENT` for pre-existing transactions.
- Observed on portfolio **Scalablefolio** (id=2): 37 missing settlements; cash balance reflected deposits only; Value History dipped on SELL dates.

### Added
- `transactions/cash_settlement_sync.py` — plan, negative-cash validation, atomic idempotent apply
- `manage.py sync_cash_settlements` — `--portfolio-id` (required), dry-run default, `--apply`, `--allow-legacy`, `--json`
- `backend/tests/test_cash_settlement_sync_command.py` (12 cases)
- Assets Overview **Cash balances** section (`Assets.jsx`) — native + display values; cash excluded from holdings table clicks

### Updated
- `docs/cash-ledger.md`, `docs/product-rules.md`, `docs/workflows.md`, `docs/mvp-release-checklist.md`, `docs/current-state.md`
- `backend/tests/conftest.py` — shared `cash_aware_portfolio` fixture
- `frontend/src/pages/Assets.test.jsx` — cash visibility tests

### Tests
- Backend: `pytest tests/test_cash_settlement_sync_command.py tests/test_cash_aware_transactions_api.py tests/test_cash_api.py tests/test_portfolio_performance_api.py tests/test_diagnostics_integrity.py` — **181 passed**
- Frontend: `npm test -- --run src/pages/Assets.test.jsx src/pages/Cash.test.jsx src/api.test.js` — **85 passed**; `npm run build` — OK

---

## 2026-06-07 — DOCS: Developer documentation index (STAB-7)

### Added
- `docs/README.md` — main documentation landing page (product overview, architecture, rules, API, cash, Metric Sheet, workflow, testing, diagnostics, performance, release readiness, deferred roadmap)

### Updated
- `AGENTS.md`, `docs/current-state.md`, `docs/workflows.md`, `.cursor/rules/project-core.mdc` — links to `docs/README.md`
- `docs/current-state.md` — STAB-7 maintenance row

### Notes
- Documentation only — no production code changes
- No backend/frontend tests run — documentation-only change

---

## 2026-06-06 — RELEASE: MVP sign-off (MVP-RELEASE-1)

### Status
- **MVP release-ready with accepted limitations** — not production-deployed
- Manual golden-flow browser QA **complete** (user sign-off)
- Automated STAB-6 gates previously passed; no re-run required for this docs-only sign-off

### Sign-off
- **Date:** 2026-06-06
- **Branch:** `main` (stabilization commit pending)
- **Tester:** Manual QA completed per [mvp-release-checklist.md](./mvp-release-checklist.md) § C

### Accepted limitations
- Transfer fees deferred (Cash-8C)
- Same-portfolio FX conversion deferred
- Dashboard performance optimization deferred (STAB-5B baseline acceptable)
- Background scheduler / Celery deferred
- Full browser E2E suite deferred

### Updated
- `docs/current-state.md` — MVP release-ready status, commit-prep summary
- `docs/mvp-release-checklist.md` — checklist completed, § E sign-off

### Notes
- Documentation only — no production code changes in MVP-RELEASE-1
- Next: commit STAB-1 through MVP-RELEASE-1 working tree; optional tag `mvp-2026-06-06`

---

## 2026-06-06 — QA: MVP release checklist execution (STAB-6)

### Executed (automated)
- `makemigrations --check --dry-run` — no pending model changes
- `make db-safety-check` — Postgres healthy (67 transactions, 5 portfolios)
- `make test-fast` — 127 passed
- `make test-critical` — 302 backend + 239 frontend passed
- `make test-all` — 840 backend + 384 frontend + `npm run build` passed
- Read-only diagnostics (user `santhoshkgvasudevan`, all scope) — all exit 0
- `profile_dashboard_read_paths.py` — no major regression vs STAB-5B baseline
- `make graphify` — `graphify-out/GRAPH_REPORT.md` updated

### Pending
- ~~Manual golden-flow browser QA~~ — **Complete** (MVP-RELEASE-1)
- Git commit of STAB-1–MVP-RELEASE-1 working tree before release tag

### Updated
- `docs/current-state.md` — STAB-6 release QA table and verdict

### Notes
- No production code changes in STAB-6
- Verdict: **Ready with accepted limitations** (manual QA + commit pending)

---

## 2026-06-06 — DOCS: Dashboard performance decision and optimization backlog (STAB-5B)

### Added
- Real Postgres dev baseline in `docs/performance/dashboard-read-baseline.md` (user `santhoshkgvasudevan`, portfolios 1–4, EUR)
- STAB-5B decision: MVP performance acceptable; optimization deferred
- Ranked optimization backlog P1–P6 and **do not optimize yet** guardrails in `docs/performance/dashboard-read-paths.md`

### Updated
- `docs/performance/dashboard-read-paths.md` — decision record, Postgres observations, test verification matrix
- `docs/current-state.md` — STAB-5B complete; implementation deferred
- `docs/mvp-release-checklist.md` — optional Dashboard profiler step before release

### Notes
- Documentation only — no production code, formula, or API changes
- Profiler username is Django `username`, not email

---

## 2026-06-06 — DOCS/TOOLS: Dashboard read-path baseline (STAB-5A)

### Added
- `backend/diagnostics/dashboard_read_profile.py` — structured Dashboard endpoint profiling (timing, SQL count, notes)
- `docs/performance/dashboard-read-paths.md` — bottleneck/design report and STAB-5B options
- `docs/performance/dashboard-read-baseline.md` — reference snapshot table (SQLite synthetic portfolio)

### Updated
- `backend/scripts/profile_dashboard_read_paths.py` — argparse (`--username`, `--portfolio-id`, `--display-currency`, `--json-out`, `--verbose`); measures summary, performance, Metric Sheet, holdings paths
- `docs/workflows.md` — Performance profiling section
- `docs/current-state.md` — STAB-5A complete; STAB-5B planned

### Notes
- Measurement/design only — no production behavior, formula, or API changes
- Re-profile on Postgres dev data before STAB-5B optimizations; `backend/tmp/*.json` is local output only

---

## 2026-06-06 — DOCS/TOOLS: Read-only diagnostics scripts (STAB-4)

### Added
- `backend/diagnostics/` — reusable read-only integrity check helpers
- `backend/scripts/diagnose_settlement_integrity.py` — cash-aware settlement link/orphan/duplicate/mismatch checks
- `backend/scripts/diagnose_negative_cash.py` — chronological negative running cash balances
- `backend/scripts/diagnose_summary_vs_performance.py` — summary `current_value` vs performance `metric=value`
- `backend/scripts/diagnose_fx_coverage.py` — cached FX gaps for display-currency conversion (DB only)
- `backend/scripts/diagnose_nav_coverage.py` — held MF scheme NAV missing/stale coverage (DB only)
- `backend/tests/test_diagnostics_integrity.py` — lightweight helper tests

### Updated
- `docs/workflows.md` — Diagnostics section lists all scripts with examples
- `docs/mvp-release-checklist.md` — optional pre-release / pre-migration diagnostics
- `docs/current-state.md` — STAB-4 complete

### Notes
- Read-only: no model saves/deletes, no external API calls
- Scripts exit `1` when issues found (optional CI gate); exit `0` when clean
- No production runtime or API behavior changes

---

## 2026-06-06 — TEST: Full backend suite restored after cash-aware default (STAB-3B)

### Fixed
- **72 failing backend tests** after Cash-4A.1 default `cash_aware_enabled=true` — tests that POST BUY/MF rows without ledger funding now use `legacy_seeded` when exercising non–cash-enforcement behavior (holdings, filters, split valuation, MF NAV/import/summary helpers, analytics split/MF freshness)
- `test_mutual_fund_summary_performance_api.py::test_summary_mf_xirr_uses_investment_date_and_paid_value` — add INR→EUR FX + fixed `current_date`; default summary scope (`all`) with EUR display requires FX for INR MF XIRR flows

### Updated
- `backend/tests/conftest.py` — `legacy_seeded` docstring: when to use vs `seeded` + explicit `CASH_DEPOSIT`
- `docs/current-state.md`, `docs/workflows.md` — full suite green; fixture decision note

### Notes
- No production backend or frontend behavior changes
- Cash-aware enforcement, summary/TWROR/XIRR formulas unchanged
- **834** backend pytest · **384** frontend Vitest · `make test-all` passes

---

## 2026-06-06 — DOCS/TEST: Test infrastructure and golden-flow targets (STAB-3)

### Added
- `make test-fast` — finance unit + cash service pytest subset
- `make test-critical` — curated golden-flow backend APIs + key frontend Vitest files
- `make test-all` — full `make test` + frontend production build

### Updated
- `make test-frontend` — runs `npm test -- --run` (non-watch)
- `frontend/src/pages/Cash.test.jsx` — bulk wizard modal, preview totals from server, ledger refresh on apply, full preview payload fields
- `frontend/src/api.test.js` — `previewCashBulkEntries` CashApiError parsing
- `backend/tests/test_analytics_asset_metrics_api.py`, `test_analytics_compare_api.py` — use `legacy_seeded` for BUY-without-deposit scenarios (cash-aware default portfolio)
- `docs/mvp-release-checklist.md`, `docs/workflows.md`, `docs/current-state.md` — test target documentation

### Notes
- No production backend or frontend behavior changes
- Bulk Cash Entries frontend coverage gap closed (tests in existing `Cash.test.jsx`)

---

## 2026-06-06 — DOCS: MVP release checklist and API contracts index (STAB-2)

### Added
- `docs/mvp-release-checklist.md` — pre-release safety, automated checks, manual golden-flow QA, known limitations, release sign-off
- `docs/api-contracts.md` — thin endpoint index (frontend client, tests, key response/error shapes) with links to `api-design.md`

### Updated
- `docs/current-state.md` — STAB-2 status; links to checklist and contracts index
- `docs/workflows.md` — pointers to checklist and contracts index
- `AGENTS.md` — release and contract doc links
- `docs/api-design.md` — cross-link to `api-contracts.md`

### Notes
- No production backend or frontend behavior changes
- No migrations or data mutations
- STAB-3 (`make test-critical`, `make test-fast`) still planned

---

## 2026-06-06 — DOCS: MVP maintenance baseline (STAB-1)

### Added
- `docs/product-rules.md` — canonical product-rules index (cash, returns, Metric Sheet, transfers, frontend, data safety)

### Updated
- `docs/current-state.md` — MVP status, deferred items, removed contradictory “not implemented” Metric Sheet entries, STAB tracker
- `docs/architecture.md` — module boundaries, implemented Cash Ledger / Metric Sheet UI / cash-aware returns; `cash_settlement.py`
- `docs/api-design.md` — Implemented Endpoint Index; removed stale Planned/Proposed blocks for shipped endpoints
- `docs/workflows.md` — Graphify Usage, TDD/test workflow, Diagnostics sections
- `AGENTS.md` — product-rules pointer, TDD expectations, Graphify policy
- `.cursor/rules/graphify.mdc`, `project-core.mdc`, `django-drf.mdc`, `200-frontend-design.mdc`

### Fixed
- `Makefile` `graphify` target — `graphify update .` (was broken `graphify .`)
- Graphify policy aligned to “major structural changes only”

### Graphify
- Regenerated via `graphify update .`; `graphify-out/GRAPH_REPORT.md` refreshed

### Notes
- No production backend or frontend behavior changes
- No migrations or data mutations

---

## 2026-06-06 — FEAT: User-entered cross-currency portfolio transfer (Cash-8B)

### Added
- `POST /api/v1/cash/transfers` accepts `source_currency`, `source_amount`, `target_currency`, `target_amount` for cross-currency moves
- Legacy `currency` + `amount` payload retained for same-currency transfers
- Response includes `source_*`, `target_*`, and informational `implied_rate` (`target_amount / source_amount`; not used for valuation)
- Transfer modal: separate source/target currency and amount fields; no market FX lookup or suggested target amount

### Behavior
- Source sufficiency and future-impact validation use **source currency outflow only**
- Same-currency transfers require equal source/target amounts; all-scope remains neutral
- Cross-currency all-scope totals reflect user-entered amounts converted for display (may differ from cached FX); no forced neutralization

---

## 2026-06-06 — QA: Same-currency transfer validation (Cash-8A-QA)

### Validated
- Transfer success creates exactly one `CashTransferGroup` and two ledger rows; balances update correctly
- Insufficient cash and future-impact rejections create no transfer rows
- All-scope `current_value`, value history, TWROR, and XIRR unchanged after same-currency internal transfer
- Transfer modal copy and protected-row tooltip clarified

### Tests
- DB row-count assertions on failed transfers; all-scope `current_value` assertion on success path
- Frontend label and success-message coverage

---

## 2026-06-06 — FEAT: Same-currency portfolio cash transfers (Cash-8A)

### Added
- `POST /api/v1/cash/transfers` — same-currency portfolio-to-portfolio transfer; atomic `CashTransferGroup` + `TRANSFER_OUT` / `TRANSFER_IN` ledger rows
- Source sufficiency + future-impact validation on source portfolio (parity with withdrawals)
- Transfer rows protected from manual `PUT`/`DELETE /cash/ledger/{id}`
- `/cash` → **Transfer Cash** modal (`createCashTransfer`)
- Cash-aware external flows: `TRANSFER_IN` / `TRANSFER_OUT` count as contribution/withdrawal at single-portfolio scope; **All Portfolios** aggregates net to zero (no artificial TWROR/XIRR spike)

### Documented
- Same-currency transfer only in Cash-8A; no FX conversion or transfer fees yet (Cash-8B)
- All-scope transfer neutralization behavior

---

## 2026-06-04 — FEAT: Transaction edit/delete future-impact errors (TXN-AUDIT-2/3)

### Added
- `PUT`/`DELETE /api/v1/transactions/{id}` return structured **409** future-impact payload when linked settlement change would drive later cash negative (parity with `/cash/ledger` edit/delete)
- `/transactions` delete blocked UX — `CashFutureImpactDisplay` inline panel (replaces `alert`)
- `TransactionModal` edit — future-impact panel; insufficient BUY shortfall unchanged
- `futureImpactFromApiError` in `api.js`; `deleteTransaction` uses `TransactionApiError` with full payload
- Backend + frontend regression tests (TXN-AUDIT-1 extended)

### Documented
- Editing legacy-created transactions after enabling cash-aware mode may require funding first
- Linked `BUY_SETTLEMENT` / `SELL_SETTLEMENT` rows remain protected from manual cash ledger edit

---

## 2026-06-04 — REMOVE: Cash shortfall backfill APIs (Cash-7A/7B)

### Removed
- `POST /api/v1/cash/backfill-preview` and `POST /api/v1/cash/backfill-apply`
- `cash/backfill_preview.py`, `cash/backfill_apply.py`
- Backfill serializers, views, routes
- `tests/test_cash_backfill_preview_api.py`, `tests/test_cash_backfill_apply_api.py`

### Product
- Shortfall backfill (minimum deposits before historical BUYs) is no longer supported
- Historical actual funding → manual cash entries or **Bulk Cash Entries** (Cash-7D)

### Unchanged
- Cash-7D bulk entries, cash-aware BUY/SELL, manual ledger CRUD, CSV cash preview, cash-aware returns

---

## 2026-06-04 — FEAT: Bulk cash entries schedule (Cash-7D)

### Added
- `POST /api/v1/cash/bulk-entries/preview` and `POST /api/v1/cash/bulk-entries/apply` — manual `CASH_DEPOSIT` / `CASH_WITHDRAWAL` schedules (`once`, `monthly`)
- `cash/bulk_entries.py` — server-side date generation, withdrawal balance check, duplicate skip on apply
- `/cash` → **Add Bulk Cash Entries** wizard (`CashBulkEntriesWizard`)
- `tests/test_cash_bulk_entries_api.py`; frontend Vitest for wizard + API client

### Behavior
- Apply requires `confirmed: true`; backend recomputes schedule; skips identical manual rows
- Withdrawal schedules blocked when running balance would go negative
- No settlements, no transaction mutation, no auto-enable cash-aware

---

## 2026-06-04 — REVERT: Cash backfill wizard UI removed (Cash-7C)

### Removed
- `/cash` **Backfill Cash** button and `CashBackfillWizard` modal
- Frontend `previewCashBackfill` / `applyCashBackfill` API client helpers
- Cash-7C Vitest coverage

### Unchanged
- Backend `POST /cash/backfill-preview` and `POST /cash/backfill-apply` (Cash-7A/7B) remain available; not linked from UI
- Cash-aware BUY/SELL enforcement, manual deposit/withdrawal, ledger edit/delete on `/cash`

### Product
- Historical cash is entered via manual deposits/withdrawals or a future **Bulk Cash Entries / Recurring Cash Deposits** feature — not the shortfall backfill wizard

### Next
- Bulk Cash Entries / Recurring Cash Deposits (planned)

---

## 2026-06-04 — FEAT: Cash backfill wizard UI (Cash-7C)

### Added
- `/cash` — **Backfill Cash** button; `CashBackfillWizard` modal (configure → preview → review → apply → optional enable)
- `previewCashBackfill` / `applyCashBackfill` in `frontend/src/api.js`
- Vitest: `Cash.test.jsx` backfill flow; `api.test.js` backfill client

### Behavior
- React displays backend preview/apply only; proposed amounts not editable; `confirmed: true` on apply; double-submit guarded
- After apply with creates: refreshes balances + ledger; optional `PUT /portfolios/{id}` to enable cash-aware (user confirmation)

### Next
- Cash-8 — portfolio transfers / FX conversion APIs + UI

---

## 2026-06-04 — FEAT: Cash backfill apply API (Cash-7B)

### Added
- `POST /api/v1/cash/backfill-apply` — user-confirmed, atomic creation of proposed `CASH_DEPOSIT` rows from server-side preview recompute
- `cash/backfill_apply.py` — duplicate skip for identical backfill deposits; amounts quantized to ledger precision
- `tests/test_cash_backfill_apply_api.py` — confirmation, apply, idempotency, MF/FX/same-currency, no settlement/transaction mutation

### Unchanged
- No `cash_aware_enabled` auto-enable; no `BUY_SETTLEMENT` / `SELL_SETTLEMENT` for historical transactions; no transaction mutation
- No implicit FX; backend remains source of truth (frontend must not compute backfill)

---

## 2026-06-04 — FEAT: Cash backfill preview API (Cash-7A)

### Added
- `POST /api/v1/cash/backfill-preview` — read-only shortfall simulation for legacy → cash-aware migration
- `cash/backfill_preview.py` — chronological ledger + transaction simulation; same-currency BUY sufficiency; merged proposed deposits
- `tests/test_cash_backfill_preview_api.py` — stock/MF/SELL/split/cash-aware/404/400/read-only cases

### Unchanged
- No `CashLedgerEntry` writes; no `cash_aware_enabled` toggle (Cash-7B/C)
- No implicit FX; no display-currency logic in preview

### Next
- Cash-7C — backfill wizard UI

---

## 2026-06-04 — DOC/TEST: Cash-only multi-currency FX return behavior

### Documented
- Cash-only portfolios with cash in a currency ≠ `display_currency` may show non-zero XIRR/TWROR/cumulative return from cached FX (`docs/cash-ledger.md`, `docs/api-design.md`). Tester portfolio (USD+EUR cash, EUR display) reproduces ~9% XIRR — expected, not stale settlements.

### Added
- Regression tests: same-currency cash-only ~0 returns; USD cash + EUR display FX-driven non-zero; delete BUY restores cash-only returns.

---

## 2026-06-04 — QA: Cash-aware return validation (Cash-6D)

### Added
- `backend/scripts/diagnose_cash_aware_returns.py` — read-only diagnostic (summary, performance metrics, cash balances, external flows)
- Cash-6D regression tests in `test_portfolio_performance_api.py` and `test_analytics_performance_metrics_api.py` (seven validation scenarios)

### Verified (no formula changes)
- Deposit-only, deposit+BUY flat, growth ~10%, sell-to-cash continuity, withdrawal vs TWROR, mixed all-scope, same-currency BUY (existing Cash-4E tests)

### Next
- Cash-7 — transfers, backfill

---

## 2026-06-04 — FEAT: Cash-aware TWROR and cumulative return (Cash-6C.2)

### Added
- `portfolios/cash_ledger_flows.py` — shared ledger external-flow classification (TWROR vs XIRR sign)
- `portfolios/external_flows_service.py` — legacy transaction flows + cash-aware ledger flows; mixed all-scope
- `portfolios/performance_service.build_return_value_timeseries` — cash-inclusive values for cash-aware portfolios
- Portfolio Metric Sheet daily returns use cash-inclusive values + cash-aware flows (CAGR, volatility, Sharpe, drawdowns, etc.)
- Performance API `twror` / `cumulative_return` warnings when FX missing on external flows

### Unchanged
- Asset-level Metric Sheet, Compare, asset-level XIRR
- Legacy portfolio TWROR/cumulative return (investment-only)
- `finance/twror.py` period-return formula

### Next
- Cash-7 — transfers, backfill, all-scope transfer neutralization

---

## 2026-06-04 — FEAT: Cash-aware portfolio-level XIRR (Cash-6C.1)

### Added
- `portfolios/xirr_service.py` — `compute_scope_xirr_detail` / `compute_scope_xirr` with legacy vs cash-aware modes
- Cash-aware XIRR: `CASH_DEPOSIT` / `CASH_WITHDRAWAL` / unlinked `ADJUSTMENT` as external flows; terminal = holdings + cash
- All Portfolios: per-portfolio rules, flows merged in `display_currency` (mixed cash-aware + legacy)
- Summary + Metric Sheet share the same helper; XIRR FX warnings in `warnings`
- `finance/xirr.solve_xirr`, `finance/mutual_fund_cashflows.build_legacy_portfolio_xirr_flows`
- Backend tests: cash-aware growth/deposit-only/withdrawal/FX/mixed-scope; unit tests for ledger flow selection

### Unchanged
- Asset-level XIRR, Compare, TWROR, cumulative_return, performance daily risk metrics
- No migrations; React does not compute XIRR

### Next
- Cash-6C.2 — cash-aware TWROR / cumulative_return

---

## 2026-06-04 — FEAT: Cash in portfolio value history (Cash-6B)

### Added
- Daily cash balance timeseries from `CashLedgerEntry` (`build_cash_value_timeseries`, `merge_cash_into_value_timeseries`)
- `GET /portfolio/performance?metric=value` and summary `timeseries` include cash converted to `display_currency`
- Last `metric=value` point aligns with summary `current_value` when FX is available
- Optional performance response `{"points", "warnings"}` when cash FX is partial
- Dashboard Value History reads backend series (supports `points` + warnings wrapper)

### Unchanged
- `metric=cumulative_return` and `metric=twror` use investment-only daily values
- XIRR, Metric Sheet, Compare, holdings table — no cash
- Cached FX only; ledger balances count regardless of `cash_aware_enabled`

### Next
- Cash-6C — cash in TWROR / XIRR

---

## 2026-06-04 — FEAT: Cash in summary current value and allocation (Cash-6A)

### Added
- `GET /api/v1/portfolio/summary` — `current_value` includes native cash balances converted to `display_currency`; optional `cash_summary` block
- `GET /api/v1/portfolio/holdings` — `allocation` array with investment slices + `Cash {currency}` rows (`asset_type=CASH`, `is_cash=true`); `holdings` remains stocks/MF only
- `cash/services.py` — `build_cash_display_summary`, `cash_allocation_rows`, `cash_summary_payload`
- Assets allocation chart reads backend `allocation`; Compare picker excludes cash rows
- Backend/frontend tests for EUR/INR cash conversion, all-scope aggregation, missing FX warnings, legacy portfolios with ledger entries

### Unchanged
- Performance timeseries, TWROR, XIRR, Metric Sheet — investment-only (Cash-6B/6C)
- No fake `Asset` rows; cached FX only; no external API calls on read

### Next
- Cash-6B — cash in performance value history / daily timeseries
- Cash-6C — cash in TWROR / XIRR

---

## 2026-06-04 — FEAT: CSV import cash shortfall preview (Cash-5)

### Added
- `POST /api/v1/transactions/import-csv/preview-cash` — chronological cash simulation; `shortfalls`, `proposed_deposits`, `summary`
- `POST /api/v1/transactions/import-csv` — query `create_cash_deposits=true` + `cash_preview_confirmed=true` creates same-currency deposits then imports (atomic)
- Cash-aware import without confirmation → **409** with preview payload; legacy portfolios unchanged
- `CsvImportCashPreviewModal` on Transactions page — user must confirm before deposits are created

### Unchanged
- No silent deposits; no FX conversion; summary/performance/TWROR/XIRR

### Next
- Cash-6 — integrate cash into summary/performance/allocation

---

## 2026-06-04 — FEAT: Add missing cash and continue purchase (Cash-4C)

### Added
- `TransactionModal` — **Recommended action** panel on stock/MF BUY shortfall: user-confirmed `POST /cash/deposits` using backend `shortfall` + `currency`, then retries original BUY
- `PurchaseShortfallAction.jsx`, `purchaseShortfallHelpers.js` — deposit date (stock `date`, MF `investment_date`); partial-success warning when deposit succeeds but retry fails
- Transactions page success banner: **Cash deposit added and purchase recorded.**

### Unchanged
- No FX conversion; no CSV preview; no summary/performance integration; backend unchanged

### Next
- Cash-5 — CSV import cash shortfall preview

---

## 2026-06-04 — FEAT: Same-currency cash enforcement verification (Cash-4E)

### Added
- Backend tests: EUR BUY ignores USD-only or partial EUR with USD present; sufficient EUR BUY leaves USD unchanged
- `CashShortfallDisplay` `variant="purchase"` — same-currency guidance for stock/MF BUY; withdrawal path unchanged
- `TransactionModal` — **Open Cash page** link; no copy suggesting automatic FX conversion

### Documented
- Same-currency funding required for cash-aware BUY; implicit FX and Cash FX conversion deferred (Cash-8)

### Unchanged
- No FX conversion APIs/UI; no Cash-4C auto-deposit; summary/performance/allocation; TWROR/XIRR

### Next
- Cash-4C — confirm + auto-deposit on BUY shortfall

---

## 2026-06-04 — FEAT: Cash ledger edit/delete with future impact validation (Cash-4D)

### Added
- `PUT` / `DELETE /api/v1/cash/ledger/{id}` — manual `CASH_DEPOSIT` / `CASH_WITHDRAWAL` only; rejects linked/system rows with **409**
- Future-impact simulation: **409** with `earliest_negative_date`, `lowest_balance`, `affected_entries` (up to 10, includes `asset_symbol` when linked)
- `/cash` UI: edit/delete actions, `CashFutureImpactDisplay` on rejection; no cascade delete of asset transactions

### Unchanged
- Summary/performance/TWROR/XIRR; no CSV preview; no auto-deposit (Cash-4C)

---

## 2026-06-04 — FEAT: Cash-aware status and enable UI (Cash-4A.2)

### Added
- `CashAwarePortfolioStatus` on Cash and Transactions pages (sidebar-selected portfolio)
- Settings portfolio table: Cash-aware On/Off column + **Enable cash-aware** per legacy portfolio
- `PUT /api/v1/portfolios/{id}` enable flow documented for tester repair (e.g. portfolio id 5)

### Unchanged
- No bulk auto-enable; no user deletion; no Cash-4C auto-deposit

---

## 2026-06-04 — FEAT: New portfolios cash-aware by default (Cash-4A.1)

### Changed
- `POST /api/v1/portfolios` — `cash_aware_enabled` defaults to **true** when omitted; explicit `false` allowed for legacy mode
- Registration / `ensure_default_portfolio` — new default portfolios created with `cash_aware_enabled=true`
- Model DB default remains `false` — **no data migration**; existing rows unchanged

### Tester repair
- `PUT /api/v1/portfolios/{id}` with `"cash_aware_enabled": true` (documented; no bulk auto-enable)

### Unchanged
- Summary/performance/allocation/TWROR/XIRR; no auto-deposit; no CSV preview; portfolio `id` remains globally unique

---

## 2026-06-04 — FEAT: Transaction modal BUY shortfall UX (Cash-4B)

### Added
- `TransactionApiError` / `ApiError` — structured transaction write errors; JSON parsed once per response
- `CashShortfallDisplay.jsx` — shared required / available / shortfall panel (`CurrencyValue`)
- `TransactionModal` — stock/MF **BUY** shows purchase shortfall + link to `/cash`; cash withdrawal shortfall unchanged

### Unchanged
- No auto-deposit, no shortfall confirmation step, no CSV preview, no summary/performance integration, no React cash balance math

### Next
- Cash-5 CSV cash preview; or Cash-4C confirm + auto-deposit on BUY shortfall

---

## 2026-06-04 — FEAT: Cash-aware BUY/SELL settlements (Cash-4A)

### Added
- When `portfolio.cash_aware_enabled=true`, stock/MF `POST/PUT/DELETE /api/v1/transactions` create/update/delete linked `BUY_SETTLEMENT` / `SELL_SETTLEMENT` rows
- `transactions/cash_settlement.py` — settlement sync; `finance/cash.py` settlement amount helpers
- `assert_sufficient_cash_for_purchase` in `cash/services.py` (purchase shortfall payload)
- Stock BUY: required = qty×price+fees; SELL: proceeds = qty×price−fees; ledger date = `transaction.date`
- MF BUY: required = `paid_value`; MF SELL: `paid_value` if &gt; 0 else units×NAV−fees; ledger date = **`investment_date`**
- Insufficient BUY → **400** with `detail`, `required`, `available`, `shortfall`, `currency`
- Tests: `tests/test_cash_aware_transactions_api.py` (16 cases)

### Unchanged
- Legacy portfolios (`cash_aware_enabled=false`); no backfill; no summary/performance/TWROR/XIRR; no CSV preview; no auto-enable flag

### Next
- Cash-4B: frontend `CashApiError`-style UX on stock/MF `TransactionModal`

---

## 2026-06-04 — FEAT: Unified Add Transaction modal (Cash-3G)

### Added
- `/transactions` **Add Transaction** modal: **Record type** Cash / Stock / Mutual Fund
- Cash branch: Deposit / Withdrawal → `POST /cash/deposits` or `POST /cash/withdrawals` (not `/transactions`)
- `CashEntryFormFields.jsx` — shared cash form fields; insufficient-withdrawal shortfall display
- Success banner on Transactions after cash record + link to `/cash` ledger; asset table not refetched

### Rules
- Cash ledger edit/delete remains on `/cash` only
- No unified activity list, no BUY/SELL enforcement, no summary/performance changes

### Next
- Cash-4: cash-aware BUY/SELL enforcement on stock/MF transaction path.

---

## 2026-06-04 — FEAT: Cash ledger edit/delete (Cash-3D)

### Added
- `PUT /api/v1/cash/ledger/{id}` — update manual deposit/withdrawal (date, currency, amount, source, note)
- `DELETE /api/v1/cash/ledger/{id}` — delete manual entries when running balance stays non-negative
- `validate_non_negative_cash_after_change` in `cash/services.py`
- `/cash` ledger Actions: Edit / Delete for manual rows only
- API client: `updateCashLedgerEntry`, `deleteCashLedgerEntry`

### Rules
- Only `CASH_DEPOSIT` / `CASH_WITHDRAWAL` without `linked_transaction` or `transfer_group`
- Linked/system entries return **409**; portfolio change not allowed on edit

### Next
- Cash-4: cash-aware BUY/SELL enforcement.

---

## 2026-06-04 — FEAT: Cash page UI (Cash-3B)

### Added
- Route `/cash` and sidebar **Cash** nav (after Transactions)
- `frontend/src/pages/Cash.jsx` — native balances table, paginated ledger, deposit/withdrawal modals
- API client: `fetchCashBalances`, `fetchCashLedger`, `createCashDeposit`, `createCashWithdrawal` (`CashApiError` for insufficient-cash payloads)
- `frontend/src/constants/cashCurrencies.js` (20 supported currencies)
- Tests: `Cash.test.jsx`, `api.test.js`, `Layout.test.jsx`

### Notes
- React displays backend balances/ledger only — no client-side cash math or display-currency totals.
- Portfolio scope from sidebar; All Portfolios requires portfolio pick for writes.
- Not integrated into Dashboard, Metric Sheet, or performance APIs.

### Next
- Cash-4: cash-aware BUY/SELL enforcement on manual transactions.

---

## 2026-06-04 — FEAT: Cash deposit and withdrawal write APIs (Cash-3A)

### Added
- `POST /api/v1/cash/deposits` — creates `CASH_DEPOSIT` (positive signed amount); `201` + ledger item body
- `POST /api/v1/cash/withdrawals` — creates `CASH_WITHDRAWAL` (negative signed amount); blocks insufficient cash with `required` / `available` / `shortfall`
- `create_cash_deposit`, `create_cash_withdrawal` in `cash/services.py` (atomic; uses `finance/cash` balance helpers)
- Tests: deposit/withdrawal cases in `test_cash_api.py`, service tests in `test_cash_services.py`

### Impact
- No migrations. No transaction rows created/modified. No summary/performance/TWROR changes.
- Deposits allowed when `cash_aware_enabled=false`. Next: Cash-3B UI or Cash-4 BUY/SELL enforcement.

---

## 2026-06-04 — FEAT: Cash read APIs (Cash-2)

### Added
- `GET /api/v1/cash/balances` — native-currency balances by portfolio/currency; `as_of_date`, `currency` filters
- `GET /api/v1/cash/ledger` — paginated ledger (`date` desc, `id` desc); scope/filters aligned with holdings
- `cash/views.py`, `cash/serializers.py`, `cash/urls.py`; service helpers in `cash/services.py`
- `Portfolio.cash_aware_enabled` exposed on portfolio CRUD (editable via PUT; no runtime effect yet)
- Tests: `backend/tests/test_cash_api.py`

### Impact
- Read-only; no summary/performance/allocation or BUY/SELL enforcement changes.
- Next: Cash-3 deposit/withdrawal write APIs.

---

## 2026-06-04 — FEAT: Cash Ledger schema foundation (Cash-1)

### Added
- Django app `cash`: `CashLedgerEntry`, `CashTransferGroup`, `cash/constants.py` (20 supported currencies)
- `Portfolio.cash_aware_enabled` (default `false`)
- `finance/cash.py` — pure balance/shortfall/timeseries helpers
- `cash/services.py` — ORM ledger listing and balance computation (no HTTP)
- Migrations: `portfolios/0003_portfolio_cash_aware_enabled`, `cash/0001_initial`
- Tests: `test_cash_ledger_models.py`, `test_finance_cash.py`, `test_cash_services.py`

### Impact
- No change to summary, performance, transactions, or CSV import while `cash_aware_enabled` is false (all existing portfolios).
- Dev DB: transaction count unchanged after migrate (67); backup `backups/kpulla6_20260604_131711.sql` taken before migrate.
- Next: Cash-2 read APIs.

---

## 2026-06-04 — DOCS: Cash Ledger architecture and migration design (Cash-0)

### Added
- `docs/cash-ledger.md` — product model, `CashLedgerEntry` / `CashTransferGroup` schema, currencies, TWROR/XIRR impact, manual/CSV UX, backfill (Scalablefolio / IndianMF), transfers, portfolio value integration, API roadmap, phases Cash-0–Cash-8, open questions

### Changed
- `docs/architecture.md` — Cash Ledger architecture reference
- `docs/database.md` — planned cash tables (not implemented)
- `docs/api-design.md` — planned `/api/v1/cash/*` endpoints (not implemented)
- `docs/current-state.md` — Cash Ledger planned status
- `docs/frontend-design.md` — future Cash UI surfaces
- `docs/page-layouts.md` — planned Cash / backfill / import preview layouts
- `docs/decisions.md` — cash mental model and TWROR/XIRR decisions

### Impact
- Documentation only; no code, migrations, or data changes. Next phase: **Cash-1** schema foundation.

---

## 2026-06-03 — FEAT: App shell theme selector (Light / Dark / System)

- Header theme select (System / Light / Dark) with `localStorage` key `kpulla6.themePreference` (default system)
- Early `theme-init.js` + `ThemeProvider` apply `data-theme` on `<html>`; light token overrides under `[data-theme='light']`
- Recharts `chartTheme.js` reads CSS variables per resolved theme
- Docs: `docs/frontend-design.md`, `docs/current-state.md`

---

## 2026-06-03 — FEAT: User authentication and per-user data scoping

### Added
- Session auth API: `/api/v1/auth/login`, `logout`, `register`, `me`, `password-reset`, `csrf`
- Google OAuth via django-allauth (`/accounts/google/login/`)
- `Portfolio.user` FK and `AppSettings.user` OneToOne (per-user settings)
- Data migration assigning existing portfolios/settings to `santhoshkgvasudevan@gmail.com`
- Management command: `set_user_password` (uses `INITIAL_USER_PASSWORD` env var)
- Frontend login/register/forgot-password pages, auth context, protected routes, sidebar logout
- Docs: `docs/auth.md`

### Changed
- All `/api/v1` portfolio/transaction/settings/analytics routes require authentication (`401`/`403` when unauthenticated)
- DRF default: `SessionAuthentication` + `IsAuthenticated`; health + auth endpoints remain public
- Frontend API client sends `credentials: 'include'` and CSRF token on mutating requests

### Impact
- Unauthenticated users land on `/login`; existing dashboard remains at `/` after sign-in
- Transaction count unchanged after migration (verified via `make db-safety-check`)

## 2026-06-02 — FEAT: Metric Sheet visualization charts (Phase 13C)

### Added
- `MetricSheetYearlyReturnChart` — Calendar-Year Return bar chart from `periodic_returns.yearly` with TWROR helper copy
- `MetricSheetDrawdownChart` — drawdown area chart from `drawdown_series` with worst-episode shading by `drawdown_periods.worst` rank
- `metricSheetMonthlyHeatmap.js` — five-band monthly return heatmap tone mapping
- `metricSheetChartHelpers.js` — display-only chart data organization helpers

### Changed
- `MetricSheetMonthlyReturnsGrid` — stronger heatmap background scale (red / yellow / green bands) with visible cell text
- Dashboard + Asset Detail Metric Sheet — Calendar-Year Return chart above Periodic Returns; Drawdown chart above Worst Drawdowns

### Impact
- Metric Sheet periodic/drawdown sections are easier to scan; Compare page unchanged (tables only)

## 2026-06-02 — FEAT: Metric Sheet drawdown series + Calendar-Year Return contract (Phase 13B)

### Changed
- `periodic_returns.yearly` documented as **Calendar-Year Return** — cash-flow-adjusted daily TWROR returns compounded per calendar year (existing `resample_yearly_returns` semantics; no duplicate calculation)
- `drawdown_periods.worst` entries now include `rank` (1 = deepest drawdown)

### Added
- `drawdown_series` top-level array on portfolio, asset, and compare Metric Sheet responses — dated running drawdown fractions (0 or negative) from `finance/drawdowns.drawdown_series`
- Compare subjects include `drawdown_series` on the aligned common window
- Tests: drawdown series shape/fractions, worst-period rank, calendar-year return cash-flow regression in `test_finance_returns.py`

### Impact
- Backend contract ready for Phase 13C frontend charts (Calendar-Year Return bar chart, drawdown line chart with worst-region shading)

## 2026-06-02 — Phase 13A: Sidebar context controls at top

### Changed
- **Layout:** Portfolio View and Display Currency selectors moved from sidebar bottom to directly below the Portfolio Insight brand header, above main navigation
- **Layout.css:** Controls use compact spacing with bottom divider; footer keeps `margin-top: auto` so the cached-data note stays at the sidebar bottom on desktop

### Added
- `Layout.test.jsx` — verifies portfolio view and display currency appear before navigation links in DOM order

### Impact
- Primary portfolio scope and display currency controls are immediately visible without scrolling the sidebar

## 2026-06-01 — FIX: Metric Sheet cumulative return and CAGR aligned with performance chart

### Changed
- `build_metric_sheet_from_daily_returns` — `metrics.return.cumulative_return` uses the money-weighted terminal formula from `GET /portfolio/performance?metric=cumulative_return` (not compounded TWROR daily returns); removed TWROR fallback when compounding was unavailable
- `metrics.return.cagr` — annualizes that economic cumulative return over the selected range (`cagr_from_total_return`), not TWROR compounding
- `finance/performance_stats.py` — `economic_cumulative_return_fraction`, `contributions_and_withdrawals_through`, `cagr_from_total_return`; shared flow rollup used by `performance_service`

### Added
- Backend regression: Metric Sheet cumulative return matches performance API; cumulative return ≠ TWROR with staggered buys
- Frontend regression: Metric Sheet summary cards render distinct cumulative return, CAGR, TWROR, and XIRR values

### Impact
- Dashboard Metric Sheet headline return metrics now match the performance chart for the same portfolio, range, and display currency

## 2026-05-31 — PERF: Range-aware all-scope value series builder (Phase B2B)

### Changed
- `_build_portfolio_value_timeseries` / `build_all_scope_portfolio_value_timeseries` — optional `emit_start_date`; non-ALL ranges bootstrap opening holdings/prices/NAV/FX at range start and emit only the requested window (ALL unchanged)
- `last_stock_prices_on_or_before` / `last_mutual_fund_navs_on_or_before` — bootstrap helpers for price/NAV forward-fill before range start
- `build_portfolio_performance` / `build_portfolio_performance_metrics` — pass `emit_start_date` for non-ALL ranges; cumulative return iterates the shorter series only
- `_slice_timeseries_for_range` — accepts optional true `inception` when series is pre-sliced

### Added
- `backend/tests/test_range_aware_series_b2b.py` — parity vs full-build+slice, opening holdings, NAV/FX bootstrap, split, TWROR re-chain, 1Y bulk-FX query guard

### Impact
- Non-ALL performance/Metric Sheet paths emit ~366 days instead of ~2,426; service-layer 1Y latency roughly halved with unchanged API shapes and financial semantics

## 2026-05-31 — PERF: All-scope bulk FX maps for performance and Metric Sheet (Phase B1)

### Changed
- `build_all_scope_portfolio_value_timeseries` — preloads `load_fx_rate_maps()` per child portfolio and converts daily values via `convert_amount_with_fill_from_maps()` / `fx_lookup_from_maps()` instead of per-day `convert_amount_with_fill()` DB lookups
- `build_all_scope_external_flows` — same bulk FX map approach for flow conversion
- `fx.lookup.convert_amount_with_fill_from_maps()` — in-memory 7-day fill helper matching `convert_amount_with_fill` semantics

### Added
- Regression: `test_performance_all_scope_value_history_uses_bulk_fx_lookup` (query count guard)

### Impact
- All-scope performance and Metric Sheet read paths drop from ~9,000 FX SELECTs to a handful of bulk loads; endpoint latency reduced with unchanged financial semantics and API shapes

## 2026-05-31 — FIX: All Portfolios cumulative_return and TWROR gaps (Phase 12B follow-up #3)

### Fixed
- `build_portfolio_performance` (`metric=cumulative_return` / `twror`, `portfolio_scope=all`) — uses the same all-scope display-currency value series as `metric=value`, plus aggregated per-portfolio external flows converted to display currency (`build_all_scope_external_flows`)
- `build_portfolio_performance_metrics` (Metric Sheet) — same all-scope display-currency value/flow path for `portfolio_scope=all`

### Added
- `build_all_scope_external_flows()` in `portfolios/performance_service.py`
- Regressions: `test_performance_all_scope_cumulative_return_no_gap_with_pln_stock_and_inr_mf`, `test_performance_all_scope_twror_no_gap_with_pln_stock_and_inr_mf`, `test_performance_all_scope_value_cumulative_twror_share_valid_calendar`, `test_analytics_scope_all_pln_stock_uses_display_currency_series`

### Impact
- All-scope TWROR semantics: computed from aggregated display-currency portfolio value and external cash-flow series
- Dashboard Cumulative Return and TWROR charts no longer show multi-year null gaps when PLN/EUR/INR portfolios are combined

## 2026-05-31 — FIX: All Portfolios value history gap after DNP.WA buy (Phase 12B follow-up #2)

### Fixed
- `build_portfolio_performance` (`metric=value`, `portfolio_scope=all`) — uses per-portfolio value timeseries converted to display currency and aggregated (same strategy as summary), instead of one pooled series in a single `portfolio_base`
- Root cause: pooled all-scope build used INR as base (earliest transaction); Scalablefolio `DNP.WA` (PLN-denominated) required missing `PLN→INR` FX from 2024-03-27 until 2026-05-28, nulling 792 daily points
- `build_all_scope_portfolio_value_timeseries` in `portfolios/summary_service.py`; shared `_aggregate_timeseries_lists` helper

### Added
- Regression: `test_performance_all_scope_eur_value_history_no_gap_with_pln_stock`

### Impact
- Dashboard Value History line is continuous for All Portfolios + EUR display; last chart point equals Current Value KPI (same valuation/FX path as summary)

## 2026-05-31 — FIX: All Portfolios value history vs summary current value (Phase 12B follow-up)

### Fixed
- `build_portfolio_value_timeseries` — stock holdings now convert to `portfolio_base` before summing with mutual fund values (fixes mixed EUR stock + INR MF portfolios under `portfolio_scope=all` where EUR amounts were added to INR totals)
- Regression: `test_all_scope_summary_current_value_matches_performance_last_value`

### Impact
- Dashboard Value History last point now aligns with Current Value KPI for All Portfolios + display currency EUR (within FX timing tolerance)

## 2026-05-31 — FIX: Dashboard Metric Sheet layout + MF NAV freshness warnings (Phase 12B)

### Fixed
- Dashboard Metric Sheet uses full content width (overrides SectionCard 480px cap); section moved outside chart wrapper with increased internal spacing
- MF NAV Metric Sheet warnings use freshness rule (`MF_NAV_STALE_AFTER_DAYS = 5`): no warning for weekend/holiday gaps when latest cached NAV is recent; stale vs missing copy separated

### Added
- Tests: `test_analytics_mf_nav_freshness.py`; asset metrics NAV freshness API cases; Dashboard full-width layout assertion

### Changed
- `docs/api-design.md`, `docs/architecture.md`, `docs/frontend-design.md`, `docs/current-state.md`

### Impact
- UX/data-quality refinement only; no new metrics, caching, exports, or read-path external calls

## 2026-05-31 — AUDIT: Metric Sheet release readiness (Phase 12A)

### Fixed
- Compare API: TWROR (and cumulative fallback) now computed on the aligned common window, not the independent range slice (`analytics/services.py`)
- Compare metric table labels aligned with Dashboard/Asset Detail (`Volatility (annualized)`, `Sharpe Ratio`, etc.)
- Yearly fallback table wrapped in `.metric-sheet-table-scroll`
- Dashboard benchmark table guard matches Asset Detail (`selectedBenchmark` required)

### Added
- Compare API contract tests: common-window warning, `xirr_scope`, metrics shape, aligned TWROR
- Frontend tests: warning severity mapping, XIRR note on Compare, yearly scroll wrapper, empty yearly compare state

### Changed
- `docs/api-design.md`, `docs/frontend-design.md`, `docs/current-state.md`

### Impact
- Regression audit and small consistency fixes only; no new metrics, routes, exports, or caching

## 2026-05-31 — FEAT: Compare metric scanability (Phase 11B)

### Added
- `compareMetricRanking.js` — display-only two-subject metric comparison for highlight state (`better` / `worse` / `tie` / `neutral` / `unknown`)
- Subtle per-cell highlights in `CompareMetricTable` with accessible labels and legend note
- Tests: `compareMetricRanking.test.js`; Compare + monthly grid updates in `metricSheet.test.jsx`

### Changed
- `MetricSheetMonthlyReturnsGrid` — yearly total column header renamed to **Year Return**
- Compare drawdown sections verified to use `.metric-sheet-table-scroll` wrappers
- `docs/frontend-design.md`, `docs/current-state.md`

### Impact
- Frontend display enhancement only; no backend APIs, exports, or client-side analytics calculations

## 2026-05-31 — FEAT: Metric Sheet monthly returns grid (Phase 11A)

### Added
- `MetricSheetMonthlyReturnsGrid` — year × month grid from backend `periodic_returns.monthly`; full-year column from `periodic_returns.yearly`
- `metricSheetMonthlyGrid.js` — display-only period parsing and grid layout helpers
- Tests: `metricSheetMonthlyGrid.test.js`; updates to `metricSheet.test.jsx`, `Dashboard.test.jsx`

### Changed
- `MetricSheetPeriodicReturnsTable` — monthly list replaced by grid; compact yearly table only when monthly is empty
- Compare page unchanged (yearly side-by-side only)
- `docs/frontend-design.md`, `docs/current-state.md`

### Impact
- Frontend display enhancement only; no backend APIs, caching, exports, or client-side return calculations

## 2026-05-31 — FIX: Metric Sheet polish (Phase 10B)

### Changed
- Dashboard Metric Sheet benchmark selector moved to section header (always visible/editable); chart overlay still uses the same benchmark when cumulative return or TWROR is selected
- `.metric-sheet-table-scroll` wrappers on wide Metric Sheet / Compare tables
- Asset Detail waits for `settingsLoaded && apiQuery` before fetching asset detail
- Dashboard stale Metric Sheet response test added
- `analytics/services.py` — clearer missing cached price / NAV warnings; split-warning path reuses pre-built asset timeseries
- Tests: Dashboard, Asset Detail, Metric Sheet component, analytics asset API

### Impact
- UX/reliability polish only; no new metrics, caching, or schema changes

## 2026-05-31 — FEAT: Metric Sheet periodic returns and drawdown periods UI (Phase 9B)

### Added
- `MetricSheetPeriodicReturnsTable`, `MetricSheetDrawdownPeriodsTable`
- `ComparePeriodicReturnsSection` (yearly side-by-side), `CompareDrawdownPeriodsSection` (per subject)
- Dashboard, Asset Detail, and Compare integration; fixture and test updates

### Changed
- `docs/frontend-design.md`, `docs/current-state.md`

### Impact
- Display-only; no backend or finance logic changes

## 2026-05-31 — FEAT: Metric Sheet periodic returns and drawdown periods (Phase 9A)

### Added
- `worst_drawdown_periods` in `finance/drawdowns.py` — peak/trough/recovery episodes from dated daily returns
- `periodic_returns` (`monthly`, `yearly`) and `drawdown_periods.worst` on portfolio, asset, and compare Metric Sheet APIs
- Tests: `test_finance_drawdowns.py` (worst periods), analytics API tests for new blocks

### Changed
- `analytics/services.py` — `build_periodic_returns_block`, `build_drawdown_periods_block`, empty payloads
- `docs/api-design.md`, `docs/current-state.md`

### Impact
- Fractional returns only; no DB migrations; no frontend changes; existing `metrics` fields unchanged

## 2026-05-31 — FEAT: Metric Sheet UX hardening (Phase 8E)

### Changed
- Compare asset pickers prefer open holdings; closed labeled `(closed)` with optgroups
- Compare range context: requested range + common aligned dates in one note
- XIRR full-scope helper text clarified across summary cards and compare table
- `MetricSheetWarnings` severity mapping for FX, NAV, price, and benchmark overlap messages
- Tests: `compareHoldings.test.js`, `metricSheetCopy.test.js`; updates to Compare and Metric Sheet tests

### Impact
- No backend or finance logic changes; display-only UX pass before Phase 9

## 2026-05-31 — FEAT: Compare Metric Sheet UI (Phase 8D)

### Added
- `/compare` route and sidebar **Compare** navigation
- `Compare.jsx` — dual asset pickers from holdings, range/benchmark controls, `getCompareMetricSheet` fetch
- `CompareNormalizedChart`, `CompareMetricTable`, compare CSS and test fixture
- Tests: `Compare.test.jsx`, `metricSheet.test.jsx` compare cases, Layout nav test

### Changed
- `frontend/src/App.jsx`, `frontend/src/components/Layout.jsx`, `metricSheet/index.js`
- `docs/frontend-design.md`, `docs/current-state.md`

### Impact
- Normalized cumulative return chart and side-by-side metrics from backend only; MF multi-folio shows friendly error without folio picker UX

## 2026-05-30 — FEAT: Asset Detail Metric Sheet integration (Phase 8C)

### Added
- `AssetDetailMetricSheet` component with local range and benchmark controls
- Asset Detail page integration below hero KPIs via `getAssetMetricSheet`
- `AssetDetail.test.jsx` Metric Sheet tests (9 cases)

### Changed
- `frontend/src/pages/AssetDetail.jsx`, `AssetDetail.css`
- `docs/frontend-design.md`, `docs/current-state.md`

### Impact
- Independent Metric Sheet loading/errors; folio_number passed for MF assets; Compare UI deferred

## 2026-05-30 — FEAT: Dashboard Metric Sheet integration (Phase 8B)

### Added
- Portfolio Metric Sheet section on Dashboard below the main performance chart
- Independent `getPortfolioMetricSheet` fetch with section-local loading and error states
- Dashboard tests for Metric Sheet API params, rendering, warnings, null metrics, and isolated failures

### Changed
- `frontend/src/pages/Dashboard.jsx`, `Dashboard.css`, `Dashboard.test.jsx`
- `docs/frontend-design.md`, `docs/current-state.md`

### Impact
- Reuses Dashboard scope, currency, range, and benchmark controls; no finance calculations in React
- Asset Detail and Compare UI deferred to Phase 8C+

## 2026-05-30 — FEAT: Metric Sheet frontend foundation (Phase 8A)

### Added
- `getPortfolioMetricSheet`, `getAssetMetricSheet`, `getCompareMetricSheet` in `frontend/src/api.js`
- `frontend/src/utils/metricFormatters.js` — display-only fraction/ratio/day formatting
- `frontend/src/components/metricSheet/` — reusable Metric Sheet section, summary cards, risk/return tables, benchmark table, warnings
- Tests: `metricFormatters.test.js`, `metricSheet.test.jsx`; API client tests in `api.test.js`

### Changed
- `docs/frontend-design.md`, `docs/current-state.md` — Phase 8A status

### Impact
- No page integration yet; no backend changes; no finance calculations in React

## 2026-05-30 — FEAT: Compare API for Quantitative Statistics (Phase 7)

### Added
- `GET /api/v1/analytics/compare` — two-asset side-by-side Metric Sheet comparison
- `align_multi_subject_returns`, `normalized_cumulative_return_series` in `finance/comparison.py`
- `_prepare_asset_daily_metrics_inputs`, `build_analytics_compare`, `parse_compare_subjects` in `analytics/services.py`
- `CompareAnalyticsView` in `analytics/views.py`
- `backend/tests/test_analytics_compare_api.py` (15 cases); finance compare alignment tests

### Changed
- Asset Metric Sheet path refactored to shared `_prepare_asset_daily_metrics_inputs`
- `docs/api-design.md`, `docs/current-state.md`, `docs/architecture.md`

### Impact
- No DB migrations; no frontend; portfolio/asset Metric Sheet response shapes unchanged
- Compare metrics computed over common overlapping dates only; unknown asset in scope → 404

## 2026-05-30 — HARDENING: Metric Sheet stock split × cached price invariant (Phase 6B)

### Added
- `_split_adjusted_price_inconsistency_warnings` in `analytics/services.py` — detects likely raw nominal prices around splits
- `backend/tests/test_analytics_split_metrics_api.py` (6 cases): adjusted-price stability, raw-price warning, split flow neutrality

### Changed
- `docs/architecture.md`, `docs/api-design.md`, `docs/current-state.md` — split-adjusted price invariant documented
- Metric Sheet portfolio + asset endpoints append warning when raw split-price mismatch detected

### Impact
- No formula changes; no migrations; yfinance sync already stores Adj Close
- Raw manually inserted nominal prices: metrics may compute but API warns — not silently trusted

## 2026-05-30 — FEAT: Asset-level analytics Metric Sheet API (Phase 6)

### Added
- `GET /api/v1/analytics/assets/{asset_symbol}/performance-metrics` — stock + MF asset Metric Sheet
- `build_asset_performance_metrics`, `build_metric_sheet_from_daily_returns` in `analytics/services.py`
- `AssetPerformanceMetricsView` in `analytics/views.py`
- `backend/tests/test_analytics_asset_metrics_api.py` (11 cases)

### Changed
- Portfolio Metric Sheet assembly refactored to shared `build_metric_sheet_from_daily_returns`
- `docs/api-design.md`, `docs/current-state.md`, `docs/architecture.md`

### Impact
- No DB migrations; no frontend; summary/performance API shapes unchanged
- Asset series built from scoped transactions + cached prices/NAV/FX (reuses `build_portfolio_value_timeseries` for single asset/MF holding)

## 2026-05-30 — REFACTOR: Analytics Metric Sheet API boundaries (Phase 5B)

### Changed
- `portfolios/summary_service.py` — public `compute_scope_xirr()` wrapper (full-scope XIRR shared by summary and analytics)
- `backend/analytics/services.py` — import public XIRR helper; `metrics.return.xirr_scope: "full_scope"`; docstring notes on ratio vs currency
- `backend/tests/test_analytics_performance_metrics_api.py` — public-import guard + `xirr_scope` assertions (12 cases)
- `docs/api-design.md` — XIRR full-scope vs range-based metrics; ratio/currency wording

### Impact
- No finance formula changes; summary/performance response shapes unchanged
- Analytics clients can distinguish range-sliced metrics from full-scope XIRR before Phase 6 asset-level work

## 2026-05-30 — FEAT: Portfolio analytics API (Phase 5)

### Added
- `GET /api/v1/analytics/performance-metrics` — portfolio Metric Sheet (return, risk, drawdown, period metrics; optional benchmark block)
- `backend/analytics/services.py`, `views.py`, `urls.py`, `serializers.py` (placeholder)
- `backend/tests/test_analytics_performance_metrics_api.py` (10 cases)
- `portfolios/performance_service.py` — `portfolio_external_flows`, `portfolio_flows_known_on_date` public helpers

### Changed
- `backend/api/urls.py` — include `analytics.urls`
- `docs/api-design.md`, `docs/current-state.md`, `docs/architecture.md`

### Impact
- Read path uses cached DB only; metrics computed on query from value/flow → `daily_returns_from_values`. No frontend UI. Summary/performance API shapes unchanged.

## 2026-05-30 — FEAT: Benchmark-relative Metric Sheet metrics (Phase 4)

### Added
- `backend/finance/comparison.py` — `align_return_series`, `correlation`, `beta`, `alpha`, `tracking_error`, `active_return`, `information_ratio`, `treynor_ratio`, `benchmark_summary`
- `backend/tests/test_finance_comparison.py` — alignment, correlation, beta, alpha, tracking error, active return, information ratio, Treynor, summary tests

### Changed
- `backend/finance/__init__.py` — export comparison helpers
- `docs/current-state.md`, `docs/architecture.md` — Phase 4 status; clarify `benchmarks.py` vs `comparison.py`

### Impact
- Pure finance only; no API/UI/DB. `finance/benchmarks.py` unchanged (performance chart rebasing).

## 2026-05-30 — FEAT: Core Metric Sheet performance metrics (Phase 3)

### Added
- `backend/finance/performance_stats.py` — `cumulative_return`, `cagr`, `best_return`, `worst_return`, `win_rate`, `average_return`, `period_summary`
- `backend/finance/risk_metrics.py` — `annualized_volatility`, `downside_deviation`, `sharpe_ratio`, `sortino_ratio`
- `backend/finance/drawdowns.py` — `drawdown_series`, `max_drawdown`, `longest_drawdown_days`, `calmar_ratio`
- `backend/finance/_return_inputs.py` — shared parsing for `DailyReturnPoint` / bare fractions
- Tests: `test_finance_performance_stats.py`, `test_finance_risk_metrics.py`, `test_finance_drawdowns.py`

### Changed
- `backend/finance/__init__.py` — export Phase 3 helpers
- `docs/current-state.md`, `docs/architecture.md`

### Impact
- Pure finance only; no API, UI, DB persistence, or benchmark-relative metrics (Phase 4).

## 2026-05-30 — FEAT: Finance return-series foundation (Phase 2)

### Added
- `backend/finance/returns.py` — framework-independent helpers: `period_return`, `daily_returns_from_values`, `daily_returns_from_twror_series`, `compound_return`, `chain_returns`, `resample_monthly_returns`, `resample_yearly_returns`; datatypes `ValuePoint`, `DailyReturnPoint`, `PeriodReturnPoint`.
- `backend/tests/test_finance_returns.py` — golden tests for period/daily/TWROR-derived returns, compounding, monthly/yearly resampling, and `None` handling.

### Changed
- `backend/finance/__init__.py` — export new return helpers.
- `docs/current-state.md`, `docs/architecture.md` — Phase 2 return module documented.

### Impact
- No API routes, frontend UI, DB migrations, or persisted derived metrics. Metrics layer (`performance_stats`, `risk_metrics`, etc.) not wired yet.

## 2026-05-30 — DOCS: Analytics documentation terminology cleanup (Phase 1B)

### Changed
- Replaced external package/report terminology (`QuantStats`, `tear sheet`, etc.) with app-owned terms: **Quantitative Statistics**, **Metric Sheet**, **performance metric sheet**, **analytics metrics** across `docs/architecture.md`, `docs/current-state.md`, `docs/api-design.md`, `docs/frontend-design.md`, and the Phase 1 changelog entry.

### Impact
- Documentation only. No code, API, or runtime behavior change.

## 2026-05-30 — DOCS: Quantitative Statistics / Metric Sheet architecture (Phase 1)

### Added
- `docs/architecture.md` — **Quantitative Statistics / Metric Sheet architecture**: subject levels (portfolio, asset, compare), TWROR-derived daily returns as primary technical input, separate XIRR/FIFO roles, planned `finance/` modules (`returns`, `performance_stats`, `risk_metrics`, `drawdowns`, `comparison`), `analytics/services` orchestration, proposed API routes, frontend surfaces, warning behavior, MVP on-query calculation (no persistence of derived metrics), deferred cache design.
- `docs/api-design.md` — **Proposed** analytics endpoints (`performance-metrics`, asset metrics, `compare`) with rough JSON shapes; marked not implemented.
- `docs/frontend-design.md` — Future Metric Sheet UI: Performance Quality cards, risk/return table, drawdown and periodic return tables, asset detail section, compare page; API-only values.
- `docs/current-state.md` — Analytics Metric Sheet planned; Phase 1 docs complete; no runtime change.

### Impact
- Documentation/design only. No migrations, models, API routes, `finance/` implementation, or frontend UI in this phase.

## 2026-05-29 — PERF: Dashboard summary skips unused timeseries

### Changed
- Dashboard `fetchDashboardSummary` now passes `include_timeseries=false` — KPI cards and XIRR do not need summary timeseries; charts continue to use `GET /portfolio/performance`.
- `api.js` — `fetchDashboardSummary(scopeParams, options)` supports `{ includeTimeseries: false }`; summary in-flight cache key includes `include_timeseries` so lightweight and full responses do not collide.

### Impact
- All-scope summary load drops from ~20s to ~0.1s on typical dev data (investigation); Dashboard initial load is no longer blocked on unused daily series computation.

## 2026-05-29 — FEAT: Transactions page column filters (portfolio / symbol / date)

### Added
- **Transactions filter bar** — filter the full transaction dataset (not just the visible page) by portfolio, symbol (searchable multi-select), and date (Earlier than / Later than / Between). Active filter chips + Clear filters; filters reset to page 1 and are preserved across pagination.
- `GET /api/v1/transactions` query params: `symbols` (comma-separated, case-insensitive), `date_from`, `date_to`, plus `date_after` / `date_before` aliases. Existing `asset_symbol` and scope params unchanged.
- `GET /api/v1/transactions/filter-options` — distinct portfolios / symbols / types / date bounds for the current scope.
- Frontend `TransactionFilterBar` component (+ CSS); `fetchTransactionFilterOptions` and `filters` arg on `fetchTransactions` in `api.js`.

### Changed
- `transactions/services.py` — `list_transactions` accepts `symbols` / `date_from` / `date_to` (applied before pagination); new `get_transaction_filter_options`.
- `transactions/views.py` — date format / range validation returns `400`; new `TransactionFilterOptionsView`; route registered in `api/urls.py`.

### Tests
- `backend/tests/test_transaction_filters_api.py` — symbol/date/portfolio filters, pagination ordering, `400` validation, MF scheme code, filter-options scoping.
- `frontend/src/pages/Transactions.test.jsx` — filter controls, per-filter API params, page reset, pagination preservation, clear, chips.

## 2026-05-28 — FIX-2: All Portfolios summary aggregation (mixed currency / MF)

### Fixed
- **`portfolio_scope=all` under-counted headline totals** when active portfolios mixed EUR stocks and INR mutual funds — stock EUR and MF INR were merged before FX alignment, then treated as one base currency
- All Portfolios `current_value` / `total_invested` / P/L fields now equal the sum of individual active portfolio summaries in the requested `display_currency`

### Changed
- `portfolios/summary_service.py` — `_build_all_active_portfolio_summary()` aggregates per-portfolio `_build_single_portfolio_summary()` results; single-portfolio path unchanged
- All-scope response `base_currency` set to `display_currency`; `fx_status` combined from child summaries; warnings prefixed with portfolio name

### Added
- `backend/tests/test_portfolio_summary_all_scope_aggregation.py` — mixed stock/MF, INR display, inactive exclusion, fx_status, monetary field sums

## 2026-05-28 — FIX-1: Dashboard display-currency flicker and stale API responses

### Fixed
- **Dashboard currency flicker** — `PortfolioProvider` no longer fires scoped API calls before `GET /settings` completes; `apiQuery` is `null` until `settingsLoaded`
- **Stale summary/performance overwrite** — Dashboard uses monotonic request IDs so older in-flight responses are ignored when `apiQuery` changes

### Changed
- `portfolioContext.jsx` — `settingsLoaded`, `selectedDisplayCurrency` starts `null`, optional `initialDisplayCurrency` for test harnesses with `disableFetch`
- `Dashboard.jsx` — waits for settings readiness; sequence guards on summary and performance effects
- `Layout.jsx` — display currency selector disabled until settings load

### Added
- Frontend tests: `portfolioContext.test.jsx`, stale-response and settings-delay cases in `Dashboard.test.jsx`, sidebar currency tests in `Layout.test.jsx`

## 2026-05-28 — SYNC-1: Incremental sync correctness and benchmark backfill parity

### Fixed
- **Benchmark sync** — same start-date rules as stock sync: warm cache → latest index date + 1; backfill when earliest non-MF transaction anchor predates first cached index row
- **Benchmark anchor** — uses `earliest_stock_transaction_date()` (excludes mutual fund buys) instead of global `earliest_transaction_date()`

### Added
- `earliest_stock_transaction_date()` in `market_data/services/symbols.py`
- Benchmark warm-cache, backfill, anchor, and combined `sync_all_market_data` incremental tests in `test_market_data_sync.py`

### Changed
- Docs: `workflows.md`, `current-state.md`, `database.md`, `api-design.md` — refresh / incremental sync behavior

### Notes
- Stock, FX, and MF NAV sync behavior unchanged in this phase
- MF scheme codes remain excluded from yfinance stock sync

## 2026-05-28 — Dashboard KPI overflow for large INR amounts

### Fixed
- **MetricCard / CurrencyValue** — fluid `clamp()` typography, `nowrap`, grid `min-width: 0`, and ellipsis fallback so large INR KPI values stay inside card bounds
- **CurrencyValue** — `title` attribute carries full formatted amount for hover when truncated

### Added
- Frontend tests: `ui.test.jsx`, `Dashboard.test.jsx`

## 2026-05-28 — Stock price sync excludes mutual fund scheme codes

### Fixed
- **`make refresh` / `sync_market_data`** — stock/yfinance price sync no longer collects AMFI scheme codes from mutual fund transactions; MF NAV sync continues to handle those codes separately via AMFI
- **`stock_transaction_symbols()`** in `market_data/services/symbols.py` — excludes transactions with `MutualFundTransactionDetail` and symbols registered as `AssetType.MUTUAL_FUND`

### Added
- Regression tests in `test_market_data_sync.py` — stock symbol collection, stock sync, and combined `sync_all_market_data` routing

### Notes
- Fixes yfinance 404 / “possibly delisted” warnings for numeric MF scheme codes (e.g. 119062) during `make refresh`
- Benchmark, FX, and MF NAV sync unchanged

## 2026-05-27 — LAN / iPad access via Vite (port 5173)

### Changed
- **Vite** — `server.host: true` in `vite.config.js`; `make frontend` / `make dev` pass `--host 0.0.0.0`
- **Docs** — iPad/home LAN section in `workflows.md`, `README.md`; `.env.example` notes for empty `VITE_API_BASE_URL`

### Notes
- iPad opens `http://<mac-lan-ip>:5173` only; `/api` proxied to Django on the Mac (no CORS or `ALLOWED_HOSTS` LAN IP required for that path)

## 2026-05-27 — Makefile: `make refresh` includes mutual fund NAVs

### Changed
- **Makefile** — removed duplicate sync targets that bypassed `.env` / `setup-backend`; `make refresh` and `make sync-market-data` run `sync_market_data` (stocks, benchmarks, FX, mutual fund NAVs) with clear echo output
- **`make sync-mutual-fund-navs`** — runs `manage.py sync_mutual_fund_navs`
- **`sync_market_data` command** — WARNING styling when `mutual_funds_failed > 0` (failures visible in stdout)
- Docs: `workflows.md`, `README.md`, `current-state.md`

### Notes
- Backend `sync_all_market_data()` already included MF NAV sync by default (MF-9); Makefile now documents and routes through that single command
- Opt out: `python manage.py sync_market_data --skip-mutual-funds`

## 2026-05-27 — MF-11b: Mutual fund CSV import guidance (frontend)

### Added
- **Transactions** expandable “Supported CSV formats” panel — stock vs mutual fund column lists, import rules, inline MF example
- **Download sample MF CSV** — client-generated template (`csvImportGuidance.js`); no backend or NAV logic
- Frontend tests: `Transactions.test.jsx` (guidance, download button, import button unchanged), `csvImportGuidance.test.js`

### Changed
- Transactions import info banner — stock split/SWAP note retained; MF format details moved to expandable panel
- Docs: `current-state.md`, `frontend-design.md`, `page-layouts.md`

### Notes
- Backend MF CSV import unchanged (MF-11a)
- No stock sample CSV download in this phase

## 2026-05-27 — MF-11a: Mutual fund CSV import (backend)

### Added
- **Mutual fund CSV import** via existing `POST /api/v1/transactions/import-csv`
- Header detection: `Scheme Code` + `Folio Number` → MF format; stock CSV unchanged
- `parse_mutual_fund_transaction_csv`, `parse_import_csv` in `transactions/csv_import.py`
- MF rows routed to `create_mutual_fund_transaction()` (Asset, Profile, Folio, detail upsert)
- Cached DB NAV verification on import — no external AMFI/MFAPI calls
- `backend/tests/test_mutual_fund_csv_import.py` — 16 tests

### Changed
- `import_transactions_from_csv` branches on detected CSV format (stock vs MF)
- Docs: `api-design.md`, `mutual-funds.md`, `current-state.md`

### Notes
- Mixed stock + MF columns in one file → header validation error (not supported in MF-11a)
- Stock CSV import behavior and tests unchanged
- No frontend changes in this phase

## 2026-05-27 — Portfolio CRUD UI + bulk transaction assignment

### Added
- **Settings → Portfolios:** create, edit (name/description/base currency), deactivate non-default portfolios; max 5 active enforced in UI; backend validation errors displayed
- **`portfolioContext.reloadPortfolios()`** and **`selectPortfolio()`** — sidebar Portfolio View updates after portfolio changes; new portfolio auto-selected after create
- **Transactions bulk assign:** row checkboxes, select-all on page, toolbar to move selected transactions to a real portfolio via sequential full PUT (`buildTransactionUpdatePayload`)
- `frontend/src/utils/transactionPayload.js` — shared PUT payload builders for stock, MF, and STOCK_SPLIT reassignment
- Frontend tests: Settings portfolio CRUD, Layout selector refresh, Transactions bulk assign (including partial failure and split fields)

### Changed
- `Transactions.jsx` — selection state, bulk toolbar, assign flow
- `Settings.jsx` — Portfolios section with `PortfolioManagement` component
- Docs: `current-state.md`, `frontend-design.md`, `page-layouts.md`

### Notes
- **All Portfolios** remains virtual; cannot receive transactions directly
- Default Portfolio cannot be deactivated from UI
- No backend changes; no new bulk API endpoint

## 2026-05-27 — FX sync backfill for coverage gaps

### Fixed
- `sync_fx_rates` / `sync_fx_pair` backfill from earliest required valuation date when cached `FXRate` rows start later (GOOG USD prices from 2022-05-02 with USD→EUR FX from 2022-12-20 only → summary `portfolio_value: null`, `fx_status: fx_unavailable`)
- `earliest_required_fx_date` derives required start from transaction dates, cached stock price dates, and implied currency pairs (price→holding, price→display, holding→display)
- Incremental FX sync (latest cached date + 1) preserved when cache already covers from required inception

### Added
- `resolve_fx_sync_start_date`, `_earliest_fx_date`, `earliest_required_fx_date` in `fx/services.py`
- Backfill and summary integration tests in `test_fx_sync.py`

### Notes
- Read APIs unchanged (DB-only); 7-day FX fill on reads preserved; no live transaction data modified
- Backend: 393 pytest tests pass

## 2026-05-27 — Stock price sync backfill for coverage gaps

### Fixed
- `sync_prices` / `sync_one_stock_symbol` backfills from earliest transaction date when cached `HistoricalPrice` starts after first transaction (GOOG BUY 2022-05-02 with prices from 2022-12-23 only → summary `portfolio_value: 0` while `invested_amount > 0`)
- Incremental sync (latest cached date + 1) preserved when cache already covers from transaction inception

### Added
- `resolve_stock_sync_start_date` in `market_data/services/price_sync.py`
- Backfill regression tests in `test_market_data_sync.py`

### Notes
- Read APIs unchanged (DB-only); no live transaction data modified
- Backend: 385 pytest tests pass

## 2026-05-27 — Fix split-adjusted value history valuation

### Fixed
- Summary and performance value timeseries now consistently pair cached split-adjusted historical prices with split-adjusted transaction quantities (`build_split_adjusted_lot_snapshots` in `finance/fifo.py`)
- Prevents GOOG-style dashboards showing ~95% artificial loss on split dates when yfinance-adjusted prices were multiplied by unadjusted share counts
- Performance `value`, `cumulative_return`, and `twror` inherit the corrected value series; `STOCK_SPLIT` rows remain excluded from external cash-flow calculations

### Added
- `backend/tests/test_stock_split_valuation_api.py` — GOOG-like regression tests (summary, performance metrics, symbol/date isolation, missing price/FX, no yfinance on reads)
- Domain test for `build_split_adjusted_lot_snapshots` in `test_finance_domain.py`

### Changed
- `portfolios/summary_service.py` — uses shared finance timeline builder; holdings path relies on FIFO internal split adjustment (no double-apply)

### Notes
- No live transaction data modified; adjustment is in-memory at read time only
- No schema migrations; response shapes unchanged

## 2026-05-27 — Data safety guardrails

### Added
- `docs/data-safety.md` — incident summary, safe debugging, backup/restore, forbidden commands
- `make backup-db` — timestamped `pg_dump` to `backups/` via `kpulla6_postgres`
- `make db-safety-check` — DB name, transaction/portfolio/historical_price counts, last 5 transactions

### Changed
- `AGENTS.md` — mandatory data-safety rules for agents (no live DB deletes, backup before destructive ops, SQLite for ad-hoc work)
- `docs/workflows.md` — backup/safety-check bookends for data-sensitive phases; links to data-safety doc
- `.gitignore` — ignore `backups/` (local SQL dumps)

### Notes
- No application code, models, migrations, or API behavior changed
- Root cause of May 2026 transaction loss: ad-hoc script `Transaction.objects.filter(portfolio=…).delete()` on dev Postgres during split debugging

## 2026-05-26 — Phase MF-10: Live mutual fund NAV provider

### Added
- `market_data/providers/amfi_nav_parser.py` — MFAPI JSON/date/NAV parsing (Decimal, INR)
- Live `AmfiNavProvider` via MFAPI (`https://api.mfapi.in`) with injectable `http_get`
- `backend/tests/test_amfi_nav_provider.py` — 20 tests (parser, provider, sync, API; mocked HTTP)

### Changed
- `market_data/providers/mutual_fund_nav_provider.py` — live fetch for latest NAV and date-range history
- Docs: `api-design.md`, `database.md`, `current-state.md`, `decisions.md`, `mutual-funds.md`

### Notes
- External NAV calls only in sync paths; read APIs unchanged (DB-only)
- No new Python dependencies (stdlib `urllib`)
- All tests mock HTTP — no real network in CI
- Backend: 371 pytest tests pass

## 2026-05-26 — Phase MF-9: Mutual fund NAV refresh API and combined sync

### Added
- `POST /api/v1/nav/refresh` — manual MF NAV sync; optional `scheme_codes`; synced/skipped/failed response
- `market_data/nav_refresh.py` — refresh payload helpers
- `backend/tests/test_mutual_fund_nav_refresh_api.py` — 11 tests

### Changed
- `market_data/services/market_data_sync.py` — includes `sync_mutual_fund_navs` by default
- `POST /api/v1/portfolio/force-sync` — extended response with MF counts and warnings
- `sync_market_data` command — `--skip-mutual-funds`; output includes MF stats
- `Makefile` `refresh` / `sync-market-data` — uses combined `sync_market_data` command
- Settings page — Data & sync explainer (no new external calls from frontend)
- Docs: `api-design.md`, `database.md`, `current-state.md`, `decisions.md`, `mutual-funds.md`

### Notes
- Stock `POST /api/v1/prices/refresh` unchanged
- Read APIs still DB-only for NAV
- `AmfiNavProvider` placeholder unchanged
- Backend: 351 pytest tests pass

## 2026-05-26 — Phase MF-8: Frontend mutual fund transactions

### Added
- `TransactionModal` asset type selector — Stock (default) and Mutual fund modes
- MF form fields mapped to backend API (`scheme_code`, `folio_number`, `nav_date`, etc.)
- Transactions table: scheme/folio display, units/NAV columns, calm NAV verification badge
- `frontend/src/utils/transactionDisplay.js` — display helpers (no finance math)
- Frontend tests: MF create/edit/display in `TransactionModal.test.jsx`, `Transactions.test.jsx`, `transactionDisplay.test.js`

### Changed
- `frontend/src/pages/Assets.jsx` — safe MF holding labels (scheme name, folio, `holding_key`)
- `frontend/src/api.js` — field-level validation error messages from backend
- `StatusBadge` — `verified` / `nav_warning` variants for NAV status
- Docs: `frontend-design.md`, `current-state.md`, `mutual-funds.md`

### Notes
- Stock transaction form and CSV import unchanged
- No frontend external NAV/AMFI calls
- Backend contracts unchanged

## 2026-05-26 — Phase MF-7: Mutual fund classification

### Added
- `finance/mutual_fund_classification.py` — conservative metadata inference
- `market_data/mutual_fund_classification_bridge.py` — Asset/profile bridge + upsert helper
- MF holdings/asset detail fields: `primary_asset_class`, `classification_source`, `classification_notes`
- `PrimaryAssetClass.UNKNOWN` choice on `Asset`
- `backend/tests/test_mutual_fund_classification.py` — 16 tests

### Changed
- `portfolios/holdings_service.py`, `holdings_views.py` — MF classification on read
- `transactions/mutual_fund_services.py` — infer class on create/update when not explicit
- Docs: `api-design.md`, `database.md`, `current-state.md`, `decisions.md`

### Notes
- Hybrid → HYBRID, not EQUITY; stock rows unchanged
- No external API in classification
- Backend: 340 pytest tests pass

## 2026-05-26 — Phase MF-6: Mutual fund NAV validation

### Added
- `transactions/mf_nav_validation.py` — `verify_mutual_fund_nav_inputs` (cached NAV + market value tolerances)
- `NavVerificationStatus`: `VERIFIED`, `NAV_MISSING`, `NAV_MISMATCH`, `VALUE_MISMATCH`, `WARNING_ACCEPTED`
- `backend/tests/test_mutual_fund_nav_validation.py` — 11 tests

### Changed
- `transactions/mutual_fund_services.py` — MF-6 validation on create/update (replaces ratio-based MF-3 check)
- `backend/tests/test_mutual_fund_transactions_api.py` — `VERIFIED` expectation
- Docs: `api-design.md`, `database.md`, `current-state.md`, `decisions.md`

### Notes
- Mismatch saves with status/message; structural errors still 400
- No external NAV provider on transaction write/read
- Backend: 324 pytest tests pass

## 2026-05-26 — Phase MF-5: Mutual fund summary and performance

### Added
- Summary and performance include MF positions (cached NAV, forward-fill, INR FX conversion)
- `finance/mutual_fund_cashflows.py` — `merge_portfolio_xirr` with MF `investment_date` / `paid_value`
- `market_data/nav_repository.py` — `list_mutual_fund_navs_for_schemes`, `latest_mutual_fund_navs_by_scheme`
- `backend/tests/test_mutual_fund_summary_performance_api.py` — 14 tests

### Changed
- `portfolios/summary_service.py` — MF holdings, timeseries merge, combined XIRR
- `portfolios/performance_service.py` — MF external flows and timeseries via `transactions_by_mf_holding`
- Docs: `api-design.md`, `database.md`, `current-state.md`, `decisions.md`

### Notes
- Stock summary/performance unchanged when no MF transactions
- No external NAV provider on summary/performance reads
- Backend: 313 pytest tests pass; frontend: 79 vitest tests pass

## 2026-05-26 — Phase MF-4: Mutual fund holdings and asset detail

### Added
- `GET /api/v1/portfolio/holdings` — MF rows grouped by `scheme_code` + `folio_number`; `holding_key`, `latest_nav`, `nav_status`, `units`
- `GET /api/v1/portfolio/assets/{scheme_code}?folio_number=...` — folio-scoped MF asset detail with MF transaction fields
- `backend/tests/test_mutual_fund_holdings_api.py` — 14 tests

### Changed
- `portfolios/holdings_service.py` — separate stock vs MF paths; DB-only NAV via `latest_nav_for_asset`
- `portfolios/holdings_views.py` — `folio_number` query param; MF response fields on asset detail
- Docs: `api-design.md`, `database.md`, `current-state.md`, `decisions.md`

### Notes
- Stock holdings and asset detail behavior unchanged; existing holdings/summary/performance tests pass
- No external NAV provider on holdings/asset detail reads
- Summary/performance MF integration deferred to MF-5
- Backend: 299 pytest tests pass

## 2026-05-26 — Phase MF-3: Mutual fund transaction API

### Added
- `POST/PUT /api/v1/transactions` with `asset_type=MUTUAL_FUND` — BUY/SELL, scheme/folio/dual dates/NAV/units/values
- `transactions/mutual_fund_services.py` — validation, Asset/Profile/Folio upsert, atomic create/update
- `MutualFundTransactionWriteSerializer`; MF fields on `TransactionSerializer` read output
- `backend/tests/test_mutual_fund_transactions_api.py` — 16 tests

### Changed
- `transactions/views.py` — route MF vs stock create/update
- `transactions/services.py` — prefetch MF detail on list/get
- Docs: `api-design.md`, `database.md`, `current-state.md`, `decisions.md`

### Notes
- Stock transaction API unchanged for non-MF requests
- No external NAV provider on transaction read/write; optional cached NAV status only
- Holdings/summary/performance/frontend not wired
- Backend: 285 pytest tests pass; frontend: 79 vitest tests pass

## 2026-05-26 — Phase MF-2: Mutual fund NAV cache and sync foundation

### Added
- `market_data/providers/mutual_fund_nav_provider.py` — `NavPoint`, `MutualFundNavProvider`, `AmfiNavProvider` (placeholder)
- `market_data/services/mutual_fund_nav_sync.py` — incremental idempotent NAV upsert to `HistoricalPrice`
- `market_data/nav_lookup.py` — `latest_nav_for_asset`, `NavLookupResult` (DB only)
- `market_data/nav_repository.py` — `list_mutual_fund_navs_in_range` (DB only)
- Management command: `sync_mutual_fund_navs` with optional `--scheme-code`
- `backend/tests/test_mutual_fund_nav_sync.py` — 12 tests

### Notes
- No read API or holdings/summary/performance integration; no frontend changes
- `AmfiNavProvider` does not call live AMFI in MF-2; inject mock/real provider at sync time
- `POST /api/v1/nav/refresh` and `sync_market_data` MF wiring deferred
- Backend: 269 pytest tests pass; frontend: 79 vitest tests pass

## 2026-05-26 — Phase MF-1: Mutual fund schema foundation

### Added
- `market_data.models.Asset`, `MutualFundProfile`, `PrimaryAssetClass`; `AssetType.MUTUAL_FUND`
- `transactions.models.Folio`, `MutualFundTransactionDetail`, `NavVerificationStatus`
- Nullable `HistoricalPrice.asset` FK (non-breaking)
- Migrations: `market_data/0002_mutual_fund_schema`, `transactions/0002_mutual_fund_schema`
- `backend/tests/test_models_mutual_funds.py` — 12 model tests

### Changed
- `HistoricalPrice.asset_type` max_length 8 → 16 (supports `MUTUAL_FUND`)
- `docs/database.md`, `docs/current-state.md`, `docs/decisions.md`

### Notes
- Stock, FX, benchmark, holdings, summary, performance, and transaction APIs unchanged
- MF transaction detail not wired to CRUD APIs yet (MF-3)
- Backend: 257 pytest tests pass; frontend: 79 vitest tests pass

## 2026-05-26 — Phase MF-0: Indian Mutual Funds design documentation

### Added
- `docs/mutual-funds.md` — purpose, MVP scope, target data model (`Asset`, `MutualFundProfile`, folio strategy, transaction details), NAV cache/validation/sync, holdings grouping, summary/performance impact, classification, frontend impact, phased plan MF-1–MF-9, risks, open questions

### Changed
- `docs/database.md` — planned MF tables and `HistoricalPrice`/`AssetType` extensions (marked not implemented)
- `docs/api-design.md` — planned MF transaction, holdings, sync, and read-path contracts (marked not implemented)
- `docs/current-state.md` — Planned / MF-0 section

### Notes
- Documentation only; no backend runtime code, migrations, frontend, or test changes
- Preserves existing stock, FX, benchmark, holdings, summary, performance, and transaction behavior
- Read APIs must use cached DB NAV/prices only — no external AMFI calls on dashboard/holdings reads

## 2026-05-25 — Page layout governance documentation

### Added
- `docs/page-layouts.md` — source of truth for per-page layout; change process and ownership table
- Cross-reference from `docs/frontend-design.md`

### Notes
- Documentation only; no app code changes

## 2026-05-25 — Dev stack stop commands

### Added
- Makefile targets: `ports`, `stop-backend`, `stop-frontend`, `stop-dev`, `stop-all`, `clean-dev`
- Configurable `BACKEND_PORT` and `FRONTEND_PORT` for dev server start/stop

### Notes
- `stop-all` uses `docker compose stop postgres` (no volume removal)
- Documented in `docs/workflows.md` and `README.md`

## 2026-05-25 — Phase 8B: Legacy CSS alias removal

### Changed
- **Tokens:** removed legacy alias block from `frontend/src/index.css`; canonical Institutional Slate tokens only
- **Docs:** frontend design migration marked complete

### Notes
- No app behavior changes; `chartTheme.js` unchanged (Recharts hex mirrors); `DataTable` still deferred

## 2026-05-25 — Phase 7B: Frontend cleanup

### Changed
- **TransactionModal:** canonical Institutional Slate tokens, Slate overlay, modal-local form styles, error styling, `Button` for Cancel/Save
- **Shared styles:** transaction type badges (`.ui-txn-type`) in `ui.css`; used on Transactions and Asset Detail
- **Dead CSS removed:** unused globals from `index.css`; unused `.needs-review-banner` from modal CSS

### Notes
- Legacy alias block in `index.css` retained for Phase 8; `DataTable` still deferred

## 2026-05-25 — Phase 6: Transactions page polish

### Changed
- **Transactions:** `PageHeader` with record count and Add/Import actions; `LoadingState` / `ErrorState` / `EmptyState`; CSV import feedback via `WarningBanner`
- Table uses Institutional Slate styling, type badges (BUY/SELL/DIVIDEND/STOCK_SPLIT), `CurrencyValue`, and `Button` edit/delete controls

### Notes
- Transaction CRUD, CSV import API, pagination params, modal, and line-total display semantics unchanged; `DataTable` still deferred

## 2026-05-25 — Phase 5B: Assets allocation chart and closed holdings polish

### Changed
- **Assets:** allocation pie chart wrapped in `ChartCard` with Institutional Slate colors from `chartTheme.js`, Dashboard-aligned tooltip/legend, and responsive table-primary layout (~35% chart width on desktop)
- Previous holdings section uses `SectionCard` + `Button` toggle; legacy chart CSS and neon pie colors removed

### Notes
- Holdings fetch, sorting, row navigation, chart data filtering, and closed-holdings logic unchanged; `DataTable` still deferred

## 2026-05-25 — Phase 5A: Assets page structure and holdings table

### Changed
- **Assets:** `PageHeader` with portfolio/currency subtitle; `LoadingState` / `ErrorState`; FX warning via `WarningBanner`
- Holdings table uses Institutional Slate styling, `StatusBadge`, `CurrencyValue`, `PercentValue`; avg cost from `avg_cost_per_share` when present
- Empty holdings and chart unavailable states use `EmptyState`; closed-holdings toggle restyled

### Notes
- `fetchHoldings`, sorting, row navigation, and allocation chart data unchanged; chart color polish deferred to Phase 5B

## 2026-05-25 — Phase 4: Asset Detail Metric Sheet migration

### Changed
- **Asset Detail:** Metric Sheet layout with `PageHeader` (symbol title, Assets breadcrumb, portfolio/currency subtitle), hero KPI row (`MetricCard` + `CurrencyValue` / `PercentValue`), grouped `SectionCard` sections (position, market, data quality, transactions), `StatusBadge` for holding/price/FX status, `WarningBanner` for API warnings, `LoadingState` / `ErrorState` / `EmptyState`
- Transaction table styling improved with type badges and right-aligned numeric columns

### Notes
- `fetchAssetDetails` and API params unchanged; no client-side finance calculations
- Assets list and other pages unchanged; `DataTable` deferred

## 2026-05-25 — Phase 3B: Dashboard chart container and theme

### Added
- `ChartCard` and `SegmentedControl` UI primitives with tests
- `frontend/src/components/charts/chartTheme.js` — centralized Recharts colors and styles

### Changed
- **Dashboard:** performance chart wrapped in `ChartCard`; metric and range controls use `SegmentedControl`; benchmark select styled via CSS class
- Chart empty state uses `EmptyState`; loading/benchmark warnings remain `WarningBanner`
- Recharts grid, axis, tooltip, and series colors use Institutional Slate palette
- “Invested vs Current” bar chart demoted to compact secondary `ChartCard`

### Notes
- API fetch params, `mergeComparisonSeries`, and chart data semantics unchanged
- Assets, other pages unchanged

## 2026-05-25 — Phase 3A: Dashboard structure, states, and KPI cards

### Changed
- **Dashboard:** `PageHeader`, `MetricCard`, `CurrencyValue`, `PercentValue`, `LoadingState`, `ErrorState`, and `WarningBanner` replace raw header, KPI cards, loading/error, and FX/chart warnings
- KPI row shows Current Value (hero), Total Invested, Total P/L, XIRR, plus Realized/Unrealized P/L when present in summary API
- Chart controls, Recharts logic, and Invested vs Current bar chart unchanged

### Notes
- No API, fetch params, or finance calculation changes
- Chart theme, SegmentedControl, and ChartCard deferred to Phase 3B+

## 2026-05-25 — Phase 2: App shell / sidebar polish

### Changed
- **Layout:** Institutional Slate sidebar with brand area, navigation, bottom context controls, and cached-data footer note
- Active nav uses accent left border and raised surface (replaces inverted high-contrast style)
- Portfolio and display currency selectors restyled with focus rings and custom chevron; logic unchanged
- Main content area uses consistent padding and surface separation from sidebar
- Responsive stacking below 900px; compact nav grid on very narrow screens
- Portfolio load warning uses `WarningBanner` primitive

### Notes
- Routing, `portfolioContext`, API calls, and page content unchanged
- Dashboard, Assets, AssetDetail, Transactions page markup unchanged

## 2026-05-25 — Phase 1: UI primitive components

### Added
- Reusable UI primitives in `frontend/src/components/ui/`: Button, PageHeader, MetricCard, SectionCard, StatusBadge, WarningBanner, EmptyState, LoadingState, ErrorState, CurrencyValue, PercentValue
- Shared `ui.css` styled with Institutional Slate tokens; barrel export via `index.js`
- Vitest/RTL tests for UI primitives (`ui.test.jsx`)

### Changed
- **Settings page:** uses PageHeader, SectionCard, Button, LoadingState, ErrorState, and WarningBanner (form behavior and API calls unchanged)
- `docs/frontend-design.md` — component catalog updated with implemented APIs

### Notes
- Dashboard, Assets, AssetDetail, and Transactions unchanged
- No finance calculations, API, or backend changes

## 2026-05-19 — Assets page fixes (post Phase 11)

### Fixed
- **Holdings price lookup:** converts cached `HistoricalPrice` from stored currency (e.g. USD) into each asset's transaction currency via cached FX — same pattern as summary service
- **`fx_status` false positive:** no longer reports `fx_unavailable` when `display_currency` matches holding currency but prices are stored in USD
- **Oversold false positives:** `detect_oversell` now passes `STOCK_SPLIT` rows into split adjustment (ANET/TSLA-style 1:N splits no longer flagged)
- **Assets UI:** allocation chart empty state when all `current_value` are zero; chart CSS; price-missing message (no polling/"fetching"); FX warning only when display currency differs from holdings

### Tests
- Backend: USD→EUR price conversion, FX ok with matching display currency, split-adjusted oversell, price missing without FX
- Frontend: chart render/empty state, FX warning gating, oversold row, price-missing wording

## 2026-05-19 — Phase 11: React frontend integration

### Added
- Full React UI ported from KPulla5 patterns: Layout, Dashboard, Assets, AssetDetail, Transactions, Settings
- `portfolioContext.jsx`, centralized `api.js` with `VITE_API_BASE_URL`
- Vitest/RTL tests (API client, layout, dashboard, assets, transactions, settings)
- `make test-frontend`; `make test` runs backend + frontend

### Notes
- No finance, FX, or benchmark calculations in the browser
- Dev: Vite proxies `/api` to Django when `VITE_API_BASE_URL` is empty

## 2026-05-19 — Phase 10: Portfolio performance API

### Added
- `GET /api/v1/portfolio/performance` — `value`, `cumulative_return`, `twror`, `range`, optional benchmark
- `portfolios/performance_service.py`, `portfolios/performance_views.py`, `portfolios/dates.py`
- `finance/performance_range.py`, `finance/benchmarks.py`
- `market_data/price_repository.list_index_prices_in_range`

### Tests
- `backend/tests/test_portfolio_performance_api.py`
- `backend/tests/test_performance_range.py`, `backend/tests/test_benchmarks_finance.py`

### Not included
- Frontend performance charts, automatic background scheduler

## 2026-05-19 — Phase 9: Portfolio summary API

### Added
- `GET /api/v1/portfolio/summary` — FIFO metrics, XIRR, optional timeseries, display currency
- `portfolios/summary_service.py`, `portfolios/summary_views.py`
- `market_data/price_repository.py` — bulk historical / latest price queries
- `fx/lookup.convert_amount_with_fill`, `load_fx_rate_maps`, `fx_lookup_from_maps`
- `finance/xirr.calculate_portfolio_xirr` — multi-asset portfolio XIRR

### Tests
- `backend/tests/test_portfolio_summary_api.py` (28 cases)

### Not included
- Performance/TWROR endpoint, benchmark overlay, frontend, auto-sync on read

## 2026-05-19 — Phase 8: Historical prices, FX cache, benchmark sync

### Added
- `POST /api/v1/prices/refresh`, `POST /api/v1/portfolio/force-sync`, `GET /api/v1/benchmarks/indices`
- `market_data/services/` (`price_sync`, `benchmark_sync`, `market_data_sync`)
- `market_data/providers/yfinance_provider.py` (mockable)
- `fx/lookup.py`, `fx/services.py`, `fx/providers/yfinance_fx.py`
- Commands: `sync_prices`, `sync_benchmarks`, `sync_fx_rates`, `sync_market_data`
- Makefile: `sync-prices`, `sync-benchmarks`, `sync-fx`, `sync-market-data`
- Dependencies: `yfinance`, `pandas`

### Tests
- `backend/tests/test_market_data_sync.py`, `backend/tests/test_fx_sync.py`

### Notes
- Manual API sync is synchronous (no Celery/RQ)
- Holdings/summary reads still do not call external market-data APIs

## 2026-05-19 — Phase 7: Holdings and asset detail APIs

### Added
- `GET /api/v1/portfolio/holdings` — FIFO metrics, XIRR, price_status, holding_status, oversell warnings
- `GET /api/v1/portfolio/assets/{asset_symbol}` — per-asset FIFO metrics + transaction history
- `portfolios/holdings_service.py`, `portfolios/holdings_views.py`, `market_data/price_lookup.py`, `finance/oversell.py`

### Tests
- `backend/tests/test_holdings_api.py` (30 cases)

### Not included
- Summary/performance APIs, price/FX sync, frontend

## 2026-05-19 — Phase 6: Finance domain layer

### Added
- `backend/finance/` — `types`, `splits`, `fifo`, `xirr`, `twror` (framework-independent)
- `transactions/finance_adapter.py` — Django Transaction → finance DTO
- Dependency: `pyxirr`

### Tests
- `backend/tests/test_finance_domain.py` — FIFO, splits, XIRR, TWROR
- `backend/tests/test_finance_adapter.py`

### Not included
- Holdings/summary/performance APIs, sync, frontend

## 2026-05-19 — Phase 5 assumptions closed (pre–Phase 6)

### Docs
- `docs/api-design.md` — Phase 5 closed assumptions table (direct `STOCK_SPLIT`, `SWAP`, currency, 404, UTF-8/MIME)
- `docs/current-state.md` — Phase 5 marked closed for Phase 6
- `docs/database.md` — split `currency` note

### Tests
- `test_csv_import_api.py` — direct split EUR/`quantity`/`price_per_share`; currency in `Price/Share` rejected; import `portfolio_id` 404 shape

## 2026-05-19 — Phase 5: CSV import and stock splits

### Added
- `POST /api/v1/transactions/import-csv` — multipart upload, optional `portfolio_id`, all-or-nothing import
- `transactions/csv_import.py` — CSV parsing, SWAP→`STOCK_SPLIT`, direct `STOCK_SPLIT` rows
- `import_transactions_from_csv` in `transactions/services.py` (atomic DB transaction)

### Tests
- `backend/tests/test_csv_import_api.py` — import success/validation, SWAP pairs, all-or-nothing

### Docs updated
- `docs/api-design.md`, `docs/architecture.md`, `docs/current-state.md`, `docs/database.md`

### Not included
- Holdings/summary/performance, XIRR/TWROR, price/FX/benchmark sync, frontend

## 2026-05-19 — Phase 4 contracts documented and tested

### Added
- Explicit Phase 4 behavioral contracts in `docs/api-design.md` and `docs/current-state.md`
- Tests: PUT preserves portfolio when `portfolio_id` omitted; transaction hard delete vs portfolio soft delete

### Docs updated
- `docs/database.md` — split fields; hard vs soft DELETE semantics

## 2026-05-19 — Phase 4: Transaction CRUD APIs

### Added
- `GET/POST /api/v1/transactions` — pagination, portfolio scope, asset filter
- `PUT/DELETE /api/v1/transactions/{id}`
- `portfolios/scope.py` — portfolio scope resolution
- `transactions/services.py`, serializers, views

### Tests
- `backend/tests/test_transactions_api.py`

### Docs updated
- `docs/api-design.md`, `docs/architecture.md`, `docs/current-state.md`

### Not included
- CSV import, market price validation, sync, analytics, frontend

## 2026-05-19 — Phase 3: Settings and Portfolios APIs

### Added
- `GET/PUT /api/v1/settings` — singleton AppSettings, display currency validation
- `GET/POST/PUT/DELETE /api/v1/portfolios` — active list, create, update, soft deactivate
- `portfolios/services.py`, `settings_app/services.py` with DRF serializers/views

### Tests
- `backend/tests/test_settings_api.py`
- `backend/tests/test_portfolios_api.py`

### Docs updated
- `docs/api-design.md`, `docs/architecture.md`, `docs/current-state.md`

### Not included
- Transactions, analytics, sync, frontend

## 2026-05-19 — Phase 2: Django models, migrations, seed

### Added
- Models: `Portfolio`, `Transaction`, `HistoricalPrice`, `FXRate`, `BenchmarkIndexConfig`, `AppSettings`
- Initial migrations per app (`0001_initial.py`)
- `manage.py seed_initial_data` — Default Portfolio, AppSettings (`pk=1`), five benchmark indices
- `make seed`, `make bootstrap` (db + migrate + seed)
- `portfolios/constants.py` — default/virtual portfolio names

### Tests
- `backend/tests/test_models_phase2.py` — seed idempotency, uniqueness, portfolio FK, virtual portfolio guard

### Docs updated
- `docs/database.md`, `docs/architecture.md`, `docs/current-state.md`

### Not included
- REST APIs, finance calculations, sync workers, frontend features

## 2026-05-19 — Initial foundation (Django + DRF + React + Docker PostgreSQL)

### Added
- KPulla6 project structure separate from KPulla5
- `docker-compose.yml` — PostgreSQL 16 (`postgres` service)
- `Makefile` — `db`, `db-stop`, `db-logs`, `db-shell`, `backend`, `frontend`, `migrate`, `test`, `dev`
- Django project (`backend/config/`) with DRF
- Django apps: `portfolios`, `transactions`, `market_data`, `fx`, `analytics`, `settings_app`
- `backend/finance/` package placeholder for framework-independent logic
- `GET /api/v1/health` endpoint
- `.env.example` for PostgreSQL and Django settings
- React + Vite frontend scaffold with API proxy and health check UI
- `AGENTS.md` and docs adapted from KPulla5 for the new stack

### Tests
- Backend: `backend/tests/test_health.py`
- Frontend: `frontend/src/App.test.jsx`

### Docs updated
- `docs/current-state.md`, `docs/architecture.md`, `docs/api-design.md`, `docs/database.md`
- `docs/workflows.md`, `docs/decisions.md`, `docs/migration-readiness.md`, `docs/project-summary.md`

### Not included (by design)
- Business logic port (transactions, portfolios, analytics, sync)
- SQLAlchemy / FastAPI code copy
- Production secrets or data migration from KPulla5 SQLite

### Stock reference review (#115)

- Explicit date-scoped price-reference fetching reports outages and retry cooldowns.
- Statement-price exceptions require a reason and current revision, preserve the
  original comparison and execution price, and retain an audit record.

### Pending dashboard integration (#117)

- Allocation Preview displays backend-provided percentages only. Missing pending
  values no longer make known holdings appear to represent 100% of the portfolio.
- Combined pending purchase/redemption regression verifies summary, allocation
  history, contribution totals and receipt replacement against explicit amounts.
- Allocation History retains Pending as unavailable when its valuation evidence
  is missing, consistent with the preview and summary.
