# KPulla6 portfolio reporting

## Language

**Portfolio**:
A reporting group of investments and cash that may span multiple financial accounts. A transfer between accounts included in the same portfolio is internal to that portfolio.

**Portfolio Account**:
A real-world securities or cash account included in a portfolio, with its own balance and activity history.

**Statement correction**:
A reviewed replacement of estimated funding, a retained broker deposit, or a buy or sell with values taken from broker or linked savings evidence. The preview names the source. Apply reverses estimated funding on its own date, posts a retained deposit once, or updates the trade through the settlement service. Original rows, the actor, the time, and the reason stay inspectable. The correction is not applied to live portfolio data from the product workflow alone.

**Internal Portfolio Transfer**:
A movement between accounts included in the same portfolio. It changes the account balances without changing the portfolio's net contributions. A recorded Broker-to-savings transfer is one same-currency pair from broker cash to a linked, included savings account. Both legs share one identity. A new savings credit uses the transfer date. An explicitly chosen statement deposit keeps its own date and source. Neither leg is an external contribution or investment profit. A savings statement deposit is account cash. The word Deposit does not make it an external contribution. Linking it to an outgoing broker transfer records that review and does not post a second cash amount. If the deposit and the transfer were already both posted, the link is refused and neither balance changes.

**Provider category**:
The fund category reported by the NAV provider for a scheme. A provider subcategory is the more specific grouping within that category.

**Scheme Code**:
The stored identifier of one mutual fund scheme. It distinguishes schemes that share a name. Name search lists stored schemes after three characters, including plan and option when those are stored. The code is filled only after an explicit selection and stays read-only. Typing a name does not select a scheme or create one.

**Pending Investment**:
A record of investment activity awaiting the information or verification needed to finalize it. It preserves the known payment and details without asserting an unknown NAV or allotted units.

**Pending Redemption**:
An executed sale of known mutual fund units awaiting verification of its details or receipt of its proceeds. Redeemed units are unavailable for another sale, and proceeds awaiting receipt are distinct from received cash.

**Pending Allocation**:
The portion of portfolio value represented by pending purchase payments or redemption receivables rather than completed holdings or received cash. It is a temporary reporting bucket, not an investment asset class.

**Portfolio asset class**:
The classification used for exposure totals and filters such as Equity and Debt. It is independent of the category supplied by the fund provider.

**Confirmed FD interest**:
Interest recorded as paid or reinvested for the fixed deposit term that earned it, including a delayed payout once confirmed. Expected or pending amounts and reversed payments are excluded from actual interest totals.

**Current Value**:
The value of remaining investments plus included broker cash, bank cash, fixed deposits and pending investment amounts in the selected display currency, counted once. Totals containing estimated pending values are labeled estimated; missing essential values are not treated as zero.

**Total Invested**:
The remaining FIFO purchase cost of stocks and mutual funds, excluding fees, plus included fixed-deposit principal. Broker cash, bank cash and sold purchase lots are excluded; this is not lifetime deposits or gross purchases.
_Avoid_: Total contributions, lifetime invested

**Unrealized P/L**:
The current value of remaining investments less their remaining cost basis. Broker and bank cash balances do not contribute investment profit or loss.

**Realized P/L**:
Gross sale gains plus recognized fixed-deposit returns and net credited dividends, bond coupons, and broker or bank cash interest, minus recorded trading costs, sale withholding, and other recorded tax, plus a proven refund. Each amount is counted once. A fee or tax already inside a net credit is not deducted again. Gross and withholding are kept when the source supplied them. A missing withholding is left blank, including a blank imported tax cell; an explicit zero stays zero. When one event in a line cannot be converted, converted events of that same kind stay in the total and the line is marked partial. Cash principal, bond redemption principal, and internal transfers are excluded. A service-fee refund is a positive FEE_REFUND ledger row, including a native fee_refund import. A tax release, a deposit, or an unclassified cash amount is not a service-fee refund. Purchase fees stay out of Total Invested.

**Cash Interest Earned**:
Net interest credited on broker or bank cash balances after reported withholding, included once in Realized P/L. It is income, not an external contribution or an unrealized gain; an unreported tax breakdown is not inferred.

**Total P/L**:
Realized P/L plus Unrealized P/L, including recognized income. Cash principal is excluded.

**XIRR**:
The annualized money-weighted return accounting for the amounts and dates of investor cash flows. Cash-aware portfolio returns include cash in terminal wealth.

**Benchmark delta**:
The annualized average daily difference between portfolio and benchmark returns, measured over aligned dates in the selected comparison period.

**Data status**:
An indication of valuation-data availability and reporting warnings, not investment quality. On the dashboard it is Portfolio Health and the warning banners, not a headline card.


**Cash Allocation %**:
The share of Current Value held as broker cash plus eligible bank cash in the selected display currency. When totals are nonpositive or required valuations or FX are missing, the metric is unavailable rather than shown as zero. Allocation Preview does not repeat it as its own headline; a cash bucket row shows that bucket's share.

**Performance panels**:
Cumulative return, drawdown, and daily cash-flow-adjusted return for the same dates. Portfolio value shown beside them is the cached valuation in the display currency, not the return index applied to a starting balance. A missing valuation or return stays on its own date.

**Allocation History**:
A time series of Equity, Debt, Cash, Other and applicable Pending proportions using the same reporting rules as the current allocation preview. The current table is the `as_of` observation. Historical dates are inspected separately and do not replace it. Estimated values are qualified; missing valuation or FX points remain explicit gaps and are not interpolated as complete history.

**Known Net Contributions**:
Known external deposits minus withdrawals since inception for the selected scope, converted with historical-date cached FX. Partial coverage is labeled; income, investment gains and internal transfers are excluded.

**Opening Capital**:
Unknown earlier wealth acknowledged by a reconciled opening checkpoint. It is reported separately from Known Net Contributions and is not treated as a recorded deposit.

**Contribution Coverage Status**:
One of Complete from inception, Reconciled since date, or Needs review. Confirmation is tied to a reviewed evidence revision and becomes stale after relevant source or evidence edits.

**Excess Withdrawal Review Warning**:
A persistent warning when cumulative known withdrawals exceed recorded contributions while cash sufficiency still allows the withdrawal. It does not mark the entry invalid and does not replace insufficient-cash rejection.

**Broker stock import**:
A reviewed import of executed stock or ETF buys and sells from a native broker file. Preview does not post. Apply creates one trade and its linked cash settlements for each new provider reference on that portfolio.

**Security listing mapping**:
A user-verified link from an ISIN to one active stock or ETF listing and its currency. The security description, provider reference, and price are not a mapping.

**Provider event identity**:
The portfolio, provider reference, and component role that identify one imported broker event. A security movement, its cash settlement, and a nontrade cash event may share a reference without becoming the same row, and the same reference in another portfolio is a different event.

**Broker cash import**:
A reviewed import of native broker deposits, withdrawals, dividends, interest, fees, tax, tax refunds, and transfer movements. The amount is the posted cash. Income tax and fee columns are source detail and are not posted again. A transfer stays unmatched until the user links one posted out movement to one posted in movement. That list is read-only, and the link does not create cash. An imported deposit or withdrawal takes the same contribution-review locks as a manual deposit before the portfolio row is locked.

**Savings funding classification**:
An evidence-backed determination of whether an existing savings deposit or withdrawal crosses the portfolio boundary as external funding. Its retained review history distinguishes proven external funding, unresolved provenance and internal transfers without creating cash.
