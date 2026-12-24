# API Contracts Index — KPulla6

**Purpose:** Thin lookup table linking endpoints → frontend client → tests → key response/error shapes. **Not** a duplicate of [api-design.md](./api-design.md) — follow detail links for full request/response specs.

**Base URL:** `/api/v1` · **Auth:** session required except health/auth csrf/login/register.

**Product rules:** [product-rules.md](./product-rules.md)

---

## Shared error and warning shapes

| Shape | HTTP | Fields | Used by |
|-------|------|--------|---------|
| **Insufficient cash (shortfall)** | 400 | `detail`, `required`, `available`, `shortfall`, `currency` | Cash-aware BUY, withdrawal, transfer source, bulk apply |
| **Future cash impact** | 409 | `detail`, `currency`, `earliest_negative_date`, `lowest_balance`, `affected_entries[]` (`id`, `date`, `entry_type`, `amount`, …) | `PUT`/`DELETE` `/cash/ledger/{id}`, `PUT`/`DELETE` `/transactions/{id}` when settlement sync breaks future balance; `PUT`/`PATCH` `/fixed-deposit-interest-payments/{id}` when a correction would underfund a later bank movement (#64) |
| **Protected cash row** | 409 | `detail` (linked/system entry) | Manual edit/delete of settlement or transfer legs |
| **Missing FX** | 200 + warnings | `fx_status: "fx_unavailable"`, `warnings[]` (summary/performance/holdings) | Display currency ≠ native; partial cash conversion |
| **Missing NAV (MF)** | 200 + warnings | NAV freshness / missing messages in `warnings[]` | Asset/portfolio Metric Sheet, holdings |
| **Split price warning** | 200 + warnings | Split-date valuation warning in `warnings[]` | Metric Sheet when cached prices likely raw nominal |
| **CSV row errors** | 400 | Row-level error list; import all-or-nothing | `POST /transactions/import-csv` |
| **CSV cash preview block** | 409 | Preview body + shortfall rows | Import without `create_cash_deposits` + confirm |
| **Auth / ownership** | 401 / 403 / 404 | `detail` | All scoped endpoints; foreign portfolio/ledger row |

Detail: [api-design.md](./api-design.md) — transactions cash-aware errors, Cash-4D future impact, Cash-5 CSV preview.

---

## Portfolio

| Method | Endpoint | Purpose | Frontend | Key 200 blocks | Errors / warnings | Backend tests | Frontend tests |
|--------|----------|---------|----------|----------------|-------------------|---------------|----------------|
| GET | `/portfolio/summary` | FIFO headline metrics, optional timeseries, cash-inclusive `current_value`, realized income and recorded costs | `fetchDashboardSummary` | `total_invested`, `current_value`, `realized_pl`, `unrealized_pl`, `realized_breakdown`, `xirr`, `timeseries[]`, optional `cash_summary`, `cash_accounts[]`, `warnings[]` | 422 scope; 404 portfolio; `fx_status`, cash FX warnings, partial or unconverted income, costs, or refunds | `test_portfolio_summary_api.py`, `test_portfolio_cash_accounts_api.py`, `test_realized_income_98.py`, `test_realized_charges_99.py` | `Dashboard.test.jsx`, `api.test.js` |
| GET | `/portfolio/performance` | Value / cumulative return / TWROR series; optional benchmark | `fetchPortfolioPerformance` | `metric`, `range`, `points[]`, optional `benchmark`, `warnings[]` | 422 benchmark; missing index warnings | `test_portfolio_performance_api.py` | `Dashboard.test.jsx`, `api.test.js` |
| GET | `/portfolio/dashboard-valuation-pair` | Opt-in saved Summary + default 1Y Value History; optional Metric Sheet, Allocation History, Known Net Contributions, reconciliation, and transaction-review groups; miss falls back | `fetchDashboardValuationPair` | `status`, `freshness`, `version`, `summary`, `performance`, optional `metric_sheet`, `allocation_history`, `net_contributions`, `reconciliation`, `transaction_review` | 404 when flag off; `{status: unavailable}` on miss, uncovered change, untracked fingerprint gap, rollover, or disabled serving; a group miss or group-only coverage change does not hide the pair | `test_saved_dashboard_pair_167.py`, `test_saved_dashboard_pair_168.py`, `test_saved_dashboard_pair_169.py`, `test_saved_dashboard_default_170.py` | `Dashboard.savedPair.test.jsx`, `api.test.js` |
| GET | `/portfolio/dashboard-linked-range` | Opt-in saved Value History and linked Metric Sheet for one supported daily range; miss falls back | `fetchDashboardLinkedRange` | `status`, `freshness`, `version`, `range`, `performance`, `metric_sheet` | 404 when flag off; `{status: unavailable}` on miss, unsupported range, benchmark, uncovered change, or coverage mismatch | `test_saved_dashboard_linked_171.py` | `Dashboard.savedPair.test.jsx`, `api.test.js` |
| POST | `/portfolio/dashboard-valuation-pair/check` | Version-aware saved-pair check; never builds or enqueues; optional daily dated patch only when the held retained base still matches the stamped owner, scope, membership, and currency | `checkDashboardValuationPair` | `status`, `freshness`, `version`, `held_version`, `replaced`, optional groups, optional `linked_range`, optional `delivery` and `performance_patch` | 404 when flag off; `{status: unavailable}` on miss; a linked-range miss does not hide the pair; unsafe or missing bases return the full payload | `test_saved_dashboard_pair_168.py`, `test_saved_dashboard_pair_169.py`, `test_saved_dashboard_linked_171.py`, `test_saved_dashboard_patch_172.py` | `Dashboard.savedPair.test.jsx`, `api.test.js`, `savedDashboardPatch.test.js` |
| POST | `/portfolio/dashboard-valuation-pair/retry` | Explicit retry of failed saved-pair refresh | — | `status` | 404 when flag off; `{status: unavailable}` when nothing failed | `test_saved_dashboard_pair_168.py` | — |
| GET | `/portfolio/holdings` | Holdings table + allocation (includes cash) | `fetchHoldings` | `holdings[]`, `allocation[]`, `warnings[]`, per-row `price_status`, `fx_status` | Oversell warnings; price/FX missing | `test_holdings_api.py` | `Assets.test.jsx`, `api.test.js` |

Detail: [api-design.md § Phase 9–10](./api-design.md), holdings § MF-4.

---

## Analytics (Quantitative Statistics / Metric Sheet)

| Method | Endpoint | Purpose | Frontend | Key 200 blocks | Errors / warnings | Backend tests | Frontend tests |
|--------|----------|---------|----------|----------------|-------------------|---------------|----------------|
| GET | `/analytics/performance-metrics` | Portfolio Metric Sheet | `getPortfolioMetricSheet` | `metrics`, `periodic_returns`, `drawdown_periods`, `drawdown_series`, `warnings[]`; `metrics.return.xirr_scope: "full_scope"` | Benchmark null metrics; split/NAV/FX warnings | `test_analytics_performance_metrics_api.py` | `Dashboard.test.jsx`, `metricSheet/*.test.*`, `api.test.js` |
| GET | `/analytics/assets/{asset_symbol}/performance-metrics` | Asset Metric Sheet | `getAssetMetricSheet` | Same block shape per asset; MF: `folio_number` query | 404 asset; split price warning | `test_analytics_asset_metrics_api.py`, `test_analytics_split_metrics_api.py` | `AssetDetail.test.jsx`, `metricSheet.test.jsx` |
| GET | `/analytics/compare` | Two-asset Metric Sheet compare | `getCompareMetricSheet` | `subjects[]`, `normalized_series`, per-subject metrics, `warnings[]` | Subject alignment; common-date window | `test_analytics_compare_api.py` | `Compare.test.jsx`, `api.test.js` |

Detail: [api-design.md § analytics](./api-design.md), [architecture.md § Metric Sheet](./architecture.md).

---

## Cash

| Method | Endpoint | Purpose | Frontend | Key 200/201 blocks | Errors / warnings | Backend tests | Frontend tests |
|--------|----------|---------|----------|-------------------|-------------------|---------------|----------------|
| GET | `/cash/balances` | Native-currency balances | `fetchCashBalances` | `balances[]` (`currency`, `balance`) | 404 scope | `test_cash_api.py` | `Cash.test.jsx`, `api.test.js` |
| GET | `/cash/overview` | Broker + bank cash rows and account list (read-only) | `fetchCashOverview` | `rows[]`, `accounts[]`, `totals`, `warnings` | 404 scope | `test_cash_overview_api.py`, `test_portfolio_cash_accounts_api.py` | `Cash.test.jsx`, `api.test.js` |
| GET | `/cash/ledger` | Paginated ledger | `fetchCashLedger` | `items[]` incl. `details`, `total`, `page` | 404 scope | `test_cash_api.py` | `Cash.test.jsx` |
| POST | `/cash/deposits` | Manual deposit | `createCashDeposit` | Single ledger item | 400 validation | `test_cash_api.py` | `Cash.test.jsx`, `api.test.js` |
| POST | `/cash/withdrawals` | Manual withdrawal | `createCashWithdrawal` | Single ledger item | **400 shortfall** | `test_cash_api.py` | `Cash.test.jsx` |
| PUT | `/cash/ledger/{id}` | Edit manual row | `updateCashLedgerEntry` | Updated item | **409** future impact / protected | `test_cash_api.py` | `Cash.test.jsx` |
| DELETE | `/cash/ledger/{id}` | Delete manual row | `deleteCashLedgerEntry` | 204 | **409** future impact / protected | `test_cash_api.py` | `Cash.test.jsx` |
| POST | `/cash/transfers` | Same- or cross-currency transfer | `createCashTransfer` | `transfer_group_id`, `source_*`, `target_*`, `implied_rate`, `entries[]` | **400 shortfall**; **409** future impact on source | `test_cash_api.py` | `Cash.test.jsx`, `api.test.js` |
| GET/POST | `/cash/broker-savings-transfers` | Same-currency broker to linked savings (#87) | `fetchBrokerSavingsTransfers`, `createBrokerSavingsTransfer` | `identity`, `legs[]`, `savings_credit`, `replayed` on write | **400** ineligible account, currency, future date, or shortfall; **409** future impact, `idempotency_conflict`, or an already claimed deposit; replay **200** | `test_broker_savings_transfer_api.py`, `test_savings_statement_import_api.py` | `BrokerSavingsTransferModal.test.jsx`, `api.test.js` |
| GET | `/cash/broker-savings-transfers/{id}` | Inspect one pair | — | same identity payload | **404** | `test_broker_savings_transfer_api.py` | — |
| POST | `/cash/bulk-entries/preview` | Schedule preview | `previewCashBulkEntries` | `entries[]`, `total_by_currency`, `warnings[]` | 400 schedule invalid | `test_cash_bulk_entries_api.py` | `Cash.test.jsx` |
| POST | `/cash/bulk-entries/apply` | Confirmed bulk write | `applyCashBulkEntries` | `created_count`, `skipped_existing_count`, `created_entries[]` | 400 negative balance preview | `test_cash_bulk_entries_api.py` | `Cash.test.jsx` |
| POST | `/cash/ledger/{id}/reverse` | Reverse manual broker entry (CASH-CORR-1A) | `reverseCashLedgerEntry` | Reversal entry + audit link | 400/409 ineligible | `test_cash_ledger_reversals_api.py` | `Cash.test.jsx` |

**Removed:** `POST /cash/backfill-preview`, `POST /cash/backfill-apply`.

**Diagnostics (management command):** `cash_overview_diagnostics` — read-only broker/bank summary (CASH-UNIFY-4A). Not a REST endpoint.

Detail: [api-design.md § Cash API](./api-design.md).

---

## Bank accounts (debt / bank ledger)

| Method | Endpoint | Purpose | Frontend | Key blocks | Errors | Backend tests | Frontend tests |
|--------|----------|---------|----------|------------|--------|---------------|----------------|
| GET/PUT | `/bank-accounts` | List / update incl. `portfolio_id` link | `fetchBankAccounts`, `updateBankAccount` | `portfolio_id`, `portfolio_assignment_status`, balances | 400 portfolio conflict | `test_bank_accounts_api.py` | `BankAccountManagement.test.jsx` |
| GET | `/bank-accounts/{id}/balance` | Ledger balance (optional `as_of`) | `fetchBankAccountBalance` | `current_balance`, `as_of_date` | 404 | `test_bank_accounts_api.py` | `FixedDeposits.test.jsx` |
| POST | `/savings-statement-import/preview` | Review a savings statement (#90) | `previewSavingsStatementImport` | `proposal_id`, `rows[]`, `can_apply`, `posted: false` | **400** file or account; **404** not owned; **409** currency | `test_savings_statement_import_api.py` | `SavingsStatementImportModal.test.jsx`, `api.test.js` |
| POST | `/savings-statement-import/apply` | Post the reviewed rows | `applySavingsStatementImport` | `created_movement_ids`, `replayed`, `posted` | **409** stale, binding, currency, blocked | `test_savings_statement_import_api.py` | `SavingsStatementImportModal.test.jsx`, `api.test.js` |
| GET | `/savings-statement-import/observations` | Applied deposits with no broker link | `listUnlinkedSavingsDeposits` | `rows[]` with `observation_id` and `broker_candidates` | **404** not owned | `test_savings_statement_import_api.py` | `SavingsStatementImportModal.test.jsx`, `api.test.js` |
| POST | `/savings-statement-import/broker-links` | Link one deposit to one outgoing broker transfer | `linkSavingsStatementBrokerTransfer` | `link_id`, `posted: false`, `created_movement_ids: []` | **409** wrong account, broker counterpart, already linked, or `both_already_posted` | `test_savings_statement_import_api.py` | `SavingsStatementImportModal.test.jsx`, `api.test.js` |

**Link/delink:** `PUT` `portfolio_id` set or `null` — inclusion only; no `CashMovement` created (CASH-UNIFY-4).

Detail: [api-design.md § Bank accounts](./api-design.md), [fixed-deposits-accounting.md](./fixed-deposits-accounting.md).

---

## Reports (FD tax)

| Method | Endpoint | Purpose | Frontend | Key blocks | Errors | Backend tests | Frontend tests |
|--------|----------|---------|----------|------------|--------|---------------|----------------|
| GET | `/reports/fixed-deposit-interest` | FD interest/tax JSON report | `fetchFixedDepositInterestReport` | `rows`, `totals`, `grouped_totals`, `warnings` | 400 bad `group_by` | `test_fixed_deposit_interest_report_api.py` | `FixedDepositInterestReport.test.jsx` |
| GET | `/reports/fixed-deposit-interest/export.csv` | CSV export (detail rows) | `exportFixedDepositInterestReportCsv` | `text/csv` attachment | same filters as JSON | same | same |

Read-only. Not tax advice. No accounting side effects.

Detail: [api-design.md § FD interest report](./api-design.md), [fixed-deposits.md](./fixed-deposits.md).

---

## Transactions

| Method | Endpoint | Purpose | Frontend | Key 200/201 blocks | Errors / warnings | Backend tests | Frontend tests |
|--------|----------|---------|----------|-------------------|-------------------|---------------|----------------|
| GET | `/transactions` | Paginated list + filters | `fetchTransactions` | `items[]`, `total`, `page`, `pages` | 422 scope; filter 400 | `test_transactions_api.py`, `test_transaction_filters_api.py` | `Transactions.test.jsx` |
| GET | `/mutual-funds/schemes` | Stored scheme name search (#103) | `searchMutualFundSchemes` | `query`, `results[]` (`scheme_code`, `scheme_name`, plan/option fields), `truncated` | **400** under 3 or over 128 characters; anonymous rejected; no provider; no folio | `test_mutual_fund_scheme_search.py` | `TransactionModal.test.jsx`, `api.test.js` |
| GET | `/mutual-funds/folios` | Owned folio numbers for one scheme (#104) | `listOwnedMutualFundFolios` | `scheme_code`, `portfolio_id`, `query`, `results[]` (`folio_number`, `portfolio_id`, `portfolio_name`, `same_portfolio`), `truncated` | **400** bad scheme, portfolio, or prefix; **404** not owned or inactive; **422** `portfolio_scope`; anonymous rejected; no units or other users | `test_mutual_fund_folio_suggestions.py` | `TransactionModal.test.jsx`, `api.test.js` |
| POST | `/transactions` | Create stock/MF | `createTransaction` | Transaction object incl. optional SELL `actual_cash_received`, `settlement_note` | **400 shortfall** (cash-aware BUY); SELL actual above proceeds creates `TAX_RELEASED`; **400** `security_migration_import_only` for `SECURITY_DELIVERY` or `SECURITY_RECEIPT` | `test_transactions_api.py`, `test_cash_aware_transactions_api.py`, `test_cash_sell_tax_withheld.py`, `test_security_migration_public_posting.py` | `TransactionModal.test.jsx` |
| PUT | `/transactions/{id}` | Full update | `updateTransaction` | Transaction object | **400 shortfall**; **400** `security_migration_import_only` for a security migration type; **409** future impact; **409** `broker_import_locked` for an applied broker trade (#88) | same | `TransactionModal.test.jsx` |
| DELETE | `/transactions/{id}` | Hard delete | `deleteTransaction` | 204 | **409** future impact; **409** `broker_import_locked` for an applied broker trade (#88) | same | `TransactionModal.test.jsx` |
| POST | `/transactions/import-csv` | CSV import | `importTransactionsCsv` | `success`, `imported_count` | Ordinary row errors stay `success: false`; **400** `security_migration_import_only` for `SECURITY_DELIVERY` or `SECURITY_RECEIPT`; cash 409 without confirm | `test_csv_import_api.py`, `test_mutual_fund_csv_import.py`, `test_security_migration_public_posting.py` | `Transactions.test.jsx` |
| POST | `/transactions/import-csv/preview-cash` | Cash shortfall preview | `previewCsvImportCash` | Preview rows, shortfalls | No writes; **400** `security_migration_import_only` for a security migration action | `test_csv_import_cash_preview.py`, `test_security_migration_public_posting.py` | `Transactions.test.jsx` |
| POST | `/transactions/broker-stock-import/preview` | Native broker stock, cash, and corporate-action preview (#88, #89, #91) | `previewBrokerStockImport` | `posted: false`, `rows[]` with `source_action`, `needs_migration_choice`, `migration_counterpart`, `can_apply`, `proposal_id` | **400** file, portfolio, or migration pair; **404** not owned; preview writes no trade | `test_broker_stock_import_api.py`, `test_broker_corporate_actions_api.py` | `BrokerStockImportModal.test.jsx` |
| POST | `/transactions/broker-stock-import/apply` | Apply that preview | `applyBrokerStockImport` | `created_transaction_ids`, `created_ledger_entry_ids`, `replayed` | **409** stale, binding, blocked, cash, oversell, or identity conflict; replay **200**; a posted-event cancellation writes nothing and does not create an offsetting sell | `test_broker_stock_import_api.py`, `test_broker_corporate_actions_api.py` | `BrokerStockImportModal.test.jsx` |
| GET | `/transactions/broker-stock-import/transfer-components` | List owned posted unmatched transfer movements (#89) | `listUnmatchedBrokerTransfers` | `rows[]` with id, account, date, reference, signed amount, currency | **400** missing portfolio; **404** not owned; no writes; no other user's rows | `test_broker_stock_import_api.py` | `BrokerStockImportModal.test.jsx` |
| POST | `/transactions/broker-stock-import/transfer-links` | Link one imported transfer out to one transfer in (#89) | `linkBrokerTransferComponents` | `link_id`, `replayed`, `posted: false` | **409** role, amount, or already linked; **404** not owned; no new cash | `test_broker_stock_import_api.py` | `BrokerStockImportModal.test.jsx` |
| GET | `/statement-corrections/candidates` | List records the user can choose (#94) | `fetchStatementCorrectionCandidates` | estimates, posted sources, retained deposits, trades; label includes date, amount or units, reference, and id | **400** missing portfolio; **404** not owned; no statement line | `test_statement_correction_api.py` | `StatementCorrectionModal.test.jsx` |
| POST | `/statement-corrections/preview` | Review one source-backed historical correction (#94) | `previewStatementCorrection` | `posted: false`, `rows[]` with effect, source identity, before/after, cash and quantity effects, `can_apply` | **400** missing reason or portfolio; **404** not owned; preview writes nothing; reused funding source blocks the row | `test_statement_correction_api.py` | `StatementCorrectionModal.test.jsx` |
| POST | `/statement-corrections/apply` | Apply that revision | `applyStatementCorrection` | `replayed`, `posted`, row report | **409** stale, binding, blocked, cash, savings, oversell, chronology disagreement, or identity; replay **200** writes nothing | `test_statement_correction_api.py`, `test_statement_correction_concurrency_pg.py` | `StatementCorrectionModal.test.jsx` |
| GET | `/statement-corrections/{id}` | Read the stored report and applied effects | — | `effects[]` with source identity, before, after, `recorded_at` | **404** not owned | `test_statement_correction_api.py` | — |

Detail: [api-design.md § Transactions](./api-design.md), CSV § Cash-5.

---

## Portfolios and settings

| Method | Endpoint | Purpose | Frontend | Key blocks | Errors | Backend tests | Frontend tests |
|--------|----------|---------|----------|------------|--------|---------------|----------------|
| GET | `/portfolios` | List active portfolios | `fetchPortfolios` | Array incl. `cash_aware_enabled` | — | `test_portfolios_api.py` | `portfolioContext.test.jsx`, `Settings.test.jsx` |
| POST | `/portfolios` | Create portfolio | `createPortfolio` | Portfolio object | 400 max active | `test_portfolios_api.py` | `Settings.test.jsx` |
| PUT | `/portfolios/{id}` | Update incl. cash-aware enable | `updatePortfolio` | Portfolio object | 404; cannot deactivate default | `test_portfolios_api.py` | `Settings.test.jsx`, `CashAwarePortfolioStatus.test.jsx` |
| DELETE | `/portfolios/{id}` | Soft deactivate | `deletePortfolio` | 200 | 400 default | `test_portfolios_api.py` | `Settings.test.jsx` |
| GET | `/settings` | App settings | `getSettings` | `display_currency`, `tax_rate_percentage`, `dashboard_default_scope`, `dashboard_default_portfolio_id` | — | `test_settings_api.py`, `test_dashboard_default_settings_174.py` | `Settings.test.jsx`, `portfolioContext.test.jsx`, `dashboardDefault.integration.test.jsx` |
| PUT | `/settings` | Partial update settings | `updateSettings` | Same as GET | 400 bad currency, omitted scope with a Portfolio id, or other default-field combinations; 404 ineligible Dashboard Portfolio | `test_settings_api.py`, `test_dashboard_default_settings_174.py` | `Settings.test.jsx`, `dashboardDefault.integration.test.jsx` |

Detail: [api-design.md § Settings & Portfolios](./api-design.md).

---

## Quick detail links

| Topic | Section in api-design.md |
|-------|--------------------------|
| Implemented Endpoint Index (compact table) | Top of [api-design.md](./api-design.md) |
| Summary cash + XIRR tables | Phase 9 — `/portfolio/summary` |
| Performance metrics + range | Phase 10 — `/portfolio/performance` |
| Metric Sheet query params | Analytics — common query parameters |
| Transfer request/response (8A/8B) | Cash — `POST /cash/transfers` |
| Future impact 409 (cash ledger) | Cash-4D — `PUT`/`DELETE /cash/ledger/{id}` |
| Broker ledger reversal (CORR-1A) | Cash — `POST /cash/ledger/{id}/reverse` |
| Cash overview (unified read) | Cash — `GET /cash/overview` |
| FD interest/tax report + CSV | Reports — `/reports/fixed-deposit-interest` |
| Bank account portfolio link | Bank accounts — `PUT /bank-accounts/{id}` `portfolio_id` |
