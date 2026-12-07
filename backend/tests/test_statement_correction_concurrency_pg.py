"""PostgreSQL locking for statement correction (#94).

SQLite skips these tests. Run only against a disposable Postgres instance.
The acceptance command checks host, port, user and database name before the
test body writes. Do not point this at the dev portfolio database.
"""

from decimal import Decimal
from threading import Barrier, Event, Thread
from time import monotonic

import pytest
from django.db import close_old_connections, connection, connections, transaction

from cash.models import CashLedgerEntry
from portfolios.models import Portfolio
from tests.test_statement_correction_api import _books, _rows
from transactions.models import Transaction
from transactions.statement_correction import (
    apply_statement_correction,
    preview_statement_correction,
)

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for statement correction locking")
    name = connection.settings_dict["NAME"]
    user = connection.settings_dict["USER"]
    port = str(connection.settings_dict["PORT"])
    host = connection.settings_dict["HOST"]
    assert name.startswith("test_"), name
    assert "kpulla6_94" in name, name
    assert "portfolio_insight" not in name
    assert user == "kpulla94", user
    assert host in {"127.0.0.1", "localhost"}, host
    assert port == "55494", port


def _preview(books):
    return preview_statement_correction(
        books["user"],
        portfolio_id=books["portfolio"].id,
        reason="Replace estimated funding with the statements",
        rows=_rows(books),
    )


def _apply(books, proposal_id, revision):
    close_old_connections()
    try:
        return apply_statement_correction(
            books["user"],
            proposal_id=proposal_id,
            portfolio_id=books["portfolio"].id,
            revision=revision,
        )
    finally:
        connections["default"].close()


def test_apply_waits_on_the_portfolio_row_lock():
    books = _books()
    proposal = _preview(books)
    held = Event()
    release = Event()

    def hold_lock():
        close_old_connections()
        try:
            with transaction.atomic():
                Portfolio.objects.select_for_update().get(pk=books["portfolio"].id)
                held.set()
                assert release.wait(8), "lock holder was not released"
        finally:
            connections["default"].close()

    holder = Thread(target=hold_lock, daemon=True)
    holder.start()
    assert held.wait(5), "portfolio lock was not acquired"
    outcome = {}

    def post():
        try:
            outcome["result"] = _apply(books, proposal["proposal_id"], proposal["revision"])
        except BaseException as exc:
            outcome["error"] = exc

    worker = Thread(target=post, daemon=True)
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
                  AND (
                    wait_event_type = 'Lock'
                    OR query ILIKE '%statement_correction%'
                  )
                """
            )
            rows = cursor.fetchall()
        if any(row[0] == "Lock" for row in rows):
            waiting = True
            break
        worker.join(0.05)
    assert waiting, "apply did not enter a PostgreSQL lock wait"
    release.set()
    worker.join(8)
    holder.join(8)
    assert "error" not in outcome, outcome.get("error")
    assert outcome["result"]["posted"] is True
    assert Transaction.objects.get(pk=books["buy"].id).date.isoformat() == "2024-03-02"


def test_concurrent_apply_posts_one_correction():
    books = _books()
    proposal = _preview(books)
    barrier = Barrier(2)
    results = []
    errors = []

    def run():
        close_old_connections()
        try:
            barrier.wait(5)
            results.append(_apply(books, proposal["proposal_id"], proposal["revision"]))
        except BaseException as exc:
            errors.append(repr(exc))
        finally:
            connections["default"].close()

    threads = [Thread(target=run, daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
    assert errors == []
    assert sorted(result["replayed"] for result in results) == [False, True]
    assert CashLedgerEntry.objects.filter(reverses=books["estimated"], is_reversal=True).count() == 1
    assert Transaction.objects.get(pk=books["buy"].id).quantity == Decimal("8")
