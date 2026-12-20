# Architecture overview

**One sentence:** Transactions and cash ledgers in Postgres are the source of truth; Django services plus pure `finance/` compute holdings and returns from DB caches; the React app displays API results.

## Stack

| Layer | Technology |
|-------|------------|
| API | Django 5 + DRF at `/api/v1` |
| UI | React 19 + Vite |
| Database | Selectable primary via `KPULLA6_DB_TARGET` (Supabase, explicit local, or legacy); Compose PostgreSQL **17** is the manual local fallback. Restart Django after changing the selector; no automatic switch or sync-back. Tests use SQLite (`DJANGO_TEST_USE_SQLITE=1`). Details: [Database](../database.md) |
| Finance math | Pure Python in `backend/finance/` (not an installed Django app) |
| Project apps | **10** Django apps in `INSTALLED_APPS` (**22** entries total with contrib + DRF/allauth) — canonical list in [architecture.md](../architecture.md) |

## Data flow

```text
Transactions + cash/bank ledgers (source of truth)
    + HistoricalPrice / FXRate / NAV caches (DB only on read)
        → Django service layer (portfolios, analytics, cash, debt, …)
            → finance/ pure math (FIFO, XIRR, TWROR, Metric Sheet stats)
                → read APIs (holdings, summary, performance, analytics)
                    → React UI (display only — no portfolio math in the browser)
```

Manual sync (`make refresh`, refresh HTTP endpoints) populates price/FX/NAV caches. Read/render paths do **not** call live market-data providers.

## Cached market data

Stock prices, FX rates, and MF NAVs live in database tables.

- **Populate:** `make refresh` or sync management commands
- **Read APIs:** use cache only — no live Yahoo/AMFI calls during page load

Concept: [Cached market data](cached-market-data.md)

## Portfolio scope

- **All Portfolios** is a virtual view (`portfolio_scope=all`) — not a real DB portfolio
- Real portfolios are DB rows (max 5 active)

## What belongs where

| Question | Read |
|----------|------|
| App inventory and domain boundaries | [architecture.md](../architecture.md) |
| Endpoint payloads and errors | [API design](../api-design.md) |
| Tables, migrations, DB target selector | [Database](../database.md) |
| Product rules and cash | [Product rules](../product-rules.md) |
| Why we chose X | [Decisions](../decisions.md) |
| Module layout | [Backend module map](../reference/backend-module-map.md) |
| Dashboard default-fetch scheduling | [dashboard-default-fetch-scheduling.md](../performance/dashboard-default-fetch-scheduling.md) |

Full architecture spec: [architecture.md](../architecture.md)
