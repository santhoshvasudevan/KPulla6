# Architecture Decisions — KPulla6

## 2026-12-08 — Completing a pending purchase reuses its payment (#109)

- Confirmation is a separate preview and confirm. The cache filling in, or a preview by itself, does not create units. Statement units are required. The server does not divide the payment by the NAV.
- The completed buy is a normal transaction. The original cash row changes from `PENDING_MF_PURCHASE` to `BUY_SETTLEMENT` and links to that buy. Amount and payment date stay. `sync_mutual_fund_settlement` is not called, so a second debit is not created. A non-cash-aware purchase still has no cash row.
- After completion the explicit pending point stops. The existing half-open buy-settlement interval covers the days from payment until the NAV date. Same-day payment and allotment add no pending interval. Deleting the holding is refused so that cash posting cannot be removed or refunded by the delete path.
- The review form completes only with exact cached NAV. A future NAV date is refused so the pending value is not removed before a holding exists. Provisional completion stays on the API, using the existing unsuccessful exact-date fetch and confirmations, and this screen does not call a provider. The revision binds the statement NAV and those confirmations with the payment, date, units, class, and fees. An exact retry replays; the same request id with different reviewed details conflicts.

## 2026-12-08 — A paid mutual-fund purchase can be saved before allotment (#108)

- The row is `PendingMutualFundPurchase`, not a zero-quantity transaction and not a nullable completed mutual-fund detail. It stores the owned portfolio, stored scheme, folio, payment date, optional intended NAV date, and positive paid value. It does not store a NAV or units.
- Cash-aware portfolios post one negative `PENDING_MF_PURCHASE` entry on the payment date through the existing ledger sufficiency check. The entry is internal, so it is not a contribution. Repeating `client_request_id` returns the same row. Non-cash-aware portfolios store the review row only.
- Value uses the same pending-point boundary as a delayed completed buy. The explicit cost stays open from the payment date because no units exist yet. A completed buy's settlement interval is unchanged and cannot also match this entry. The amount is estimated pending value, not Total Invested and not spendable cash. Missing FX leaves the headline and the Pending bucket unavailable. Completion reuses this payment (#109).

## 2026-12-08 — Mutual fund unit availability is checked at the write (#107)

- The dated unit check lives in framework-independent `finance/mutual_fund_units.py`. Create, edit, delete, and CSV import call it under one folio-row lock for the owned portfolio, scheme, and folio. A move locks and checks both folios.
- Same-date rows are applied in stored transaction id order, matching holdings replay. A buy funds a same-date sale only when that buy's id is earlier. A new row sorts after every stored id. Replacing a row keeps its id. A later purchase does not fund an earlier sell. Units compare at 8 decimal places. A pre-existing oversold sale stays readable and is not rewritten unless the edit changes that sale and it still asks for more units than are available. Holdings, asset detail, and summary flag that stored timeline and withhold the holding's personal XIRR. Stock oversell detection is unchanged.
- The API reports `insufficient_units` with the failing requested units, available units, NAV date, and scope. Pending purchases and pending redemptions are not part of this check.

## 2026-12-08 — Mutual fund scheme search selects a stored code (#103)

- Name search reads active stored `MutualFundProfile` rows after three characters. It does not call a market provider and does not create a scheme.
- Ranking is exact name, exact code, name prefix, word prefix, substring, then code prefix. Equal ranks use the shorter name, then the name, then the scheme code. The response is capped at 20.
- The form fills the code only when the investor clicks a row or confirms the highlighted row with the keyboard. The code is read-only. Editing the name, clearing it, or leaving the mutual fund form drops that code. A late search result cannot restore it.
- Date assistance, pending purchases, and stock name search remain later tickets. Owned folio suggestions are #104. The rest of the 6 December 2026 entry decision is unchanged.

## 2026-12-08 — Owned folio suggestions fill a number only (#104)

- Suggestions read the signed-in user's active folio rows for the selected scheme. The selected portfolio is ranked first. Another owned portfolio is labeled and is not a destination change.
- A suggestion writes the folio string into the form. Posting still uses the form's portfolio, scheme, and folio number, so the same string in a second portfolio is a separate folio. Leading zeros stay part of that string.
- The list is authenticated, capped, and free of units, aliases, and other users' numbers. Pending purchase workflow is unchanged.

## 2026-12-08 — Statement correction choices are listed and trades apply together (#94)

The correction screen lists estimated deposits, posted sources, and trades for the selected portfolio. The person chooses one. The list shows the date, account, amount or units, reference, and id, and it does not include the raw statement line. A posted source that already replaced an estimated deposit cannot replace a second one. Edited trades are stored, then their settlements are written in one batch. Apply compares that stored chronology with the review and rolls the correction back if they differ.

## 2026-12-07 — Historical statement correction is source-backed and revision-bound (#94)

- One preview can replace an estimated broker deposit, replace an estimated savings deposit that is already linked to that broker account, edit a buy or sell to a broker source, and post one retained broker deposit. Amounts and dates come from the named source. The client cannot supply them.
- Estimated funding is reversed on its own date. The source row stays. Both are not effective. Original rows and the actor, time, and reason remain on the correction report. Protected settlement rows are not edited directly. Trade cash is rewritten by the existing settlement sync.
- Apply locks bank accounts, the portfolio, and the contribution-review guards before it writes. It checks the combined chronology, not each row in isolation. A stale history, a changed account link, or a mid-write failure leaves the books unchanged. Replay does not post twice.
- This does not confirm contribution coverage and does not authorize a correction of the live portfolio.

## 2026-12-07 — Broker corporate actions post once and do not invent cash (#91)

- A split, a zero-cost receipt, and a security migration reuse the broker preview, the listing choice, and the transaction validation. They do not post cash. A reported notional, fee, or tax on those rows stays on the source component.
- The same portfolio is the same-owner scope for a migration. The user names the delivery source row and the receipt source row. Matching quantities are not a pair. The receipt takes the FIFO cost of the shares delivered, and the delivery does not realize a gain.
- A cancellation of a row that this file has not posted is retained with the original and neither is posted. A later file that repeats that retained source or its cancellation posts nothing. A cancellation of a row that already has a transaction is refused, including when the later file also contains a sell. This import does not delete, edit, or offset that posted row. An audited correction remains later work.
- `SECURITY_DELIVERY` and `SECURITY_RECEIPT` are finance and native-import types. Public transaction create, update, and generic CSV import reject them. Only the verified same-portfolio pair posts them.
- Bonds, cross-portfolio security migration, and a correction of an already posted corporate action are out of scope.

## 2026-12-07 — Native broker nontrade cash uses the existing ledger types (#89)

- Deposits, withdrawals, dividends, interest, fees, tax, and tax refunds post as the existing ledger types. The file amount is the only cash movement. Withholding or a fee shown beside a net dividend is stored on the import component and is not posted again. A tax refund is `TAX_RELEASED`, so it is not a contribution.
- Transfer rows post `TRANSFER_IN` or `TRANSFER_OUT` and stay out of external flows and net contributions until a later review changes that rule. The importer does not pair equal amounts. The caller reads their own posted unmatched movements, including a counterpart from an earlier apply, and chooses one out and one in. That link is idempotent and creates no cash and no Cash-8 transfer group.
- A native import that posts a new deposit or withdrawal uses the same contribution-review lock order as a manual deposit, before the portfolio row lock. Replay and other imported events do not take that lock.
- Contribution-coverage `TRANSFER_PAIR` evidence, savings-account matching, and a distinct fee-refund ledger type are later work. An unrecognized action blocks the file. Headline realized profit still follows the current FIFO and fixed-deposit rules.

## 2026-12-07 — Native broker stock trades post through the existing settlement boundary (#88)

- Preview stores a proposal and does not post trades, settlements, or ISIN mappings. Apply is atomic, owned, and idempotent for one proposal revision.
- An executed BUY/SELL is identified by portfolio, provider reference, and role. The security movement and the cash settlement are two roles of one trade. The same reference in another portfolio is a different event. A changed payload for an existing identity is rejected; corrections are a later ticket.
- Cash posted is quantity × price + fee + signed tax, once. The file amount must match the notional, the fee-included figure, or that net amount. Purchase tax is `trade_tax` plus a `TAX` or `TAX_RELEASED` leg, not an increase to `fees`. Sale tax continues to use `actual_cash_received`.
- The listing is an explicit symbol of an active stock or ETF in the row currency, or the one verified mapping for that ISIN. Description, reference, and price are not identity. Cancelled stock buys and sells are excluded. Other financial actions block the file.
- The portfolio must already be cash-aware. This import does not enable that mode and does not invent a funding deposit. The resulting cash and share history must stay non-negative, including later balances. Generic CSV import is unchanged.
- Generic `PUT` and `DELETE` of an applied broker trade return **409** `broker_import_locked` and write nothing. Source identity, the trade, and its settlements stay in place. An audited correction is not part of this import. Ordinary transactions stay editable.

## 2026-12-06 — Name-first transaction entry and pending investment review (design approved; not implemented)

- **Specification:** [Name-first transaction entry and pending investment review](specifications/transaction-entry-pending-investments.md), published as [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85). The user approved authenticated API-workflow tests, UI tests and isolated Chrome acceptance on synthetic databases, with disposable PostgreSQL for concurrency proof.
- **Mutual fund selection:** Search the stored scheme directory by name after at least three characters and present ranked matches for explicit selection. Populate the selected scheme code as display-only; typing a name must not silently select a scheme.
- **Folio entry:** Suggest the current user's existing folio numbers for the selected scheme, prioritizing the selected portfolio and labeling matches from the user's other portfolios. Allow entering a new number. Preserve ownership and the existing portfolio + scheme + folio holding identity; selecting a number must not move existing holdings between portfolios.
- **Dates and NAV authority:** Initially copy Investment Date to NAV Date, then allow an explicit independent NAV Date. Look up only that exact scheme/date in cache; never silently substitute a neighboring date. Keep cached NAV authoritative, preserve a conflicting statement NAV for discrepancy review rather than overwriting the shared cache, and retain controlled exact-date fetching and the existing confirmed provisional-NAV route when cache is missing. Current completed-transaction/provisional rules remain in effect until the agreed replacement is implemented. **Delivered in #105:** the form copies Investment Date until NAV Date is edited or cleared, and a conflicting statement NAV is stored on the transaction without changing the cached NAV.
- **Amount and charge assistance:** Show a backend-calculated transaction-date NAV-times-units amount as inputs change, distinct from today's holding value. Preserve confirmed Paid Value. Suggest its difference from transaction value for explicit classification as charges, tax, rounding or discrepancy; do not silently call every difference a fee or infer charges from an unverified provisional NAV. Redemption differences need direction-aware treatment. **Delivered in #105** for completed entry. Pending purchase and redemption flows remain later tickets.
- **Pending purchases:** Permit saving known payment/details as Pending Investment with Needs review when required NAV/units are missing, without fabricating values or posting a completed holding. For a confirmed payment through the applicable tracked cash funding path, deduct cash once and separately carry the pending investment at recorded cost, explicitly estimated rather than verified market value. Preserve existing portfolio funding-mode checks and never invent a funding deposit. Completion updates the same record and reuses its payment rather than debiting cash again. **Recording is delivered in #108. Completion is delivered in #109.**
- **Pending completion:** When missing NAV becomes available, notify the user and provide a completion preview; do not automatically finalize the entry, infer allotted units or overwrite statement details. Require confirmation of the completed details. Resolving pending information updates the original record and audit history rather than creating duplicate transactions, payments or unit movements.
- **Redemption availability:** Include pending MF SELL support for already executed redemptions, with known positive redeemed units and redemption date required even when NAV is missing. Make those units unavailable for another sale immediately in the dated history, and do not deduct them again on completion. Reject a SELL exceeding available units in that user's selected portfolio, scheme and folio; never borrow units from another folio, portfolio or future purchase. Revalidate the resulting dated history, including later effects of backdated changes. This is a new write-time guard: existing oversell detection currently reports analytics warnings and does not reliably reject MF SELL creation. Preserve existing records for explicit correction rather than silently rewriting them. This records executed activity, not market orders.
- **Redemption settlement:** Distinguish Payment received from Awaiting payment. Record a confirmed cash receipt once on its actual receipt date; until receipt, show a separate pending redemption receivable rather than spendable cash. Receipt replaces the receivable with cash, never counting both, and final NAV verification must not recreate a receipt or remove units again.
- **Receivable valuation:** Prefer statement-confirmed net proceeds when known. Otherwise use a clearly labeled estimate based on the latest reliable NAV on or before the executed redemption date. Do not promote that estimate to verified transaction NAV or keep repricing redeemed units with subsequent market movements. If neither a confirmed amount nor a trustworthy estimate exists, expose unavailable value rather than zero.
- **Pending-aware reporting:** Include pending values once in Current Value with an Estimated qualifier where applicable. Calculate profit and return metrics only from supported inputs, expose affected totals as estimated/partial, and report unavailable when essential inputs are missing. Do not recognize assumed pending gains or fabricate a loss from missing information; unaffected holdings remain reportable. A review label alone, such as a saved stock price-range exception, must not disable otherwise supported calculations. Pending status itself must not manufacture an external contribution; preserve the actual funding treatment for the portfolio mode.
- **Pending allocation:** Show a separate Pending reporting bucket whenever pending purchase payments or redemption receivables have value. It is not a new portfolio asset class. Exclude these amounts from spendable Cash and from continuing redeemed Equity/Debt exposure; replace them with the appropriate completed holding or received cash as the activity completes/settles, without duplication. Price-warning holdings retain their ordinary classification. Carry the pending bucket and estimate/availability qualifiers consistently through allocation preview, dated history, tables and tooltips.
- **Transaction review in Portfolio Health:** Show a scoped, clickable item such as **3 transactions require review**, with transaction-specific reasons and details, linking to the relevant review list on Transactions. Count distinct transactions rather than individual reasons; one transaction with multiple issues counts once. Keep this queue distinct from Contribution Coverage Review so resolving one does not falsely clear the other. **Delivered in #106** for existing NAV-review states, a conflicting statement NAV, and an unresolved payment difference. **#108** adds one pending-purchase row with units and NAV still unknown. Redemptions and stock-price checks remain later tickets.
- **Stock selection and price checks:** Add name/symbol suggestions and execution-day OHLC plausibility checks. The current stock form has no autocomplete and its historical cache stores close prices only; venue, quote currency, trading date/session and adjustment compatibility must be established before a range can be called verified. Check entered per-share price against Low–High; Open and Close are context and quantity does not affect that check. Outside-range prices may be saved with a persistent Price mismatch / Needs review label; do not turn this plausibility check into an unconditional save rejection. Unavailable or incompatible data must not fabricate either a pass or an outside-range result. Ordinary transaction and cash validation still applies.
- **Stock Name field and matching:** Rename ASSET SYMBOL to **Stock Name** in stock transaction entry. Allow searching company name or ticker, show company name plus symbol and available listing/currency details, and require explicit selection. Use deterministic relevance ranking: exact ticker/name matches, then company/alias prefixes and word prefixes, then weaker matches; use the user's existing instrument history to break comparable matches. The supplied **Uni → Unity Software (U)** example must be a leading relevant suggestion alongside other matching companies, not an automatic selection. Permit exact known short tickers without the three-character company-name threshold; retain an explicit advanced manual-entry path for unknown instruments, requiring identity details and review rather than silently mapping to another listing/share class.
- **Controlled price fetching:** Use cached NAV/range data first and offer an explicit Fetch missing data action limited to the selected instrument/date. A provider outage must not prevent the applicable pending/unverified save route, and dashboard rendering must not trigger provider access.
- **Reviewing a price exception:** Allow retaining a legitimate statement price with a recorded review reason. Mark it Reviewed exception, preserve the original mismatch/provenance, and remove it from the outstanding review count without asserting Within range. Missing/incompatible range data is Verification unavailable, distinct from Price mismatch.
- **Acceptance:** Add deterministic regressions for scheme/stock matching, user-scoped folio suggestions, date defaults, exact-date cache/fetch/provisional boundaries, charge classification, pending purchase completion, executed redemption unit availability, received/awaited proceeds, receivable estimates, pending allocation and qualified metrics. Reject oversells across create/edit/import and backdated changes, including competing writes; completion/retries must not duplicate cash or units. Verify form search, read-only scheme code, missing-data saves, review-count links and pending-to-completed flows in Chrome on isolated synthetic data. Shared valuation/cache rules and already-approved Scalable import/reconciliation behavior must remain consistent.
- **Implementation boundary:** These are approved design requirements, not completed features or permission to mutate real transactions. Do not combine an incomplete payment with completed holdings by inventing NAV or units. Implement through a separate reviewable phase sharing the planned import/review/valuation contracts, with normal schema, testing and data-safety workflows. Current application contracts remain in effect until that work is implemented.

## 2026-12-06 — Scalable account boundaries and reviewed CSV imports (design approved; not implemented)

- **Specification:** [Scalable account imports, reconciliation and dashboard reporting](specifications/scalable-import-reconciliation-dashboard.md), published as [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84). The user approved authenticated API-workflow tests, UI tests and isolated Chrome acceptance on synthetic databases, with disposable PostgreSQL for concurrency proof.
- **One portfolio, two accounts:** Scalable Broker and Scalable Tagesgeld belong to Scalablefolio. Keep broker and bank balances separate; combine their included value, cash allocation, contribution history and portfolio returns. Securities purchases use broker cash only.
- **Transfer classification:** Movements between these accounts are internal, including an incoming row labeled Deposit when its provenance establishes an internal transfer. Do not count either leg as an external contribution.
- **Import review:** Accept both supplied Scalable CSV layouts through a preview-before-save workflow. Show new, unchanged, corrected, ambiguous and rejected records. Repeated imports must not duplicate events; absence from a later export must not delete existing records.
- **Incomplete pairs:** Preserve imported transfer movements with pending review until counterpart evidence is available. Do not invent funding or declare contribution coverage complete to resolve missing evidence.
- **Historical correction:** Show a combined before/after preview for trade corrections, missing events, cash reclassification and estimated-contribution replacement. Preserve originals and correction history; apply an approved batch atomically without retaining duplicate estimated funding.
- **Source identity:** Use broker references with distinct identities for related security and cash postings. Tagesgeld lacks stable references: preserve repeated occurrences, make repeated uploads idempotent and require review for ambiguous overlapping exports. Do not infer date corrections from an unusual income schedule.
- **Coverage:** Reconcile supported opening/closing balances and movements for each account over its own coverage period before confirming combined coverage. A balance reconstructed from the same imported movements is not independent closing-balance evidence. Import does not automatically confirm coverage.
- **Metric direction:** Exclude broker and bank cash principal from Total Invested. Net credited broker/bank cash interest, dividends and bond coupons join recognized FD returns and sale gains in Realized P/L; deduct recorded trading/service costs and sale withholding and restore recorded refunds. Count each amount once, including charges already reflected in a net receipt. Total P/L remains Realized plus Unrealized P/L. Preserve available gross/tax detail, never subtract reported tax twice, and never infer an absent tax breakdown. Bond redemption principal is not income; purchase fees remain separate expenses rather than part of Total Invested.
- **Delivered in #98:** Sale gains and net credited income are in Realized P/L, with `realized_breakdown` and the same dashboard labels. Gross and withholding are source detail. Unknown withholding stays null, and one missing FX rate leaves converted income of that kind in the total.
- **Delivered in #99:** Recorded purchase and sale fees, standalone service fees, sale withholding, and other recorded tax reduce Realized P/L once. A positive `FEE_REFUND` row restores a service fee once. A `TAX_REFUND` source role, or `TAX_RELEASED` posted on a sale or purchase settlement, restores tax once. A tax release is not a service-fee refund. A charge already inside a net receipt is not deducted again. A deposit, an unclassified adjustment, and a tax release with no proven tax-refund role and no trade link are not refunds. Sale gains stay gross FIFO. Total Invested still excludes fees.
- **Delivered in #99-fix:** Native action `fee_refund` posts one positive `FEE_REFUND` ledger row and component role `FEE_REFUND`. Broker cash and Realized P/L increase once. A deposit, a negative amount, an unknown action, and `tax_refund` are not that row. `tax_refund` stays `TAX_RELEASED`. Replay does not post it again.
- **Dashboard priority:** Current Value and its refresh timestamp stay in the header. Headline cards are Net Contributions, Total P/L, Realized P/L, Unrealized P/L and XIRR. Cash interest is available in the Realized P/L breakdown; cash percentage stays in Allocation. Move Total Invested and account details lower. Remove Data Status from the headline cards while retaining actionable warnings and contribution-coverage qualifiers.
- **Delivered in #100:** The header keeps Current Value, its definition, and the refresh time. The five headline cards are those named above. Total Invested and cash-account rows sit below them. Provisional NAV, missing prices, FX, cash-allocation gaps, and the contribution-coverage link stay in Portfolio Health and the existing banners. Allocation Preview keeps the bar and bucket amounts, shares, and native amounts when supplied, without a standalone Cash Allocation % headline. One metric definition is open at a time and stays inside the viewport.
- **Allocation Preview:** Remove the standalone **Cash Allocation %** headline and its percentage from the preview. Retain the allocation bar and asset-class breakdown with amounts and percentages, including Equity, Debt and Cash where applicable; the Cash row already communicates its allocation percentage.
- **Allocation History presentation:** Increase the chart from its current 120 px compact height to approximately 480 px on desktop (four times taller, within the requested three-to-five-times range), with responsive sizing. Remove the Inspect observation date selector. Keep a current allocation table with Bucket, Percentage and Amount, labeled with its actual as-of date; do not silently substitute an older valid observation for unavailable current data. Historical inspection uses dated chart tooltips showing bucket amounts, percentages and total, with keyboard/touch equivalents. Hovering history does not replace the current allocation table. Preserve explicit valuation/FX gaps and existing range controls.
- **Delivered in #101:** The Allocation History plot is 480 px from 960 px wide, 360 px from 720 px, and 240 px below that. The date menu is removed. The current table uses `as_of` and stays put while hover, focus, touch, and arrow keys update a separate dated readout. An unavailable current date is not replaced by an older observation. Other, Pending, and an estimate qualifier render only when the observation includes them. `as_of` is the last sampled date, or null when the range has no points.
- **Performance and drawdown view:** Replace the dashboard's standalone drawdown plot with three vertically aligned panels sharing the same date axis: cash-flow-adjusted cumulative return, drawdown from the running return-index peak, and daily cash-flow-adjusted return. The supplied Facebook performance image establishes the information structure, not the portfolio's numeric data, colors or exact plotting library. Retain the app's chart styling and display the selected portfolio, date range and existing backend Sharpe value where available; do not copy the image's title, dates, Sharpe or numeric series.
- **Dated portfolio value inspection:** Synchronize the crosshair and tooltip across the three panels. For the inspected date show actual cash-inclusive portfolio value in the selected display currency, cumulative return, drawdown and daily return. Monetary portfolio value is distinct from the top panel's return percentage; label both explicitly. Use the same portfolio/account scope, dated holdings, included cash/FD policy and cached price/FX rules as portfolio valuation. Include keyboard/touch inspection and preserve missing values as unavailable rather than showing zero or bridging gaps.
- **Performance series generation:** Generate and align the chart data on the backend, reusing the canonical portfolio daily cash-flow-adjusted returns used by Metric Sheet. With return fraction r_t, build W_t = W_(t-1) * (1 + r_t), cumulative return = W_t - 1 and drawdown = W_t / running_max(W) - 1, using the existing range/baseline and missing-return conventions. Join the independently valued monetary portfolio series by date; never derive monetary value by multiplying a starting balance by W_t, and never calculate drawdown from unadjusted cash balances. Preserve nulls and warnings, reuse existing Sharpe assumptions, and keep percentage fractions versus currency amounts explicit. Deposits/withdrawals must not masquerade as performance; income and costs already reflected in portfolio returns must not be added again. No frontend finance calculations or live market-data calls during rendering.
- **Delivered in #102:** Portfolio Metric Sheet adds `performance_panels`. The dashboard draws cumulative return, drawdown, and daily return on one date axis, with the existing Sharpe ratio and range. Inspection shows cached portfolio value separately from the percentages. A gap date stays empty. Asset detail and Compare keep their existing drawdown charts. Pending valuation remains #117.
- **Chart acceptance:** Verify the taller allocation chart, current allocation table without a date selector, dated historical hover/focus details, and synchronized performance inspection in Chrome. Add backend regressions for aligned dates, external-flow neutrality, income/cost nonduplication, actual portfolio values and missing data; add frontend coverage for rendering, removed controls, range changes, tooltip labels/units and accessible interaction. Existing return, Sharpe and drawdown results must remain consistent with their canonical calculations.
- **Review placement:** Move the full Contribution Coverage Review workspace to a directly addressable section on Transactions. In the dashboard's right-side Portfolio Health panel, show a clickable **Contribution coverage — Needs review** item when review is required. Activating it navigates to Transactions and reveals the Contribution Coverage Review section, preserving the selected portfolio scope, including All Portfolios. This health item is the dashboard entry point; retain the Net Contributions coverage qualifier without adding a separate headline card or duplicate coverage banner. Update existing review links and dashboard-only anchors to the Transactions section. Moving the workspace does not change confirmation requirements or clear Needs review.
- **Import failure policy:** Unknown events, unresolved security identity and invalid amounts block saving the selected batch. Explain rejected rows and required resolutions; do not silently omit financial events. Recognized cancelled orders and nonfinancial rows may be excluded with explanations. Valid unmatched internal transfers remain importable with pending review, distinct from invalid financial events.
- **Implementation boundary:** This approves the product direction, not a live-data correction or completed feature. Broker-bank transfer support remains unimplemented under [CASH-UNIFY-5](./cash-unification.md), except the same-currency Broker-to-savings slice recorded in the 2026-12-07 decision below. Glossary definitions above describe the approved target; application metrics and imports have not yet been changed to implement the rest of it.

## 2026-12-07 — Bond purchase, coupon, and principal (#92)

- **Identity:** A bond row names instrument type `bond` and a verified `BOND` listing classified `DEBT` in that currency. The import does not create a listing, guess a ticker, or call a price provider.
- **Coupon:** The amount column is the net cash credited as `COUPON`. Signed tax is withholding already reflected in that net. Gross is amount plus tax and is not a second posting. A negative tax is not a separate refund row.
- **Principal:** Units and principal cash post together only after an explicit pair of one retirement or redemption row and one principal row. They share one date, listing, and currency. The result is one sale. Principal is not a dividend and not a contribution. A date mismatch or an inexact unit price blocks the file. No historical price is synthesized from the statement price.
- **Boundary:** Earned coupon income is stored and is not yet added to the realized-profit headline. That inclusion remains the later earned-income ticket.

## 2026-12-07 — Savings statement history (#90)

- **File:** A savings statement is `type,date,amount` with day-month-year dates and decimal-point amounts. The user binds an owned active savings account and that account's currency. The file name is not identity. Preview posts nothing.
- **Occurrences:** Rows with the same date, type, and amount stay distinct. Reimporting the same file bytes posts nothing. A different file that repeats an observation is blocked until the user marks the row already recorded or an additional occurrence. An omitted later row is kept.
- **Deposit wording:** `SAVINGS_DEPOSIT` increases the savings balance and is not an external contribution. `SAVINGS_INTEREST` is classified as income and is not a contribution. This slice does not add that interest to realized profit. `SAVINGS_WITHDRAWAL` and `SAVINGS_MOVEMENT` are savings-ledger activity, not external funding.
- **Broker match:** An outgoing broker transfer of the same amount is shown once and is not selected automatically. A broker-to-savings transfer and its ledger entry are one outgoing leg. One savings deposit can claim that leg, and one leg can be claimed once. Choosing one that already posted the savings leg links the statement and posts no cash. Choosing a broker transfer that has no savings leg posts the savings credit once. When the statement credit is already posted, Move to savings can explicitly use that deposit as its savings leg and posts no second credit. If both credits were already posted independently, a later link is refused and neither balance is changed. A correction of that pair is later work. A leg already matched to a broker counterpart, or posted to a different savings account, is rejected.
- **Apply:** The proposal is locked, then the savings account, then the existing bank-ledger writer takes its review locks. A stale history, a changed account, or a changed currency writes nothing. One failing row rolls back the file.

## 2026-12-07 — Broker-to-savings transfers (#87)

- **Supported shape:** One authenticated operation moves a positive same-currency amount from broker cash to one savings account in the same portfolio. The shared identity is `broker_savings_transfer:<id>`. The broker leg is `TRANSFER_OUT` and the savings leg is a system `TRANSFER_IN` credit. Both use the submitted date, which must be on or before the canonical current date. A future date is rejected and writes nothing. `request_key` makes a retry of that payload return the same pair; a different payload for the same key conflicts.
- **Boundary:** The savings account must already be owned, active, explicitly linked, and included in portfolio value. The operation does not link, opt in, enable cash-aware mode, convert currency, or invent funding. Savings-to-broker, cross-currency, unlinked, inactive, opted-out, and ambiguous multi-portfolio activity are unsupported. An existing savings ledger is accepted only when valuation already includes it, so the transfer does not change the value boundary. The first credit onto an opted-in linked account is supported.
- **Returns:** Inside the supported boundary the pair is internal. It does not change combined eligible value, external contributions, or investment profit. Inter-portfolio `TRANSFER_IN` / `TRANSFER_OUT` remain external at single-portfolio scope. Reconciliation transfer-pair evidence still requires `transfer_group:<id>` or paired broker-ledger legs of that group.
- **Protection:** Neither leg can be edited, deleted, or reversed on its own. Securities BUY funding still uses broker cash only.

## 2026-11-24 — Strict cached MF NAV writes and explicit correction review

- **Supersedes write policy only:** The original MF-3/MF-6 optional, warning-only NAV validation decisions below describe their historical phases. MF create/update/import now require a positive exact-date INR `HistoricalPrice` row typed `MUTUAL_FUND`. Cached NAV is canonical; submitted NAV cannot override it. Missing cache blocks until explicit refresh supplies that date; no adjacent-date/date fallback or provider calls during writes/lookup.
- **Statement preservation:** Units, fees, market value, and paid value are not recalculated on NAV correction. `VALUE_MISMATCH` remains a warning. Reads and refreshes do not silently rewrite historical transactions; valuation-series forward-fill remains separate from strict write validation.
- **Cash boundary:** Only an existing BUY with no linked cash rows, an actual NAV change, and all statement/cash fields unchanged skips historical settlement backfill. Creates, SELLs, no-op saves, and other edits retain normal cash validation. Full guard: [cash-ledger.md](./cash-ledger.md#nav-only-mf-buy-correction-2026-11-24).
- **Review tools:** Authenticated DB-only `GET /api/v1/nav/lookup` exposes exact-date availability. `preview_mf_nav_corrections --user-id ID` emits read-only review rows, has no apply mode, and must not publish personal portfolio output. See [MF validation and preview](./mutual-funds.md#nav-validation-strategy).

## 2026-06-26 — MILESTONE-CLOSEOUT-1: Cash unification + FD tax reporting (docs closeout)

- **Cash stream complete:** CASH-UNIFY-0..4B, 4A audit, CASH-CORR-1A broker reversal — documented in [cash-unification.md](./cash-unification.md), [current-state.md](./current-state.md), backlog index.
- **FD tax stream complete:** FD-TAX-1 JSON report, FD-TAX-1A UI polish, FD-TAX-2 CSV export — read-only; not tax advice; no ledger/performance changes.
- **Deferred:** CASH-UNIFY-5 transfer, FD-FUND-BROKER, broader CASH-CORR-1, FX-1/FX-2, FD-ACC-10C/10D, FD-ANALYTICS-1/2.

## 2026-06-26 — CASH-CORR-1A: Broker cash ledger reversal

- Reversal creates opposite manual broker entry; original row kept; `is_reversal` / `reverses` / `reversal_reason` on `CashLedgerEntry`.
- Distinct from deletion and from bank `CashMovement` reversal (`POST /cash-movements/{id}/reverse`).
- Bank cash and FD accounting unchanged; cross-ledger reclassification remains CASH-CORR-1.

## 2026-06-25 — CASH-UNIFY-3A: Cash page Broker/Bank attribution & diagnostics

- **Root cause:** CASH-UNIFY-3 WIP displayed broker-only `/cash/balances` in the unified Broker/Bank layout, so bank cash (e.g. ~1.1M INR on IndianInvestments) could appear under Broker Cash KPI/rows.
- **Fix:** Cash page uses only `GET /api/v1/cash/overview`; UI filters rows on `ledger_type` (`BROKER_CASH` | `BANK_CASH`); KPIs use `totals.broker_cash*` and `totals.bank_cash*` — never `/cash/balances` for the split.
- **Source diagnostics:** Per-row `source` — `cash_ledger_entries` (broker / `CashLedgerEntry`) vs `cash_movements` (bank / `CashMovement`). Helps distinguish data-entry mistakes (CASH-CORR-1) from UI bugs.
- **Broker actions:** Deposit, withdrawal, bulk, transfer remain on Cash page header (**Broker Cash actions**); bank movements stay in Settings → Bank Accounts.
- **Unassigned toggle:** Always-visible **Show unassigned / ambiguous bank accounts** (`include_unassigned=true`).
- **Deferred:** Automated correction/reclassification (CASH-CORR-1); broker-funded FD.

## 2026-06-26 — FD-TAX-1A: FD Interest & Tax report UI polish (implemented)

- **UI:** `group_by=bank` in selector; reset filters; current-year default range; exclusion/disclaimer notes; row-count KPI; FX/mixed-currency warnings near totals; improved empty state and table columns.
- **No accounting changes:** read-only report. CSV export → **FD-TAX-2** (done).

## 2026-06-26 — CASH-UNIFY-4A: Cash unification stream stabilized (audit)

- **Scope:** Read-only audit across broker/bank overview, link/delink, reversal, FD derivation, display currency; no new business features.
- **Diagnostics:** `manage.py cash_overview_diagnostics` for manual-data sanity checks.
- **Deferred:** CASH-UNIFY-5 transfer, FD-FUND-BROKER, broader CASH-CORR-1, FX-1/FX-2.

## 2026-06-26 — CASH-UNIFY-4B: Bank link modal + display currency auto-select (implemented)

- **Bank link UX:** Link/change-link actions open a modal selector; delink remains one-click `portfolio_id=null`. Fixes CASH-UNIFY-4 bug where actions only scrolled to buried edit form.
- **Display currency:** Portfolio view change syncs display currency to portfolio `base_currency` when in supported set; All Portfolios does not force a switch.

## 2026-06-26 — CASH-UNIFY-4: Bank account link/delink UX (implemented)

- **Decision:** Portfolio link/delink is a **classification-only** FK update on `BankAccount.portfolio` — no `CashMovement` or balance changes.
- **UX:** Settings → Bank Accounts exposes link/change/delink with explicit copy; FD warning on relink when active FDs exist (informational, not blocked).
- **Inclusion:** Cash overview and Cash page follow current link; delinked banks are external unless `include_unassigned=true`.
- **FD:** CASH-UNIFY-2 unchanged — create requires linked bank; existing FD portfolio not rewritten on relink.

## 2026-06-24 — CASH-MODEL-REFINE-0: Bank account portfolio link & FD funding semantics (docs only)

- **Bank account independence:** A `BankAccount` is a real-world cash account (user-scoped). It exists independently of any portfolio.
- **`BankAccount.portfolio` meaning:** **Current portfolio link** / **default investment portfolio** — not permanent ownership. Nullable; user may link or delink without creating ledger movements.
- **Linked bank cash:** When `portfolio` is set, the account's ledger balance appears in that portfolio's **Bank Cash** holdings on the Cash page and in scoped overview/summary when inclusion rules apply.
- **Unlinked bank cash:** When `portfolio` is null, cash remains **external/unassigned** bank cash — not inside a single portfolio's Bank Cash section (unless `include_unassigned` on overview). Balance is unchanged; only classification/inclusion changes.
- **FD funding — one clear source (target):** Each FD create must specify exactly **one** funding path:
  1. **Linked bank account** — principal debited from bank ledger (`FD_OPENING` on `CashMovement`); bank account must be **linked** to the portfolio.
  2. **Broker cash** — principal debited from portfolio broker ledger (`CashLedgerEntry` settlement-style leg on the selected portfolio).
- **Not supported:** Partial funding split across bank + broker for a single FD principal.
- **Unlinked bank rule:** An unlinked bank account **cannot** fund an FD until linked to the portfolio (or user chooses broker-cash funding instead).
- **FD funding (runtime today):** Only the **linked bank account** path is implemented (FD-ACC-3). Broker-cash-funded FD is **deferred** — document only until a dedicated implementation phase.
- **Link/delink ≠ transfer:** Linking or delinking changes portfolio attribution and inclusion only. It does **not** create `CashMovement` or `CashLedgerEntry` rows. Actual cash movement between broker and bank ledgers is **CASH-UNIFY-5** (deferred).
- **Link/delink ≠ correction:** Mistaken historical entries (e.g. broker deposit that should have been bank deposit) require an audited **reclassification/correction** workflow (**CASH-CORR-1**), not silent rewrite or link toggling.
- **Transfer ≠ correction:** Transfer moves cash between ledgers with paired legs; correction fixes a mistaken entry on the **same** economic event with audit trail.
- **Deferred:** Multi-portfolio bank sub-balances; broker-cash FD create API/UI.
- Design: [cash-unification.md](./cash-unification.md) §4–§5 · backlog: [004a-cash-unify-3a.md](./backlog/004a-cash-unify-3a.md), [005-cash-unify-4.md](./backlog/005-cash-unify-4.md).

## 2026-06-30 — FD-DETAIL-CALC-1: FD detail page with interest schedule

- **Decision:** Split expected schedule (read-only forecast) from actual interest credits (user-recorded, ledger-backed).
- **Schedule:** Payout FDs generate calendar payout rows; compounded FDs show single maturity accrual row.
- **FY:** Indian April–March filter on detail API; summaries use expected payout date vs actual credited date.

## 2026-06-30 — FD-INTEREST-MATURITY-LOGIC-1: Compounded vs payout maturity estimates

- **Decision:** Maturity value above principal applies only to **COMPOUNDED** FDs. Payout frequencies return principal at maturity; interest is estimated as total + periodic payout amounts.
- **Formula:** Compounded → `principal × (1 + rate/100) ^ (days/365)`. Payout total interest → `principal × rate/100 × days/365`; periodic → `(principal × rate/100) / periods_per_year`.
- **Source:** `AUTO_PRINCIPAL` for auto payout FD maturity display.

## 2026-06-30 — FD-HOLDINGS-UX-1: Holdings maturity display + action strip

- **Decision:** FD list/detail API uses `resolve_maturity_display()` so legacy rows without stored maturity fields still show estimates when inputs suffice. DB user-confirmed values are never overwritten by display logic.
- **Backfill:** Optional `recalculate_fd_maturity_estimates` command persists estimate fields only (`--apply`).
- **UI:** Full-width action strip below each FD holdings row; Cancel FD uses danger variant. Estimates remain separate from settlement proceeds.

## 2026-06-29 — FD-MATURITY-VALUE-1: Expected maturity value (estimate vs user-confirmed)

- **Decision:** Store `estimated_maturity_value` (app) and `expected_maturity_value` (display/planning). Source `AUTO_ESTIMATE` or `USER_CONFIRMED`. Settlement/closure proceeds remain separate realized amounts.
- **Formula:** `COMPOUNDED` → annual compounding Actual/365; payout frequencies → simple interest Actual/365. Non-whole terms supported via fractional years = days/365.
- **Deferred:** Using estimate as automatic settlement proceeds.

## 2026-06-29 — FD-FUNDING-MODEL-1B: Funding-aware as-of balance for FD create + seed

- **Decision:** FD funding validation and `balance?as_of=` use **funding balance** — movements with a reversal are excluded (reversal rows excluded too). Raw ledger as-of remains available via `current_balance` and full movement timeline.
- **Same-date rule:** Default historical seed date = **investment date − 1 day**; deposits on investment date still count toward funding as-of (inclusive `<= as_of` filter).
- **Duplicate seed:** Reject identical bank/date/amount/reason historical seed with **409**.
- **Deferred:** Broker-funded FD; combined seed+create transaction.

## 2026-06-29 — FD-FUNDING-MODEL-1: Historical bank balance seed for backdated FD

- **Decision:** User-triggered `MANUAL_DEPOSIT` via `POST /bank-accounts/{id}/seed-balance` when as-of balance insufficient; seed and FD create are separate user actions.
- **Deferred:** Broker-funded FD; combined seed+create transaction.

## 2026-06-29 — CASH-MODEL-REFINE-1: FD portfolio explicit at create

- **Decision:** Bank accounts are external funding sources; `BankAccount.portfolio` is cash visibility only.
- **FD create:** Requires explicit `portfolio_id` and `bank_account_id`; debits selected bank; FD belongs to selected portfolio.
- **Legacy:** `portfolio_mismatch_warning` when FD portfolio ≠ bank cash visibility link; no auto-rewrite.
- **Deferred:** Broker-funded FD; partial mixed funding.

## 2026-06-24 — CASH-UNIFY-2: FD portfolio derived from bank account (superseded)

- **Decision:** New fixed deposits must belong to the same portfolio as their linked bank account. `POST /fixed-deposits` derives `portfolio_id` from `bank_account.portfolio`; client-supplied portfolio must match or be omitted.
- **Unassigned/ambiguous bank accounts:** FD create blocked until user assigns portfolio in Bank Accounts settings.
- **Legacy data:** Existing FD rows with portfolio ≠ bank account portfolio are not auto-rewritten; API returns `portfolio_mismatch_warning`.
- **Deferred:** broker-bank transfers (CASH-UNIFY-5); cash correction/reclassification (CASH-CORR-1).
- **Done (CASH-UNIFY-3A):** Cash page Broker/Bank attribution via overview `ledger_type`; source diagnostics; broker actions visible.

## 2026-06-24 — CASH-UNIFY-1: Bank account portfolio link + cash overview API

- **Schema:** nullable `BankAccount.portfolio` FK (`SET_NULL`) — **portfolio link** / default investment portfolio (see CASH-MODEL-REFINE-0 for refined semantics).
- **Inference:** `infer_bank_account_portfolios` command — dry-run default; unambiguous signals from `FixedDeposit.portfolio` + `CashMovement.portfolio`; ambiguous multi-portfolio accounts skipped.
- **Read API:** `GET /api/v1/cash/overview` aggregates broker (`CashLedgerEntry`) and bank (`CashMovement`) balances without merging ledgers; unassigned bank accounts excluded by default.
- **Unchanged:** FD create behavior, cash accounting, `/cash/balances`, summary/performance paths.
- Design: [cash-unification.md](./cash-unification.md).

## 2026-06-24 — CASH-UNIFY-0: Unified cash domain model (design only)

**Docs only — no runtime changes.**

- **Two ledgers, one domain:** Broker cash (`CashLedgerEntry`, portfolio-scoped) and bank cash (`CashMovement`, bank-account-scoped) remain **separate tables**; unified at portfolio/accounting/reporting/UI level only.
- **Portfolio composition:** Securities, mutual funds, fixed deposits, and **cash holdings** (broker cash + bank cash; physical cash deferred).
- **Future link:** Bank accounts used for investment activity link to **one portfolio at a time** via `BankAccount.portfolio` (CASH-UNIFY-1); FD create derives portfolio from linked bank account (CASH-UNIFY-2). **Refined (CASH-MODEL-REFINE-0):** link is current/default, not ownership; delink leaves external bank cash.
- **Cash tab future:** “Cash / Liquid Holdings” with Broker Cash, Bank Cash, and Total Cash sections (CASH-UNIFY-3) — no ledger merge.
- **Backfill:** Infer bank account portfolio when unambiguous; leave null and require user assignment when ambiguous; **no automatic cash movements**, **no destructive deletes**, **no double-counting**.
- **Deferred:** Broker ↔ bank transfer workflow (CASH-UNIFY-5); physical/offline cash account (CASH-UNIFY-6).
- Full design: [cash-unification.md](./cash-unification.md).

## 2026-06-24 — FD-CASH-ASOF-1: FD create validates bank ledger as-of investment date

- FD opening debit checks **selected bank account** ledger balance **as of `investment_date`** (inclusive), not today's current balance.
- **Current ledger balance** can exceed **available as of investment date** when deposits/movements are dated after the FD date.
- **Portfolio Cash** (Cash tab / `CashLedgerEntry`) is separate from **Bank Ledger** (`CashMovement` on linked `BankAccount`).
- Reference `opening_balance` on a bank account is not usable ledger cash until `OPENING_BALANCE` is seeded (dated on/before investment date).
- `GET /bank-accounts/{id}/balance?as_of=` for UI; richer insufficient-balance error payload; create modal auto-scrolls to error.

## 2026-06-24 — FD-TAX-1: FD interest/tax withheld report (read-only)

- **Reporting only** — `GET /api/v1/reports/fixed-deposit-interest` aggregates stored gross/tax/net from interest payments, settlements, and renewals without mutating ledger, summary, or performance.
- **Reversed** interest payments excluded; **zero-interest** settlement/renewal rows excluded; **renewal settlements** excluded from settlement source (renewal group row used instead).
- **Cancelled FD** rows excluded from report.
- **Not tax advice**; CSV export implemented in FD-TAX-2.

## 2026-06-24 — FD-ACC-10A-FX-TERMINAL-FIX: All-scope value terminal alignment

- **Problem:** All Portfolios INR value history dropped while EUR looked fine; latest `metric=value` point did not match summary `current_value`.
- **Root cause:** `load_fx_rate_maps` queried only direct pair direction, missing inverse-only cached rows (e.g. `INR→EUR` for `EUR→INR` conversion). EUR portfolios were excluded from INR performance history after the last direct `EUR→INR` rate date.
- **Terminal alignment:** `metric=value` last point uses summary `current_value` when FX status is `ok`/`filled` (holdings-level terminal valuation + same FX fill as KPI).
- **Historical dates** may remain partial/null when FX is unavailable; cancelled FD was not the cause.

## 2026-06-24 — FD-ACC-10A-REPAIR: one-time deactivated FD repair command

- **Problem:** FDs soft-deactivated before FD-ACC-10A left unreversed `FD_OPENING` debits; bank cash understated; manual deposit fix would distort returns.
- **`repair_deactivated_fd_openings`:** dry-run by default; `--apply` per eligible FD atomically.
- **Does not weaken** public Cancel FD eligibility (`ACTIVE`/`MATURED`, `is_active=true`).
- **Skips** interest/settlement/renewal/already-cancelled cases.

## 2026-06-24 — FD-ACC-10B: General reversal / correction framework

- **Principle:** corrections use **reversal entries** + optional replacement (replacement = separate create after reverse in this phase); no destructive edits/deletes on ledger rows.
- **Existing reversal chain:** `CashMovement.is_reversal`, `reverses_id`, `reversal_reason`; interest payment `is_reversed`, `reversed_at`.
- **Manual cash reversal:** `POST /cash-movements/{id}/reverse` — `REVERSAL` SYSTEM movement, opposite direction, same amount/account/portfolio.
- **FD interest reversal:** `POST /fixed-deposit-interest-payments/{id}/reverse` — `FD_INTEREST_REVERSAL` DEBIT for net; blocks after settlement.
- **Classifier:** reversal rows inherit offset classification from original (external contribution ↔ external withdrawal); income reversals remain income (effect via bank balance, not external flow).
- **Deferred (FD-ACC-10C):** settlement reversal, renewal reversal, cancel-FD reversal.

## 2026-06-24 — FD-ACC-10A: FD cancel / deactivate accounting

- **Root cause:** `DELETE /fixed-deposits/{id}` set `is_active=false` without reversing mandatory `FD_OPENING` debit — bank cash stayed reduced while FD principal left portfolio value.
- **`POST /fixed-deposits/{id}/cancel`:** atomically creates `FD_OPENING_REVERSAL` CREDIT linked to original opening via `reverses` + `is_reversal`; sets `status=CANCELLED`, `is_active=false`.
- **`DELETE`:** **409** when unreversed `FD_OPENING` exists; legacy FDs without ledger opening unchanged.
- **Cancel eligibility:** `ACTIVE`/`MATURED` only; rejects interest payments, settlement, renewal.
- **Value history:** cancelled FD excluded from FD principal series entirely; bank ledger retains opening + reversal (historical PV may dip between open and cancel when bank included — documented).
- **Classifier:** `FD_OPENING_REVERSAL` = internal (not external contribution/withdrawal).
- **Portfolio:** cancelled FD excluded from summary, holdings, value history, XIRR/TWROR terminal; bank cash restored via reversal credit.
- **Audit:** cancel sets `CANCELLED` + `is_active=false` — **no destructive delete**.
- **Deferred:** full correction/reversal framework → **FD-ACC-10B**.

## 2026-06-30 — FD-PERF-2: Portfolio-attributed FD payout income

- Payout FD interest counts as portfolio return for the FD’s portfolio even when bank cash is excluded from value.
- Performance uses **net** interest; gross/tax remain in FD detail/tax reports.
- **Value chart** (`metric=value`) unchanged; **return metrics** and XIRR include attributed income when bank excluded.
- Included bank cash in PV prevents double counting (same net interest not added twice).
- Compounded FD accrual and gross-of-tax performance mode deferred.

## 2026-06-14 — FD-ACC-8C: FD / bank cash return metrics alignment

- XIRR terminal and TWROR/cumulative-return PV include FD + included bank cash (FD-ACC-8B series).
- `debt/cash_ledger_flows.py` classifies bank movements: internal vs external vs income.
- Opening balance seed = external contribution; FD system movements = internal.
- Accrued interest and standalone FD IRR remain deferred.

## 2026-06-14 — FD-ACC-8B: FD / bank cash in value history

- Implemented **Option B**: `metric=value` includes FD principal + included bank cash ledger balance over time.
- Helpers: `build_fd_value_timeseries`, `build_bank_cash_value_timeseries`, `merge_fd_bank_into_value_timeseries`.
- FD principal step series (no accrued interest); settlement date exclusive; renewal avoids same-day double count.
- **FD-ACC-8C** deferred: XIRR/TWROR/external-flow classification unchanged.

## 2026-06-14 — FD-ACC-8A: FD / bank cash performance design review

**Docs only — no runtime changes.**

- Approved **Option B** for **FD-ACC-8B**: include FD principal + included bank cash in `metric=value` history first.
- **FD-ACC-8C**: XIRR/TWROR cashflow classification (internal vs external) after PV alignment is tested.
- **FD opening** with bank cash included = internal transfer (zero external flow); bank excluded = valuation step (not contribution).
- **Settlement** with bank included = internal transfer; bank excluded = valuation step-down (not withdrawal).
- **Interest**: net credited to included bank cash increases PV (income); tax withheld already excluded from ledger.
- **No accrued interest** daily valuation.
- Full design: [fixed-deposits-accounting.md](./fixed-deposits-accounting.md) § FD-ACC-8.

## 2026-06-14 — FD-ACC-7: Optional bank cash in portfolio value

- **Opt-in only:** `include_in_portfolio_value` default **false**; existing accounts excluded until user enables.
- **Ledger only:** included value uses ledger-derived `current_balance`; manual/reference balances excluded until seeded (`balance_source=ledger`).
- **Scope `all`:** each eligible included account counted once (no double-count across portfolios).
- **Single portfolio:** include bank cash only when FD + portfolio-tagged movement associations resolve to that portfolio alone; otherwise exclude (conservative — no portfolio-specific ledger sub-balances yet).
- **Allocation:** new **Cash / Bank Cash** bucket; portfolio broker cash remains in **Other**.
- **Holdings:** `asset_type=BANK_CASH`; current value is the ledger balance; `invested_amount` and unrealized P/L are 0 (#97); no quantity/price.
- **FD stability:** when both FD principal and bank cash included, FD open/settle reclassifies cash ↔ debt without unexpected headline drops (principal); interest increases cash.
- **Performance/XIRR:** unchanged in FD-ACC-1..7 runtime; **FD-ACC-8A** design approved — **8B** value history, **8C** returns.

## 2026-05-19 — Greenfield stack
- **Django + DRF** replace FastAPI for HTTP and ORM
- **PostgreSQL** (Docker Compose) replaces SQLite file persistence
- **React + Vite** retained for frontend
- **KPulla5** remains the behavioral and API contract reference

## Data strategy (inherited)
- Transactions are source of truth
- Historical prices and FX rates cached in DB
- No live external market-data calls during dashboard rendering

## Schema strategy
- Django migrations only; no runtime `ALTER TABLE`

## Finance modules
- Pure Python in `backend/finance/`; no Django/ORM imports in calculation code

## UI strategy (inherited)
- No manual price input
- Prices derived from DB only

## Finance rules (inherited)
- BUY negative cash flow; SELL positive cash flow
- XIRR includes current valuation

## 2026-05-26 — MF-1: Mutual fund schema foundation
- **AMFI `scheme_code`** is the canonical mutual fund identifier (`Asset.symbol`, `MutualFundProfile.scheme_code`); scheme name is display metadata only.
- **Folio required** for mutual fund transactions via `Folio` FK on `MutualFundTransactionDetail` (unique per portfolio + asset + folio_number).
- **NAV date vs investment date** stored separately on `MutualFundTransactionDetail`; NAV date is primary for valuation (MF-3+ will align `Transaction.date`).
- **`HistoricalPrice` unique constraint** unchanged in MF-1: `(asset_symbol, date)` retained; nullable `asset` FK added only.
- **`Asset` uniqueness:** `(asset_type, symbol)` — allows same symbol string across types if needed.
- **`Transaction.asset_id` FK** deferred; stock flows continue using `asset_symbol` only.
- No NAV provider, sync, or read-path integration in MF-1.

## 2026-05-26 — MF-2: Mutual fund NAV cache and sync foundation
- **NAV sync writes** `HistoricalPrice` rows with `asset_type=MUTUAL_FUND`, `asset_symbol=scheme_code`, `source=amfi`, `currency=INR`.
- **NAV lookup** (`latest_nav_for_asset`, `list_mutual_fund_navs_in_range`) reads cached DB rows only — never calls external provider.
- **External provider** used only in explicit sync path (`sync_mutual_fund_navs` command / injected provider); not in holdings, summary, performance, or other read APIs.
- **`AmfiNavProvider`** fetches live NAV via MFAPI in MF-10; injectable `http_get` for tests; read paths still DB-only.
- **`POST /api/v1/nav/refresh`** and `sync_market_data` MF inclusion implemented in MF-9.
- Incremental sync: latest cached NAV + 1 day, else earliest MF transaction/detail `nav_date`; skip profiles with no anchor date.
- Per-scheme provider failure does not abort batch; stock/FX/benchmark sync unchanged.

## 2026-05-26 — MF-3: Mutual fund transaction API
- **`Transaction.date = nav_date`** for MF transactions (valuation-aligned with existing date-based logic).
- **`investment_date`** stored only on `MutualFundTransactionDetail` (cash-flow/reporting date).
- **`fees = paid_value - market_value`** when fees omitted on MF create/update; reject if negative.
- **Field mapping:** `asset_symbol=scheme_code`, `quantity=units_allotted`, `price_per_share=nav`, default `currency=INR`.
- **NAV verification:** optional compare against cached `HistoricalPrice` on write only; no external provider; full tolerance UX deferred to MF-6.
- **Summary/performance MF integration** remains deferred (MF-5).
- Stock transaction API request/response unchanged for non-MF rows.

## 2026-05-26 — MF-4: Mutual fund holdings and asset detail
- **Holdings grouping** for mutual funds: `(scheme_code, folio_number)`; stable `holding_key` = `{scheme_code}:{folio_number}`; stock holdings still group by `asset_symbol` only.
- **`asset_symbol` on MF holding rows** remains `scheme_code` for API compatibility.
- **Valuation read path** uses `latest_nav_for_asset` (cached `HistoricalPrice`, `asset_type=MUTUAL_FUND`) only — no external NAV provider on holdings or asset detail.
- **`nav_status`** on MF rows (`ok` \| `nav_missing`); `price_status` mirrors NAV for UI compatibility; stocks unchanged.
- **Asset detail:** `folio_number` query param required when multiple folios exist for the same scheme; single folio may omit param.
- **Summary/performance** MF inclusion implemented in MF-5 (see below).

## 2026-05-26 — MF-5: Mutual fund summary and performance
- **Valuation date:** `nav_date` → `Transaction.date`; timeseries and FIFO lot updates use NAV date.
- **XIRR / performance cash-flow date:** `investment_date` on `MutualFundTransactionDetail` (not `nav_date`).
- **Cash-flow amounts:** `paid_value` for MF BUY (negative) and SELL (positive); aligns with actual cash movement; stock flows unchanged (`qty×price±fees` on transaction date).
- **FIFO cost basis / summary invested:** NAV × units from transaction rows (fees excluded per existing FIFO); not `paid_value` — document divergence from cash-flow basis.
- **NAV forward-fill:** Last cached NAV per scheme carries forward on non-NAV calendar days (same pattern as stock prices in timeseries).
- **Summary/performance reads:** cached `HistoricalPrice` (`MUTUAL_FUND`) only — no external NAV provider.
- **NAV validation tolerance UX** implemented in MF-6 (backend status only; no frontend).

## 2026-05-26 — MF-6: Mutual fund NAV validation
- **Validation source:** cached `HistoricalPrice` only (`asset_type=MUTUAL_FUND`, `scheme_code`, `nav_date`); no external NAV provider on create/update/read.
- **NAV tolerance:** absolute **0.01 INR** between entered `nav` and `close_price`.
- **Market value tolerance:** absolute **1 INR** between entered `market_value` and `nav × units_allotted`.
- **Mismatch handling:** persist transaction; set `nav_verification_status` / `nav_verification_message` — no hard block unless structurally invalid (400).
- **Status values:** `VERIFIED`, `NAV_MISSING`, `NAV_MISMATCH`, `VALUE_MISMATCH`; legacy `OK`/`WARNING`/`UNCHECKED` retained for existing rows.
- **Helper:** `transactions/mf_nav_validation.py` — `verify_mutual_fund_nav_inputs`.
- Frontend validation UX deferred to MF-8.

## 2026-05-26 — MF-7: Mutual fund classification
- **`Asset.primary_asset_class`** is the MVP classification field (`EQUITY`, `DEBT`, `HYBRID`, `LIQUID`, `COMMODITY`, `OTHER`, `UNKNOWN`).
- **Hybrid funds** map to `HYBRID`, never auto-classified as `EQUITY`.
- **Explicit class wins:** stored non-`UNKNOWN` `Asset.primary_asset_class` is returned with `classification_source=EXPLICIT`.
- **Inference** uses `scheme_category`, `scheme_type`, `scheme_name` only — no external API; conservative keyword rules in `finance/mutual_fund_classification.py`.
- **Cash-equivalent** liquid/overnight/money market → `LIQUID` (not a separate enum).
- **International** funds → `EQUITY` with note; region/exposure split deferred.
- **On MF transaction create/update:** infer and persist class on `Asset` only when unset/`UNKNOWN`; does not override explicit class.
- **Exposure breakdown** and **tax classification** remain deferred (MF-10+ / future).

## 2026-05-26 — MF-10: Live mutual fund NAV provider
- **`AmfiNavProvider`** fetches NAV from MFAPI (`https://api.mfapi.in`) — AMFI-sourced data; `source=amfi` unchanged.
- **`market_data/providers/amfi_nav_parser.py`** — pure JSON/date/NAV parsing; Decimal values; INR currency.
- **Injectable `http_get`** on provider for tests; stdlib `urllib` only (no new dependency).
- **Error handling:** invalid scheme_code → no fetch; latest NAV network/parse errors → `None`; history fetch errors → `AmfiNavFetchError` (sync counts failure per scheme).
- **Read APIs remain DB-only** — no provider calls on holdings/summary/performance/transactions.
- Scheme search, CSV import, grouping setting, exposure/tax UI deferred to MF-11+.

## 2026-06-04 — Cash-4A.2: Cash-aware status and enable UI

- **Visibility:** `CashAwarePortfolioStatus` on Cash + Transactions; Cash-aware column + enable in Settings `PortfolioManagement`.
- **Enable:** confirm → `PUT /portfolios/{id}` with `cash_aware_enabled: true` (and name/base_currency/is_active); `reloadPortfolios()`.
- **All Portfolios scope:** informational note only — no global enable.
- **No** bulk migration, disable CTA, or user deletion.

## 2026-06-04 — Cash-4A.1: New portfolios cash-aware by default

- **New portfolios** (POST `/portfolios` when field omitted, registration default portfolio): `cash_aware_enabled=true` via application services.
- **Explicit legacy:** `POST` may send `cash_aware_enabled=false`.
- **Existing DB rows:** unchanged — model column default stays `false`; no migration that flips existing portfolios.
- **Tester / dev repair:** `PUT /api/v1/portfolios/{id}` with `cash_aware_enabled: true` (no bulk enable-all command in this phase).
- **`Portfolio.id`:** globally unique internal PK; not per-user `id=1`. Future optional UI: `portfolio_number` / `display_order` per user (not implemented).

## 2026-06-04 — REMOVE: Cash shortfall backfill (Cash-7A/7B/7C)

- **`POST /api/v1/cash/backfill-preview`** and **`POST /api/v1/cash/backfill-apply`** **removed** — product direction changed.
- Shortfall simulation (minimum deposits before historical BUYs) is not supported long-term.
- Historical funding → manual `CASH_DEPOSIT` / `CASH_WITHDRAWAL` or **Bulk Cash Entries** (Cash-7D).

## 2026-06-04 — Cash-7D: Bulk cash entries schedule (user-defined funding history)

- **`POST /api/v1/cash/bulk-entries/preview`** and **`apply`** — manual `CASH_DEPOSIT` / `CASH_WITHDRAWAL` schedules (`once`, `monthly`).
- User enters **actual** amounts/dates (opening balance, monthly contributions, withdrawals).
- Apply requires `confirmed: true`; backend recomputes schedule; skips duplicate identical manual rows.
- Withdrawal schedules blocked when running balance would go negative; deposits normally safe.
- No settlements, no transaction mutation, no auto `cash_aware_enabled`.
- `/cash` → **Add Bulk Cash Entries** wizard (`CashBulkEntriesWizard`).

## 2026-06-04 — Cash-4A: Cash-aware BUY/SELL settlements (backend)

- **Gate:** `portfolio.cash_aware_enabled` only; no auto-enable-all.
- **Stock BUY:** `BUY_SETTLEMENT` = −(quantity×price_per_share+fees); sufficiency in `transaction.currency` as of `transaction.date`.
- **Stock SELL:** `SELL_SETTLEMENT` = +(quantity×price_per_share−fees); reject if proceeds ≤ 0.
- **MF BUY:** `BUY_SETTLEMENT` = −`paid_value`; ledger **`date` = `investment_date`** (not `nav_date`).
- **MF SELL:** proceeds = **`paid_value` when &gt; 0**, else `units_allotted×nav−fees`; same ledger date rule.
- **STOCK_SPLIT / DIVIDEND:** no settlement in Cash-4A (dividend deferred).
- **Insufficient BUY:** **400** with same shortfall shape as cash withdrawal API.
- **Delete:** settlement first; block SELL settlement delete if later balances would go negative.
- **Not in scope:** summary/performance/TWROR/XIRR, CSV preview, frontend modal UX (Cash-4B).

## 2026-06-04 — Cash-3A: Manual cash deposit and withdrawal APIs
- **`POST /api/v1/cash/deposits`** and **`POST /api/v1/cash/withdrawals`** create `CashLedgerEntry` rows only — no `Transaction` rows.
- Request amounts are positive; stored signed (+ deposit, − withdrawal).
- Withdrawals rejected with **400** when native-currency balance as of `date` (ledger `date <= withdrawal date`) is insufficient; response includes `required`, `available`, `shortfall`.
- No FX conversion for sufficiency; multi-currency balances stay separate.
- Deposits/withdrawals allowed before `cash_aware_enabled` is true.
- No summary/performance/TWROR/XIRR/BUY-SELL enforcement in this phase.

## 2026-06-04 — Cash-1: Cash Ledger schema foundation

- **New Django app `cash`** for portfolio balance infrastructure (not mixed into `transactions` investment rows).
- **`CashLedgerEntry`** table `cash_ledger_entries`; **`CashTransferGroup`** table `cash_transfer_groups` (schema Cash-1; HTTP writes **Cash-8A/8B**).
- **`Portfolio.cash_aware_enabled`** DB default `false` (existing rows); new portfolios created `true` from Cash-4A.1 onward.
- **Signed `amount`:** positive increases cash, negative decreases; `clean()` enforces sign by `entry_type`.
- **`linked_transaction`:** `PROTECT` — settlement rows block orphan deletes of linked BUY/SELL.
- **20 cash currencies** in `cash.constants.SUPPORTED_CASH_CURRENCIES` (not 22 — doc list aligned to implemented set).
- **Pure helpers:** `finance/cash.py` (`CashLedgerPoint`, balances, shortfall); **ORM:** `cash/services.py` — no HTTP, no summary/performance wiring in Cash-1.

## 2026-06-04 — Cash-0: Cash Ledger architecture (design only)

- **Cash is a portfolio balance component**, not an investment asset. Stocks and mutual funds remain investment assets with FIFO, Metric Sheet, and Compare analytics.
- **Cash contributes** to portfolio current value, value history, allocation, and buying-power checks; **cash does not** receive Asset Metric Sheet analytics (Sharpe, beta, alpha, Compare subjects).
- **Source of truth:** `Transaction` for investments; proposed **`CashLedgerEntry`** for cash movements. BUY/SELL settlements link to transactions via `linked_transaction`.
- **Currency-specific cash balances** stored in native currency; display conversion uses cached `FXRate` only — do not collapse ledger balances into display currency internally.
- **Legacy mode (default):** existing portfolios keep current TWROR/XIRR behavior (`_build_external_flows`: BUY = contribution, SELL = withdrawal) until `cash_aware_enabled` is explicitly enabled.
- **Cash-aware TWROR:** external flows = `CASH_DEPOSIT` / `CASH_WITHDRAWAL` / `TRANSFER_IN` / `TRANSFER_OUT` at single-portfolio scope (+ unlinked `ADJUSTMENT`); BUY/SELL + settlements = **internal** (zero external flow). All Portfolios: same-currency transfers net to zero in aggregated external flows. `STOCK_SPLIT` unchanged. Formula remains `finance/twror.py` `compute_twror_series`.
- **Cash-aware portfolio XIRR (Cash-6C.1 implemented):** external `CASH_DEPOSIT` / `CASH_WITHDRAWAL` / unlinked `ADJUSTMENT`; investor sign convention (deposit negative, withdrawal/terminal positive); terminal **including cash**; BUY/SELL excluded at portfolio level. **Asset-level XIRR** unchanged (asset BUY/SELL flows).
- **All Portfolios XIRR mixed mode:** cash-aware portfolios use ledger external flows; legacy portfolios use transaction BUY/SELL; merged in `display_currency` by date.
- **Cash-6C.2 TWROR/cumulative return:** Same external-flow rules as XIRR but TWROR sign (`CASH_DEPOSIT` positive); daily \(PV_d\) includes cash; `compute_twror_series` formula unchanged. Metric Sheet portfolio metrics use the same inputs. Asset-level and Compare unchanged.
- **All Portfolios scope:** `TRANSFER_OUT` / `TRANSFER_IN` neutral in aggregated TWROR/XIRR (internal between user portfolios).
- **Negative cash:** disallowed by default; optional advanced setting — open question.
- **Implementation phases:** Cash-0 docs → Cash-1 schema → Cash-2 APIs → Cash-3–8 UI/integration. See [cash-ledger.md](./cash-ledger.md).

## Cash Ledger — guardrails (agent summary, 2026-06-04)

Consolidated rules for ongoing Cash phases (detail in [cash-ledger.md](./cash-ledger.md), [320-cash-ledger](cursor-rules/320-cash-ledger.md)):

| Topic | Decision |
|-------|----------|
| **What cash is** | Portfolio balance component — **not** an investment asset; no Metric Sheet / Compare as AAPL-style subject. |
| **FX / currency** | **No implicit FX conversion** for BUY funding; same-currency cash required; native ledger balances; display FX is presentation only. |
| **Legacy vs cash-aware** | Existing portfolios stay `cash_aware_enabled=false` until explicit enable; **new** portfolios and registration defaults are cash-aware (`true`). |
| **Portfolio IDs** | `Portfolio.id` remains a **globally unique** internal PK (not per-user `id=1`). |
| **Settlements** | BUY/SELL settlements atomic with transactions; protected ledger rows not edited via manual cash APIs. |
| **Frontend** | No cash balance or future-impact math in React; `/cash` for ledger; unified Add modal routes cash to `/cash/*`. |
| **CSV** | No silent deposit creation; preview + user-confirmed auto-deposit only (Cash-5+). |
| **Cash-6+** | Portfolio value and TWROR/XIRR include cash only when that phase is implemented — do not leak cash into summary/performance early. |

## 2026-06-06 — Cash-8B: User-entered cross-currency portfolio transfer

- **`POST /api/v1/cash/transfers`** accepts explicit `source_currency`, `source_amount`, `target_currency`, `target_amount`; legacy `currency` + `amount` still works for same-currency transfers.
- **No market FX lookup** — the app records only what the user says was sent and received; no automatic target-amount calculation, fee calculation, or FX rate storage requirement.
- **`implied_rate`** (`target_amount / source_amount`) returned in API response for display only; not used for valuation, BUY funding, or performance formulas.
- **Source sufficiency** checked only in source currency; target portfolio has no cash requirement.
- **Same-currency** transfers require equal source/target amounts; all-scope TWROR/XIRR remain neutral (unchanged from Cash-8A).
- **Cross-currency** all-scope totals may differ from cached display FX because user-entered amounts are authoritative; no artificial neutralization in this phase.
- **Deferred:** transfer fees, same-portfolio FX conversion (Cash-8C+).

## 2026-05-26 — MF-9: Mutual fund NAV refresh API and combined sync
- **`POST /api/v1/nav/refresh`** — explicit MF NAV sync path only; optional `scheme_codes`; synchronous; returns synced/skipped/failed counts.
- **Read APIs remain DB-only** — no NAV provider on holdings, summary, performance, transactions, or asset detail reads.
- **`sync_market_data` / `force-sync`** include MF NAV sync by default; `--skip-mutual-funds` opts out.
- **MF provider failure** does not fail stock/benchmark/FX success on full sync.
- Live provider implementation completed in MF-10.

## 2026-06-14 — FD-ACC-0: Fixed Deposit Accounting Phase 1 (design only)

- **Bank cash ledger is separate from portfolio cash ledger.** Planned `CashMovement` (user/bank-scoped) must not reuse `CashLedgerEntry` (portfolio-scoped broker cash). Cross-ledger transfers are not auto-created in FD-ACC-1.
- **FD portfolio value stays principal-only** until a separately approved valuation phase; accrued interest is never added to FD `current_value` in FD-ACC-1..6.
- **Ledger is source of truth** for bank `current_balance`; cached balance updated on write; manual balance edits deprecated once ledger is live.
- **Interest accounting:** `FixedDepositInterestPayment` stores gross / tax_withheld / net; `CashMovement` credits **net only** (TDS pattern mirrors portfolio `TAX_WITHHELD` on SELL). **Implemented FD-ACC-4** — immutable interest payment rows; COMPOUNDED FD soft warning.
- **Legacy FDs:** MVP records remain valid without backfilled movements; lifecycle APIs accept `create_cash_movements=false` for optional reconciliation.
- **Settlement model:** maturity/closure via **status transition + generated movements** — mark `MATURED` without movements, then settle to `MATURED_SETTLED`/`CLOSED`; **implemented FD-ACC-5**; settlements immutable.
- **Renewal:** new `FixedDeposit` with `renewal_of`; optional `FixedDepositRenewalGroup`; **direct rollover** skips bank movements for reinvested principal; **movements only for cash payout portion**.
- **`CashMovement.portfolio`:** nullable FK; required and validated when linked to an FD (must match FD portfolio).
- **Performance/XIRR:** integrated in **FD-ACC-8B/8C** — value history + return metrics include FD principal and opt-in bank cash.
- **Runtime:** FD-ACC-0 is docs-only — no migrations, APIs, or UI. See [fixed-deposits-accounting.md](./fixed-deposits-accounting.md).

## 2026-06-14 — FD-ACC-0.1: Approved FD accounting product decisions (docs only)

- **Maturity status flow:** `ACTIVE` → `MATURED` (unsettled; principal still contributes) → `MATURED_SETTLED` or `CLOSED` on settlement. **Do not** skip to direct `CLOSED` on maturity date alone.
- **Direct rollover + partial payout:** new `FixedDeposit` with `renewal_of`; **no bank movement** for rolled principal; movement **only for `cash_payout_amount`**; `FixedDepositRenewalGroup.direct_reinvest_amount` records direct reinvestment.
- **Negative bank balances:** disallowed in FD-ACC-1; overdraft deferred to future explicit bank setting.
- **Opening balance:** `opening_balance` → `OPENING_BALANCE` movement **opt-in wizard only**; never auto-backfill existing accounts.
- **`current_balance` on PUT:** rejected or ignored once ledger exists; corrections via `ADJUSTMENT` / reversal movements.
- **`COMPOUNDED` interest payout:** soft API/UI warning; do not block.
- **`include_in_portfolio_value` (FD-ACC-6):** allow only when bank cash is unambiguously one-portfolio or portfolio-specific balances computable; block/warn on multi-portfolio movement history.
- **Runtime:** docs-only — no code/migrations/API/UI changes.

## 2026-06-14 — FD-ACC-1: Bank CashMovement ledger foundation

- **`CashMovement` model** in `debt` app — positive `amount` + `direction` (`CREDIT`/`DEBIT`); table `cash_movements`.
- **Ledger authoritative** for `BankAccount.current_balance` (cached on write); `finance/bank_cash.py` pure helpers.
- **APIs:** `GET/POST /cash-movements`, `GET /cash-movements/{id}`; `POST /bank-accounts/{id}/seed-opening-balance`.
- **Manual types only** on POST: `MANUAL_DEPOSIT`, `MANUAL_WITHDRAWAL`, `ADJUSTMENT`; opening balance via seed endpoint only.
- **Immutable ledger:** PUT/DELETE on movements return **405**; no hard deletes in FD-ACC-1.
- **Overdraft disallowed;** PUT `current_balance` rejected when ledger exists.
- **Portfolio summary unchanged** — bank cash not included; FD principal unchanged.
- **Frontend:** Settings bank accounts — read-only ledger balance, seed opening balance button, explanatory note.
- **Deferred:** FD renewal movements, reversal API (FD-ACC-6+).

## 2026-06-14 — FD-ACC-3: Mandatory FD opening bank cash outflow

- **New FD create** atomically records `FD_OPENING` system DEBIT (`CashMovement`) from linked bank account for `principal_amount` on `investment_date`.
- **Insufficient bank balance** rejects FD create (**400**) with `required`, `available`, `shortfall`, `currency`; no FD row persisted.
- **Legacy FDs** without opening movement remain valid; no auto-backfill.
- **Immutable after opening movement:** `principal_amount`, `bank_account_id`, `currency`, `investment_date`, `portfolio_id` on PUT.
- **API response:** `has_opening_cash_movement`, `opening_cash_movement_id` on FD list/detail/create.
- **Portfolio summary unchanged** — FD principal included; bank cash excluded.
- **Deferred:** bank cash in portfolio value (FD-ACC-7), backfill wizard.

## 2026-06-14 — FD-ACC-6: Fixed Deposit renewal workflow

- **`FixedDepositRenewalGroup`** audit model links old FD, new FD, settlement, and payout breakdown (`direct_reinvest_amount`, `cash_payout_amount`, interest fields).
- **`POST /fixed-deposits/{id}/renew`** atomically: old FD → `MATURED_SETTLED` with maturity settlement; new FD `ACTIVE` with `renewal_of`.
- **Direct rollover:** no bank `CashMovement` for reinvested principal; renewed FD uses internal `skip_opening_debit=True` on `create_fixed_deposit` — normal `POST /fixed-deposits` still creates `FD_OPENING` debit.
- **Cash payout:** `cash_payout_amount` → `FD_MATURITY_PRINCIPAL` CREDIT only (not full old principal). Net final interest → `FD_MATURITY_INTEREST` CREDIT when `gross_interest − tax_withheld > 0`.
- **Settlement record:** `principal_returned` = old principal (economic); `principal_cash_movement` only when `cash_payout_amount > 0`.
- **Portfolio:** old settled FD excluded; new renewed FD principal included; bank cash still excluded (FD-ACC-7).
- **Deferred:** bank cash in portfolio value (FD-ACC-7), performance/XIRR (FD-ACC-8), reversals.
