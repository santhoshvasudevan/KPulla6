# Read the dashboard

Interpret headline KPIs, the performance chart, and Metric Sheet preview.

## Prerequisites

```bash
make dev
make refresh
```

Sign in: [Login and first use](../getting-started/login-and-first-use.md)

## Steps

### 1. Open the dashboard

http://127.0.0.1:5173/

<div class="screenshot-placeholder" markdown="1">
!!! warning "Screenshot pending — dashboard overview"
    **Save as:** `docs/assets/images/dashboard-overview.png`  
    **Capture when:** logged in at `/` with KPI cards, allocation, and performance chart visible.  
    **Notice:** Portfolio scope and display currency in the sticky header.  
    **Workflow:** [How to capture screenshots](../maintenance/docs-visual-backlog.md#how-to-capture-screenshots)  
    **Troubleshooting:** [Missing prices or NAVs](../troubleshooting/missing-prices-navs.md) if KPIs look empty.
</div>

### 2. Set scope and currency

Use the header **Portfolio view** and **Display currency** selectors.

To choose what a fresh Dashboard visit opens, save **Dashboard default Portfolio** on Settings. That can be All Portfolios or one owned active Portfolio. After you save, the next Dashboard visit uses that default. Changing the header Portfolio view does not rewrite the saved default. Other pages still start on All Portfolios.

**Expected:** KPIs and chart update for the selected scope. After a reload, Dashboard uses the saved default and display currency.

### 3. Read headline KPIs

Current Value and the market-data refresh time are in the page header. The five headline cards are powered by `GET /api/v1/portfolio/summary?include_timeseries=false` and `GET /api/v1/portfolio/net-contributions`:

| KPI | Meaning (short) |
|-----|-----------------|
| Current Value | Header only. Holdings, included cash, and fixed deposits at cached prices. |
| Net Contributions | Known external deposits minus withdrawals. Partial history is labeled on the card. |
| Total P/L | Realized plus unrealized. |
| Realized P/L | Gross sale gains plus net credited income, minus recorded trading costs, sale withholding, and other taxes, plus proven refunds. The breakdown under the cards lists those lines. Unknown withholding is not shown as zero. A partial line includes only amounts that could be converted. |
| Unrealized P/L | Value of remaining investments minus their remaining cost. Cash principal is excluded. |
| XIRR | Money-weighted return (when computable) |

Total Invested and the cash-account rows are below the headline. Allocation Preview shows the bar and each bucket. It does not repeat a Cash Allocation % headline. Allocation History keeps the selected range. Its table is the current as-of allocation. Hover, focus, or the date buttons inspect an earlier date without changing that table. A missing date stays missing. Use the info button on a metric to read its definition. Portfolio Health lists review items such as missing prices, FX, contribution coverage, and a count of transactions that still require review. That count opens the transaction review list, which is separate from contribution coverage.

API detail: [Analytics API](../reference/api-analytics.md)

### 4. Use the performance chart

Powered by `GET /api/v1/portfolio/performance`:

- **Metrics:** Value, Cumulative return, TWROR
- **Range:** 7D, 1M, 1Y, ALL, etc.
- **Benchmark:** optional overlay (cached index prices)

Below Metric Sheet, cumulative return, drawdown, and daily return share that range. Inspect a date to see portfolio value in the display currency and the three percentages. A missing date stays missing.

### 5. Scroll to Metric Sheet

Portfolio quantitative statistics for the selected range.

!!! note "Screenshot pending — Metric Sheet"
    **File:** `metric-sheet-preview.png` — out of scope for this pass. See [visual backlog](../maintenance/docs-visual-backlog.md).

Concept: [Metric Sheet](../concepts/metric-sheet.md)

## You are done when…

- [ ] KPIs show numbers (not all zeros) after `make refresh`
- [ ] Performance chart renders for at least one range
- [ ] No blocking warning banner (or you know why it appears)

## Troubleshooting

| Issue | Page |
|-------|------|
| Missing/stale values | [Missing prices or NAVs](../troubleshooting/missing-prices-navs.md) |
| Slow load | [Dashboard is slow](../troubleshooting/dashboard-slow.md) |

## Next

- [Portfolio performance](../concepts/portfolio-performance.md)

## Related

- [Analytics API](../reference/api-analytics.md) · [Investigate dashboard performance](../how-to/investigate-dashboard-performance.md)

Allocation History can have a gap while a security was held if valuation inputs are missing. The warning below the chart names the asset, affected dates, and number of observations. Verified bonds have one explicit exception: when no cached bond price applies to a date, the remaining lots use their original purchase prices, excluding fees, and the chart labels those dates **Estimated bond value at purchase price**. Each lot stays at its own purchase price until sold or redeemed. A real cached market price takes precedence from its date. The assumption also applies to bond holdings and portfolio value history, and qualifies dependent returns. Other missing prices and FX remain unavailable. Estimated bond values are not written into the historical-price cache.
