"""PostgreSQL locking for broker-to-savings transfers (#87).

SQLite skips these tests. Run only against a disposable Postgres instance.
The acceptance command checks host, port, user and database name before pytest
creates its test database. Do not point this at the dev portfolio database.
"""

from datetime import date
from decimal import Decimal
from threading import Barrier, Event, Thread
from time import monotonic

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections, transaction

from cash.broker_savings import (
    BrokerSavingsTransferConflict,
    create_broker_savings_transfer,
)
from cash.models import BrokerSavingsTransfer, CashEntryType, CashLedgerEntry
from cash.services import InsufficientCashError
from debt.models import CashMovement, CashMovementType
from debt.services import create_bank_account
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for broker-savings transfer locking")
    name = connection.settings_dict["NAME"]
    user = connection.settings_dict["USER"]
    port = str(connection.settings_dict["PORT"])
    host = connection.settings_dict["HOST"]
    assert name.startswith("test_"), name
    assert "portfolio_insight" not in name
    assert user == "kpulla87", user
    assert host in {"127.0.0.1", "localhost"}, host
    assert port == "55487", port


def _ready_accounts():
    user = get_user_model().objects.create_user(
        username="synthetic-broker-savings",
        email="synthetic-broker-savings@example.com",
        password="synthetic",
    )
    portfolio = ensure_default_portfolio(user)
    portfolio.cash_aware_enabled = True
    portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 6, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100"),
    )
    savings = create_bank_account(
        user,
        name="Synthetic Tagesgeld",
        institution_name="Synthetic",
        account_number="TG-RACE",
        currency="EUR",
        portfolio_id=portfolio.id,
        include_in_portfolio_value=True,
    )
    return user, portfolio, savings


def _transfer(user, portfolio, savings, *, key, amount="80"):
    close_old_connections()
    try:
        return create_broker_savings_transfer(
            user,
            portfolio_id=portfolio.id,
            bank_account_id=savings.id,
            entry_date="2026-06-15",
            currency="EUR",
            amount=amount,
            note="",
            request_key=key,
        )
    finally:
        connections["default"].close()


def test_transfer_waits_on_the_portfolio_row_lock():
    user, portfolio, savings = _ready_accounts()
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

    def move():
        try:
            outcome["result"] = _transfer(user, portfolio, savings, key="locked-move", amount="10")
        except BaseException as exc:
            outcome["error"] = exc

    worker = Thread(target=move, daemon=True)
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
                  AND state = 'active'
                  AND query ILIKE '%broker%'
                   OR (
                        wait_event_type = 'Lock'
                        AND pid <> pg_backend_pid()
                   )
                """
            )
            rows = cursor.fetchall()
        if any(row[0] == "Lock" for row in rows):
            waiting = True
            break
        worker.join(0.05)
    assert waiting, "transfer did not enter a PostgreSQL lock wait"
    release.set()
    worker.join(8)
    holder.join(8)
    assert "error" not in outcome, outcome.get("error")
    assert outcome["result"].transfer.amount == Decimal("10")
    assert BrokerSavingsTransfer.objects.count() == 1


def test_concurrent_transfers_cannot_overspend_the_same_broker_cash():
    user, portfolio, savings = _ready_accounts()
    barrier = Barrier(2)
    results = []
    errors = []

    def run(key):
        close_old_connections()
        try:
            barrier.wait(5)
            results.append(
                _transfer(user, portfolio, savings, key=key, amount="80")
            )
        except InsufficientCashError as exc:
            errors.append(exc)
        except BaseException as exc:
            errors.append(exc)
        finally:
            connections["default"].close()

    threads = [
        Thread(target=run, args=(f"race-{index}",), daemon=True) for index in (1, 2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()

    assert len(results) == 1, (results, errors)
    assert len(errors) == 1 and isinstance(errors[0], InsufficientCashError)
    assert BrokerSavingsTransfer.objects.count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).count() == 1
    assert CashMovement.objects.filter(movement_type=CashMovementType.TRANSFER_IN).count() == 1
    from cash.services import cash_balance_on_date, list_ledger_points_for_portfolio

    points = list_ledger_points_for_portfolio(portfolio, currency="EUR")
    balance = cash_balance_on_date(points, date(2026, 6, 15)).get("EUR", Decimal("0"))
    assert balance == Decimal("20")


def test_concurrent_same_key_replays_one_pair_and_conflict_does_not_duplicate():
    user, portfolio, savings = _ready_accounts()
    barrier = Barrier(2)
    results = []
    errors = []

    def run(amount, key):
        close_old_connections()
        try:
            barrier.wait(5)
            results.append(
                (
                    key,
                    _transfer(user, portfolio, savings, key=key, amount=amount),
                )
            )
        except BrokerSavingsTransferConflict as exc:
            errors.append(exc)
        except BaseException as exc:
            errors.append(exc)
        finally:
            connections["default"].close()

    same = [
        Thread(target=run, args=("25", "same-key"), daemon=True),
        Thread(target=run, args=("25", "same-key"), daemon=True),
    ]
    for thread in same:
        thread.start()
    for thread in same:
        thread.join(10)
        assert not thread.is_alive()
    assert not errors, errors
    assert len(results) == 2
    assert results[0][1].transfer.id == results[1][1].transfer.id
    assert BrokerSavingsTransfer.objects.count() == 1

    barrier = Barrier(2)
    results.clear()
    conflict_key_threads = [
        Thread(target=run, args=("10", "conflict-key"), daemon=True),
        Thread(target=run, args=("15", "conflict-key"), daemon=True),
    ]
    for thread in conflict_key_threads:
        thread.start()
    for thread in conflict_key_threads:
        thread.join(10)
        assert not thread.is_alive()
    assert BrokerSavingsTransfer.objects.filter(request_key="conflict-key").count() == 1
    assert len(results) == 1
    assert len(errors) == 1 and isinstance(errors[0], BrokerSavingsTransferConflict)
    winner = BrokerSavingsTransfer.objects.get(request_key="conflict-key")
    assert winner.amount in {Decimal("10"), Decimal("15")}
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).count() == 2
