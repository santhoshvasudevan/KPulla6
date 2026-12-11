# API — transactions

Transaction list, create, update, delete, and CSV import. Deep spec: [api-design.md](../api-design.md) § Transactions.

**Base URL:** `http://127.0.0.1:8000/api/v1` · **Auth:** Session + CSRF for writes — [API authentication](api-auth.md)

---

## `GET /transactions`

| | |
|---|---|
| **Auth** | Session |
| **Purpose** | Paginated transaction list |

Mutual-fund `nav_verification_status` and optional message reflect the current
exact-date NAV cache, not just the saved import-time snapshot. Reads do not call
providers or modify transactions. Missing dates and mismatches remain warnings.

### Query parameters

| Param | Default | Notes |
|-------|---------|-------|
| `page` | `1` | Page number |
| `page_size` | `20` | Rows per page |
| `portfolio_scope` | all portfolios | `all` or omit with `portfolio_id` |
| `portfolio_id` | — | Single active portfolio |
| `symbols` | — | Comma-separated symbols |
| `date_from` / `date_to` | — | `YYYY-MM-DD` filters |

### Example request

```bash
curl -s -b cookies.txt \
  "http://127.0.0.1:8000/api/v1/transactions?portfolio_id=1&page_size=5"
```

### Example response (200)

```json
{
  "items": [
    {
      "id": 1,
      "asset_symbol": "AAPL",
      "date": "2026-05-01",
      "type": "BUY",
      "quantity": 10.5,
      "price_per_share": 150.0,
      "portfolio_id": 1,
      "currency": "USD"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 5,
  "pages": 1
}
```

### Common errors

| Status | When |
|--------|------|
| `400` | Invalid dates or `date_from > date_to` |
| `401` | Not logged in |
| `404` | Unknown `portfolio_id` |
| `422` | `portfolio_scope=all` combined with `portfolio_id` |

---

## `POST /transactions`

| | |
|---|---|
| **Auth** | Session + CSRF |
| **Purpose** | Create BUY / SELL / DIVIDEND / STOCK_SPLIT (and MF fields when applicable). `SECURITY_DELIVERY` and `SECURITY_RECEIPT` return **400** `security_migration_import_only` and are not created here. |

**Expected:** `201` with created row.

**Cash-aware portfolios:** `400` with `required`, `available`, `shortfall` when BUY exceeds cash.

### Mutual-fund writes (`POST` and `PUT /transactions/{id}`)

MF create, update, and CSV import require a **positive INR cached NAV for the
exact `scheme_code` + `nav_date`**, typed `MUTUAL_FUND`. The backend stores this
canonical NAV in both `nav` and `price_per_share`; a supplied `nav` cannot override
it. No exact cache means `400` for transaction `POST`/`PUT`; CSV row failures
retain HTTP `200` with `success: false` (see import below). Explicitly refresh
NAV history, then retry.
There is no adjacent-date fallback, date substitution, or provider read during
validation. A refresh does not guarantee that the provider has that date.

Keep statement `units_allotted`, `fees`, `market_value`, and `paid_value` unchanged
when correcting NAV. Do not recompute them to make `nav × units` agree;
`VALUE_MISMATCH` remains a warning when the difference exceeds 1 INR.
Existing history is not silently rewritten by reads or refreshes.

**Dated folio units (#107):** A mutual fund create, edit, delete, or CSV import is rejected when the resulting history sells more units than that portfolio, scheme, and folio holds on a NAV date. Another folio, portfolio, user, or later purchase is not a source of units. Rows on one NAV date follow the stored transaction id, the same order holdings replay uses. A buy funds a same-date sale only when that buy's id is earlier. A new sale is ordered after rows already stored, and a replacement keeps its id. The NAV date decides the order; the payment date does not. Exact equality is accepted.

`POST` and `PUT` return **400**:

```json
{
  "detail": "This sale requests 15.00000000 units on 2026-03-15, but only 10.00000000 are available in this portfolio for scheme 120503, folio FOLIO-1.",
  "code": "insufficient_units",
  "requested": "15.00000000",
  "available": "10.00000000",
  "date": "2026-03-15",
  "scope": {"portfolio_id": 1, "scheme_code": "120503", "folio_number": "FOLIO-1"}
}
```

**Paid-only pending purchase (#108):** `POST /api/v1/transactions/pending-purchases` saves a known scheme, folio, INR payment, and dates when NAV or units are missing. It does not create a transaction or units. Sending `nav` or `units_allotted` is **400**. A repeated `client_request_id` is **200** and posts cash once. Cash-aware portfolios debit `PENDING_MF_PURCHASE` on the payment date. A stale `observed_cash_balance` is **409** `stale_cash`. The review queue includes the row once.

**Pending completion (#109):** `POST /api/v1/transactions/pending-purchases/{id}/completion-preview` returns the cached NAV, the statement units, the signed difference, and a `revision`. It does not infer units or write. `ready` requires a NAV date that is not after today and a class and fee that match the gap. `POST .../complete` with that revision creates one buy and changes the original cash row to `BUY_SETTLEMENT`. The same `client_request_id` with the same reviewed details returns **200**. The same id with different details is **409** `completion_conflict`. A stale revision, a future NAV date, or a second completion request writes nothing. `DELETE` of the completed transaction is **400** and keeps the cash row. Provisional NAV stays on this API and is not fetched from the review form.

`requested` and `available` are decimal strings. When the write would break a later sale, `date`, `requested`, and `available` describe that later sale and `detail` says so. CSV import stays **200** with `success: false`; the row error includes the same `code`, `requested`, `available`, `date`, and `scope`. A rejected write leaves transactions and cash unchanged. An oversold row already in the database is still returned by reads. Holdings and asset detail mark that stored timeline oversold and withhold its personal XIRR. Editing that sale below or equal to the units available is allowed. Pending purchases are not sellable units.

**Cash exception:** Only an existing BUY whose canonical NAV actually changes,
with no linked settlement/cash rows and **all** statement/cash fields unchanged,
skips historical settlement backfill. This includes unchanged portfolio, scheme,
folio, type, currency, both dates, units, fees, market/paid values,
`actual_cash_received`, and `settlement_note`. No-op updates, other edits, creates,
SELLs, and provisional payloads retain normal cash validation and settlement handling. See
[cash settlement rules](../cash-ledger.md#8-cash-aware-buysell-settlements-cash-4a-implemented).

### Provisional MF BUY (#50)

Manual `POST`/`PUT` only (never CSV import or refresh). When the exact-date cache
is missing **and** the same user's latest exact-date fetch for that scheme/date was
unsuccessful, a BUY may carry:

| Field | Rule |
|-------|------|
| `provisional_nav` | Positive decimal; stored as `nav` / `price_per_share` |
| `provisional_attempt_id` | `attempt_id` from `POST /nav/fetch-missing` (`date_unavailable`, `timeout`, `provider_failure`); same user, scheme, date; latest attempt; at most 24h old |
| `confirm_provisional_nav`, `confirm_paid_value` | Must both be `true` |
| `fees` | Required (use `0` if none); never inferred from the provisional NAV |

The backend computes `market_value` (provisional NAV × units, half-up 4 dp) and
ignores client `nav`/`market_value`. `units_allotted`, `fees`, and `paid_value`
are stored as entered; cash-aware portfolios apply normal sufficiency and
settlement (atomic rollback on failure). If exact-date cache now exists the write
is rejected (`400`); save with the cached NAV instead. Editing an existing
provisional BUY keeps its authority without a new attempt only while scheme,
NAV date, and provisional NAV are unchanged; other changes need a fresh attempt.
SELL follows the same rules ([provisional SELL and edits](#provisional-mf-sell-and-edits-51)).

MF transaction responses add `nav_source` (`PROVIDER_CACHE`, `PROVISIONAL_USER`,
or `UNKNOWN` for rows saved before #50), `nav_provisional`, and for provisional
rows `provisional_confirmed_at`, `provisional_failure_reason`, and
`provisional_superseded_by_cache` (exact-date cache has since arrived; the
transaction is not rewritten).

Every MF row also carries read-only `nav_review` (#53), computed from the
exact-date cache on each read: `null`, or `{review_class, reviewable, cached_nav,
nav_difference}` with `review_class` of `provisional`, `legacy`, `missing`, or
`cached_discrepancy` (`reviewable: true` only for the last). Refreshes and reads
never rewrite the transaction. See the
[review contract](../api-design.md#provider-only-fund-analytics-and-historical-nav-review-53).

## `GET /transactions/review`

**Auth:** Session. **Purpose:** Scoped queue of owned mutual-fund transactions that still require review (#106). Full path: `/api/v1/transactions/review`. Read-only. No provider call and no write.

Query: `portfolio_id` or `portfolio_scope=all`, with the same ownership rules as the transaction list. `display_currency` is ignored. Missing scope is all active portfolios. An unknown or inactive portfolio is `404`. Both scope parameters is `422`. A non-integer `portfolio_id` is `400`.

The body is `portfolio_scope` (`all` or `single`), `portfolio_id` (set only for one portfolio), `count`, and `transactions`. `count` is the number of transactions that have at least one required reason. Each transaction item keeps a stable `transaction_id` and lists every remaining reason: `{code, label, required: true}`, plus the existing transaction object. Reason codes are `nav_provisional`, `nav_legacy`, `nav_missing`, `nav_cached_discrepancy`, `statement_nav_conflict`, and `amount_unresolved`. A statement conflict uses the cached NAV when one exists, otherwise the recorded NAV, with the existing 0.01 INR tolerance. Charges, tax, and rounding are not reasons. A stock without mutual-fund detail is omitted.

Clearing one reason through the existing transaction edit does not remove the other reasons, does not erase stored statement evidence, and does not change the contribution coverage report.

### Provisional MF SELL and edits (#51)

A manual MF **SELL** may carry the same provisional fields and passes the same
eligibility checks as a BUY. `confirm_paid_value` confirms that `paid_value` is
the actual redemption proceeds. The backend computes `market_value`; units, fees,
`paid_value`, `actual_cash_received`, and `settlement_note` are stored as entered.
Proceeds use the existing rule: `paid_value` when greater than 0, otherwise
`units_allotted × provisional NAV − fees`. `TAX_WITHHELD` / `TAX_RELEASED` follow
`actual_cash_received` exactly as for cached-NAV SELLs.

Edits (`PUT /transactions/{id}`):

- Keep the transaction `id` and update linked cash rows in place (no duplicates);
  tax rows are added or removed as `actual_cash_received` changes.
- Reuse the stored authority without a new attempt only while **type**, scheme,
  NAV date, and provisional NAV are unchanged. Changing any of them needs a fresh
  unsuccessful attempt (`provisional_attempt_id`).
- When the exact-date cache arrives, a provisional payload is rejected (`400`);
  save without provisional fields to use the cached NAV. The row becomes
  `PROVIDER_CACHE`, its `provisional_*` provenance is cleared, and settlement is
  recalculated (a zero-`paid_value` SELL uses the cached NAV).
- A cash-aware MF edit that changes its linked cash rows returns **409** with the
  future-impact payload if any affected portfolio/currency balance would go
  negative on or after the earliest old or new row date (including the source
  portfolio when the transaction moves). The whole write rolls back.
- BUY edits keep normal sufficiency checks (`400` shortfall). The NAV-only BUY
  correction exception never applies to provisional payloads or SELLs.

Saving never contacts a provider. CSV import stays strict.

## `POST /nav/amount-preview`

**Auth:** Session + CSRF. **Purpose:** Transaction-date value for a cached NAV (#105). No provider call and no write.

**Body:** `scheme_code`, `nav_date`, `investment_date`, `units_allotted`, `paid_value`, `type` (`BUY` or `SELL`). Optional `statement_nav`.

When the exact date is cached, `market_value` is NAV × units at 4 dp. `difference` is paid value minus that market value. `direction` is `payment_above_value`, `payment_below_value`, `proceeds_above_value`, `proceeds_below_value`, or `exact`. `charge_amount` is set only for a positive cost the user may call charges. `fees_inferred` is false. `classification_required` is true when the difference is not zero. A missing date returns `status: missing` and null amounts. `statement_conflict` is true when the statement NAV is more than 0.01 INR from the cache.

A completed mutual fund `POST` or `PUT` that sends `amount_difference_class` uses this same current cached gap. `tax`, `rounding`, and `unresolved` keep a zero fee when `fees` is omitted or zero, and reject a positive fee. `charges` requires `fees` equal to the current positive gap. A class that no longer matches, including after the cached NAV changes, is **400**. Omitting the class still infers an omitted fee as paid value minus the posted market value. `PUT` that omits `statement_nav` and `amount_difference_class` keeps them while the scheme and NAV date stay the same, and clears them when the scheme or NAV date changes.

## `POST /nav/provisional-preview`

**Auth:** Session + CSRF. **Purpose:** Backend market value for a provisional BUY
or SELL before saving; read-only, no provider calls. Full path:
`/api/v1/nav/provisional-preview`.

**Body:** `{"scheme_code":"120503","nav_date":"2026-11-20","provisional_nav":"15.2885",
"units_allotted":"65.4321","attempt_id":"…"}`. Optional `type` (`BUY` default, or
`SELL`). For an existing provisional row of the same type, send `transaction_id`
instead of `attempt_id`.

**200:** `{"scheme_code":"120503","nav_date":"2026-11-20","nav":"15.288500",
"units_allotted":"65.43210000","market_value":"1000.3587","nav_source":"PROVISIONAL_USER","status":"provisional"}`.

For `type: "SELL"` with `paid_value` and `fees` (and optional
`actual_cash_received`), the response also has `type`, `calculated_proceeds`,
`tax_withheld`, and `tax_released` (4 dp strings, as settlement would record them;
all `null` when proceeds would not be positive).
**400** ineligible or invalid (`detail`, `code`), **404** unknown transaction,
**409** exact-date cache available (`code: cache_available`).

---

## `GET /nav/lookup`

**Auth:** Authenticated session. **Purpose:** Exact-date DB-only lookup; no writes
or provider calls. Full path: `/api/v1/nav/lookup`.

| Query parameter | Required | Format |
|-----------------|----------|--------|
| `scheme_code` | Yes | AMFI scheme code |
| `nav_date` | Yes | `YYYY-MM-DD` |

Example: `GET /api/v1/nav/lookup?scheme_code=120503&nav_date=2026-11-20`.

**200 (available; illustrative):**

```json
{"scheme_code":"120503","nav_date":"2026-11-20","nav":"123.456789","status":"available"}
```

**200 (missing, including non-positive or non-INR cache rows):**

```json
{"scheme_code":"120503","nav_date":"2026-11-20","nav":null,"status":"missing"}
```

`nav` is a decimal **string** or `null`, never a JSON number. Missing or invalid
query parameters return `400`; unauthenticated access is rejected.

---

## `POST /nav/fetch-missing`

**Auth:** Session + CSRF. **Purpose:** Explicitly fetch one exact-date NAV from
MFAPI after `GET /nav/lookup` reported `missing`. Never creates or edits
transactions or cash. Full path: `/api/v1/nav/fetch-missing`.

**Body:** `{"scheme_code":"120503","nav_date":"2026-11-20"}` (numeric AMFI code;
`YYYY-MM-DD`, not later than tomorrow UTC).

The backend rechecks the exact-date cache first; a usable cached NAV always wins,
even during cooldown. Otherwise it requests only that scheme/date and caches only
one positive exact-date INR observation. Adjacent dates are never cached.

**200 (illustrative):**

```json
{"scheme_code":"120503","nav_date":"2026-11-20","outcome":"fetched","nav":"123.456789",
 "status":"available","retry_after_seconds":null,"failure_category":null,"attempt_id":null}
```

| `outcome` | `status` | Meaning |
|-----------|----------|---------|
| `cache_hit` | `available` | Already cached; no provider call |
| `fetched` | `available` | Fetched and cached the exact date |
| `date_unavailable` | `missing` | Provider has no NAV for that exact date |
| `timeout` | `missing` | Provider timed out |
| `provider_failure` | `missing` | Provider error, wrong scheme, or invalid/zero/non-INR row |
| `in_flight` | `missing` | Another request is fetching this scheme/date |
| `cooldown` | `missing` | A recent attempt failed; wait `retry_after_seconds` |

For unsuccessful outcomes `failure_category` equals `outcome`. Failed attempts
start a 60-second cooldown and return an opaque `attempt_id` bound to the
requesting user, scheme, and date (`cooldown` returns it only to that user); it
can authorize a [provisional BUY](#provisional-mf-buy-50) or
[SELL](#provisional-mf-sell-and-edits-51).
In-flight claims expire after 30 seconds. A request finalizes (caches a NAV, or
starts cooldown and records `attempt_id`) only while it still holds its claim.
If its claim expired and another request claimed the scheme/date, the late
provider response is discarded: it never overwrites the cache, claim, cooldown,
or attempt evidence. The late request instead returns the current state:
`cache_hit` with the cached NAV, the replacement's `in_flight` or `cooldown`
(`attempt_id` only to the user who made that attempt), or `in_flight` with
`retry_after_seconds: 1` when the replacement's claim also expired without a
result. A late failure never returns a new `attempt_id`. A claim that expired
without being replaced still finalizes normally. **400:** invalid body. **409:** a
non-mutual-fund price row already occupies that symbol/date. Database errors are
server errors, never a cache miss.

---

## `POST /transactions/import-csv`

| | |
|---|---|
| **Auth** | Session + CSRF |
| **Body** | `multipart/form-data` field `file` |
| **Query** | Optional `portfolio_id` |

**Expected:** HTTP `200` with `success: true` on success, or HTTP `200` with
`success: false`, `imported_count: 0`, and `errors: [{row, field, message}]`
for row validation failures (all-or-nothing), including missing exact-date MF NAV
cache. Request-level errors retain their existing HTTP statuses. An Action of
`SECURITY_DELIVERY` or `SECURITY_RECEIPT` is **400** `security_migration_import_only`
on this import and on the cash preview. Nothing is posted. Ordinary actions stay
on the `200` envelope.

MF imports use the same strict cached-NAV write rule above (no provisional
exception). Missing exact-date
cache blocks import; cash-funding confirmation does not bypass NAV validation.
CSV cannot record a provisional NAV. A file with any provisional or consent
column (`Provisional NAV`, `Provisional Attempt ID`, `Confirm Provisional NAV`,
`Confirm Paid Value`, `NAV Source`, `Attempt ID`) is rejected with a row-1
`headers` error, even when the cache exists. An earlier unsuccessful
**Fetch missing NAV** does not change this. If any row fails, including after
confirmed cash-funding deposits, nothing is written: no deposits, transactions,
or settlements.

Formats: [CSV formats](csv-formats.md) · Tutorial: [Import stock transactions](../tutorials/import-stock-transactions.md)

---

## `GET /mutual-funds/schemes`

| | |
|---|---|
| **Auth** | Session |
| **Purpose** | Rank stored mutual fund schemes by name for transaction entry (#103) |

The query `q` must be 3 to 128 characters after trimming and collapsing spaces. The response lists at most 20 active stored schemes. `truncated` is true when more matches exist. Each result includes `scheme_code`, `scheme_name`, and the stored plan, option, fund house, type, and category. Empty metadata stays an empty string.

This read does not call a market provider, does not create a scheme, and does not return folio numbers or owners. No stored match is **200** with `results: []`.

### Example request

```bash
curl -s -b cookies.txt \
  "http://127.0.0.1:8000/api/v1/mutual-funds/schemes?q=hdfc%20equity"
```

### Common errors

| Status | When |
|--------|------|
| `400` | Missing, shorter than 3 characters, or longer than 128 characters |
| `401` / `403` | Not logged in |

## `GET /mutual-funds/folios`

| | |
|---|---|
| **Auth** | Session |
| **Purpose** | List the signed-in user's folio numbers for one scheme (#104) |

Required query: `scheme_code` (1–32 characters after trimming) and `portfolio_id` (one active portfolio the user owns; a positive id that fits in a signed 64-bit value). Optional `q` is a case-sensitive prefix of at most 64 characters. `portfolio_scope` is rejected.

The prefix and the selected portfolio are applied before the 20-row cap. The response lists at most 20 active numbers. The selected portfolio comes first. Equal folio strings then use portfolio name and portfolio id. `same_portfolio` is false for the user's other active portfolios, and `portfolio_name` is the label for those rows. `truncated` is true when more matching numbers exist. `folio_number` keeps leading zeros.

Each result is only `folio_number`, `portfolio_id`, `portfolio_name`, and `same_portfolio`. The read does not call a market provider, does not create a folio, and does not return units, aliases, history, or another user's numbers. No stored match is **200** with `results: []`.

### Example request

```bash
curl -s -b cookies.txt \
  "http://127.0.0.1:8000/api/v1/mutual-funds/folios?scheme_code=120503&portfolio_id=1"
```

### Common errors

| Status | When |
|--------|------|
| `400` | Missing or overlong scheme, missing, non-numeric, or oversized portfolio, or overlong prefix |
| `401` / `403` | Not logged in |
| `404` | Portfolio is missing, inactive, or owned by someone else |
| `422` | `portfolio_scope` is present |

## Related endpoints

| Method | Path | Notes |
|--------|------|-------|
| `GET` | `/transactions/filter-options` | Distinct symbols, types, date bounds |
| `PUT` | `/transactions/{id}` | Full update. An applied broker stock trade returns **409** `broker_import_locked` and is not changed. A `SECURITY_DELIVERY` or `SECURITY_RECEIPT` type returns **400** `security_migration_import_only`. |
| `DELETE` | `/transactions/{id}` | Hard delete (`204`). An applied broker stock trade returns **409** `broker_import_locked` and is kept |
| `POST` | `/transactions/import-csv/preview-cash` | Cash shortfall preview (no writes) |
| `POST` | `/transactions/broker-stock-import/preview` | Native broker stock BUY/SELL preview; no financial posts (#88) |
| `POST` | `/transactions/broker-stock-import/apply` | Apply one owned preview; replay does not duplicate trades or cash events. A new deposit or withdrawal takes the contribution-review locks before the portfolio row |
| `GET` | `/transactions/broker-stock-import/transfer-components` | Read owned posted unmatched transfer movements; creates no cash (#89) |
| `POST` | `/transactions/broker-stock-import/transfer-links` | Link an imported transfer out to an imported transfer in; creates no cash (#89) |
| `GET` | `/statement-corrections/candidates` | List estimated deposits, posted sources, and trades for one owned portfolio (#94) |
| `POST` | `/statement-corrections/preview` | Review estimated funding, a retained deposit, and a source-backed trade. Posts nothing (#94) |
| `POST` | `/statement-corrections/apply` | Apply one correction revision. Replay does not post again |
| `GET` | `/statement-corrections/{id}` | Read the stored report and the applied effect audit |

## Next

- [Fixed deposits API](api-fixed-deposits.md)

## Related

- [Transactions source of truth](../concepts/transactions-source-of-truth.md) · [API reference](api-reference.md)


## Stock Name identity

The Add transaction form searches `GET /api/v1/stocks/search` and requires explicit catalog selection or advanced statement identity. Stored quote currency and listing are shown separately from display currency. The additive identity contract, private manual review and backward compatibility are documented in [API design](../api-design.md#stock-catalog-search-and-identity-113).


## Stock price plausibility

The form uses cached, compatible OHLC evidence. A Price mismatch can save for review; missing or incompatible data is Verification unavailable. Expand the reference details to inspect Low/High, Open/Close and provenance. Structural validation remains mandatory. See [API design](../api-design.md#stock-price-plausibility-114).

Explicit stock reference fetching: `POST /transactions/stock-price/fetch`
(`stock_asset_id`, `date`). It reports provider outcome and retry delay without
changing the execution price. Accept an owned statement price using
`POST /transactions/{id}/stock-price/exception` with `revision` and `reason`.
A reviewed exception retains its original comparison and does not imply Within range.
