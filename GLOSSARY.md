# KPulla6 portfolio reporting

## Language

**Provider category**:
The fund category reported by the NAV provider for a scheme. A provider subcategory is the more specific grouping within that category.

**Portfolio asset class**:
The classification used for exposure totals and filters such as Equity and Debt. It is independent of the category supplied by the fund provider.

**Confirmed FD interest**:
Interest recorded as paid or reinvested for the fixed deposit term that earned it, including a delayed payout once confirmed. Expected or pending amounts and reversed payments are excluded from actual interest totals.

**Current Value**:
The value of remaining investments plus included broker cash, bank cash and fixed deposits in the selected display currency.

**Total Invested**:
The remaining FIFO purchase cost of stocks and mutual funds, excluding fees, plus included fixed-deposit principal and bank-cash basis. Broker cash and sold purchase lots are excluded; this is not lifetime deposits or gross purchases.
_Avoid_: Total contributions, lifetime invested

**Unrealized P/L**:
The current value of remaining investments less their remaining cost basis. Broker and bank cash balances do not contribute investment profit or loss.

**Realized P/L**:
Profit or loss from sold investments plus recognized fixed-deposit returns.

**Total P/L**:
Realized P/L plus Unrealized P/L. Cash balances are excluded.

**XIRR**:
The annualized money-weighted return accounting for the amounts and dates of investor cash flows. Cash-aware portfolio returns include cash in terminal wealth.

**Benchmark delta**:
The annualized average daily difference between portfolio and benchmark returns, measured over aligned dates in the selected comparison period.

**Data status**:
An indication of valuation-data availability and reporting warnings, not investment quality.


**Cash Allocation %**:
The share of Current Value held as broker cash plus eligible bank cash in the selected display currency. When totals are nonpositive or required valuations or FX are missing, the metric is unavailable rather than shown as zero.

**Allocation History**:
A time series of Equity, Debt, Cash and Other proportions using the same classification rules as the current allocation preview. Missing valuation or FX points remain explicit gaps and are not interpolated as complete history.

**Known Net Contributions**:
Known external deposits minus withdrawals since inception for the selected scope, converted with historical-date cached FX. Partial coverage is labeled; income, investment gains and internal transfers are excluded.

**Opening Capital**:
Unknown earlier wealth acknowledged by a reconciled opening checkpoint. It is reported separately from Known Net Contributions and is not treated as a recorded deposit.

**Contribution Coverage Status**:
One of Complete from inception, Reconciled since date, or Needs review. Confirmation is tied to a reviewed evidence revision and becomes stale after relevant source or evidence edits.

**Excess Withdrawal Review Warning**:
A persistent warning when cumulative known withdrawals exceed recorded contributions while cash sufficiency still allows the withdrawal. It does not mark the entry invalid and does not replace insufficient-cash rejection.
