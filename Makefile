.PHONY: db db-stop db-logs db-shell db-reset backup-db backup-supabase _backup-supabase-replace db-safety-check db-target backend frontend migrate seed bootstrap test test-backend test-frontend test-fast test-critical test-all dev staging staging-check stop-staging stable stable-check stop-stable setup-backend setup-frontend setup-docs docs-serve docs-build docs-check sync-prices sync-benchmarks sync-fx sync-mutual-fund-navs sync-market-data refresh graphify ports stop-backend stop-frontend stop-docs stop-dev stop-all clean-dev

BACKEND_DIR := backend
FRONTEND_DIR := frontend
VENV := $(BACKEND_DIR)/.venv
PYTHON := .venv/bin/python3
PIP := .venv/bin/pip
DB_TARGET_WRAPPER := scripts/with_db_target.sh

BACKEND_PORT ?= 8000
FRONTEND_PORT ?= 5173
DOCS_PORT ?= 8002
POSTGRES_CONTAINER := kpulla6_postgres
POSTGRES_DB ?= portfolio_insight_kpulla6
POSTGRES_USER ?= santhosh_admin
BACKUP_DIR := backups

# Local Docker Compose maintenance — always the Compose ``postgres`` service,
# independent of KPULLA6_DB_TARGET (application selector). See docs/database.md.
db:
	@echo "=== KPulla6 local container maintenance ==="
	@echo "scope: Docker Compose service 'postgres' (container $(POSTGRES_CONTAINER))"
	@echo "note: does not follow KPULLA6_DB_TARGET; application commands use $(DB_TARGET_WRAPPER)"
	docker compose up -d postgres

db-stop:
	@echo "=== KPulla6 local container maintenance ==="
	docker compose stop postgres

db-logs:
	docker compose logs -f postgres

db-shell:
	@echo "=== KPulla6 local container maintenance ==="
	docker exec -it kpulla6_postgres psql -U santhosh_admin -d portfolio_insight_kpulla6

db-reset:
	@echo "=== KPulla6 local container maintenance (DESTRUCTIVE) ==="
	docker compose down -v
	docker compose up -d postgres

backup-db: db
	@echo "=== KPulla6 local container maintenance ==="
	@echo "note: backs up local Docker Postgres only; not a Supabase backup workflow"
	@mkdir -p $(BACKUP_DIR)
	@set -a && [ -f .env ] && . ./.env; set +a; \
	BACKUP_FILE="$(BACKUP_DIR)/kpulla6_$$(date +%Y%m%d_%H%M%S).sql"; \
	echo "Backing up $${POSTGRES_DB:-$(POSTGRES_DB)} to $$BACKUP_FILE"; \
	docker exec $(POSTGRES_CONTAINER) pg_dump -U $${POSTGRES_USER:-$(POSTGRES_USER)} -d $${POSTGRES_DB:-$(POSTGRES_DB)} --no-owner --no-acl > "$$BACKUP_FILE"; \
	echo "Backup written: $$BACKUP_FILE ($$(wc -c < "$$BACKUP_FILE" | tr -d ' ') bytes)"

# Supabase recovery backup (#125 prepare / #126 optional approved replace).
# Default remains prepare-only. Replacement: make backup-supabase REPLACE_PREPARED=<path>.
# Use $(value REPLACE_PREPARED) so Make does not recursively expand $(shell …)/$ in the
# path; export is inert argv/environment (not shell-quoted interpolation).
# Never follows KPULLA6_DB_TARGET for destination; never writes to Supabase.
.PHONY: _backup-supabase-replace
backup-supabase: setup-backend
ifeq ($(strip $(value REPLACE_PREPARED)),)
	@echo "=== KPulla6 Supabase backup prepare ==="
	@echo "note: prepare + disposable verifier only; not a completed backup set; does not replace local"
	@cd "$(CURDIR)/$(BACKEND_DIR)" && $(PYTHON) ../scripts/supabase_backup_prepare.py
else
	@echo "=== KPulla6 Supabase backup REPLACE ==="
	@echo "note: explicit approved local fallback replacement; requires TTY confirmation"
	@$(MAKE) --no-print-directory _backup-supabase-replace
endif

_backup-supabase-replace: export KPULLA6_SUPABASE_REPLACE_PREPARED := $(value REPLACE_PREPARED)
_backup-supabase-replace: setup-backend
	@cd "$(CURDIR)/$(BACKEND_DIR)" && $(PYTHON) ../scripts/supabase_backup_replace.py

db-safety-check: db
	@echo "=== KPulla6 local container maintenance ==="
	@set -a && [ -f .env ] && . ./.env; set +a; \
	DB=$${POSTGRES_DB:-$(POSTGRES_DB)}; \
	USER=$${POSTGRES_USER:-$(POSTGRES_USER)}; \
	echo "=== KPulla6 database safety check ==="; \
	echo "Database: $$DB"; \
	echo "Container: $(POSTGRES_CONTAINER)"; \
	echo ""; \
	docker exec $(POSTGRES_CONTAINER) psql -U $$USER -d $$DB -c "SELECT COUNT(*) AS transaction_count FROM transactions;" -c "SELECT COUNT(*) AS portfolio_count FROM portfolios;" -c "SELECT COUNT(*) AS historical_price_count FROM historical_prices;" -c "SELECT id, type, asset_symbol, date, created_at FROM transactions ORDER BY id DESC LIMIT 5;"

db-target: setup-backend
	@$(DB_TARGET_WRAPPER)

setup-backend:
	test -d $(VENV) || python3 -m venv $(VENV)
	cd $(BACKEND_DIR) && $(PIP) install -r requirements.txt

setup-frontend:
	cd $(FRONTEND_DIR) && npm install

setup-docs: setup-backend
	cd $(BACKEND_DIR) && $(PIP) install -r ../requirements-docs.txt

docs-serve: setup-docs
	@set -a && [ -f .env ] && . ./.env; set +a; \
	cd $(BACKEND_DIR) && $(PYTHON) -m mkdocs serve -f ../mkdocs.yml -a 127.0.0.1:$(DOCS_PORT)

docs-build: setup-docs
	@set -a && [ -f .env ] && . ./.env; set +a; \
	cd $(BACKEND_DIR) && $(PYTHON) -m mkdocs build -f ../mkdocs.yml

docs-check: setup-docs
	@set -a && [ -f .env ] && . ./.env; set +a; \
	cd $(BACKEND_DIR) && $(PYTHON) -m mkdocs build -f ../mkdocs.yml --strict
	cd $(BACKEND_DIR) && $(PYTHON) ../scripts/check_docs_consistency.py --strict

backend: setup-backend
	@$(DB_TARGET_WRAPPER) --ensure-local-db -- \
		sh -c 'cd "$(CURDIR)/$(BACKEND_DIR)" && $(PYTHON) manage.py runserver 0.0.0.0:$(BACKEND_PORT)'

frontend: setup-frontend
	cd $(FRONTEND_DIR) && npm run dev -- --host 0.0.0.0 --port $(FRONTEND_PORT)

migrate: setup-backend
	@$(DB_TARGET_WRAPPER) --ensure-local-db -- \
		sh -c 'cd "$(CURDIR)/$(BACKEND_DIR)" && $(PYTHON) manage.py migrate'

seed: migrate
	@$(DB_TARGET_WRAPPER) -- \
		sh -c 'cd "$(CURDIR)/$(BACKEND_DIR)" && $(PYTHON) manage.py seed_initial_data'

bootstrap: migrate seed

test: test-backend test-frontend

test-backend: setup-backend
	@# Do not source the maintainer .env. Subprocess DB-target probes isolate
	@# project-root dotenv themselves; pytest forces DJANGO_TEST_USE_SQLITE=1.
	cd $(BACKEND_DIR) && DJANGO_TEST_USE_SQLITE=1 $(PYTHON) -m pytest

test-frontend: setup-frontend
	cd $(FRONTEND_DIR) && npm test -- --run

# Fast feedback: pure finance + cash service unit tests (~1 min)
test-fast: setup-backend
	@set -a && [ -f .env ] && . ./.env; set +a; \
	cd $(BACKEND_DIR) && DJANGO_TEST_USE_SQLITE=1 $(PYTHON) -m pytest \
	  tests/test_finance_returns.py \
	  tests/test_finance_performance_stats.py \
	  tests/test_finance_risk_metrics.py \
	  tests/test_finance_drawdowns.py \
	  tests/test_finance_comparison.py \
	  tests/test_finance_domain.py \
	  tests/test_finance_cash.py \
	  tests/test_cash_services.py \
	  -q

# Golden-flow confidence before major merges (backend API + key frontend pages)
test-critical: setup-backend setup-frontend
	@set -a && [ -f .env ] && . ./.env; set +a; \
	cd $(BACKEND_DIR) && DJANGO_TEST_USE_SQLITE=1 $(PYTHON) -m pytest \
	  tests/test_cash_api.py \
	  tests/test_cash_aware_transactions_api.py \
	  tests/test_portfolio_summary_api.py \
	  tests/test_portfolio_performance_api.py \
	  tests/test_analytics_performance_metrics_api.py \
	  tests/test_analytics_asset_metrics_api.py \
	  tests/test_analytics_compare_api.py \
	  tests/test_transactions_api.py \
	  tests/test_csv_import_cash_preview.py \
	  -q
	cd $(FRONTEND_DIR) && npm test -- --run \
	  src/pages/Cash.test.jsx \
	  src/pages/Dashboard.test.jsx \
	  src/pages/Transactions.test.jsx \
	  src/pages/Compare.test.jsx \
	  src/components/TransactionModal.test.jsx \
	  src/components/metricSheet/metricSheet.test.jsx \
	  src/api.test.js

# Release confidence: full test suites + production build
test-all: test
	cd $(FRONTEND_DIR) && npm run build

sync-prices: migrate
	@$(DB_TARGET_WRAPPER) -- \
		sh -c 'cd "$(CURDIR)/$(BACKEND_DIR)" && $(PYTHON) manage.py sync_prices'

sync-benchmarks: migrate
	@$(DB_TARGET_WRAPPER) -- \
		sh -c 'cd "$(CURDIR)/$(BACKEND_DIR)" && $(PYTHON) manage.py sync_benchmarks'

sync-fx: migrate
	@$(DB_TARGET_WRAPPER) -- \
		sh -c 'cd "$(CURDIR)/$(BACKEND_DIR)" && $(PYTHON) manage.py sync_fx_rates'

sync-mutual-fund-navs: migrate
	@echo "==> Syncing mutual fund NAVs (cached HistoricalPrice, asset_type=MUTUAL_FUND)"
	@$(DB_TARGET_WRAPPER) -- \
		sh -c 'cd "$(CURDIR)/$(BACKEND_DIR)" && $(PYTHON) manage.py sync_mutual_fund_navs'

sync-market-data: migrate
	@echo "==> Syncing valuation cache: stock prices, benchmark indices, FX rates, mutual fund NAVs"
	@$(DB_TARGET_WRAPPER) -- \
		sh -c 'cd "$(CURDIR)/$(BACKEND_DIR)" && $(PYTHON) manage.py sync_market_data'

# Market-data refresh only — not a Supabase/local backup command.
refresh: sync-market-data
	@echo "==> Refresh complete (stocks, benchmarks, FX, mutual fund NAVs)"

dev: setup-backend setup-frontend setup-docs
	@$(DB_TARGET_WRAPPER) --ensure-local-db -- $(MAKE) --no-print-directory _dev_run

# Dotenv comes from Django/Vite loaders (process overrides win). Do not shell-source
# ``.env`` here — that would diverge from Django resolution. Migrate failure aborts
# before backend/docs/frontend start. When the root/process defines VITE_API_BASE_URL
# (including explicit empty), forward only that key to npm; when absent, leave it
# unset so the frontend Vite dotenv can supply it. Backend secrets are never exported.
_dev_run:
	@set -eu; \
	cd "$(abspath $(BACKEND_DIR))" && $(PYTHON) manage.py migrate; \
	(cd "$(abspath $(BACKEND_DIR))" && $(PYTHON) manage.py runserver 0.0.0.0:$(BACKEND_PORT)) & \
	(cd "$(abspath $(BACKEND_DIR))" && $(PYTHON) -m mkdocs serve -f ../mkdocs.yml -a 127.0.0.1:$(DOCS_PORT)) & \
	set +e; \
	vite_base=$$(cd "$(abspath $(BACKEND_DIR))" && $(PYTHON) "$(CURDIR)/scripts/read_vite_api_base_url.py"); \
	vite_rc=$$?; \
	set -e; \
	if [ "$$vite_rc" -eq 0 ]; then \
		cd "$(abspath $(FRONTEND_DIR))" && env VITE_API_BASE_URL="$$vite_base" npm run dev -- --host 0.0.0.0 --port $(FRONTEND_PORT); \
	elif [ "$$vite_rc" -eq 3 ]; then \
		cd "$(abspath $(FRONTEND_DIR))" && npm run dev -- --host 0.0.0.0 --port $(FRONTEND_PORT); \
	else \
		exit "$$vite_rc"; \
	fi

graphify:
	graphify update .

ports:
	@echo "Port $(BACKEND_PORT) (backend):"
	@lsof -nP -iTCP:$(BACKEND_PORT) -sTCP:LISTEN 2>/dev/null || echo "  (none)"
	@echo ""
	@echo "Port $(FRONTEND_PORT) (frontend):"
	@lsof -nP -iTCP:$(FRONTEND_PORT) -sTCP:LISTEN 2>/dev/null || echo "  (none)"
	@echo ""
	@echo "Port $(DOCS_PORT) (docs):"
	@lsof -nP -iTCP:$(DOCS_PORT) -sTCP:LISTEN 2>/dev/null || echo "  (none)"

stop-backend:
	@for PID in $$(lsof -ti :$(BACKEND_PORT) 2>/dev/null); do \
		echo "Stopping backend PID $$PID on port $(BACKEND_PORT)"; \
		kill $$PID 2>/dev/null || true; \
	done

stop-frontend:
	@for PID in $$(lsof -ti :$(FRONTEND_PORT) 2>/dev/null); do \
		echo "Stopping frontend PID $$PID on port $(FRONTEND_PORT)"; \
		kill $$PID 2>/dev/null || true; \
	done

stop-docs:
	@for PID in $$(lsof -ti :$(DOCS_PORT) 2>/dev/null); do \
		echo "Stopping docs PID $$PID on port $(DOCS_PORT)"; \
		kill $$PID 2>/dev/null || true; \
	done

stop-dev: stop-backend stop-frontend stop-docs

stop-all: stop-dev
	docker compose stop postgres

clean-dev: stop-all
	@$(MAKE) ports

# Isolated Staging uses a dedicated Compose project and never sources .env
# or the default docker-compose.yml. Ordinary make dev is unchanged.
staging: setup-backend setup-frontend
	cd $(BACKEND_DIR) && PYTHONUNBUFFERED=1 $(PYTHON) ../scripts/staging_launch.py start

staging-check: setup-backend
	cd $(BACKEND_DIR) && PYTHONUNBUFFERED=1 $(PYTHON) ../scripts/staging_launch.py check

stop-staging:
	cd $(BACKEND_DIR) && PYTHONUNBUFFERED=1 $(PYTHON) ../scripts/staging_launch.py stop

# Dedicated Stable launch uses the sibling approved-main worktree and the
# primary .env KPULLA6_DB_TARGET (local PG17 or Ireland supabase). It never
# runs Compose provisioning or approved-main make targets that still declare
# PostgreSQL 16.
stable: setup-backend
	cd $(BACKEND_DIR) && PYTHONUNBUFFERED=1 $(PYTHON) ../scripts/stable_launch.py start

stable-check: setup-backend
	cd $(BACKEND_DIR) && PYTHONUNBUFFERED=1 $(PYTHON) ../scripts/stable_launch.py check

stop-stable:
	cd $(BACKEND_DIR) && PYTHONUNBUFFERED=1 $(PYTHON) ../scripts/stable_launch.py stop
