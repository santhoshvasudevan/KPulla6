"""PostgreSQL locking for one broker corporate action (#91).

SQLite skips this test. Run it only against a disposable Postgres instance.
The acceptance command checks host, port, user and database name before pytest
creates its test database. Do not point this at the dev portfolio database.
"""

from decimal import Decimal
from threading import Barrier, Thread

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections

from market_data.models import Asset, AssetType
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
    "2026-04-01;executed;R-SPLIT;Example AG;stock;split;DE000TEST001;"
    "1;2,00;0,00;0,00;0,00;EUR\n"
)


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for broker corporate-action locking")
    name = connection.settings_dict["NAME"]
    user = connection.settings_dict["USER"]
    port = str(connection.settings_dict["PORT"])
    host = connection.settings_dict["HOST"]
    assert name.startswith("test_"), name
    assert "kpulla6_91" in name, name
    assert "portfolio_insight" not in name
    assert user == "kpulla91", user
    assert host in {"127.0.0.1", "localhost"}, host
    assert port == "55491", port


def _ready():
    user = get_user_model().objects.create_user(
        username="synthetic-corporate-action",
        email="synthetic-corporate-action@example.com",
        password="synthetic",
    )
    portfolio = Portfolio.objects.create(
        user=user,
        name="Synthetic Corporate",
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
    return user, portfolio


def _preview(user, portfolio):
    return preview_broker_stock_import(
        user,
        csv_text=HEADER + ROW,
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


def test_concurrent_applies_post_one_split_and_no_cash():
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

    assert Transaction.objects.filter(type="STOCK_SPLIT").count() == 1
    assert Transaction.objects.get().split_to == Decimal("2")
    from cash.models import CashLedgerEntry

    assert CashLedgerEntry.objects.count() == 0
    assert len(results) + len(errors) == 2
    assert sum(1 for result in results if result.get("created_transaction_ids")) == 1
