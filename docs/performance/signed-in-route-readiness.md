# Signed-in route readiness

This page records a repeatable **local synthetic** signed-in readiness baseline for the six remaining routes after Dashboard, Assets, and Compare. It is measurement evidence, not an optimization or rollout.

**Related:** [dashboard-read-baseline.md](./dashboard-read-baseline.md) · [dashboard-data-provenance.md](./dashboard-data-provenance.md) · ticket `#176`

Hosted Cologne localhost and Ireland Direct remain **unverified**. Do not rank those environments from these numbers. The earlier hosted one-sample rows in the [2026-12-19 baseline](./dashboard-read-baseline.md#2026-12-19-signed-in-benchmark-after-153155) used a different machine, database, and data volume.

The corrected `#176-fix-1` run is the current local baseline. The original `#176` Date.now matrix is retained separately under the control checkout `.orchestration/runs/kpulla6-176/` and is not the corrected acceptance evidence. A still earlier matrix timed out Fixed Deposit Detail because the details probe used `innerText`; that probe-mismatch matrix is also retained and is not a reported baseline.

## Condition

| Item | Value |
|---|---|
| Source | isolated worktree `agent/176-signed-in-readiness` at `f67fbc21109b7cdcae0e00a13fb0db7fe83ba52b` |
| Frontend | production Vite build, `VITE_SAVED_DASHBOARD_PAIR` empty |
| Backend | same-process Django on `127.0.0.1:18196`, `DJANGO_TEST_USE_SQLITE=1`, SQLite `:memory:` |
| Frontend origin | `http://127.0.0.1:18197`, `/api` and `/accounts` proxied to the synthetic backend |
| Auth | signed-in synthetic user, All Portfolios / EUR |
| Viewport | 1440 × 900, `scrollY === 0` |
| Browser | unique named Bowser session per run (for example `signed-in-176-<stamp>`), Playwright Chromium headless |
| Saved Dashboard pair | off; no worktree `.env` |
| Clock | inert same-session browser page `performance.now()`, started immediately before fresh `goto` or warm in-app click |
| Gate | first full readiness conjunction `< 5.000` s using unrounded values |

Login and warm source-page settlement are outside the timed interval. Fresh visits are full-document navigations and include first production load/hydration. Warm visits use native `HTMLElement.click()` on a genuine in-app link or row so Playwright does not scroll the destination.

Dashboard, Assets list, and Compare are not timed results here. Asset Detail warms from Assets and Fixed Deposit Detail warms from the Fixed Deposits list only as untimed precursors.

The observer allows browser traffic only to the exact synthetic frontend origin and synthetic backend origin. Other localhost ports and external market-data hosts are aborted.

## Fixture

The runner seeds one cash-aware Default Portfolio, display EUR, and Dashboard default All Portfolios.

| Count / history | Value |
|---|---|
| Portfolios | 1 |
| Transactions | 2 (AAPL buy 2025-11-16, MSFT buy 2025-11-23) |
| Broker cash ledger entries | 3 |
| Bank accounts | 1 (`Ready176 Savings`, Synthetic Bank) |
| Fixed deposits | 1 (`FD-176-01`, invested 2025-11-16, matures 2027-11-16, quarterly) |
| Interest payments | 1 |
| Cached AAPL / MSFT prices | 411 each, 2025-11-06 through 2026-12-21 |
| Representative asset | AAPL |
| Representative FD | id `1`, account `FD-176-01` |

Genuine empty states for this fixture: Transactions review may show `No transactions require review.` after a successful review GET; Fixed Deposits pending payouts and discrepancies may be omitted after those GETs succeed; FD Detail final payout is omitted when that array is empty after the matching detail GET. All other required sections are nonempty.

No live Postgres, hosted session, or market-data provider call is used. Prices are inserted locally.

## Readiness

A sample is ready only when the real route, All Portfolios, EUR, expected entity, completed successful required API reads, and every default section below show authorized current data or the predeclared empty state. Shells, headings, placeholders, and network idle are not readiness. Loading copy, error states, failed GETs, login redirects, timeouts, invalid scoped queries, and `scrollY !== 0` fail the sample.

`lastDefaultReadyMs` is the timestamp of the first successful full conjunction. Per-section timestamps are diagnostic. The timeout is a fixed 20000 ms elapsed cap from before the measured action. Polling is 25 ms, plus clock-page and DOM-evaluation overhead of about 0.2–0.4 ms per clock read in this run.

| Route | Required rendered sections |
|---|---|
| `/transactions` | Header count, cash-aware note, settled filter portfolio option, ledger rows, completed review status, report-owned contribution coverage |
| `/cash` | Overview KPIs, cash-aware note, broker cash rows, bank cash rows, broker ledger rows |
| `/fixed-deposits` | Overview KPIs, current holdings row for `FD-176-01`, pending payouts and discrepancies genuine empty after those GETs, interest-report KPIs and a row |
| `/settings` | Display/tax form, Dashboard default All Portfolios, owned portfolio row, bank-account row, static data-sync copy |
| `/assets/AAPL` | AAPL All Portfolios · EUR KPIs, nonempty 1Y Metric Sheet cards, details cards, transaction history |
| `/fixed-deposits/1` | Matching FD overview, details identity, quarterly schedule, calculation card, final payout genuine empty after identity |

Fixed Deposit Detail identity uses `textContent`, because the details labels are uppercased in CSS and `innerText` would miss `Deposit account`.

Out-of-matrix checks delayed the Transactions reconciliation report by 800 ms: the page was not ready at a 200 ms probe, and the conjunction waited for the delayed report. Injected 500s on that report and on Fixed Deposit pending payouts were misses.

## Local results

Sixty samples: five fresh full-document navigations and five warm in-app transitions for each of the six routes. All 60 conjunction times were under `5.000` s. These are local synthetic SQLite observations on a small fixture.

| Route | Fresh last ready (s) | Warm last ready (s) | vs `< 5.000` s |
|---|---|---|---|
| Transactions | 0.102–0.127 | 0.063–0.069 | All under |
| Cash | 0.072–0.078 | 0.035–0.036 | All under |
| Fixed Deposits | 0.104–0.109 | 0.032–0.034 | All under |
| Settings | 0.073–0.081 | 0.033–0.035 | All under |
| Asset Detail AAPL | 0.104–0.116 | 0.032–0.064 | All under |
| Fixed Deposit Detail | 0.072–0.078 | 0.039–0.041 | All under |

Unrounded per-sample seconds, section timestamps, required-read flags, and timing-only request paths for the historical corrected baseline are in the ignored control-checkout artifact `.orchestration/runs/kpulla6-176-fix-1/` (historical path; not rewritten by later local reruns).

## Reproduce

From the isolated worktree, with `playwright-cli` on `PATH` and existing backend/frontend dependencies:

```bash
backend/.venv/bin/python3 scripts/acceptance/signed_in_route_readiness_176.py
```

By default the runner writes a unique ignored evidence tree under the worktree `.orchestration/runs/signed-in-route-readiness-176/run-<stamp>/` and opens a unique Bowser session `signed-in-176-<stamp>`. Pass `--evidence-dir <empty-dir>` (or a parent that will contain `evidence/`) for an independent folder. Useful flags: `--skip-build` reuses `frontend/dist`; `--sanity-only` records one fresh Transactions sample after login; `--checks-only` runs the delay and failed-request checks; `--self-check` verifies portability guards without starting the stack.

The runner refuses a worktree `.env`, refuses live/preview ports and occupied `18196`/`18197`, refuses any populated evidence/logs output directory (including preexisting orchestration run evidence), compares protected listeners by discovered listening presence rather than hard-coded host PIDs, writes sanitized evidence, and stops only its own stack and browser session.

## Limitations

- Local synthetic SQLite with two holdings and one FD is not a hosted Postgres ranking.
- The playwright-cli `run-code` sandbox does not expose `performance` on the measured page, so elapsed time is read from a dedicated inert same-session clock page.
- Polling and clock-page reads add a small disclosed overhead on top of the 25 ms poll interval.
- Warm Asset Detail and Fixed Deposit Detail still depend on their list pages settling before the timed click.
- No application, API, finance, or schema change was made for this baseline.
