# Product Rules — KPulla6 (Portfolio Insight)

**Purpose:** Single index of MVP product rules. Deep specifications live in linked docs — do not duplicate them here.

**Canonical deep docs:** [cash-ledger.md](./cash-ledger.md) · [cash-unification.md](./cash-unification.md) · [architecture.md](./architecture.md) · [api-design.md](./api-design.md) · [api-contracts.md](./api-contracts.md) · [frontend-design.md](./frontend-design.md) · [decisions.md](./decisions.md) · [mvp-release-checklist.md](./mvp-release-checklist.md)

**Agent rules:** [AGENTS.md](agents.md) · [Cash Ledger Cursor rule](cursor-rules/320-cash-ledger.md)

**Approved future behavior:** [Scalable imports, reconciliation and dashboard](specifications/scalable-import-reconciliation-dashboard.md) and [name-first transaction entry/pending investments](specifications/transaction-entry-pending-investments.md) specify target changes to profit, pending-value, transfer, import and review behavior. Ticket #86 lists broker and linked bank accounts. Ticket #87 records same-currency broker-to-savings transfers. Ticket #88 previews and applies native broker stock and ETF BUY/SELL files for one owned cash-aware portfolio. An applied trade is not edited or deleted through the generic transaction API; an audited correction is later work. Ticket #89 adds native broker deposits, withdrawals, dividends, interest, fees, tax, tax refunds, and reviewable transfer movements on that same preview. A transfer is not inferred from an amount. The import screen lists posted unmatched movements the user owns and links the out and in the user selects; that link does not create cash. An imported deposit or withdrawal takes the contribution-review locks before the portfolio row lock. Ticket #90 previews and applies a `type,date,amount` savings statement for one owned account and that account's currency. A Deposit label is not an external contribution. An explicit match to an outgoing broker transfer posts no extra cash, and that outgoing transfer can be claimed by only one savings deposit. Move to savings can use one already posted statement deposit as that credit. If both credits were already posted, the later link is refused and the balances stay as they are. Ticket #91 posts splits, receipts, cancellations, replacements, and an explicit security migration. Ticket #92 posts a verified Debt bond purchase, a coupon at its statement net, and one sale when the user pairs a retirement with a principal payment. Returned principal is not a dividend. Ticket #94 previews and applies one source-backed statement correction: estimated broker and linked savings deposits are reversed on their own dates, a retained broker deposit posts once, and a buy or sell takes its date, quantity, and price from broker evidence. Generic edit of a broker-posted trade stays locked. Ticket #96 keeps contribution coverage on Transactions and explains each included account and currency: missing opening evidence, a source-derived closing sum, an unexplained difference, and an unmatched transfer. A reconstructed closing total is not independent balance evidence. Verified transfer links can be cited as evidence and do not post cash. Complete from inception and reconciled since date stay distinct. An All Portfolios broker checkpoint names one owned active broker portfolio and reconciles only that portfolio. A stored scope total remains visible and is not proof for each broker portfolio. Ticket #98 includes net credited dividends, coupons, broker and savings interest, and recognized fixed-deposit income in Realized P/L once, with `realized_breakdown` on the portfolio summary and the same labels under the Realized P/L card. Gross and withholding stay source detail and are not subtracted again from a net credit. Unknown withholding stays null, and a blank imported tax cell is not reported as zero. One unconverted event leaves converted income of that kind in the total and marks the line partial. Cash principal and redemption principal stay out of income. Ticket #99 subtracts recorded purchase fees, sale fees, standalone service fees, sale withholding, and other recorded tax from Realized P/L once, and adds a proven refund once. A native `fee_refund` posts one positive `FEE_REFUND` row, increases broker cash and Realized P/L once, and is not a deposit, a tax release, or a contribution. A charge already inside a net credit is not deducted again. A deposit or an unclassified amount is not a refund. Sale gains stay gross FIFO, and Total Invested still excludes fees. The other profit-card and dashboard work in that specification remains future work. Ticket #116 reviews existing imported savings deposits/withdrawals with evidence-backed external classification, preview, revision-bound confirmation and retained revocation history. Classification posts no cash. Unresolved or changed provenance qualifies returns; proven reversals preserve dated flow offsets. Internal-transfer claims and external funding are mutually exclusive. Classification alone does not assert reconciled contribution coverage. These specs do not relax current completed-transaction/NAV validation or authorize live-data corrections.

---

## A. Cash Ledger rules

| Rule | Summary |
|------|---------|
| Cash is not an investment asset | Cash is a **portfolio balance component**. Stocks and mutual funds are investment assets (FIFO, Metric Sheet, Compare). See [cash-ledger.md §1](./cash-ledger.md). |
| Native-currency balances | Ledger balances are stored **per portfolio, per native currency**. Do not collapse ledger rows into display currency internally. |
| No implicit FX conversion | Display FX uses cached `FXRate` for **presentation only**. No live FX on read paths. |
| Same-currency BUY funding | When `cash_aware_enabled=true`, **BUY** must be funded from **broker** ledger cash in the **transaction currency** only. Linked savings or other bank cash is not buying power. Legacy mode still does not require a settlement. |
| No cross-currency BUY funding | USD cash must **not** automatically fund an EUR purchase (or any other currency pair). |
| Cash in portfolio analytics | Cash is included in **current value**, **allocation**, **value history**, **portfolio XIRR**, **portfolio TWROR**, and **cumulative return** (Cash-6+). |
| Cash excluded from investment analytics | Cash is **not** an Asset Detail Metric Sheet subject and **not** a Compare subject. |
| **Dual ledger (broker + bank)** | **Broker cash** (`CashLedgerEntry`) and **bank cash** (`CashMovement`) are **separate ledgers** — do not merge storage or auto-create cross-ledger entries. Unified at portfolio/UI level only. See [cash-unification.md](./cash-unification.md). |
| **Account list (#86)** | Cash overview `accounts` and portfolio summary `cash_accounts` show each broker currency balance and linked bank account once: name, portfolio inclusion, and native balance. `counts_in_combined_value` is true only when that positive balance is actually in the display-currency total. Summary also lists valued unlinked or ambiguous bank accounts as unassigned. Overview still requires `include_unassigned` to show them. |

---

## B. Cash-aware vs legacy portfolios

| Mode | Behavior |
|------|----------|
| **New portfolios / registration default** | `cash_aware_enabled=true` by default (Cash-4A.1). |
| **Existing portfolios** | May remain **legacy** (`cash_aware_enabled=false`) until the user explicitly enables cash-aware mode (Settings, Cash page, or `PUT /portfolios/{id}`). |
| **Legacy** | BUY/SELL treated as external flows for portfolio-level TWROR/cumulative return; no settlement enforcement. |
| **Cash-aware** | Linked `BUY_SETTLEMENT` / `SELL_SETTLEMENT`; portfolio external flows from **cash ledger** (`CASH_DEPOSIT`, `CASH_WITHDRAWAL`, unlinked `ADJUSTMENT`, transfers at single-portfolio scope). |

Do **not** bulk-enable legacy portfolios without per-portfolio user confirmation.

**After enabling cash-aware on a legacy portfolio:** Bulk Cash Entries / manual deposits record funding; they do **not** create historical `BUY_SETTLEMENT` / `SELL_SETTLEMENT` rows. Run `manage.py sync_cash_settlements` (dry-run, then `--apply` after `make backup-db`) — see [cash-ledger.md § CASH-HIST-1](./cash-ledger.md).

---

## C. Transaction and settlement rules

| Event | Rule |
|-------|------|
| Stock/MF transactions | Investment events in `transactions`; source of truth for holdings and asset analytics. |
| Cash ledger entries | Cash events in `cash_ledger_entries`; deposits, withdrawals, settlements, transfers. |
| **BUY** | Creates negative `BUY_SETTLEMENT` linked to transaction (cash-aware) when cash is required. A zero-cost receipt (price and fees both 0, such as a spin-off) creates no ledger row. |
| **SELL** | Creates positive `SELL_SETTLEMENT` = calculated proceeds (`qty × price − fees` or MF rules). Optional `actual_cash_received` creates negative `TAX_WITHHELD` when lower, or positive `TAX_RELEASED` when higher (released withheld tax); **net cash** = actual received (cash-aware). |
| **DIVIDEND** | Cash-aware row with `dividend_gross` creates positive `DIVIDEND_CASH` and, when tax is greater than 0, negative `TAX`. Net cash = gross − tax. Share count does not change. A dividend without `dividend_gross` (legacy CSV) creates no ledger row. |
| **STOCK_SPLIT** | No cash movement. |
| **SECURITY_DELIVERY** | Posted only by a paired native broker migration. Removes the dated quantity from FIFO lots. No cash movement and no realized gain. Public create, update, and generic CSV return 400 `security_migration_import_only`. |
| **SECURITY_RECEIPT** | Posted only by a paired native broker migration. Adds the dated quantity at the carried unit cost. No cash movement and no external contribution. Public create, update, and generic CSV return 400 `security_migration_import_only`. |
| **Mutual fund BUY/SELL** | Settlement uses `paid_value`; ledger **`date` = `investment_date`** (not `nav_date`). |
| Protected rows | `BUY_SETTLEMENT`, `SELL_SETTLEMENT`, `TAX_WITHHELD`, `TAX_RELEASED`, `DIVIDEND_CASH`, `TAX`, `TRANSFER_IN`, `TRANSFER_OUT`, FX conversion legs, any row with `linked_transaction_id` or `transfer_group_id`, and both legs of a broker-to-savings pair — change via transaction or transfer APIs only. A broker-to-savings pair is not editable one leg at a time. |
| Manual cash rows | `CASH_DEPOSIT` / `CASH_WITHDRAWAL` editable via `PUT`/`DELETE /cash/ledger/{id}` only when unlinked and **future-impact validation** passes. |

Settlement sync: `backend/transactions/cash_settlement.py` (atomic with transaction writes).

**MF cached NAV:** Create/update/import require positive exact-date INR cached NAV;
the backend uses it canonically with no override, date fallback, or provider read.
Missing cache blocks until explicit refresh supplies that date. Preserve statement
units/fees/market/paid values and `VALUE_MISMATCH`; never silently bulk-rewrite
history. Only a NAV-changing BUY correction with no linked cash and all
statement/cash fields unchanged skips historical settlement backfill; other
writes retain normal cash validation. Sole exception: a manual BUY or SELL may use a
user-confirmed provisional NAV after the same user's unsuccessful exact-date
fetch; it stays off the NAV cache and fund metrics. See
[provisional BUY](./mutual-funds.md#provisional-buy-nav-manual-only-exception-50)
and [provisional SELL](./mutual-funds.md#provisional-sell-nav-and-edits-51).
See [MF validation](./mutual-funds.md#nav-validation-strategy)
and [cash exception](./cash-ledger.md#nav-only-mf-buy-correction-2026-11-24).

---

### Bond purchase-price fallback (11 December 2026)

When posted source evidence identifies every transaction in a holding as the same bond, a date without a cached bond price on or before that date uses the remaining FIFO lots at their original purchase prices, excluding fees. This is an explicit valuation estimate, not market-price evidence. Multiple purchases retain their own lot costs; partial sales/deliveries remove FIFO lots; no quantity remains after full redemption. Future transactions or quotes cannot change an earlier fallback. Native currency and cached historical FX remain required; ambiguous/mixed-security or mixed-currency groups and stocks do not receive this fallback. Cached bond prices take precedence under the existing forward-fill policy. No synthetic price is written to the DB. Allocation History, value history, holdings and summary consistently label the fallback; dependent returns are qualified as estimated. Income, settlements, fees and net contributions are unchanged.

## D. Portfolio return rules

| Topic | Rule |
|-------|------|
| Cash-aware portfolio XIRR | External flows: `CASH_DEPOSIT`, `CASH_WITHDRAWAL`, allowed unlinked `ADJUSTMENT`; terminal includes **holdings + cash**. See [cash-ledger.md §6](./cash-ledger.md). |
| Cash-aware TWROR / cumulative return | Daily **cash-inclusive** portfolio value; external flows from cash ledger; **BUY/SELL internal** at portfolio level. |
| Asset-level analytics | Remain **investment-only** (asset BUY/SELL flows for asset XIRR; not cash ledger). |
| Foreign-currency cash | Multi-currency cash can produce **FX-driven display-currency returns** even without stock/MF activity — not a bug. |
| All-scope transfers | Same-currency transfer **nets to zero** in aggregated external flows; cross-currency uses user-entered amounts (may not net to zero in display currency). |

---

## E. Metric Sheet rules

**MF subject distinction:** Fund-level Asset Detail/Compare metrics use cached
NAV-only returns in native INR, independent of trades/folios and display currency.
Personal positions and Your Holding XIRR use a shared native-INR money-weighted
return (`personal_metrics.basis: native_inr`) for the selected position scope.
Portfolio-level metrics retain cash-flow-adjusted returns. See the
[MF performance contract](portfolio-finance/17-mf-nav-performance.md).

| Rule | Detail |
|------|--------|
| Primary stats input | **TWROR-style daily returns** from cash-flow-adjusted value series — not raw price-only returns, not XIRR as base input. |
| XIRR scope | **Full-scope** (inception through today) in Metric Sheet responses (`xirr_scope: "full_scope"`). |
| Benchmark metrics | Strict **date alignment** on daily return windows; missing benchmark → null metrics + warnings. |
| React | Displays backend-provided values only — no Sharpe, beta, volatility, drawdown, or periodic-return **calculation** in the client. |

See [architecture.md § Quantitative Statistics](./architecture.md).

---

## F. Transfer rules

| Rule | Detail |
|------|--------|
| Same-currency transfer | `TRANSFER_OUT` / `TRANSFER_IN` with equal amounts; **neutral at all-scope** for TWROR/XIRR and `current_value`. |
| Cross-currency transfer | User enters **source amount** and **target amount** separately; **no FX provider lookup**; no auto-calculated target. |
| Implied rate | `target_amount / source_amount` in API response — **informational only**; not used for valuation or BUY funding. |

Historical funding for legacy gaps: manual deposits/withdrawals or **Bulk Cash Entries** — not the removed backfill wizard.

---

## G. Frontend rules

| Surface | Responsibility |
|---------|----------------|
| React | **Format** values (currency, percent, labels); must **not** calculate financial metrics, cash balances, future-impact, or backfill values. |
| `/dashboard` | Header keeps Current Value and the refresh time. Headline cards are Net Contributions, Total P/L, Realized P/L, Unrealized P/L, and XIRR. Total Invested and cash accounts sit lower. Allocation Preview keeps bucket rows and does not add a Cash Allocation % headline. Allocation History keeps its range control, a taller chart, and a current table on `as_of`. Performance panels show cumulative return, drawdown, and daily return on one date axis, with cached portfolio value only in the inspection. A fresh visit uses the saved Dashboard default Portfolio (All Portfolios or one owned active Portfolio) with the saved display currency for the first scoped requests. After a Settings save, the next Dashboard visit uses the newly saved default. Header browsing does not persist that default. Other routes still start on All Portfolios. Settings-read failures stay explicit on Dashboard and keep the legacy All/EUR fallback on unrelated routes. An optional saved Summary and default 1Y Value History pair may render together for that saved default when both client and server flags are on. Matching synthetic fingerprints may be labeled current. Older saved results stay labeled not established current. Verified optional groups may also supply the default 1Y Metric Sheet, ALL Allocation History, Known Net Contributions, contribution coverage reconciliation, and transaction review when group freshness matches the pair enums. A supported Value History range on that same saved scope and currency may use a prepared daily linked range for Value History and the no-benchmark Metric Sheet. A linked miss falls back independently. A benchmark or non-value metric stays independent. Contribution coverage and transaction review stay separate. A group miss falls back on that panel only and does not cancel an unrelated independent panel request. After a covered transaction create, the prior pair may stay visible with an Updating cue until refresh replaces both results or the client falls back. Dashboard observes that pair for one finite visible 8,000 ms window anchored to the current navigation or selection. After that window a stable older saved result stays labeled saved; updating, failed, or unknown outcomes fall back. Any miss or uncovered change uses the independent reads. When the held saved version is the exact retained base for the same stamped owner, scope, membership, and currency, a check may apply a backend daily dated patch; otherwise the client uses one full authorized replacement. A patched chart does not animate unchanged points. The browser does not recalculate Value History or Metric Sheet returns. |
| Warnings / errors | Display backend `warnings`, shortfall payloads, and **409** future-impact structures — do not simulate fixes client-side. |
| `/cash` | Cash balances, ledger, deposit/withdrawal, transfer, bulk entries, manual edit/delete. |
| `/transactions` | Asset transaction table, unified Add modal (Cash \| Stock \| MF), CSV import. Mutual fund entry searches stored schemes by name and keeps the scheme code read-only (#103). Folio suggestions list the user's numbers for that scheme, with the selected portfolio first. A number from another portfolio fills the field only (#104). Investment date fills NAV date until the NAV date is edited (#105). A payment difference is classified before it is stored as a fee. Tax, rounding, and unresolved stay a zero fee, and a legacy edit keeps statement evidence until the scheme or NAV date changes. `#transaction-review` lists transactions that still have a required NAV, statement-NAV, or unresolved-amount reason (#106). That list is separate from `#contribution-coverage-review`. A mutual fund sale is saved only when that portfolio, scheme, and folio has enough units on the NAV date, in stored transaction id order (#107). A paid purchase with no NAV or units can be saved without creating a holding (#108). The form does not send a price or units on that path. Cash-aware portfolios debit the payment once. The review list shows the missing units and NAV and does not open the completed editor. Completing that row sends the NAV date, statement units, optional statement NAV, and a class and fee taken from the preview, without calculating units or posting the payment again (#109). A future NAV date is refused. The form shows the requested units, available units, date, scheme, and folio from the API. Cash **writes** via `/cash/*`; cash **ledger edit** on `/cash` only. |

---

## H. Data-safety rules

| Rule | Detail |
|------|--------|
| Live dev database | Treat Postgres (`portfolio_insight_kpulla6`) as production-like. |
| Bulk enable | No bulk-flip of `cash_aware_enabled` without explicit user action per portfolio. |
| Destructive ops | No `flush`, `TRUNCATE`, bulk transaction delete, or `make db-reset` without **backup + safety check + user approval**. |
| Tests | Use `DJANGO_TEST_USE_SQLITE=1` / `make test-backend` for automated tests — not live Postgres unless the user asks. |
| Migrations / real-data scripts | Run `make backup-db` and `make db-safety-check` before and after. |

Full protocol: [data-safety.md](./data-safety.md) · [workflows.md](./workflows.md).

---

## I. Bank cash & cash unification (CASH-MODEL-REFINE-0)

| Rule | Summary |
|------|---------|
| Bank account independence | `BankAccount` is a real-world account; `BankAccount.portfolio` is a **current portfolio link**, not ownership. |
| Bank ledger separate | Bank cash truth is `CashMovement` on `BankAccount` — not `CashLedgerEntry`. |
| Broker vs bank in UI | **Broker Cash** = securities buying power; **Bank Cash** = linked bank balances. Cash tab shows both ([cash-unification.md §5](./cash-unification.md)). |
| Linked vs unlinked | Linked → bank cash in portfolio **Bank Cash**; unlinked → external/unassigned (overview `include_unassigned`). |
| Link/delink | Classification/inclusion only — **no** ledger movements. |
| Transfer vs correction | **Transfer** = actual movement between ledgers (CASH-UNIFY-5). **Correction** = audited fix for mistaken entry (CASH-CORR-1). |
| FD funding — one source | Each FD uses **one** funding path: **linked bank account** OR **broker cash** from portfolio. **No** partial bank+broker split. |
| FD funding — today | **Bank path only** (`FD_OPENING` on bank ledger). Unlinked bank cannot fund FD. Broker-cash path **not implemented**. |
| FD portfolio (bank path) | Explicit `portfolio_id` at create; bank account is funding source only (CASH-MODEL-REFINE-1). |
| Inclusion (today) | `include_in_portfolio_value` opt-in; conservative single-portfolio inference (FD-ACC-7). |
| No cross-ledger auto-writes | Backfill and link/delink set FKs/flags only — no automatic transfer legs (CASH-UNIFY-5 deferred). |
