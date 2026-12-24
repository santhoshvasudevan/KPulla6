#!/usr/bin/env python3
"""Disposable shared SQLite server, seed, and saved-pair publish for #172."""
from __future__ import annotations

import json
import os
import sys
import threading
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[2]
BACKEND = WORKTREE / "backend"
EVIDENCE = Path(
    os.environ.get(
        "KPULLA6_172_EVIDENCE",
        str(
            Path("/Users/santhosh/Documents/Projects/Ganesha/KPulla6")
            / ".orchestration"
            / "runs"
            / "kpulla6-172"
            / "evidence"
        ),
    )
)
PORT = os.environ.get("KPULLA6_172_BACKEND_PORT", "18274")
FRONTEND_PORT = os.environ.get("KPULLA6_172_FRONTEND_PORT", "18275")
SHARED_NAME = os.environ.get(
    "KPULLA6_172_SQLITE_NAME",
    "file:memorydb_kpulla6_172?mode=memory&cache=shared",
)

os.environ["DJANGO_TEST_USE_SQLITE"] = "1"
os.environ["KPULLA6_SAVED_DASHBOARD_PAIR"] = "1"
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ.setdefault("DJANGO_DEBUG", "True")
os.environ.setdefault("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver")
os.environ.setdefault(
    "CSRF_TRUSTED_ORIGINS",
    f"http://127.0.0.1:{FRONTEND_PORT},http://localhost:{FRONTEND_PORT}",
)
os.environ.setdefault("FRONTEND_URL", f"http://127.0.0.1:{FRONTEND_PORT}")
os.environ.pop("DATABASE_URL", None)
os.environ.pop("KPULLA6_DB_TARGET", None)

sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)

import django

django.setup()

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection, connections
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import Asset, AssetType, HistoricalPrice
from portfolios.dates import current_date
from portfolios.models import DashboardLinkedRangeResult, DashboardRefreshWork
from portfolios.saved_dashboard_pair import publish_saved_dashboard_pair
from portfolios.saved_dashboard_refresh import claim_refresh_work, process_claimed_work
from portfolios.seed import ensure_default_portfolio
from settings_app.seed import ensure_app_settings
from settings_app.services import update_settings
from transactions.models import Transaction, TransactionType

settings.DATABASES["default"]["NAME"] = SHARED_NAME
connections.close_all()

engine = settings.DATABASES["default"]["ENGINE"]
name = str(settings.DATABASES["default"]["NAME"])
print(f"DB_ENGINE={engine}", flush=True)
print(f"DB_NAME={name}", flush=True)
if engine != "django.db.backends.sqlite3":
    raise SystemExit(f"refusing non-sqlite engine: {engine}")
if name != SHARED_NAME:
    raise SystemExit(f"refusing unexpected sqlite name: {name}")
if connection.settings_dict.get("NAME") != SHARED_NAME:
    connection.settings_dict["NAME"] = SHARED_NAME
if not settings.SAVED_DASHBOARD_PAIR_ENABLED:
    raise SystemExit("saved Dashboard pair flag must be on for this demo server")

call_command("migrate", interactive=False, verbosity=1)

User = get_user_model()
PASSWORD = "Ready172-local-only"
TODAY = current_date()
BUY_DATE = TODAY - timedelta(days=400)
BACKDATE = TODAY - timedelta(days=200)


def make_user(username: str, email: str):
    user = User.objects.create_user(username=username, email=email, password=PASSWORD)
    portfolio = ensure_default_portfolio(user)
    if portfolio.cash_aware_enabled:
        portfolio.cash_aware_enabled = False
        portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
    ensure_app_settings(user)
    update_settings(user, display_currency="EUR", dashboard_default_scope="all")
    return user


def seed_holding(user, close: str):
    portfolio = ensure_default_portfolio(user)
    Transaction.objects.create(
        portfolio=portfolio,
        asset_symbol="AAPL",
        date=BUY_DATE,
        type=TransactionType.BUY,
        quantity=Decimal("10"),
        price_per_share=Decimal("100"),
        currency="EUR",
        fees=Decimal("0"),
    )
    for day, price in ((BUY_DATE, "100"), (BACKDATE, "110"), (TODAY, close)):
        HistoricalPrice.objects.get_or_create(
            asset_symbol="AAPL",
            date=day,
            defaults={
                "close_price": Decimal(price),
                "currency": "EUR",
                "source": "ready172",
                "asset_type": AssetType.STOCK,
            },
        )
    Asset.objects.update_or_create(
        symbol="AAPL",
        defaults={
            "display_name": "Apple",
            "asset_type": AssetType.STOCK,
            "currency": "EUR",
            "is_active": True,
        },
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=BUY_DATE - timedelta(days=5),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("2500"),
    )
    return portfolio


hit = make_user("ready172hit", "ready172hit@example.com")
hit_portfolio = seed_holding(hit, "125")
published = publish_saved_dashboard_pair(hit)

client = APIClient()
client.force_authenticate(user=hit)
scope = {"portfolio_scope": "all", "display_currency": "EUR"}
pair = client.get(
    "/api/v1/portfolio/dashboard-valuation-pair",
    {**scope, "metric": "value", "range": "1Y"},
).json()
independent = client.get(
    "/api/v1/portfolio/performance",
    {**scope, "metric": "value", "range": "1Y"},
).json()
linked = client.get(
    "/api/v1/portfolio/dashboard-linked-range",
    {**scope, "metric": "value", "range": "3Y"},
).json()
linked_independent = client.get(
    "/api/v1/portfolio/performance",
    {**scope, "metric": "value", "range": "3Y"},
).json()
parity = {
    "pair_status": pair.get("status"),
    "pair_freshness": pair.get("freshness"),
    "pair_equal": pair.get("performance") == independent,
    "linked_status": linked.get("status"),
    "linked_equal": linked.get("performance") == linked_independent,
    "point_count": len(independent) if isinstance(independent, list) else len((independent or {}).get("points") or []),
}
linked_count = DashboardLinkedRangeResult.objects.filter(
    publication__pair_set__user=hit
).count()
if (
    pair.get("status") != "saved"
    or pair.get("freshness") != "current"
    or not parity["pair_equal"]
    or linked.get("status") != "saved"
    or not parity["linked_equal"]
    or linked_count < 6
):
    raise SystemExit(f"saved-pair parity failed: {json.dumps(parity)}")

EVIDENCE.mkdir(parents=True, exist_ok=True)
seed = {
    "engine": engine,
    "name": name,
    "user": hit.username,
    "portfolio_id": hit_portfolio.id,
    "published": published,
    "valuation_date": TODAY.isoformat(),
    "backdate": BACKDATE.isoformat(),
    "linked_rows": linked_count,
    "point_count": parity["point_count"],
}
(EVIDENCE / "seed.json").write_text(json.dumps(seed, indent=2) + "\n")
(EVIDENCE / "parity.json").write_text(json.dumps(parity, indent=2) + "\n")
print(f"SEED_WRITTEN={EVIDENCE / 'seed.json'}", flush=True)

stop_worker = threading.Event()


def worker_loop():
    while not stop_worker.is_set():
        try:
            pending = DashboardRefreshWork.objects.filter(
                status=DashboardRefreshWork.STATUS_PENDING
            ).exists()
            if pending:
                work = claim_refresh_work()
                if work is not None:
                    process_claimed_work(work)
        except Exception as exc:  # pragma: no cover
            print(f"WORKER_ERROR={exc}", flush=True)
        stop_worker.wait(0.05)
    connections.close_all()


worker = threading.Thread(target=worker_loop, name="saved-dashboard-172-worker", daemon=True)
worker.start()
print("WORKER_STARTED=1", flush=True)

from django.core.management import execute_from_command_line

try:
    execute_from_command_line(
        ["manage.py", "runserver", f"127.0.0.1:{PORT}", "--noreload"]
    )
finally:
    stop_worker.set()
