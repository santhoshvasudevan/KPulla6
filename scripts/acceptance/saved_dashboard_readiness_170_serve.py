#!/usr/bin/env python3
"""Disposable shared SQLite server, seed, publish, and refresh worker for #170."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[2]
BACKEND = WORKTREE / "backend"
EVIDENCE = Path(
    os.environ.get(
        "KPULLA6_170_EVIDENCE",
        str(WORKTREE / ".orchestration" / "runs" / "saved-dashboard-readiness-170" / "evidence"),
    )
)
PORT = os.environ.get("KPULLA6_170_BACKEND_PORT", "18270")
FRONTEND_PORT = os.environ.get("KPULLA6_170_FRONTEND_PORT", "18271")
WORKER_HOLD_MS = int(os.environ.get("KPULLA6_170_WORKER_HOLD_MS", "900"))
SHARED_NAME = os.environ.get(
    "KPULLA6_170_SQLITE_NAME",
    "file:memorydb_kpulla6_170?mode=memory&cache=shared",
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
from django.db import connection, connections, transaction
from rest_framework.test import APIClient

from market_data.models import Asset, AssetType, HistoricalPrice
from portfolios.dates import current_date
from portfolios.models import (
    DashboardRefreshWork,
    DashboardSourceRevision,
    DashboardValuationPairPublication,
)
from portfolios.saved_dashboard_pair import publish_saved_dashboard_pair
from portfolios import saved_dashboard_refresh as refresh_mod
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
PASSWORD = "Ready170-local-only"
TODAY = current_date()
BUY_DATE = TODAY - timedelta(days=90)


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
    HistoricalPrice.objects.get_or_create(
        asset_symbol="AAPL",
        date=BUY_DATE,
        defaults={
            "close_price": Decimal("100"),
            "currency": "EUR",
            "source": "ready170",
            "asset_type": AssetType.STOCK,
        },
    )
    HistoricalPrice.objects.get_or_create(
        asset_symbol="AAPL",
        date=TODAY,
        defaults={
            "close_price": Decimal(close),
            "currency": "EUR",
            "source": "ready170",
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
    CashEntry = __import__("cash.models", fromlist=["CashLedgerEntry"]).CashLedgerEntry
    CashType = __import__("cash.models", fromlist=["CashEntryType"]).CashEntryType
    CashEntry.objects.create(
        portfolio=portfolio,
        date=BUY_DATE - timedelta(days=5),
        currency="EUR",
        entry_type=CashType.CASH_DEPOSIT,
        amount=Decimal("2500"),
    )
    return portfolio


hit = make_user("ready170hit", "ready170hit@example.com")
hit_portfolio = seed_holding(hit, "125")
published = publish_saved_dashboard_pair(hit)
nosaved = make_user("ready170none", "ready170none@example.com")
seed_holding(nosaved, "125")

client = APIClient()
client.force_authenticate(user=hit)
pair_query = {
    "portfolio_scope": "all",
    "display_currency": "EUR",
    "metric": "value",
    "range": "1Y",
}
scope = {"portfolio_scope": "all", "display_currency": "EUR"}
pair = client.get("/api/v1/portfolio/dashboard-valuation-pair", pair_query).json()
parity = {
    "freshness": pair.get("freshness"),
    "net_equal": pair.get("net_contributions", {}).get("payload")
    == client.get("/api/v1/portfolio/net-contributions", scope).json(),
    "recon_equal": pair.get("reconciliation", {}).get("payload")
    == client.get("/api/v1/portfolio/reconciliation-report", scope).json(),
    "review_equal": pair.get("transaction_review", {}).get("payload")
    == client.get("/api/v1/transactions/review", {"portfolio_scope": "all"}).json(),
    "metric_equal": pair.get("metric_sheet", {}).get("payload")
    == client.get(
        "/api/v1/analytics/performance-metrics", {**scope, "range": "1Y"}
    ).json(),
    "alloc_equal": pair.get("allocation_history", {}).get("payload")
    == client.get(
        "/api/v1/portfolio/allocation-history", {**scope, "range": "ALL"}
    ).json(),
}
if pair.get("status") != "saved" or pair.get("freshness") != "current" or not all(
    parity[key] for key in ("net_equal", "recon_equal", "review_equal", "metric_equal", "alloc_equal")
):
    raise SystemExit(f"parity failed: {json.dumps({'pair': pair.get('status'), **parity})}")

EVIDENCE.mkdir(parents=True, exist_ok=True)
seed = {
    "engine": engine,
    "name": name,
    "users": {
        "hit": hit.username,
        "nosaved": nosaved.username,
    },
    "password_hint": "local-only fixture password documented in runner",
    "portfolio_id": hit_portfolio.id,
    "published": published,
    "valuation_date": TODAY.isoformat(),
}
(EVIDENCE / "seed.json").write_text(json.dumps(seed, indent=2) + "\n")
(EVIDENCE / "parity.json").write_text(json.dumps(parity, indent=2) + "\n")
print(f"SEED_WRITTEN={EVIDENCE / 'seed.json'}", flush=True)

stop_worker = threading.Event()
events_path = EVIDENCE / "worker-events.jsonl"
commit_events_path = EVIDENCE / "commit-events.jsonl"
events_lock = threading.Lock()
_orig_note_covered_transaction_commit = refresh_mod.note_covered_transaction_commit


def append_jsonl(path: Path, payload: dict) -> None:
    with events_lock:
        with path.open("a") as handle:
            handle.write(json.dumps(payload) + "\n")


def instrument_source_commit(user, txn, baseline=None):
    """Record the persisted source commit from Django on_commit, not the HTTP response."""
    _orig_note_covered_transaction_commit(user, txn, baseline)

    def _on_commit():
        revision = DashboardSourceRevision.objects.filter(user_id=user.id).first()
        append_jsonl(
            commit_events_path,
            {
                "event": "source_commit",
                "anchor": "django.db.transaction.on_commit",
                "transaction_id": txn.id,
                "generation": None if revision is None else revision.covered_generation,
                "committed_monotonic": time.monotonic(),
                "committed_wall": time.time(),
            },
        )

    transaction.on_commit(_on_commit)


refresh_mod.note_covered_transaction_commit = instrument_source_commit


def worker_loop():
    while not stop_worker.is_set():
        try:
            pending = DashboardRefreshWork.objects.filter(
                status=DashboardRefreshWork.STATUS_PENDING
            ).exists()
            if pending:
                work = claim_refresh_work()
                if work is None:
                    continue
                claimed_at = time.monotonic()
                claimed_wall = time.time()
                work_id = work.id
                generation = work.generation
                if WORKER_HOLD_MS > 0:
                    time.sleep(WORKER_HOLD_MS / 1000.0)
                build_started = time.monotonic()
                build_started_wall = time.time()
                result = process_claimed_work(work)
                published_at = time.monotonic()
                published_wall = time.time()
                append_jsonl(
                    events_path,
                    {
                        "work_id": work_id,
                        "generation": generation,
                        "claimed_monotonic": claimed_at,
                        "build_started_monotonic": build_started,
                        "published_monotonic": published_at,
                        "claimed_wall": claimed_wall,
                        "build_started_wall": build_started_wall,
                        "published_wall": published_wall,
                        "hold_ms": WORKER_HOLD_MS,
                        "result": result,
                    },
                )
                print(f"WORKER_RESULT={json.dumps(result)}", flush=True)
        except Exception as exc:  # pragma: no cover
            print(f"WORKER_ERROR={exc}", flush=True)
            append_jsonl(
                events_path,
                {
                    "event": "worker_error",
                    "error": str(exc),
                    "failed_monotonic": time.monotonic(),
                    "failed_wall": time.time(),
                },
            )
        stop_worker.wait(0.05)
    connections.close_all()


worker = threading.Thread(target=worker_loop, name="saved-dashboard-170-worker", daemon=True)
worker.start()
print("WORKER_STARTED=1", flush=True)

from django.core.management import execute_from_command_line

try:
    execute_from_command_line(
        ["manage.py", "runserver", f"127.0.0.1:{PORT}", "--noreload"]
    )
finally:
    stop_worker.set()
