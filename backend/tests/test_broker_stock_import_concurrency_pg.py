"""PostgreSQL locking for native broker stock import (#88).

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

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import Asset, AssetType
from portfolios.models import Portfolio
from transactions.broker_stock_import import (
    BrokerImportError,
    apply_broker_stock_import,
    preview_broker_stock_import,
)
from transactions.models import BrokerImportComponent, Transaction

pytestmark = pytest.mark.django_db(transaction=True)

HEADER = (
    "date;status;reference;description;instrument type;action;isin;"
    "quantity;price;amount;fee;tax;currency\n"
)
ROW = (
    "2026-03-01;executed;R-RACE;Example AG;stock;BUY;DE000TEST001;"
    "1;10,00;-10,00;0,00;0,00;EUR\n"
)


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for broker stock import locking")
    name = connection.settings_dict["NAME"]
    user = connection.settings_dict["USER"]
    port = str(connection.settings_dict["PORT"])
    host = connection.settings_dict["HOST"]
    assert name.startswith("test_"), name
    assert "kpulla6_88" in name, name
    assert "portfolio_insight" not in name
    assert user == "kpulla88", user
    assert host in {"127.0.0.1", "localhost"}, host
    assert port == "55488", port


def _ready():
    user = get_user_model().objects.create_user(
        username="synthetic-broker-import",
        email="synthetic-broker-import@example.com",
        password="synthetic",
    )
    portfolio = Portfolio.objects.create(
        user=user,
        name="Synthetic Broker",
        base_currency="EUR",
        is_default=True,
        is_active=True,
        cash_aware_enabled=True,
    )
    Asset.objects.create(
        asset_type=AssetType.STOCK,
        symbol="SAP.DE",
        display_name="Not A Match",
        currency="EUR",
        is_active=True,
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100"),
    )
    return user, portfolio


def _preview(user, portfolio, reference="R-RACE"):
    text = HEADER + ROW.replace("R-RACE", reference)
    return preview_broker_stock_import(
        user,
        csv_text=text,
        portfolio_id=portfolio.id,
        listing_selections=[{"isin": "DE000TEST001", "asset_symbol": "SAP.DE"}],
    )


def _apply(user, portfolio, proposal_id):
    close_old_connections()
    try:
        return apply_broker_stock_import(
            user,
            proposal_id=proposal_id,
            portfolio_id=portfolio.id,
            revision=1,
        )
    finally:
        connections["default"].close()


def test_apply_waits_on_the_portfolio_row_lock():
    user, portfolio = _ready()
    proposal = _preview(user, portfolio)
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

    def post():
        try:
            outcome["result"] = _apply(user, portfolio, proposal["proposal_id"])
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
                    OR query ILIKE '%broker_trade_import%'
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
    assert len(outcome["result"]["created_transaction_ids"]) == 1
    assert Transaction.objects.count() == 1


def test_concurrent_apply_of_one_proposal_posts_one_trade():
    user, portfolio = _ready()
    proposal = _preview(user, portfolio)
    barrier = Barrier(2)
    results = []
    errors = []

    def run():
        close_old_connections()
        try:
            barrier.wait(5)
            results.append(_apply(user, portfolio, proposal["proposal_id"]))
        except BaseException as exc:
            errors.append(exc)
        finally:
            connections["default"].close()

    threads = [Thread(target=run, daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()

    assert not errors, errors
    assert len(results) == 2
    assert results[0]["created_transaction_ids"] == results[1]["created_transaction_ids"]
    assert Transaction.objects.count() == 1
    assert BrokerImportComponent.objects.filter(provider_reference="R-RACE").count() == 2
    assert sum(1 for result in results if result["replayed"]) == 1


def test_concurrent_proposals_for_one_reference_post_once():
    user, portfolio = _ready()
    first = _preview(user, portfolio)
    second = _preview(user, portfolio)
    barrier = Barrier(2)
    results = []
    errors = []

    def run(proposal_id):
        close_old_connections()
        try:
            barrier.wait(5)
            results.append(_apply(user, portfolio, proposal_id))
        except BrokerImportError as exc:
            errors.append(exc)
        except BaseException as exc:
            errors.append(exc)
        finally:
            connections["default"].close()

    threads = [
        Thread(target=run, args=(first["proposal_id"],), daemon=True),
        Thread(target=run, args=(second["proposal_id"],), daemon=True),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()

    assert Transaction.objects.count() == 1
    assert len(results) == 1
    assert len(errors) == 1
    assert errors[0].code == "stale_proposal"
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).count() == 1
