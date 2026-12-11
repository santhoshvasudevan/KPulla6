# Name-first transaction entry and pending investment review

## Problem Statement

Recording a mutual fund transaction requires knowing a scheme code and typing a folio number without useful suggestions. Dates, NAV, payment, units and charges are difficult to reconcile in the form. When the exact NAV or allotted units are unavailable, an investor cannot safely preserve a payment without inventing transaction data.

Stock entry similarly requires remembering symbols and cannot check whether a statement price is plausible for the execution date. The app has no explicit pending redemption lifecycle, and detecting overselling later in analytics does not prevent an invalid sale from being recorded. Missing details, price mismatches and unpaid redemption proceeds need an understandable review workflow without creating duplicated cash, units or fictitious gains.

## Solution

Provide name-first selection, owned-folio suggestions, exact-date NAV assistance and backend-calculated amount previews. Support auditable Pending Investment and Pending Redemption records, preserve confirmed payments and executed units exactly once, and make uncertainty explicit in reporting. Add nonblocking stock price plausibility labels and a distinct transaction-review queue reachable from Portfolio Health.

Status: product design approved on 6 December 2026. Scheme search, folio suggestions, classified amounts, the review queue, dated unit rejection, paid-only pending purchase recording, and confirmed completion that reuses the original payment are implemented. Redemptions and price checks are not. The user approved API-workflow tests, UI tests and isolated Chrome acceptance with synthetic data. Writing or publishing this specification does not authorize changing real portfolio records.

## User Stories

1. As an investor, I want to type a fund name rather than find a scheme code, so that recording a purchase is straightforward.
2. As an investor, I want suggestions after three characters, so that I can find relevant schemes without a large unfiltered list.
3. As an investor, I want similarly named schemes distinguished, so that I select the intended plan and option.
4. As an investor, I want the chosen code populated read-only, so that its identity cannot diverge from the selected name.
5. As an investor, I want an explicit selection rather than automatic acceptance of the first match, so that typing cannot choose the wrong investment.
6. As an investor, I want my existing folios for the scheme suggested, so that I do not have to memorize account references.
7. As an investor, I want selected-portfolio folios ranked first and my other portfolios labeled, so that I understand the destination.
8. As an investor, I want to enter a new folio number, so that I can record a new holding.
9. As an investor, I want my folios hidden from other users, so that account references remain private.
10. As an investor, I want selecting a folio number to leave existing holdings where they are, so that new entry does not move history.
11. As an investor, I want Investment Date to initially fill NAV Date, so that normal same-day entry is faster.
12. As an investor, I want to change NAV Date independently, so that payment and allotment can occur on different dates.
13. As an investor, I want exact-date cached NAV shown automatically, so that I do not retype known information.
14. As an investor, I want missing NAV fetched explicitly for the selected date, so that I can complete data without uncontrolled provider calls.
15. As an investor, I want unavailable, failed and successful lookup outcomes distinguished, so that a provider outage is not mistaken for no published NAV.
16. As an investor, I want a conflicting statement NAV preserved for review, so that the shared cache is not silently overridden.
17. As an investor, I want the confirmed provisional-NAV route retained, so that known statement details can be recorded when the provider cannot supply NAV.
18. As an investor, I want NAV times units previewed as I type, so that I can compare the transaction value with my statement.
19. As an investor, I want the transaction-date value distinguished from current holding value, so that the same label does not mean two different amounts.
20. As an investor, I want my actual Paid Value confirmed, so that the app records real money rather than a derived assumption.
21. As an investor, I want a suggested difference classified before it becomes fees, so that rounding, withholding and other discrepancies are not mislabeled.
22. As an investor, I want a purchase payment saved when NAV or units are unknown, so that incomplete information does not prevent recording reality.
23. As an investor, I want that pending payment deducted from applicable tracked cash once, so that spent money is not available for another purchase.
24. As an investor, I want paid money carried as a qualified pending amount, so that missing allotment does not create an artificial loss.
25. As an investor, I want no NAV or units invented for pending purchases, so that I cannot sell nonexistent holdings.
26. As an investor, I want a completion preview when missing data becomes available, so that a refresh cannot silently change my records.
27. As an investor, I want completion to update the original transaction and reuse its payment, so that I do not acquire duplicate units or cash debits.
28. As an investor, I want to record an executed redemption with known units even when NAV is missing, so that my remaining units are accurate.
29. As an investor, I want sales limited to the dated balance of the selected scheme and folio, so that I cannot oversell.
30. As an investor, I want an executed pending sale's units unavailable immediately, so that a second sale cannot reuse them.
31. As an investor, I want backdated edits checked against later transactions, so that correcting one record cannot make another sale invalid.
32. As an investor, I want redemption payment marked Received or Awaiting payment, so that I know whether proceeds can be spent.
33. As an investor, I want a pending receivable replaced by received cash, so that both are never counted as wealth at once.
34. As an investor, I want statement-confirmed net proceeds used when known, so that a missing provider NAV does not discard supported monetary information.
35. As an investor, I want estimated receivables labeled with their valuation basis, so that I know their uncertainty.
36. As an investor, I want redeemed units to stop following later market prices, so that awaited cash does not act like continuing fund exposure.
37. As an investor, I want unsupported values shown unavailable rather than zero, so that my reports do not manufacture a loss.
38. As an investor, I want pending amounts in a separate allocation bucket, so that they are neither spendable cash nor completed investment exposure.
39. As an investor, I want affected totals qualified without disabling unaffected positions, so that the app remains useful and honest.
40. As an investor, I want Portfolio Health to show how many transactions require review, so that unresolved records are visible.
41. As an investor, I want transaction-specific reasons and filtered review links, so that I can resolve the actual problem.
42. As an investor, I want one transaction counted once despite multiple issues, so that the review count is meaningful.
43. As an investor, I want transaction review separated from contribution coverage, so that clearing one cannot falsely clear the other.
44. As an investor, I want the stock field called Stock Name, so that it invites a company-name search.
45. As an investor, I want typing Uni to suggest Unity Software with symbol U alongside relevant matches, so that I can recognize the intended company.
46. As an investor, I want known short tickers accepted, so that a three-character name threshold does not exclude valid symbols.
47. As an investor, I want unknown stock identity entered explicitly for review, so that catalog gaps do not force a wrong listing.
48. As an investor, I want execution-day Low and High compared with my entered price, so that obvious entry errors are highlighted.
49. As an investor, I want incompatible or missing price data distinguished from a mismatch, so that I am not falsely warned or falsely verified.
50. As an investor, I want legitimate out-of-range statement prices saved with review labels, so that reference-market limitations do not prevent recordkeeping.
51. As an investor, I want to accept a price exception with a reason while preserving its original evidence, so that reviewed exceptions remain auditable.
52. As an investor, I want provider failures and retries not to duplicate my financial events, so that recovering missing data is safe.

## Implementation Decisions

### Delivery branch and sequencing

- The user explicitly selected **Morecharts** for this batch. Implement, verify and fix this specification and its child tickets on that branch, retaining focused per-ticket commits. This overrides the default one-ticket/one-branch convention for this batch only.
- Start from the latest published Morecharts tip and preserve earlier ticket commits. Follow native blocking dependencies; use one active writer per checkout/branch rather than concurrent writers or an independent main-based branch for each ticket.
- Publish ticket commits to Morecharts for subsequent work. Do not merge individual tickets into main. The complete batch is intended for a later Morecharts-to-main PR after combined final acceptance and explicit merge authorization.

### Selection, dates and amount previews

- Extend the existing transaction-entry workflow rather than adding a second posting path. Keep portfolio, record type and action explicit; searches and preview results must be tied to the currently selected form context. Do not silently change a selected portfolio when choosing an instrument or folio.
- Scheme-name search uses the stored directory after at least three characters and returns ranked matches with the identifying name, scheme code and available plan/option details. Require selection of a stable identity; show the code read-only for a selected scheme. An unfinished name query is not a selected scheme. Do not create a shared scheme from a guessed name or leak another user's account data.
- Folio suggestions are authenticated and scheme-specific. Rank the selected portfolio first, label the user's other portfolios and allow a new number. Selecting a number from another portfolio may identify a new destination-specific folio record; it never copies or transfers the original holdings. Preserve portfolio + scheme + folio holding identity and leading zeros in folio numbers.
- Initially copy Investment Date to NAV Date. Once NAV Date is explicitly changed, subsequent Investment Date edits must not silently overwrite that choice. Changing the scheme/date invalidates obsolete preview results and provisional authority. Cash uses the real payment/receipt date under the applicable funding model; NAV ordering uses the intended NAV/recognition date.
- Reuse exact-date cached NAV lookup and explicit, controlled missing-NAV fetching. No nearest-date fallback may satisfy a completed write. Cached NAV remains canonical; retain a conflicting statement observation for review without writing it into the shared cache. Preserve the existing manual provisional-NAV exception after an unsuccessful exact-date fetch, including explicit confirmation, positive known units and its provenance boundaries. A paid-only pending record is not an implicit provisional-NAV consent.
- Backend previews calculate transaction-date NAV times units and direction-aware payment differences using decimal precision. React updates the displayed preview as inputs change; it does not calculate finance amounts. Preserve statement units, actual payment and independently supplied details rather than silently rewriting them when NAV changes.
- Confirm whether the difference represents charges, tax, rounding or unresolved discrepancy before storing fees. Do not infer a fee from every difference, silently turn a negative difference into a fee, or infer charges from an unverified provisional NAV. Distinguish gross redemption value, fees, withholding and net proceeds; count each component once.

### Pending purchase lifecycle

- Introduce an explicit pending record that can retain a selected scheme/folio, known payment, dates, source/provenance and missing-information reasons without requiring fictitious NAV, unit price, allotted units or a completed FIFO holding. Derive financial readiness, review reasons and payment status separately: a warning is not the same as an incomplete position.
- A confirmed paid purchase through the applicable tracked funding path deducts cash once on the payment date, subject to existing cash sufficiency and future-impact rules. Preserve legacy portfolio funding behavior and never auto-enable cash-aware mode or invent a funding deposit. The pending amount is unavailable to spend.
- Carry the pending purchase at recorded cost as an explicitly estimated value until recognition/completion. Keep recognized charges and the carrying value consistent with the shared net-profit rules; neither capitalize and expense the same charge twice nor assume unknown fees are zero. Pending status itself must not create another external contribution.
- A paid-only record does not create sellable units. Known provisional holdings follow the existing explicitly confirmed provisional rules rather than being silently reclassified as paid-only pending records.
- When missing NAV or other evidence becomes available, expose a completion preview. Do not infer allotted units by dividing payment by NAV, overwrite a statement, auto-confirm review, or create a second transaction. On confirmation, transition the same economic record, create its supported holdings once and reuse/link the payment already recorded.

### Executed redemption lifecycle

- Support pending MF SELL only for already executed activity with known positive redeemed units and a redemption date, even if exact-date NAV is missing. This is recordkeeping, not an order-placement or reservation system for unexecuted orders.
- Reject a sale exceeding available units in the authenticated user's selected portfolio, scheme and folio at the effective date. Do not borrow from another folio, another portfolio, a future purchase or unconfirmed pending-purchase units. Executed pending redemptions reduce availability once; completion must not reduce it again.
- Enforce this rule on create, edit, import, pending completion and backdated changes through shared backend validation. Revalidate the resulting chronological unit history, including later sales. Exclude the record being replaced from its old effect before evaluating its replacement. Enforce serialization where concurrent writes could both consume the same balance. Existing oversold history is exposed for explicit correction, never silently rewritten.
- Separate executed unit effects from NAV verification and settlement readiness. Keep the known removal of redeemed units out of continuing investment exposure without inventing a priced completed sale; track the associated lot/cost obligations so later completion can produce the correct result once.
- Require a distinction between Payment received and Awaiting payment. Credit a confirmed actual receipt once on its real receipt date through the applicable cash path. Before receipt, represent an unspent receivable separately. Receipt replaces the receivable with cash; later NAV verification must neither recreate cash nor remove units again.
- Prefer statement-confirmed net proceeds for a receivable. If unknown, permit a clearly labeled estimate using the latest reliable NAV on or before the executed redemption date, with the as-of date and basis disclosed. Do not use future NAV, promote an estimate to a verified transaction NAV or keep repricing redeemed units after execution. If no supported amount or trustworthy estimate exists, expose unavailable value instead of zero.
- Corrections remain audited and preserve actual economic events. Completing, retrying or merely relabeling a pending record must not implicitly refund a real payment, reverse an executed sale or create another receipt. Use the owning correction workflow when real source evidence changes.

### Valuation, allocation and review contracts

- Reuse the shared pending settlement-to-recognition valuation boundary. Existing implicit funding-in-transit adjustments and new explicit pending records must represent one economic amount, never two. Preserve same-day and half-open payment/recognition interval behavior and dated FX conversion.
- Current Value includes pending amounts once, clearly labeled Estimated where applicable. Calculate profit, XIRR, daily returns and other analytics only from supported inputs. Qualify affected totals as partial/estimated and expose unavailable metrics when essential inputs are missing. Do not invent pending gains or treat unknown value as an actual loss. Unaffected holdings and dates remain reportable.
- Do not force an incomplete pending amount into a fabricated NAV-times-units holding or FIFO cost just to reconcile totals. Keep Total Invested's remaining-investment-cost definition, pending disclosure and net-profit components consistent. Ordinary stock price-range warnings must not disable otherwise supported calculations solely because they require review.
- Add a temporary Pending reporting bucket for pending purchase payments and redemption receivables whenever present. It is not a new portfolio asset class. Do not also count those amounts as spendable Cash or continuing redeemed Equity/Debt holdings. Completion/settlement moves value to the appropriate holding or cash bucket once.
- Apply the same bucket, as-of dates and estimate/availability qualifiers to summary, allocation preview/history, value/performance histories, tables and tooltips, including All Portfolios and display-currency conversion. Shared fund NAV-only metrics never consume user provisional or pending-value estimates.
- Provide an owned/scoped review query and actions with stable transaction identity, reasons, missing evidence, status and permitted resolution. Portfolio Health shows a clickable count such as 3 transactions require review; count distinct transactions, not reasons. Link to the filtered Transactions review list with the selected scope preserved, and show each record's actionable details there.
- Keep transaction review separate from Contribution Coverage Review. Resolving price/NAV issues must not independently assert reconciled funding evidence; changes relevant to confirmed contribution evidence follow the shared revision/staleness rules. Completing one reason clears a transaction from the outstanding count only when its required review issues are resolved.

### Stock Name and price plausibility

- Rename the stock transaction field from ASSET SYMBOL to Stock Name. Search stored company names, aliases and tickers; display company name and symbol plus established listing/currency information. Use exact ticker/name matches, company/alias prefixes and word prefixes before weaker matches, with the user's instrument history breaking comparable matches. The Uni example must present Unity Software (U) as a leading relevant suggestion alongside other matching companies; do not auto-select it.
- Accept exact known short tickers below the company-name threshold. Retain an explicit advanced entry path for unknown instruments with required identity details and review. Do not silently create or map a company to another share class/listing. Catalog completeness is not guaranteed by the existing close-price cache.
- Introduce a suitable reference-data contract for daily Open, High, Low and Close plus listing/venue, quote currency, trading date/session, source and adjustment basis. The current historical cache and provider interface are close-only; do not derive an OHLC range from one close or rewrite the existing split-adjusted valuation close semantics.
- Compare the recorded per-share execution price against Low through High only when the reference listing, currency, date/session and adjustment basis are compatible. Open and Close are context, not tighter bounds; quantity is not part of a per-share check. Do not validate a EUR execution against a USD listing by silently applying display FX. Report missing/incompatible data as Verification unavailable.
- A valid financial transaction outside the compatible range can save with Price mismatch / Needs review. This plausibility warning does not relax positive quantity, known identity, ownership, cash, unit-availability or other structural validation. A provider outage must not block the applicable pending/unverified save route.
- Permit a user to retain the statement price with a recorded review reason, mark Reviewed exception and preserve the original comparison/provenance. Remove the resolved review item from the outstanding count without claiming Within range. Reference-data refresh must not silently change the entered execution price.
- Use cache first and explicit instrument/date-scoped Fetch missing data actions with failure/cooldown behavior. Autocomplete and dashboard rendering do not call live market providers. Do not infer that a failed request proves an instrument or published price does not exist.

### Interfaces, persistence and phase boundaries

- Extend versioned authenticated entry/search/preview, pending completion/receipt/review and reporting interfaces additively. Responses must expose readiness, review reasons, cash/unit effects, amount provenance and valuation certainty, not ambiguous boolean success. Define these contracts before implementation and preserve ordinary completed-transaction APIs where practical.
- Use explicit pending lifecycle, payment/receipt links and audit persistence through Django migrations. Completed MF detail currently requires NAV/units; do not bypass that contract using fabricated zero values or weaken it for all imports. Keep financial formulas framework-independent and financial orchestration in shared backend modules, not React.
- Keep cached provider observations, user statement observations and pending estimates distinguishable. Requests and previews must be scoped, stale-safe, atomic and idempotent where they change cash or units. A rapid scheme/date change cannot apply a stale preview or fetch result to another selection.
- Coordinate the Pending bucket, profit definitions, source identity and review navigation with the companion Scalable specification. Implement in focused search/form, pending purchase, redemption guard/settlement, reporting/review and price-validation phases; do not require one unreviewable change for the entire design.

## Testing Decisions

- Approved highest financial seam: authenticated API workflows from selection/preview through save, receipt/completion/review and portfolio reports. Assert public behavior and economic invariants rather than private helper shape or duplicated test formulas. Add UI workflow tests and isolated Chrome acceptance for user interaction.
- Reuse existing transaction API, MF exact-date lookup/fetch/provisional BUY/SELL/edit, cash sufficiency/future-impact, holdings/oversell, pending-MF-purchase edge, scoped valuation and analytics tests as prior art. Existing TransactionModal, Transactions, Dashboard and review-panel tests provide UI patterns.
- Search tests cover the three-character scheme threshold, explicit selection/read-only code, similar plan/option names, name/code disagreement, cancellation of stale responses, user-owned folios, portfolio ordering, new numbers, leading zeros and cross-user isolation. Stock tests cover Uni, known short tickers, ambiguous listings and explicit unknown identity.
- NAV tests cover independent date edits, exact-date lookup, absent cache versus lookup error, fetch success/unavailability/timeout, provisional consent boundaries, provider outage, cache/statement conflicts and unmodified shared NAV-only metrics. Mock providers; never use live market responses in regressions.
- Amount tests assert backend decimal rounding, transaction-date value, preservation of statement units/payment and direction-aware differences. Cover fees, withholding, refunds, rounding and a difference that cannot legitimately be called fees. Frontend tests assert displayed previews rather than duplicating finance math.
- Purchase lifecycle tests cover payment once, no invented units, no extra contribution, pending recorded cost/estimates, same-day and delayed allotment, pending at a bounded range's start, completion preview/confirmation, retries and reuse of the original cash posting. Prove the existing implicit pending valuation and new explicit lifecycle cannot both count the amount.
- Redemption tests reject oversells within a folio even if another folio/portfolio or a later date has units. Cover exact full redemption, partial sales, fractional precision, competing writes, replacement edits and a backdated change that invalidates a later sale. Pending executed units must be unavailable immediately and unchanged on completion.
- Settlement tests distinguish awaited versus received proceeds, actual receipt dates, statement-confirmed net proceeds, as-of-redemption estimates, unavailable estimates, no post-execution market repricing, and no duplicated receipt/unit effect across retries or delayed NAV resolution.
- Reporting tests cover Current Value certainty, affected/unsupported profit and return values, unaffected positions, Pending allocation/history, FX converted once, all-portfolio aggregation, provider-only fund metrics and independence of contribution coverage. A stock warning alone must not null supported metrics.
- Review tests count distinct owned/scoped transactions, retain multiple reasons and original evidence, preserve recorded prices on exception acceptance, remove only resolved items, retain unresolved items after partial correction, and protect other users. Verify pending-only actions cannot implicitly undo actual money or units.
- OHLC tests require compatible identity/currency/date/session/basis, inclusive Low/High boundaries and separate Within range, Price mismatch and Verification unavailable results. Include split-adjusted close-only cache, wrong listing/currency, missing data and off-session provenance. All comparisons are backend-generated.
- Run targeted suites then full backend/frontend/build and docs checks when implemented. Use synthetic SQLite and mocked providers for ordinary tests; prove concurrent unit consumption and lifecycle writes on disposable PostgreSQL with explicit isolation, never the live dev database. A SQLite concurrency test alone is insufficient evidence of the promised guard.
- Chrome acceptance must cover name search, folio selection, independent dates, automatic cached NAV display, explicit failed fetch, paid-only save, dashboard count/details, pending completion, full/oversold redemption, received/awaited cash, stock mismatch save and reviewed exception. Verify against a disposable synthetic environment; mocked component tests do not count as running-app acceptance.

## Out of Scope

- Placing trades or redemption orders, inferring executed units from money/NAV, inventing payments or refunding/restoring units merely because a pending record is cancelled or relabeled.
- Permitting a sale with unknown redeemed units, automatic cache overrides, nearest-date NAV as completed-write authority, or automatic finalization when a provider responds.
- Live background fetching on dashboard/form render, a complete global stock directory, bank synchronization, implicit FX conversion, or enabling cash-aware mode across existing portfolios.
- Automatically repairing existing oversold history, applying the user's private CSV reconciliation, or weakening generic CSV completion rules to accept incomplete transactions silently.
- Committing, pushing, deploying, migrating or modifying real portfolio data while preparing this specification.

## Further Notes

- Source: the approved 6 December 2026 name-first entry/pending-investment decision record and project glossary. The current strict completed-MF write and provisional-NAV policies remain implemented behavior until the pending lifecycle is released.
- Companion specification: [Scalable account imports, reconciliation and dashboard reporting](scalable-import-reconciliation-dashboard.md). This specification shares its review navigation, net-profit, valuation and pending-aware chart contracts rather than replacing them independently.
- The earlier [pending purchase valuation specification](../maintenance/pending-mutual-fund-purchases-spec.md) addresses already-recorded payment-to-allotment intervals. It remains relevant prior art; the explicit incomplete-entry lifecycle adds capabilities and must not regress or duplicate that interval adjustment.
- Tracking issue: [#85 — Name-first transaction entry and pending investment review](https://github.com/santhoshvasudevan/KPulla6/issues/85), labeled ready-for-agent after approval of the test boundaries. Split implementation into separately reviewable tickets with explicit dependencies. Specification approval does not authorize a live-data mutation.
