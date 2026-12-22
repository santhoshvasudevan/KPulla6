# Holdings market inputs

`GET /api/v1/portfolio/holdings` still resolves the authorized Portfolio scope first, then builds the same Assets and Compare payload. Only that Holdings view opts into grouped cached closes, mutual-fund NAVs, and the FX windows those closes need. Summary allocation, diagnostics, and other `build_holdings` callers keep the previous per-position lookup path. Asset Detail stays on that previous path unless a request cache is already active.

## What is batched

After scope resolution, the Holdings view collects distinct stock/bond symbols and scheme codes for the scoped positions.

- Latest stock closes use the stock or legacy-untyped cache. Verified bonds use only `asset_type=BOND`. Gap symbols stay unpriced.
- Latest mutual-fund NAVs stay unrestricted for current valuation. Personal XIRR still uses the separate `as_of=today` NAV, so a later quote can value the holding without becoming the XIRR terminal. As-of NAV request-cache reuse is confined to this opt-in Holdings path; default as-of lookups still query independently.
- Price-currency conversion uses the point-lookup FX path: direct stored rate, then inverse, then up to seven earlier fill days. Known missing rates stay unavailable and are not re-queried per holding.
- Shared schemes keep one NAV observation. Folio identity, units, pending redemption, provisional NAV, bond purchase-price estimates, cash, bank cash, Fixed Deposits, and personal fund categories are unchanged.

There is no persistent Holdings cache and no live market-data call on this read path. The request-local caches reset after the Holdings response.

## Local SQLite query growth

Authenticated Holdings GET on synthetic SQLite, valuation date `2026-03-20`, All Portfolios / EUR. The small fixture has two USD-priced stocks, one missing close, and two folios of one scheme. The expanded fixture adds four more USD stocks, two missing closes, three more folios of the same scheme, and two folios of a scheme with no cached NAV.

| Arm | Holdings rows | `historical_prices` | of which `LIMIT 1` | `fx_rates` | SQL |
|-----|---------------|---------------------|--------------------|------------|-----|
| Before, small | 5 | 7 | 7 | 3 | 23 |
| Before, expanded | 16 | 23 | 23 | 7 | 43 |
| After, small | 5 | 3 | 0 | 2 | 18 |
| After, expanded | 16 | 3 | 0 | 2 | 18 |

The before arm issued one latest price or NAV `LIMIT 1` read per observation. The after arm uses bounded grouped reads, and adding positions that share FX pairs, schemes, or known misses does not add another price/NAV/FX query. These are isolated driver counts, not browser timings. Default `build_holdings` still grows `LIMIT 1` price/NAV reads with positions.

Whole public Holdings responses for All Portfolios and the owned default Portfolio, in EUR and USD, matched pinned HEAD `5203e582b0fe447f99ee018410d2da8d69aa539d` on the same small and expanded fixtures. The baseline arm ran from an isolated `git archive` of that HEAD; the live checkout was not swapped.

`backend/tests/test_holdings_market_inputs_165.py` locks the public payload cases for inverse/fill/direct FX, missing observations, unrestricted NAV versus XIRR cutoff, scope, authorization, default versus opt-in lookup paths, and query growth.

## Local synthetic production-build timings

The timings below were recorded on the original #165 candidate. This correction did not repeat browser measurement, and these samples are not measurements of the corrected build.

Signed-in loopback measurement used a production frontend build, isolated synthetic SQLite, and six USD-priced holdings. Viewport 1440×900. Each sample waited for the last default Assets sections (`#assets-allocation` and `#assets-holdings`) or usable Compare pickers and benchmark choices, with no scrolling. Every recorded sample issued one Holdings GET at the resolved scope and currency. Times are milliseconds from navigation or in-app click.

Saved defaults were All Portfolios / EUR, so a separate owned Portfolio 1 / USD case was added. A full navigation restores All Portfolios because Portfolio View is in-memory; display currency persists. Fresh owned-scope navigation is therefore unverified. Owned samples below are warm in-app transitions after selecting Portfolio 1 and USD.

| Arm / condition | Route | Fresh min–max | Warm min–max | Misses ≥5 s |
|-----------------|-------|---------------|--------------|-------------|
| Baseline All/EUR | Assets | 65–76 | 203–230 | 0 / 10 |
| Candidate All/EUR | Assets | 64–68 | 134–213 | 0 / 10 |
| Baseline All/EUR | Compare | 107–122 | 205–234 | 0 / 10 |
| Candidate All/EUR | Compare | 61–114 | 209–221 | 0 / 10 |
| Baseline owned warm | Assets | — | 66–139 | 0 / 5 |
| Candidate owned warm | Assets | — | 63–216 | 0 / 5 |
| Baseline owned warm | Compare | — | 71–158 | 0 / 5 |
| Candidate owned warm | Compare | — | 58–173 | 0 / 5 |

Every listed sample has its own clock in `.orchestration/runs/kpulla6-165/browser-candidate.json`, `browser-baseline.json`, `browser-candidate-owned.json`, and `browser-baseline-owned.json`. This six-holding local fixture is not the hosted Cologne/Ireland baseline and does not prove a hosted speedup.

## Remaining verification

Hosted Assets and Compare readiness is unverified. Fresh owned-scope navigation remains unverified. Local synthetic timings do not close that gate. A lighter Compare picker read is not part of this change.
