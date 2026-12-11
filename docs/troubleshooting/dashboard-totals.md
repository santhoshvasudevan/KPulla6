# Dashboard totals differ from transaction payments

## Symptom

Dashboard Current Value or Total Invested does not match a sum of transaction
amounts. Allocation amounts may also appear much larger than the headline value.

## Likely causes

- Dashboard uses the selected display currency; transaction amounts remain in
  their native currency. Compare INR with INR, not INR transactions with EUR KPIs.
- `total_invested` means remaining FIFO cost basis plus included fixed-deposit
  principal, not lifetime BUY payments, net deposits, broker cash, or opted-in
  bank cash. Sold lots are removed at acquisition cost. Stock/MF FIFO basis
  excludes fees under the existing rule.
- `unrealized_pl` is remaining investment value minus that cost. It does not
  increase because cash moved between the broker account and an included bank
  account. `current_value - total_invested` is a different gap once cash is
  included in Current Value.
- `current_value` uses remaining units times latest cached prices/NAVs, plus
  included broker cash, fixed-deposit principal, and opt-in bank cash. It is not
  the sum of historical payments or a live provider quote.
- Missing purchase/switch history can produce oversell warnings. A NAV verified
  badge verifies price inputs; it does not prove holdings history is complete.
- **Confirmed allocation bug:** native stock/MF holding values were added to
  allocation buckets without conversion, then labelled as display currency.
  Headline totals could be correct while allocation values were wrong.
- **Confirmed FD valuation bugs (#36):** current FD conversion preloaded only
  same-day FX, so an eligible Friday rate was ignored on Sunday and FD principal
  disappeared with a missing-FX warning. Separately, FD amounts already in
  display currency could be merged with investment amounts still in portfolio
  valuation currency and converted again (for example INR 100,000 FD + INR 100
  stock at 0.01 → EUR 11 instead of EUR 1,001).
- **Confirmed bank-cash FX gap (#37):** opted-in bank balances used the same
  same-day-only FX preload, so weekend valuation could drop bank cash while
  native INR reporting remained correct.

## Quick checks

1. Confirm the dashboard portfolio scope and display currency. Match the same
   portfolio and all transaction pages; filters and pagination affect visible rows.
2. Inspect `GET /api/v1/portfolio/summary?include_timeseries=false` with the same
   scope/currency. Review `fx_status`, `warnings`, `cash_summary`, and
   `allocation_buckets.currency` / `fx_status`.
3. Reconcile remaining lots per asset and, for mutual funds, per folio. Use cached
   NAVs/prices for current valuation. Do not treat SELL proceeds as cost removed.

**Example:** 100 units bought at NAV INR 42.50 have FIFO cost basis INR 4,250.
If the actual payment is INR 4,255 and current NAV is INR 50, the remaining basis
is still INR 4,250 and current value is INR 5,000. At cached INR-to-EUR 0.01, the
dashboard shows EUR 42.50 and EUR 50, not the INR payment total.

## Fix

1. Use the corrected backend: allocation now converts native stock/MF values
   using cached FX before adding them to display-currency buckets. Missing FX
   excludes unconvertible amounts and marks allocation partial; it never silently
   labels INR as EUR. No provider calls are made during rendering.
2. Reload the dashboard to discard any pre-fix in-memory summary response.
3. Hover the KPI labels for their definitions. To compare with INR transactions,
   select INR as display currency; do not change stored transactions for display.
4. Review source statements for oversells or incomplete switch/purchase history.
   Do not invent purchases, alter units, or delete transactions to force totals
   to agree. Data corrections require a separately verified source.

The headline arithmetic was independently reconciled against recorded MF lots
and cached NAVs during diagnosis. It was not changed to use gross BUY payments.
A separate lifetime-purchases metric would be a distinct product requirement.

## Verify

### Dashboard errors with an unavailable mutual-fund value

Before the 2026-11-26 release correction, **All Portfolios + EUR** could return
HTTP 500 from Summary or Value History when an active mutual fund had missing or
conflicting NAVs. Portfolio XIRR attempted to convert a null terminal valuation
through FX. An INR request could instead incorrectly report missing FX.

The corrected behavior is HTTP 200 with unavailable current value / XIRR and a
valuation warning. This does not mean zero value or missing exchange rates.
Inspect the affected folio's NAV warnings and source statements; do not add cash,
invent a NAV or change units to bypass the warning. A later valid cached provider
NAV restores current valuation, without filling earlier genuinely unknown days.
Read endpoints do not fetch providers or rewrite transactions.

Regression check: `DJANGO_TEST_USE_SQLITE=1 .venv/bin/python -m pytest -q tests/test_mf_unavailable_dashboard_api.py`
from `backend/`.

```bash
cd backend
DJANGO_TEST_USE_SQLITE=1 .venv/bin/python -m pytest \
  tests/test_mutual_fund_summary_performance_api.py \
  tests/test_fd_valuation_fx_consistency.py \
  tests/test_bank_cash_valuation_fx_consistency.py \
  tests/test_fd_bank_history_fx_boundary.py \
  tests/test_fd_bank_valuation_integration_35.py \
  tests/test_native_fd_bank_zero_investment_fx.py -q
```

**Expected:** tests pass, including INR-to-EUR allocation, missing-FX cases,
FD weekend lookback / single-conversion oracle (EUR 1,001 / native INR 100,100),
native FD/bank-only INR without false FX, and integrated dual-currency
headline/history parity. With complete positive-valued holdings and available FX,
allocation values should reconcile with headline value within rounding for the
same scope and currency. Headline and transaction values must remain unchanged
by the allocation fix.

## Related

- [Troubleshooting overview](index.md)
- [API design: summary metrics](../api-design.md)
- [Cash ledger](../cash-ledger.md)
- [Missing prices or NAVs](missing-prices-navs.md)
