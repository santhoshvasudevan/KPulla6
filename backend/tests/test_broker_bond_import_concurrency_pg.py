"""PostgreSQL locking for one bond purchase apply (#92).

SQLite skips this test. Run it only against a disposable Postgres instance.
The acceptance command checks host, port, user and database name before pytest
creates its test database. Do not point this at the dev portfolio database.
"""

from datetime import date
from decimal import Decimal
from threading import Barrier, Thread

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import Asset, AssetType, PrimaryAssetClass
from portfolios.models import Portfolio
from transactions.broker_stock_import import (
    BrokerImportError,
    apply_broker_stock_import,
    preview_broker_stock_import,
)
from transactions.models import Transaction

pytestmark = pytest.mark.django_db(transaction=True)

HEADER = (
    "date;status;reference;description;instrument type;action;isin;"
    "quantity;price;amount;fee;tax;currency\n"
)
ROW = (
    "2026-04-01;executed;R-BUY;Example Bond;bond;buy;DE000BOND001;"
    "10;100,00;-1000,00;0,00;0,00;EUR\n"
)


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for broker bond locking")
    name = connection.settings_dict["NAME"]
    user = connection.settings_dict["USER"]
    port = str(connection.settings_dict["PORT"])
    host = connection.settings_dict["HOST"]
    assert name.startswith("test_"), name
    assert "kpulla6_92" in name, name
    assert "portfolio_insight" not in name
    assert user == "kpulla92", user
    assert host in {"127.0.0.1", "localhost"}, host
    assert port == "55492", port


def _ready():
    user = get_user_model().objects.create_user(
        username="synthetic-bond",
        email="synthetic-bond@example.com",
        password="synthetic",
    )
    portfolio = Portfolio.objects.create(
        user=user,
        name="Synthetic Bond",
        base_currency="EUR",
        is_default=True,
        is_active=True,
        cash_aware_enabled=True,
    )
    Asset.objects.create(
        asset_type=AssetType.BOND,
        symbol="BOND.DE",
        display_name="Not A Match",
        currency="EUR",
        primary_asset_class=PrimaryAssetClass.DEBT,
        is_active=True,
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("5000"),
    )
    return user, portfolio


def _preview(user, portfolio):
    return preview_broker_stock_import(
        user,
        csv_text=HEADER + ROW,
        portfolio_id=portfolio.id,
        listing_selections=[{"isin": "DE000BOND001", "asset_symbol": "BOND.DE"}],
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


def test_concurrent_applies_post_one_bond_purchase():
    user, portfolio = _ready()
    first = _preview(user, portfolio)
    second = _preview(user, portfolio)
    barrier = Barrier(2)
    results = []
    errors = []

    def worker(proposal_id):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            results.append(_apply(user, portfolio, proposal_id))
        except BrokerImportError as exc:
            errors.append(exc.code)
        finally:
            connections["default"].close()

    threads = [
        Thread(target=worker, args=(first["proposal_id"],)),
        Thread(target=worker, args=(second["proposal_id"],)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert Transaction.objects.filter(type="BUY", asset_symbol="BOND.DE").count() == 1
    assert Transaction.objects.get().quantity == Decimal("10")
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).count() == 1
    assert len(results) + len(errors) == 2
    assert sum(1 for result in results if result.get("created_transaction_ids")) == 1
