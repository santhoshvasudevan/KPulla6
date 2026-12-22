# Saved Dashboard refresh inventory and storage contract

**Status:** Ready for maintainer review. This page is **not approved**. Maintainer sign-off is required to close [issue #166](https://github.com/santhoshvasudevan/KPulla6/issues/166). Closing that ticket does not authorize schema, application code, migrations, staging, hosted writes, or rollout. Separate explicit code, schema, and staging authorization remains required.

**Parent spec:** [issue #164](https://github.com/santhoshvasudevan/KPulla6/issues/164) (specification approved; execution separate).

**Audit snapshot:** `DBoptim` at `5203e582b0fe447f99ee018410d2da8d69aa539d`. Source inspection only. This audit did not run writers, connect to a database, or measure saved readiness, parity, or performance.

**Related:** [Dashboard read paths](./dashboard-read-paths.md) · [Dashboard data provenance](./dashboard-data-provenance.md) · [Dashboard default-fetch scheduling](./dashboard-default-fetch-scheduling.md) · [product rules](../product-rules.md) · [cash ledger](../cash-ledger.md)

Saved Dashboard reports are unimplemented. Current Dashboard GET APIs calculate when the request arrives. There is no `dashboard_report_set` store, no source-revision table, and no invalidation hook on any writer. Invalidation must not be assumed to exist. Until a later implementation ticket covers every active writer that can stale a group, that group stays on independent reads.

This page separates:

- **Established product rules** already enforced by current calculators and writers.
- **Proposals** for a later Django-owned store. Those proposals are review material, not a schema decision.

---

## 1. Default Dashboard groups and current read inputs

Spec #164 proposes preparing the signed-in user's **saved default resolved Portfolio selection and display currency**. That saved-selection identity is a proposal. Current source does not persist Portfolio selection.

**Current UI selection.** `frontend/src/App.jsx` mounts one `PortfolioProvider` from `frontend/src/portfolioContext.jsx`. That provider keeps selection in React state only. The initial mode is `initialSelection?.mode || 'all'`, so a fresh document starts on virtual All Portfolios. `selectPortfolio`, `selectAllPortfolios`, and `applyPortfolioViewSelection` update that in-memory state. No `localStorage`, `sessionStorage`, cookie, or settings field stores the selected Portfolio. A reload returns to All Portfolios unless a caller passes `initialSelection`. If `reloadPortfolios` finds the selected Portfolio missing or inactive, it falls back to All Portfolios in memory.

**Persisted display currency.** The same provider loads `GET /api/v1/settings` through `getSettings`. `settings_app.views.SettingsView.get` calls `get_settings`, which can `get_or_create` the owner's `AppSettings` row. Display currency then stays in `selectedDisplayCurrency`. `setDisplayCurrency` persists a change with `PUT /api/v1/settings`. Selecting a real Portfolio can also persist currency: `selectPortfolio` calls `displayCurrencyForPortfolio` and, when the Portfolio `base_currency` is a supported display currency different from the current selection, awaits `setDisplayCurrency`. All Portfolios does not force that switch.

**Missing persistence seam.** Spec #164 needs a server-resolved saved default Portfolio selection. Current source has persisted display currency and an in-memory UI selection. There is no saved-default Portfolio field, API, or membership snapshot for that later identity. Until that seam exists, a later saved store cannot treat the current UI selection as a durable default. Independent reads remain the fallback.

The current Dashboard report defaults are `metric=value`, `timeRange=1Y`, and `allocationHistoryRange=ALL` in `frontend/src/pages/Dashboard.jsx`. Spec #164 prepares Summary, default 1Y Value History, default 1Y Metric Sheet, default ALL Allocation History, Known Net Contributions, and the reconciliation and transaction-review inputs to Portfolio Health. Session, settings, and benchmark-choice reads stay live.

| Group | Dashboard request | Current calculator | Inputs that can stale the group |
|---|---|---|---|
| Summary | `GET /api/v1/portfolio/summary` via `PortfolioSummaryView` | `build_portfolio_summary` | Transactions, pending purchases/redemptions, broker cash, bank cash, Fixed Deposits, cached prices/NAV/bond prices, cached FX, `Asset.primary_asset_class`, valuation date `current_date()`, membership, display currency. `market_data_last_sync_at` is read from `AppSettings.objects.values_list("last_sync_timestamp").first()`, not from the signed-in user's settings row. |
| Value History | `GET /api/v1/portfolio/performance` | `build_portfolio_performance`; terminal value may call `_align_terminal_value_with_summary` / `compute_scope_current_value` | Same valuation inputs as Summary for the selected metric and range. Default is `metric=value` and `range=1Y`. Cumulative return and TWROR stay optional live choices. |
| Metric Sheet | `GET /api/v1/analytics/performance-metrics` | `build_portfolio_performance_metrics` | Daily cash-flow-adjusted values, pending redemptions, cached market/FX, optional cached benchmark INDEX rows, membership, display currency, valuation date. Default range is 1Y. |
| Allocation History | `GET /api/v1/portfolio/allocation-history` | `build_allocation_history` | Holdings, cash, FDs, pending amounts, cached prices/NAV/FX, `Asset.primary_asset_class`. Default range is ALL. `PersonalFundCategory` is not the allocation class. |
| Known Net Contributions | `GET /api/v1/portfolio/net-contributions` | `build_net_contributions_report` | External broker cash, classified bank cash, savings-funding decisions, internal-transfer claims, historical FX, coverage qualifiers. |
| Reconciliation | `GET /api/v1/portfolio/reconciliation-report` | `build_reconciliation_report` | Ledger, bank movements, transfer groups, bank accounts, portfolios, checkpoints, evidence, imported components/links, savings observations, correction effects, broker-savings transfers, savings-funding decisions. Confirmations bind to `compute_reconciliation_revision` and are omitted from that revision. |
| Transaction review | `GET /api/v1/transactions/review` | `list_transaction_reviews` | MF NAV verification reasons from live cached `HistoricalPrice` NAVs, stored `StockTransactionIdentity.price_check`, pending purchase and pending redemption rows. The client `fetchTransactionReview` sends scope and deletes `display_currency`. |
| Live, not prepared | `GET /api/v1/settings`, `GET /api/v1/portfolios`, `GET /api/v1/benchmarks/indices` | current GET services | Display currency, membership list, benchmark choice. Spec #164 keeps these live. |

Lazy writes on read URLs are path-specific:

| Read URL | Resolves scope | Calls `get_settings` | Can lazy-write |
|---|---|---|---|
| `GET /api/v1/portfolio/summary` | Yes, `resolve_portfolio_scope` | Only when `display_currency` is omitted. Current Dashboard `withScopeParams` sends `display_currency`. `build_portfolio_summary` and `compute_scope_current_value` call `get_settings` only if `display_currency is None` and `user` is set. | Default Portfolio through scope resolution. Settings row only on the omitted-currency path. |
| `GET /api/v1/portfolio/performance` | Yes | Only when `display_currency` is omitted | Same as Summary. |
| `GET /api/v1/analytics/performance-metrics` | Yes, in `_parse_metrics_query` | Only when `display_currency` is omitted | Same as Summary. |
| `GET /api/v1/portfolio/allocation-history` | Yes | Only when `display_currency` is omitted | Same as Summary. |
| `GET /api/v1/portfolio/net-contributions` | Yes | Only when `display_currency` is omitted | Same as Summary. |
| `GET /api/v1/portfolio/reconciliation-report` | Yes | Only when `display_currency` is omitted | Same as Summary. |
| `GET /api/v1/transactions/review` | Yes. Omitted scope defaults to All Portfolios. | No. The view never reads display currency. | Default Portfolio through `resolve_portfolio_scope` / `ensure_default_portfolio`. No settings write from this GET. |
| `GET /api/v1/settings` | No | Yes, `SettingsView.get` → `get_settings` | `AppSettings` EUR / tax `0` when missing. |
| `GET /api/v1/portfolios` | Lists active portfolios | No | Default Portfolio through `list_active_portfolios` → `ensure_default_portfolio`. |
| `GET /api/v1/benchmarks/indices` | No | No | Read-only `list_enabled_benchmark_indices`. |

`resolve_portfolio_scope` / `list_active_portfolios` / `resolve_portfolio_id_or_default` call `ensure_default_portfolio`. `get_settings` calls `ensure_app_settings`, which `get_or_create`s EUR and tax rate `0`. Those lazy writes are active writers even though they sit on a read URL. A saved Dashboard read must not treat a GET as a pure read until that bootstrap is either completed before calculation or kept on independent reads. Transaction review must not be described as a settings lazy write.

Valuation date is `portfolios.dates.current_date()`, currently `date.today()`. A calendar rollover stales current-valued groups with no source write. Publication must bind the existing valuation date, not a guessed midnight.

Session auth is Django session authentication. The browser does not query derived tables. All Portfolios is virtual (`portfolio_scope=all`); only real portfolios are database rows.

---

## 2. How to read the writer inventory

Each row is one path or an explicitly equivalent group.

| Column | Meaning |
|---|---|
| Kind | **Active writer**, **delegated entrypoint**, **preview / proposal write**, **read-only**, or **conditional true no-op**. |
| Scope | Owner and Portfolio or account. Old/new scope is recorded when a write can move membership or assignment. |
| Dirty date | Earliest economic date that can change a report, including the old date when a row moves. |
| Groups | Default groups that can change. `S` Summary, `VH` Value History, `MS` Metric Sheet, `AH` Allocation History, `NC` Known Net Contributions, `RR` reconciliation, `TR` transaction review. |
| Revision | Proposed signal. None of these signals exist today. |
| Rebuild | Conservative rule until a later fixture proves a narrower carry-forward. FIFO, XIRR, TWROR, Metric Sheet, and All Portfolios non-additive metrics default to full rebuild of the affected group. |
| No-op / rollback | True no-ops and transaction rollback conditions found in source. A failed or rolled-back write must enqueue nothing. |

Unless a row says otherwise, an owner-scoped write dirties that owner's proposed saved default set and any All Portfolios set whose membership includes the affected Portfolio. Shared cache writes fan out to every owner/holding that uses the symbol, scheme, index, or FX pair. URL scan of transaction-review and market-classification endpoints found no additional standalone `primary_asset_class` writer. Bond listing resolution rejects a mapped bond whose `primary_asset_class` is not Debt and does not rewrite that class.

---

## 3. Registration, defaults, membership, and settings

| Path | Kind | Keys / fields | Scope | Dirty date | Groups | Proposed revision | Rebuild | No-op / rollback |
|---|---|---|---|---|---|---|---|---|
| `accounts.services.register_user` | Active writer | Creates user, then `ensure_default_portfolio` and `ensure_app_settings`. Incomplete matching accounts are completed the same way. | New owner | Registration date / current date | All default groups for the new empty account | Owner membership + settings | Full rebuild of the new owner's default set | Complete existing accounts raise. Transaction rolls back if completion fails. |
| `accounts.google_oauth.KPulla6GoogleOAuth2Adapter` | Not a portfolio writer | Adapter only sets a callback URL. It does not call `ensure_default_portfolio` or `ensure_app_settings`. | OAuth user | None at adapter | Later Dashboard GETs can lazy-create defaults | Same as lazy GET bootstrap | Keep first Dashboard load on independent reads until bootstrap is accounted for | Adapter itself writes no portfolio rows. |
| `portfolios.seed.ensure_default_portfolio` | Active writer when missing | Creates the cash-aware default Portfolio only if `is_default=True` is absent. Existing default is returned. | Owner; locks existing Portfolio ids first | Current date of the new empty Portfolio | All groups for that owner; membership of All Portfolios if the default was missing | Membership | Full rebuild | Existing default is a true no-op. |
| `portfolios.services.list_active_portfolios`, `get_portfolio`, `scope.resolve_portfolio_scope`, `resolve_portfolio_id_or_default` | Delegated entrypoints that can write | Call `ensure_default_portfolio` before listing or resolving. | Owner; All Portfolios membership is the current active ids | Same as default creation | Same as default creation | Membership | Full rebuild if a default was created | If the default already exists, membership read is not a source write. |
| `settings_app.seed.ensure_app_settings` / `settings_app.services.get_settings` | Active writer when missing | `AppSettings` EUR / tax `0`. | Owner | None economic; identity of the settings row | Any group that resolves omitted display currency | Settings | Rebuild display-currency groups if the row was created with a default that differs from a later user choice | Existing settings row is a true no-op. |
| `settings_app.services.update_settings` | Active writer | `display_currency`, `tax_rate_percentage` | Owner | Current date | Display-currency change: S, VH, MS, AH, NC, RR. `tax_rate_percentage` was not found as a Dashboard calculation input. | Settings / display currency | Full rebuild of currency-sensitive groups | Unchanged values still `save()`. Treat a same-value save as a no-op only after an equality check is implemented. |
| `portfolios.services.create_portfolio` | Active writer | New active Portfolio; `cash_aware_enabled`; `base_currency` | Owner; All Portfolios membership grows | Current date | All groups at All Portfolios; single-Portfolio set for the new id | Membership | Full rebuild of All Portfolios; new single set starts empty | Duplicate name / max active count rejects. Atomic. |
| `portfolios.services.update_portfolio` | Active writer | `name`, `description`, `base_currency`, `is_active`, `cash_aware_enabled` | Owner; `is_active` changes All Portfolios membership; cash-aware changes return/cash rules | Current date, and historical cash/return dates if mode changes | Name/description: none of the finance groups if unused. `base_currency` / cash-aware / active: all groups for that Portfolio and All Portfolios | Membership + Portfolio mode | Full rebuild. Cash-aware enable does **not** backfill historical settlements. | Default Portfolio cannot be deactivated. Atomic. Contribution-review locks: BankAccount, Portfolio, guard. |
| `portfolios.services.deactivate_portfolio` | Active writer | `is_active=False` | Owner; old All Portfolios membership loses this id | Current date | All groups for All Portfolios; single-Portfolio saved set becomes ineligible | Membership | Full rebuild of remaining All Portfolios membership. Fail closed on the deactivated single scope. | Default Portfolio cannot be deleted. |
| `portfolios.management.commands.seed_initial_data` | Delegated entrypoint | `ensure_default_portfolio`, `ensure_app_settings`, `ensure_benchmark_indices` | Initial owner | Seed date | Owner defaults plus later benchmark INDEX reads | Membership, settings, shared benchmark config | Same as those callees | Idempotent when rows already exist. `BenchmarkIndexConfig.update_or_create` can rewrite enabled/currency. |
| `accounts.management.commands.set_user_password` | Not a Dashboard writer | Password only | User | None | None | None | None | No report input. |

**Established rule:** All Portfolios uses actual owned active membership. A saved All Portfolios result must not be served after membership loss.

---

## 4. Trades, CSV import, pending activity, and corrections

| Path | Kind | Keys / fields | Scope | Dirty date | Groups | Proposed revision | Rebuild | No-op / rollback |
|---|---|---|---|---|---|---|---|---|
| `transactions.services.create_transaction` | Active writer | Transaction fields; stock identity; `recheck_identity`; cash-aware `save_transaction_with_stock_settlement` / `sync_stock_settlement` | Owner + resolved Portfolio | Transaction `date`; settlement on the settlement date | S, VH, MS, AH, TR; NC only if cash-aware external flows are not the return basis | Trades + cash + review | Full rebuild from the trade date | Atomic. Public SECURITY_DELIVERY/RECEIPT rejected. Validation failure rolls back. |
| `transactions.services.update_transaction` | Active writer | Trade fields; optional `portfolio_id`; settlement resync; identity recheck | Owner; old and new Portfolio if the trade moves | `min(old date, new date)` | Same as create, plus old scope | Trades + cash + review + membership if moved | Full rebuild of old and new scope from the earlier date | Broker-posted trades stay locked via `assert_transaction_mutable`. Atomic. |
| `transactions.services.delete_transaction` | Active writer | Deletes trade and linked settlements | Owner + Portfolio | Original trade date | Same as create | Trades + cash + review | Full rebuild from the deleted date | Pending-purchase completion and executed redemption sales cannot be deleted this way. Atomic. |
| `transactions.mutual_fund_services.create_mutual_fund_transaction` | Active writer | Trade dated at `nav_date`; detail `investment_date`; folio/asset/profile; `maybe_apply_inferred_asset_class`; `sync_mutual_fund_settlement` | Owner + Portfolio | Holding from `nav_date`; cash-aware MF cash on `investment_date` | S, VH, MS, AH, TR | Trades + cash + asset class | Full rebuild from the earlier of `nav_date` and `investment_date` | Atomic. Missing exact-date cached NAV blocks the write. |
| `transactions.mutual_fund_services.update_mutual_fund_transaction` | Active writer | Same family as create; asset-class inference can change | Owner + Portfolio | Earlier old/new `nav_date` and `investment_date` | S, VH, MS, AH, TR | Trades + cash + asset class | Full rebuild from the earlier affected date | Atomic. |
| `transactions.services.import_transactions_from_csv` | Delegated entrypoint | Atomic CSV apply. Cash-aware import may call `create_cash_deposit` then `create_transaction` or `create_mutual_fund_transaction`. | Owner + target Portfolio | Earliest imported trade or confirmed deposit date | S, VH, MS, AH, NC, TR | Trades + cash | Full rebuild from the earliest imported date | Parse errors post nothing. A row error aborts the whole atomic import. Unconfirmed cash preview raises and writes nothing. |
| `transactions.services.preview_csv_cash_for_import` | Read-only | Preview payload only | Owner + Portfolio | None | None | None | None | No source write. |
| `transactions.csv_import.parse_*` | Read-only | Parsed rows | None | None | None | None | None | Parser only. |
| `transactions.pending_mf_purchase.record_pending_mf_purchase` | Active writer | Pending purchase; cash-aware `PENDING_MF_PURCHASE` on `investment_date` | Owner + Portfolio | `investment_date` | S, VH, MS, AH, TR | Pending investment + cash | Full rebuild from `investment_date` | Atomic. Repeated `client_request_id` returns the existing row (`replayed`). |
| `transactions.pending_mf_completion.preview_pending_mf_completion` | Read-only | Preview only | Owner + purchase | None | None | None | None | No completion write. |
| `transactions.pending_mf_completion.confirm_pending_mf_completion` | Active writer | BUY dated at `nav_date`; original cash reused and linked as `BUY_SETTLEMENT`; pending row completed | Owner + Portfolio | Holding from `nav_date`; cash remains on original `investment_date` | S, VH, MS, AH, TR | Pending investment + trades | Full rebuild from the earlier of those dates | Atomic. Matching completion replay is a true no-op. Already completed with different details is rejected. |
| `transactions.pending_mf_redemption.record_pending_mf_redemption` | Active writer | Executed units removed on `execution_date`. If recorded as RECEIVED, receipt cash posts on `receipt_date` as `PENDING_MF_REDEMPTION`. | Owner + Portfolio | Units: `execution_date`. Cash: `receipt_date`, which may be later | S, VH, MS, AH, TR | Pending redemption + cash | Full rebuild from `execution_date`; receipt-only later date still rebuilds cash-inclusive series from `receipt_date` | Atomic. Repeated identical `client_request_id` is a true no-op. |
| `transactions.pending_mf_redemption.preview_redemption_verification` / `preview_redemption_receipt` | Read-only | Preview only | Owner + redemption | None | None | None | None | No source write. |
| `transactions.pending_mf_redemption.confirm_redemption_verification` | Active writer | Stores `verified_nav`. If a receipt already exists, `_create_sale` posts the SELL on `execution_date` and links receipt cash. | Owner + Portfolio | Sale: `execution_date`. Cash link does not change the receipt date | S, VH, MS, AH, TR | Pending redemption + trades + review | Full rebuild from `execution_date` | Atomic. Matching verification replay is a true no-op. Missing exact-date NAV leaves value unavailable. |
| `transactions.pending_mf_redemption.confirm_redemption_receipt` | Active writer | Receipt amount and **actual `receipt_date`**. Cash posts on that date, not `execution_date`. If NAV is already verified, the sale is created. | Owner + Portfolio | `receipt_date` for cash; sale date remains `execution_date` | S, VH, MS, AH, NC if cash classification changes, TR | Pending redemption + cash + trades | Full rebuild from `receipt_date` for cash replacement; holdings from `execution_date` if the sale posts now | Atomic. Matching receipt replay is a true no-op. Receipt before execution or after today is rejected. **Established rule:** actual redemption cash replaces the receivable on the receipt date. |
| `transactions.pending_mf_redemption.correct_redemption` | Active writer | Corrects source details without undoing an actual receipt or executed sale | Owner + Portfolio | Original execution / receipt dates | S, VH, MS, AH, TR | Pending redemption | Full rebuild from the original dates | Atomic. Already verified or completed rows follow the function's correction limits. |
| `transactions.broker_stock_import.preview_broker_stock_import` | Preview / proposal write | Creates `BrokerTradeImportProposal` (`posted: False`). Does not post trades or cash. | Owner + Portfolio | None economic | RR fingerprints imported proposal/source text only if a later report reads proposal rows; current reconciliation revision fingerprints imported **components**, not OPEN proposals | Proposal only | Do not mark valuation groups dirty from preview alone. Reconciliation may need a later source decision. | Preview can be repeated; each call inserts a proposal. |
| `transactions.broker_stock_import.apply_broker_stock_import` | Active writer | Posts trades, cash, components, and related broker effects | Owner + Portfolio | Earliest posted trade or cash date | S, VH, MS, AH, NC, RR, TR | Trades + cash + imported components | Full rebuild from the earliest posted date | Atomic. APPLIED replay returns `posted: False`, `replayed: True`. Stale revision/history rejects. |
| `transactions.broker_stock_import.link_broker_transfer_components` | Active writer | Transfer link only. Does not create or change cash. | Owner; one or two Portfolios | Linked component dates | RR; NC if classification depends on the link | Imported links | Rebuild reconciliation / contribution classification. Valuation groups stay unchanged only if later fixtures prove no value effect. Until then, rebuild NC and RR. | Atomic. Already-linked pairs follow the function's conflict rules. |
| `transactions.statement_correction.preview_statement_correction` | Preview / proposal write | Creates `StatementCorrectionProposal` | Owner + Portfolio | None economic | None of the valuation groups | Proposal only | No valuation dirty date | Requires a reason. |
| `transactions.statement_correction.apply_statement_correction` | Active writer | Reverses estimated funding on its own date, posts a retained deposit once, or updates a buy/sell through settlement. Writes correction effects. | Owner + Portfolio | Earliest reversed or replacement economic date | S, VH, MS, AH, NC, RR, TR | Trades + cash + correction effects | Full rebuild from the earliest affected date | Atomic. APPLIED replay returns `posted: False`, `replayed: True`. Stale history digest or plan digest rejects. |
| `transactions.cash_settlement_sync.apply_cash_settlement_sync` | Active writer | Creates missing BUY/SELL settlement rows | Owner + Portfolio | Earliest missing settlement date | S, VH, MS, AH, NC | Cash settlements | Full rebuild from that date | Idempotent: a second apply creates zero rows. Mismatch or negative historical cash raises. |
| `transactions.management.commands.sync_cash_settlements` | Delegated entrypoint | Dry-run by default; `--apply` calls `apply_cash_settlement_sync` | One Portfolio | Same as apply | Same as apply | Same as apply | Same as apply | Dry-run writes nothing. |
| `transactions.stock_identity.save_identity` / `stock_price_checks.recheck_identity` | Active writer, usually delegated from trade create/update | Identity row and `price_check` | Owner + trade Portfolio | Historical trade `date` for review membership | TR; valuation groups unchanged unless the parent trade write also changed economics | Review identity | Rebuild TR. Parent trade write already rebuilds valuation groups. | `recheck_identity` skips non BUY/SELL. A reviewed exception with the same comparison returns without rewriting. This path recomputes the cached comparison. It is not the exception POST. |
| `POST /api/v1/transactions/<id>/stock-price/exception` → `transactions.stock_price_views.StockPriceExceptionView.post` | Active standalone review writer | Creates `StockPriceExceptionAudit` (`reason`, pinned `revision`, prior `comparison`). Sets `price_check.status='reviewed_exception'`, keeps the prior comparison, stores review actor/reason/time, and increments `price_check_revision`. Does not change trade economics, `HistoricalPrice`, or `StockPriceReference`. | Authenticated owner of `Transaction.portfolio`; other users receive 404. Scope is the trade's Portfolio. | Historical trade `date` of the locked `Transaction` | TR only. After success, `review_reasons` no longer flags `unavailable` or `price_mismatch` for that identity. Other identity reasons such as `stock_identity_manual` remain. S, VH, MS, AH, NC, and RR stay unchanged. | Review identity / `price_check_revision` | Rebuild TR from the trade date. No valuation rebuild. | Atomic. Locks the owned `Transaction`, then `StockTransactionIdentity`, matching ordinary writes. Empty reason is 400 before the atomic block. Stale `revision` returns 409 and writes nothing. Status other than `price_mismatch` or `unavailable` returns 409 and writes nothing. Those 409 returns leave the atomic block without a write, so no audit row or identity mutation is committed. Missing or unowned trade/identity raises 404 and rolls back the lock transaction. This URL does not call `recheck_identity` and does not fetch a reference. |
| `POST /api/v1/transactions/stock-price/preview` → `StockPricePreviewView.post` | Read-only | Cached comparison payload from `cached_check` | None | None | None | None | None | No source write. Does not fetch a provider. |
| `POST /api/v1/transactions/stock-price/fetch` → `StockPriceFetchView.post` → `fetch_missing_reference` | Active writer of review evidence | `StockPriceReference` and fetch-state. Does **not** call `recheck_identity` and does **not** update `price_check`. | Shared asset/date evidence; not owner-scoped | Trading date | Current `list_transaction_reviews` uses stored `StockTransactionIdentity.price_check`, not a live reference lookup | Shared reference evidence | Keep TR on independent reads until a later implementation either rechecks identities or proves the queue ignores new references. | Future date is 400. Cache hit writes nothing. Provider failure writes fetch-state only. Distinct from the exception POST and from `recheck_identity`. |
| `GET /api/v1/transactions/review` → `TransactionReviewView.get` → `list_transaction_reviews` | Read path; may lazy-bootstrap scope | Resolves scope only | Owner | Same as default Portfolio creation if the default was missing | Same as default creation | Membership | Independent reads until bootstrap is covered | Review calculation itself writes no review rows. It does not call `get_settings`. MF NAV reasons read live cached NAVs. Stock price reasons read stored `price_check`. |
| `POST /api/v1/nav/fetch-missing` → `NavFetchMissingView.post` | Active shared writer on success | Exact-date MF NAV through `fetch_missing_mutual_fund_nav` / `upsert_mutual_fund_nav` | Shared scheme/date | NAV date | S, VH, MS, AH, and TR, because `list_transaction_reviews._cached_navs` reads live cached `HistoricalPrice` NAVs | Shared NAV | Full rebuild from that date. Unlike stock reference fetch, a successful NAV write can change current TR without a later identity recheck. | Cache hit writes nothing. Provider failure writes fetch-state only. |
| `transactions.management.commands.preview_mf_nav_corrections` | Read-only | NAV review printout; no apply flag | One user | None | None | None | None | Explicitly does not change transactions or cash. |

**Established rules:** MF BUY cash uses `investment_date`, not `nav_date`. Pending Investment completion reuses the original payment. Pending Redemption units leave on `execution_date`; received cash uses `receipt_date`.

---

## 5. Broker cash, bank cash, savings funding, and transfers

| Path | Kind | Keys / fields | Scope | Dirty date | Groups | Proposed revision | Rebuild | No-op / rollback |
|---|---|---|---|---|---|---|---|---|
| `cash.services.create_cash_deposit` | Active writer | `CASH_DEPOSIT` | Owner + Portfolio | Entry date | S, VH, MS, AH, NC, RR | Broker cash | Full rebuild from the entry date | Atomic. Contribution-review locks first. |
| `cash.services.create_cash_withdrawal` | Active writer | `CASH_WITHDRAWAL` | Owner + Portfolio | Entry date | S, VH, MS, AH, NC, RR | Broker cash | Full rebuild from the entry date | Insufficient or future-negative cash rejects. Atomic. |
| `cash.services.create_cash_transfer` | Active writer | `TRANSFER_OUT` / `TRANSFER_IN` and transfer group | Owner; old/new are the two Portfolio ids | Transfer date | Single-Portfolio groups for both sides; All Portfolios nets same-currency transfers | Broker cash + transfer group | Full rebuild of both single sets and All Portfolios from the transfer date | Atomic. Same-currency All Portfolios remains neutral under established transfer rules. |
| `cash.services.update_cash_ledger_entry` | Active writer | Manual deposit/withdrawal date, currency, amount, source, note | Owner + Portfolio | `min(old date, new date)` | S, VH, MS, AH, NC, RR | Broker cash | Full rebuild from that earlier date | Protected linked rows are not editable here. Future-impact validation can reject. |
| `cash.services.delete_cash_ledger_entry` | Active writer | Deletes an unlinked manual row | Owner + Portfolio | Original entry date | S, VH, MS, AH, NC, RR | Broker cash | Full rebuild from the deleted date | Atomic. Protected rows reject. |
| `cash.bulk_entries.preview_bulk_cash_entries` | Read-only | Preview schedule | Portfolio | None | None | None | None | No write. |
| `cash.bulk_entries.apply_bulk_cash_entries` | Active writer | Creates missing manual rows; skips identical existing manual entries | Portfolio | Earliest created schedule date | S, VH, MS, AH, NC, RR | Broker cash | Full rebuild from the earliest created date | Identical existing rows are true no-ops (`skipped_existing_count`). Withdrawal schedule that would go negative is blocked. |
| `cash.reversal_services.reverse_broker_cash_ledger_entry` | Active writer | Opposite manual reversal row | Owner + Portfolio | Reversal date, default `date.today()` in this function rather than `current_date()` | S, VH, MS, AH, NC, RR | Broker cash | Full rebuild from the reversal date | Atomic. Already-reversed or non-manual rows reject. |
| `cash.management.commands.reverse_broker_cash_entry` | Delegated entrypoint | Dry-run by default; `--apply` calls the reversal service | One entry's Portfolio | Same as reversal | Same as reversal | Same as reversal | Same as reversal | Dry-run writes nothing. |
| `cash.broker_savings.create_broker_savings_transfer` | Active writer | Broker debit and savings credit sharing one identity | Owner; Portfolio + bank account | Transfer date | S, VH, MS, AH, NC, RR | Broker cash + bank cash + transfer | Full rebuild from the transfer date | Same `request_key` and digest replay. Different payload with the same key conflicts. Transfer date after `current_date()` is rejected. |
| `debt.services.create_bank_account` | Active writer | Account row; `include_in_portfolio_value`; `portfolio_id`; opening/current balance fields | Owner; assignment may be unset | Opening date if seeded elsewhere; otherwise current date for inclusion | S, VH, MS, AH, NC, RR when included or assigned | Bank account membership | Full rebuild of affected scope | Atomic. |
| `debt.services.update_bank_account` | Active writer | Inclusion, portfolio assignment, identity fields | Owner; old and new Portfolio assignment | Current date, and historical dates if inclusion changes valued history | S, VH, MS, AH, NC, RR | Bank account membership | Full rebuild of old and new scopes | Atomic. Locks bank account then contribution-review guards. |
| `debt.services.deactivate_bank_account` | Active writer | `is_active=False` | Owner; previous assignment | Current date | Same as update | Bank account membership | Full rebuild | Already inactive raises not found. |
| `debt.bank_ledger_services.create_cash_movement` | Active writer | Bank movement; then `refresh_bank_account_balance` | Owner + bank account + optional Portfolio | Movement date | S, VH, MS, AH, NC, RR when the account is includable | Bank cash | Full rebuild from the movement date | Locks bank account first, then review guards. Overdraft validation can reject. |
| `debt.bank_ledger_services.create_manual_cash_movement` | Delegated entrypoint | Public manual movement types | Same as create | Same as create | Same as create | Same as create | Same as create | Same as create. |
| `debt.bank_ledger_services.seed_opening_balance` / `seed_historical_bank_balance` | Active writer | Opening or historical seed movement | Owner + account | Seed date | Same as bank cash if included | Bank cash | Full rebuild from the seed date | Duplicate historical seed checks can reject. |
| `debt.reversal_services.reverse_cash_movement` | Active writer | Opposite bank movement | Owner + account | Reversal date | Same as bank cash | Bank cash | Full rebuild from the reversal date | Non-reversible rows reject. |
| `debt.savings_statement_import.preview_savings_statement` | Preview / proposal write | `SavingsStatementProposal` | Owner + account | None economic | None of the valuation groups | Proposal only | No valuation dirty date | File/currency mismatch rejects. |
| `debt.savings_statement_import.apply_savings_statement` | Active writer | Posts account cash or records already-posted observations/links | Owner + account | Earliest posted or linked observation date | S, VH, MS, AH, NC, RR when the account is includable | Bank cash + savings observations | Full rebuild from the earliest affected date | Atomic. APPLIED replay returns `posted: False`, `replayed: True`. A Deposit label is not an external contribution. |
| `debt.savings_statement_import.link_savings_statement_broker_transfer` | Active writer | Link only. Does not create or rewrite cash. | Owner + account + broker transfer | Observation / transfer date | NC, RR; valuation groups only if a later rule ties value to the link | Savings-broker link | Rebuild NC and RR. Keep valuation on independent reads until a fixture proves no value change. | Refuses a link if both credits were already posted. |
| `debt.savings_funding.preview` | Read-only | Signed preview token | Owner + movement | None | None | None | None | No cash change. |
| `debt.savings_funding.confirm` | Active writer | `SavingsFundingDecision`. Posts no cash. Changes external/internal classification. | Owner + movement's account / Portfolio | Movement date | NC, RR, and cash-aware returns on S, VH, MS | Savings funding | Full rebuild of contribution and return groups from the movement date | Matching `client_request_id` replay. Stale revision rejects. Internal-transfer claims and external funding stay mutually exclusive. |
| `debt.bank_account_portfolio.apply_bank_account_portfolio_inference` | Active writer | Sets nullable `BankAccount.portfolio` | Owner; old unset, new inferred Portfolio | Current date; historical inclusion can change | S, VH, MS, AH, NC, RR | Bank account membership | Full rebuild of affected scopes | Used by the repair command below. |
| `debt.management.commands.infer_bank_account_portfolios` | Delegated entrypoint | Dry-run by default; `--apply` writes unambiguous assignments | Owner / account | Same as inference | Same as inference | Same as inference | Same as inference | Dry-run writes nothing. |
| `cash.management.commands.cash_overview_diagnostics` | Read-only | Diagnostics JSON | Owner | None | None | None | None | No write. |
| `debt.management.commands.bank_balance_timeline` | Read-only | Timeline printout | Account | None | None | None | None | No write. |

---

## 6. Fixed Deposits

| Path | Kind | Keys / fields | Scope | Dirty date | Groups | Proposed revision | Rebuild | No-op / rollback |
|---|---|---|---|---|---|---|---|---|
| `debt.services.create_fixed_deposit` | Active writer | FD row; maturity estimates; optional `FD_OPENING` bank debit | Owner + Portfolio + bank account | `investment_date` | S, VH, MS, AH, NC if bank cash is included, RR if the account is in coverage | FD + bank cash | Full rebuild from `investment_date` | Opening-balance and funding checks can reject. |
| `debt.services.update_fixed_deposit` | Active writer | Mutable FD fields; may sync opening movement date; maturity estimates | Owner + Portfolio | Earlier old/new `investment_date` | Same as create | FD + bank cash | Full rebuild from the earlier date | Immutable fields after opening reject. |
| `debt.services.deactivate_fixed_deposit` | Active writer | `is_active=False` when no unreversed opening debit remains | Owner + Portfolio | Current date; historical principal from investment date if valuation still reads inactive rows — current queryset rules must be rechecked at implementation | S, VH, MS, AH | FD | Full rebuild | Ledger-backed FDs must use cancel. |
| `debt.settlement_services.mark_fixed_deposit_matured` | Active writer | `status=MATURED` | Owner + Portfolio | Maturity / current date | S, VH, MS, AH if status changes valued principal or labels | FD | Full rebuild of current-valued groups | Already `MATURED` returns the same row: true no-op. |
| `debt.settlement_services.create_fixed_deposit_settlement` | Active writer | Settlement row and bank principal/interest movements | Owner + Portfolio + account | Settlement date | S, VH, MS, AH, NC, RR | FD + bank cash | Full rebuild from the settlement date | Atomic. |
| `debt.interest_payment_services.create_fixed_deposit_interest_payment` | Active writer | Interest payment; optional bank credit | Owner + Portfolio + account | Payment date | S, VH, MS (realized/income), NC only if classification treats the credit as external — established income rules exclude FD principal and recognized FD income from contributions | FD interest + bank cash | Full rebuild of value/return groups from the payment date | Request-id replay rules live on the service. |
| `debt.interest_payment_services.update_fixed_deposit_interest_payment` | Active writer | Payment amounts/date | Same | Earlier old/new payment date | Same as create | FD interest | Full rebuild from the earlier date | Atomic. |
| `debt.reversal_services.reverse_fixed_deposit_interest_payment` | Active writer | Reversal of interest and linked movement | Same | Reversal / original payment date | Same as create | FD interest | Full rebuild from the earlier date | |
| `debt.pending_payout_services.create_pending_payout` | Active writer | Pending payout row | Owner + FD | Expected payout date | Current calculators treat expected/pending amounts as excluded from confirmed FD interest. If a Dashboard warning or FD status reads the pending row, RR/S labels can change. | FD pending payout | Keep S/VH/MS on independent reads until a fixture proves pending payouts do not change prepared values. | |
| `debt.pending_payout_services.confirm_fixed_deposit_pending_payout` | Active writer | Confirmed payout; bank credit when net > 0 | Owner + FD + account | Payment date | S, VH, MS, NC/RR if the bank credit is includable | FD interest + bank cash | Full rebuild from the payment date | Request-id replay. |
| `debt.pending_payout_services.resolve_pending_payout_discrepancy` | Active writer of review metadata only | Discrepancy status and comment. Confirmed amounts, payment date, bank movement, and interest figures stay unchanged. | Owner + FD | None economic | None of the prepared valuation groups if they do not read discrepancy metadata | Review metadata | No valuation rebuild. Portfolio Health stays independent if it later surfaces this review. | Already resolved or no open discrepancy conflicts. |
| `debt.renewal_services.renew_fixed_deposit` | Active writer | Closes/renews FD; posts renewal cash effects | Owner + Portfolio + account | Renewal date and new `investment_date` | S, VH, MS, AH, NC, RR | FD + bank cash | Full rebuild from the renewal date | Atomic. |
| `debt.cancellation_services.cancel_fixed_deposit` | Active writer | Cancels eligible FD and reverses opening debit when required | Owner + Portfolio + account | Cancellation date and original investment date | S, VH, MS, AH, NC, RR | FD + bank cash | Full rebuild from the earlier date | Atomic. Already cancelled, settled, renewed, or interest-bearing FDs reject. |
| `debt.repair_services.repair_deactivated_fd_opening` | Active writer | Reverses a leftover opening debit on a deactivated FD | Owner + account | Opening / repair date | S, VH, MS, AH, NC, RR if the account is includable | Bank cash | Full rebuild from the opening date | |
| `debt.management.commands.repair_deactivated_fd_openings` | Delegated entrypoint | Dry-run by default; `--apply` repairs | Owner / FD | Same as repair | Same as repair | Same as repair | Same as repair | Dry-run writes nothing. |
| `debt.management.commands.recalculate_fd_maturity_estimates` | Conditional writer | Recalculates stored estimate fields. Does not change ledger or settlement. | FD owner | None for principal/cash; current value uses principal rules, not the estimate, unless a later read is shown to consume the estimate | Keep S/VH/MS/AH on independent reads until a fixture proves estimate fields are unused by those calculators | FD estimate metadata | No rebuild if unused | Default dry-run. Unchanged rows are skipped. |
| `debt.management.commands.audit_fd_renewals` | Read-only | Renewal audit | Owner | None | None | None | None | No write. |

---

## 7. Reconciliation, contribution evidence, and review coverage

| Path | Kind | Keys / fields | Scope | Dirty date | Groups | Proposed revision | Rebuild | No-op / rollback |
|---|---|---|---|---|---|---|---|---|
| `portfolios.reconciliation_service.create_coverage_confirmation` | Active writer | Confirmation bound to `reviewed_revision` | Owner + resolved scope | Coverage dates on the report, not a new cash date | RR | Reconciliation confirmation | Rebuild RR only | Atomic. Stale membership or revision rejects. Confirmations are omitted from `compute_reconciliation_revision`. |
| `portfolios.reconciliation_service.create_checkpoint` | Active writer | Coverage checkpoint; invalidates prior confirmations | Owner + scope; All Portfolios broker checkpoint names one owned Portfolio | Checkpoint / opening date | RR; NC qualifiers if coverage status changes labels | Reconciliation checkpoint | Rebuild RR and NC | Atomic. |
| `portfolios.reconciliation_service.supersede_checkpoint` | Active writer | Supersedes a checkpoint; invalidates confirmations | Same | Original and replacement checkpoint dates | RR, NC | Reconciliation checkpoint | Rebuild RR and NC | Atomic. Reason required. |
| `portfolios.reconciliation_service.create_evidence` | Active writer | Evidence classification and identities; invalidates confirmations | Owner + scope | Evidence does not move cash; classification can change contribution coverage | RR, NC | Reconciliation evidence | Rebuild RR and NC | Atomic. |
| `GET /api/v1/portfolio/reconciliation-report` → `PortfolioReconciliationReportView.get` | Read path; may lazy-bootstrap | `resolve_portfolio_scope`; `get_settings` only when `display_currency` is omitted | Owner | Same as lazy defaults | Same as lazy defaults | Membership / settings | Independent reads until bootstrap is covered | Report calculation itself is read-only. Current Dashboard sends `display_currency`. |
| `GET /api/v1/savings-funding-review` → `SavingsFundingReviewView.get` | Read path; may lazy-bootstrap scope | `resolve_portfolio_scope` only | Owner | Same as default Portfolio creation if missing | NC / RR inputs if a later Dashboard health item reads this queue | Membership | Independent reads until bootstrap is covered | No `get_settings` call. Confirm remains the writer already inventoried in section 5. |

`compute_reconciliation_revision` fingerprints savings-funding decisions, membership ids, cash ledger, bank movements, transfer groups, bank accounts, portfolios, checkpoints, evidence, imported components, verified links, savings observations, correction effects, and broker-savings transfers. Any future saved reconciliation group must treat those same inputs as dirty sources. That fingerprint is a current read helper, not an invalidation hook.

---

## 8. Shared cached prices, NAV, benchmarks, FX, and classification

`HistoricalPrice` is unique on `(asset_symbol, date)`. `FXRate` is unique on `(from_currency, to_currency, date)`. Production upserts rewrite the row even when the stored values are unchanged.

No production `HistoricalPrice` or `FXRate` delete path was found outside tests. Manual or operational deletes would be untracked.

No production bond-price writer was found. Valuation reads `asset_type=BOND` through `price_repository` and falls back to the purchase-price estimate when no cached bond price exists. Bond import creates `Asset` rows and does not write `HistoricalPrice`.

| Path | Kind | Keys / fields | Scope | Dirty date | Groups | Proposed revision | Rebuild | No-op / rollback |
|---|---|---|---|---|---|---|---|---|
| `market_data.services.price_sync.upsert_stock_price` | Active shared writer | STOCK `HistoricalPrice` close, currency, source | Shared symbol/date; fan-out to every owner holding that symbol | Price date | S, VH, MS, AH, TR if a later recheck used the cache; current TR uses stored `price_check` | Shared stock price | Full rebuild of affected groups from the price date for every affected owner | `update_or_create` is not a proven no-op when values are identical. |
| `market_data.services.price_sync.sync_stock_prices` / `PricesRefreshView` / `sync_prices` | Delegated entrypoint | Incremental stock sync; successful sync with `update_last_sync=True` writes `last_sync_timestamp` on `AppSettings.objects.first()` | Shared symbols from transactions | Earliest upserted date | Same as upsert, plus Summary last-sync timestamp | Shared stock + last sync | Same as upsert | Provider failure skips that symbol. Last-sync write is not per user. |
| `market_data.services.mutual_fund_nav_sync.upsert_mutual_fund_nav` | Active shared writer | MUTUAL_FUND NAV row | Shared scheme/date | NAV date | S, VH, MS, AH, TR (cached NAV reasons) | Shared NAV | Full rebuild from the NAV date for every owner holding the scheme | Identical rewrite is not a proven no-op. |
| `market_data.services.mutual_fund_nav_sync.sync_one_mutual_fund` | Delegated / conditional | May return `None` with no NAV write | Shared scheme | None when skipped | None when skipped | None | None | Inactive or unanchored profiles skip. Empty provider history writes no NAV. |
| `market_data.services.mutual_fund_nav_sync.sync_mutual_fund_navs` / `NavRefreshView` / `sync_mutual_fund_navs` command | Delegated entrypoint | NAV sync plus `fill_categories` on `MutualFundProfile` | Shared schemes | Earliest NAV date; category fill has no economic date | NAV groups as above. `fill_categories` writes provider category metadata, not `Asset.primary_asset_class`. Allocation History reads `primary_asset_class`. | Shared NAV; profile metadata | Rebuild valuation groups from NAV dates. Keep AH independent if a later fixture shows category-only fills do not change allocation. | `sync_one_mutual_fund` `None` is a NAV no-op. Category fill can still write profile fields. |
| `market_data.services.missing_nav_fetch.fetch_missing_mutual_fund_nav` / `NavFetchMissingView` / `POST /api/v1/nav/fetch-missing` | Active shared writer on success | Exact-date NAV via `upsert_mutual_fund_nav`; otherwise fetch-state only | Shared scheme/date | NAV date | Same as NAV upsert; TR because review reads live cached NAVs | Shared NAV | Full rebuild from that date | Cache hit writes nothing. Provider failure writes state only. |
| `market_data.services.benchmark_sync.upsert_index_price` / `sync_benchmark_prices` / `sync_benchmarks` | Active shared writer | INDEX `HistoricalPrice` | Shared index/date | Index date | MS and any performance metric that requested that benchmark. Default Value History does not require a benchmark. | Shared benchmark | Rebuild MS when the prepared Metric Sheet includes that benchmark. Non-default benchmark choices stay independent. | `ensure_benchmark_indices` may run first. |
| `market_data.seed.ensure_benchmark_indices` | Active shared writer | `BenchmarkIndexConfig` enabled/currency/name | Shared | None economic | Benchmark choice list stays live. Metric Sheet benchmark reads use enabled configs and INDEX prices. | Benchmark config | Keep benchmark-dependent MS independent until config changes are tracked | `update_or_create` can rewrite config. |
| `fx.services.upsert_fx_rate` / `sync_fx_pair` / `sync_fx_rates` / `sync_fx_rates` command | Active shared writer | FX rate and source | Shared pair/date; fan-out to every display-currency conversion that uses the pair | FX date | S, VH, MS, AH, NC, RR when display currency needs that pair | Shared FX | Full rebuild from the FX date for every affected owner/currency | Empty provider data writes nothing. Pair sync uses `date.today()` as `end`, not `current_date()`. |
| `market_data.services.market_data_sync.sync_all_market_data` / `PortfolioForceSyncView` / `sync_market_data` | Delegated entrypoint | Stock, benchmark, FX, NAV; last-sync write on the first settings row when prices, benchmarks, and FX succeed | Shared | Earliest upserted date across those caches | Union of the delegated groups | Shared market + last sync | Same as the delegated writers | Partial provider failure still may write successful legs. Last-sync is skipped unless prices, benchmarks, and FX all succeed. |
| `market_data.mutual_fund_classification_bridge.maybe_apply_inferred_asset_class` | Active writer, called from MF create/update | Sets `Asset.primary_asset_class` when not explicitly set | Shared asset; every owner holding the scheme | From the first holding date of that scheme | AH, and Summary allocation buckets | Shared asset class | Full rebuild of AH and Summary allocation | No-op when the class is already explicit or unchanged. No dedicated classification URL writes this field. |
| `PUT`/`DELETE /api/v1/portfolio/fund-categories/<scheme_code>` → `PersonalFundCategoryView` | Active writer outside Dashboard allocation | Personal category labels | Owner + scheme | None for Dashboard allocation | None of the default Dashboard groups. Assets reporting reads these labels. | None for prepared Dashboard groups | No Dashboard rebuild | PUT upserts; DELETE removes the label. GET lists labels and writes nothing. This URL does not write `Asset.primary_asset_class`. |
| `market_data.management.commands.backfill_fund_categories` | Conditional writer | Fill-only profile category metadata | Shared scheme | None for allocation class | Same caveat as NAV category fill | Profile metadata | Keep AH independent until proven unused | Default preview. `--apply` writes missing fields only. |
| Bond `HistoricalPrice` | Coverage gap | Read by valuation; no production writer found | Shared bond symbol | Unknown if rows appear by ops/SQL | S, VH, MS, AH | Untracked bond price | Keep bond-valued groups on independent reads | Purchase-price fallback writes no synthetic price. |
| Untracked cache delete | Coverage gap | No production delete found | Shared | Deleted observation date | Any group that used the deleted row | Untracked | Keep affected groups on independent reads | Tests delete cache rows; production code inspected here does not. |

Shared market revisions must become globally visible before any dependent result can be marked current. Until fan-out from a shared write to every affected owner is proven, those groups stay on independent reads. A lag between cache commit and per-owner invalidation would otherwise serve a stale current result.

`sync_stock_prices`, `sync_all_market_data`, and FX pair discovery use `AppSettings.objects.first()` for last-sync or display-currency discovery. That is a shared-row behavior, not an owner-scoped revision.

---

## 9. Date rollover and other non-write staleness

| Event | Kind | What changes | Groups | Proposed handling | Fallback |
|---|---|---|---|---|---|
| Calendar rollover with no DB write | Non-write staleness | `current_date()` advances. Current Value, cash accounts as of today, value-history terminal alignment, pending inclusion, and range windows that end at today all move. | S, VH, MS, AH, and any current-valued cash/FD balance | Bind every publication to the valuation date used to build it. On read and final publication, reject a result whose valuation date is not the current `current_date()`. Enqueue rebuild work when the date changes even if no source row changed. | Independent reads. |
| Membership loss after a saved All Portfolios result | Access / membership | Active Portfolio ids change | All groups for the obsolete membership identity | Recheck entitlement and membership on every saved read and on final publication. Scope loss fails closed. Do not serve the prior membership's report. | Independent reads for the new membership. |
| In-memory UI Portfolio selection change | Current client selection | `PortfolioProvider` selection changes. Display currency may also persist if a real Portfolio `base_currency` differs. | Groups for the newly selected scope | Current UI already ignores late responses for an obsolete `apiQuery`. A later saved read must match the resolved current selection. | Independent reads for the new selection. |
| Display-currency change | Settings | Persisted `AppSettings.display_currency` no longer matches | All currency-sensitive groups | A changed display currency never shows the prior currency's report. | Independent reads for the new currency. |
| Unsupported choices | Out of prepared set | Non-default scope/currency, non-default Allocation History range, benchmarked cumulative return / TWROR, Assets, Compare | Those choices | Spec #164 prepares only the proposed saved default selection and the listed standard ranges. | Independent reads. |
| Eligible prior result for the same identity | Saved-versus-current proposal | Same owner, same resolved scope/membership, same display currency/options, same valuation date, same payload format, older revision | Matching default groups | The matching saved current or immediate prior result may be shown as **saved**, labeled not current, while refresh proceeds. This is not a wrong-identity serve. | Independent reads if no eligible same-identity saved result exists. |
| Wrong identity or uncovered source | Immediate fallback | Different owner, obsolete membership, different scope/currency/options, stale valuation date, missing result, incomplete writer coverage, or overflow of the proposed caps | Those requests | Reject on read immediately. Never show another identity's saved report. | Independent reads. |

Read paths themselves do not call live yfinance or other market providers. Sync remains a manual refresh or management command.

---

## 10. Coverage gaps that stay on independent reads

Saved current cannot be enabled from this audit. The following gaps keep the affected groups on independent reads:

1. No saved store and no writer invalidation hooks exist.
2. Shared price, NAV, benchmark, and FX fan-out is unproven. Identical upserts currently rewrite rows.
3. Bond `HistoricalPrice` rows are read, and no production writer was found.
4. No production delete path exists for `HistoricalPrice` or `FXRate`.
5. Google OAuth account creation does not itself create the default Portfolio or settings; the first Dashboard GET can.
6. `last_sync_timestamp` is stored on and read from the first settings row.
7. Stock reference fetch writes evidence without updating `price_check`. The standalone exception POST is inventoried, but TR still cannot treat a later reference fetch as already applied to `price_check`.
8. Pending FD payouts and stored maturity estimates need fixtures before prepared valuation groups can ignore them.
9. Carry-forward of FIFO, XIRR, TWROR, Metric Sheet, and All Portfolios non-additive metrics is unproven.
10. Date rollover has no writer.
11. Lazy GET bootstrap can write defaults on scope-resolving reads, and can write settings on `GET /api/v1/settings` or when a currency-bearing GET omits `display_currency`. Transaction review does not call `get_settings`.
12. Unsupported scope, currency, benchmark, and non-default Allocation History choices are outside the prepared set.
13. Current UI Portfolio selection is in-memory and defaults to All Portfolios. Spec #164's saved default resolved selection has no persistence seam today.
14. MF review reads live cached NAVs, so `POST /api/v1/nav/fetch-missing` can change TR without an identity recheck. That fan-out remains unproven.

If a later implementation cannot account for an active writer, the affected groups stay on independent reads. Independent reads remain the kill switch.

---

## 11. Proposed Django-owned storage and publication contract

This section is a **proposal** for maintainer review. It does not create tables, migrations, workers, or endpoints.

### 11.1 Established rules the proposal must preserve

- Transactions remain the source of truth. Cached `HistoricalPrice` and `FXRate` are read inputs. Dashboard GET handlers do not fetch live market data.
- Finance stays in backend services and `backend/finance/`. The browser does not calculate FIFO, XIRR, TWROR, FX, or valuation.
- Existing `/api/v1` read contracts stay intact. Independent reads remain available.
- All Portfolios is virtual. Saved All Portfolios results use actual membership and must not sum separately saved non-additive metrics.
- Summary and eligible Value History must publish together where Current Value and the eligible last Value History point must agree.
- Pending Investment completion reuses its payment. Pending Redemption receipt replaces the receivable on the actual receipt date.
- Contribution-review writers already lock BankAccount id ascending, then Portfolio id ascending, then `ContributionReviewGuard`. First all-scope guard creation locks the owner row.
- Derived records stay behind Django authorization. No browser-to-database access and no per-user materialized views.
- Schema changes, if later authorized, use Django migrations only.

### 11.2 Proposed logical records

`portfolios` owns storage and refresh orchestration. `analytics` owns Metric Sheet calculation. Existing report services remain calculation truth.

Proposed Django model equivalents of the spec names:

| Logical record | Proposed contents |
|---|---|
| Report set | Owner, scope kind, optional Portfolio id, sorted membership snapshot, display currency, normalized report options, current publication generation. One row per supported identity. |
| Published result | Immutable group/version/section payload, valuation date, revision vector, payload format version, warnings and gaps. JSONB may hold the named result; typed columns hold identity and lookup fields. |
| Source revision | Owner-scoped counters for trades, cash, bank, FD, pending, review, reconciliation, membership, and settings. Shared counters for stock symbol, NAV scheme, benchmark index, FX pair, and asset class. |
| Refresh work | Durable target set, newest generation, earliest dirty date, lease, retry count, and status. |
| Shared outbox | Durable fan-out signal committed with a shared cache write. A dependent result cannot be marked current while outbox lag remains. |

Proposed uniqueness:

- One logical report set per owner + resolved scope + membership identity + display currency + normalized options.
- One result identity per set + group + publication version + section.
- At most one active refresh target per set.
- At most one current and one immediate prior version per group.

Use typed identity columns rather than JSON-only keys. Index foreign keys. Use a partial index for pending refresh work. Keep JSONB as payload, not as the uniqueness key. Do not add GIN indexes unless a later query needs them.

Browser roles must not receive grants on these tables. Application access stays in Django. Least-privilege database roles remain a later operations decision; this audit does not change roles. Row-level security is not the current app authorization model.

### 11.3 Identity, reads, and fallback

A saved read rechecks the authenticated owner, entitlement, current default membership, display currency, and valuation date. An ineligible set is rejected on read immediately, not by later cleanup. A changed default never shows the prior selection's report.

Eligible prior behavior is distinct from that fallback. If the request identity matches a retained set for the same owner, resolved membership, display currency, options, valuation date, and payload format, a saved current or immediate prior result may be returned as **saved** while refresh proceeds. The page is not current until every required group matches the latest revisions. Wrong identity, membership loss, stale valuation date, missing saved result, incomplete writer coverage, untracked sources, unsupported choices, and cap overflow use independent reads immediately.

Proposed later API names from spec #164 remain review-only: a matching-set GET, a version-aware check, and an explicit retry. This audit does not add those endpoints.

### 11.4 Transactional revision and work

A source write, its revision advance, and durable refresh work or shared outbox signal belong in one transaction. A rolled-back write enqueues nothing. Preview/proposal rows that do not change report inputs do not advance valuation revisions.

Owner-scoped writers advance that owner's revisions and enqueue that owner's prepared sets, including All Portfolios when membership includes the Portfolio.

Shared writers advance the shared revision in the same transaction as the cache upsert, then enqueue fan-out. Until every affected set has observed that shared revision, no dependent group is current.

Date rollover is detected by comparing the published valuation date with `current_date()` and enqueueing work without requiring a source write.

### 11.5 Build, lease, coalescing, and publication

Workers claim pending work with a bounded lease and `SKIP LOCKED`. Failure or crash retries idempotently. Coalesce to the newest target and the earliest dirty date. Late completion must not erase newer work.

The worker reads a consistent source snapshot, captures revisions and the valuation date, and computes outside long publication locks. Publication is a short transaction that rechecks revisions, entitlement, membership, valuation date, and job generation. Only a matching build updates current pointers. An older output cannot replace newer data or acknowledge work that arrived mid-build.

Mandatory shared lock order when those rows are co-acquired. Acquire only the rows the transaction actually needs, and never reverse this order:

1. Established contribution-review locks, only when the transaction already needs them: owner row for first all-scope guard creation, then BankAccount ids ascending, then Portfolio ids ascending, then `ContributionReviewGuard`.
2. Shared cache/source rows in stable key order. Shared source writers only.
3. Shared revision rows in stable key order.
4. Shared outbox rows by id.
5. Owner row, only for publication, owner-scoped invalidation, or first-guard bootstrap.
6. Report-set row.
7. Owner-scoped source-revision rows in stable key order.
8. Refresh-work row.

Cross-writer rules:

- An owner-scoped source write keeps any established contribution-review locks, mutates source rows, then co-acquires report-set, owner revisions, and work in the order above. It must not lock shared cache rows.
- A shared source write commits the cache upsert, shared revision, and outbox signal in one transaction. It must **not** take owner, report-set, owner-revision, or refresh-work locks inline.
- An async fan-out claim locks or `SKIP LOCKED`s the outbox first and commits that claim. Per-owner publication then acquires owner, report-set, revisions, and work in the same order. Fan-out must not lock a report-set or work row before the outbox, and must not lock work before the report-set.
- Publication computes outside these locks, then takes the short publication transaction in the same order. It rechecks shared and owner revisions, entitlement, membership, valuation date, and job generation.

Source writers that already take contribution-review locks keep that established order. Dashboard publication must not invent a conflicting order. Advisory locks are unnecessary if row locks follow this order.

Suggested conservative caps for review only. These numbers are not a schema decision:

| Limit | Suggested review cap | Overflow / fallback | Deletion safety |
|---|---|---|---|
| Active prepared sets per owner | 2 | Do not create another set. Independent reads for the extra identity. | Overflow never deletes an existing current set to make room. |
| Retained sets per owner, including obsolete identities | 8 | Stop preparing new identities. Independent reads. | Cleanup may retire an obsolete derived set only after reads reject that identity. |
| Versions per group | 1 current + 1 immediate prior | Extra versions are not published. | Cleanup may delete only derived versions older than the immediate prior. |
| Active refresh target per set | 1 | Coalesce to the newest target and earliest dirty date. | A superseded work row is not a source delete. |
| Worker lease | 30 seconds | Expired lease retries idempotently. | Lease expiry does not delete source or published current rows. |
| Retry count | 5 | Mark the work failed. Independent reads. | Failure does not roll back the already committed source write. |
| Concurrent builds | 2 | Additional work stays queued. | Queue wait is not a reason to serve a wrong-identity saved result. |
| Fan-out batch | 25 owner sets per transaction | Remaining owners stay on the outbox until the next batch. Dependent groups stay not-current while lag remains. | A fan-out batch must not delete cache rows. |
| Outbox claim batch | 10 signals | Unclaimed signals remain durable. | Claim updates status/lease only. |
| Cleanup batch | 50 derived rows per transaction | Later batches continue. Reads still fail closed without waiting for cleanup. | Cleanup deletes only derived report sets, results, completed work, and consumed outbox rows. It must not delete transactions, cash, bank, FD, identities, exception audits, `HistoricalPrice`, `FXRate`, or settings. |
| Obsolete-set age | 7 days after the identity became ineligible | Independent reads immediately on ineligibility. | Age-based cleanup is not authorization. |
| Pending work per owner | 8 | Coalesce further dirty dates onto the existing target. If coalescing cannot record the dirty date, independent reads. | Coalescing must not erase a newer generation or a source row. |

Each of those batches is its own short transaction. A source write, revision advance, and durable work or outbox signal stay in the source transaction. Publication stays in a later short transaction. Cleanup never shares a transaction with a source write.

Membership loss fails closed. Late work for an obsolete membership or valuation date is discarded and must not publish.

### 11.6 Retention and delivery

Keep at most one current and one immediate prior version per group. The prior version exists for recovery and for a later patch contract. This audit does not approve patch delivery. Until patches are verified against full calculator output, a later implementation should start with full authorized group replacement.

Weekly chart storage is out of this ticket. Current daily Value History semantics stay in force.

### 11.7 Later fixture and verification gates

These gates belong to a later implementation ticket. They are not claimed by this audit.

- SQLite pytest for each inventoried writer: dirty dates, no-op replay, rollback enqueueing nothing, Pending Redemption receipt date, Pending Investment payment reuse, membership loss, display-currency change, and date rollover.
- Guarded disposable Postgres for the mandatory lock order, `SKIP LOCKED` leases, concurrent source write during build, superseded publication, and shared-revision fan-out lag. Those fixtures must prove: a shared source write does not wait on owner or report-set locks; publication and fan-out never invert report-set, revision, and work acquisition; two workers can claim different outbox or work rows without blocking each other; a source write during build cannot be acknowledged by the older publication; fan-out lag cannot mark a dependent group current; cleanup of derived rows cannot delete source ledgers or hide an ineligible set from a read.
- Read fixtures that show an eligible same-identity saved or prior result as saved while refresh proceeds, and that immediately fall back for a wrong identity, membership loss, uncovered writer, or cap overflow.
- Parity against the full calculators for default groups, including missing observations, longest prepared ranges, backdated corrections, eligible cash/FD cases, and genuine empty results.
- Authorization tests that refuse another owner's set and an obsolete All Portfolios membership.
- Retention tests that keep only current and immediate prior versions.
- Docs updates listed by spec #164 only after implementation is authorized.
- Hosted saved-display and current-data clocks only under separate staging approval.

---

## 12. Review and approval gates

This inventory is ready for maintainer review. It is not approved.

To close #166, the maintainer must sign off this inventory and the proposed storage contract. Record any later code, schema, or staging approval separately. Closing #166 cannot grant that execution authority.

This audit does not claim that saved Dashboard reports are ready, that prepared results match independent reads, or that any readiness or performance target has been measured.
