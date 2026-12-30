# Portfolio Insight — API Design (KPulla6)

## Approved specification work — not implemented

The [Scalable import/reconciliation/dashboard](specifications/scalable-import-reconciliation-dashboard.md) and [name-first transaction entry/pending investments](specifications/transaction-entry-pending-investments.md) specifications define future additive workflow and reporting contracts. Existing endpoint descriptions below remain the implemented contracts. A paid-only mutual-fund purchase whose NAV or units are unknown is `POST /api/v1/transactions/pending-purchases` (#108). Completion, redemptions, OHLC validation, native Scalable imports, and broker-bank transfers are not enabled by that recording path.

## Mutual-fund analytics subject separation

MF Asset Detail and Compare use native-INR NAV performance, not personal
cash-flow-adjusted holding returns. The additive contract, coverage rules and
personal XIRR semantics are specified in
[MF NAV performance](portfolio-finance/17-mf-nav-performance.md).

MF responses identify `performance_basis: nav`, `currency: INR`, `coverage`, and
separate `personal_metrics` with `basis: native_inr` and status `calculated` or
`unavailable`. Fund `metrics.return.xirr` is unavailable because XIRR is personal;
position header, holdings, Metric Sheet and Compare share the same native-INR
holding calculation. Existing routes/auth/scoping are retained. Fund metrics
do not require choosing a folio solely because several exist. Stock and portfolio
analytics are unchanged. Older examples below remain applicable to stock/portfolio
returns; MF return inputs follow this contract.

**Stack:** Django REST Framework · Base URL: `/api/v1`

This document describes the **target** REST API (carried forward from KPulla5). KPulla6 implements endpoints incrementally; only implemented routes are live in the running app.

## Implemented Endpoint Index

Quick reference for MVP endpoints. Detail sections below. Product rules: [product-rules.md](./product-rules.md). **Contract index (frontend + tests + error shapes):** [api-contracts.md](./api-contracts.md).

| Method | Path | Purpose | Frontend (`api.js`) | Backend tests |
|--------|------|---------|----------------------|---------------|
| GET | `/api/v1/portfolio/summary` | FIFO headline metrics, optional timeseries, cash-inclusive `current_value` | `fetchDashboardSummary` | `test_portfolio_summary_api.py` |
| GET | `/api/v1/portfolio/performance` | Value / cumulative return / TWROR series; benchmark overlay | `fetchPortfolioPerformance` | `test_portfolio_performance_api.py` |
| GET | `/api/v1/portfolio/dashboard-valuation-pair` | Opt-in saved Summary and default 1Y Value History pair, plus optional Metric Sheet, Allocation History, Known Net Contributions, reconciliation, and transaction-review groups; miss falls back | `fetchDashboardValuationPair` | `test_saved_dashboard_pair_167.py`, `test_saved_dashboard_pair_169.py`, `test_saved_dashboard_default_170.py` |
| GET | `/api/v1/portfolio/dashboard-linked-range` | Opt-in saved Value History and linked Metric Sheet for one supported range; miss falls back | `fetchDashboardLinkedRange` | `test_saved_dashboard_linked_171.py` |
| POST | `/api/v1/portfolio/dashboard-valuation-pair/check` | Version-aware saved-pair check; never builds or enqueues | `checkDashboardValuationPair` | `test_saved_dashboard_pair_168.py` |
| POST | `/api/v1/portfolio/dashboard-valuation-pair/retry` | Explicit retry of failed saved-pair refresh work | — | `test_saved_dashboard_pair_168.py` |
| GET | `/api/v1/portfolio/allocation-history` | Historical allocation snapshots with explicit unavailable gaps | `fetchAllocationHistory` | `test_allocation_history_api.py` |
| GET | `/api/v1/portfolio/net-contributions` | Since-inception known contribution/withdrawal report | `fetchNetContributions` | `test_net_contributions_api.py` |
| GET | `/api/v1/portfolio/reconciliation-report` | Read-only reconciliation revision/status and diagnostics | `fetchReconciliationReport` | `test_reconciliation_review_api.py` |
| POST | `/api/v1/portfolio/reconciliation/checkpoints` | Record dated native-currency checkpoint evidence | `createReconciliationCheckpoint` | `test_reconciliation_review_api.py` |
| POST | `/api/v1/portfolio/reconciliation/checkpoints/{id}/supersede` | Audited replacement of an active checkpoint | `supersedeReconciliationCheckpoint` | `test_checkpoint_supersession_api.py` |
| POST | `/api/v1/portfolio/reconciliation/evidence` | Record reviewed funding classification evidence | `createReconciliationEvidence` | `test_reconciliation_review_api.py` |
| POST | `/api/v1/portfolio/reconciliation/confirm` | Confirm reviewed coverage against a specific revision | `confirmReconciliationCoverage` | `test_reconciliation_confirmation_api.py` |
| GET | `/api/v1/portfolio/holdings` | Holdings table + allocation (includes cash) | `fetchHoldings` | `test_holdings_api.py` |
| GET | `/api/v1/portfolio/assets/{asset_symbol}` | Asset detail + FIFO metrics | `fetchAssetDetails` | `test_holdings_api.py` |
| GET | `/api/v1/analytics/performance-metrics` | Portfolio Metric Sheet | `getPortfolioMetricSheet` | `test_analytics_performance_metrics_api.py` |
| GET | `/api/v1/analytics/assets/{asset_symbol}/performance-metrics` | Asset Metric Sheet | `getAssetMetricSheet` | `test_analytics_asset_metrics_api.py` |
| GET | `/api/v1/analytics/compare` | Two-asset Metric Sheet compare | `getCompareMetricSheet` | `test_analytics_compare_api.py` |
| GET | `/api/v1/cash/balances` | Native-currency balances (no display FX in read path) | `fetchCashBalances` | `test_cash_api.py` |
| GET | `/api/v1/cash/overview` | Read-only broker + bank cash rows with `ledger_type` | `fetchCashOverview` | `test_cash_overview_api.py` |
| GET | `/api/v1/cash/ledger` | Paginated cash ledger | `fetchCashLedger` | `test_cash_api.py` |
| POST | `/api/v1/cash/deposits` | Manual `CASH_DEPOSIT` | `createCashDeposit` | `test_cash_api.py` |
| POST | `/api/v1/cash/withdrawals` | Manual `CASH_WITHDRAWAL` | `createCashWithdrawal` | `test_cash_api.py` |
| PUT | `/api/v1/cash/ledger/{id}` | Edit manual deposit/withdrawal | `updateCashLedgerEntry` | `test_cash_api.py` |
| DELETE | `/api/v1/cash/ledger/{id}` | Delete manual deposit/withdrawal | `deleteCashLedgerEntry` | `test_cash_api.py` |
| POST | `/api/v1/cash/ledger/{id}/reverse` | Reverse manual broker deposit/withdrawal (CASH-CORR-1A) | `reverseCashLedgerEntry` | `test_cash_ledger_reversals_api.py` |
| POST | `/api/v1/cash/transfers` | Same- or cross-currency portfolio transfer | `createCashTransfer` | `test_cash_api.py` |
| GET/POST | `/api/v1/cash/broker-savings-transfers` | Same-currency broker-to-linked-savings pair (#87) | `fetchBrokerSavingsTransfers`, `createBrokerSavingsTransfer` | `test_broker_savings_transfer_api.py` |
| POST | `/api/v1/savings-statement-import/preview` | Review one savings statement (#90) | `previewSavingsStatementImport` | `test_savings_statement_import_api.py` |
| POST | `/api/v1/savings-statement-import/apply` | Post a reviewed savings statement | `applySavingsStatementImport` | `test_savings_statement_import_api.py` |
| GET | `/api/v1/savings-statement-import/observations` | Applied savings deposits that are not linked yet (#90) | `listUnlinkedSavingsDeposits` | `test_savings_statement_import_api.py` |
| POST | `/api/v1/savings-statement-import/broker-links` | Link existing savings/broker transfer postings without cash | `linkSavingsStatementBrokerTransfer` | `test_savings_statement_import_api.py` |
| GET | `/api/v1/savings-funding-review` | Owned imported funding review in the value scope (#116) | `fetchReconciliationReport` (embedded review) | `test_savings_funding_classification_api.py` |
| POST | `/api/v1/savings-funding-review/preview` | Preview an evidence-backed classification without cash changes | `previewSavingsFunding` | `test_savings_funding_classification_api.py` |
| POST | `/api/v1/savings-funding-review/confirm` | Confirm a revision-bound audited decision | `confirmSavingsFunding` | `test_savings_funding_classification_api.py` |
| GET | `/api/v1/cash/broker-savings-transfers/{id}` | Inspect one broker-to-savings pair | — | `test_broker_savings_transfer_api.py` |
| POST | `/api/v1/cash/bulk-entries/preview` | Bulk schedule preview | `previewCashBulkEntries` | `test_cash_bulk_entries_api.py` |
| POST | `/api/v1/cash/bulk-entries/apply` | Confirmed bulk manual entries | `applyCashBulkEntries` | `test_cash_bulk_entries_api.py` |
| GET | `/api/v1/bank-accounts` | List active user bank accounts | `fetchBankAccounts` | `test_bank_accounts_api.py` |
| GET | `/api/v1/bank-accounts/{id}/balance` | Current / as-of ledger balance | `fetchBankAccountBalance` | `test_bank_accounts_api.py` |
| POST | `/api/v1/bank-accounts` | Create bank account | `createBankAccount` | `test_bank_accounts_api.py` |
| PUT | `/api/v1/bank-accounts/{id}` | Update bank account | `updateBankAccount` | `test_bank_accounts_api.py` |
| DELETE | `/api/v1/bank-accounts/{id}` | Soft deactivate bank account | `deleteBankAccount` | `test_bank_accounts_api.py` |
| POST | `/api/v1/bank-accounts/{id}/seed-opening-balance` | Seed `OPENING_BALANCE` from `opening_balance` | `seedBankAccountOpeningBalance` | `test_cash_movements_api.py` |
| POST | `/api/v1/bank-accounts/{id}/seed-balance` | Historical `MANUAL_DEPOSIT` for backdated FD funding | `seedBankAccountHistoricalBalance` | `test_bank_account_seed_balance_api.py` |
| GET | `/api/v1/cash-movements` | List bank cash movements (paginated) | `fetchCashMovements` | `test_cash_movements_api.py` |
| POST | `/api/v1/cash-movements` | Create manual movement | `createCashMovement` | `test_cash_movements_api.py` |
| POST | `/api/v1/cash-movements/{id}/reverse` | Reverse manual cash movement | `reverseCashMovement` | `test_cash_movement_reversals_api.py` |
| GET | `/api/v1/fixed-deposits` | List active fixed deposits (portfolio scope) | `fetchFixedDeposits` | `test_fixed_deposits_api.py` |
| POST | `/api/v1/fixed-deposits` | Create fixed deposit | `createFixedDeposit` | `test_fixed_deposits_api.py`, `test_fd_maturity_value_api.py` |
| GET | `/api/v1/fixed-deposits/maturity-estimate` | Read-only maturity estimate preview | `fetchFixedDepositMaturityEstimate` | `test_fd_maturity_value_api.py` |
| PUT | `/api/v1/fixed-deposits/{id}` | Update fixed deposit | `updateFixedDeposit` | `test_fixed_deposits_api.py` |
| DELETE | `/api/v1/fixed-deposits/{id}` | Soft deactivate fixed deposit (legacy/no-ledger only) | `deleteFixedDeposit` | `test_fixed_deposits_api.py` |
| POST | `/api/v1/fixed-deposits/{id}/cancel` | Cancel ledger-backed FD; reverse opening debit | `cancelFixedDeposit` | `test_fixed_deposit_cancellation_accounting.py` |
| GET | `/api/v1/transactions` | Paginated asset transactions | `fetchTransactions` | `test_transactions_api.py` |
| GET | `/api/v1/transactions/review` | Owned transactions that still require review (#106) | `fetchTransactionReview` | `test_transaction_review_api.py` |
| GET | `/api/v1/mutual-funds/folios` | Owned folio numbers for one scheme and portfolio (#104) | `listOwnedMutualFundFolios` | `test_mutual_fund_folio_suggestions.py` |
| POST | `/api/v1/nav/amount-preview` | Cached NAV × units and the unpaid difference (#105) | `previewMutualFundAmount` | `test_mf_amount_preview.py` |
| POST | `/api/v1/transactions` | Create stock/MF transaction | `createTransaction` | `test_transactions_api.py`, `test_cash_aware_transactions_api.py` |
| PUT | `/api/v1/transactions/{id}` | Update transaction | `updateTransaction` | `test_transactions_api.py`, `test_cash_aware_transactions_api.py` |
| DELETE | `/api/v1/transactions/{id}` | Delete transaction | `deleteTransaction` | `test_transactions_api.py` |
| POST | `/api/v1/transactions/import-csv` | CSV import (stock or MF) | `importTransactionsCsv` | `test_csv_import_api.py`, `test_mutual_fund_csv_import.py` |
| POST | `/api/v1/transactions/import-csv/preview-cash` | CSV cash shortfall preview (no writes) | `previewCsvImportCash` | `test_csv_import_cash_preview.py` |
| POST | `/api/v1/transactions/broker-stock-import/preview` | Native broker stock, corporate action, bond, and cash preview (no financial posts) | `previewBrokerStockImport` | `test_broker_stock_import_api.py`, `test_broker_corporate_actions_api.py`, `test_broker_bond_import_api.py` |
| POST | `/api/v1/transactions/broker-stock-import/apply` | Apply one broker stock preview | `applyBrokerStockImport` | `test_broker_stock_import_api.py`, `test_broker_corporate_actions_api.py`, `test_broker_stock_import_concurrency_pg.py`, `test_broker_corporate_action_concurrency_pg.py` |
| POST | `/api/v1/statement-corrections/preview` | Review one source-backed historical correction; posts nothing | `previewStatementCorrection` | `test_statement_correction_api.py` |
| POST | `/api/v1/statement-corrections/apply` | Apply one correction revision | `applyStatementCorrection` | `test_statement_correction_api.py`, `test_statement_correction_concurrency_pg.py` |
| GET | `/api/v1/statement-corrections/candidates` | List estimated deposits, posted sources, and trades the user can choose | `fetchStatementCorrectionCandidates` | `test_statement_correction_api.py` |
| GET | `/api/v1/statement-corrections/{id}` | Read the stored correction report and applied effects | — | `test_statement_correction_api.py` |

**Removed (not active):** `POST /api/v1/cash/backfill-preview`, `POST /api/v1/cash/backfill-apply` — use deposits/withdrawals or bulk entries instead.

### Implemented — Cash unification (CASH-UNIFY-1..4)

Design: [cash-unification.md](./cash-unification.md).

| Method | Path | Purpose | Phase |
|--------|------|---------|-------|
| GET | `/api/v1/cash/overview` | **Implemented (CASH-UNIFY-1)** — read-only broker + bank cash rows; optional `display_currency`, `include_unassigned` | CASH-UNIFY-1 |
| — | `BankAccount.portfolio` | **Implemented (CASH-UNIFY-1/4)** — nullable FK = **current portfolio link** / default investment portfolio; inference via `infer_bank_account_portfolios`. Link/delink via Settings (no movements). | CASH-UNIFY-1, 4 |
| — | `cash_overview_diagnostics` | **Implemented (CASH-UNIFY-4A)** — read-only management command; broker/bank summaries, unlinked accounts | CASH-UNIFY-4A |
| — | FD create portfolio rule | Derive `portfolio` from `bank_account.portfolio`; reject mismatch | CASH-UNIFY-2 |

**`GET /api/v1/cash/overview` query:** `portfolio_scope=all` or `portfolio_id`; optional `as_of_date`, `display_currency`, `include_unassigned` (default false).

**Response:** `rows[]` (`ledger_type`: `BROKER_CASH` | `BANK_CASH`), `accounts[]`, `totals`, `warnings`, exclusion counts for unassigned/ambiguous bank accounts.

**`accounts[]` (#86):** one row per in-scope broker currency balance and bank account shown for this overview. Fields: `account_kind` (`BROKER` | `BANK`), `account_name`, `bank_account_id` (bank only), `portfolio_id`, `portfolio_name`, `included_in_portfolio`, `native_currency`, `native_balance`, `counts_in_combined_value`. A linked bank account with no broker ledger still produces a zero broker row so both accounts are visible. `counts_in_combined_value` is true only when that account's positive balance is actually added to combined display value. A missing display-currency quote leaves it false. The list does not add a second copy of either balance to `totals` or portfolio `current_value`. Unlinked and ambiguous bank accounts stay out of this overview unless `include_unassigned=true`, and those rows have `included_in_portfolio: false`.

Portfolio summary `cash_accounts` uses the same row shape for the summary display currency. It also lists opted-in unlinked or ambiguous bank accounts that existing All Portfolios or single-portfolio valuation already counts. Those rows stay `included_in_portfolio: false` and are not given a selected portfolio link.

**Invariants:** No cross-ledger writes on link/delink or overview read; no table merge; does not change `/cash/balances` or summary/performance valuation. Securities BUY funding remains same-currency broker cash. Savings/bank cash is not buying power.

**Portfolio link semantics (CASH-MODEL-REFINE-0):** `portfolio_id` on bank account create/update sets the **current portfolio link**. Unlinked accounts (`portfolio_id` null) are external/unassigned bank cash in overview (excluded from single-portfolio scope unless `include_unassigned=true`). Changing the link does not post cash movements.

## Implemented in KPulla6

### Health
`GET /api/v1/health`

Public; no authentication required.

### Authentication (implemented)

Session-based auth for the React SPA. See `docs/auth.md` for setup.

| Method | Path | Auth |
|--------|------|------|
| GET | `/api/v1/auth/csrf` | Public |
| GET | `/api/v1/auth/me` | Session |
| POST | `/api/v1/auth/login` | Public |
| POST | `/api/v1/auth/logout` | Session |
| POST | `/api/v1/auth/register` | Public |
| POST | `/api/v1/auth/password-reset` | Public |

Google OAuth: `GET /accounts/google/login/` (django-allauth; redirects to `FRONTEND_URL` after success).

All other `/api/v1/*` endpoints require an authenticated session (`401`/`403` when missing).

**Response (200 OK)** — database reachable:
```json
{
  "status": "ok",
  "service": "kpulla6",
  "database": "ok"
}
```

**Response (503)** — database unreachable:
```json
{
  "status": "degraded",
  "service": "kpulla6",
  "database": "unavailable"
}
```

### Settings

`GET /api/v1/settings`

**Response (200 OK)**
```json
{
  "tax_rate_percentage": 15.0,
  "display_currency": "EUR",
  "dashboard_default_scope": "all",
  "dashboard_default_portfolio_id": null
}
```

`dashboard_default_scope` is `all` or `portfolio`. When the saved Dashboard default is one owned active Portfolio, `dashboard_default_portfolio_id` is that id. If no preference is stored, or the saved Portfolio is missing, inactive, or not owned by the signed-in user, GET resolves to All Portfolios and does not return the ineligible id. All Portfolios membership is still resolved later by the report endpoints.

`PUT /api/v1/settings` — partial update supported (at least one field required). The server writes only the fields present in the request, plus `updated_at`. Omitting the Dashboard default fields leaves the saved preference unchanged, including when a concurrent currency/tax-only save is based on an older settings snapshot. Clients must send an explicit `dashboard_default_scope` to save or change the default, and must include `dashboard_default_portfolio_id` when the scope is `portfolio`. Supplying `dashboard_default_portfolio_id` without `dashboard_default_scope` is a 400. Omitting those fields is not an implicit All Portfolios save.

**Request**
```json
{
  "tax_rate_percentage": 20.0,
  "display_currency": "USD",
  "dashboard_default_scope": "portfolio",
  "dashboard_default_portfolio_id": 3
}
```

**Response (200 OK)** — same shape as GET.

**Errors (400):** unsupported `display_currency` (allowed: `EUR`, `USD`, `INR`, `GBP`, `CHF`); `tax_rate_percentage` outside `0`–`100`; invalid Dashboard default field combination, including a Portfolio id without an explicit scope. Invalid mixed input is rejected before any settings field is written.

**Errors (404):** `dashboard_default_portfolio_id` is missing, inactive, or owned by another user. The previous preference is left unchanged, and the response does not include another owner's Portfolio name.

### Portfolios

`GET /api/v1/portfolios` — active real portfolios only (no virtual **All Portfolios** row).

**Response (200 OK)** — array of:
```json
{
  "id": 1,
  "name": "Default Portfolio",
  "description": null,
  "base_currency": "EUR",
  "is_default": true,
  "is_active": true,
  "created_at": "...",
  "updated_at": "..."
}
```

`POST /api/v1/portfolios` — create non-default portfolio (`201`). Validates non-empty name, unique active name (case-insensitive), max **5** active portfolios (including Default).

`PUT /api/v1/portfolios/{portfolio_id}` — update `name`, `description`, `base_currency`, `is_active`. Cannot deactivate Default Portfolio.

`DELETE /api/v1/portfolios/{portfolio_id}` — soft deactivate (`is_active=false`). Cannot delete Default Portfolio. Row and transactions are retained.

**Errors:** `400` validation; `404` unknown portfolio.

### Transactions

`GET /api/v1/transactions`

Query: `page` (default 1), `page_size` (default 20), `portfolio_scope=all`, `portfolio_id`, plus column filters:

| Param | Meaning |
| --- | --- |
| `asset_symbol` | Single symbol, case-insensitive exact match |
| `symbols` | Comma-separated symbols / AMFI scheme codes, case-insensitive (multi-select) |
| `date_from` | Include transactions with `date >= date_from` (YYYY-MM-DD) |
| `date_to` | Include transactions with `date <= date_to` (YYYY-MM-DD) |
| `date_after` | Alias for `date_from` (used by the "Later than" date mode) |
| `date_before` | Alias for `date_to` (used by the "Earlier than" date mode) |

`asset_symbol` and `symbols` are combined into one symbol set. Date filter modes map to: *Earlier than X* → `date_to=X`; *Later than X* → `date_from=X`; *Between A and B* → `date_from=A&date_to=B`. All filters are applied **before** pagination, so `total`/`pages` reflect the filtered set.

Default (no scope params): all active real portfolios. Cannot combine `portfolio_scope=all` with `portfolio_id` (`422`). Unknown/inactive `portfolio_id` → `404`. Malformed `portfolio_id` or date, or `date_from > date_to` → `400`.

`POST /api/v1/transactions/pending-purchases`

Records one owned mutual-fund purchase when the scheme, folio, paid value, and investment date are known and the NAV or allotted units are not (#108). The scheme must already be stored and the posted name must match it. The folio string keeps leading zeros. Currency is INR. `nav` and `units_allotted` are rejected. Optional `nav_date` is the intended recognition date and does not create units. Optional `client_request_id` returns the same row on retry (**200**, `replayed: true`) instead of posting cash again. Optional `observed_cash_balance` must match native INR cash on the payment date or the response is **409** `stale_cash` and nothing is written.

A cash-aware portfolio posts one negative `PENDING_MF_PURCHASE` ledger row on the investment date after the existing future-impact check. That row is not an external contribution and does not create a deposit. A portfolio that is not cash-aware stores the review row and posts no cash. Another user's portfolio is **404**. Insufficient cash is the existing **409** future-impact response.

The response has `id`, `portfolio_id`, `scheme_code`, `scheme_name`, `folio_number`, `investment_date`, `nav_date`, `paid_value`, `currency`, `estimated: true`, `nav: null`, `units_allotted: null`, `client_request_id`, and `replayed`. It is not a transaction and does not appear in holdings. Summary adds the paid value to current value and a Pending allocation bucket when display FX is available. Total Invested is unchanged. Missing FX leaves `current_value` null and the Pending bucket `value` null with `fx_status: fx_unavailable`.

`POST /api/v1/transactions/pending-purchases/{id}/completion-preview`

Read-only preview for one owned open purchase (#109). `units_allotted` are the statement units. They are not derived from the payment. `nav_date` is required when the purchase stored none. Optional `statement_nav` is normalized and kept as evidence. The response binds `revision` to the portfolio, the payment, the cash row, the NAV date, the cached NAV (or the provisional NAV, attempt, and both confirmations while the cache is empty), the units, the normalized statement NAV, the difference class, and the fees. `market_value` is that NAV times the stated units. `difference` is signed. `direction` and `charge_amount` say whether charges can apply. `ready` is true only when the date is not after today and the class and fees match that gap. `writes` is false. Without units, `units_allotted` and `market_value` are null and `ready` is false. A completed purchase is **409** `already_completed`. Another user's id is **404**. This preview does not call a market provider. Provisional NAV remains the existing completion fields, not a control on the review form.

`POST /api/v1/transactions/pending-purchases/{id}/complete`

Confirms that preview. The body repeats the NAV date, statement units, optional statement NAV, class, and fees, plus `revision` and `client_request_id`. The stored payment and payment date are kept even if the body sends different ones. The first success is **201** and creates one buy. The existing `PENDING_MF_PURCHASE` row, when present, becomes `BUY_SETTLEMENT` with the same id, amount, and date. The same `client_request_id` with the same units, NAV date, class, fees, and statement NAV is **200** `replayed: true`. The same id with different reviewed details is **409** `completion_conflict`. A different request after completion is **409** `already_completed`. A revision that no longer matches is **409** `stale_revision` and writes nothing. A class or fee that does not match the gap is **400**. A NAV date after today is **400** `future_nav` and leaves the pending value in place. A cash-aware purchase whose cash row is missing is **409** `missing_payment`. Deleting the completed transaction is **400** and leaves the cash row.

`GET /api/v1/transactions/review`

Read-only queue of the signed-in user's mutual-fund transactions that still have at least one required reason (#106), plus paid-only pending purchases (#108). `count` is the number of records, not reasons. A completed row has a stable `transaction_id`, `portfolio_id`, `reasons` (`code`, `label`, `required: true`), and the existing transaction payload. A pending purchase has `transaction_id: null`, `pending_purchase_id`, `transaction: null`, and `pending_purchase`. Its reasons are `pending_units_missing` and `pending_nav_missing`. Reasons, in order, are an existing NAV review class (`nav_provisional`, `nav_legacy`, `nav_missing`, `nav_cached_discrepancy`), a statement NAV more than 0.01 INR from the cached NAV when one exists, otherwise from the recorded NAV (`statement_nav_conflict`), and an unresolved payment difference (`amount_unresolved`). Charges, tax, and rounding are not reasons. Stocks are omitted. Scope matches the transaction list: missing scope is all active portfolios, an unknown portfolio is `404`, both `portfolio_scope=all` and `portfolio_id` is `422`, and a non-integer `portfolio_id` is `400`. `display_currency` is ignored. The response does not write transactions, the NAV cache, or contribution coverage. An edit that clears a NAV discrepancy through `PUT /api/v1/transactions/{id}` leaves statement evidence and any other required reason on the same transaction.

`GET /api/v1/transactions/filter-options`

Distinct filter values for the current portfolio scope (same `portfolio_scope` / `portfolio_id` rules as the list endpoint). `portfolios` always lists active real portfolios so the dropdown can broaden the current scope; `symbols`, `types`, and the date bounds are scoped to the current selection.

```json
{
  "portfolios": [{ "id": 1, "name": "Default Portfolio" }],
  "symbols": ["AAPL", "120503"],
  "types": ["BUY", "SELL", "DIVIDEND", "STOCK_SPLIT"],
  "date_min": "2019-10-10",
  "date_max": "2026-05-29"
}
```

**Response (200 OK)**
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
      "portfolio_name": "Default Portfolio",
      "currency": "USD",
      "fees": 2.5,
      "split_from": null,
      "split_to": null
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "pages": 1
}
```

`POST /api/v1/transactions` (`201`) — assigns `portfolio_id` or Default Portfolio. Uppercases `asset_symbol`. Types: `BUY`, `SELL`, `DIVIDEND`, `STOCK_SPLIT`.

`PUT /api/v1/transactions/{id}` — full update; omit `portfolio_id` to keep existing portfolio.

`DELETE /api/v1/transactions/{id}` — hard delete (`204`).

**Cash-aware write errors (stock + MF when `portfolio.cash_aware_enabled`):**

| Condition | Status | Response |
|-----------|--------|----------|
| Insufficient same-currency cash for BUY (create/update) | **400** | `detail`, `required`, `available`, `shortfall`, `currency` |
| Settlement change would make future balance negative (edit/delete/type morph) | **409** | `detail`, `currency`, `earliest_negative_date`, `lowest_balance`, `affected_entries[]` |

Future-impact `detail`: `"This transaction change would make future cash balance negative."` Applies when deleting a `SELL` whose proceeds funded later activity, morphing `SELL` → `BUY`/`STOCK_SPLIT`, or other settlement sync that removes positive cash before a later negative balance.

**Legacy → cash-aware:** editing a transaction created while `cash_aware_enabled=false` after enable may attempt settlement creation on first `PUT`; fails with **400** shortfall if ledger funding is missing.

**Validation:** quantity > 0 for non-split types; `price_per_share` ≥ 0; `split_from`/`split_to` > 0 for splits; inactive/unknown portfolio `404`.

#### CSV import

`POST /api/v1/transactions/import-csv`

- **Content-Type:** `multipart/form-data`
- **Body:** `file` (CSV upload)
- **Query:** optional `portfolio_id` — assigns all rows to that active real portfolio; omitted → Default Portfolio
- **Response (200):** always HTTP 200; use `success` to distinguish outcome

**Success**
```json
{
  "success": true,
  "imported_count": 10,
  "errors": []
}
```

**Validation failure (all-or-nothing — zero rows inserted)**
```json
{
  "success": false,
  "imported_count": 0,
  "errors": [
    { "row": 3, "field": "Qty", "message": "Quantity must be positive" }
  ]
}
```

**CSV columns (stock):** `Action`, `Date`, `ASSET SYMBOL`, `Qty`, `Price/Share`, optional `FEES`.

| Rule | Detail |
|------|--------|
| Date format | `MM/DD/YY` (also `MM/DD/YYYY`) |
| Actions | `BUY`, `SELL`, `DIVIDEND`, `SWAP`, `STOCK_SPLIT` |
| SWAP | Two rows (same date + symbol, opposite-sign whole-number qty) → one `STOCK_SPLIT` with `split_from`/`split_to` |
| STOCK_SPLIT (direct) | `Qty` = `split_from`, `Price/Share` = `split_to` |
| FEES | Omitted/empty → `0` |
| Symbols | Uppercased on import |
| Portfolio | Unknown/inactive `portfolio_id` query param → request-level **404** (`{"detail": "..."}`), not CSV row errors |
| Encoding | UTF-8 required (`utf-8-sig`); invalid bytes → row-level `file` error in import response |
| File type | MIME type and file extension are **not** validated yet |
| Format detection | Stock vs mutual fund CSV is chosen from headers — see MF CSV below; **mixed stock + MF columns in one file → row 1 header error** |
| Cash-aware (Cash-5) | Without `create_cash_deposits=true` + `cash_preview_confirmed=true`, import with cash shortfalls → **409** + preview body; legacy `cash_aware_enabled=false` unchanged |
| Confirmed import | Backend **recomputes** preview from CSV; creates `CASH_DEPOSIT` rows then transactions atomically; same-currency only; no FX |

#### CSV cash preview (Cash-5)

`POST /api/v1/transactions/import-csv/preview-cash`

- Same multipart `file` and optional `portfolio_id` as import.
- **200:** simulation only (no writes). Parse errors → `success`-style `row_errors` in preview response (HTTP 200).

```json
{
  "cash_aware": true,
  "can_import_without_deposits": false,
  "shortfalls": [
    {
      "portfolio_id": 5,
      "portfolio_name": "Default Portfolio",
      "date": "2026-06-04",
      "currency": "EUR",
      "required": 1005.0,
      "available_before": 0.0,
      "shortfall": 1005.0,
      "reason": "BUY AAPL"
    }
  ],
  "proposed_deposits": [
    {
      "portfolio_id": 5,
      "portfolio_name": "Default Portfolio",
      "date": "2026-06-04",
      "currency": "EUR",
      "amount": 1005.0,
      "source_of_funds": "CSV import cash deposit",
      "note": "Auto-proposed before CSV import"
    }
  ],
  "row_errors": [],
  "summary": {
    "rows": 10,
    "cash_aware_rows": 10,
    "proposed_deposit_count": 1,
    "total_shortfall_by_currency": [{ "currency": "EUR", "amount": 1005.0 }]
  }
}
```

Simulation: rows in chronological order; existing ledger + simulated deposits/settlements; BUY uses transaction currency only; MF BUY uses `paid_value` / `investment_date`; SELL credits proceeds; `STOCK_SPLIT` and CSV `DIVIDEND` rows (no gross amount) have no cash effect.

**Import with confirmation:** `POST /api/v1/transactions/import-csv?create_cash_deposits=true&cash_preview_confirmed=true` — deposits from fresh preview, then import (all-or-nothing).

#### Native broker stock import (#88)

`POST /api/v1/transactions/broker-stock-import/preview`

- **Content-Type:** `multipart/form-data`
- **Body:** `file`, required `portfolio_id`, optional `listing_selections` JSON list of `{isin, asset_symbol}`, optional `migration_decisions` JSON list of `{delivery_source_row, receipt_source_row}`, optional `redemption_decisions` JSON list of `{retirement_source_row, principal_source_row}`
- **Response (200):** `posted` is false. `rows[]` include source identity, mapping state, outcome (`new`, `unchanged`, `ambiguous`, `rejected`, `excluded`), expected units and cash, and whether the row blocks apply. No trade, settlement, or listing mapping is written.

`POST /api/v1/transactions/broker-stock-import/apply`

- **Body:** `{proposal_id, portfolio_id, revision}`
- **200:** `created_transaction_ids`, `replayed`, `posted`. The same proposal and revision returns the original ids with `replayed: true`.
- **409:** `stale_proposal`, `stale_revision`, `binding_changed`, `blocked`, `cash_aware_required`, `cash_history`, `oversell`, `insufficient_cash`, or `identity_conflict`. Nothing from that attempt remains.
- **404:** the preview or portfolio is not owned by the caller.

Executed stock and ETF buys and sells post through the shared transaction and settlement boundary. Cash is quantity × price + fee + signed tax, once. The amount column must match the notional, the fee-included amount, or that net figure. Purchase tax is a linked `TAX` or `TAX_RELEASED` row and is not added to `fees`. Sale tax uses `actual_cash_received` and the existing withheld or released row. Cancelled buys and sells are stored as exclusions. Nontrade cash is described below. Corporate actions are described under #91. Bond rows are described under #92. Unknown actions block the file. Listing identity is an explicit symbol selection or one verified ISIN mapping for that currency and instrument type. Generic CSV import is unchanged.

`PUT` or `DELETE /transactions/{id}` on a trade posted by this import returns **409** `broker_import_locked`. The trade, its settlements, and the stored source identity stay as applied. The detail states that an audited correction uses the statement correction preview, not this import. Another user's request is **404**. Ordinary transactions and generic CSV imports remain editable and deletable.

#### Historical statement correction (#94)

`POST /api/v1/statement-corrections/preview`

- **Body:** `{portfolio_id, reason, rows}`. `portfolio_id` is one owned portfolio. All Portfolios is rejected. `reason` is required. Each row is one of:
  - `replace_estimated_funding` with `estimated_account` `broker` or `savings`, `estimated_id`, and `source_id`. Broker source is a posted `CASH_DEPOSIT` component. Savings source is a posted deposit observation linked to a broker row in the same portfolio.
  - `correct_investment` with `transaction_id` and `source_id` for a broker security component. The trade becomes that source's date, quantity, and price.
  - `post_retained_source` with `source_id` for a broker deposit component that has source identity and no ledger row yet.
- The client does not send amounts, dates, or quantities. A row that does, or that names a protected settlement, another portfolio, or a source that is not the required kind, is `rejected` with a reason and blocks apply. A source that already replaced an estimated deposit, including in an earlier applied correction, is rejected. One source cannot replace two estimates.
- **200:** `posted` is false. `rows[]` include `effect` (`addition`, `edit`, `supersession`, or `rejected`), `mechanism`, source identity, reason, before, after, `cash_effects`, and `quantity_effects`. `can_apply` is true only when every row is accepted and the combined broker cash, savings balance, and holdings stay non-negative. No financial row is written.

`POST /api/v1/statement-corrections/apply`

- **Body:** `{proposal_id, portfolio_id, revision}`
- **200:** `replayed`, `posted`, and the same row report. The first apply writes the correction. The same proposal returns `replayed: true` and `posted: false`.
- **409:** `stale_proposal`, `stale_revision`, `binding_changed`, `blocked`, `cash_history`, `savings_history`, `oversell`, `chronology_disagreement`, or `identity_conflict`. Nothing from that attempt remains.
- **404:** the preview or portfolio is not owned by the caller.

Estimated deposits are reversed on their own dates through the broker and savings reversal services. The source deposit stays. A retained deposit is inserted once and linked to its component. Every edited trade is saved, and then the settlement sync writes those trades together so an intermediate balance cannot reject a combined result. Apply then compares the stored cash, savings, and trades with the reviewed chronology and rolls back on disagreement. It also runs the owning non-negative cash check and the oversell check on the stored rows. Apply takes the contribution-review locks, bank accounts then the portfolio then the guards, and checks the combined result before writing. Generic CSV trades that are not named stay editable.

`GET /api/v1/statement-corrections/candidates?portfolio_id=` returns `estimates`, `posted_sources`, `retained_sources`, `investments`, and `investment_sources` for that owned portfolio. Each item has a label with the date, account, amount or units, reference, and id. A source already used to replace funding includes `reuse_proposal_id`. The response has no statement line and no normalized payload. Another portfolio is **404**. Missing `portfolio_id` is **400**.

`GET /api/v1/statement-corrections/{id}` returns the stored report plus applied `effects` with source identity, before, after, and `recorded_at`. Another user's id is **404**.

#### Native broker nontrade cash (#89)

The same preview and apply accept executed `deposit`, `withdrawal`, `dividend` or `distribution`, `interest`, `fee`, `fee_refund`, `tax`, `tax_refund`, `transfer_in`, `transfer_out`, and signed `transfer` rows. Cash-like instrument values are `cash`, `account`, `currency`, `money`, `balance`, `none`, or blank. A dividend, distribution, or interest row may also name `stock` or `etf`. Quantity and price must be blank or zero. The amount is the posted cash, with its native sign. Fee and tax on income are stored and are not posted a second time. A fee refund uses positive `FEE_REFUND` and is not a deposit or a tax release. A tax refund uses `TAX_RELEASED`. Unknown actions and invalid signs block the file.

Transfer rows are outcome `unmatched`. They post `TRANSFER_IN` or `TRANSFER_OUT` and are excluded from external flows and net contributions whether or not a counterpart is linked. Apply does not pair them by amount.

`GET /api/v1/transactions/broker-stock-import/transfer-components?portfolio_id=`

- **200:** `{rows: [{id, portfolio_id, account, date, provider_reference, component_role, amount, currency}]}`. Each row is a posted unmatched `TRANSFER_OUT` or `TRANSFER_IN` on an active account the caller owns. `portfolio_id` must be one of those accounts; the rows also include the caller's other accounts so an earlier apply can be selected. The amount is the signed ledger amount. The response has no proposal text, source line, or draft.
- **400:** `portfolio_id` is missing. All Portfolios cannot be listed.
- **404:** the account is not owned by the caller. No rows are returned.
- The read does not write a link, a ledger row, or cash.

`POST /api/v1/transactions/broker-stock-import/transfer-links`

- **Body:** `{outgoing_component_id, incoming_component_id}`
- **200:** `link_id`, `replayed`, `posted: false`, `created_ledger_entry_ids: []`. The same pair returns `replayed: true`.
- **409:** `transfer_role`, `transfer_mismatch`, or `already_linked`. Nothing is written.
- **404:** a component is not owned by the caller.

The two components must already be an imported transfer out and transfer in, same currency, opposite amounts. Linking does not create a ledger row or a Cash-8 transfer group. A different portfolio owned by the same user is allowed. Savings-side matching and contribution-coverage `TRANSFER_PAIR` evidence are not created here.

An apply that will post a new deposit or withdrawal acquires the contribution-review locks before the portfolio row lock, in the same order as `POST /cash/deposits`. A replay and an apply that does not post a new deposit or withdrawal do not take those locks.

#### Native broker corporate actions and security migration (#91)

The same preview and apply accept executed stock and ETF `split`, `receipt`, `cancellation`, `replacement`, `migration_delivery`, and `migration_receipt` rows. Each needs a provider reference. A listing is an explicit symbol or one verified ISIN mapping, except a cancellation, which posts nothing.

- `split`: quantity is `split_from` and price is `split_to`. Apply posts one `STOCK_SPLIT` and no cash, including when amount, fee, or tax is present. Those figures stay on the source component.
- `receipt`: quantity is positive and price, fee, and tax are zero. Apply posts a buy at price zero and no ledger row. The amount is not cash. A non-zero price, fee, or tax is rejected and the row tells the user to use `BUY`.
- `cancellation`: when the original security row is in the same file and is not yet posted, both rows are kept and neither is posted. A replacement with a different reference posts through the normal buy path, or as a zero-cost receipt when its price, fee, and tax are zero. If any component for that reference already points at a transaction, the file is blocked and nothing is written. This import does not delete or rewrite the posted row.
- `migration_delivery` quantity is negative. `migration_receipt` quantity is positive and the absolute quantities match. The receipt date is on or after the delivery date. Apply posts only after `migration_decisions` names that pair of source rows. Equal quantities are not paired by themselves. Both rows belong to the selected portfolio, which is the same-owner scope. The receipt's unit cost is the FIFO cost of the delivered shares. Realized gain is unchanged. The file price and amount are not cash. Another user's portfolio is **404**.

`SECURITY_DELIVERY` and `SECURITY_RECEIPT` post no cash. They are accepted only when this native apply posts a verified pair. `POST` and `PUT /api/v1/transactions`, including a mutual-fund body, and the generic stock or mutual-fund CSV import and its cash preview reject either type with **400** `security_migration_import_only` and write nothing. Ordinary CSV actions keep their existing success and row-error responses. A file that mixes a valid row with an invalid or ambiguous row, or that would oversell, returns **409** and leaves no new transaction or ledger row. Reapplying the same proposal returns the stored result. A cancellation in a later file of a source that was retained and not posted writes nothing. A cancellation of an already posted event, including one accompanied by a sell, is refused and does not create an offsetting sell.

#### Native broker bonds (#92)

The same preview and apply accept instrument type `bond`. The listing is an explicit symbol or one verified ISIN mapping whose asset type is `BOND`, whose currency matches the row, and whose `primary_asset_class` is `DEBT`. A company name, a stock or ETF listing, or a price is not identity. Preview writes no trade, coupon, settlement, listing mapping, or historical price.

- `buy` and `sell` use the stock trade cash rules: quantity, price, fee, and signed tax are counted once. The amount must match the notional, the fee-included figure, or the net figure.
- `coupon` posts `COUPON` for the amount column, which is the net credit. `tax` is signed withholding. Gross is amount plus that withholding and is returned as `coupon_gross`. Fee and tax are not posted again. Quantity and price must be blank or zero. A dividend or interest action on a bond is rejected.
- `retirement` or `redemption` carries the units. Its amount, fee, and tax are not cash. `principal` or `principal_payment` carries the positive cash and no units. Apply posts them only when `redemption_decisions` names that pair. They must share the ISIN, listing, currency, and date. The sale price is principal divided by units and must match exactly, and a reported retirement price must equal that price when it is present. One `SELL` retires the units and one `SELL_SETTLEMENT` posts the principal. No dividend, second cash row, or external contribution is created. An unpaired row blocks the file. Different dates block the file.

For a verified bond holding with no applicable cached bond close, remaining FIFO lots are valued at their fixed purchase prices, excluding fees, as an explicit estimate. Holdings and Asset Detail return `price_status: "estimated_purchase_price"`; holdings also report `estimated: true` and `valuation_basis: "bond_purchase_price"`. Summary warnings qualify dependent returns. Dated summary/value observations and Allocation History report `estimated: true`, `qualifier: "Estimated bond value at purchase price"` and `valuation_basis: "bond_purchase_price"`; Allocation History also qualifies its Debt bucket and lists `estimated_symbols`. Performance-panel observations and warnings retain the estimate qualification. Actual cached bond closes take precedence from their own dates under normal forward fill. Stocks, ambiguous identities and mixed-currency groups receive no purchase-price fallback. A stock close for the same symbol is not used. No price-cache row, cash posting or source transaction is created by the fallback. A symbol that already identifies a different security on the user's accounts blocks the file and leaves that holding unchanged. Reimport of the same source posts nothing. Another user's portfolio is **404**. A stale history or a different portfolio id is **409** and writes nothing.

#### Mutual fund CSV import (MF-11a)

Detected when headers include **Scheme Code** and **Folio Number** and do **not** also include stock marker columns (`ASSET SYMBOL`, `Qty`, or `Price/Share`).

**Required columns:** `Action`, `Scheme Code`, `Scheme Name`, `Folio Number`, `Investment Date`, `NAV Date`, `NAV`, `Units Allotted`, `Paid Value`, `Market Value`

**Optional columns:** `Fees` (empty/omitted → `paid_value - market_value` per MF transaction rules), `Currency` (default `INR`)

| Column | Maps to |
|--------|---------|
| `Action` | `BUY` or `SELL` only |
| `Scheme Code` | `asset_symbol` / AMFI `scheme_code` |
| `Scheme Name` | `MutualFundProfile.scheme_name` |
| `Folio Number` | folio (required) |
| `Investment Date` | `MutualFundTransactionDetail.investment_date` |
| `NAV Date` | `Transaction.date` |
| `NAV` | `price_per_share` |
| `Units Allotted` | `quantity` |
| `Paid Value` | `MutualFundTransactionDetail.paid_value` |
| `Market Value` | `MutualFundTransactionDetail.market_value` |

| Rule | Detail |
|------|--------|
| Date format | Same as stock CSV: `MM/DD/YY` or `MM/DD/YYYY` |
| Creation path | `create_mutual_fund_transaction()` — upserts Asset, Profile, Folio, detail row |
| NAV validation | Cached `HistoricalPrice` (`MUTUAL_FUND`) only — no external AMFI/MFAPI on import |
| All-or-nothing | Same as stock CSV |
| Portfolio query | Same as stock CSV |
| Mixed formats | Stock + MF columns in one file → **validation error** (not supported in MF-11a) |

#### Phase 5 closed assumptions (verified in tests)

| # | Assumption | Contract |
|---|------------|----------|
| 1 | Direct `STOCK_SPLIT` CSV | `Action=STOCK_SPLIT`; `Qty` → `split_from`; `Price/Share` → `split_to`. Both columns are **plain ratio numbers** (`parse_plain_decimal`), not currency-parsed. Currency symbols in `Price/Share` are rejected. |
| 2 | `SWAP` conversion | Exactly **two** rows per `(date, symbol)`; opposite-sign **whole-number** quantities; ratio derived via **GCD** → one `STOCK_SPLIT` with `split_from` / `split_to`. Incomplete or ambiguous pairs → row-level errors; import fails. |
| 3 | Split currency | Direct `STOCK_SPLIT` rows store `currency=EUR` for schema consistency only; not used as monetary valuation. `quantity` and `price_per_share` persist as `0`. |
| 4 | Portfolio query errors | Invalid or inactive `portfolio_id` on the import URL → **404** before CSV row processing; response is DRF `detail`, not `{success, errors}`. |
| 5 | File validation scope | UTF-8 decode + required columns/rows only; no MIME or extension check. |

#### Phase 4 behavioral contracts

| Topic | Contract |
|-------|----------|
| List scope | `portfolio_scope=all` **and** `portfolio_id` together → **422** |
| Portfolio lookup | Unknown or inactive `portfolio_id` on list/create/update → **404** |
| Transaction DELETE | **Hard delete** row; response **204 No Content** |
| Portfolio DELETE | **Soft deactivate** (`is_active=false`); response **200** with portfolio body; row retained |
| Transaction PUT | **Full body** required (all write fields for the transaction type). If `portfolio_id` is **omitted**, the existing portfolio assignment is **unchanged** |
| Stock splits | Canonical fields: `split_from`, `split_to` only. No `conversion_ratio` or `needs_review` in KPulla6 |
| Out of scope (Phase 4) | Daily high/low price validation, yfinance, background sync |

#### Holdings

`GET /api/v1/portfolio/holdings`

Query: `portfolio_scope=all`, `portfolio_id`, `display_currency` (`EUR` default; allowed: `EUR`, `USD`, `INR`, `GBP`, `CHF`).

Default: `portfolio_scope=all` when neither scope param is provided. Cannot combine `portfolio_scope=all` with `portfolio_id` (**422**). Unknown/inactive `portfolio_id` → **404**.

The additive `assets_overview` object reports scoped `equity`, `debt`, and `cash` totals in the requested display currency. A total is null when an included position cannot be valued. Active investment rows include `overview_class` and `display_current_value` for Assets filters and allocation. These fields preserve the source classification and the existing holding value and currency fields.

The additive `assets_reports` object is keyed by view (`all`, `equity`, `debt`, or an active investment type). Allocation returns named, display-currency slices with stable IDs, weights and holding keys. The mutual fund view includes both scheme and folio groupings. When some positions lack valuations, the allocation marks itself incomplete and shows available slices.

Each view's `funds` report includes AMC rows and expandable category rows. Weights use the visible funds' total market value before allocation slice selection. Weights are null when the denominator is zero or incomplete. A folio is counted once per fund house even when it holds multiple schemes. Unit totals appear only on scheme rows.

**Response (200 OK)**
```json
{
  "fx_status": "ok",
  "display_currency": "EUR",
  "holdings": [
    {
      "asset_symbol": "AAPL",
      "quantity": 10.0,
      "avg_cost_per_share": 140.0,
      "latest_price": 175.5,
      "current_value": 1755.0,
      "invested_amount": 1400.0,
      "realized_gain_loss": 200.0,
      "unrealized_gain_loss": 355.0,
      "currency": "EUR",
      "price_status": "ok",
      "holding_status": "ok",
      "warnings": [],
      "xirr": 0.125
    }
  ]
}
```

| Field | Notes |
|-------|--------|
| `holding_status` | `ok` \| `closed` (qty 0) \| `oversold` (a sale exceeded units then available). Mutual funds use NAV date then stored transaction id. Stocks use FIFO lot order. |
| `price_status` | `ok` \| `price_missing` (no `HistoricalPrice` row, or price→holding FX unavailable) |
| `fx_status` (response + per holding) | `ok` when `display_currency` matches holding currency; `fx_unavailable` when display conversion is requested but not implemented |
| `current_value` | `0` when price missing or qty 0 |
| Fully sold | Included with `holding_status=closed` (KPulla5 parity) |

Prices: latest `HistoricalPrice` row (`STOCK` type), case-insensitive symbol match. When the stored price currency differs from the asset's transaction currency, the close is converted using cached FX (same-date with up to 7-day backfill). No yfinance/sync on read.

#### Asset detail

`GET /api/v1/portfolio/assets/{asset_symbol}`

Same scope and `display_currency` rules as holdings. Symbol match is case-insensitive; response `asset_symbol` is uppercase. No transactions in scope → **404**.

**Response (200 OK)** — includes FIFO metrics, `transactions` ordered by date, `holding_status`, `price_status`, `fx_status`, `warnings`, optional `xirr`.

---

## Phase 8 — Market data sync (implemented)

### `POST /api/v1/prices/refresh` — **202 Accepted**

Optional JSON: `{ "symbols": ["AAPL", "MSFT"] }`. Omit `symbols` to sync all distinct transaction asset symbols. Requested symbols are normalized to uppercase and **intersected** with transaction symbols (arbitrary symbols not in the portfolio are ignored).

Response: `{ "message": "Price sync scheduled" }`.

**Sync mode:** runs **synchronously** in the request thread (no Celery/RQ). External APIs may be called during this manual refresh only.

### `POST /api/v1/portfolio/force-sync` — **202 Accepted**

Full market-data sync: stock prices + benchmark indices + FX rates + mutual fund NAVs.

Response (202): KPulla5-compatible `message` plus sync detail:

```json
{
  "message": "Sync started in background",
  "prices_success": true,
  "benchmarks_success": true,
  "fx_success": true,
  "fx_partial": false,
  "mutual_funds": {
    "synced": 2,
    "skipped": 0,
    "failed": 0,
    "success": true
  },
  "warnings": []
}
```

Execution is synchronous in the request thread (no Celery/RQ). Mutual fund NAV failures do not fail stock/benchmark/FX success flags.

### `POST /api/v1/nav/refresh` — **202 Accepted** (MF-9)

Manual incremental mutual fund NAV sync. Optional JSON: `{ "scheme_codes": ["120503", "120504"] }`. Omit `scheme_codes` to sync all active `MutualFundProfile` rows in DB.

Response:

```json
{
  "message": "Mutual fund NAV sync completed",
  "synced": 2,
  "skipped": 0,
  "failed": 0,
  "warnings": []
}
```

**Sync mode:** synchronous in the request thread. Calls MFAPI via `AmfiNavProvider` (live in MF-10). Read APIs never call the provider.

Per-scheme provider failure increments `failed` and adds a warning; other schemes continue.


`synced` counts schemes for which NAV rows were written. `skipped` includes
up-to-date schemes, valid empty/no-new-data responses, and schemes without a
transaction anchor. Empty data does not prove historical coverage is complete.
Timeouts, provider error statuses, malformed history payloads, and nonempty
responses containing no valid NAV rows count as failures, not no-new-data.
Refresh normally starts after the latest cached date, but extends the range back
to the earliest transaction `nav_date` lacking a positive exact-date cached NAV.
This covers newly imported older transactions and transaction-date gaps without
substituting another date's NAV. Unavailable provider dates remain missing.


### `GET /api/v1/benchmarks/indices`

Returns enabled rows from `benchmark_index_config` (seeded on `make seed`):

```json
{
  "indices": [
    { "symbol": "^GSPC", "name": "S&P 500" }
  ]
}
```

### Management commands

| Command | Purpose |
|---------|---------|
| `sync_prices` | Incremental stock `HistoricalPrice` sync (`--symbols` optional) |
| `sync_benchmarks` | Incremental benchmark index sync (`asset_type=INDEX`); anchor = earliest transaction date; backfill/incremental same rules as stocks |
| `sync_fx_rates` | Incremental FX pair sync (yfinance provider; logs when data missing) |
| `sync_market_data` | Combined sync (`--symbols`, `--skip-fx`, `--skip-mutual-funds`) |

Make targets: `make sync-prices`, `make sync-benchmarks`, `make sync-fx`, `make sync-market-data`.

### Phase 8 read-path contracts (for summary/performance)

1. `POST /api/v1/prices/refresh` — stock price sync only.
2. `POST /api/v1/portfolio/force-sync` — stocks + benchmarks + FX + mutual fund NAVs.
3. `POST /api/v1/nav/refresh` — mutual fund NAV sync only (MF-9).
4. Summary and value-history endpoints use cached `HistoricalPrice` and `FXRate` only.
5. No yfinance or external NAV provider calls during read APIs.
6. `historical_prices` unique key is `(asset_symbol, date)` only; `STOCK` and `INDEX` must not share the same symbol+date.

---

## Phase 9 — Portfolio summary (implemented)

### `GET /api/v1/portfolio/summary`

Query params:

| Param | Default | Notes |
|-------|---------|--------|
| `include_timeseries` | `true` | `false` → `timeseries: []`, skips series build |
| `portfolio_scope` | — | `all` when neither scope nor id given |
| `portfolio_id` | — | Single active portfolio |
| `display_currency` | settings / EUR | `EUR`, `USD`, `INR`, `GBP`, `CHF` |

Validation: `portfolio_scope=all` + `portfolio_id` → **422**; unknown/inactive `portfolio_id` → **404**; invalid `display_currency` → **400**.

**Data sources:** DB-cached prices and FX only (no sync on read).

**Metrics:** FIFO remaining cost basis (`total_invested`), latest cached prices for `current_value`, `realized_pl` / `unrealized_pl` / `total_pl`, optional portfolio `xirr` (full-scope). **`current_value` includes cash** (Cash-6A). **Performance `value` / `twror` / `cumulative_return`** use cash-inclusive daily values and cash-aware external flows when `cash_aware_enabled=true` (Cash-6C.2); legacy portfolios keep investment-only TWROR/cumulative return.


`market_data_last_sync_at` is an ISO timestamp or null for the recorded shared market-data sync, displayed as “Market data refreshed on …”. It is not the price observation date or a guarantee of complete NAV/FX coverage. Current sync commands store it on the first application-settings row; standalone NAV/FX refreshes do not necessarily update it.

`total_invested` is remaining FIFO stock/mutual-fund purchase cost, with fees and sold lots excluded, plus included fixed-deposit principal. Broker cash and opted-in bank cash principal are excluded. `unrealized_pl` is the current value of those remaining investments minus that cost, so neither cash balance creates investment profit. `total_pl` equals realized plus unrealized investment P/L. Cash remains included in `current_value`, allocation, and cash-aware returns. Consequently, cash-inclusive `current_value - total_invested` is not the unrealized P/L formula. Canonical reporting terms are in the root `GLOSSARY.md`.

`realized_pl` is gross FIFO sale gains plus net credited income, minus recorded trading costs, sale withholding, and other recorded tax, plus proven refunds, in display currency. Income is dividends, bond coupons, broker cash interest, savings cash interest on a bank included in the scope, and recognized fixed-deposit interest from an unreversed payment or a settlement. A linked dividend and its ledger cash are one credit. The FD bank movement is not added again. Reversed rows are omitted. Gross and withholding are returned only when the source supplied them; a posted net is not taxed a second time, and a missing tax figure stays null, including a blank imported tax cell. An explicit zero stays zero. Purchase and sale fees on the trade, a standalone negative `FEE`, sale `TAX_WITHHELD`, and standalone `TAX` reduce the total once. A fee or tax stored on a net income credit is not deducted again. A service-fee refund is a positive `FEE_REFUND` row. A tax refund is a `TAX_RELEASED` row with source role `TAX_REFUND`, or a `TAX_RELEASED` settlement linked to a buy or sell. A tax release is not a service-fee refund. A deposit, an unclassified adjustment, and a tax release with no proven role and no trade link are not refunds. Cash principal and redemption principal are not income. An income event with no cached FX rate on its own date is left out of `realized_pl`. A recorded charge with no rate on its own date uses the cached reporting-date rate when one exists, and is left out when neither date has a rate. Converted events of the same kind stay in the total and that line is partial (`detail_status` `fx_partial`). A line with no convertible event is null. No FX rate is inferred, and `warnings` says which of those applies. `realized_breakdown.lines` uses the labels Sale gains, Dividends, Bond coupons, Broker cash interest, Savings cash interest, Fixed-deposit income, Trading costs, Sale withholding, Taxes, and Refunds. All Portfolios adds that income and those charges once for the whole scope.

`total_invested` is not gross historical BUY payments: sold FIFO lots are removed
at cost, and stock/MF fees are excluded from FIFO basis under the existing rule.
Dashboard KPI tooltips clarify this distinction. Allocation buckets convert native
stock/MF holdings to the requested display currency with cached FX before summing;
unconvertible amounts are excluded with `allocation_buckets.fx_status=fx_unavailable`,
never relabelled as display-currency amounts. Fixed-deposit principal and opted-in bank cash are converted
directly to display currency with the same seven-calendar-day cached FX lookback
used elsewhere; investment subtotals are converted to display currency first, then
FD/bank display amounts are added once (never converted again). A missing same-day
FX row is not a failure when an eligible prior cached rate exists within seven days.
A zero investment/broker subtotal does not require FX: native-currency FD-only or
bank-cash-only reporting must not be marked `fx_unavailable` merely because an
unused portfolio-base→display pair has no cached rate. Headline `fx_status` reflects
current holdings conversion; historical timeseries gap days keep per-point status and
must not rewrite the headline status. When a required nonzero conversion fails, the
existing compatibility fallback is preserved (investment amounts keep the unconverted
value and mark unavailable; FD/bank omit the unconvertible component with warnings)
rather than inventing a new partial-value policy. Bank inclusion remains opt-in and
ledger-backed; single-portfolio scope keeps conservative association rules and All
Portfolios counts each eligible bank once.

**Portfolio `xirr` (Cash-6C.1):**

| Mode | External flows | Terminal value |
|------|----------------|----------------|
| `cash_aware_enabled=false` (legacy) | Stock/MF BUY/SELL (unchanged) | Holdings only (no cash in terminal) |
| `cash_aware_enabled=true` | `CASH_DEPOSIT`, `CASH_WITHDRAWAL`, unlinked `ADJUSTMENT`; settlements/transfers excluded | Holdings + cash in calculation currency |

Sign convention: deposits **negative**, withdrawals and terminal **positive** (investor perspective). Missing FX for a required cash-flow conversion → `xirr: null` and a warning (same pattern as cash in `current_value`).

**All Portfolios aggregation (`portfolio_scope=all`):** Headline monetary fields are summed per portfolio in `display_currency`. If any active portfolio cannot convert Current Value into the display currency, All Portfolios `current_value` and `total_pl` are `null` with `fx_status=fx_unavailable` and a warning, rather than a mixed-currency sum. If remaining-cost display conversion is unavailable, `total_invested` and `unrealized_pl` are `null` even when Current Value is zero. If sale-gain display conversion is unavailable, `realized_pl` and `total_pl` are `null`; a zero realized amount that needed no conversion stays `0`. Missing credited-income FX still follows the existing partial income contract and does not by itself null Current Value. Single-portfolio Summary keeps its existing missing-FX presentation. Known Net Contributions is unchanged. **`xirr`:** per-portfolio rules above; external flows converted to `display_currency` and **merged by date** (not summed); terminal = combined holdings + cash in `display_currency`. **Mixed mode:** cash-aware portfolios use ledger deposits/withdrawals; legacy portfolios use transaction BUY/SELL flows in the same merged series. `warnings` may include XIRR FX unavailability. When `include_timeseries=true`, daily series points are summed by date from child portfolio series in `display_currency`.

**Response (200 OK)** — see KPulla5 shape: `total_invested`, `current_value`, `realized_pl`, `unrealized_pl`, `total_pl`, `xirr`, `base_currency`, `display_currency`, `fx_status`, `timeseries[]`; **`realized_breakdown`** (#98: `currency`, `fx_status`, `warnings`, and `lines[]` of `key`, `label`, `net`, `gross`, `withholding`, `detail_status`); optional `warnings` (e.g. oversell, cash FX partial); optional **`cash_summary`** (Cash-6A); **`cash_accounts`** (#86, same row shape as cash overview `accounts`, for the selected scope, without `include_unassigned`); optional `allocation_buckets.cash_allocation` for backend-calculated Cash Allocation % status.

```json
"cash_summary": {
  "display_currency": "EUR",
  "total_display_value": 1200.0,
  "balances": [
    {
      "portfolio_id": 1,
      "portfolio_name": "Scalablefolio",
      "currency": "EUR",
      "native_balance": 1200.0,
      "display_value": 1200.0
    }
  ]
}
```

Cash balances are included in `current_value` regardless of `cash_aware_enabled` when ledger rows exist. Missing FX for a cash currency excludes that balance from the converted total and adds: `FX unavailable for one or more cash balances; portfolio value may be partial.`

`allocation_buckets.cash_allocation` reports cash value, cash-inclusive total, and percentage when valuation is complete; otherwise it returns `status: "unavailable"` with a reason (`nonpositive_total`, `fx_unavailable`, or `incomplete_valuation`) so clients do not fabricate cash percentages from partial data. The dashboard does not render that percentage as a headline. Allocation Preview uses each bucket's `value`, and `percentage` or `native_value` when a bucket includes them. An unavailable cash-allocation status stays in Portfolio Health.

---

### `GET /api/v1/portfolio/allocation-history`

When a held security or fund lacks cached historical prices and has no eligible bond purchase-price fallback, `warnings` names its symbol (and stored display name when present), first and last affected sampled dates, and observation count. The corresponding observations retain `status: "unavailable"` and null allocations; the read neither fetches external prices nor invents cache rows. Verified bonds with a known purchase cost instead use the explicitly estimated fallback described above.


Query params mirror portfolio scope controls:

| Param | Default | Notes |
|-------|---------|-------|
| `range` | `ALL` | `7D`, `30D`, `YTD`, `1Y`, `3Y`, `5Y`, `ALL` (inception→today; independent of Performance Center’s 1Y default) |
| `portfolio_scope` | `all` | Used when `portfolio_id` is absent |
| `portfolio_id` | — | Single active portfolio |
| `display_currency` | settings / EUR | `EUR`, `USD`, `INR`, `GBP`, `CHF` |

Response fields:
- `currency`, `range`
- `as_of`: the last sampled point's date, including when that point is `unavailable`; `null` when `points` is empty. The dashboard current table uses this date and does not substitute an earlier `ok` point.
- `points[]` with per-date `equity`, `debt`, `cash`, `other` values and percentages when available. A point may also include `pending` and a `qualifier` or `estimated` flag; the dashboard shows those fields when present and does not calculate them.
- explicit unavailable observations (`status: "unavailable"`) when total valuation is missing or nonpositive
- optional `warnings[]` for restatement or data-quality caveats

Sampling policy:
- short ranges (`7D`, `30D`) emit daily observations
- longer ranges emit month-end points plus today

Read path uses cached DB data only (no external provider calls).

---

### `GET /api/v1/portfolio/net-contributions`

Scope/currency query params follow summary conventions (`portfolio_scope` or `portfolio_id`, `display_currency`).

Response fields:
- `gross_contributions`
- `gross_withdrawals`
- `net_contributions` (known net)
- `opening_capital` (separate from known net when detected)
- `coverage_status` (`known_from_inception`, `partial_known`, `needs_review`)
- optional `warnings[]`

Bank movements count only when the account is includable in the selected portfolio-value boundary (`include_in_portfolio_value` plus scope association). `movement.portfolio_id` alone does not prove inclusion. Excluded-account activity is omitted from known totals and surfaced via warnings for boundary-crossing review. Individual-scope `TRANSFER_IN`/`TRANSFER_OUT` count as external funding across the selected boundary; paired transfers cancel at All Portfolios.

Audited reversals are applied for effective funding: reversal rows and originals that have been reversed are omitted from known gross/net totals (ledger history is unchanged). The same effective-funding view drives excess-withdrawal review warnings on bank and broker withdrawal surfaces.

When required historical FX conversion is missing, converted totals return `null` with warnings rather than silently omitting movements.

---

### Reconciliation review endpoints

`GET /api/v1/portfolio/reconciliation-report` returns a read-only report envelope:
- `revision` (source/evidence revision fingerprint)
- `status` (`needs_review` or `reconciled_since_date`)
- `coverage_since`
- `net_contributions` snapshot
- `warnings[]`

`POST /api/v1/portfolio/reconciliation/checkpoints` and
`POST /api/v1/portfolio/reconciliation/evidence` store review metadata only. They do not post, edit, or reverse financial ledger entries.

`POST /api/v1/portfolio/reconciliation/checkpoints/{id}/supersede` creates an audited replacement for an **active** checkpoint. The original row is retained with supersession metadata (`superseded_at`, `superseded_by`, actor, and `correction_reason` on the successor). Replacement identity (scope, account kind, bank account, currency, coverage dates) must match the superseded checkpoint. Competing successors and already-superseded targets return **409**. Creating a second active checkpoint for the same account/currency/coverage slot is rejected; owners must use supersession instead.

Reconciliation report payloads expose:
- `checkpoints`: the complete **active** set used for blockers (not a latest-20 window)
- `checkpoint_history`: superseded audit rows
- `evidence`, `evidence_candidates`, `unresolved_adjustments`, `blockers`, revision-bound `status`
- `unresolved_adjustments[]` lists unclassified broker/bank ADJUSTMENT rows (`identity`, amount, currency, note) that require reviewed `EXCLUDED_FUNDING` (or other supported) classification; generic provenance notes do not clear this blocker
- `EXCLUDED_FUNDING` with `bank_account:<id>` must reference an owned, excluded account that still has portfolio-linked activity in scope; nonexistent/foreign/unrelated identities are rejected (422) and do not clear other accounts’ `excluded_account_funding` blockers
- On accept, excluded-account evidence stores `counterpart_identity=funding_fp:<fingerprint>` of the reviewed movement set; new/changed portfolio-linked activity on that account reopens the blocker (prior evidence rows remain for audit)
- Complete coverage inventories required broker and included-bank components per scope; blockers `missing_component_checkpoint` / `missing_component_opening_evidence` list incomplete components. An eligible bank's entire effective ledger participates even when movements have no portfolio tag. Its native checkpoint reconciles all dated postings, including reversal debits/credits, across the stated coverage interval. Aggregate `coverage_since` is the minimum opening date only when every required component is covered
- Confirmation acquires shared `ContributionReviewGuard` locks (BankAccount → Portfolio → Guard) with source writers, portfolio membership changes and bank-account creation/deactivation. First-use aggregate guard creation is serialized on the owner row before insertion. After locking, confirmation rechecks active portfolio membership as well as the reviewed revision; stale membership or revisions return **409**
- revision fingerprint hashes all relevant ledger, bank-movement, transfer, inclusion and evidence rows (not only latest timestamps), so deletions of older source rows invalidate previously reviewed coverage; confirmation re-checks the revision atomically before write

`POST /api/v1/portfolio/reconciliation/confirm` requires a `reviewed_revision` from the latest report payload. If source/evidence data changed meanwhile, API returns **409** (`Stale review revision; refresh report before confirming.`). Supersession invalidates prior confirmations for the same scope.

The report also includes `account_findings[]`, one object per included broker portfolio/currency and included bank account/currency. Each object carries `opening_status`, `closing_status` (`independent`, `source_derived`, `unexplained`, `missing`, or `missing_checkpoint`), `unexplained_difference`, `required_evidence[]`, and `unmatched_transfers[]`. Differences are not netted across accounts. A checkpoint `evidence_reference` that starts with `source_sum:`, `derived_closing:`, `movement_sum:`, `broker_component:`, or `savings_observation:` sets `closing_evidence` to `source_derived` and the blocker `source_derived_closing`. That reference does not satisfy independent closing evidence.

An All Portfolios `BROKER` checkpoint requires `portfolio_id` for an owned active portfolio in that scope. The checkpoint sums only that portfolio. Omitting it, or naming a portfolio outside the scope, is **422**. A one-portfolio request still binds the checkpoint to the portfolio in the query and does not require `portfolio_id` in the body. A stored All Portfolios broker row with no `portfolio_id` remains in `checkpoints` with `aggregate_scope_checkpoint: true`. That row is auditable and does not satisfy `account_findings` or `missing_component_checkpoint` for any broker portfolio. Supersession rejects a different `portfolio_id`. The revision hashes `portfolio_id`, and a named All Portfolios broker checkpoint is also part of that portfolio's revision, so correcting it makes both reviews stale. Bank checkpoints stay bound by `bank_account_id`.

`TRANSFER_PAIR` evidence may cite `broker_transfer_link:<id>`, `savings_broker_link:<id>`, or `broker_savings_transfer:<id>` for a link the caller already owns inside the scope. The counterpart is that same link, or one leg that already belongs to it. Citing `broker_component:<id>` or `savings_observation:<id>` as the pair is **422**. These evidence writes do not post, edit, or reverse ledger rows. The revision fingerprint includes those imported components, links, savings observations, and statement-correction effects, so a later link, inclusion change, or correction makes the prior `reviewed_revision` stale.

---

### Cash withdrawal review warnings

`CashLedgerEntrySerializer` now emits optional `review_warning` on broker withdrawal rows and bank `MANUAL_WITHDRAWAL` rows when known cumulative withdrawals exceed known contributions for the same portfolio/currency/date. Reconciliation report payloads include active `checkpoint`/`checkpoints` plus `checkpoint_history`, evidence candidates/blockers, and revision-bound coverage status. Confirmations validate status-specific blockers against the active checkpoint set only.

Response shape:
- `code: "withdrawals_exceed_recorded_contributions"`
- `severity: "warning"`
- `message`
- `known_net_contributions` (signed amount)

This warning does not bypass existing insufficient-cash validation.

---

## Phase 10 — Portfolio performance (implemented)

### `GET /api/v1/portfolio/performance`

Query params:

| Param | Default | Notes |
|-------|---------|--------|
| `metric` | `value` | `value`, `cumulative_return`, `twror` |
| `range` | `1Y` | `7D`, `30D`, `YTD`, `1Y`, `3Y`, `5Y`, `ALL` |
| `benchmark` | — | Single index symbol (e.g. `^GSPC`); comparison for return metrics only |
| `benchmarks` | — | Legacy comma-separated list; **first symbol only** |
| `portfolio_scope` | `all` | When neither scope nor `portfolio_id` is sent |
| `portfolio_id` | — | Single active portfolio |
| `display_currency` | settings / EUR | `EUR`, `USD`, `INR`, `GBP`, `CHF` |

Validation: invalid `metric` / `range` / `display_currency` → **400**; `portfolio_scope=all` + `portfolio_id` → **422**; unknown/inactive portfolio → **404**; unknown/disabled `benchmark` with return metric → **422**.

**Data sources:** Reuses Phase 9 value timeseries (`portfolios/summary_service.build_portfolio_value_timeseries`). Cached `HistoricalPrice` (stocks + `asset_type=INDEX` for benchmarks) and `FXRate` only — **no external calls on read**.

**Metrics:**
- `value` — daily portfolio value in `display_currency` (investment + cash, Cash-6B).
- `twror` / `cumulative_return` — cash-inclusive daily values and cash-aware external flows when `cash_aware_enabled=true` (Cash-6C.2); legacy mode unchanged. Return PV may include cumulative portfolio-attributed FD **net** payout interest when the receiving bank is excluded from scope value (**FD-PERF-2**). Optional `warnings` (e.g. missing FX on external flows) may wrap `points` in `{"points", "warnings"}` like `metric=value`.
- `cumulative_return` — `((value + withdrawals - contributions) / contributions - 1) * 100`; `null` when contributions ≤ 0 or flows/FX unknown.
- `twror` — chain-linked period returns from Phase 6 `compute_twror_series`; `null` on first day or zero prior value. For `range != ALL`, TWROR is recomputed on the sliced window only (not rebased from full history).

**Benchmark:** Supported for `cumulative_return` and `twror` only. Returns `{ "metric", "series": [{ "name", "type", "data": [{ "date", "value" }] }], "warnings" }` with portfolio rebased to 0% at common anchor. `metric=value` ignores `benchmark` / `benchmarks` (list response). Missing benchmark prices → portfolio-only series + warning (not a hard failure).

**Range:** Never starts before first transaction date; clamped to inception when the requested window is earlier.

**Response (no benchmark):** JSON array of `{ "date", "value", "metric", "currency", "label": null }`.

### `GET /api/v1/portfolio/dashboard-valuation-pair`

Opt-in paired read for the signed-in saved Dashboard default. Disabled unless `KPULLA6_SAVED_DASHBOARD_PAIR` is on **and** the process is using disposable in-memory SQLite, or a proven loopback tmpfs PostgreSQL harness. Flag-off or non-synthetic runtimes return **404** `{ "detail": "Not found" }` and ignore any stored rows.

Query params: `display_currency`, `portfolio_scope=all` or `portfolio_id`, `metric=value`, `range=1Y`. No benchmark.

The handler resolves the saved default, display currency, active membership, valuation date, and 1Y window once, binds the request to that identity, and still rechecks the identity before returning. It returns a stored pair only when that identity, payload format, both named results, and the covered/uncovered source fingerprints still match. Nominal `range_start` and `range_end` come from the same independent Value History range helper, including inception clamping. Actual series coverage can start later than `range_start` when the first valued point is after that window. The response is `Cache-Control: private, no-store`. `freshness` is `current` when the covered generation, covered fingerprint, uncovered digest, identity, membership, settings, and valuation date match the publication and trusted revision. `updating` is used while a covered commit is waiting for refresh and the current covered fingerprint still matches the authorized revision. `update_failed` is used after bounded refresh retries are exhausted under that same fingerprint check. `saved_not_established_current` remains a distinct older/saved label and is not current. An untracked change after queued work returns unavailable. Shared market-table changes and valuation-date rollover also return unavailable. This GET does not write, build, enqueue, bootstrap, or create settings or Portfolio rows. `serving_enabled=false` refuses the saved read.

An eligible pair may also include optional additive `metric_sheet`, `allocation_history`, `net_contributions`, `reconciliation`, and `transaction_review` groups. The Metric Sheet group is the default 1Y portfolio sheet with no benchmark. The Allocation History group is the default ALL series. Known Net Contributions, contribution coverage reconciliation, and transaction review stay separate payloads. Each group is served only when its stored payload, identity, freshness, and independent coverage digest still match the exact supported selection. Metric Sheet coverage hashes the pair uncovered digest and `BenchmarkIndexConfig`. Allocation History coverage hashes the pair uncovered digest and asset display names. Known Net Contributions coverage hashes the uncovered digest plus savings-funding decisions and contribution evidence. Reconciliation coverage hashes the uncovered digest plus checkpoints, confirmations, evidence, and savings-funding decisions. Transaction-review coverage hashes the uncovered digest plus mutual-fund details and stock identities. Coverage is captured before and after each group calculator; a mismatch, a later group-only coverage change, an unsupported range, or an unknown digest uses `{ "status": "unavailable" }` for that group only. Publication drops only the obsolete group and still stores the valuation pair and any other matching group. Each optional group build and coverage check runs in its own savepoint so a database error cannot roll back the pair. Pair publication still succeeds if a group build fails. Benchmark Metric Sheet requests and non-ALL Allocation History stay on the independent endpoints.

Unavailable, ineligible, mismatched, uncovered, or incomplete publications return **200** `{ "status": "unavailable" }` with no owner, membership, or stored payload. Other Dashboard reads stay on their existing independent endpoints.

### `GET /api/v1/portfolio/dashboard-linked-range`

Opt-in saved Value History and linked Metric Sheet for the signed-in saved Dashboard default. Same runtime guard and **404** behavior as the pair. Query params: `display_currency`, `portfolio_scope=all` or `portfolio_id`, `metric=value`, `range` in `7D`, `30D`, `YTD`, `1Y`, `3Y`, `5Y`, or `ALL`. No benchmark.

`1Y` reuses the current pair publication. The other ranges read `dashboard_linked_range_results` bound to that publication version. The handler returns the stored daily performance payload and, when Metric Sheet coverage still matches, the linked no-benchmark Metric Sheet. Payloads match the independent calculators, including warnings, observation dates, gaps, and the eligible latest point. This GET does not write, build, or enqueue. A miss, unsupported range, benchmark, identity change, or coverage mismatch returns **200** `{ "status": "unavailable" }`. `Cache-Control: private, no-store`.

Linked rows are published only after the default pair version is committed, and only when the current covered fingerprint, revision generation, uncovered digest, owner, membership, and identity still match that parent publication. A stale linked publish does not delete good same-version rows. At most six non-default ranges are stored per retained version. Detail: [saved Dashboard linked ranges](performance/saved-dashboard-linked-ranges.md).

### `POST /api/v1/portfolio/dashboard-valuation-pair/check`

Authenticated version-aware check for the same saved identity. Body may include `held_version` plus the pair query fields. A non-default `linked_range` may also be sent. The handler returns the current eligible pair, including independently checked optional groups when they still match, or `{ "status": "unavailable" }`. When `linked_range` is a supported non-default range, the same response may include `linked_range` with that saved payload or `{ "status": "unavailable" }`. A linked miss does not hide the pair. It never builds, writes, or enqueues. `Cache-Control: private, no-store`. Eligible responses include `next_check_ms` (`1000` when saved, `400` while updating). Dashboard uses that advice only inside one finite visible observation window and ignores a lower pair version, including older group payloads and an older linked-range payload on that check. A later miss clears only a held default group and leaves an independent in-flight Metric Sheet or a selected non-ALL Allocation History result alone. A linked-range miss on the check does not hide the pair and does not suppress a current independent non-default Value History or Metric Sheet path. There is no per-panel poll.

When the body also sends `accept_patch=true`, `held_payload_format`, and `held_range` for the active selection, the same check may return `delivery` `patch`, `unchanged`, or `full`. A patch is allowed only when `held_version` is the current or immediately previous retained publication and that publication’s stored owner, scope, portfolio, membership, and display currency still match the authorized lookup, together with valuation date, range bounds, and payload format. Equal date bounds are not enough after a rebind. A legacy publication or linked-range row without that provenance returns the full payload. After a compatible lookup the handler re-reads the pair set and returns the full payload if the current version moved. The patch kind is `daily-dated`: ordered `dates` plus `replace`, `remove`, and `unavailable` operations. Replaying that patch onto the retained base equals the current daily calculator payload. Summary stays a full payload and is applied with the Value History result. A linked Metric Sheet remains a full backend payload. If the base is missing, the version or shape does not match, the changed bounds cannot be proved, the retained range is absent, or the patch is not smaller than the full series, `delivery` is `full` and the existing full authorized payload is returned. A check that omits `accept_patch` keeps the previous full response. Detail: [saved Dashboard changed-date delivery](performance/saved-dashboard-changed-dates.md).

### `POST /api/v1/portfolio/dashboard-valuation-pair/retry`

Authenticated explicit retry. If the owner's refresh row is `failed`, the handler requeues that one bounded job and returns `{ "status": "queued" }`. Otherwise it returns `{ "status": "unavailable" }`. This is not a read-path side effect.

Covered refresh is limited to public `POST /api/v1/transactions` through `transactions.services.create_transaction`. Other writers stay uncovered and force independent fallback. Publication, `refresh_saved_dashboard_pair`, `bootstrap_saved_dashboard`, and `rollback_saved_dashboard_reads` are separate synthetic commands, not GET side effects. Bootstrap is derive-only, resumable, and bounded, and it locks the singleton cursor before reading owners. Rollback disables saved reads without editing source ledgers; later publication and refresh keep that disable. Optional saved groups include the publication `version`. Absent covered provenance cannot be labeled current. See [saved Dashboard pair synthetic QA](how-to/saved-dashboard-pair-synthetic-qa.md).

---

## Analytics performance metrics (Metric Sheet)

Read paths use **cached DB data only** (same as summary/performance). Metrics are computed **on query**; MVP does not store derived analytics rows. Return values are **fractions** (e.g. `0.10` = 10%); UI may multiply by 100.

**Currency field:** `currency` is the valuation/display currency context for the portfolio scope (same as summary/performance). Return and risk ratios are dimensionless fractions — they are **not** currency amounts and are not converted like monetary fields.

**Return metrics (`metrics.return`):**
- `cumulative_return` — terminal money-weighted return for the selected `range`, same formula as `GET /portfolio/performance?metric=cumulative_return` (fraction; UI × 100).
- `cagr` — compound annual growth rate from that terminal cumulative return and calendar span (`range.start` → `range.end`); not TWROR.
- `twror` — terminal chain-linked TWROR for the range (matches `GET /portfolio/performance?metric=twror`).
- `xirr` — full-scope money-weighted IRR from `portfolios/xirr_service` (same as summary; `xirr_scope: "full_scope"`).

Risk/drawdown/period stats still use TWROR-style daily returns from values and external flows.

**All Portfolios value series:** `GET /portfolio/performance` with `portfolio_scope=all` and `metric=value` builds per-portfolio daily value series (each in its own portfolio base), converts each to `display_currency`, adds scope cash converted per day, then aggregates — matching `GET /portfolio/summary` all-scope aggregation. The last valid `metric=value` point should equal `current_value` when display currency is set.
FD and opted-in bank-cash history conversion preloads cached FX from seven calendar days before the first emitted date through the series end, so a bounded range opening can use an eligible prior rate without reading future observations.

When cash FX is partial, `metric=value` may return `{"points": [...], "warnings": ["FX unavailable for one or more cash balances; value history may be partial."]}` instead of a bare array.

**All Portfolios return metrics:** For `portfolio_scope=all`, `metric=cumulative_return` and `metric=twror` use the same aggregated display-currency value series. External cash flows are built per portfolio in portfolio base, converted to `display_currency` on each flow date (7-day FX fill), then aggregated by date. **All-scope TWROR** is computed from this aggregated display-currency value and external cash-flow series. Single-portfolio scopes still use portfolio-base value/flow series.

**Cash-only + display currency:** When there are no investments, returns are ~0 only if native cash currencies match `display_currency` (or FX to display is flat). Multi-currency cash with `display_currency` different from a cash currency shows non-zero TWROR/cumulative return/XIRR from cached FX movement on the cash leg — expected; see `docs/cash-ledger.md` § Cash-aware TWROR.

**Range vs XIRR:** Most metrics are computed over the selected `range` window (daily returns sliced from `range.start`). **XIRR** is an exception: it is always **full-scope** (inception through today), matching `GET /portfolio/summary`. The response includes `metrics.return.xirr_scope: "full_scope"` so clients can distinguish range-based stats from money-weighted IRR.

**Stock splits:** Daily value series uses split-adjusted FIFO quantities (`build_split_adjusted_lot_snapshots`). Cached stock `HistoricalPrice` rows must be split-adjusted (yfinance **Adj Close** from `make sync-prices`). Raw nominal pre-split prices are **unsupported** for Metric Sheet analytics; responses include a `warnings` entry when split-date valuation drops match the split factor (likely raw prices).

### Implemented: `GET /api/v1/analytics/performance-metrics` (Phase 5)

Portfolio-level Quantitative Statistics. Wired in `analytics/services.py`, `analytics/views.py`.

### Common query parameters (all analytics endpoints)

| Param | Default | Notes |
|-------|---------|--------|
| `range` | `1Y` | Same codes as performance: `7D`, `30D`, `YTD`, `1Y`, `3Y`, `5Y`, `ALL` |
| `display_currency` | settings / EUR | `EUR`, `USD`, `INR`, `GBP`, `CHF` |
| `benchmark` | — | Optional index symbol for beta, alpha, correlation |
| `portfolio_scope` | `all` | Portfolio-level endpoints only |
| `portfolio_id` | — | Single active portfolio |

Validation mirrors performance/summary (400/404/422). Response includes `warnings: string[]` for data-quality issues, including: missing cached stock prices (`Cached prices are missing for one or more dates…`), missing MF NAVs (`No cached NAV is available…`; suggests NAV sync), stale MF NAVs (`Latest cached NAV is older than 5 days…`; warns only when latest cached NAV is more than 5 calendar days older than the valuation end date — weekend/holiday gaps without forward-fill from a recent NAV do not trigger this), provisional MF NAVs used in the range (`Some portfolio values in this range use unverified provisional mutual fund NAVs…`, #52), FX gaps, benchmark coverage, split-adjusted price inconsistency, or insufficient history. Generic fallback when values are wholly unavailable remains.

### `GET /api/v1/analytics/performance-metrics` (implemented)

Portfolio-level performance metric sheet (Quantitative Statistics summary).

**Rough response (200 OK):**
```json
{
  "subject": { "type": "portfolio", "portfolio_scope": "all", "display_currency": "EUR" },
  "range": "1Y",
  "benchmark": "^GSPC",
  "as_of": "2026-05-30",
  "warnings": [],
  "summary": {
    "total_return_pct": 12.5,
    "cagr_pct": 11.2,
    "xirr": 0.105,
    "volatility_pct": 14.0,
    "sharpe": 0.85,
    "sortino": 1.1,
    "max_drawdown_pct": -8.2,
    "calmar": 1.36,
    "beta": 0.92,
    "alpha_pct": 1.5,
    "correlation": 0.88
  },
  "period_returns": {
    "monthly": [{ "period": "2026-04", "return_pct": 2.1 }],
    "yearly": [{ "period": "2025", "return_pct": 15.3 }]
  },
  "drawdowns": {
    "max": { "pct": -8.2, "start": "2026-02-01", "trough": "2026-02-15", "end": "2026-03-01" },
    "series": [{ "date": "2026-01-01", "drawdown_pct": 0 }]
  },
  "win_loss": { "win_rate_pct": 55.0, "best_day_pct": 3.2, "worst_day_pct": -2.8 }
}
```

Fields may be `null` when data quality or history is insufficient. `xirr` is money-weighted (separate from TWROR-derived risk metrics). `xirr_scope` is always `"full_scope"` (not sliced by `range`); other return/risk/drawdown metrics use the selected range window.

**Phase 9A — additional blocks (portfolio + asset):** Top-level siblings of `metrics` (existing `metrics.return` / `risk` / `drawdown` / `periods` unchanged):

```json
{
  "periodic_returns": {
    "monthly": [{ "period": "2026-01", "return": 0.021 }],
    "yearly": [{ "period": "2025", "return": 0.143 }]
  },
  "drawdown_series": [
    { "date": "2026-01-02", "drawdown": 0.0 },
    { "date": "2026-01-03", "drawdown": -0.012 }
  ],
  "drawdown_periods": {
    "worst": [
      {
        "rank": 1,
        "start_date": "2025-01-10",
        "trough_date": "2025-02-05",
        "recovery_date": "2025-03-20",
        "drawdown": -0.182,
        "days_to_trough": 26,
        "days_to_recovery": 69,
        "recovered": true
      }
    ]
  }
}
```

* `periodic_returns.monthly`: compounded fractional returns from daily series in the selected range (`resample_monthly_returns`); days with `null` daily return are skipped.
* `periodic_returns.yearly`: **Calendar-Year Return** — cash-flow-adjusted daily returns (TWROR-style `period_return` from values and external flows) compounded within each calendar year (`resample_yearly_returns`). **Not** simple start-vs-end portfolio value change. Frontend label: **Calendar-Year Return**; helper copy: *Cash-flow adjusted return using daily TWROR.*
* `drawdown_series` (Phase 13B): running drawdown fractions from the same daily return series (`drawdown_series` in `finance/drawdowns.py`); `drawdown` is 0 or negative (fraction, not percent). One point per date with a computed drawdown; empty array when history is insufficient.
* `performance_panels` (portfolio Metric Sheet only): `currency`, `return_unit: "fraction"`, `value_unit: "currency"`, and `points[]` with `date`, `daily_return`, `cumulative_return`, `drawdown`, and `portfolio_value`. Every sampled date is present. A missing return or valuation is `null` on that date. `portfolio_value` is the cached valuation series, not the wealth index and not a starting value multiplied by cumulative return. Daily returns are the existing cash-flow-adjusted series, so deposits, withdrawals, and internal transfers are not a second performance amount. The asset Metric Sheet does not include this block.
* `drawdown_periods.worst`: up to 10 episodes ranked by severity (`worst_drawdown_periods` in `finance/drawdowns.py`); `rank` 1 = deepest drawdown; `drawdown` is a fraction (not percent). Empty arrays when history is insufficient; no extra warnings beyond existing Metric Sheet warnings.

### Implemented: `GET /api/v1/analytics/assets/{asset_symbol}/performance-metrics` (Phase 6)

Single-asset Metric Sheet (stock symbol or MF scheme code). Wired in `analytics/services.py`, `analytics/views.py`.

| Param | Notes |
|-------|--------|
| `folio_number` | Required when multiple MF folios exist for the scheme (`400`) |
| `portfolio_scope` / `portfolio_id` | Limit transactions to scope (same rules as portfolio endpoint) |
| `range`, `display_currency`, `benchmark` | Same as portfolio Metric Sheet |

**404** when no matching transactions in scope. **422** when `portfolio_scope=all` combined with `portfolio_id`.

**Response (200 OK):** Same nested `metrics` / optional `benchmark` / `warnings` shape as portfolio Metric Sheet, plus `periodic_returns` and `drawdown_periods` (Phase 9A). Subject:

```json
{
  "type": "asset",
  "asset_symbol": "AAPL",
  "name": "AAPL",
  "portfolio_scope": "all",
  "portfolio_id": null,
  "folio_number": null
}
```

Asset value series is built from scoped asset transactions + cached prices/NAV/FX (not portfolio series filtered post-hoc). Stocks use split-adjusted FIFO qty with cached historical prices; MFs use cached NAV rows and `investment_date` / `paid_value` cash flows (portfolio MF rules). `xirr_scope` is `"full_scope"`.

### Implemented: `GET /api/v1/analytics/compare` (Phase 7)

Side-by-side comparison of **exactly two** asset subjects (MVP). Wired in `analytics/services.py`, `analytics/views.py`.

| Param | Notes |
|-------|--------|
| `subjects` | Required comma-separated list, e.g. `asset:AAPL,asset:MSFT` (MVP: `asset:<symbol>` only, exactly two) |
| `portfolio_scope` / `portfolio_id` | Limit transactions to scope (same rules as portfolio Metric Sheet) |
| `range`, `display_currency`, `benchmark` | Same as portfolio Metric Sheet |

**400** when `subjects` missing, invalid format, wrong count, or unsupported subject type. **404** when a subject has no transactions in scope (same as asset Metric Sheet). **422** for invalid benchmark config or conflicting scope params.

Compare API metrics are computed over **common overlapping dates only** (exact date intersection of non-`None` daily returns; no forward-fill). Each subject gets aligned-window Metric Sheet metrics (economic cumulative return, CAGR, TWROR, risk) plus optional per-subject benchmark block. **XIRR** remains full-scope per subject (`xirr_scope: "full_scope"`). `normalized_series` rebases cumulative fractional returns to `0` on the first common date.

**Response (200 OK):**
```json
{
  "range": { "code": "3Y", "start": "2026-01-02", "end": "2026-03-15" },
  "currency": "EUR",
  "subjects": [
    {
      "id": "asset:AAPL",
      "type": "asset",
      "asset_symbol": "AAPL",
      "name": "AAPL",
      "folio_number": null,
      "metrics": { "return": {}, "risk": {}, "drawdown": {}, "periods": {} },
      "periodic_returns": { "monthly": [], "yearly": [] },
      "drawdown_series": [],
      "drawdown_periods": { "worst": [] },
      "benchmark": { "symbol": "^GSPC", "paired_count": 10, "metrics": {} },
      "warnings": []
    }
  ],
  "normalized_series": [
    { "date": "2026-01-02", "values": { "asset:AAPL": 0.0, "asset:MSFT": 0.0 } }
  ],
  "common_start_date": "2026-01-02",
  "common_end_date": "2026-03-15",
  "common_point_count": 42,
  "warnings": ["Compare API metrics are computed over common overlapping dates only."]
}
```

When `common_point_count < 2`, subject metrics are null, `periodic_returns` / `drawdown_periods` / `drawdown_series` are empty arrays, and a global insufficient-overlap warning is included. Per-subject periodic returns, drawdown series, and drawdown periods use the **aligned common-window** daily returns (not each asset’s independent full history). MF compare reuses asset Metric Sheet rules (single folio auto-resolved; multiple folios → **400** on asset resolution, same as asset endpoint — no per-subject `folio_number` in compare query yet).

---

## Cash Ledger

Full design: [cash-ledger.md](./cash-ledger.md) · agent rules: [320-cash-ledger](cursor-rules/320-cash-ledger.md). **Auth:** authenticated session; data limited to the current user’s active portfolios. Scope rules match holdings/summary (`portfolio_scope=all` default; cannot combine with `portfolio_id` → **422**; unknown/inactive/not-owned `portfolio_id` → **404**).

### Cash API surface (implemented vs planned)

| Method | Path | Notes |
|--------|------|--------|
| GET | `/api/v1/cash/balances` | Native currency balances; no display-currency conversion in read path |
| GET | `/api/v1/cash/ledger` | Paginated ledger items |
| POST | `/api/v1/cash/deposits` | Manual `CASH_DEPOSIT` |
| POST | `/api/v1/cash/withdrawals` | Manual `CASH_WITHDRAWAL`; 400 shortfall if insufficient |
| PUT | `/api/v1/cash/ledger/{id}` | Manual rows only; 409 if linked/system or future-impact violation |
| DELETE | `/api/v1/cash/ledger/{id}` | Manual rows only; same protections as PUT |
| POST | `/api/v1/cash/transfers` | **Done** (Cash-8A/8B) — same- or cross-currency portfolio transfer |
| GET/POST | `/api/v1/cash/broker-savings-transfers` | **Done** (#87) — same-currency broker to linked savings; `request_key` idempotency |
| GET | `/api/v1/cash/broker-savings-transfers/{id}` | **Done** (#87) — inspect one pair |
| POST | `/api/v1/savings-statement-import/preview` | **Done** (#90) — review a savings statement; posts no cash |
| POST | `/api/v1/savings-statement-import/apply` | **Done** (#90) — post accepted rows once |
| GET | `/api/v1/savings-statement-import/observations` | **Done** (#90) — applied deposits with no broker link |
| POST | `/api/v1/savings-statement-import/broker-links` | **Done** (#90) — link existing savings/broker transfer postings; posts no cash |
| GET | `/api/v1/savings-funding-review` | **Done** (#116) — owned imported funding evidence/history |
| POST | `/api/v1/savings-funding-review/preview` | **Done** (#116) — preview classification; zero cash change |
| POST | `/api/v1/savings-funding-review/confirm` | **Done** (#116) — confirm signed revision; audited safe retries |
| POST | `/api/v1/cash/bulk-entries/preview` | **Done** (Cash-7D) — schedule preview |
| POST | `/api/v1/cash/bulk-entries/apply` | **Done** (Cash-7D) — confirmed bulk manual entries |
| POST | `/api/v1/transactions/import-csv/preview-cash` | **Done** (Cash-5) — CSV cash simulation; no writes |

**Settlement rows** (`BUY_SETTLEMENT`, `SELL_SETTLEMENT`, `TAX_WITHHELD`, `TAX_RELEASED`, transfer legs, FX legs) are **system-protected** — created/updated/deleted only via `/api/v1/transactions` or `/api/v1/cash/transfers`, not via manual cash ledger edit.

**No implicit FX:** BUY sufficiency and withdrawal checks use **same-currency** ledger cash only. No `FX_CONVERSION_*` write endpoint in current phase.

**Cash-aware transactions:** When `portfolio.cash_aware_enabled=true`, stock/MF `POST`/`PUT`/`DELETE` on `/api/v1/transactions` maintain linked settlements atomically (see Cash-4A below).

### Implemented (Cash-2) — read APIs

#### `GET /api/v1/cash/balances`

Query: `portfolio_scope`, `portfolio_id`, optional `as_of_date` (YYYY-MM-DD; default today), optional `currency` (native filter; unsupported → **400**).

**All scope (200):**
```json
{
  "portfolio_scope": "all",
  "as_of_date": "2026-06-04",
  "balances": [
    {
      "portfolio_id": 1,
      "portfolio_name": "Scalablefolio",
      "currency": "EUR",
      "balance": 12500.0
    }
  ],
  "totals_by_currency": [{ "currency": "EUR", "balance": 12500.0 }]
}
```

**Single portfolio (200):**
```json
{
  "portfolio_id": 1,
  "portfolio_name": "Scalablefolio",
  "as_of_date": "2026-06-04",
  "balances": [{ "currency": "EUR", "balance": 12500.0 }]
}
```

- Native currency only (no display-currency conversion in Cash-2).
- Omits `(portfolio, currency)` pairs with **no ledger rows** in scope; zero balance included when rows exist.
- No ledger rows → empty `balances` / `totals_by_currency` (not an error).
- `as_of_date` includes entries with `date <= as_of_date`.

#### `GET /api/v1/cash/ledger`

Query: `portfolio_scope`, `portfolio_id`, `currency`, `entry_type`, `date_from`, `date_to`, `page` (default 1), `page_size` (default 20).

- Ordered by `date` desc, `id` desc.
- `date_from > date_to` → **400**; unsupported `currency` / `entry_type` → **400**.
- Response: `{ "items", "total", "page", "page_size", "pages" }` — each item includes `portfolio_id`, `portfolio_name`, `amount` (signed float), `linked_transaction_id`, `transfer_group_id`, timestamps.

#### Portfolios — `cash_aware_enabled` (Cash-2, Cash-4A.1)

`GET/POST/PUT/DELETE /api/v1/portfolios` responses include `cash_aware_enabled` (boolean).

| Context | Default / behavior |
|---------|------------------|
| **Existing DB rows** | Unchanged (`false` unless previously set `true`) |
| **`POST` omitted field** | **`true`** (Cash-4A.1) |
| **`POST` explicit `false`** | Allowed — legacy-mode portfolio |
| **Registration default portfolio** | Created with `true` |
| **`PUT`** | May set `cash_aware_enabled` (e.g. enable tester portfolio without bulk migration) |

When `true`, Cash-4A BUY/SELL settlement rules apply. Portfolio-level XIRR uses cash ledger external flows (Cash-6C.1). TWROR/cumulative_return cash integration is Cash-6C.2+.

**Portfolio `id`:** globally unique internal primary key (FK target for transactions, cash ledger, etc.). Not per-user sequential `id=1`. Optional future UI: user-facing `portfolio_number` / `display_order` — not in Cash-4A.1.

### Implemented (Cash-3A) — manual deposit / withdrawal

#### `POST /api/v1/cash/deposits` — **201 Created**

**Request (JSON):**
```json
{
  "portfolio_id": 1,
  "date": "2026-06-04",
  "currency": "EUR",
  "amount": 1000.00,
  "source_of_funds": "Bank transfer",
  "note": "Monthly contribution"
}
```

| Field | Required | Notes |
|-------|----------|--------|
| `portfolio_id` | Yes | Active portfolio owned by current user |
| `date` | Yes | `YYYY-MM-DD` |
| `currency` | Yes | Must be in `SUPPORTED_CASH_CURRENCIES` (20 codes) |
| `amount` | Yes | Strictly positive in request; stored signed **positive** |
| `source_of_funds` | No | Optional string |
| `note` | No | Optional string |

- `entry_type = CASH_DEPOSIT`; no `linked_transaction` / `transfer_group`.
- Allowed when `cash_aware_enabled` is `false`.
- Native currency only (no display-currency conversion).

**Response:** single ledger item (same shape as `GET /cash/ledger` items).

**Errors:** `400` validation (zero/negative amount, unsupported currency, invalid date); `404` unknown/inactive/not-owned portfolio; `401`/`403` unauthenticated.

#### `POST /api/v1/cash/withdrawals` — **201 Created**

**Request (JSON):**
```json
{
  "portfolio_id": 1,
  "date": "2026-06-04",
  "currency": "EUR",
  "amount": 500.00,
  "note": "Withdrawal to bank"
}
```

- Request `amount` strictly positive; stored signed **negative** (`CASH_WITHDRAWAL`).
- **Insufficient cash (400):** balance for `(portfolio, currency)` as of `date` (entries with `date <= withdrawal date`) must cover withdrawal. Response:
```json
{
  "detail": "Insufficient cash balance for withdrawal.",
  "required": 500.0,
  "available": 100.0,
  "shortfall": 400.0,
  "currency": "EUR"
}
```
- No FX conversion for sufficiency checks (same currency only).

#### `POST /api/v1/cash/transfers` — **201 Created** (Cash-8A / Cash-8B)

Portfolio-to-portfolio transfer. **No automatic FX lookup** — the user enters what was sent and what was received.

**Same-currency request (legacy, Cash-8A):**
```json
{
  "source_portfolio_id": 1,
  "target_portfolio_id": 2,
  "date": "2026-06-06",
  "currency": "EUR",
  "amount": 1000.0,
  "note": "Move cash"
}
```

**Cross-currency request (Cash-8B):**
```json
{
  "source_portfolio_id": 1,
  "target_portfolio_id": 2,
  "date": "2026-06-06",
  "source_currency": "USD",
  "source_amount": 1000.0,
  "target_currency": "EUR",
  "target_amount": 920.0,
  "note": "Broker conversion"
}
```

Use **either** `currency` + `amount` **or** the four explicit fields — not both.

| Field | Required | Notes |
|-------|----------|--------|
| `source_portfolio_id` | Yes | Active; must differ from target |
| `target_portfolio_id` | Yes | Active; same user |
| `date` | Yes | `YYYY-MM-DD` |
| `currency` + `amount` | Legacy | Same-currency only; normalized to source/target fields |
| `source_currency` / `source_amount` | Cross-currency | Supported code; strictly positive |
| `target_currency` / `target_amount` | Cross-currency | Supported code; strictly positive; user-entered received amount |
| `note` | No | Copied to group and both ledger rows |

When `source_currency == target_currency`, `source_amount` must equal `target_amount`.

**Response (201):**
```json
{
  "transfer_group_id": 10,
  "date": "2026-06-06",
  "source_portfolio_id": 1,
  "target_portfolio_id": 2,
  "source_currency": "USD",
  "source_amount": 1000.0,
  "target_currency": "EUR",
  "target_amount": 920.0,
  "implied_rate": 0.92,
  "currency": "EUR",
  "amount": 1000.0,
  "entries": []
}
```

`implied_rate` = `target_amount / source_amount` (informational only; not used for valuation). Legacy `currency` / `amount` included when both legs share one currency.

`entries`: `TRANSFER_OUT` in source currency (−`source_amount`), `TRANSFER_IN` in target currency (+`target_amount`).

**Errors:** `400` validation; insufficient **source-currency** cash (shortfall payload); `404` portfolio; `409` future-impact on source; `401`/`403` unauthenticated.

**Performance:** single-portfolio external flows per leg; same-currency all-scope nets to zero; cross-currency all-scope reflects user-entered amounts in display currency (not forced neutral).

#### `POST /api/v1/cash/broker-savings-transfers` — **201 Created** / **200 replay** (#87)

Same-currency move from broker cash to one savings account inside the same portfolio. This is not `POST /cash/transfers` and does not create a `CashTransferGroup`.

**Date policy:** both legs use the submitted `date`. The server does not rewrite it to today. The date must be on or before the canonical current date (`portfolios.dates.current_date`). A later date is **400** and writes no legs. That keeps a future savings credit out of Current Value before the broker debit is counted. Other ledger and valuation paths are unchanged.

**Inclusion policy:** the savings account must already be active, owned by the caller, explicitly linked to `portfolio_id`, and `include_in_portfolio_value=true`. The request does not link the account, change inclusion, enable cash-aware mode, or convert currency. An account that already has a ledger is accepted only when that ledger is already inside this portfolio's value boundary. The first movement onto an opted-in linked account is accepted. Savings-to-broker, cross-currency, unlinked, inactive, opted-out, and ambiguous multi-portfolio activity are rejected with no rows written.

**Request:**
```json
{
  "portfolio_id": 1,
  "bank_account_id": 10,
  "date": "2026-06-15",
  "currency": "EUR",
  "amount": "40.0000",
  "note": "June sweep",
  "request_key": "client-generated-key",
  "direction": "BROKER_TO_SAVINGS",
  "savings_observation_id": null
}
```

`direction` defaults to `BROKER_TO_SAVINGS`. Any other direction is **400**. `request_key` is required, at most 64 characters, and unique per user. `savings_observation_id` is optional. When it is omitted, the savings leg is a new `TRANSFER_IN` credit on the transfer date. When it is set, that id must be the caller's posted, unclaimed statement deposit on this account for the same amount. The transfer uses that deposit as the savings credit, keeps the deposit's date and source, and does not post another savings credit. The same key and the same deposit replay the original pair. A different deposit for that key is **409** `idempotency_conflict`. An unknown, unpaid, or already claimed deposit is **404** or **409** and writes nothing.

**Response:** `identity` (`broker_savings_transfer:<id>`), `classification: "internal"`, `counts_as_external_contribution: false`, `savings_credit` (`new_transfer_in` or `existing_statement_deposit`), both `legs`, and `replayed`. A new pair is **201**. The same key and payload again is **200** with `replayed: true` and the original ids. The same key with a different portfolio, account, date, currency, amount, note, direction, or chosen deposit is **409** `code: "idempotency_conflict"` and does not add legs.

Broker cash must cover `amount` on `date`, and later broker balances must stay non-negative (**400** shortfall, **409** future impact). Inside the supported boundary the pair does not change combined eligible value, external contributions, or investment profit. Securities BUY funding still uses broker cash only.

`GET /api/v1/cash/broker-savings-transfers` returns `{ "items", "total" }` for the caller, optionally filtered by `portfolio_id`. `GET /api/v1/cash/broker-savings-transfers/{id}` returns one pair or **404**. There is no update or delete.

#### `POST /api/v1/savings-statement-import/preview` — **200** (#90)

Multipart fields: `file`, `bank_account_id`, `currency`, and optional `decisions` (JSON list). The account must be owned and active. `currency` must equal the account currency. The file header is exactly `type,date,amount`. Dates are day-month-year. Amounts use a decimal point.

**Response:** `proposal_id`, `revision`, `bank_account_id`, `currency`, `posted: false`, `can_apply`, `file_errors`, and `rows`. Each row has `source_row`, `statement_type`, `normalized_type`, `date`, `amount`, `currency`, `outcome` (`new`, `unchanged`, `ambiguous`, `rejected`, or `linked`), `reason`, `blocks_apply`, `occurrence_index`, `needs_occurrence_choice`, `needs_broker_choice`, and `broker_candidates`. A candidate has `kind` (`broker_savings_transfer` or `broker_ledger_entry`), `id`, `date`, `amount`, `currency`, and `savings_already_posted`. No candidate is selected by the server.

A decision is `{source_row, occurrence: "existing"|"new"}` and, for a deposit, one of `broker_savings_transfer_id`, `broker_ledger_entry_id`, or `unlinked: true`.

#### `POST /api/v1/savings-statement-import/apply` — **200**

JSON: `proposal_id`, `bank_account_id`, `currency`, `revision`. **200** returns `created_movement_ids`, `observation_ids`, `linked_observation_ids`, `replayed`, and `posted`. The same applied proposal is **200** with `replayed: true` and `posted: false`. **409** `stale_proposal`, `binding_changed`, `currency_changed`, `blocked`, or `insufficient_balance` writes nothing. Another user's proposal is **404**.

#### `GET /api/v1/savings-statement-import/observations` — **200**

Query: `bank_account_id`. Returns the caller's applied deposits on that account that have no broker link. Each row includes `observation_id`, `date`, `amount`, `currency`, `statement_type`, `posted`, and `broker_candidates`. A candidate is one outgoing leg. A broker-to-savings transfer is not also listed as its ledger entry. This call posts no cash. Move to savings uses the posted rows as the explicit existing-credit choice.

#### `POST /api/v1/savings-statement-import/broker-links` — **200**

JSON: `observation_id` and exactly one of `broker_savings_transfer_id` or `broker_ledger_entry_id`. Those two ids for the same broker-to-savings transfer are one outgoing leg. **200** returns `link_id`, `observation_id`, `replayed`, `posted: false`, and `created_movement_ids: []`. Submitting that same leg again is a replay. A different leg, a second deposit claiming the same leg, a leg already matched to a broker counterpart, or a transfer for another savings account is **409**. If the statement deposit and the broker transfer already each have their own savings credit, the response is **409** `both_already_posted`. That call does not create a link and does not change either balance. This call does not create a cash movement.

For an already posted savings debit, the same endpoint also accepts a negative `withdrawal` or `movement` observation and an explicit `broker_ledger_entry_id` for its imported `TRANSFER_IN`. The account must be active, included in the same owned portfolio, and both postings must agree in currency and absolute amount. The observation must still match its effective, unreversed savings debit; the broker component must belong to an applied import. Reversed, externally classified, wrong-owner, wrong-portfolio, wrong-currency, wrong-amount, already claimed or broker-paired entries are rejected. A same-pair replay returns the original link. This evidence-only operation creates no cash, changes no dates or balances, and does not add a savings-to-broker transfer creation API. Cite the resulting `savings_broker_link:<id>` as `TRANSFER_PAIR` evidence in contribution review.

#### Imported savings funding review (#116)

`GET /api/v1/savings-funding-review` accepts `portfolio_id` or `portfolio_scope=all` and returns `items` and `unresolved_count`. The owner and canonical bank value inclusion boundary determine the list, including accounts associated indirectly through historical movements or fixed deposits. Inactive, opted-out and ambiguous accounts do not block a single unrelated portfolio. All scope includes eligible unassigned bank wealth once.

Each item includes movement/account ids, native date/amount/direction/currency, account name, classification (`unresolved`, `external`, `internal`, `reversed`), a `revision`, `permitted_actions`, source observations and retained `history`. History discloses actor, timestamp, reason, evidence reference and `source_current`. Existing imported deposits/withdrawals start unresolved. A Deposit label is never proof of an outside contribution. Internal and reversed rows cannot be classified through this workflow.

`POST /api/v1/savings-funding-review/preview` accepts `movement_id`, `classification` (`external` or `unresolved`), nonblank `reason` (up to 4000 characters), `evidence_reference` (up to 1000), and the listed `revision`. **200** returns `confirmation.token`, `cash_change: "0.0000"`, unchanged `balance_before`/`balance_after`, native `currency`, dated external-flow before/after, contribution change, and return/coverage explanations. It posts no cash.

`POST /api/v1/savings-funding-review/confirm` accepts that `token` and a `client_request_id` (up to 128 characters). **201** returns decision/movement ids, `replayed: false` and zero cash change. The same key and payload replay **200** with the original decision. Another payload for that key is **409** `request_conflict`; changed posting/source, scope, decision history, reversal or transfer state is **409** `stale_revision`. An invalid token is **400**; another owner's movement/token is **404**. Decision writes share account, portfolio and contribution guard locks with transfer/correction writers. A proven external credit cannot be claimed by an internal-transfer link: revoke it first or receive **409** `external_funding_conflict`.

Effective evidence is shared by Known Net Contributions and dated XIRR/TWROR flows with cached historical FX. No provider read occurs. Revoke by previewing and confirming `unresolved` with new evidence/reason; prior decisions remain. Original source changes invalidate their evidence. A subsequent reversal retains an otherwise proven original dated flow and adds its opposite on the reversal date; it never creates historical profit. Unknown original provenance remains qualified even after reversal. Interest, cash balances and investment-profit definitions do not change. Missing FX stays unavailable. Contribution coverage is invalidated and must be reviewed separately; funding classification does not assert reconciled coverage.

### Implemented (Cash-3D / Cash-4D) — edit / delete manual ledger entries

#### `PUT /api/v1/cash/ledger/{id}` — **200 OK**

**Allowed only** for manual entries: `CASH_DEPOSIT` or `CASH_WITHDRAWAL` with `linked_transaction_id` and `transfer_group_id` both null. Portfolio cannot change in this phase.

**Request (JSON):** same editable fields as deposit/withdrawal writes (no `portfolio_id`):

| Field | Required | Notes |
|-------|----------|--------|
| `date` | Yes | `YYYY-MM-DD` |
| `currency` | Yes | Supported cash currency |
| `amount` | Yes | Strictly positive in request; stored signed by `entry_type` |
| `source_of_funds` | No | Optional |
| `note` | No | Optional |

- `entry_type` is immutable.
- Withdrawal updates validate sufficiency excluding the row being edited.
- **Future impact (Cash-4D):** simulates running balance from the earliest affected date; rejects if any later day would be negative in the affected currency stream(s). Currency change validates **both** old and new currency ledgers.

**Response:** updated ledger item (ledger item shape).

**Errors:** `400` validation / insufficient cash on withdrawal edit; `404` not found or not owned; `409` linked/system entry **or** future negative balance (see below); `401`/`403` unauthenticated.

#### `DELETE /api/v1/cash/ledger/{id}` — **204 No Content**

Same manual-entry rules as `PUT`. Blocked when any later ledger date would have negative balance in that portfolio/currency. **No cascade delete** of linked asset transactions or settlements.

**Errors:** `404` not found; `409` protected entry or future negative balance.

#### `POST /api/v1/cash/ledger/{id}/reverse` — **201 Created** (CASH-CORR-1A)

Audited reversal of a **manual** broker `CASH_DEPOSIT` or `CASH_WITHDRAWAL`. Creates opposite-direction entry with `is_reversal=true`, `reverses_id`, `reversal_reason`. **Original row is not deleted.**

**Body:**

```json
{
  "reversal_date": "2026-06-26",
  "reason": "Recorded in broker ledger by mistake"
}
```

`reason` required. `reversal_date` optional (defaults to today).

**Response:** `{ original, reversal, reversal_entry_id, reversed_by, broker_cash_balance, message }` — ledger item shapes include `is_reversed`, `is_reversible`, `reverses_id`.

**Eligibility:** manual deposit/withdrawal only; not linked, transfer, system, already reversed, or reversal rows.

**Errors:** `400` validation / insufficient cash; `404` not found; `409` future negative balance.

**Unchanged:** bank `CashMovement` rows; FD accounting.

**CLI:** `manage.py reverse_broker_cash_entry --entry-id … --reason …` (dry-run default; `--apply` to write).

#### Future impact error (Cash-4D) — **409 Conflict**

When edit/delete would make a later running balance negative:

```json
{
  "detail": "This cash change would make future cash balance negative.",
  "currency": "EUR",
  "earliest_negative_date": "2026-06-05",
  "lowest_balance": -500.0,
  "affected_entries": [
    {
      "id": 123,
      "date": "2026-06-05",
      "entry_type": "BUY_SETTLEMENT",
      "amount": -1000.0,
      "linked_transaction_id": 456,
      "asset_symbol": "AAPL"
    }
  ]
}
```

Up to **10** `affected_entries` from `earliest_negative_date` onward. Client must not recompute balances; user resolves manually (add deposit, edit/delete later transactions). Cascade delete deferred.

**Protected entry detail:** `"Linked or system-generated cash entries cannot be edited directly."`

### Removed — Cash-7A/7B shortfall backfill APIs

`POST /api/v1/cash/backfill-preview` and `POST /api/v1/cash/backfill-apply` were **removed**. Historical funding uses manual `POST /cash/deposits` / `withdrawals` or **Bulk Cash Entries** (`bulk-entries/preview` + `apply`).

### Implemented (Cash-7D) — bulk cash entries schedule

User-defined manual `CASH_DEPOSIT` / `CASH_WITHDRAWAL` schedules (opening balance, monthly contributions, periodic withdrawals). Use actual amounts and dates.

#### `POST /api/v1/cash/bulk-entries/preview`

**Request:**
```json
{
  "portfolio_id": 1,
  "entry_type": "CASH_DEPOSIT",
  "currency": "EUR",
  "amount": 900,
  "start_date": "2022-06-01",
  "end_date": "2022-12-01",
  "frequency": "monthly",
  "source_of_funds": "Monthly contribution",
  "note": "Historical contribution"
}
```

| Field | Rules |
|-------|--------|
| `entry_type` | `CASH_DEPOSIT` or `CASH_WITHDRAWAL` |
| `frequency` | `once` (uses `start_date` only; `end_date` optional) or `monthly` (`end_date` required, ≥ `start_date`) |
| `amount` | Positive decimal |
| `currency` | Supported native currency |

**Response (200):** `portfolio_id`, `entry_count`, `entries[]` (`date`, `currency`, `entry_type`, `amount`, `source_of_funds`, `note`), `total_by_currency[]`, `warnings[]` (duplicate skip hints; withdrawal negative-balance preview).

**Errors:** **400** invalid range/frequency/currency; **404** portfolio not owned.

#### `POST /api/v1/cash/bulk-entries/apply`

Same body as preview plus **`confirmed`: true** (required).

**Rules:**
1. Backend **recomputes** schedule from request — does not trust client preview rows.
2. Creates manual ledger rows inside `transaction.atomic()`.
3. Skips duplicate identical manual rows (same portfolio/date/currency/amount/source/note/type); reports `skipped_existing_count`.
4. **Withdrawals:** reject **400** if schedule would make running balance negative on any date.
5. No `BUY_SETTLEMENT` / `SELL_SETTLEMENT`; no transaction mutation; no auto `cash_aware_enabled`.
6. Max **500** entries per schedule.

**Response (200):** `created_count`, `skipped_existing_count`, `created_entries[]`, `summary.total_created_by_currency`, `warnings[]`.

### Implemented (Cash-4A) — cash-aware BUY/SELL settlements

When `portfolio.cash_aware_enabled` is **true**, `POST` / `PUT` / `DELETE` `/api/v1/transactions` (stock and mutual fund) enforce cash and maintain linked ledger rows. Legacy portfolios (`cash_aware_enabled=false`) are unchanged.

**Stock / ETF**

| Type | Settlement | Cash check |
|------|------------|------------|
| `BUY` | `BUY_SETTLEMENT` (negative) = `quantity × price_per_share + fees` on `transaction.date`. Omitted when that amount is 0. | Required cash in `transaction.currency` as of transaction date when the amount is greater than 0 |
| `SELL` | `SELL_SETTLEMENT` (positive) = calculated proceeds; optional `TAX_WITHHELD` (negative) when `actual_cash_received` &lt; calculated; optional `TAX_RELEASED` (positive) when actual &gt; calculated | Reject if proceeds ≤ 0 |
| `STOCK_SPLIT` | None | None |
| `SECURITY_DELIVERY` | None. Removes FIFO quantity and cost. Realized gain is unchanged. Public create, update, and generic CSV return **400** `security_migration_import_only`. | None |
| `SECURITY_RECEIPT` | None. Adds FIFO quantity at the carried unit cost. Public create, update, and generic CSV return **400** `security_migration_import_only`. | None |
| `DIVIDEND` | `DIVIDEND_CASH` (positive) = `dividend_gross`; optional `TAX` (negative) = `dividend_tax_withheld` when greater than 0. Omitted when `dividend_gross` is absent (legacy CSV row). | Reject when tax exceeds gross. Deleting or reducing the credit is blocked when later cash would go negative |

**Mutual fund**

| Type | Settlement amount | Ledger `date` |
|------|-------------------|---------------|
| `BUY` | `paid_value` (not qty × NAV) | `investment_date` |
| `SELL` | `paid_value` when &gt; 0; else `units_allotted × nav − fees` | `investment_date` |

**Insufficient cash on BUY (400):**

```json
{
  "detail": "Insufficient cash balance for purchase.",
  "required": 1005.0,
  "available": 500.0,
  "shortfall": 505.0,
  "currency": "EUR"
}
```

- Atomic: transaction and settlement succeed or fail together.
- `DELETE` removes linked settlement rows first (then transaction). Deleting SELL settlements (`SELL_SETTLEMENT`, `TAX_WITHHELD`, `TAX_RELEASED`) is blocked if net removal would make later balances negative.
- SELL write body (optional): `actual_cash_received` (positive), `settlement_note` (text). Response includes both fields.
- Linked settlements are not editable via `PUT/DELETE /cash/ledger/{id}` (**409**).

**Same-currency funding (Cash-4E):** `available` and `shortfall` reflect **only** ledger cash in `currency` (the transaction currency). Other currencies are ignored for sufficiency — e.g. USD deposits do not fund a EUR BUY. No implicit FX conversion; no `FX_CONVERSION_*` APIs in this phase.

**Not in Cash-4A:** CSV cash preview, summary/performance/allocation, transfers, bulk auto-enable of existing portfolios.

**Cash-4A.1:** New portfolios and registration defaults use `cash_aware_enabled=true`; existing rows are not migrated.

**Summary/performance/allocation (Cash-6):** Cash-6A implemented on summary `current_value` and holdings `allocation`; performance/value history/TWROR/XIRR deferred to Cash-6B/6C. No breaking changes to stock/MF fields.

---

## Fixed Deposits — Bank cash ledger (implemented — FD-ACC-1)

Full design: [fixed-deposits-accounting.md](./fixed-deposits-accounting.md).

| Method | Path | Notes |
|--------|------|--------|
| GET | `/api/v1/cash-movements` | **Done** — paginated; filter `bank_account_id` |
| POST | `/api/v1/cash-movements` | **Done** — `MANUAL_DEPOSIT`, `MANUAL_WITHDRAWAL`, `ADJUSTMENT` only |
| GET | `/api/v1/cash-movements/{id}` | **Done** |
| PUT/PATCH/DELETE | `/api/v1/cash-movements/{id}` | **405** — immutable ledger in FD-ACC-1; use reverse (FD-ACC-10B) |
| POST | `/api/v1/cash-movements/{id}/reverse` | **Done** — `{ reversal_date?, reason }`; creates `REVERSAL` SYSTEM movement |
| POST | `/api/v1/bank-accounts/{id}/seed-opening-balance` | **Done** — opt-in opening balance seed |
| POST | `/api/v1/bank-accounts/{id}/seed-balance` | **Done (FD-FUNDING-MODEL-1/1B)** — explicit historical `MANUAL_DEPOSIT`; body: `date`, `amount`, optional `reason`/`note`; returns `cash_movement`, funding `balance_as_of_date`, `as_of_date`, `currency`; duplicate same bank/date/amount/reason → **409** with `existing_cash_movement_id`; no portfolio required; does not create FD |
| GET | `/api/v1/bank-accounts/{id}/balance` | **Done (FD-CASH-ASOF-1 / 1B)** — `?as_of=YYYY-MM-DD` optional; `balance_as_of_date` uses **funding-aware** balance (ignores reversed movements); `current_balance` remains full ledger total |

**Bank account response extensions:** `has_ledger_entries`, `opening_balance_seeded`, `balance_source` (`manual` \| `ledger`).

**FD create insufficient balance (400):** `detail`, `required`, `available`, `available_as_of_date`, `current_balance`, `shortfall`, `currency`, `investment_date`, `bank_account_id`, `suggested_seed_date` (investment date − 1 day), `suggested_seed_amount`, `latest_ledger_balance_date`, `hint`. Validation uses **funding-aware** ledger balance as of FD `investment_date` (reversed openings excluded), not current total.

**PUT `/bank-accounts/{id}`:** rejects `current_balance` when ledger exists (**400**). **`portfolio_id`** (set or `null`) updates the **portfolio link** only — no cash movements (**CASH-UNIFY-4**). Response includes `portfolio_id`, `portfolio_name`, `portfolio_assignment_status`, `active_fixed_deposit_count`.

**Deferred (FD-ACC-9+):** reversal endpoint, `TRANSFER_IN`/`OUT` manual API, via-bank renewal path. **FD-ACC-7/8 done:** opt-in bank cash in portfolio summary/holdings/allocation/performance/returns.

### FD interest payments (FD-ACC-4)

| Method | Path | Notes |
|--------|------|--------|
| GET | `/api/v1/fixed-deposits/{id}/interest-payments` | **Done** — list payments for FD (user-scoped) |
| POST | `/api/v1/fixed-deposits/{id}/interest-payments` | **Done** — `{ payment_date, gross_interest, tax_withheld?, comment? }`; atomically creates `FixedDepositInterestPayment` + `FD_INTEREST` CREDIT for **net**; optional `warning` for COMPOUNDED FD |
| GET | `/api/v1/fixed-deposit-interest-payments/{payment_id}` | **Done** |
| PUT/PATCH | `/api/v1/fixed-deposit-interest-payments/{payment_id}` | Update the credited date, gross interest, tax withheld, or note. Updates the selected payment and its linked bank movement atomically after validating the proposed dated Bank Cash running balance. Reversed payments and missing or reversed bank movements are rejected. |
| DELETE | `/api/v1/fixed-deposit-interest-payments/{payment_id}` | **405** — use the reversal endpoint to void an eligible payment. |
| POST | `/api/v1/fixed-deposit-interest-payments/{payment_id}/reverse` | **Done** — `{ reversal_date?, reason }`; `FD_INTEREST_REVERSAL` DEBIT; `is_reversed=true` |

**Interest correction Bank Cash conflict (409):** when reducing or re-dating a linked `FD_INTEREST` credit would make a later bank running balance negative, the endpoint returns the same structured future-impact payload as portfolio cash (`detail`, `currency`, `earliest_negative_date`, `lowest_balance`, `affected_entries` up to 10 bank movements from that date). Payment, linked credit, and stored bank balance are unchanged. Bank Cash writers share lock order bank account → interest payment → linked credit (`select_for_update`); withdrawals and corrections both lock the account before reading balances. Future-impact validation sweeps movement dates plus the validation start date.

**Rejected:** interest payment on `CLOSED` FD (**400**). `ACTIVE` and `MATURED` allowed. Bank account taken from FD (not client-supplied).

**Portfolio:** FD principal summary unchanged; bank ledger credit does not increase portfolio `current_value`.

### FD maturity / closure settlement (FD-ACC-5)

| Method | Path | Notes |
|--------|------|--------|
| POST | `/api/v1/fixed-deposits/{id}/mark-matured` | **Done** — `ACTIVE` → `MATURED`; no cash movements; idempotent if already `MATURED` |
| POST | `/api/v1/fixed-deposits/{id}/settle` | **Done** — `{ settlement_type, settlement_date, principal_returned?, gross_interest?, tax_withheld?, comment? }` |
| GET | `/api/v1/fixed-deposits/{id}/settlements` | **Done** |
| GET | `/api/v1/fixed-deposit-settlements/{settlement_id}` | **Done** |
| PUT/PATCH/DELETE | `/api/v1/fixed-deposit-settlements/{settlement_id}` | **405** — immutable |

**Outcomes:** `MATURITY` → `MATURED_SETTLED`; `CLOSURE` → `CLOSED`. Zero net interest → no interest movement. Portfolio summary excludes settled principal; included bank cash rises when `include_in_portfolio_value=true` (FD-ACC-7).

### FD renewal (FD-ACC-6)

| Method | Path | Notes |
|--------|------|--------|
| POST | `/api/v1/fixed-deposits/{id}/renew` | **Done** — settle old FD + create renewed FD atomically |

**Request:** `renewal_date`, `new_deposit_account_number`, `new_principal_amount`, `new_interest_rate_percent`, `new_interest_payout_frequency`, `new_maturity_date`, optional `new_institution_name`, `new_investment_date` (defaults `renewal_date`), `nominee_name`, `comment`, `gross_interest`, `tax_withheld`, `cash_payout_amount`, optional `direct_reinvest_amount` (defaults `new_principal_amount`).

**Response (201):** `renewal_id`, `old_fixed_deposit`, `new_fixed_deposit`, `settlement_id`, `direct_reinvest_amount`, `cash_payout_amount`, `gross_interest`, `tax_withheld`, `net_interest`, `interest_cash_amount`, `reinvested_interest_amount`, `cash_movement_ids`, `currency`.

**Term dates:** A direct renewal requires `new_investment_date` to equal `renewal_date`. The Fixed Deposits form uses the renewal date for both fields.

**Accounting:** Direct rollover — no bank movement for reinvested principal; renewed FD has no `FD_OPENING` debit. Bank cash is posted only for the cash payout (interest attributed first, then principal). Allocation identity: `old principal + net interest = new principal + cash payout` (exact Decimal validation on the server). Normal `POST /fixed-deposits` still creates `FD_OPENING` debit.

**Rejected:** `CLOSED`/`MATURED_SETTLED` FD; already renewed FD; foreign FD (**404**); inconsistent allocation or invalid dates/amounts (**400** with exact allocation message).

### FD pending maturity payouts (#45)

Settle and renew accept optional `final_interest_pending` (bool, default `false`) and `pending_expected_date` (date or null; only allowed when pending). When pending:

- Entered `gross_interest` / `tax_withheld` become **suggested** amounts on a `FixedDepositPendingPayout` row for the completed term (null when no amount entered). Settlement / renewal group interest is recorded as **0**; no interest bank credit is posted.
- Settle still credits principal; principal returned must be positive.
- Renew allocation excludes the estimate: `old principal = new principal + cash payout` (estimated interest cannot be reinvested or paid out now).
- Responses add `final_interest_pending` and `pending_payout` (or `null`).

| Method | Path | Notes |
|--------|------|--------|
| GET | `/api/v1/fixed-deposit-pending-payouts` | `portfolio_scope=all` or `portfolio_id`; optional `status=pending` (default) \| `confirmed` \| `all`; optional `discrepancy_status=none` \| `open` \| `resolved` (#46, **400** otherwise). Each row includes the originating term (`fixed_deposit_id`, institution, deposit account, portfolio, bank, status, maturity date). Cancelled FDs excluded |
| GET | `/api/v1/fixed-deposit-pending-payouts/{id}` | Owner-scoped (**404** otherwise) |
| POST | `/api/v1/fixed-deposit-pending-payouts/{id}/confirm` | `{ payment_date, gross_interest, tax_withheld?, comment?, client_request_id? }` |
| POST | `/api/v1/fixed-deposit-pending-payouts/{id}/resolve-discrepancy` | `{ comment }` (required, trimmed, ≤ 1000 chars) — #46 |

**Confirm:** atomic; records actual date/gross/tax/net and posts exactly one `FD_MATURITY_INTEREST` (or `FD_CLOSURE_INTEREST` for closures) CREDIT linked to the originating FD on `payment_date` when net > 0. A mismatch with the suggestion never blocks: `discrepancy_status=OPEN`, `discrepancy_amount = actual net − suggested net`; equal or no suggestion → `NONE`. **201** on first confirm; **200** replay with the same `client_request_id` (unique per user); **409** when already confirmed without a matching key; **400** when a key was used for a different payout.

**Resolve discrepancy (#46):** moves `discrepancy_status` `OPEN` → `RESOLVED` and sets `resolution_comment` + `resolved_at`; returns **200** with the full payout row. Review metadata only — suggested/actual amounts, `payment_date`, `discrepancy_amount`, the linked bank credit, interest report rows/totals, and the completed term are unchanged. **400** blank/missing comment; **409** when `discrepancy_status` is `NONE` (no comparable estimate, equal nets, or still `PENDING`) or already `RESOLVED`; **404** for another user's payout. Summary blocks (`pending_payout` on FD list/detail) include `discrepancy_status`, `discrepancy_amount`, `resolution_comment`, and `resolved_at`.

**FD list / detail:** `FixedDeposit` responses add `pending_payout` (summary or `null`). `GET /fixed-deposits/{id}/detail` adds `pending_payout`; `term_totals` / FY summary include a **confirmed** payout once and never a pending estimate. Confirmed maturity settlement / renewal interest is counted once on the originating term (renewal + linked settlement prefer the renewal group; event date for FY). Additive fields: `interest_cash_amount`, `reinvested_interest_amount` on `term_totals`, and `interest_cash_amount_fy` / `reinvested_interest_amount_fy` on `financial_year_summary` (null when a legacy renewal split cannot be reconstructed; successor terms do not re-count predecessor interest).

### FD interest / tax report (FD-TAX-1)

| Method | Path | Notes |
|--------|------|--------|
| GET | `/api/v1/reports/fixed-deposit-interest` | **Done** — read-only gross/tax/net report; no accounting side effects |
| GET | `/api/v1/reports/fixed-deposit-interest/export.csv` | **Done** — read-only CSV export; same filters/exclusions; detail rows only |
| GET | `/api/v1/reports/fixed-deposit-renewal-audit` | **Done (#44)** — read-only renewal audit; `portfolio_scope`/`portfolio_id`, optional `start_date`/`end_date` on `renewal_date`; native currency only |

**Query:** `portfolio_scope=all` or `portfolio_id`, optional `start_date`, `end_date`, `display_currency`, `group_by` (`year`, `portfolio`, `bank`, `fd`, `source`, `none`) — JSON only; CSV export ignores `group_by`.

**Sources:** non-reversed interest payments; settlement final interest (excludes renewal-linked settlements to avoid double count); renewal group interest; **confirmed** pending payouts (`source_type=PENDING_PAYOUT`, dated `payment_date`, with `discrepancy_status` / `discrepancy_amount`, #45). Excludes zero-interest rows, unconfirmed pending estimates, and `CANCELLED` FD rows.

**Response:** `rows`, `totals` (gross/tax/net, `row_count`, `fx_status`), optional `grouped_totals`, `warnings` (FX partial / mixed currency).

**Renewal audit (#44):** `{ read_only: true, summary, results }`. `summary` has `renewal_count`, `status_counts` (`CONSISTENT` / `INCONSISTENT` / `INCOMPLETE`), `finding_counts` by code, and `totals_by_currency`. Each result has `renewal_id`, `renewal_date`, `currency`, `status`, `old_term` / `new_term` references, `settlement_id`, `settlement_movement_ids`, `unlinked_movement_ids`, `pending_payout_id`, `totals` (available vs allocated amounts, linked bank credits by leg, pending estimate excluded from proceeds, confirmed later payout), and `findings` (`code`, `kind`, `message`). Issues only read queries. Finding codes: [Audit FD renewals](how-to/audit-fd-renewals.md).

**CSV export (FD-TAX-2):** `Content-Type: text/csv`; `Content-Disposition: attachment; filename="fd-interest-tax-{start}-to-{end}.csv"` (variants when dates partial). Columns: Date, Source Type, Source Label, Portfolio, Bank / Institution, Bank Account, FD Account, Currency, Gross Interest, Tax Withheld, Net Interest, Display Currency, Gross/Tax/Net Interest Display, Comment. Rows-only (no footer totals or warnings in file); header row when empty. Renewal rows also expose `interest_cash_amount` / `reinvested_interest_amount` on the JSON report (null when the split is unknown).

**Frontend (FD-TAX-1A / FD-TAX-2):** `FixedDepositInterestReport.jsx` — filters, reset, notes, warnings, grouped totals, **Paid to bank** / **Reinvested** columns, table polish, **Export CSV** (`exportFixedDepositInterestReportCsv`, `downloadBlobFile`). `FixedDepositInterestReport.test.jsx` · `FixedDeposits.test.jsx` · `api.test.js`.

**Not tax advice.** No accounting changes.

### FD create — mandatory opening debit (FD-ACC-3)

| Method | Path | Notes |
|--------|------|--------|
| POST | `/api/v1/fixed-deposits` | **Done** — atomically creates `FD_OPENING` `CashMovement` (SYSTEM DEBIT); **400** on insufficient bank balance with `required`, `available`, `shortfall`, `currency`. **CASH-MODEL-REFINE-1:** `portfolio_id` **required**; explicit FD portfolio; bank account link optional; **400** if omitted: “Select the portfolio that should own this Fixed Deposit.” **FD-MATURITY-VALUE-1 / FD-INTEREST-MATURITY-LOGIC-1:** optional `expected_maturity_value` + `maturity_value_note` for user-confirmed value; auto-computes estimates — compounded maturity uplift vs payout principal + interest fields; sets `maturity_value_source` (`AUTO_ESTIMATE`, `AUTO_PRINCIPAL`, `USER_CONFIRMED`). |
| GET | `/api/v1/fixed-deposits` | **Done** — list includes maturity fields; **FD-HOLDINGS-UX-1:** `resolve_maturity_display()` fills estimates dynamically when stored values are null (legacy rows). **FD-INTEREST-MATURITY-LOGIC-1:** payout FDs return principal as maturity; `estimate_type`, `estimated_total_interest`, `estimated_periodic_interest`. |
| GET | `/api/v1/fixed-deposits/maturity-estimate` | **Done** — query: `principal_amount`, `interest_rate_percent`, `interest_payout_frequency`, `investment_date`, `maturity_date`; returns estimate fields for create/edit preview |
| GET | `/api/v1/fixed-deposits/{id}/detail` | **Done (FD-DETAIL-CALC-1)** — composite detail: estimate summary, `expected_interest_schedule`, actual payments, `financial_year_summary`, `term_totals`, `detailed_calculation`; query `financial_year` or `fy_start`/`fy_end` |

**Create body:** `bank_account_id` required; `portfolio_id` optional (must match bank account when supplied). Bank account must be **ASSIGNED** before create.

**FD response extensions:** `has_opening_cash_movement`, `opening_cash_movement_id`, `portfolio_mismatch_warning` (read-only legacy flag).

**PUT `/fixed-deposits/{id}`:** rejects changes to `principal_amount`, `bank_account_id`, `currency`, `investment_date`, `portfolio_id` when opening movement exists (**400**). Legacy FDs without opening movement remain fully editable.

### FD lifecycle actions (FD-ACC-10A)

| Action | API | When | Bank ledger | Portfolio value | Notes |
|--------|-----|------|-------------|-----------------|-------|
| **Cancel FD** | `POST /api/v1/fixed-deposits/{id}/cancel` | Mistaken ledger-backed FD; no interest/settlement/renewal | `FD_OPENING_REVERSAL` CREDIT | FD principal removed; bank cash restored when included; excluded from summary, holdings, value history, XIRR/TWROR terminal | `status=CANCELLED`; row **not** deleted |
| **Deactivate** | `DELETE /api/v1/fixed-deposits/{id}` | Legacy FD without `FD_OPENING` only | None | FD principal removed (`is_active=false`) | **409** when unreversed `FD_OPENING` — message directs user to Cancel |
| **Settle / Close** | `POST /api/v1/fixed-deposits/{id}/settle` | Real maturity or early closure | `FD_MATURITY_*` / `FD_CLOSURE_*` CREDITs | Principal removed after settlement; bank credited per proceeds | `MATURED_SETTLED` or `CLOSED` — real-world event, not mistake correction |
| **Renew** | `POST /api/v1/fixed-deposits/{id}/renew` | Real rollover at institution | Settlement + payout legs; direct rollover may skip reinvest bank movement | Old FD settled; new FD principal included | Creates `renewal_of` chain |

**Cancel request:** optional `cancellation_date` (default today).

**Cancel rejected (400):** interest payments, settlement, renewal, already cancelled, no unreversed opening movement. **404:** foreign FD.

**Deactivate response (409):** `"This FD has bank ledger movements. Use Cancel FD to reverse the opening debit."`

**Historical PV limitation:** cancelled FD excluded from FD principal series entirely; included bank cash still shows opening debit until reversal date — dip possible between open and cancel. Full correction framework → **FD-ACC-10B**.

**Lifecycle (settle/renew):** `ACTIVE` → `MATURED` (mark-matured) → `MATURED_SETTLED` or `CLOSED` (settle) — **implemented FD-ACC-5**.

---

## Planned (KPulla5 contract — not yet implemented in KPulla6)

### Common error response (target)
```json
{
  "error": "ErrorType",
  "message": "Human readable error message",
  "details": {},
  "timestamp": "2026-05-03T10:00:00Z",
  "path": "/api/v1/resource"
}
```

Query parameters (`portfolio_scope`, `portfolio_id`, `display_currency`, `range`, etc.) remain as documented in KPulla5 until ported.

---

## Indian Mutual Funds

Full design: [mutual-funds.md](./mutual-funds.md).

**Preservation rule:** Stock transaction, holdings, summary, performance, benchmark, FX, and CSV import endpoints remain valid. MF support is additive.

### Implemented: Mutual fund transactions (MF-3)

`POST/PUT /api/v1/transactions` with `"asset_type": "MUTUAL_FUND"` creates/updates mutual fund BUY/SELL rows. Stock requests omit `asset_type` and use the existing payload unchanged.

**Request fields (MF BUY/SELL)**

| Field | Required | Notes |
|-------|----------|-------|
| `asset_type` | Yes | `"MUTUAL_FUND"` |
| `scheme_code` | Yes | AMFI canonical id → `Transaction.asset_symbol` |
| `scheme_name` | Yes | Display metadata; upserts `MutualFundProfile` |
| `folio_number` | Yes | Upserts `Folio` per portfolio + asset |
| `type` | Yes | `BUY` or `SELL` only |
| `investment_date` | Yes | Stored on `MutualFundTransactionDetail` |
| `nav_date` | Yes | Primary valuation date → `Transaction.date` |
| `nav` | No override | Canonical positive exact-date INR cached NAV → `Transaction.price_per_share`; submitted value cannot override cache |
| `units_allotted` | Yes | → `Transaction.quantity` |
| `paid_value` | Yes | Actual cash amount |
| `market_value` | Yes | Reference amount |
| `portfolio_id` | No | Defaults to Default Portfolio |
| `currency` | No | Default `INR` |
| `fees` | No | Default `paid_value - market_value` when omitted; error if negative |
| `fund_house`, `scheme_type`, `scheme_category`, `isin_growth`, `isin_reinvestment`, `direct_or_regular`, `growth_or_idcw` | No | Profile metadata |

**Validation:**
- No external NAV provider calls on create/update/read
- Strict cached NAV on create/update/import (2026-11-24): exact `scheme_code` + `nav_date`, `HistoricalPrice` typed `MUTUAL_FUND`, positive NAV, `currency=INR`. Missing usable cache blocks until explicit refresh supplies that date: transaction `POST`/`PUT` return **400**; CSV row validation retains **200** with `success: false`, `imported_count: 0`, and `errors: [{row, field, message}]` (all-or-nothing). No adjacent-date fallback or date substitution; cached NAV is canonical, not user-overridable. MF transactions must use INR.
- Preserve statement units, fees, market value, and paid value; do not recalculate them to match canonical NAV. `VALUE_MISMATCH` remains a warning. No silent bulk historical rewrite on reads or refresh.
- Only a NAV-changing existing BUY with no linked cash and all statement/cash fields unchanged skips historical settlement backfill. Creates, SELLs, no-op saves, and other edits retain normal cash validation. [Exact cash guard](./cash-ledger.md#nav-only-mf-buy-correction-2026-11-24).
- Atomic create/update: `Transaction` + `MutualFundTransactionDetail` in one transaction
- DELETE hard-deletes transaction; detail cascades; Asset/Profile/Folio retained

**List/create response extensions (MF rows only):** `asset_type`, `scheme_code`, `scheme_name`, `folio_number`, `investment_date`, `nav_date`, `nav`, `units_allotted`, `paid_value`, `market_value`, `nav_verification_status`, optional `nav_verification_message`. Stock rows unchanged (no `asset_type` field).

**`nav_verification_status` (MF-6):**


Transaction responses re-evaluate verification against the current exact-date
database cache. Saved status/message fields remain write-time snapshots; GET
does not update them or transaction values and never calls a NAV provider.
After an explicit NAV refresh, reload the transaction list to see current
verification. A real missing exact-date NAV or mismatch remains visible.


| Status | Meaning |
|--------|---------|
| `VERIFIED` | Cached NAV matches entered NAV (±0.01 INR) and `market_value` matches `nav×units` (±1 INR) |
| `NAV_MISSING` | Historical row has no usable positive exact-date INR cache; new writes are blocked, existing row remains readable |
| `NAV_MISMATCH` | Historical NAV outside cache tolerance; new writes use canonical cache, not an override |
| `VALUE_MISMATCH` | NAV matches cache but `market_value` outside tolerance vs `nav×units` |
| `NOT_VERIFIED` | Default on manual DB rows only |
| `OK` / `WARNING` / `UNCHECKED` | Legacy MF-3 values on older rows |

For transaction `POST`/`PUT`, structural invalid input (missing required fields, non-positive units, negative values, negative computed fees) or missing usable exact-date cached NAV → **400**. CSV row validation failures instead retain the existing **200** `success: false` response above. NAV is backend-resolved, not a manual input authority.

A mutual fund create, edit, delete, or CSV import also checks the dated units of each affected portfolio, scheme, and folio (#107). `POST` and `PUT` return **400** `{detail, code: "insufficient_units", requested, available, date, scope}`. `scope` is `{portfolio_id, scheme_code, folio_number}`. `requested` and `available` are 8-decimal strings. CSV keeps **200** `success: false` and adds those fields to the failing row. An already stored oversold sale remains readable. The failed request does not change units or cash.

**PUT:** Existing MF transactions auto-route to MF handler (or send `asset_type=MUTUAL_FUND`).

### Exact-date NAV lookup

`GET /api/v1/nav/lookup?scheme_code=CODE&nav_date=YYYY-MM-DD` requires
authentication and both query parameters. Reads DB only, with no provider calls
or writes. **200**: `{ "scheme_code": "120503", "nav_date": "2026-11-20", "nav": "123.456789", "status": "available" }`
(illustrative). When no positive exact-date INR MF cache exists, `nav` is `null`
and `status` is `missing` (still **200**). `nav` is a decimal string or null.
Missing/invalid parameters return **400**. See
[transaction API reference](./reference/api-transactions.md#get-navlookup).

### Exact-date missing-NAV fetch (#49)

`POST /api/v1/nav/fetch-missing` (session + CSRF) with body
`{ "scheme_code": "120503", "nav_date": "2026-11-20" }`. Explicit user action only;
normal reads and saves never contact providers. The service
(`market_data/services/missing_nav_fetch.py`) rechecks the cache, claims a
DB-backed in-flight slot (`MutualFundNavFetchState`, unique per scheme/date, 30s
expiry), calls MFAPI for that single day, and caches only one positive INR
`MUTUAL_FUND` row for that date. **200** body: `scheme_code`, `nav_date`,
`outcome` (`cache_hit|fetched|date_unavailable|timeout|provider_failure|in_flight|cooldown`),
`nav` (decimal string or null), `status` (`available|missing`),
`retry_after_seconds`, `failure_category` (equals `outcome` when unsuccessful),
and `attempt_id` (opaque; recorded for unsuccessful attempts and bound to the
user). Unsuccessful attempts start a 60s cooldown; a cache hit wins during
cooldown. Finalization is fenced by the claim token under the state-row lock
(#60): a request whose expired claim was replaced discards its provider
response and returns the current `cache_hit`, `in_flight`, or `cooldown` state
(or `in_flight` with `retry_after_seconds: 1` if the replacement's claim also
lapsed). It never overwrites the replacement's cache row, claim, cooldown, or
attempt evidence, and never issues a new `attempt_id`. The provider call runs
outside any transaction. **400** invalid body, **409** conflicting non-MF price row. No
transaction or cash writes. An unsuccessful `attempt_id` can authorize a
provisional manual BUY or SELL (#50/#51, below). See
[transaction API reference](./reference/api-transactions.md#post-navfetch-missing).

### Provisional mutual-fund BUY (#50)

Manual API exception only; CSV import and bulk refresh stay strict. SELL uses
the same rules since #51 (below).
`POST`/`PUT /api/v1/transactions` (BUY, `asset_type=MUTUAL_FUND`) may send
`provisional_nav`, `provisional_attempt_id`, `confirm_provisional_nav: true`,
`confirm_paid_value: true`, and explicit `fees` (never inferred). The backend
(`transactions/mf_provisional.py`) requires the latest unsuccessful
(`date_unavailable|timeout|provider_failure`) `MutualFundNavFetchState` attempt
for the same scheme/date by the same user, at most 24h old, and no positive
exact-date INR cache; it rechecks under row lock inside the atomic write.
`market_value` is calculated by `finance/mutual_fund_valuation.py` (NAV × units,
half-up 4 dp); client `nav`/`market_value` are ignored. Units, fees, and
`paid_value` are stored as entered; normal cash sufficiency and settlement apply
and the NAV-only correction exception never applies to provisional payloads.
An existing provisional BUY may be edited without a new attempt only while
scheme, NAV date, and provisional NAV are unchanged; once cache exists the write
must use the cache path. The provisional NAV is never written to
`historical_prices` and never feeds fund (NAV-only) metrics.

`POST /api/v1/nav/amount-preview` (session + CSRF) reads the exact-date cache for one scheme and NAV date. It returns the transaction-date market value (NAV × units, half-up to 4 dp) and `difference` = paid value − that market value. BUY names the sign `payment_above_value` or `payment_below_value`. SELL names it `proceeds_above_value` or `proceeds_below_value`. `charge_amount` is present only when that gap is a positive cost the user may classify as charges. `fees_inferred` is false. A missing cache is `status: missing` with no invented value. `statement_conflict` is true when `statement_nav` is more than 0.01 INR from the cache. The preview writes nothing.

A completed `POST` or `PUT` that sends `amount_difference_class` checks that class against this same current cached gap. `tax`, `rounding`, and `unresolved` store a zero fee when `fees` is omitted or zero, and reject a positive fee. `charges` requires an explicit fee equal to the current `charge_amount`. A class that does not match the current gap, including after the cached NAV changes, is **400**. Omitting the class keeps the older rule: omitted `fees` are paid value minus the posted `market_value`. A provisional NAV still requires an entered fee and does not infer one. `PUT` that omits `statement_nav` and `amount_difference_class` keeps the stored values when the scheme and NAV date are unchanged, and clears them when either changes. CSV import does not send the class.

`POST /api/v1/nav/provisional-preview` (session + CSRF) returns the backend
`market_value` for `{scheme_code, nav_date, provisional_nav, units_allotted,
type?, attempt_id | transaction_id}`; for `type=SELL` with `paid_value` and
`fees` (optional `actual_cash_received`) it also returns `calculated_proceeds`,
`tax_withheld`, `tax_released`. **400** ineligible (`code`), **409** cache available.

### Provisional mutual-fund SELL and edits (#51)

A manual MF SELL may carry the same provisional fields and passes the same
attempt-bound eligibility; `confirm_paid_value` confirms `paid_value` is the
actual redemption proceeds. Proceeds/tax reuse `finance.cash.mf_sell_cash_proceeds`
and the existing `TAX_WITHHELD`/`TAX_RELEASED` settlement path; a zero
`paid_value` falls back to units × the stored (provisional) NAV − fees.
Edits keep the transaction id and update linked cash rows in place. Stored
authority is reused only while type, scheme, NAV date, and provisional NAV are
unchanged. A cache-path edit of a provisional row sets `nav_source=PROVIDER_CACHE`
and clears `provisional_*` provenance. Cash-aware MF edits that change linked
cash rows are rechecked for every affected portfolio/currency from the earliest
old or new row date (`transactions/cash_settlement.py`); a negative later
balance returns **409** future impact and rolls back. The NAV-only BUY exception
is unchanged and never applies to provisional payloads or SELLs.

Valuation overlay (`finance/mutual_fund_valuation.py`, adapted from loaded rows by
`portfolios/mf_valuation.py`): for a folio with a provisional
BUY or SELL, the latest observation on or before the valuation date wins, with a provider
NAV on the same date winning; so the provisional per-unit NAV carries from its
date until the next cached NAV. Other folios, portfolios, and users keep the
provider NAV. Same-date conflicting provisional NAVs make the value unavailable
with a warning (never averaged). Holdings rows add `nav_source`
(`PROVISIONAL_USER|MIXED`), `nav_date`, `nav_provisional`; summary adds
`nav_provisional: true` and warnings; value-history points add
`nav_provisional: true` where a provisional NAV contributes. See
[transaction API reference](./reference/api-transactions.md#provisional-mf-buy-50).

Scope and quality contract (#52):

- Summary headline, holdings/allocation, Asset Detail, XIRR terminal value, and
  value history use the same per-folio decision. Today's history point equals the
  headline for the same scope, currency, and components; history is never
  overwritten to force that.
- Only the per-unit NAV is carried. Recorded units, broker cash, pending
  purchases, fixed deposits, bank cash, and cached FX keep their existing rules.
  MF FX conversion keeps its existing NAV-date (headline) and point-date
  (history) policy, applied once.
- A folio whose newest observation is a same-date conflict is unavailable
  (`nav_status: nav_missing`, `latest_nav: null`, `xirr: null`). An older
  provider NAV does not take over until a newer cached NAV exists.
- All scope keeps each portfolio's folio separate. Merged holdings rows report
  `nav_source: MIXED` with `latest_nav: null`; values are summed, never averaged.
- `GET /api/v1/portfolio/holdings` adds top-level `nav_provisional: true` when an
  open row uses a provisional NAV.
- `GET /api/v1/portfolio/performance` (all metrics, with or without benchmark) and
  `GET /api/v1/analytics/performance-metrics` add the warning *"Some portfolio
  values in this range use unverified provisional mutual fund NAVs; results are
  not fully verified."* when a point in the selected range used a provisional
  NAV. Return formulas are unchanged.
- Missing NAV or FX stays `null` in history; reads never call providers or write
  `historical_prices`.

### Provider-only fund analytics and historical NAV review (#53)

Fund NAV performance (`GET /api/v1/analytics/assets/{scheme}/performance-metrics`
and MF subjects of `GET /api/v1/analytics/compare`) reads `historical_prices`
(`MUTUAL_FUND`) only: cumulative, risk, drawdown, monthly/yearly heatmaps,
benchmark pairing, and Compare normalized series. Adding, editing, or deleting
a provisional transaction never changes these blocks or creates fund or benchmark
history. Compare subjects and the direct Asset Detail fund view use the same
provider series. Additive fields:

- `fund_nav_source: "PROVIDER_CACHE"` on the MF payload/subject.
- `personal_metrics.nav_provisional` (bool), plus a `personal_metrics.warnings`
  entry when the selected position includes `PROVISIONAL_USER` rows. Personal
  XIRR formulas are unchanged: recorded payments with open units at the latest
  cached provider NAV.

MF rows from `GET /api/v1/transactions` add `nav_review` (`null` when nothing
needs review), which is computed on read from the exact-date cache:

| `review_class` | Meaning | `reviewable` |
|----------------|---------|--------------|
| `provisional` | `PROVISIONAL_USER`, exact-date cache still missing | `false` |
| `legacy` | `UNKNOWN` (pre-#50) source, cache missing | `false` |
| `missing` | `PROVIDER_CACHE` source, cache no longer present | `false` |
| `cached_discrepancy` | Cache exists and differs from the recorded NAV, or the row is still provisional | `true` |

`cached_nav` and `nav_difference` (cached − recorded) are numbers or `null`.
Neither reads nor NAV refreshes rewrite recorded NAV, units, fees, Paid Value,
provenance, or settlements. A change happens only through an explicit edit, and
no apply endpoint exists. `preview_mf_nav_corrections` emits the same classes
(see [MF review](./mutual-funds.md#historical-correction-preview-read-only)).
The same classes are required reasons on
`GET /api/v1/transactions/review` (#106), together with a conflicting statement
NAV and an unresolved payment difference.

CSV import (`POST /transactions/import-csv` and `/preview-cash`) rejects any
provisional/consent column (`provisional*`, `confirm paid value`, `nav source`,
`attempt id`) with a row-1 `headers` error, even when the cache exists. A row
that fails after parsing (including after confirmed cash-funding deposits) rolls
back the whole batch and returns `200` `success: false` with that row number.

### Scheme lookup (#103)

`GET /api/v1/mutual-funds/schemes?q={search}` reads active `MutualFundProfile` rows. It does not call AMFI, MFAPI, or any other provider, and it does not create a scheme.

The query is trimmed and internal whitespace is collapsed. Fewer than 3 characters, a missing query, or more than 128 characters returns **400** `{"detail": "..."}`. A query with no stored match returns **200** with an empty `results` list.

Ranking is deterministic: exact scheme name, exact scheme code, name prefix, word prefix, name substring, then scheme-code prefix. Equal ranks use the shorter name, then the name, then `scheme_code`. The response contains at most 20 rows. `truncated` is true when more stored matches exist.

Each result is only `scheme_code`, `scheme_name`, `fund_house`, `scheme_type`, `scheme_category`, `direct_or_regular`, and `growth_or_idcw`. Empty stored fields are empty strings. Folio numbers, portfolios, and owners are not included. Inactive assets are omitted. Anonymous requests are rejected.

### Folio suggestions (#104)

`GET /api/v1/mutual-funds/folios?scheme_code={code}&portfolio_id={id}` lists the signed-in user's active folio numbers for that scheme. It does not call a market provider, does not create a folio, and does not move units.

`scheme_code` is required, trimmed, and at most 32 characters. `portfolio_id` is a required positive whole number that fits in a signed 64-bit id (**400** when it does not) and must be that user's active portfolio (**404** otherwise). `portfolio_scope` is **422** `Select one portfolio.` Optional `q` is a case-sensitive prefix of at most 64 characters. A missing scheme returns **200** with an empty `results` list.

The prefix filter and the selected-portfolio rank run in the query before the 20-row cap. The selected portfolio's numbers come first. Matching numbers in the user's other active portfolios follow, ordered by the folio string, portfolio name, and portfolio id. Leading zeros stay in `folio_number`. Each result is only `folio_number`, `portfolio_id`, `portfolio_name`, and `same_portfolio`. Units, aliases, transaction history, and inactive rows are omitted. `truncated` is true only when more matching rows exist. Anonymous requests are rejected.

Selecting a number from another portfolio fills that string on the transaction being entered. The completed write still uses the request's portfolio, scheme, and folio number, so the original holding stays where it is.

### Holdings (`GET /api/v1/portfolio/holdings`) — MF-4 implemented

Response includes **`holdings`** (investment rows only — stocks/MF) and **`allocation`** (Cash-6A: active investment slices plus cash rows). Optional **`warnings`** when cash FX conversion is partial. Optional **`nav_provisional: true`** when an open MF row uses a provisional NAV (#52).

Mutual fund positions appear as additional holding rows (stock rows unchanged — no `asset_type` on stock rows):

| Field | Notes |
|-------|-------|
| `asset_type` | `MUTUAL_FUND` on MF rows only |
| `asset_symbol` / `scheme_code` | AMFI `scheme_code` for MF |
| `scheme_name` | From `MutualFundProfile` |
| `folio_number` | Folio for MF |
| `holding_key` | `{scheme_code}:{folio_number}` |
| `units` | Same as `quantity` (units) for MF |
| `latest_nav` | Cached NAV (MF); stocks keep `latest_price` |
| `latest_price` | Also set to latest NAV on MF rows (backward compatibility) |
| `nav_status` | `ok` \| `nav_missing` (MF); stocks keep `price_status` |
| `nav_source`, `nav_date`, `nav_provisional` | Only when a provisional NAV (#50/#51, BUY or SELL) affects the row: `PROVISIONAL_USER` or `MIXED` (folios merged in all scope) |
| `price_status` | `ok` \| `price_missing`; MF mirrors NAV (`nav_missing` → `price_missing`) |
| `primary_asset_class` | `EQUITY`, `DEBT`, `HYBRID`, `LIQUID`, `COMMODITY`, `OTHER`, `UNKNOWN` (MF-7) |
| `classification_source` | `EXPLICIT`, `INFERRED`, `UNKNOWN` (MF-7) |
| `classification_notes` | Optional inference note (MF-7) |

**Cash allocation rows (Cash-6A)** — in `allocation` only, not in `holdings`:

| Field | Notes |
|-------|-------|
| `asset_type` | `CASH` |
| `asset_symbol` | `Cash EUR`, `Cash INR`, etc. |
| `primary_asset_class` | `CASH` |
| `is_cash` | `true` |
| `native_currency` | Ledger currency |
| `native_balance` | Sum in native currency for scope |
| `current_value` | Display-currency value (backend-computed) |
| `currency` | Requested `display_currency` |

Compare and Asset Metric Sheet must exclude cash rows (`is_cash` / `asset_type=CASH`).

**Grouping (MVP):** one row per `(scheme_code, folio_number)` within resolved portfolio scope. FIFO and oversell per folio group. Valuation: `current_value = remaining units × latest cached NAV` (`HistoricalPrice`, `asset_type=MUTUAL_FUND`). No external NAV provider on read.

### Asset detail — MF-4 implemented

`GET /api/v1/portfolio/assets/{scheme_code}?folio_number={folio}` — MF Metric Sheet with folio-scoped FIFO and transactions (MF fields on transaction rows). Stock route `{asset_symbol}` unchanged for tickers.

- Single folio for scheme: `folio_number` optional.
- Multiple folios: omitting `folio_number` → **400** `folio_number is required when multiple folios exist for this scheme`.
- Unknown folio → **404**.

MF response extensions: `asset_type`, `scheme_code`, `scheme_name`, `folio_number`, `latest_nav`, `nav_status`, `units`, `primary_asset_class`, `classification_source`, optional `classification_notes`.

### Summary and performance — MF-5 implemented

No new endpoints. `GET /api/v1/portfolio/summary` and `GET /api/v1/portfolio/performance` include mutual fund positions when MF transactions exist:

| Area | Behavior |
|------|----------|
| Totals | MF `current_value` = units × latest cached NAV; FIFO invested/realized/unrealized merged into portfolio totals |
| Timeseries | Daily MF value from units × forward-filled historical NAV (`list_mutual_fund_navs_for_schemes`); merged with stock series |
| XIRR | Portfolio: `compute_scope_xirr` (legacy BUY/SELL or cash-aware ledger per `cash_aware_enabled`). Asset-level: stock/MF BUY/SELL unchanged (`calculate_xirr` / `merge_portfolio_xirr`) |
| Performance flows | `cumulative_return` / `twror` external flows use MF `paid_value` on `investment_date` |
| FX | INR MF amounts converted to `portfolio_base` / `display_currency` via cached `FXRate` (7-day fill) |
| Warnings | `Latest cached NAV missing for mutual fund {scheme}` when NAV absent |

Stock-only portfolios: same calculations and response shape (warnings only when MF rows exist). No external NAV provider on read.

### NAV sync — management command + HTTP (MF-2 + MF-9)

| Command / endpoint | Purpose |
|--------------------|---------|
| `sync_mutual_fund_navs` | Incremental NAV sync for active `MutualFundProfile` rows; optional `--scheme-code` |
| `POST /api/v1/nav/refresh` | Manual NAV sync; optional `{ "scheme_codes": [...] }` |
| `sync_market_data` / `POST /api/v1/portfolio/force-sync` | Includes MF NAV sync by default (`--skip-mutual-funds` to opt out) |

Sync calls MFAPI via `AmfiNavProvider` (MF-10); inject mock `http_get` in tests. Holdings/summary/performance/dashboard reads may **not** call NAV providers.

### Planned: Settings (MF-10+)

`PUT /api/v1/settings` — optional `mutual_fund_grouping`: `scheme_and_folio` \| `scheme_only` (aggregates holdings by scheme).


### Executed pending MF redemption (#111)

Authenticated `POST /api/v1/transactions/pending-redemptions` requires an owned `portfolio_id`, selected `scheme_code`/`scheme_name`, `folio_number`, past-or-today `execution_date`, positive known `units`, and `settlement` (`AWAITING` or `RECEIVED`). Awaiting may carry `statement_net_receivable`; received requires `receipt_amount` and `receipt_date`. No NAV, fictitious units, completed transaction or funding deposit is invented. `client_request_id` makes an identical create retry idempotent; conflicting reuse returns 409.

For the owned redemption id, POST `receipt-preview` then `receipt` with the reviewed `revision` and `client_request_id`. POST `verification-preview` then `verify` with its revision and request id to confirm the exact-date cached NAV. Classification and fees follow the existing backend amount preview when proceeds differ. Receipt cash is not credited again on verification, and verified NAV alone does not invent an actual receipt. Missing NAV/proceeds remain null. All writes are atomic; stale/conflicting confirmations return 409.

POST `correct` with `revision`, source-backed `reason`, and corrected `units` and/or `execution_date` (optional awaiting `statement_net_receivable`). It preserves actual receipt cash and identity, rejects verified-sale edits and rechecks the full dated folio. The review response exposes `pending_redemption`, settlement/receipt identity, `obligated_cost`, and append-only `audit_history`. Complete sales cannot be changed through the generic transaction editor. No read endpoint fetches market data.


### Pending receivable valuation and qualifiers (#112)

The portfolio summary optionally exposes `pending_valuation`: `value`, `status` (`supported`, `estimated`, `unavailable`), `estimated`, `unavailable`, and `items` with redemption/portfolio identity, native `amount`, `display_value`, `basis`, `as_of`, execution and receipt dates. `basis` is `statement_net`, `cached_nav_estimate`, or `unavailable`. A missing value is null. A pending basis is not a verified transaction NAV.

While a redemption still lacks completed details, summary Realized P/L, Total P/L and XIRR are unavailable, with `profit_status: partial` and a separately disclosed `known_realized_pl`. After actual receipt, `items` can be empty while `profit_status` remains `partial`: the cash is received, but final transaction verification is still required. Remaining holdings continue to report their own supported values. A required unknown receivable makes Current Value unavailable; it does not invent a zero or misclassify missing valuation as missing FX. Pending allocation exposes a null value when unsupported and retains the existing FX flag for actual FX gaps.

Dated value/performance points and allocation-history observations optionally include `pending_valuation_status`. Pending amounts appear in their own allocation field; receipt ends their half-open execution-to-receipt interval. A bounded range still includes an opening receivable. A missing essential amount leaves the affected value null. Unverified redemption return dates and affected portfolio Metric Sheet totals remain unavailable rather than presenting a fabricated loss/gain. Earlier supported observations and provider-only fund metrics are retained. Portfolio `performance_panels.points` retain dated `pending_valuation_status`, `estimated`, and a human-readable `qualifier` whenever proceeds are outstanding; receipt removes that dated qualifier from subsequent observations. Outstanding cash-backed purchases add `estimated: true`, `pending_valuation_status: "estimated"`, and `qualifier: "Estimated pending investment value"` on their dated panel observations when no redemption qualifier applies. Dated redemption FX uses a bounded bulk cache read per series, including unavailable rates. The API does no live market reads.


### Stock catalog search and identity (#113)

Authenticated `GET /api/v1/stocks/search?q=Uni` searches active stored stocks/ETFs, with a 128-character query bound, bounded scan and at most 20 results. Below three characters it accepts only an exact known ticker. Ranking prefers exact identity, company/alias prefixes, word prefixes and weaker substring matches, with owned history breaking comparable matches. Responses expose `asset_id`, `company_name`, `symbol`, `currency`, `listing`, `asset_type` and a truncation flag. Missing listing metadata is not invented. Search never calls a live provider.

New stock-form writes send `stock_asset_id` for the explicitly selected stored identity. The symbol must match; identity substitution is refused. Alternatively `stock_manual_identity` carries statement `company_name`, three-letter `currency`, `listing` and a nonempty `reason`. It creates a private `StockTransactionIdentity` linked to the transaction, not a catalog asset. The response exposes `stock_identity`; required manual identity review is owned/scoped through the existing transaction-review API. Older completed stock API writes without this additive identity contract remain supported.


### Stock price plausibility (#114)

Authenticated `POST /api/v1/transactions/stock-price/preview` takes `stock_asset_id` (or null for manual identity), `date`, `price_per_share`, `currency` and `stock_session` (`REGULAR`, `EXTENDED`, `UNKNOWN`). It is a read-only cache check. Stock writes accept the same additive session field beside the explicit identity contract and recompute the comparison atomically; the preview is not write authority.

The optional transaction response `stock_price_check` contains `status` (`within_range`, `price_mismatch`, `unavailable`), a stable reason, the original `recorded_price`, reference identity/metadata and OHLC source/fetch time, plus a revision for later review. The cached reference must match listing, currency, exact date/session, provider symbol and `TRADE_DATE_UNADJUSTED` basis. Open/Close provide context; only inclusive Low–High bounds the per-share comparison. Missing or incompatible evidence is unavailable, not a pass or mismatch. No implicit FX conversion or quantity multiplication is permitted.

A required mismatch/unavailable reason appears once per transaction alongside other unresolved reasons in the owned/scoped review query. Warnings do not relax structural cash/unit/ownership validation and do not null supported stock math. Old completed API writes without the additive selection contract remain compatible; existing records are not automatically asserted verified. Neither this cache nor the checker changes split-adjusted valuation close semantics.

### Explicit stock reference fetch and statement exception (#115)

`POST /api/v1/transactions/stock-price/fetch` accepts `stock_asset_id` and `date`.
It fetches only on this explicit action, with a leased instrument/date claim and
60-second retry cooldown. Outcomes include fetched, date_unavailable,
provider_failure, in_flight, cooldown and superseded. Fetching does not modify
transactions. Yahoo OHLC retains SPLIT_ADJUSTED provenance and cannot establish
an unadjusted statement-price match. Missing or incompatible evidence stays
Verification unavailable.

`POST /api/v1/transactions/{id}/stock-price/exception` requires the current price
check revision and a nonblank reason. It returns Reviewed exception, retains the
comparison, actor and timestamp in an audit record, and preserves execution price.
Stale revisions return 409; other users' transactions return 404. Other unresolved
reasons (including private instrument identity) remain in the review count.

Allocation-history unavailable points retain an explicit `pending` bucket with
null `value` and `percentage` when pending proceeds cannot be valued (#117).
This preserves the temporary reporting category without fabricating a zero or
complete allocation. The preview formats only backend-supplied percentages.
