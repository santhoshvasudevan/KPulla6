#!/usr/bin/env python3
"""Same-process SQLite :memory: migrate + synthetic seed + runserver for #176."""
from __future__ import annotations

import json
import os
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[2]
BACKEND = WORKTREE / "backend"
EVIDENCE = Path(
    os.environ.get(
        "KPULLA6_176_EVIDENCE_DIR",
        str(WORKTREE / ".orchestration-local-176"),
    )
)
PORT = os.environ.get("KPULLA6_176_BACKEND_PORT", "18196")
FRONTEND_PORT = os.environ.get("KPULLA6_176_FRONTEND_PORT", "18197")
PASSWORD = os.environ.get("KPULLA6_176_PASSWORD", "Ready176-local-only")
USERNAME = os.environ.get("KPULLA6_176_USERNAME", "ready176")

if (WORKTREE / ".env").exists() or (BACKEND / ".env").exists():
    raise SystemExit("refusing to start: worktree .env is present")

os.environ["DJANGO_TEST_USE_SQLITE"] = "1"
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ.setdefault("DJANGO_DEBUG", "True")
os.environ.setdefault("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
os.environ.setdefault(
    "CSRF_TRUSTED_ORIGINS",
    f"http://127.0.0.1:{FRONTEND_PORT},http://localhost:{FRONTEND_PORT}",
)
os.environ.setdefault("FRONTEND_URL", f"http://127.0.0.1:{FRONTEND_PORT}")
os.environ.pop("DATABASE_URL", None)
os.environ.pop("KPULLA6_DB_TARGET", None)
os.environ.pop("KPULLA6_SAVED_DASHBOARD_PAIR", None)
os.environ["KPULLA6_SAVED_DASHBOARD_PAIR"] = ""

sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)

import django

django.setup()

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection

from cash.models import CashLedgerEntry
from cash.services import create_cash_deposit
from debt.bank_ledger_services import seed_opening_balance
from debt.interest_payment_services import create_fixed_deposit_interest_payment
from debt.models import BankAccount, FixedDeposit, FixedDepositInterestPayment
from debt.services import create_bank_account, create_fixed_deposit
from market_data.models import AssetType, HistoricalPrice
from market_data.seed import ensure_benchmark_indices
from portfolios.dates import current_date
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from settings_app.models import AppSettings
from settings_app.seed import ensure_app_settings
from settings_app.services import update_settings
from transactions.models import Transaction, TransactionType
from transactions.services import create_transaction

engine = settings.DATABASES["default"]["ENGINE"]
name = str(settings.DATABASES["default"]["NAME"])
print(f"DB_ENGINE={engine}", flush=True)
print(f"DB_NAME={name}", flush=True)
if engine != "django.db.backends.sqlite3":
    raise SystemExit(f"refusing non-sqlite engine: {engine}")
if name != ":memory:":
    raise SystemExit(f"refusing non-memory sqlite name: {name}")
if getattr(settings, "SAVED_DASHBOARD_PAIR_ENABLED", False):
    raise SystemExit("saved Dashboard pair flag must stay off for #176")

call_command("migrate", interactive=False, verbosity=1)

User = get_user_model()
TODAY = current_date()
BUY_DATE = TODAY - timedelta(days=400)
PRICE_START = BUY_DATE - timedelta(days=10)
FD_INVEST = TODAY - timedelta(days=400)
FD_MATURITY = TODAY + timedelta(days=330)
BANK_SEED_DATE = FD_INVEST - timedelta(days=5)
CASH_DEPOSIT_DATE = BUY_DATE - timedelta(days=2)


def seed_prices(symbol: str, start: date, end: date, first_close: Decimal) -> int:
    count = 0
    day = start
    close = first_close
    while day <= end:
        HistoricalPrice.objects.get_or_create(
            asset_symbol=symbol,
            date=day,
            defaults={
                "close_price": close,
                "currency": "EUR",
                "source": "ready176",
                "asset_type": AssetType.STOCK,
            },
        )
        count += 1
        day += timedelta(days=1)
        close += Decimal("0.05")
    return count


user = User.objects.create_user(
    username=USERNAME,
    email=f"{USERNAME}@example.com",
    password=PASSWORD,
)
ensure_default_portfolio(user)
ensure_app_settings(user)
update_settings(
    user,
    display_currency="EUR",
    dashboard_default_scope="all",
    dashboard_default_portfolio_id=None,
)
ensure_benchmark_indices()
portfolio = ensure_default_portfolio(user)
if not portfolio.cash_aware_enabled:
    raise SystemExit("fixture portfolio must be cash-aware")

create_cash_deposit(
    user,
    portfolio_id=portfolio.id,
    entry_date=CASH_DEPOSIT_DATE,
    currency="EUR",
    amount=Decimal("8000"),
    source_of_funds="synthetic-176",
    note="broker cash for readiness fixture",
)

aapl_prices = seed_prices("AAPL", PRICE_START, TODAY, Decimal("100"))
msft_prices = seed_prices("MSFT", PRICE_START, TODAY, Decimal("200"))
create_transaction(
    user,
    validated_data={
        "portfolio_id": portfolio.id,
        "asset_symbol": "AAPL",
        "date": BUY_DATE,
        "type": TransactionType.BUY,
        "quantity": Decimal("10"),
        "price_per_share": Decimal("100"),
        "currency": "EUR",
        "fees": Decimal("0"),
    },
)
create_transaction(
    user,
    validated_data={
        "portfolio_id": portfolio.id,
        "asset_symbol": "MSFT",
        "date": BUY_DATE + timedelta(days=7),
        "type": TransactionType.BUY,
        "quantity": Decimal("4"),
        "price_per_share": Decimal("200"),
        "currency": "EUR",
        "fees": Decimal("0"),
    },
)

bank = create_bank_account(
    user,
    name="Ready176 Savings",
    institution_name="Synthetic Bank",
    account_number="176-EUR-001",
    currency="EUR",
    opening_balance=Decimal("25000"),
    include_in_portfolio_value=True,
    portfolio_id=portfolio.id,
)
seed_opening_balance(user, bank.id, movement_date=BANK_SEED_DATE)
fd = create_fixed_deposit(
    user,
    portfolio_id=portfolio.id,
    bank_account_id=bank.id,
    institution_name="Synthetic Bank",
    deposit_account_number="FD-176-01",
    principal_amount=Decimal("5000"),
    currency="EUR",
    interest_rate_percent=Decimal("4.00"),
    interest_payout_frequency="QUARTERLY",
    investment_date=FD_INVEST,
    maturity_date=FD_MATURITY,
    nominee_name="",
    comment="synthetic readiness FD",
)
interest_date = FD_INVEST + timedelta(days=91)
if interest_date > TODAY:
    interest_date = TODAY
create_fixed_deposit_interest_payment(
    user,
    fd.id,
    payment_date=interest_date,
    gross_interest=Decimal("50.00"),
    tax_withheld=Decimal("5.00"),
    comment="synthetic interest",
    client_request_id="ready176-interest-1",
)

payload = {
    "engine": engine,
    "name": name,
    "vendor": connection.vendor,
    "username": user.username,
    "user_id": user.id,
    "portfolio_id": portfolio.id,
    "portfolio_name": portfolio.name,
    "cash_aware_enabled": portfolio.cash_aware_enabled,
    "display_currency": AppSettings.objects.get(user=user).display_currency,
    "dashboard_default_scope": AppSettings.objects.get(user=user).dashboard_default_scope,
    "asset_symbol": "AAPL",
    "fd_id": fd.id,
    "fd_account": fd.deposit_account_number,
    "bank_account_id": bank.id,
    "counts": {
        "portfolios": Portfolio.objects.filter(user=user).count(),
        "transactions": Transaction.objects.filter(portfolio__user=user).count(),
        "cash_ledger_entries": CashLedgerEntry.objects.filter(portfolio__user=user).count(),
        "bank_accounts": BankAccount.objects.filter(user=user).count(),
        "fixed_deposits": FixedDeposit.objects.filter(user=user).count(),
        "interest_payments": FixedDepositInterestPayment.objects.filter(
            fixed_deposit__user=user
        ).count(),
        "aapl_prices": aapl_prices,
        "msft_prices": msft_prices,
        "historical_prices": HistoricalPrice.objects.filter(
            asset_symbol__in=["AAPL", "MSFT"]
        ).count(),
    },
    "history": {
        "buy_date": BUY_DATE.isoformat(),
        "price_start": PRICE_START.isoformat(),
        "price_end": TODAY.isoformat(),
        "fd_investment_date": FD_INVEST.isoformat(),
        "fd_maturity_date": FD_MATURITY.isoformat(),
        "interest_payment_date": interest_date.isoformat(),
        "valuation_date": TODAY.isoformat(),
    },
    "exclusions": [
        "Dashboard, Assets list, and Compare are not timed results",
        "Hosted Cologne/Ireland Direct is unverified",
        "No live Postgres, .env, or market-data provider calls",
    ],
    "saved_pair_flags": {
        "KPULLA6_SAVED_DASHBOARD_PAIR": os.environ.get("KPULLA6_SAVED_DASHBOARD_PAIR", ""),
        "SAVED_DASHBOARD_PAIR_ENABLED": bool(
            getattr(settings, "SAVED_DASHBOARD_PAIR_ENABLED", False)
        ),
    },
}
EVIDENCE.mkdir(parents=True, exist_ok=True)
seed_path = EVIDENCE / "seed.json"
seed_path.write_text(json.dumps(payload, indent=2) + "\n")
print(f"SEED_WRITTEN={seed_path}", flush=True)
print(f"FD_ID={fd.id}", flush=True)
print(f"STARTING_RUNSERVER=127.0.0.1:{PORT}", flush=True)
call_command(
    "runserver",
    f"127.0.0.1:{PORT}",
    use_reloader=False,
    use_threading=False,
)
