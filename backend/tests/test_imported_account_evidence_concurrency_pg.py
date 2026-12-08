"""PostgreSQL locking for imported transfer links (#96).

SQLite skips this test. Run it only against disposable Postgres. The fixture
checks host, port, user and database name before the test writes.
"""

from datetime import date
from decimal import Decimal
from threading import Event, Thread
from time import monotonic

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections, transaction

from cash.models import CashLedgerEntry
from portfolios.models import Portfolio
from portfolios.reconciliation_service import create_checkpoint
from portfolios.scope import ResolvedPortfolioScope
from tests.test_imported_account_evidence_api import _proposal, _transfer_component
from transactions.broker_stock_import import link_broker_transfer_components

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for imported transfer-link locking")
    name = connection.settings_dict["NAME"]
    user = connection.settings_dict["USER"]
    port = str(connection.settings_dict["PORT"])
    host = connection.settings_dict["HOST"]
    assert name.startswith("test_"), name
    assert "kpulla6_96" in name, name
    assert "portfolio_insight" not in name
    assert user == "kpulla96", user
    assert host in {"127.0.0.1", "localhost"}, host
    assert port == "55496", port


def test_transfer_link_waits_on_the_portfolio_row_lock():
    owner = get_user_model().objects.create_user(username="kpulla96-link", password="synthetic")
    portfolio = Portfolio.objects.create(
        user=owner,
        name="Synthetic broker",
        base_currency="EUR",
        is_active=True,
        cash_aware_enabled=True,
    )
    other = Portfolio.objects.create(
        user=owner,
        name="Synthetic counterpart",
        base_currency="EUR",
        is_active=True,
        cash_aware_enabled=True,
    )
    proposal = _proposal(owner, portfolio)
    outgoing = _transfer_component(
        portfolio,
        proposal,
        role="TRANSFER_OUT",
        amount=Decimal("-15"),
        reference="PG-OUT",
        source_row=1,
    )
    incoming = _transfer_component(
        other,
        proposal,
        role="TRANSFER_IN",
        amount=Decimal("15"),
        reference="PG-IN",
        source_row=2,
    )
    incoming.proposal = _proposal(owner, other)
    incoming.save(update_fields=["proposal"])
    ledger_before = CashLedgerEntry.objects.count()
    held = Event()
    release = Event()

    def hold_lock():
        close_old_connections()
        try:
            with transaction.atomic():
                Portfolio.objects.select_for_update().get(pk=portfolio.id)
                held.set()
                assert release.wait(8), "lock holder was not released"
        finally:
            connections["default"].close()

    holder = Thread(target=hold_lock, daemon=True)
    holder.start()
    assert held.wait(5), "portfolio lock was not acquired"
    outcome = {}

    def link():
        close_old_connections()
        try:
            outcome["result"] = link_broker_transfer_components(
                owner,
                outgoing_component_id=outgoing.id,
                incoming_component_id=incoming.id,
            )
        except BaseException as exc:
            outcome["error"] = exc
        finally:
            connections["default"].close()

    worker = Thread(target=link, daemon=True)
    worker.start()
    deadline = monotonic() + 5
    waiting = False
    while monotonic() < deadline:
        if not worker.is_alive():
            break
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT wait_event_type
                FROM pg_stat_activity
                WHERE pid <> pg_backend_pid()
                  AND wait_event_type = 'Lock'
                """
            )
            rows = cursor.fetchall()
        if rows:
            waiting = True
            break
        worker.join(0.05)
    assert waiting, "transfer link did not enter a PostgreSQL lock wait"
    release.set()
    worker.join(8)
    holder.join(8)
    assert "error" not in outcome, outcome.get("error")
    assert outcome["result"]["posted"] is False
    assert CashLedgerEntry.objects.count() == ledger_before


def test_named_broker_checkpoint_waits_on_the_portfolio_row_lock():
    owner = get_user_model().objects.create_user(username="kpulla96-checkpoint", password="synthetic")
    portfolio = Portfolio.objects.create(
        user=owner,
        name="Synthetic broker",
        base_currency="EUR",
        is_active=True,
        cash_aware_enabled=True,
    )
    other = Portfolio.objects.create(
        user=owner,
        name="Synthetic other",
        base_currency="EUR",
        is_active=True,
        cash_aware_enabled=True,
    )
    scope = ResolvedPortfolioScope(kind="all_active", portfolio_ids=[portfolio.id, other.id])
    ledger_before = CashLedgerEntry.objects.count()
    held = Event()
    release = Event()

    def hold_lock():
        close_old_connections()
        try:
            with transaction.atomic():
                Portfolio.objects.select_for_update().get(pk=portfolio.id)
                held.set()
                assert release.wait(8), "lock holder was not released"
        finally:
            connections["default"].close()

    holder = Thread(target=hold_lock, daemon=True)
    holder.start()
    assert held.wait(5), "portfolio lock was not acquired"
    outcome = {}

    def write():
        close_old_connections()
        try:
            outcome["result"] = create_checkpoint(
                user=owner,
                scope=scope,
                validated={
                    "opening_date": date(2026, 1, 1),
                    "checkpoint_date": date(2026, 1, 31),
                    "account_kind": "BROKER",
                    "currency": "EUR",
                    "portfolio_id": portfolio.id,
                    "opening_cash_native": Decimal("0"),
                    "closing_cash_native": Decimal("0"),
                    "evidence_reference": "Synthetic statement",
                },
            )
        except BaseException as exc:
            outcome["error"] = exc
        finally:
            connections["default"].close()

    worker = Thread(target=write, daemon=True)
    worker.start()
    deadline = monotonic() + 5
    waiting = False
    while monotonic() < deadline:
        if not worker.is_alive():
            break
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT wait_event_type
                FROM pg_stat_activity
                WHERE pid <> pg_backend_pid()
                  AND wait_event_type = 'Lock'
                """
            )
            rows = cursor.fetchall()
        if rows:
            waiting = True
            break
        worker.join(0.05)
    assert waiting, "named broker checkpoint did not enter a PostgreSQL lock wait"
    release.set()
    worker.join(8)
    holder.join(8)
    assert "error" not in outcome, outcome.get("error")
    assert outcome["result"].portfolio_id == portfolio.id
    assert outcome["result"].scope_kind == "all"
    assert CashLedgerEntry.objects.count() == ledger_before
