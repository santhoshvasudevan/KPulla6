# API — analytics

**Mutual funds:** Asset Detail and Compare return native-INR NAV-only fund metrics,
independent of personal trades and display currency. Responses expose
`performance_basis`, `coverage` and separate native-INR `personal_metrics`
(`basis: native_inr`, status `calculated` or `unavailable`).
See [the MF contract](../portfolio-finance/17-mf-nav-performance.md) for missing-data,
partial-period, benchmark, and personal-XIRR semantics. Portfolio metrics remain
cash-flow-adjusted; this does not authorize a portfolio formula change.

On Compare, optional `folio_number` filters each MF subject's personal scope;
an absent or unauthorized folio for either MF subject returns 404. Omission keeps
combined-folio personal metrics. This never filters the fund NAV history.

Portfolio summary, performance series, and Metric Sheet endpoints. Deep spec: [api-design.md](../api-design.md) § Phase 9–10 and analytics.

**Base URL:** `http://127.0.0.1:8000/api/v1` · **Auth:** Session — [API authentication](api-auth.md)

!!! note "Screenshot placeholder"
    **Shows:** Dashboard KPIs + performance chart.  
    **Backlog:** [dashboard-overview.png](../maintenance/docs-visual-backlog.md)

!!! note "Screenshot placeholder"
    **Shows:** Metric Sheet quantitative statistics panel.  
    **Backlog:** [metric-sheet-preview.png](../maintenance/docs-visual-backlog.md)

---

## `GET /portfolio/summary`

| | |
|---|---|
| **Auth** | Session |
| **Purpose** | Dashboard headline KPIs |

### Query parameters

| Param | Default | Notes |
|-------|---------|-------|
| `include_timeseries` | `true` | `false` skips series build |
| `portfolio_scope` / `portfolio_id` | all | Scope rules |
| `display_currency` | settings | `EUR`, `USD`, `INR`, … |

### Example request

```bash
curl -s -b cookies.txt \
  "http://127.0.0.1:8000/api/v1/portfolio/summary?include_timeseries=false&portfolio_scope=all"
```

### Example response shape (200)

```json
{
  "total_invested": 50000.0,
  "current_value": 52000.0,
  "realized_pl": 1000.0,
  "unrealized_pl": 1000.0,
  "total_pl": 2000.0,
  "xirr": 0.12,
  "display_currency": "EUR",
  "warnings": []
}
```

Uses **cached** prices and FX only — no live market calls on GET.

## `GET /portfolio/dashboard-valuation-pair`

Opt-in saved Summary and default 1Y Value History for the signed-in Dashboard default. Off by default. Lookup binds one resolved identity and fails closed on a later identity change or uncovered source change. After a covered `POST /transactions` commit, the prior pair can remain visible with `freshness` `updating` or `update_failed` until refresh publishes or the client falls back, and only while the current covered fingerprint still matches the authorized revision. Optional additive groups may include the default 1Y Metric Sheet, default ALL Allocation History, Known Net Contributions, contribution coverage reconciliation, and transaction review. Each group is checked independently for payload, freshness, and coverage; a group miss does not hide the pair or another group. Coverage is snapshotted around the group calculator, and a later group-only change drops only that group. `POST /portfolio/dashboard-valuation-pair/check` is a no-store version check and never enqueues. Dashboard follows `next_check_ms` only inside one finite visible observation window and does not apply a decreasing pair version. `POST /portfolio/dashboard-valuation-pair/retry` requeues failed work only. Matching synthetic fingerprints may be labeled `current`. `updating`, `update_failed`, and `saved_not_established_current` stay distinct. Misses return `{ "status": "unavailable" }` and the client uses the independent reads. `GET /portfolio/dashboard-linked-range` returns a prepared daily Value History and linked Metric Sheet for `7D`, `30D`, `YTD`, `1Y`, `3Y`, `5Y`, or `ALL` on the same saved scope and currency. The pair check may attach the active non-default range only when that linked version matches the current pair. Neither read builds. A linked miss falls back independently and does not hide the default pair. Linked publication refuses when the parent generation or identity has moved. A check that sends `accept_patch` may return a daily dated patch only for an exact retained base whose stored owner, scope, membership, and currency still match. A rebind with the same dates, or a legacy row without provenance, returns the full authorized payload. Detail: [api-design.md](../api-design.md).

`total_invested` is remaining stock/mutual-fund FIFO cost, excluding fees and sold lots, plus included fixed-deposit principal. Broker and bank cash stay in `current_value` and allocation, not in `total_invested` or `unrealized_pl`.

`realized_pl` adds net credited dividends, bond coupons, broker cash interest, included savings interest, and recognized fixed-deposit income to gross sale gains, then subtracts recorded trading costs, sale withholding, and other recorded tax, and adds proven refunds. Each amount is counted once. `realized_breakdown.lines` reports Sale gains, the income lines, Trading costs, Sale withholding, Taxes, and Refunds with the same labels the dashboard shows. `gross` and `withholding` are null when the source did not supply them. An explicit withholding of zero stays zero. A line with `detail_status` `fx_unavailable` has a null `net` and is not included in `realized_pl`. A line with `detail_status` `fx_partial` includes only the events that converted. `realized_breakdown.fx_status` is `fx_partial` when some events converted and some did not, and `fx_unavailable` when none of the unconverted line's events converted.

---

## `GET /portfolio/performance`

| | |
|---|---|
| **Auth** | Session |
| **Purpose** | Performance chart series |

### Query parameters

| Param | Default | Options |
|-------|---------|---------|
| `metric` | `value` | `value`, `cumulative_return`, `twror` |
| `range` | `1Y` | `7D`, `30D`, `YTD`, `1Y`, `3Y`, `5Y`, `ALL` |
| `benchmark` | — | Index symbol (return metrics only) |
| `portfolio_scope` / `portfolio_id` | all | Scope |
| `display_currency` | settings | FX display |

### Example request

```bash
curl -s -b cookies.txt \
  "http://127.0.0.1:8000/api/v1/portfolio/performance?metric=twror&range=1Y"
```

**Expected:** JSON array of `{ "date", "value", "metric", "currency" }` points (or wrapped object with `warnings`).

---

## `GET /analytics/performance-metrics`

Portfolio **Metric Sheet** — quantitative statistics for the selected range. Portfolio responses include `performance_panels`: aligned cumulative return, drawdown, daily return, and cached portfolio value. The asset endpoint does not.

### Common query parameters

`portfolio_scope`, `portfolio_id`, `range`, `display_currency` — see [api-design.md](../api-design.md).

---

## Related analytics endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/analytics/assets/{asset_symbol}/performance-metrics` | Asset Metric Sheet |
| `GET` | `/analytics/compare` | Two-asset compare |
| `GET` | `/portfolio/holdings` | Holdings + allocation |

## Common errors

| Status | When |
|--------|------|
| `400` | Invalid `metric`, `range`, or currency |
| `404` | Unknown portfolio |
| `422` | Invalid benchmark or scope combination |

Tutorial: [Read the dashboard](../tutorials/read-the-dashboard.md) · Concept: [Metric Sheet](../concepts/metric-sheet.md)

## Next

- [Reference overview](index.md)

## Related

- [Portfolio performance](../concepts/portfolio-performance.md) · [Cached market data](../concepts/cached-market-data.md)

## Estimated bond values

Verified bond holdings with no applicable cached market price use remaining FIFO purchase costs, excluding fees. Holdings identify `price_status: "estimated_purchase_price"`; dated allocation/value observations expose `estimated`, `qualifier` and `valuation_basis: "bond_purchase_price"`. Allocation History also marks its Debt bucket and names the estimated symbols. Performance panels and warnings qualify dependent return calculations. Cached market prices take precedence; source transactions, cash and the price cache are unchanged. See [the valuation contract](../api-design.md#get-apiv1portfolioallocation-history) and [product rule](../product-rules.md#bond-purchase-price-fallback-11-december-2026).
