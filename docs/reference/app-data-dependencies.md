# App data dependencies

Which of the **10 project apps** own tables, which tables they **consume** for calculations, and where orchestration lives. Schema catalog: [database-schema.md](./database-schema.md). Module map: [backend-module-map.md](./backend-module-map.md).

**Rules of reading this page**

- **Ownership ≠ consumption.** An app may own zero tables and still orchestrate heavy reads (`analytics`) or ensure related rows on registration (`accounts`).
- Named tables below are **representative** direct or via-service ORM reads — not a promise of fixed SQL per HTTP request. Paths are **conditional** on scope, cash-aware mode, asset mix, and which dashboard sections the client starts.
- Dashboard / holdings / summary / performance / Metric Sheet **render paths** use DB caches only — **no** live yfinance or other market-data providers on GET.
- `backend/finance/` is **not** an installed app: pure Python math with **no ORM** and no direct database fetch. Django apps load tables and pass DTOs in.
- Distinguish **derived economic values** (positions, cash balances, FD principal), **pending/cash effects** (pending MF, settlements), and **evidence / import proof** (proposals, components, contribution evidence). Not every proposal or evidence row is a transaction.

---

## The ten project apps

| App | Owned tables | Finance / calculation role | Code entry points (representative) |
|-----|--------------|----------------------------|--------------------------------------|
| `accounts` | none | Auth + registration bootstrap; **no** finance math | `accounts/views.py`, `accounts/services.py`, `google_oauth.py` |
| `portfolios` | 5 (`portfolios`, contribution_*) | Scope, Current Value, holdings, Value History, allocation, net contributions, reconciliation, XIRR orchestration; Summary realized/tax provenance | `summary_service.py`, `realized_breakdown.py`, `holdings_service.py`, `performance_service.py`, `allocation_history_service.py`, `net_contributions_service.py`, `reconciliation_service.py`, `xirr_service.py`, `services.py` |
| `cash` | 3 | Broker cash balances, settlements, transfers; display conversion via FX cache | `cash/services.py`, `overview_service.py`; settlements also from `transactions/cash_settlement.py` |
| `debt` | 11 | Bank cash, FDs, interest/settlement/renewal; bank side of savings import; display conversion via FX cache | `debt` services/views (`portfolio_value.py`, …); consumed by portfolio summary/performance/reconciliation |
| `transactions` | 16 | Investment SoT; broker/MF pending/import workflows; stock price-check evidence | `transactions/services.py`, `mutual_fund_services.py`, `finance_adapter.py`, `stock_price_checks.py`, import modules |
| `market_data` | 8 | Price/NAV/benchmark **cache** + instrument registry + sync commands | sync management commands; lookup helpers used by portfolios/analytics |
| `fx` | 1 (`fx_rates`) | FX **cache** + sync planning | `fx/services.py` (sync), `fx/lookup.py` (reads) |
| `analytics` | none | Metric Sheet + Compare assembly | `analytics/services.py`, `nav_performance.py`, views |
| `settings_app` | 1 (`settings`) | Display currency / preferences for presentation | settings views/services |
| `api` | none | Routes `/api/v1` + health; not an ORM calculation reader | `api/urls.py` |

---

## Ownership vs consumption (by layer)

| Layer | Tables (examples) | Who writes | Who reads for calc / presentation |
|-------|-------------------|------------|-----------------------------------|
| Raw economic records | `transactions`, `cash_ledger_entries`, `cash_movements`, `fixed_deposits`, pending MF tables | `transactions`, `cash`, `debt` | `portfolios`, `analytics`, `cash`, `debt` |
| Caches / instrument registry | `historical_prices`, `fx_rates`, `assets`, `mutual_fund_profiles`, `benchmark_index_config` | `market_data`, `fx` (sync) | valuation/Metric Sheet; `fx` sync also **reads** `transactions` / `historical_prices` / `settings` to plan pairs |
| Review OHLC evidence | `stock_price_references` | `market_data` sync | transaction **price-check / review** (`stock_price_checks.py`) — not portfolio valuation closes |
| Settings | `settings` (`AppSettings`) | `settings_app` (also ensured on register) | display currency on summary/performance/analytics/cash/debt overview |
| Evidence / import proof | `contribution_*`, `broker_*` (proposals/components/links), `savings_statement_*`, `statement_correction_*`, identity/audit | owning apps | reconciliation / import UIs; **also** Summary realized/tax provenance via `broker_import_components` + parent `broker_trade_import_proposals` |
| Auth | `auth_user`, allauth tables | Django / allauth / `accounts` | session auth and portfolio ownership filters |

---

## Calculation lineages

Paths below name **tables**, not every JOIN. Services may batch, reuse request-scoped caches, or skip branches (for example Current Value without XIRR).

### Summary / Current Value / holdings

```
transactions (+ mutual_fund_transaction_details, folios, assets, mutual_fund_profiles)
  + pending_mutual_fund_redemptions (PendingRedemptionInputs when loaded)
  + historical_prices          # stock/ETF closes; MF NAVs
  + fx_rates                   # display / base conversion
  + cash_ledger_entries        # cash-aware / broker cash in value
  + bank_accounts, cash_movements, fixed_deposits (+ FD related when in value)
  + broker_import_components + broker_trade_import_proposals
        # Summary realized/tax provenance only (realized_breakdown.py);
        # not every proposal/component is a transaction or valuation input
  + settings.display_currency
        → portfolios.summary_service / holdings_service / realized_breakdown
        → finance FIFO / MF valuation DTOs (no ORM inside finance/)
```

- **Current Value** shares valuation with Summary via `compute_scope_current_value` but can skip Summary-only cost/sale-gain work.
- **Holdings** builds per-symbol / per-folio positions; may load the same redemption inputs for pending MF units.
- Entry: `portfolios/summary_service.py`, `portfolios/holdings_service.py`, `portfolios/realized_breakdown.py`.

### Value History / allocation history

```
Portfolio Value History / return timeseries (when cash/FD included in scope):
  transactions, historical_prices, fx_rates,
  cash_ledger_entries, bank_accounts / cash_movements / fixed_deposits (as configured)
        → performance_service.build_return_value_timeseries /
          summary timeseries builders
        → allocation_history_service samples bucket weights over dates
```

- Terminal Value History points may align to Summary Current Value when FX/date allow.
- Benchmark overlays additionally read `benchmark_index_config` (which symbols) + `historical_prices` with `asset_type=INDEX` (cached levels).
- Entry: `portfolios/performance_service.py`, `portfolios/allocation_history_service.py`.

### Metric Sheet (+ INR NAV exception)

```
Portfolio Metric Sheet (scope-level):
  transactions (+ MF details) + historical_prices + fx_rates
  + benchmark_index_config / INDEX historical_prices
  + broker cash / bank / FD valuation & flow inputs when the portfolio series includes them
    (via return timeseries builders — same conditional inclusion as Value History)
  + PendingRedemptionInputs when series/XIRR need pending MF
        → analytics.services (+ finance risk/return helpers)

Per-asset Metric Sheet / Compare (stock/ETF/MF holding subjects):
  that asset’s transactions + historical_prices (+ FX as needed);
  cash is not a Metric Sheet/Compare investment subject

Fund-level NAV performance exception (Asset Detail / Compare MF):
  historical_prices (MUTUAL_FUND) in native INR
        → analytics.nav_performance
  # Not personal cash-flow-adjusted portfolio value series
```

- Entry: `analytics/services.py`, `analytics/nav_performance.py`. Contract: [portfolio-finance/17-mf-nav-performance.md](../portfolio-finance/17-mf-nav-performance.md).

### Net contributions / reconciliation

```
cash_ledger_entries (broker) + cash_movements / bank_accounts (bank)
  + fx_rates (net_contributions_service display conversion)
  + broker_savings_transfers / savings_statement_* / transfer groups (as evidence)
  + contribution_coverage_checkpoints / evidence / confirmations / guards
        → net_contributions_service / reconciliation_service
```

- Reconstruction and coverage status — not the same as Current Value.
- Entry: `portfolios/net_contributions_service.py`, `portfolios/reconciliation_service.py`.

### Broker cash vs bank cash / FDs

| Concern | Tables | Owning / primary services |
|---------|--------|---------------------------|
| Broker cash | `cash_ledger_entries`, `cash_transfer_groups` | `cash` |
| Broker ↔ bank bridge | `broker_savings_transfers` | `cash` (+ `debt` movements) |
| Bank cash | `bank_accounts`, `cash_movements` | `debt` |
| Fixed deposits | `fixed_deposits` + interest/settlement/renewal/pending tables | `debt`; valued into Summary/performance/portfolio Metric Sheet when included |
| Savings statement import | `savings_statement_proposals`, observations, broker links, funding decisions | `debt` review workflow |

### Review / import workflows

Broker trade import, bond redemption pairs, security migrations, statement corrections, stock price exception audit, and contribution coverage UIs read/write their review tables (`broker_*`, `statement_correction_*`, `contribution_*`, identity/audit).

- **Apply side effects** can create or link `transactions` / `cash_ledger_entries` / `cash_movements` — those ledger rows then feed valuation.
- **Evidence / proof** rows are not themselves transactions. Exception for Summary: `realized_breakdown.py` reads `broker_import_components` and the parent `broker_trade_import_proposals` for realized income/tax **provenance** on linked cash entries.
- **Stock OHLC review:** `stock_price_references` backs transaction price-check evidence; valuation uses `historical_prices`.

---

## Per-app consumption notes

### `accounts`

- **Owns:** none.
- **Reads / ensures:** framework auth/session/allauth for login, register, current-user, and OAuth. On registration, `accounts/services.py` checks/ensures `portfolios` (default portfolio) and `settings` (`AppSettings`) — bootstrap only, **no** finance math. CSRF is middleware/token plumbing, not an auth-table calculation reader.
- **Does not** compute portfolio value or returns.

### `portfolios`

- **Owns:** `portfolios`, contribution coverage/evidence/confirmation/guard tables.
- **Consumes for calc:** `transactions`, MF detail/folio/asset/profile, `historical_prices`, `fx_rates`, `cash_ledger_entries`, `bank_accounts` / `cash_movements` / `fixed_deposits` (+ related), pending MF redemption tables, `settings`, contribution tables for reconciliation; `broker_import_components` + `broker_trade_import_proposals` for Summary realized/tax provenance.
- **Outputs:** Summary, Current Value, holdings, Value History, allocation history, net contributions, reconciliation reports, scope XIRR.

### `cash`

- **Owns:** `cash_ledger_entries`, `cash_transfer_groups`, `broker_savings_transfers`.
- **Consumes:** `portfolios`, optional `transactions` for linked settlements; bank tables via transfer bridges; **`fx_rates`** (and display/scope settings) for overview and display-currency conversion.
- **Outputs:** ledger balances, transfer posting, cash overview — feeds portfolio value when cash is included.

### `debt`

- **Owns:** bank, FD lifecycle, savings-statement review tables (11).
- **Consumes:** `portfolios`, optionally cash bridge tables when linking broker savings; **`fx_rates`** for bank/FD portfolio-value and report display conversion.
- **Outputs:** bank balances, FD holdings/settlements; included in portfolio value/returns/Metric Sheet series when configured.

### `transactions`

- **Owns:** `transactions` and MF/broker/import/identity satellites (16).
- **Consumes:** `portfolios`, `assets` / profiles, `historical_prices` for MF NAV verification on write, `cash_ledger_entries` for settlements/pending cash links; `stock_price_references` for price-check **review** evidence.
- **Outputs:** SoT rows for investment calculations; import apply side effects; broker proof tables also readable for Summary provenance.

### `market_data`

- **Owns:** assets, prices, benchmarks, MF profiles, fetch-state, personal categories, stock references (8).
- **Consumes:** transaction symbols/dates as sync anchors (commands), not dashboard GET providers.
- **Outputs:** cached closes/NAVs/INDEX levels and benchmark symbol registry for read services; OHLC references for review checks.

### `fx`

- **Owns:** `fx_rates`.
- **Sync planning reads:** `transactions`, `historical_prices`, and `settings` (`AppSettings.display_currency`) to choose currency pairs and date windows (`fx/services.py`).
- **Read lookups:** `fx_rates` only via `fx/lookup.py` (and callers).
- **Outputs:** cached pair rates for conversion on read paths.

### `analytics`

- **Owns:** none.
- **Consumes:** portfolio Metric Sheet uses the same conditional return-series inputs as Value History (transactions, prices, FX, and broker/bank/FD when the portfolio series includes them); per-asset sheets use that asset’s transactions/prices; pending redemptions as needed; MF native-INR NAV exception uses MF `historical_prices`.
- **Outputs:** Metric Sheet / Compare payloads.

### `settings_app`

- **Owns:** `settings`.
- **Outputs:** `display_currency`, tax rate, and Dashboard default scope/Portfolio for presentation; also read by FX sync planning. Dashboard default is a per-user preference for Dashboard bootstrap only and is not a finance input.

### `api`

- **Owns:** none.
- **Role:** mounts `/api/v1` routes and health. Routes requests to app views; **not** a direct ORM calculation reader and owns no finance formulas.

---

## Related docs

- [database-schema.md](./database-schema.md) — model ↔ `db_table` catalog
- [architecture.md](../architecture.md) — boundaries and Metric Sheet architecture
- [database.md](../database.md) — operational DB / cache strategy
- [cash-ledger.md](../cash-ledger.md) — cash ownership and settlements
- [product-rules.md](../product-rules.md) — MVP product rules index
