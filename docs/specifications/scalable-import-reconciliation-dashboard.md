# Scalable account imports, reconciliation and dashboard reporting

## Problem Statement

An investor tracks a securities broker account and a savings cash account as one portfolio. The app cannot import their supplied statement formats, existing estimated funding does not represent their actual dated activity, and transfers between the accounts can be mistaken for external contributions. A plausible combined balance can conceal incorrect account balances and financial history.

The dashboard also obscures the distinction between contributions, cash principal, capital gains and earned income. Review forms crowd the dashboard, allocation inspection is too small, and a standalone drawdown plot lacks the related returns and dated monetary values needed to interpret it.

## Solution

Represent Scalable Broker and Tagesgeld as separate accounts inside one reporting portfolio. Import their statement formats through a repeatable, reviewed workflow, reconcile actual cash and holdings, preserve correction history, and require evidence before confirming contribution coverage. Show a compact dashboard with consistent profit definitions, meaningful health links, usable allocation history and synchronized performance charts.

Status: product design approved on 6 December 2026. Ticket #88 previews and applies native broker stock and ETF BUY/SELL files. Ticket #89 adds native broker deposits, withdrawals, income, fees, tax, tax refunds, and reviewable transfer movements. Ticket #90 previews and applies savings statements. Ticket #91 posts splits, zero-cost receipts, same-file and later-file cancellations of unposted source rows, and an explicit same-portfolio security migration. Public transaction create, update, and generic CSV do not post a delivery or receipt. An already posted cancellation is refused and does not create an offsetting sell. Ticket #92 posts a bond purchase, a coupon at the statement net, and one sale when the user pairs a retirement with a principal payment. The 11 December 2026 user-approved [bond valuation fallback](../product-rules.md#bond-purchase-price-fallback-11-december-2026) supersedes the earlier missing-price-only rule: verified bond lots use labelled purchase-price estimates where cached market prices are absent. Ticket #94 previews and applies a source-backed correction for estimated broker and linked savings funding, a retained broker deposit, and a buy or sell whose values come from broker evidence. Contribution coverage confirmation and the remaining dashboard work are not implemented. This specification does not approve applying a correction to live portfolio data.

## User Stories

1. As an investor, I want my broker and savings accounts in one portfolio, so that I can see their combined wealth.
2. As an investor, I want each account's cash shown separately, so that a correct combined balance cannot hide account errors.
3. As an investor, I want savings cash excluded from securities buying power, so that only actually funded broker cash can finance a purchase.
4. As an investor, I want to import the broker export without reformatting it, so that statement entry is practical.
5. As an investor, I want to import the supplied savings CSV layout, so that its cash movements are recorded accurately.
6. As an investor, I want the destination account and currency made explicit, so that an ambiguous file cannot land in the wrong ledger.
7. As an investor, I want a preview of new, unchanged, corrected, ambiguous and rejected records, so that I understand an import before saving.
8. As an investor, I want repeated uploads to make no duplicate records, so that importing future statements is safe.
9. As an investor, I want overlapping exports matched without losing legitimate repeated payments, so that similar events remain distinct.
10. As an investor, I want ambiguous matches presented for review, so that the app does not silently overwrite my history.
11. As an investor, I want omitted rows in a later export retained, so that a partial export cannot delete earlier history.
12. As an investor, I want cancelled orders excluded with explanations, so that only executed activity changes my portfolio.
13. As an investor, I want taxes and refunds interpreted by event type, so that net cash is not taxed twice.
14. As an investor, I want account-to-account transfers linked, so that moving my own money is not a new contribution.
15. As an investor, I want misleading Deposit labels reviewed against provenance, so that internal transfers are classified correctly.
16. As an investor, I want unmatched transfer movements preserved with a warning, so that I can import the counterpart later.
17. As an investor, I want migration movements paired without creating new investment income, so that provider changes do not distort returns.
18. As an investor, I want splits and corporate-action reversals represented correctly, so that my share quantities remain accurate.
19. As an investor, I want security identity checked beyond its display name, so that another listing or share class is not substituted.
20. As an investor, I want bond purchases, coupons and principal redemptions distinguished, so that returned principal is not profit.
21. As an investor, I want estimated historical funding replaced through an audited correction, so that my dated contributions match statements.
22. As an investor, I want before/after balances and changes for the whole correction, so that I can approve a concrete result.
23. As an investor, I want a failed batch to leave my records unchanged, so that imports cannot partially corrupt a portfolio.
24. As an investor, I want invalid financial events to block the batch with useful errors, so that a successful import never silently drops money.
25. As an investor, I want reconciliation for each account and currency, so that aggregate agreement cannot conceal missing components.
26. As an investor, I want missing opening evidence and unexplained closing differences identified, so that Needs review is actionable.
27. As an investor, I want independent balance evidence distinguished from a calculated balance, so that confirmation is meaningful.
28. As an investor, I want coverage confirmed only for its supported period, so that partial history is not presented as complete inception history.
29. As an investor, I want stale confirmations rejected, so that a changed source cannot retain an obsolete approval.
30. As an investor, I want Net Contributions to exclude income and internal transfers, so that it shows money actually added minus withdrawn.
31. As an investor, I want cash principal excluded from Total Invested and profit, so that account transfers cannot create gains or invested cost.
32. As an investor, I want credited interest, dividends and coupons included in realized results, so that earned income is visible.
33. As an investor, I want costs, withholding and refunds counted once, so that Total P/L represents my recorded net result.
34. As an investor, I want cash interest identifiable inside the realized breakdown, so that I can understand income without another headline card.
35. As an investor, I want only the most useful top-level metrics, so that the dashboard is readable.
36. As an investor, I want contribution review in Transactions, so that investigation and correction are near the relevant activity.
37. As an investor, I want a clickable coverage warning in Portfolio Health, so that I can reach the right review without searching.
38. As an investor, I want my portfolio selection preserved when following review links, so that I investigate the correct scope.
39. As an investor, I want the allocation bar and breakdown without a repeated cash headline, so that the preview is concise.
40. As an investor, I want a taller allocation-history chart, so that changes in weights are easy to inspect.
41. As an investor, I want current allocation below the chart without a date selector, so that current and historical observations are not confused.
42. As an investor, I want historical bucket values through hover, keyboard or touch, so that past allocations are accessible.
43. As an investor, I want cumulative return, drawdown and daily return aligned in time, so that I can interpret performance episodes.
44. As an investor, I want actual dated portfolio value alongside percentage returns, so that I can relate performance to monetary wealth.
45. As an investor, I want deposits and withdrawals removed from performance calculations, so that funding is not shown as a gain or drawdown.
46. As an investor, I want missing prices and FX left as explicit gaps, so that charts cannot imply unsupported history.
47. As an investor, I want pending values consistently qualified across reporting, so that the companion transaction-entry feature cannot silently overstate certainty.

## Implementation Decisions

### Delivery branch and sequencing

- The user explicitly selected **Morecharts** for this batch. Implement, verify and fix this specification and its child tickets on that branch, retaining focused per-ticket commits. This overrides the default one-ticket/one-branch convention for this batch only.
- Start from the latest published Morecharts tip and preserve earlier ticket commits. Follow native blocking dependencies; use one active writer per checkout/branch rather than concurrent writers or an independent main-based branch for each ticket.
- Publish ticket commits to Morecharts for subsequent work. Do not merge individual tickets into main. The complete batch is intended for a later Morecharts-to-main PR after combined final acceptance and explicit merge authorization.

### Account and contribution boundaries

- Reuse the separate broker and bank ledgers, linked to one portfolio at the reporting boundary. Keep native-currency account balances; do not merge storage or duplicate an account balance into both ledgers. Link/inclusion changes alone do not create cash movements.
- Implement the broker-to-bank transfer capability needed by this workflow. A transfer has linked, auditable legs, consistent amount/currency/account identity, and one economic identity. The two legs cancel in the containing portfolio; neither becomes an external contribution. Respect account ownership, selected portfolio and All Portfolios aggregation.
- Determine external funding from provenance and scope, not an unconditional date cutoff or the word Deposit. Savings-account inception helps define coverage; it does not make every later credit an external contribution. Fee refunds, income and migration movements are not fresh deposits.
- Preserve cash-aware versus legacy behavior. Do not silently enable cash-aware mode, perform implicit FX conversion, or use savings cash directly for a securities BUY.

### Statement normalization and import workflow

- Support the broker layout with semicolon delimiters, ISO dates, German decimal/thousands notation, status, reference, description, instrument type, action, ISIN, quantity, price, amount, fee, tax and currency. Handle UTF-8 BOM, blank optional fields, signs and source precision without premature rounding.
- Support the supplied savings layout with comma delimiters, day-month-year dates and decimal-point amounts under type/date/amount. It has no stable reference, status, account or currency columns. Require an explicit owned-account and native-currency binding in preview; a filename is not proof of identity.
- Maintain the original source event and its normalization provenance. Broker event identity includes source account, provider reference and event/component role; one reference can legitimately identify both a security movement and a cash posting. Do not deduplicate across those roles or across accounts.
- Use exact-file identity and occurrence-aware matching for sparse savings records. Preserve multiplicity of identical date/type/amount rows. Do not promise that a fingerprint alone distinguishes every overlapping export or correction: require an explicit matching decision when ambiguous.
- Preview reports source rows, normalized events, proposed adds/changes/skips/errors, matching decisions, warnings and expected cash/holding/contribution effects by account/currency. Display before/after values and retained audit history. No financial records change during preview.
- Applying a preview is authenticated, scoped, atomic and idempotent. Reject a stale preview if affected source records, account bindings or relevant financial history changed. A retry cannot duplicate rows, transfer legs or settlements. Validate the complete resulting chronological history, rather than relying on unsafe row-by-row application order.
- Invalid numbers, unsupported financial events and unresolved security identities block the batch. Explicitly recognized cancelled orders and nonfinancial rows can be excluded with reasons. A valid unmatched transfer may be imported pending counterpart review; it must not be hidden or treated as confirmed external funding.
- Preserve existing generic stock and MF import contracts. The new source adapters feed shared financial write/validation boundaries; they are not a second implementation of holdings, cash or returns.

### Economic interpretation and historical correction

- Establish cash semantics per source event type. A trade notional, net distribution and tax-information field are not interchangeable. Preserve supplied gross/net/withholding detail, including negative tax refunds, and never subtract tax already included in a net amount.
- Security-transfer and corporate-action notional values are not automatically cash movements. Pair migration deliveries and receipts, model splits and zero-cost receipts, and retain cancellations/replacements without adding duplicate holdings. Split dates and ratios remain auditable.
- Resolve securities using stable identity and explicit listing mappings where established. Review share-class conflicts and unknown ISINs; a matching company name is insufficient. Support the bond lifecycle required by the source: purchase, coupon, retirement and principal cash receipt. Do not treat redemption principal as dividend income or create its cash twice.
- Build one reviewed historical correction proposal across both accounts. Retain the original records and actor/time/reason/source links through supersession, audited corrections or reversals. Apply changes through the owning transaction/transfer boundaries; do not directly edit protected settlement rows.
- Correct effective dates as well as amounts so historical balances and returns reflect the intended source history. Do not merely add a current-day balancing adjustment or leave estimated funding beside its imported replacement. Preserve unrelated portfolios and transactions.

### Profit and dashboard contracts

- Current Value includes eligible holdings, broker cash, bank cash and fixed deposits once, plus pending amounts under the companion specification. Total Invested includes remaining FIFO stock/MF purchase cost excluding fees and included FD principal; exclude broker/bank cash and sold lots. Do not let moving cash between accounts change investment cost or profit.
- Realized P/L comprises supported sale gains and recognized FD returns, net credited dividends/coupons/cash interest, minus recorded trading/service costs and sale withholding, plus recorded refunds. Deduct each charge once, including charges already reflected in net receipts. Preserve gross/tax detail when supplied and never invent an absent tax breakdown. Purchase fees remain separate expenses rather than part of Total Invested. Align asset, holdings and portfolio labels/definitions; clearly distinguish any gross capital-gain component from the net realized result.
- Unrealized P/L is the value of remaining investments less their remaining investment cost. Cash principal is excluded. Total P/L equals Realized plus Unrealized P/L and therefore includes recognized income. Cash Interest Earned is a realized-result component, not another amount to add to Total P/L.
- Retain Current Value and its market-data refresh timestamp in the header. The top metric cards are Net Contributions, Total P/L, Realized P/L, Unrealized P/L and XIRR. Preserve concise metric definitions and evidence qualifiers. Put Total Invested and account details lower, cash percentage in Allocation, and income components in the realized breakdown. Remove the Data Status headline card without removing actionable warnings.
- Remove the standalone Cash Allocation % headline from Allocation Preview. Keep its allocation bar and bucket amounts/percentages, including applicable Other/Pending reporting categories.
- Move the full Contribution Coverage Review workspace to a directly addressable Transactions section. Portfolio Health shows a clickable Contribution coverage — Needs review item when required. Preserve selected portfolio or All Portfolios, reveal the destination section, and update old anchors/review links. Keep the Net Contributions qualifier without another coverage card or duplicate banner.
- Contribution coverage requires supported opening/closing balances and reconciled movements for every included account/currency over its covered period, validated transfer/funding evidence and explicit confirmation of the reviewed revision. An internally reconstructed closing balance is not independent evidence. Missing evidence, unexplained differences or stale confirmation remain visible. Distinguish Complete from inception from Reconciled since date; never auto-confirm on import or clear status by moving the UI.

### Allocation and performance charts

- Increase Allocation History from the current compact 120 px to an approximately 480 px desktop plot, responsively sized. Keep range controls; remove the observation-date selector. The fixed table shows current Bucket, Percentage and Amount with its actual as-of date, not an older fallback disguised as current. History hover/focus/touch reports that date's bucket amounts/percentages and total without replacing the current table.
- Replace the standalone dashboard drawdown plot with aligned cumulative-return, drawdown and daily-return panels using the app's existing chart theme. The reference image defines the information structure, not its security, numeric values or exact style. Identify the selected portfolio/date range and reuse the canonical Sharpe value when available.
- Generate the dated series on the backend from the existing cash-flow-adjusted portfolio daily returns. Compound a normalized wealth index; cumulative return is index minus one, and drawdown is index divided by its running peak minus one. Reuse the existing baseline/range/missing-return conventions so chart changes do not silently change Metric Sheet mathematics.
- Join actual dated, cash-inclusive monetary portfolio values independently from the normalized return index. Do not multiply a starting balance by the index to infer actual account wealth, and do not compute drawdown from unadjusted cash balances. Include income/cost effects already in returns only once.
- Synchronize crosshair and inspection across panels: date, actual monetary value, cumulative return, drawdown and daily return, with currency/percentage units explicit. Preserve missing valuation/FX as unavailable points and gaps, with accessible keyboard/touch inspection. Propagate pending-value estimates consistently rather than labeling them verified actual values.

### Persistence, safety and compatibility

- Use additive Django migrations where needed for source provenance, import revisions, account transfer identity and correction audit. Preserve existing financial records and public versioned API behavior where practical. Define new additive response contracts before implementation; do not mutate a schema at runtime.
- Financial normalization, valuation, contribution and profit calculations are backend responsibilities, with pure formulas remaining framework-independent. React formats API values and handles interaction. No live market-data calls occur during dashboard or lookup rendering.
- Keep personal statement files, financial totals, account identifiers and real-data reconciliation reports out of issues, fixtures and committed examples. Use sanitized synthetic events for shared acceptance evidence.

## Testing Decisions

- Approved test boundary: exercise complete financial workflows through the existing authenticated API boundary, then test visible Transactions/Dashboard behavior and isolated Chrome acceptance. Assert externally visible balances, holdings, contributions, profit, statuses and audit behavior rather than private helpers or implementation call order.
- Existing prior art includes stock/MF CSV import and cash-preview tests, dated allocation-history tests, net-contribution tests, checkpoint reconciliation and supersession tests, stale-confirmation tests, and portfolio performance/Metric Sheet API tests. Extend those seams rather than creating duplicate finance engines solely for testing.
- Use synthetic broker/savings fixtures covering both number/date formats, BOMs, cancellation, signed refunds, income, fees, duplicated references across event roles, corporate-action reversal/replacement, migration, bond principal and unique/ambiguous transfer pairs.
- Prove exact reimport and overlapping reimport behavior, multiplicity preservation, corrected source data, stale previews, retry idempotency, cross-user/account isolation, full rollback and unchanged unrelated portfolios. Assert source evidence records are not a route to mutate financial ledgers.
- Verify a complete before/after correction with dated cash sufficiency and holdings, independent account checkpoints, mismatched and missing evidence, correction invalidation, and confirmation only for the supported period. Reuse the existing all-active-checkpoint and audited-supersession behavior; a later checkpoint cannot hide an older active blocker.
- Verify net contributions exclude internal transfers, migration and income; cash principal is excluded from invested cost and profit; sale fees, service fees, income tax, negative tax and fee refunds are each recognized once. Include both cash-aware and legacy scope behavior and cached historical FX.
- Verify chart series align by date, retain gaps, agree with canonical Sharpe/return/drawdown results, and show independently valued money. Pure deposits/withdrawals and internal transfers must not create artificial investment performance. Include the companion feature's Pending reporting bucket and estimate qualifiers.
- Frontend tests cover the compact metric set, definitions, removed duplicate cash headline/date selector, current allocation table, hover/focus values, review navigation/scope preservation and chart units. Use existing Dashboard, Transactions, Allocation History and reconciliation-panel tests as prior art.
- Run targeted suites, then the full backend/frontend/build checks and docs validation when implemented. Unit/integration tests use synthetic SQLite and mocked providers. Prove competing import/confirmation/transfer writes on disposable PostgreSQL where database locking matters; SQLite alone is not proof of concurrency safety.
- Chrome acceptance must run the import preview, apply/retry, source matching, correction, checkpoint/confirmation, review links and charts against an explicitly verified disposable synthetic environment. Mocked chart tests are not browser acceptance. No live market calls or live-portfolio seeding during tests.

## Out of Scope

- Automatically applying the user's historical correction, recording invented funding, confirming unsupported inception, closing existing issues, committing/pushing changes or deploying a release as part of writing this spec.
- Bank synchronization, scheduled imports, broker trading, global instrument discovery on dashboard render, implicit FX conversion, portfolio-wide storage unification, or automatically enabling cash-aware mode.
- New Sharpe/risk methodology, changing the reference image's security data into portfolio observations, or copying its style exactly.
- Name-first manual entry and explicit pending BUY/SELL lifecycle implementation: those belong to the companion specification, sharing valuation and review contracts rather than being duplicated here.

## Further Notes

- Source: the approved 6 December 2026 Scalable/import/dashboard decision record and project glossary. These are future requirements; current API/product documentation remains a description of implemented behavior until release.
- Companion specification: [Name-first transaction entry and pending investment review](transaction-entry-pending-investments.md). Shared metric, Pending allocation and review navigation contracts must agree before dependent implementation phases are marked ready.
- The earlier settlement-to-allotment valuation spec covers an already-known MF purchase interval; the companion lifecycle must extend that behavior without counting both representations.
- Tracking issue: [#84 — Scalable account imports, reconciliation and dashboard reporting](https://github.com/santhoshvasudevan/KPulla6/issues/84), labeled ready-for-agent after approval of the test boundaries. Publishing does not authorize implementation or a live correction. Split execution into independently reviewable account/import, reconciliation, metric/dashboard and chart phases through subsequent tickets.
