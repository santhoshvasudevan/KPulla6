# Indian Mutual Funds — Design (MF-0)

**Status:** MF-1 schema through MF-10 live NAV provider implemented. **MF-11a mutual fund CSV import implemented.** Scheme search and polish remain MF-11+.

**Current write rule (2026-11-24):** Strict exact-date cached NAV is mandatory.
The [NAV validation strategy](#nav-validation-strategy) below supersedes the
original warning-only MF-0/MF-6 write policy. Other planned sections retain their
historical phase context; see [decisions.md](./decisions.md).

**Related docs:** [architecture.md](./architecture.md) · [database.md](./database.md) · [api-design.md](./api-design.md) · [current-state.md](./current-state.md) · [decisions.md](./decisions.md)

**Approved future extension:** [Name-first entry and pending investments](specifications/transaction-entry-pending-investments.md) adds scheme/folio assistance, incomplete purchase records, executed pending redemptions, and qualified reporting. Scheme search (#103), folio suggestions (#104), exact NAV dates and classified amounts (#105), the review queue (#106), dated folio unit rejection (#107), paid-only pending purchase recording (#108), and confirmed completion that reuses the original payment (#109) are implemented. The review form completes from exact cached NAV. Provisional completion stays on the API and does not call a provider from that form. Redemptions are not. Completed-write and provisional-NAV rules below remain active.

---

## Preservation rule (mandatory for MF-1+)

All implementation phases **must preserve** existing behavior for:

- Stock transactions, holdings, asset detail, CSV import, and stock splits
- FX rate lookup, conversion, and 7-day gap fill
- Benchmark index sync and performance overlay
- Portfolio summary, performance, and value-history APIs for stock-only portfolios
- Existing `/api/v1` contracts unless explicitly extended in a backward-compatible way

**Read-path rule:** Dashboard, holdings, summary, performance, and all other read APIs **must use cached DB data only**. They **must not** call external NAV or market-data APIs. NAV sync runs only via manual refresh, management commands, or (future) background scheduler — same pattern as stock `sync_prices`.

---

## Purpose and scope

KPulla6 today tracks **stocks** (and benchmark indices) with transactions as the source of truth and `HistoricalPrice` as the cached valuation input. This design adds **Indian mutual funds** as a distinct instrument type, identified by **AMFI `scheme_code`**, with folio-level granularity and NAV-based valuation.

### In scope (design)

- Target data model: `Asset`, `MutualFundProfile`, folio identity, mutual-fund transaction fields
- NAV cache strategy reusing or extending `HistoricalPrice`
- Incremental NAV sync via provider abstraction (AMFI)
- Holdings grouped by **scheme + folio** (MVP)
- Summary, performance, and display-currency impact
- Asset classification model (primary class, future exposure, future tax)
- NAV validation against cached data (strict write rule below; originally warning-only)
- Phased implementation plan MF-1 through MF-9

### Out of scope (this design phase)

- Runtime implementation (models, migrations, APIs, sync, frontend)
- Indian stocks / NSE-BSE instruments
- Automatic tax computation (LTCG/STCG, indexation)
- SIP automation, dividend reinvestment parsing, or corporate-action handling beyond BUY/SELL
- Background sync scheduler (already deferred globally)

---

## MVP scope and non-goals

### MVP (MF-1 … MF-8 target)

| Area | MVP behavior |
|------|----------------|
| Identifier | AMFI `scheme_code` (string, canonical); scheme name is display/search metadata only |
| Transaction types | `BUY`, `SELL` for mutual funds (no MF stock splits) |
| Required MF fields | Folio number, date of investment, NAV date, NAV, units allotted, market value, paid value |
| Valuation date | **NAV date** is primary for cost basis lots and historical valuation |
| Holdings key | `(scheme_code, folio_number)` within portfolio scope |
| NAV source | Cached in DB; incremental sync from AMFI provider |
| Read APIs | DB cache only; `nav_status` analogous to `price_status` |
| Classification | `primary_asset_class` on profile; hybrid **not** auto-mapped to equity |
| Grouping config | Scheme + folio only in MVP; scheme-only grouping deferred |

### Non-goals (explicit)

- Treating hybrid funds as 100% equity for allocation charts
- Using scheme name as a unique key or symbol substitute
- Live NAV fetch on dashboard or holdings page load
- Merging folios automatically across portfolios (folios are scoped per real portfolio via transactions)

---

## Target data model

High-level entity relationships:

```mermaid
erDiagram
    Portfolio ||--o{ Transaction : has
    Asset ||--o| MutualFundProfile : extends
    Asset ||--o{ HistoricalPrice : "NAV rows (scheme_code)"
    Transaction }o--|| Asset : "asset FK (MF-1+)"
    Transaction ||--o| MutualFundTransactionDetail : "1:1 for MF txns"
```

Existing `Transaction` rows for stocks continue to use `asset_symbol` (uppercase ticker) without an `Asset` FK until a migration backfill strategy is chosen in MF-1. New mutual fund transactions **must** link to an `Asset` row with `asset_type=MUTUAL_FUND`.

---

## Asset model concept

Introduce a canonical **`Asset`** registry (planned table `assets`):

| Field | Purpose |
|-------|---------|
| `id` | PK |
| `asset_type` | `STOCK`, `MUTUAL_FUND`, … (extend `AssetType` enum) |
| `symbol` | Canonical identifier: uppercase ticker for stocks; **AMFI scheme_code** for mutual funds (e.g. `"120503"`) |
| `display_name` | Human label (scheme name for MFs; optional for stocks) |
| `currency` | Default quote currency (`INR` for Indian MFs) |
| `is_active` | Soft-disable mistaken schemes |
| `created_at` / `updated_at` | Audit |

**Rules:**

- `symbol` is unique per `asset_type` (or globally unique if simpler — decide in MF-1).
- Mutual fund `symbol` **must** be the AMFI `scheme_code`, never the scheme name.
- Stock flows may continue resolving by `Transaction.asset_symbol` during transition; MF flows require `Asset`.

---

## MutualFundProfile concept

One-to-one extension for `asset_type=MUTUAL_FUND` (planned table `mutual_fund_profiles`):

| Field | Purpose |
|-------|---------|
| `asset_id` | FK → `assets`, unique |
| `scheme_code` | Duplicate of `Asset.symbol` for clarity / AMFI joins |
| `scheme_name` | Display and search only; not unique |
| `fund_house` | AMC name (metadata) |
| `scheme_category` | AMFI category string (metadata) |
| `plan_type` | Direct / Regular / IDCW / Growth (metadata) |
| `primary_asset_class` | `EQUITY`, `DEBT`, `HYBRID`, `LIQUID`, `COMMODITY`, `OTHER` — see Classification |
| `isin` | Optional |
| `amfi_last_synced_at` | Profile metadata refresh timestamp |

Profile rows are populated/updated during NAV sync or scheme master import, not on every read.

---

## Folio model concept

A **folio** is not a separate persisted entity in MVP. Folio identity is carried on each mutual fund transaction:

| Concept | Storage |
|---------|---------|
| Folio number | Required string on `MutualFundTransactionDetail.folio_number` |
| Folio scope | Implicit: `(portfolio_id, scheme_code, folio_number)` from transaction FKs |
| Holdings group key | `(scheme_code, folio_number)` |

**Rationale:** Folio-level analytics and future tax calculation require stable folio attribution on every BUY/SELL. A dedicated `Folio` table (with AMC folio metadata) is optional in a later phase if folio-level settings are needed.

**Validation:** Empty or whitespace folio numbers are rejected on MF transaction write. Normalization: trim; case preserved (AMC folio formats vary). Leading zeros are part of the folio string.

**Suggestions (#104):** `GET /api/v1/mutual-funds/folios` lists the signed-in user's active folio numbers for the selected scheme. The selected portfolio is listed first. Other owned portfolios are labeled and are not a transfer. The response does not include units, aliases, or another user's numbers. Choosing one fills the folio string on the form. A new string is still accepted. No migration.

---

## Mutual fund transaction detail strategy

Keep `Transaction` as the shared ledger row; add **`MutualFundTransactionDetail`** (planned, one-to-one, optional FK from `Transaction`):

| Field | Maps from user input | Notes |
|-------|----------------------|-------|
| `transaction_id` | — | One-to-one, `PROTECT` |
| `folio_number` | Folio Number | Required for MF |
| `investment_date` | Date of Investment | Cash-flow / reporting date |
| `nav_date` | NAV Date | **Primary valuation date** for FIFO lot dating |
| `nav` | NAV | Per-unit NAV at allotment |
| `units` | Units Allotted | Maps to `Transaction.quantity` (keep in sync) |
| `market_value` | Market Value | `units × nav` reference; stored for validation |
| `paid_value` | Paid Value | Actual amount paid (may differ from market value due to stamp duty, etc.) |
| `nav_validation_status` | — | `ok`, `warning`, `unchecked` (see NAV validation) |
| `nav_validation_message` | — | Human-readable mismatch detail |

**Transaction row mapping (MF BUY/SELL):**

| `Transaction` field | MF semantics |
|---------------------|--------------|
| `asset_symbol` | AMFI `scheme_code` (normalized string) |
| `date` | **`nav_date`** (canonical for finance layer lot ordering) |
| `type` | `BUY` / `SELL` |
| `quantity` | Units allotted / redeemed |
| `price_per_share` | NAV (per-unit); field name retained for schema compatibility |
| `currency` | `INR` (default for Indian MFs) |
| `fees` | Optional; stamp duty or exit load if captured separately |

**Finance adapter (MF-4+):** Map MF DTOs so FIFO uses `nav_date` as lot date and NAV as cost per unit. `investment_date` may be exposed for display and XIRR cash-flow timing — **decision required** (see Open questions).

**Stock transactions:** No `MutualFundTransactionDetail` row; behavior unchanged.

---

## NAV Date vs Date of Investment

| Date | Role |
|------|------|
| **NAV date** | Primary for valuation, historical price lookup, FIFO lot date, timeseries alignment |
| **Date of investment** | Operational / statement date; may differ when AMC allots units T+1 or on a non-NAV date |

When they differ:

- Cached NAV lookup uses **`nav_date`**
- Summary/performance daily buckets attribute quantity changes on **`nav_date`**
- UI shows both dates on MF transaction rows and asset detail

---

## NAV validation strategy

MF create, update, and CSV import require `HistoricalPrice` for the exact
`(scheme_code, nav_date)`, with `asset_type=MUTUAL_FUND`, `currency=INR`, and
positive NAV. Transactions must use INR. The backend uses this canonical cached
NAV for both detail `nav` and transaction `price_per_share`; submitted NAV is not
an override. This supersedes the original warning-only save policy.

| Check | Behavior |
|-------|----------|
| Positive exact-date INR cache exists | Persist canonical cached NAV; no user override |
| Cache missing, non-positive, wrong currency or wrong asset type | Block save/import; transaction `POST`/`PUT`: `400`; CSV row validation: `200` with `success: false` (see below). Explicit NAV history refresh required before retry |
| Units × canonical NAV vs statement market value | Preserve statement values; `VALUE_MISMATCH` warning beyond 1 INR |
| Historical NAV missing or mismatched | Remains visible on reads; no silent bulk correction |

CSV row validation preserves the existing all-or-nothing response contract:
HTTP `200` with `success: false`, `imported_count: 0`, and
`errors: [{row, field, message}]`, including missing exact-date NAV cache.
This does not change request-level error statuses. CSV has no provisional
exception: provisional or consent columns reject the file, and neither cash-funding
confirmation nor an earlier unsuccessful fetch grants consent. A missing row aborts
the batch without deposits or transactions. See the
[import API contract](./reference/api-transactions.md#post-transactionsimport-csv).

Never call providers during validation or lookup. Never use an adjacent date,
forward-fill, or investment-date substitution to satisfy a write. Explicit
refresh may leave dates missing when the provider has no exact-date NAV.
Valuation-series forward-fill is separate and does not relax this rule.

Statement units, fees, market value, and paid value remain authoritative; NAV
correction must not recalculate them or hide `VALUE_MISMATCH`. The narrow
[NAV-only BUY cash exception](./cash-ledger.md#nav-only-mf-buy-correction-2026-11-24)
does not authorize historical settlement backfill or exempt other writes from
cash validation.

Authenticated `GET /api/v1/nav/lookup?scheme_code=CODE&nav_date=YYYY-MM-DD`
returns exact-date cache availability, with no writes or provider calls. See
[response contract](./reference/api-transactions.md#get-navlookup).

When lookup reports `missing` (not a lookup error), the transaction form offers
**Fetch missing NAV**, which calls `POST /api/v1/nav/fetch-missing` for that exact
scheme/date only. The backend rechecks cache, then fetches from MFAPI and caches
the exact-date INR NAV if published. Outcomes distinguish cache hit, fetched,
date unavailable, timeout, provider failure, in-flight, and a 60-second cooldown
after unsuccessful attempts. It never saves the transaction. See
[fetch-missing contract](./reference/api-transactions.md#post-navfetch-missing).

### Provisional BUY NAV (manual-only exception, #50)

After an unsuccessful exact-date fetch (`date_unavailable`, `timeout`, or
`provider_failure`), a manual **BUY** may be saved with a user-entered provisional
NAV. The form asks for the statement NAV, shows the backend-calculated market
value (`POST /api/v1/nav/provisional-preview`), and requires two explicit
confirmations: the NAV is provisional and unverified, and paid value is the actual
payment. Fees must be entered. The backend validates the fetch attempt (same
user, scheme, date; latest; ≤ 24h) and that the cache is still missing.

The provisional NAV is stored only on that transaction (`nav_source =
PROVISIONAL_USER`), never in `historical_prices`, and never used by fund NAV-only
metrics. Holdings, summary, allocation, and value history value that folio with
the provisional per-unit NAV from its date until the next cached provider NAV,
and label it unverified. Other folios, portfolios, and users are not repriced.
CSV import and bulk refresh keep the strict cache requirement. See
[provisional BUY contract](./reference/api-transactions.md#provisional-mf-buy-50).

### Provisional SELL NAV and edits (#51)

A manual **SELL** uses the same flow and checks. Paid value is the actual
redemption proceeds; enter `0` to use units × provisional NAV − fees. The form
shows the backend market value, calculated proceeds, and any tax withheld or
released (from `POST /api/v1/nav/provisional-preview`); it does not calculate
them itself. A provisional SELL NAV is a valuation observation for that folio,
like a provisional BUY, so remaining units carry it until the next cached NAV;
a full redemption leaves no provisional value.

Editing a provisional row keeps its id and settlements. The form reuses the saved
authority while type, scheme, NAV date, and NAV are unchanged; otherwise fetch
the missing NAV again. Once the exact-date cache exists, the form uses the cached
NAV and saving converts the row to `PROVIDER_CACHE`. Rejected edits stay in the
form with the error for review. See
[provisional SELL and edits](./reference/api-transactions.md#provisional-mf-sell-and-edits-51).

### Provisional valuation across scopes and currencies (#52)

Single-portfolio and All Portfolios views use one per-folio decision for the
headline, holdings, allocation, and value history, so they agree on the same date.
A newer provisional NAV beats an older cached NAV. The next cached NAV takes over
from its own date. Earlier history is not rewritten. Only the per-unit NAV is
carried: unit changes, cash, pending purchases, fixed deposits, and cached FX
still apply. Folios with conflicting same-date NAVs are shown as unavailable.
Performance, Metric Sheet, Dashboard, and Assets show a warning when provisional
NAVs affect the selected range or holdings. Fund NAV-only analytics stay
provider-only. See the
[scope and quality contract](./api-design.md#provisional-mutual-fund-sell-and-edits-51).

### Fund performance versus your position (#53)

Each MF transaction records where its NAV came from (`nav_source`):
`PROVIDER_CACHE` (exact-date provider cache), `PROVISIONAL_USER` (a manual,
confirmed provisional entry), or `UNKNOWN` (saved before provenance existed).

**Fund performance** on Asset Detail and Compare uses cached provider NAV history
only. This covers returns, risk, drawdowns, monthly/yearly heatmaps, benchmark
pairing, and Compare's normalized series. Adding, editing, or deleting a
provisional transaction never changes these figures or creates fund or benchmark
history. Compare and Asset Detail use the same provider series.

**Your Position** uses your own transactions. Holdings, summary, and value history
may use a provisional NAV as described above. When a position includes
provisional rows, Asset Detail and Compare label it **Includes provisional NAV**
and add a warning. The position XIRR in that section values open units at the
latest cached provider NAV.

Provisional NAV is a manual-only fallback. CSV import, NAV refresh, and reads never
create, apply, or replace one.

When a provider NAV later arrives for the same date, the transaction is not
corrected automatically, either on refresh or on read. The Transactions list and
edit form show a review state (`nav_review` in the API):

| Review state | Meaning |
|--------------|---------|
| Provisional NAV — awaiting provider | Provisional row; exact-date provider NAV still missing |
| Provider NAV now available — review | Provisional row; provider NAV is now cached (the form shows it) |
| Cached NAV differs — review | Provider or legacy row whose cached NAV differs from the recorded NAV |
| Legacy NAV — no provider NAV | Pre-provenance row; no exact-date cache |
| Provider NAV no longer cached | Provider-sourced row whose cache row is missing |

Recorded NAV, units, fees, Paid Value, provenance, and settlements stay as
recorded. To adopt the cached NAV, open the transaction and save it explicitly.
This is the normal cache-path edit, with normal cash rules.

`GET /api/v1/transactions/review` (#106) uses these NAV review states, plus a statement NAV that differs from the cached NAV (or the recorded NAV when the cache is missing) and an unresolved payment difference. The queue counts each transaction once and keeps every remaining reason. An edit that clears the NAV review does not erase the stored statement NAV or the unresolved class. Contribution coverage is a separate list.

### Historical correction preview (read-only)

From the backend environment, `python manage.py preview_mf_nav_corrections --user-id ID`
reviews only that user's MF transactions against the exact-date cache. It emits
one JSON object per review row (JSONL), followed by a human-readable summary
`Review rows: N (provisional: a, legacy: b, missing: c, cached_discrepancy: d). No records changed.`
The summary is not a JSONL row.

Rows contain `transaction_id`, `scheme_code`, `nav_date`, `entered_nav`,
`cached_nav` (decimal string or null), `status` (`NAV_MISSING`, `NAV_MISMATCH`,
or `NAV_MATCH` for a provisional row whose provider NAV now agrees), `nav_source`,
`review_class` (`provisional`, `legacy`, `missing`, `cached_discrepancy`),
`reviewable` (true only for `cached_discrepancy`), `nav_difference` (cached −
entered, or null), and `statement_fields` (`unchanged; review only`). Rows
whose provider or legacy NAV matches the cache are omitted. Provisional rows are always
listed until they are explicitly re-saved from the cache.
There is **no apply mode**: the command does not change transactions, statement
fields, NAV cache, or cash and does not fetch providers. Review individual
corrections explicitly; do not treat this output as authorization for bulk rewrite.

Output contains personal portfolio information. Keep it private and outside
version control and published docs, issues, PRs, or shared logs. Use only synthetic
examples in shared material. See [blocked MF saves and correction review](./troubleshooting/mf-cached-nav-writes.md).

---

## NAV cache strategy

### Reuse `HistoricalPrice` (recommended for MVP)

Add `AssetType.MUTUAL_FUND` (or `MUTUAL_FUND_NAV`). Store NAV rows:

| Column | MF usage |
|--------|----------|
| `asset_symbol` | AMFI `scheme_code` |
| `date` | NAV date |
| `close_price` | NAV (semantic: net asset value per unit) |
| `currency` | `INR` |
| `asset_type` | `MUTUAL_FUND` |
| `source` | `amfi` |

**Read helpers:** `latest_nav(scheme_code)` mirrors `latest_historical_price` but filters `asset_type=MUTUAL_FUND`. Stock lookup must **exclude** MF rows (already filters `STOCK`).

### Alternative: asset-linked price table (future)

If `(asset_symbol, date)` uniqueness becomes insufficient (e.g. same code reused across types), migrate to `asset_id` FK on price rows. Not required for MVP if scheme codes remain unique and typed by `asset_type` filter.

---

## Required HistoricalPrice migration considerations

Current constraint: **unique `(asset_symbol, date)`** across all asset types ([database.md](./database.md)).

| Risk | Mitigation |
|------|------------|
| Symbol collision between stock ticker and scheme_code | Unlikely (AMFI codes are numeric strings); document ban on numeric-only stock symbols; filter by `asset_type` on all lookups |
| `close_price` name misleading for NAV | Accept in MVP; optional rename to `value` in a later cross-cutting migration |
| `AssetType` max_length | Ensure `MUTUAL_FUND` fits (`max_length=16` if needed) |
| Stock sync writing wrong type | MF sync uses separate upsert path with `asset_type=MUTUAL_FUND` |
| Unique constraint without `asset_type` | Safe if scheme_code namespace is disjoint; if not, MF-1 migration adds `(asset_symbol, date, asset_type)` unique — **decision in MF-1** |

No migration in MF-0.

---

## Mutual fund NAV provider abstraction

Mirror `market_data/providers/base.py` (`PriceProvider`):

```text
NavProvider (planned)
  fetch_nav_history(scheme_code, start_date, end_date) -> list[NavRow]
  fetch_scheme_master() -> list[SchemeInfo]   # optional periodic refresh
```

Implementations:

| Provider | Source | Notes |
|----------|--------|-------|
| `AmfiNavProvider` | MFAPI (`api.mfapi.in`) — live in MF-10; AMFI-sourced NAV data |
| `MockNavProvider` | Tests | No network |

Provider is injected in sync services and tests only — **never** in holdings/summary/performance views.

---

## Incremental NAV sync workflow

Follow the defensive pattern in `market_data/services/price_sync.py`:

1. Collect distinct `scheme_code` values from MF transactions (and registered `Asset` rows).
2. For each scheme, determine `start_date`:
   - If cached rows exist: `max(nav_date) + 1 day`
   - Else: `min(nav_date)` from MF transactions for that scheme
3. Fetch `[start_date, today]` from `NavProvider`.
4. Upsert idempotently into `HistoricalPrice` (`asset_type=MUTUAL_FUND`).
5. Log and continue on per-scheme failure (do not fail entire batch).
6. Optionally refresh `MutualFundProfile` metadata from scheme master (less frequent).

**Commands (planned):**

| Command | Purpose |
|---------|---------|
| `sync_mutual_fund_navs` | Incremental NAV sync |
| `sync_market_data` | Extend to include MF NAVs (flags: `--skip-mf`) |

**API (planned):** Extend `POST /api/v1/prices/refresh` or add `POST /api/v1/nav/refresh` with `{ "scheme_codes": [...] }` — intersect with portfolio schemes only.

---

## Holdings grouped by scheme + folio

MVP holding key: **`(scheme_code, folio_number)`** within resolved portfolio scope.

Planned holding payload extensions (backward compatible — new fields on MF rows only):

| Field | Notes |
|-------|-------|
| `asset_type` | `MUTUAL_FUND` |
| `scheme_code` | Same as `asset_symbol` for MFs |
| `scheme_name` | From profile |
| `folio_number` | Folio |
| `quantity` | Total units |
| `latest_nav` | From cache (not `latest_price`) |
| `nav_status` | `ok` \| `nav_missing` (parallel to `price_status`) |
| `avg_cost_per_unit` | FIFO on NAV |
| `primary_asset_class` | From profile |

Stock holdings: unchanged shape; no folio fields.

**FIFO:** Run per `(scheme_code, folio_number)` group, not per scheme alone.

**Asset detail route:** Extend to `GET /api/v1/portfolio/assets/{identifier}` where identifier is scheme_code; optional query `folio_number` for folio-scoped detail. Stock symbol route unchanged.

---

## Future grouping by scheme only

Add `AppSettings.mutual_fund_grouping` (or portfolio-level setting): `SCHEME_AND_FOLIO` (default) \| `SCHEME_ONLY`.

When `SCHEME_ONLY`:

- Aggregate quantities and FIFO across folios for the same scheme
- Folio breakdown available in drill-down / transaction list only
- Allocation charts use scheme-level totals

Implement in MF-9 or later; document now to avoid schema dead-ends (keep folio on transactions regardless).

---

## Summary / performance / value-history impact

Extend `build_portfolio_value_timeseries` and holdings aggregation to include MF positions:

| Concern | Approach |
|---------|----------|
| Daily valuation | Forward-fill NAV from `HistoricalPrice` (`MUTUAL_FUND`) on `nav_date` calendar |
| Mixed portfolio | Sum stock values (price × qty) + MF values (nav × units) in base currency |
| FX | MF INR → display currency via cached `FXRate` (same 7-day fill rules) |
| Missing NAV | `nav_missing` → holding `current_value` `null` (not `0`) while units remain; same-date history `portfolio_value` `null`; warnings in response |
| XIRR | Include MF terminal values; cash-flow dates — align with investment_date vs nav_date decision |
| TWROR / cumulative return | No change to formulas; input series includes MF values |
| Benchmark overlay | Unaffected (indices remain `asset_type=INDEX`) |

**Critical:** Summary and performance code paths must branch on `asset_type` for lookup helper (`latest_historical_price` vs `latest_nav`) — never merge MF NAV into stock price queries.

---

## FX / display currency impact

Indian mutual funds are INR-denominated. When `display_currency` is `EUR`, `USD`, etc.:

- Convert MF holding values and timeseries points using cached INR→display FX (same as INR stock scenario)
- `fx_status` / warnings follow existing summary rules
- No special-case “MF exempt from FX”

When display currency is `INR`, MF amounts need no conversion if transaction currency is INR.

---

## Asset classification

### Primary asset class (MVP metadata)

Stored on `MutualFundProfile.primary_asset_class`:

| Value | Meaning |
|-------|---------|
| `EQUITY` | Equity-oriented schemes |
| `DEBT` | Debt / liquid / gilt |
| `HYBRID` | Balanced / aggressive hybrid — **not** treated as equity |
| `LIQUID` | Overnight / liquid funds |
| `COMMODITY` | Gold / silver funds of funds |
| `OTHER` | Unclassified |

Source: AMFI category mapping table in sync or manual seed — **not** inferred from scheme name alone.

### Future exposure model (not MVP)

Planned `mutual_fund_exposure` (or JSON field on profile):

| Field | Example |
|-------|---------|
| `equity_pct` | 65.0 |
| `debt_pct` | 30.0 |
| `other_pct` | 5.0 |
| `as_of_date` | Last factsheet date |

Used for allocation charts that need split exposure for hybrid funds without misclassifying as 100% equity.

### Future tax classification (not MVP)

Separate from `primary_asset_class`:

| Field | Purpose |
|-------|---------|
| `tax_category` | e.g. `EQUITY_ORIENTED`, `NON_EQUITY`, `UNKNOWN` |
| `eligible_112a` | Boolean for future LTCG on equity-oriented funds |

Tax rules change frequently; keep tax fields isolated from allocation `primary_asset_class`.

---

## Frontend impact

API-driven only ([frontend-design.md](./frontend-design.md)). **MF-8 implemented:**

| Surface | Change |
|---------|--------|
| **Transactions** | MF transaction form: scheme name search over stored schemes, read-only `scheme_code` after selection (#103); owned folio suggestions that fill a number only (#104); investment date copies into NAV date until the NAV date is edited (#105); cached transaction value and an explicit charges, tax, rounding, or unresolved difference; a non-charge is not stored as a fee; statement NAV kept off the shared cache and kept on a legacy edit until the scheme or NAV date changes |
| **Transactions list** | Badge/column for asset type; show folio for MF rows; calm `nav_verification_status` |
| **Assets / holdings** | MF rows show scheme name + folio; `price_status`/`latest_price` from cached NAV |
| **Asset detail** | Unchanged in MF-8 (stock Metric Sheet preserved) |
| **Dashboard** | No new client math; mixed portfolio uses backend summary |
| **Settings** | Future: MF grouping mode |

Reuse `StatusBadge`, `WarningBanner`, `CurrencyValue`; add `nav_missing` alongside `price_missing` empty states.

**Deferred MF-11+:** allocation redesign. Scheme name search is #103. Owned folio suggestions are #104. Frontend MF CSV import guidance is MF-11b.

---

## Phased implementation plan

| Phase | Focus | Deliverables |
|-------|--------|--------------|
| **MF-0** | Design docs | This document; planned sections in database/api/current-state/changelog |
| **MF-1** | Schema | `Asset`, `MutualFundProfile`, `MutualFundTransactionDetail`; extend `AssetType`; migrations; model tests |
| **MF-2** | NAV cache + sync | `NavProvider`, `AmfiNavProvider`, `sync_mutual_fund_navs`, `latest_nav` lookup; sync tests (mocked) |
| **MF-3** | MF transaction API | POST/PUT/GET extensions; validation; folio required; scheme_code resolution; API tests |
| **MF-4** | Holdings + asset detail | Folio-scoped FIFO; `nav_status`; extend holdings/asset detail responses; preserve stock tests |
| **MF-5** | Summary + performance | Timeseries includes MF; mixed FX; regression tests for stock-only portfolios |
| **MF-6** | NAV validation | Tolerance checks vs cache; `nav_validation_status`; warnings |
| **MF-7** | Classification | `primary_asset_class` mapping from AMFI category; allocation breakdown by class |
| **MF-8** | Frontend | Transaction modal, holdings table, asset detail labels for MF |
| **MF-9** | NAV refresh API + combined sync | `POST /api/v1/nav/refresh`; `sync_market_data` / `force-sync` include MF NAVs |
| **MF-10** | Live NAV provider | MFAPI-backed `AmfiNavProvider`; parser + mocked HTTP tests |
| **MF-11a** | MF CSV import | Backend CSV format + `POST /import-csv` routing to `create_mutual_fund_transaction()` |
| **MF-11** | Polish + config | Scheme-only grouping setting; frontend CSV docs/sample; exposure model prep |

Each phase: tests first where practical, `make test`, update docs/changelog, smallest safe diff.

---

## Risks and mitigations

| Risk | Mitigation |
|------|------------|
| Breaking stock holdings/tests | Separate code paths by `asset_type`; run full regression suite each phase |
| scheme_code / ticker collision | Type-filtered lookups; numeric scheme codes vs stock tickers |
| AMFI download format changes | Provider abstraction; defensive parsing; logged failures |
| User-entered NAV wrong | Canonical exact-date cached NAV on writes; preserve statement fields and existing history until explicit correction |
| Hybrid misallocation | Explicit `HYBRID` class; exposure model later |
| FIFO across folios | Never merge folios in MVP aggregation |
| Unique constraint on prices | Evaluate `(symbol, date, asset_type)` in MF-1 if needed |
| investment_date vs nav_date for XIRR | Decide explicitly before MF-5 |

---

## Open questions / decisions

| # | Question | Options | Recommendation |
|---|----------|---------|----------------|
| 1 | XIRR cash-flow date for MF | `investment_date` vs `nav_date` | `investment_date` for cash flow, `nav_date` for valuation — document in MF-5 |
| 2 | `Transaction.date` for MF | Always `nav_date` | Yes — keeps finance sort order consistent |
| 3 | Unique on `HistoricalPrice` | `(symbol, date)` vs include `asset_type` | Include `asset_type` if any collision risk |
| 4 | NAV refresh endpoint | Extend `/prices/refresh` vs new `/nav/refresh` | Extend with type param or separate route for clarity |
| 5 | Scheme master storage | Full AMFI master table vs profile on demand | Lazy profile create on first txn + sync refresh |
| 6 | SELL partial units | Standard FIFO per folio | Same as stock FIFO within folio |
| 7 | `paid_value` vs `market_value` for cost basis | Paid value includes charges | Use **paid_value** for invested amount; NAV × units for market reference |
| 8 | CSV import for MF | **MF-11a done** (backend); frontend docs deferred | Backend import via dedicated MF CSV headers; no mixed stock+MF file |

Record decisions in [decisions.md](./decisions.md) as they are resolved during MF-1+.

---

## References

- AMFI scheme code and NAV archives: [https://www.amfiindia.com](https://www.amfiindia.com)
- Existing sync pattern: `backend/market_data/services/price_sync.py`
- Existing holdings: `backend/portfolios/holdings_service.py`
- AGENTS.md: transactions source of truth; no live external calls on dashboard reads

### Provider categories and personal categories in Assets

NAV refresh fills blank scheme category and scheme type fields from matching MFAPI responses. It preserves existing values and logs conflicts. Provider category text is stored as supplied, and the Breakdowns report separates the category and subcategory at the first separator. Provider metadata fetched during refresh does not alter portfolio asset classification.

To inspect proposed metadata without writing, run `python manage.py backfill_fund_categories` from the backend environment. Repeat `--scheme-code CODE` to restrict the preview. Review the output, then run `make backup-db` and `make db-safety-check` before using `--apply` against local development data. Recheck the database afterward. Apply only fills blank metadata fields and leaves NAV history, transactions, and cash intact.

Under **Assets → Breakdowns → By classification**, expand to a scheme and use **Edit classification and category** in Actions. Choose Equity, Debt, or Hybrid. The default follows the scheme’s portfolio asset class; liquid funds default to Debt. Unmapped schemes appear under Needs classification. Provider category labels remain available in the editor. A personal assignment applies to all your portfolios and folios for that scheme. **Reset to provider** removes it. Neither action changes the shared provider metadata or Equity and Debt totals.

The authenticated `/api/v1/portfolio/fund-categories/{scheme_code}` endpoint supports GET for reusable personal labels, PUT for setting a category and optional subcategory, and DELETE for reset. Access is restricted to schemes held in the user’s portfolios.

The Breakdowns views are By AMC, By classification, and By folio. Each defaults to descending market value. Market value and share can sort either way within each level, with unavailable values last. By folio combines matching fund-house and folio numbers across the selected portfolios, and expanded scheme rows list the portfolios represented.

The same preview and refresh also fill blank AMC (fund house) names, even when the category and scheme type are already present. Matching fund-house names and folio numbers combine across schemes in By folio.


## Executed redemption with pending details (#111)

In Add transaction, select Mutual Fund, the scheme and folio, SELL, the executed NAV date and known redeemed units. Use **Record executed redemption** only for an already executed sale. Choose Awaiting payment with an optional statement net amount, or Payment received with the actual amount and receipt date. This is recordkeeping, not an order or unit reservation.

The units immediately become unavailable to sell again. In Transactions requiring review, preview and confirm the actual receipt and exact-date NAV independently. A later NAV confirmation does not post receipt cash or remove units a second time. Classification of any proceeds difference must be reviewed before a priced sale is finalized. Audit history preserves each transition. Correct source details requires a reason and cannot refund cash or change the scheme/folio. Verified sales require their owning correction workflow.

Missing valuation stays unavailable; awaiting proceeds are not buying power. Expanded receivable valuation and dashboard/history qualification are tracked by #112 and #117. Ordinary completed and explicitly confirmed provisional entry remain available.


## Pending receivable values (#112)

An awaited redemption prefers its statement-confirmed net proceeds. Otherwise the app estimates using only the latest reliable cached NAV on or before execution and shows its source date. It never uses a later NAV to keep repricing redeemed units. Without either source the amount is unavailable. An estimate is neither cash nor a verified sale NAV.

Current Value includes supported pending amounts once; allocation keeps them in Pending. Actual receipt replaces that amount on the receipt date. Historical dates before receipt retain the original support even after completion. Missing evidence does not erase the remaining holdings: they stay visible while the affected total and return metrics are qualified. Dashboard details and Transactions review explain the basis and missing support.
