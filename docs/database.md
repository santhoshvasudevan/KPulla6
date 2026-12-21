# Database & Caching Strategy — KPulla6

## Overview
KPulla6 uses **PostgreSQL 17** as the default local Docker Compose fallback image (`postgres:17` on exact named volume `kpulla6_postgres17_data`). Schema is defined by **Django models and migrations** only (no runtime `ALTER TABLE`). Django may still target Supabase via `KPULLA6_DB_TARGET`; Compose staging alone does not imply live restore or cutover.

## Database target selection (#123)

One explicit selector chooses where **application** database commands connect:

| `KPULLA6_DB_TARGET` | Meaning |
|---------------------|---------|
| unset / empty / `legacy` | Legacy local defaults: `DATABASE_URL` or `POSTGRES_*` (unchanged) |
| `local` | Explicit local only: `KPULLA6_LOCAL_DB_*` (ignores `DATABASE_URL` and Supabase vars) |
| `supabase` | Explicit Supabase only: `KPULLA6_SUPABASE_*` + `KPULLA6_SUPABASE_SSL_ROOT_CERT` |

Rules:

- Invalid values or incomplete settings for the **selected** target fail closed. There is **no** automatic fallback to another target.
- Supabase mode forces driver `sslmode=verify-full` and `gssencmode=disable` with an explicit readable CA file. Insecure `KPULLA6_SUPABASE_SSLMODE` overrides are rejected. Discrete host/name/user/port fields reject URL or credential-bearing strings. Ambient libpq routing vars (for example `PGHOSTADDR`) are cleared for explicit local/supabase targets so they cannot steer the destination.
- `DJANGO_TEST_USE_SQLITE=1` always wins (including when cloud config is missing/invalid). Process environment overrides win over `.env` file values (same `load_dotenv` precedence for Make wrappers and Django); Make does not shell-source `.env` for application DB commands. `make dev` forwards documented `VITE_API_BASE_URL` from root/process into the frontend process only when that key is present (including explicit empty); when absent, it is left unset so the frontend Vite dotenv can apply. Backend secrets are never exported.
- Changing the selector requires **restarting Django** (`make stop-backend`, then `make backend` / `make dev`).
- Startup, migrate, seed, market-data sync/`make refresh`, and related app commands print a credential-safe target banner (mode/host/port/name/user/sslmode/gssencmode — never passwords, full URLs, or invalid selector values).
- `make refresh` remains **market-data refresh only**; it is not a backup command. `make dev` aborts before starting backend/docs/frontend if migrate fails.

### `make dev` vs isolated SQLite tests

- **`make dev` / `make refresh` / `make migrate`:** use the selected **real** database (legacy local Docker, explicit local, or Supabase). They are not automatically isolated scratch sessions.
- **`make test-backend` / pytest:** force in-memory SQLite via `DJANGO_TEST_USE_SQLITE=1` and never use live local or cloud portfolio data. The Make target does not source `.env`. Incomplete Supabase probes isolate dotenv at a disposable project root; production commands still load the real project-root `.env`.

### Local container maintenance vs application target

These Make targets always operate on the Compose service `postgres` (`kpulla6_postgres`) and do **not** follow `KPULLA6_DB_TARGET`:

- `make db`, `make db-stop`, `make db-logs`, `make db-shell`, `make db-reset`
- `make backup-db`, `make db-safety-check`

When `KPULLA6_DB_TARGET=supabase`, application commands **do not** silently start or mutate the local Docker database; they skip `docker compose up` for Postgres.

### Supabase recovery-backup prepare (#125)

`make backup-supabase` (default) reads an **explicit** Supabase source (`KPULLA6_SUPABASE_*`, optional `KPULLA6_SUPABASE_BACKUP_DB_*`, optional all-or-none backup endpoint override) independent of the app selector and SQLite override. It selects an allowlisted client/verifier image from the verified source major (`postgres:16` or `postgres:17`), writes a private prepare artifact under `backups/supabase-prepare/`, verifies restore into an owned disposable database on the **same major**, and stops with status `prepared_not_completed_set`. Exact provider schema `pgbouncer` (owner `pgbouncer`) may exist on source and is excluded from dump/verifier.

**Approved local replace (`#126`):** `make backup-supabase REPLACE_PREPARED=backups/supabase-prepare/<stamp>` consumes that prepare artifact only after TTY approval bound to the prepared digest, a verified local-pre dump (scratch-restored), and a positively identified Compose `kpulla6_postgres` destination pinned by inspected published port + **exact** PGDATA named volume (`kpulla6_postgres_data` for PG16 or `kpulla6_postgres17_data` for PG17, matched to verified server major) + socket/host SQL identity (never the app selector, cloud host, or ambient `POSTGRES_PORT`). Clients always use `127.0.0.1`; the existing Compose `5432:5432` wildcard publish is accepted after identity proof (harness still requires explicit loopback + tmpfs). Host guard refuses any visible Django `manage.py runserver` on this Mac (any worktree/checkout, port, or target; Compose DB is shared) even without a DB session; plus DB idle checks; cutover stages via owned scratch rename dumps (no COPY-payload text rewrite), fences with `ALLOW_CONNECTIONS=false` through swap/verify/manifest, then opens only after durable accept or confirmed rollback (no session force-kill). It publishes a completed set under `backups/supabase-completed/` (cloud + local-pre) and retains the latest three completed sets by success time. Failed/declined runs leave local unchanged and never evict last-good sets. See [Prepare](how-to/supabase-backup-prepare.md) and [Replace](how-to/supabase-backup-replace.md).

### Secure Supabase setup and synthetic rehearsal (#124)

Owner checklist (endpoint choice, TLS/CA, roles, Data API off, version safe-stop, migration plan, authorization boundaries for real import/cutover): [Secure Supabase setup and migration rehearsal](how-to/secure-supabase-setup-and-migration-rehearsal.md). Synthetic disposable dump/restore proof: `backend/tests/test_supabase_migration_rehearsal.py` (same-major; never Compose `kpulla6_postgres`). Disposable **16→17** initial-migration proof with major-17 `pg_dump`/`pg_restore`: `backend/tests/test_supabase_pg16_to_17_rehearsal.py` (`kpulla6_127_*`). Disposable **17→17** prepare/replace recovery proof: `backend/tests/test_supabase_pg17_recovery.py` / `./scripts/acceptance/run_supabase_pg17_recovery.sh`. `#125`/`#126` are same-major only (16 or 17) and still refuse PG17→PG16. Live provisioning and cutover remain separately authorized (`#127`).

## PostgreSQL (Docker Compose)
- Service: `postgres` in `docker-compose.yml` (container `kpulla6_postgres`, publish `5432:5432`)
- Image: `postgres:17`
- PGDATA volume: exact Docker Name `kpulla6_postgres17_data` (Compose `name:`; never mount the legacy PG16 volume on this engine)
- Preserved PG16 project volume for this checkout (rollback only; do not delete): `kpulla6_kpulla6_postgres_data` (Compose project-prefixed Name for legacy key `kpulla6_postgres_data`)
- Default database: `portfolio_insight_kpulla6`
- Connection: legacy `DATABASE_URL` / `POSTGRES_*`, or explicit `KPULLA6_LOCAL_DB_*` / `KPULLA6_SUPABASE_*` per selector above
- Staged status: empty until Orcha separately initializes schema, takes pre-replacement backup, and receives exact restore approval — see [Replace how-to](how-to/supabase-backup-replace.md#staged-pg17-compose-fallback)
- **pgAdmin:** optional inspection UI only

## Migrations & bootstrap
```bash
make migrate    # apply migrations
make seed       # idempotent seed (Default Portfolio, AppSettings, benchmarks)
make bootstrap  # db + migrate + seed
```

## Tables (Phase 2 — implemented)

| Table | Django model | App |
|-------|----------------|-----|
| `portfolios` | `Portfolio` | `portfolios` |
| `transactions` | `Transaction` | `transactions` |
| `historical_prices` | `HistoricalPrice` | `market_data` |
| `benchmark_index_config` | `BenchmarkIndexConfig` | `market_data` |
| `mutual_fund_nav_fetch_states` | `MutualFundNavFetchState` | `market_data` |
| `fx_rates` | `FXRate` | `fx` |
| `settings` | `AppSettings` | `settings_app` |
| `assets` | `Asset` | `market_data` (MF-1) |
| `mutual_fund_profiles` | `MutualFundProfile` | `market_data` (MF-1) |
| `folios` | `Folio` | `transactions` (MF-1) |
| `mutual_fund_transaction_details` | `MutualFundTransactionDetail` | `transactions` (MF-1) |
| `pending_mutual_fund_purchases` | `PendingMutualFundPurchase` | `transactions` (#108) |
| `cash_ledger_entries` | `CashLedgerEntry` | `cash` (Cash-1) |
| `cash_transfer_groups` | `CashTransferGroup` | `cash` (Cash-1) |
| `broker_savings_transfers` | `BrokerSavingsTransfer` | `cash` (#87) |
| `bank_accounts` | `BankAccount` | `debt` (FD-1) |
| `fixed_deposits` | `FixedDeposit` | `debt` (FD-2) |
| `cash_movements` | `CashMovement` | `debt` (FD-ACC-1) |

### Portfolio
- Real portfolios only; **`All Portfolios` is virtual** and must not be stored (`Portfolio.clean()` rejects that name).
- **`user` FK** (`auth.User`): each portfolio belongs to one user; transactions scope through portfolio ownership.
- Default portfolio constraint: at most one `is_default=True` **per user** (partial unique constraint).
- Seed: `python manage.py seed_initial_data` creates **Default Portfolio** (`EUR` base currency).

### Transaction
- Required `portfolio` FK (`PROTECT`); source of truth for holdings.
- Types: `BUY`, `SELL`, `DIVIDEND`, `STOCK_SPLIT`.
- Monetary fields use `DecimalField`; dates use `DateField`.
- **Stock splits:** `split_from` and `split_to` are the canonical persisted fields (KPulla5 `conversion_ratio` / `needs_review` are **not** modeled in KPulla6). CSV `SWAP` pairs and direct `STOCK_SPLIT` rows populate these fields; `quantity`/`price_per_share` default to `0` for split rows. On CSV direct `STOCK_SPLIT`, `currency` is set to `EUR` for schema consistency only (not valuation input).
- API DELETE removes the transaction row (hard delete). Portfolio DELETE only sets `portfolios.is_active=false`.
- **FIFO calculations** (Phase 6–7): fees are not included in lot cost basis (KPulla5 parity). Holdings APIs consume `backend/finance/` via `transactions/finance_adapter.py`.
- **Valuation input** (Phase 7–9): holdings and summary read latest or date-range `historical_prices` (`asset_type=STOCK`); summary timeseries forward-fills missing calendar days from prior cached rows; FX from `fx_rates` with same-date lookup and up to 7-day backfill for gaps.

### HistoricalPrice
- Cached market closes (not user-entered valuation).
- `asset_type`: `STOCK`, `INDEX`, `ETF`, `FX`, `MUTUAL_FUND` (MF-1).
- **Unique:** `(asset_symbol, date)` — unchanged in MF-1.
- Optional nullable `asset` FK → `assets` (MF-1); existing rows remain null; stock sync unchanged.
- **Stock sync coverage:** `sync_prices` / `POST /api/v1/prices/refresh` sync symbols from stock/ETF transactions only (excludes mutual fund rows and AMFI scheme codes). MF NAVs use `sync_mutual_fund_navs` / `sync_market_data` MF path. Fetch from earliest transaction date when no rows exist, or when the earliest cached price date is after the earliest transaction date (backfill gap). When cached prices already start at or before the first transaction, sync continues incrementally from latest cached date + 1. Read APIs never trigger sync.
- **Benchmark sync coverage:** `sync_benchmarks` / combined `sync_market_data` use `asset_type=INDEX` rows. Anchor = earliest transaction date (stocks and mutual funds). Same incremental/backfill rules as stocks (latest cached + 1 when continuous; backfill from anchor when cache starts later). Read APIs never trigger sync.

### Asset (MF-1)
- Canonical instrument registry.
- `asset_type`, `symbol` (AMFI `scheme_code` for MFs), `display_name`, `currency`, `provider`, `provider_symbol`, `primary_asset_class`, `region`, `is_active`.
- **Unique:** `(asset_type, symbol)`.

### MutualFundProfile (MF-1)
- One-to-one with `Asset` where `asset_type=MUTUAL_FUND`.
- `scheme_code` (unique), `scheme_name`, optional AMC metadata (`fund_house`, `scheme_type`, `scheme_category`, ISINs, `direct_or_regular`, `growth_or_idcw`).

### Folio (MF-1)
- Scoped to `(portfolio, asset, folio_number)`.
- **Unique:** `(portfolio, asset, folio_number)`.
- Required for `MutualFundTransactionDetail` (folio-level MF tracking).

### MutualFundTransactionDetail (MF-1; wired MF-3)
- One-to-one with `Transaction`; links to `Folio`.
- `investment_date`, `nav_date`, `nav`, `units_allotted`, `paid_value`, `market_value`.
- `nav_verification_status`: `NOT_VERIFIED` (default), `VERIFIED`, `NAV_MISSING`, `NAV_MISMATCH`, `VALUE_MISMATCH`, `WARNING_ACCEPTED`; legacy `OK`, `WARNING`, `UNCHECKED`.
- `nav_verification_message`: human-readable detail when status is not `VERIFIED`.
- MF-6 validation on write compares entered `nav` and `market_value` to cached `historical_prices` (`MUTUAL_FUND`, same `scheme_code` + `nav_date`); DB only, no external provider.
- NAV provenance (#50, migration `transactions.0006`, additive and reversible): `nav_source` (`PROVIDER_CACHE`, `PROVISIONAL_USER`, `UNKNOWN` default — existing rows are not backfilled), `provisional_confirmed_at`, `provisional_confirmed_by` (FK user, `SET_NULL`), `provisional_failure_reason`, `provisional_attempt_id`. New cache-path writes set `PROVIDER_CACHE` (and clear `provisional_*` on an edited provisional row, #51); a provisional BUY or SELL sets `PROVISIONAL_USER`. Provisional NAVs are never copied into `historical_prices`.
- `trade_tax` (#88, migration `transactions.0007`, nullable): signed tax on a broker stock or ETF trade. Null on ordinary rows. Positive is a tax cost and negative is a refund. It is not part of `fees`.

### PendingMutualFundPurchase (#108)

- `pending_mutual_fund_purchases` (migration `transactions.0013`). One owned portfolio, folio, payment date, optional intended NAV date, and positive paid value. No NAV and no units. Unique `(user, client_request_id)` when the request id is present.
- Optional one-to-one `cash_entry`. Cash-aware portfolios post `CashLedgerEntry.entry_type` `PENDING_MF_PURCHASE` (`cash.0008`) for the paid value on the payment date. A non-cash-aware portfolio leaves `cash_entry` empty.
- Completion (#109, migration `transactions.0014`) sets `completed_transaction` (one-to-one, `PROTECT`), `completion_request_id`, and `completed_at`. Unique `(user, completion_request_id)` when the request id is present. The cash row's type becomes `BUY_SETTLEMENT` and its amount and date stay. Deleting the completed transaction is refused while this link exists.

### Broker stock import (#88)

- `security_listing_mappings`: one user, ISIN, and active `Asset`. Unique `(user, isin, asset)`. This is the verified listing identity. The security description is not stored as a match key.
- `broker_trade_import_proposals`: the authenticated preview for one portfolio. Holds the source text, selection list, migration pair list, plan digest, and history digest. `OPEN` until apply. Applying stores `result_json`. Preview does not create trades.
- `broker_import_components`: unique `(portfolio, provider_reference, component_role)`. Trade roles are `SECURITY_MOVEMENT`, `CASH_SETTLEMENT`, and `EXCLUDED_CANCELLATION`. Corporate roles are `STOCK_SPLIT`, `ZERO_COST_RECEIPT`, `CANCELLATION`, `REPLACEMENT`, `MIGRATION_DELIVERY`, and `MIGRATION_RECEIPT`. Bond roles are `COUPON`, `BOND_RETIREMENT`, and `BOND_PRINCIPAL`. Nontrade roles include `CASH_DEPOSIT`, `CASH_WITHDRAWAL`, `DIVIDEND`, `INTEREST`, `FEE`, `FEE_REFUND`, `TAX`, `TAX_REFUND`, `TRANSFER_IN`, and `TRANSFER_OUT`. `CashLedgerEntry.entry_type` includes `FEE_REFUND` (`cash.0007`). A nullable `ledger_entry` points at the posted cash row. The original source line and normalized fields stay on the component.
- `broker_transfer_links` (#89, migration `transactions.0008`): one owned transfer-out component and one owned transfer-in component. The link does not create a ledger row.
- `broker_security_migrations` (#91, migration `transactions.0009`): one owned delivery component and one owned receipt component in the same portfolio. Stores the quantity and the FIFO cost moved. The link does not create a ledger row. `transactions.type` accepts `SECURITY_DELIVERY` and `SECURITY_RECEIPT` for that native pair. Public create, update, and generic CSV reject those types.
- `broker_bond_redemptions` (#92, migration `transactions.0010`): one owned retirement component and one owned principal component. Stores the quantity and the principal amount. The principal component points at the sale's `SELL_SETTLEMENT`. The link does not create a second cash row. `broker_trade_import_proposals.redemption_json` stores the explicit pair. `Asset.asset_type` includes `BOND` (`market_data.0008`). `CashLedgerEntry.entry_type` includes `COUPON` (`cash.0006`).

### Savings statement import (#90)

- `savings_statement_proposals` (migration `debt.0016`): one review of a `type,date,amount` file for one owned savings account and currency. Holds the file hash, history digest, plan digest, source text, and decisions. `OPEN` until apply. Applying stores `result_json`.
- `savings_statement_observations`: one accepted statement row. Identical date, type, and amount values stay as separate rows. `posted` is true only when this row created a cash movement.
- `savings_statement_broker_links` (migration `debt.0017`): one observation and one outgoing broker ledger entry. A broker-to-savings transfer is the same outgoing entry, not a second claim. The ledger entry and, when present, the transfer are unique. The link does not create cash.
- Statement cash uses `CashMovement` types `SAVINGS_DEPOSIT`, `SAVINGS_WITHDRAWAL`, `SAVINGS_INTEREST`, and `SAVINGS_MOVEMENT`. These are not manual API types.

## MF-7 — Classification (implemented)

| Field | Usage |
|-------|--------|
| `Asset.primary_asset_class` | Canonical MVP class; explicit value wins over inference |
| `MutualFundProfile.scheme_category`, `scheme_type`, `scheme_name` | Inputs for conservative inference when class unset/`UNKNOWN` |
| Inference helper | `finance/mutual_fund_classification.py` (pure); bridge `market_data/mutual_fund_classification_bridge.py` |
| On MF txn create/update | `maybe_apply_inferred_asset_class` sets `Asset.primary_asset_class` only when not already explicit |
| Holdings/asset detail | Expose `primary_asset_class`, `classification_source`, optional `classification_notes` on MF rows only |

**Deferred:** exposure breakdown (equity/debt %), tax classification, allocation chart wiring.
- Created/updated via `POST/PUT /api/v1/transactions` with `asset_type=MUTUAL_FUND` (`transactions/mutual_fund_services.py`).
- **Mapping:** `Transaction.date=nav_date`, `quantity=units_allotted`, `price_per_share=nav`, `asset_symbol=scheme_code`, `currency` default `INR`.
- **Fees:** when omitted on MF create/update, `fees = paid_value - market_value` (error if negative).

### PrimaryAssetClass (MF-1 enum)
- `EQUITY`, `DEBT`, `HYBRID`, `LIQUID`, `COMMODITY`, `OTHER` — on `Asset.primary_asset_class`; hybrid not auto-mapped to equity.

### FXRate
- Cached FX for date-based conversion.
- **Unique:** `(from_currency, to_currency, date)`.
- **Sync coverage:** `sync_fx_rates` fetches from `earliest_required_fx_date` (transactions + stock price currencies) when no rows exist or when required date precedes earliest cached row; otherwise incremental from latest cached date + 1. Read APIs use same-date lookup with up to 7-day prior fill — never trigger sync.

### BenchmarkIndexConfig
- **Unique:** `symbol`.
- Seeded defaults: `^GSPC`, `^IXIC`, `^DJI`, `^STOXX50E`, `^GDAXI`, `^NSEI` (Nifty 50), `^BSESN` (BSE Sensex).

### AppSettings
- **One row per user** (`OneToOneField` to `auth.User`): `tax_rate_percentage`, `display_currency` (`EUR` default), `dashboard_default_scope` (`all` default), optional `dashboard_default_portfolio`.
- Supported display currencies: `EUR`, `USD`, `INR`, `GBP`, `CHF`.
- Dashboard default is a per-user preference for the Dashboard only. `dashboard_default_scope=all` means virtual All Portfolios. `portfolio` stores an owned Portfolio foreign key; reads hide the id when that Portfolio is no longer active or owned. Migration `settings_app.0004_appsettings_dashboard_default` is additive and leaves existing currency/tax rows unchanged. It is not applied to live databases by this change.
- Legacy singleton row migrated to initial owner `santhoshkgvasudevan@gmail.com`.
- `last_sync_timestamp` updated after successful full `sync_market_data` / stock sync.

## Caching strategy (unchanged intent)
- Historical closes and FX in DB; incremental sync via `sync_prices`, `sync_benchmarks`, `sync_fx_rates`, or `POST /api/v1/prices/refresh`.
- Mutual fund NAVs: incremental sync via `sync_mutual_fund_navs` (MF-2); cached as `historical_prices` rows with `asset_type=MUTUAL_FUND`.
- Unique keys: `(asset_symbol, date)` on `historical_prices`; `(from_currency, to_currency, date)` on `fx_rates`.
- Benchmark rows use `asset_type=INDEX`; stock rows use `STOCK`; MF NAV rows use `MUTUAL_FUND`.
- No live external API calls during summary/performance/holdings read APIs; benchmark overlay uses `historical_prices` with `asset_type=INDEX` only.
- NAV lookup helpers (`latest_nav_for_asset`, `list_mutual_fund_navs_in_range`) read DB only — never call AMFI on read.

## MF-2 — NAV cache and sync (implemented)

| Component | Location |
|-----------|----------|
| Provider abstraction | `mutual_fund_nav_provider.py` — live `AmfiNavProvider` (MFAPI); `amfi_nav_parser.py` — JSON parsing |
| External fetch | MFAPI `GET /mf/{scheme_code}/latest` and `GET /mf/{scheme_code}?startDate=&endDate=` — sync paths only |
| Sync service | `market_data/services/mutual_fund_nav_sync.py` — `sync_mutual_fund_navs`, `sync_one_mutual_fund`, `upsert_mutual_fund_nav` |
| Latest NAV lookup | `market_data/nav_lookup.py` — `latest_nav_for_asset`, `NavLookupResult` |
| Range lookup | `market_data/nav_repository.py` — `list_mutual_fund_navs_in_range` |
| Management command | `python manage.py sync_mutual_fund_navs` — optional `--scheme-code` filter |

**Sync rules (MF-2):**
- Syncs only active `MutualFundProfile` rows present in DB.
- Incremental: latest cached NAV date + 1 day, else earliest `MutualFundTransactionDetail.nav_date` / matching `Transaction.date`.
- Skips profiles with no anchor date and no cached NAV.
- Upserts `HistoricalPrice`: `asset_symbol=scheme_code`, `asset_type=MUTUAL_FUND`, `close_price=NAV`, `currency=INR`, `source=amfi`, optional `asset` FK.
- Provider failure per scheme does not abort batch; stock/FX/benchmark sync unchanged.
- External provider used **only** in sync path (management command / injected provider), not in read APIs.

**Later phases:** `POST /api/v1/nav/refresh`, `sync_market_data` MF inclusion (MF-9), summary/performance MF metrics — see `docs/current-state.md`.

## MF-4 — Holdings and asset detail read path (implemented)

| Step | Behavior |
|------|----------|
| Source transactions | `Transaction` rows with `MutualFundTransactionDetail` (BUY/SELL only for FIFO) |
| Grouping key | `(scheme_code, folio_number)` via `MutualFundTransactionDetail.folio` |
| Display metadata | `MutualFundProfile.scheme_name` via `Folio.asset` |
| Latest valuation | `latest_nav_for_asset(scheme_code)` → latest `HistoricalPrice` where `asset_type=MUTUAL_FUND` |
| Missing NAV | `nav_status=nav_missing`, `price_status=price_missing`, `current_value=null` when units remain (closed positions stay `0`) |
| Provisional overlay (#50/#51) | `finance/mutual_fund_valuation.py` (rows adapted by `portfolios/mf_valuation.py`): a folio's `PROVISIONAL_USER` BUY or SELL NAV wins over an older provider NAV until the next cached NAV (same-date provider wins); per folio, so other folios/portfolios/users are unaffected |
| Currency | INR on MF holding rows; `fx_status` follows display vs holding currency (same rules as stocks) |

Stock holdings continue to use `Transaction.asset_symbol` grouping and `latest_historical_price` (`asset_type=STOCK`).

## MF-5 — Summary and performance read path (implemented)

| Step | Behavior |
|------|----------|
| Grouping | MF positions per `(scheme_code, folio_number)` in summary/performance builders |
| Latest value | `latest_mutual_fund_navs_by_scheme` → `HistoricalPrice` (`MUTUAL_FUND`) |
| Range NAV | `list_mutual_fund_navs_for_schemes` for timeseries; forward-fill last known NAV per calendar day; provisional overlay per folio (#50) |
| Valuation date | `Transaction.date` = `nav_date`; cash-flow date = `MutualFundTransactionDetail.investment_date` |
| Cash flows | BUY `−paid_value`, SELL `+paid_value` on `investment_date` (INR, converted via cached FX) |
| FIFO P/L | NAV × units cost basis (same as holdings); fees excluded from FIFO per existing finance rules |

## Testing
- `make test` uses in-memory SQLite (`DJANGO_TEST_USE_SQLITE=1`).
- Phase 2 tests: `backend/tests/test_models_phase2.py`.
- MF-2 tests: `backend/tests/test_mutual_fund_nav_sync.py`.

---

## Planned — Indian Mutual Funds (MF-3+; not yet implemented)

Full design: [mutual-funds.md](./mutual-funds.md). MF-1 schema and MF-2 NAV cache/sync are in place; items below are deferred.

### Deferred: `HistoricalPrice` unique constraint

MF-1 kept `(asset_symbol, date)` unchanged. A future phase may add `asset_type` to the unique key if symbol collision across types becomes a problem. Stock/index price tests and sync remain on `(asset_symbol, date)` with type-filtered lookups.

### Deferred: `transactions.asset_id`

Nullable FK from `Transaction` → `Asset` for MF rows — not added in MF-1. Stock flows continue via `asset_symbol` only.

### Mutual fund NAV sync path (MF-2 + MF-9)

| Path | External calls | Notes |
|------|----------------|-------|
| `sync_mutual_fund_navs` command | Provider in sync only | Incremental upsert to `historical_prices` (`asset_type=MUTUAL_FUND`) |
| `POST /api/v1/nav/refresh` | Provider in sync only | Optional `scheme_codes` filter |
| `POST /api/v1/nav/fetch-missing` | Provider for one scheme/date | Rechecks cache; upserts only that exact-date INR row. `mutual_fund_nav_fetch_states` (unique `scheme_code`+`nav_date`) stores in-flight claim (30s), 60s cooldown, and last unsuccessful `attempt_id`/user (#49). Only the current `in_flight_token` holder may write the cache row or state; a superseded request changes nothing (#60) |
| `sync_market_data` / `force-sync` | Provider in sync only | MF NAV included by default; `--skip-mutual-funds` opts out |
| Holdings / summary / performance / transactions reads | **None** | `latest_nav_for_asset`, `list_mutual_fund_navs_*` — DB only |

### Planned settings (MF-10+)

| Column | Notes |
|--------|-------|
| `mutual_fund_grouping` | `SCHEME_AND_FOLIO` (default) \| `SCHEME_ONLY` on `AppSettings` or portfolio settings |

### Planned future tables (not MVP)

| Table | Purpose |
|-------|---------|
| `mutual_fund_exposure` | Optional equity/debt/other % breakdown per scheme |
| Tax classification fields | Separate from `primary_asset_class`; MF tax phase TBD |

---

## Cash Ledger (Cash-1 schema — implemented)

Full design: [cash-ledger.md](./cash-ledger.md). HTTP APIs and summary/performance integration remain **Cash-2+**.

### `portfolios` extension

| Column | Notes |
|--------|--------|
| `cash_aware_enabled` | `BooleanField`, DB default `false` — preserves existing rows; **new** portfolios created `true` in services (Cash-4A.1) unless explicitly `false` |

Migration: `portfolios/migrations/0003_portfolio_cash_aware_enabled.py` (no Cash-4A.1 data migration)

**`portfolios.id`:** globally unique surrogate PK across all users. Related tables (`transactions`, `cash_ledger_entries`, …) use `portfolio_id` FK. Do not assign per-user `id=1` defaults. Optional future UI-only fields: `portfolio_number` or `display_order` per user if raw IDs are shown in the product.

### Django app: `cash`

| Table | Model |
|-------|--------|
| `cash_ledger_entries` | `CashLedgerEntry` |
| `cash_transfer_groups` | `CashTransferGroup` |
| `broker_savings_transfers` | `BrokerSavingsTransfer` |

Migration: `cash/migrations/0001_initial.py`

### `cash_ledger_entries` — `CashLedgerEntry`

| Column | Type / notes |
|--------|----------------|
| `id` | PK |
| `portfolio_id` | FK → `portfolios` (`PROTECT`) |
| `date` | `DateField` |
| `currency` | `CharField(3)` — must be in `SUPPORTED_CASH_CURRENCIES` (20 codes) |
| `entry_type` | `CashEntryType` choices |
| `amount` | `DecimalField` — signed: positive increases cash, negative decreases |
| `source_of_funds` | Optional string |
| `linked_transaction_id` | Nullable FK → `transactions` (`PROTECT`) |
| `transfer_group_id` | Nullable FK → `cash_transfer_groups` (`PROTECT`) |
| `note` | Optional text |
| `is_reversal` | `BooleanField` — reversal row (CASH-CORR-1A) |
| `reverses_id` | Nullable self-FK — original entry reversed |
| `reversal_reason` | Audit text |
| `created_at` / `updated_at` | Timestamps |

Migration: `cash/migrations/0003_cashledgerentry_reversal_fields.py`

**Indexes:** `(portfolio_id, currency, date)`, `(portfolio_id, date)`, `(linked_transaction_id)`.

User scoping: via `portfolio.user`.

### `cash_transfer_groups` — `CashTransferGroup`

| Column | Notes |
|--------|--------|
| `source_portfolio_id` / `target_portfolio_id` | FK → `portfolios`; must differ; same `user` |
| `source_currency` / `target_currency` | Supported cash codes |
| `source_amount` / `target_amount` | Positive decimals |
| `user_rate` | Optional |
| `fees` / `fee_currency` | Optional fee metadata |
| `date` | Transfer date |
| `note` | Optional |

HTTP transfer write APIs: **Cash-8**.

### `broker_savings_transfers` — `BrokerSavingsTransfer` (#87)

| Column | Notes |
|--------|--------|
| `user_id` | Owner. Unique with `request_key` |
| `portfolio_id` | Single real portfolio |
| `bank_account_id` | Linked savings account |
| `transfer_date` | Value date of both legs. The write API accepts today or earlier only |
| `currency` / `amount` | Same-currency positive amount |
| `direction` | `BROKER_TO_SAVINGS` only |
| `request_key` | Caller idempotency key, max 64 characters |
| `payload_digest` | SHA-256 of the canonical economic payload |
| `broker_ledger_entry_id` | One-to-one `TRANSFER_OUT` |
| `bank_movement_id` | One-to-one savings `TRANSFER_IN` credit |
| `note` | Optional |

Migration: `cash/migrations/0005_broker_savings_transfer.py`. Legs use `PROTECT`. This table is not a `cash_transfer_groups` row.

### Supported cash currencies (20)

`EUR`, `USD`, `INR`, `GBP`, `CHF`, `JPY`, `CNY`, `CAD`, `AUD`, `HKD`, `SGD`, `KRW`, `BRL`, `MXN`, `ZAR`, `SEK`, `NOK`, `DKK`, `PLN`, `AED` — `cash.constants.SUPPORTED_CASH_CURRENCIES`.

Ledger stores **native currency balances**; display conversion uses cached `fx_rates` only (no collapse into display currency in storage).

**Pure finance:** `finance/cash.py` — balance helpers (no Django). **ORM service:** `cash/services.py` (no HTTP in Cash-1).

**`linked_transaction`:** `PROTECT` on `transactions.Transaction`.

**Signed `amount`:** positive increases cash; `clean()` validates sign by `entry_type`.

---

## Fixed Deposits (FD-1 / FD-2 — implemented)

Full MVP spec: [fixed-deposits.md](./fixed-deposits.md).

| Table | Model | App |
|-------|--------|-----|
| `bank_accounts` | `BankAccount` | `debt` |
| `fixed_deposits` | `FixedDeposit` | `debt` |

Migration: `debt/migrations/0001_initial.py`

**MVP valuation:** FD principal only — no interest accrual in portfolio value. `BankAccount.current_balance` is **ledger-derived** when `cash_movements` exist (FD-ACC-1+).

---

## Fixed Deposits — Accounting (FD-ACC-1..10A implemented)

Full design: [fixed-deposits-accounting.md](./fixed-deposits-accounting.md).

### `cash_movements` — `CashMovement` (FD-ACC-1)

| Column | Notes |
|--------|--------|
| `user_id` | FK → `auth.User` |
| `bank_account_id` | FK → `bank_accounts` (`PROTECT`) |
| `portfolio_id` | Nullable FK → `portfolios` |
| `movement_type` | `OPENING_BALANCE`, `MANUAL_DEPOSIT`, `MANUAL_WITHDRAWAL`, `FD_OPENING`, `FD_OPENING_REVERSAL`, `FD_INTEREST`, `FD_INTEREST_REVERSAL`, `REVERSAL`, `FD_MATURITY_*`, `FD_CLOSURE_*`, `TRANSFER_IN`, `TRANSFER_OUT`, `ADJUSTMENT` |
| `amount` | Positive decimal |
| `direction` | `CREDIT` / `DEBIT` |
| `currency` | Must match bank account |
| `movement_date` | Effective date |
| `linked_fixed_deposit_id` | Nullable; reserved |
| `source` | `MANUAL` / `SYSTEM` |
| `is_reversal` / `reverses_id` | Reversal chain; `reversal_reason` (FD-ACC-10B) |

Migration: `debt/migrations/0002_cash_movement.py`

**Balance:** `BankAccount.current_balance` cached from ledger sum (`debt/bank_ledger_services.py`, `finance/bank_cash.py`). Manual `current_balance` PUT rejected when ledger rows exist.

---

## Implemented — FD Accounting Phase 1 (FD-ACC-1..10A)

Full design: [fixed-deposits-accounting.md](./fixed-deposits-accounting.md).

Bank-account cash ledger is **separate** from portfolio `cash_ledger_entries` (user-scoped vs portfolio-scoped).

### Tables (FD-ACC-1..6)

| Table | Model | Purpose |
|-------|--------|---------|
| `cash_movements` | `CashMovement` | **Done** (FD-ACC-1) |
| `fixed_deposit_interest_payments` | `FixedDepositInterestPayment` | **Done** (FD-ACC-4) — gross/tax/net; OneToOne `cash_movement`; `is_reversed`, `reversed_at` (FD-ACC-10B) |
| `fixed_deposit_settlements` | `FixedDepositSettlement` | **Done** (FD-ACC-5) — maturity/closure proceeds |
| `fixed_deposit_renewal_groups` | `FixedDepositRenewalGroup` | **Done** (FD-ACC-6) — renewal audit trail |
| `fixed_deposit_pending_payouts` | `FixedDepositPendingPayout` | **Done** (#45, migration `debt.0015`) — one per completed term; `PENDING`/`CONFIRMED`; suggested vs actual gross/tax/net; nullable linked `cash_movement`; unique `(user, client_request_id)`; discrepancy fields (`discrepancy_status` `NONE`/`OPEN`/`RESOLVED`, signed `discrepancy_amount`, `resolution_comment`, `resolved_at`) used by the #46 resolve workflow (no schema change in #46) |

### `FixedDeposit.status` (FD-ACC-5, FD-ACC-10A)

| Status | Notes |
|--------|--------|
| `ACTIVE` | Live FD; principal contributes |
| `MATURED` | Marked matured; unsettled; principal still contributes |
| `MATURED_SETTLED` | Maturity settlement recorded; principal no longer contributes |
| `CLOSED` | Early closure settlement recorded; principal no longer contributes |
| `CANCELLED` | Mistaken FD cancelled (FD-ACC-10A); `FD_OPENING` reversed; principal no longer contributes; row retained for audit |

Migration: `debt/0006_fd_cancellation` adds `CANCELLED` and `FD_OPENING_REVERSAL` movement type.

Migration: `debt/0007_reversal_framework` adds `REVERSAL`, `FD_INTEREST_REVERSAL`, `reversal_reason`, interest payment reversal fields.

### `CashMovement.movement_type` — reversal types (FD-ACC-10A / FD-ACC-10B)

| Type | Direction | Effect | When |
|------|-----------|--------|------|
| `FD_OPENING_REVERSAL` | CREDIT | Restores bank cash | `POST /fixed-deposits/{id}/cancel`; links to original `FD_OPENING` via `reverses_id` + `is_reversal=true` |
| `REVERSAL` | Opposite of original | Offsets manual movement | `POST /cash-movements/{id}/reverse` for manual types |
| `FD_INTEREST_REVERSAL` | DEBIT | Reverses net interest credit | `POST /fixed-deposit-interest-payments/{id}/reverse` |

### `BankAccount` behavior (FD-ACC-1..7)

| Column | After FD-ACC-1 |
|--------|----------------|
| `current_balance` | Cached from `CashMovement` sum; **`PUT` rejects or ignores manual edits** once ledger exists |
| `opening_balance` | Seed/display only; conversion to `OPENING_BALANCE` movement via **opt-in wizard only** — never auto-backfill |
| `include_in_portfolio_value` | Default **false**; when **true**, ledger `current_balance` included in summary/holdings/allocation per scope rules (FD-ACC-7) |
| `portfolio` | Nullable FK → `Portfolio` (`SET_NULL`); **current portfolio link** / default investment portfolio (**CASH-UNIFY-1**; semantics refined **CASH-MODEL-REFINE-0**). Link/delink changes inclusion only — no ledger movements. `portfolio_assignment_status` on API |

**Diagnostics (read-only):** `manage.py cash_overview_diagnostics` — broker/bank summaries, unlinked accounts, heuristic duplicate hints (**CASH-UNIFY-4A**). See [cash-unification.md](./cash-unification.md) §9.


### Pending MF redemption audit (#111)

`PendingMutualFundRedemption` retains executed units, dated FIFO ordering, independent settlement and NAV readiness, optional statement receivable, actual receipt and one-to-one protected cash/completed-sale links. Unique per-user client request identities protect create, receipt and verification retries. `PendingMutualFundRedemptionAudit` retains actor, time, action and source correction snapshots. Migrations `cash.0009` and `transactions.0015` are additive. No automatic live data backfill is performed.


### Stock catalog selection (#113)

`Asset.aliases` and `Asset.listing` retain stored search/reference metadata. `StockTransactionIdentity` captures one transaction's catalog asset or private statement identity, listing/quote currency and review reason. It never silently creates a shared stock catalog entry. Additive migrations are `market_data.0009` and `transactions.0016`; normal rollout safety checks still apply.


### Stock OHLC evidence (#114)

`StockPriceReference` holds asset/listing, provider instrument, trading date/session, quote currency, adjustment basis, OHLC and source/fetch time. It is separate from the existing valuation-close cache. Stock transaction identities retain the execution session and a versioned write-time comparison snapshot, allowing unknown/incompatible evidence to remain reviewable without rewriting execution prices. Migrations `market_data.0010` and `transactions.0017` are additive.

Stock reference fetch leases (`StockReferenceFetchState`, migration market_data.0011)
serialize explicit instrument/date requests without holding database locks during
provider IO. `StockPriceExceptionAudit` (transactions.0018) retains the original
comparison, revision, actor, time and reason independently of subsequent edits.
These migrations require the normal backup/safety-check rollout before live use.

### Savings funding audit (#116)

`SavingsFundingDecision` (`savings_funding_decisions`, additive migration `debt.0018`) stores an append-only owned movement classification, evidence reference, reason, actor/time, source revision and request digest. A unique `(user, client_request_id)` constraint protects retries. No cash row or source observation is changed by a decision. Read-local evidence snapshots batch original posting/source, transfer claims, reversals and decision history. Confirmation re-reads under the shared account/portfolio/contribution guard locks. Apply live migrations only through the backup and safety-check rollout workflow.
