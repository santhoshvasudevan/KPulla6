# Database schema reference

Catalog of **project-managed concrete tables** derived from the Django app registry (`INSTALLED_APPS` project apps). Operational rules, caching strategy, and migrations live in [database.md](../database.md). App-level calculation reads: [app-data-dependencies.md](./app-data-dependencies.md).

**Authority:** Django **models + migrations** under `backend/*/` are the source of truth for table names and relationships. [database.md](../database.md) holds operational narrative and may retain phase history — prefer models/migrations when wording conflicts. This page is a readable catalog — not an exhaustive DDL dump, migration census, or row dump.

## PostgreSQL schema vs Django apps

| Concept | What KPulla6 uses |
|---------|-------------------|
| PostgreSQL **schema/namespace** | Application tables live in the default **`public`** schema. There is **no** separate PostgreSQL schema per Django app. |
| Django **app** | Python package + migrations owning models (`portfolios`, `cash`, …). |
| Django **model** / **`db_table`** | One concrete table name (explicit `Meta.db_table` or Django default `app_label_modelname`). |
| Provider-managed (e.g. Supabase) | Schemas such as `pgbouncer` are **not** application tables; backup tooling may exclude them. |

Apply changes with `make migrate` only — never runtime `ALTER TABLE`.

## Inventory summary

Verified with `DJANGO_TEST_USE_SQLITE=1` and `apps.get_app_config(...).get_models()` (no live DB queries required):

| Project app | Concrete models / tables |
|-------------|--------------------------|
| `accounts` | 0 |
| `portfolios` | 11 |
| `cash` | 3 |
| `debt` | 11 |
| `transactions` | 16 |
| `market_data` | 8 |
| `fx` | 1 |
| `analytics` | 0 |
| `settings_app` | 1 |
| `api` | 0 |
| **Total** | **51** |

**Framework / allauth (not project counts):** Django contrib + allauth own tables such as `auth_user`, `auth_group`, `django_session`, `django_content_type`, `django_admin_log`, `django_site`, `account_emailaddress`, `account_emailconfirmation`, `socialaccount_socialaccount`, `socialaccount_socialapp`, `socialaccount_socialtoken`. Portfolio ownership FKs target `auth.User`.

---

## Table roles

| Role | Meaning | Examples |
|------|---------|----------|
| **Ledger / source of truth** | User economic events that drive holdings, cash, and FD state | `transactions`, `cash_ledger_entries`, `cash_movements`, `fixed_deposits` |
| **Cache** | Market/FX inputs refreshed by sync; read APIs must not call live providers | `historical_prices` (including INDEX levels), `fx_rates`, `stock_price_references` |
| **Registry / settings** | Instrument identity, benchmark enablement, user preferences | `assets`, `mutual_fund_profiles`, `folios`, `benchmark_index_config`, `settings` |
| **Review / evidence / import** | Import proposals, contribution coverage, statement/broker audit | `broker_*`, `contribution_*`, `savings_statement_*`, `statement_correction_*` |
| **Sync control** | Fetch leases / cooldowns for providers | `mutual_fund_nav_fetch_states`, `market_data_stockreferencefetchstate` |

---

## Compact relationship map

```
auth.User
  └── portfolios (1:N) ──┬── transactions (1:N)
                         │     ├── mutual_fund_transaction_details
                         │     │     (1:1 transaction; FK → folios)
                         │     ├── stock_transaction_identities
                         │     │     (1:1 transaction; optional FK → assets)
                         │     └── cash_ledger_entries.linked_transaction (optional FK)
                         ├── cash_ledger_entries / cash_transfer_groups
                         ├── folios (FK → assets)
                         ├── fixed_deposits (FK → bank_accounts)
                         │     └── fixed_deposit_settlements
                         │           (1:1 fixed_deposit; FK → bank_accounts;
                         │            optional 1:1 principal/interest cash_movements)
                         └── contribution_* / broker import / pending MF*

assets ──┬── historical_prices (optional nullable FK asset → assets)
         ├── mutual_fund_profiles (1:1 asset)
         └── stock_price_references (FK → assets)

benchmark_index_config     (registry of enabled INDEX symbols)
historical_prices          (cached closes/NAVs/INDEX levels; pair with config above)
fx_rates                   (standalone cache; pair+date unique)
settings                   (1:1 user → AppSettings)
bank_accounts              (optional FK → portfolios; cash_movements; FD lifecycle)
```

**All Portfolios** is virtual (`portfolio_scope=all`) and is never a `portfolios` row.

---

## `portfolios` (11)

| Model | `db_table` | Role | Principal links / notes |
|-------|------------|------|-------------------------|
| `Portfolio` | `portfolios` | Ledger ownership | **Req** `user` → `auth.User`. `cash_aware_enabled`, `base_currency`, `is_default` / `is_active`. Partial unique: at most one `is_default=True` per user. Name `All Portfolios` rejected in `clean()`. |
| `ContributionCoverageCheckpoint` | `contribution_coverage_checkpoints` | Review | **Req** `user`, `created_by`; **opt** `portfolio`, `bank_account`, supersession chain. Broker vs bank checkpoints. |
| `ContributionCoverageConfirmation` | `contribution_coverage_confirmations` | Review | **Req** `user`, `confirmed_by`; **opt** `portfolio`. |
| `ContributionEvidenceRecord` | `contribution_evidence_records` | Review | **Req** `user`, `reviewed_by`; **opt** `portfolio`. Source/counterpart identities. |
| `ContributionReviewGuard` | `contribution_review_guards` | Review | **Req** `user`; **opt** `portfolio`. Unique scope guard. |
| `DashboardValuationPairSet` | `dashboard_valuation_pair_sets` | Derived Dashboard | **Req** `user` (one active pair identity). Membership key, saved currency, `metric=value`, `range=1Y`, no benchmark, payload format, current version, and `serving_enabled` for independent-read rollback. |
| `DashboardValuationPairPublication` | `dashboard_valuation_pair_publications` | Derived Dashboard | **Req** pair set. Immutable version with valuation/range dates, Summary and Value History JSON payloads, optional Metric Sheet, Allocation History, Known Net Contributions, reconciliation, and transaction-review payloads and coverage digests, covered generation/fingerprint, uncovered digest, and the owner, scope, portfolio, membership, and display currency stamped at publication. `identity_proven` is false for legacy rows. Retain current and previous versions only. A stored row is current only when fingerprints match. A missing group does not invalidate the valuation pair. |
| `DashboardLinkedRangeResult` | `dashboard_linked_range_results` | Derived Dashboard | **Req** publication. One non-default daily range (`7D`, `30D`, `YTD`, `3Y`, `5Y`, `ALL`) with Value History payload, optional Metric Sheet payload, coverage digests, and the parent publication identity. Unique per publication and range. At most six rows per retained version. A missing or unproven range does not invalidate the default pair. |
| `DashboardSourceRevision` | `dashboard_source_revisions` | Derived Dashboard | **Req** `user`. Covered generation and fingerprints for the saved pair. Advanced only by the covered transaction create path. |
| `DashboardRefreshWork` | `dashboard_refresh_work` | Derived Dashboard | **Req** pair set (one row). Durable bounded refresh target with generation, earliest dirty date, lease token, and finite retries. |
| `DashboardBootstrapCursor` | `dashboard_bootstrap_cursors` | Derived Dashboard | Named resumable bootstrap cursor. Derive-only; never a source-ledger write. |

---

## `cash` (3)

| Model | `db_table` | Role | Principal links / notes |
|-------|------------|------|-------------------------|
| `CashLedgerEntry` | `cash_ledger_entries` | Ledger | **Req** `portfolio`. **Opt** `linked_transaction`, `transfer_group`, `reverses`. Native currency per row; entry types include settlements, deposits, transfers, coupons, pending MF, etc. |
| `CashTransferGroup` | `cash_transfer_groups` | Ledger | **Req** `source_portfolio`, `target_portfolio`. Cross-portfolio / FX transfer pair metadata. |
| `BrokerSavingsTransfer` | `broker_savings_transfers` | Ledger link | **Req** `user`, `portfolio`, `bank_account`; **req** 1:1 `broker_ledger_entry`, `bank_movement`. Bridges broker cash ↔ bank cash. |

Business rules: [cash-ledger.md](../cash-ledger.md).

---

## `debt` (11)

| Model | `db_table` | Role | Principal links / notes |
|-------|------------|------|-------------------------|
| `BankAccount` | `bank_accounts` | Ledger | **Req** `user`; **opt** `portfolio`. `include_in_portfolio_value`, balances. |
| `CashMovement` | `cash_movements` | Ledger | **Req** `user`, `bank_account`; **opt** `portfolio`, `linked_fixed_deposit`, `reverses`. Bank-side cash events. |
| `FixedDeposit` | `fixed_deposits` | Ledger | **Req** `user`, `portfolio`, `bank_account`; **opt** `renewal_of`. Principal, maturity, status. |
| `FixedDepositInterestPayment` | `fixed_deposit_interest_payments` | Ledger | **Req** FK `fixed_deposit` + FK `bank_account` + **req** 1:1 `cash_movement`. |
| `FixedDepositSettlement` | `fixed_deposit_settlements` | Ledger | **Req** 1:1 `fixed_deposit` + **req** FK `bank_account`; **opt** 1:1 `principal_cash_movement` / `interest_cash_movement`. |
| `FixedDepositPendingPayout` | `fixed_deposit_pending_payouts` | Review/ledger | **Req** 1:1 `fixed_deposit` + FK `bank_account`; **opt** 1:1 `cash_movement`. |
| `FixedDepositRenewalGroup` | `fixed_deposit_renewal_groups` | Ledger | Links old/new FD + settlement. |
| `SavingsStatementProposal` | `savings_statement_proposals` | Import review | **Req** `user`, `bank_account`. Preview/apply artifact. |
| `SavingsStatementObservation` | `savings_statement_observations` | Import review | Rows under a proposal; **opt** posted `movement`. |
| `SavingsStatementBrokerLink` | `savings_statement_broker_links` | Import review | Observation ↔ broker ledger / optional `BrokerSavingsTransfer`. |
| `SavingsFundingDecision` | `savings_funding_decisions` | Review | Classification on a `CashMovement`. |

---

## `transactions` (16)

| Model | `db_table` | Role | Principal links / notes |
|-------|------------|------|-------------------------|
| `Transaction` | `transactions` | Ledger (SoT) | **Req** `portfolio`. Types include BUY/SELL/DIVIDEND/STOCK_SPLIT and broker-only security migration types. |
| `Folio` | `folios` | Registry | **Req** `portfolio`, `asset`. Unique `(portfolio, asset, folio_number)`. |
| `MutualFundTransactionDetail` | `mutual_fund_transaction_details` | Ledger ext | **Req** 1:1 `transaction`; **req** FK `folio`. NAV provenance / verification fields. |
| `PendingMutualFundPurchase` | `pending_mutual_fund_purchases` | Ledger pending | **Req** user/portfolio/folio; **opt** 1:1 `cash_entry`, `completed_transaction`. |
| `PendingMutualFundRedemption` | `pending_mutual_fund_redemptions` | Ledger pending | Same pattern; units / settlement / receipt fields. |
| `PendingMutualFundRedemptionAudit` | `pending_mutual_fund_redemption_audits` | Audit | **Req** redemption; **opt** actor. |
| `SecurityListingMapping` | `security_listing_mappings` | Registry | **Req** user + `asset`; unique `(user, isin, asset)`. |
| `BrokerTradeImportProposal` | `broker_trade_import_proposals` | Import review | **Req** user + portfolio; plan digests / result JSON. |
| `BrokerImportComponent` | `broker_import_components` | Import review (+ Summary provenance) | **Req** portfolio + FK `proposal`; **opt** `transaction`, `ledger_entry`. Summary realized/tax provenance may read components + parent proposal (`realized_breakdown.py`) — not every proposal is itself a transaction. |
| `BrokerTransferLink` | `broker_transfer_links` | Import review | 1:1 outgoing + incoming components. |
| `BrokerSecurityMigration` | `broker_security_migrations` | Import review | Delivery + receipt components + carried cost. |
| `BrokerBondRedemption` | `broker_bond_redemptions` | Import review | Retirement + principal components. |
| `StatementCorrectionProposal` | `statement_correction_proposals` | Review | User/portfolio correction plan. |
| `StatementCorrectionEffect` | `statement_correction_effects` | Review | Per-row effects under a proposal. |
| `StockTransactionIdentity` | `stock_transaction_identities` | Review/registry | **Req** 1:1 transaction; **opt** `asset`. Price-check / review flags. |
| `StockPriceExceptionAudit` | `transactions_stockpriceexceptionaudit` | Audit | Default Django table name. **Opt** identity; **req** actor. |

---

## `market_data` (8)

| Model | `db_table` | Role | Principal links / notes |
|-------|------------|------|-------------------------|
| `Asset` | `assets` | Registry | Unique `(asset_type, symbol)`. Types include STOCK/ETF/MUTUAL_FUND/BOND/INDEX. |
| `MutualFundProfile` | `mutual_fund_profiles` | Registry | **Req** 1:1 `asset`; unique `scheme_code`. |
| `HistoricalPrice` | `historical_prices` | Cache | Unique `(asset_symbol, date)`. **Optional nullable** FK `asset` → `assets`. `asset_type` includes STOCK/INDEX/ETF/MUTUAL_FUND/FX. INDEX rows are the cached index **levels** used with `benchmark_index_config`. |
| `BenchmarkIndexConfig` | `benchmark_index_config` | Registry | Enabled benchmark **symbols** (and metadata) for sync + Metric Sheet selection — not the price series itself. |
| `MutualFundNavFetchState` | `mutual_fund_nav_fetch_states` | Sync control | Per scheme/date lease + cooldown. |
| `PersonalFundCategory` | `market_data_personalfundcategory` | Settings | Default table name. User overrides on `MutualFundProfile`. |
| `StockPriceReference` | `stock_price_references` | Cache (review evidence) | Session OHLC reference quotes per asset/date. Used for transaction price-check / review evidence — not portfolio valuation closes (`historical_prices`). |
| `StockReferenceFetchState` | `market_data_stockreferencefetchstate` | Sync control | Default table name. Fetch lease per asset/date. |

---

## `fx` (1)

| Model | `db_table` | Role | Principal links / notes |
|-------|------------|------|-------------------------|
| `FXRate` | `fx_rates` | Cache | Unique `(from_currency, to_currency, date)`. Read paths use cached rates only. |

---

## `settings_app` (1)

| Model | `db_table` | Role | Principal links / notes |
|-------|------------|------|-------------------------|
| `AppSettings` | `settings` | Settings | **Req** 1:1 `user`. `display_currency`, `tax_rate_percentage`, `last_sync_timestamp`, `dashboard_default_scope`, optional `dashboard_default_portfolio`. |

---

## Apps with no owned tables

| App | Why |
|-----|-----|
| `accounts` | Auth HTTP/session + Google OAuth wiring; uses framework `auth` / allauth tables. Registration also ensures default `portfolios` / `settings` rows (no owned models). |
| `analytics` | Metric Sheet / Compare orchestration in services; reads other apps’ tables. |
| `api` | `/api/v1` URL aggregation + health; routes only; no models. |

---

## Selected invariants (non-exhaustive)

- Transactions remain the investment **source of truth**; prices/FX/NAVs are **caches**.
- Portfolio DELETE soft-deactivates (`is_active=false`); transaction DELETE is hard delete of the row.
- Cash-aware portfolios post settlements atomically with asset transactions ([cash-ledger.md](../cash-ledger.md)).
- Dashboard / holdings / summary / performance / Metric Sheet **GET** paths must not call live market-data providers.
- `backend/finance/` has **no** ORM and no direct DB fetch — services load tables, then pass DTOs into pure math.

## Related docs

- [database.md](../database.md) — targets, Compose, backups, phase narrative
- [app-data-dependencies.md](./app-data-dependencies.md) — which apps read which tables for calculations
- [architecture.md](../architecture.md) — module boundaries
- [backend-module-map.md](./backend-module-map.md) — code locations
- Migrations: `backend/*/migrations/`
