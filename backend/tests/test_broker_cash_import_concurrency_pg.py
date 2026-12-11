"""PostgreSQL locking for native broker transfer links (#89).

SQLite skips this test. Run only against disposable Postgres kpulla6_89_acceptance.
"""

from threading import Barrier, Thread
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections

from cash.models import CashLedgerEntry
from portfolios.models import Portfolio
from transactions.broker_stock_import import (
    apply_broker_stock_import,
    link_broker_transfer_components,
    preview_broker_stock_import,
)
from transactions.models import BrokerImportComponent, BrokerTransferLink

pytestmark = pytest.mark.django_db(transaction=True)

HEADER = (
    "date;status;reference;description;instrument type;action;isin;"
    "quantity;price;amount;fee;tax;currency\n"
)
ROWS = (
    "2026-03-01;executed;R-DEP;Funding;cash;deposit;;;;100,00;0,00;0,00;EUR\n"
    "2026-03-02;executed;R-OUT;Out;cash;transfer_out;;;;-40,00;0,00;0,00;EUR\n"
    "2026-03-03;executed;R-IN;In;cash;transfer_in;;;;40,00;0,00;0,00;EUR\n"
)


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for broker cash import locking")
    name = connection.settings_dict["NAME"]
    user = connection.settings_dict["USER"]
    port = str(connection.settings_dict["PORT"])
    host = connection.settings_dict["HOST"]
    assert name.startswith("test_"), name
    assert "kpulla6_89" in name, name
    assert "portfolio_insight" not in name
    assert user == "kpulla89", user
    assert host in {"127.0.0.1", "localhost"}, host
    assert port == "55489", port


def _ready():
    user = get_user_model().objects.create_user(
        username="synthetic-broker-cash",
        email="synthetic-broker-cash@example.com",
        password="synthetic",
    )
    portfolio = Portfolio.objects.create(
        user=user,
        name="Synthetic Cash",
        base_currency="EUR",
        is_default=True,
        is_active=True,
        cash_aware_enabled=True,
    )
    proposal = preview_broker_stock_import(
        user,
        csv_text=HEADER + ROWS,
        portfolio_id=portfolio.id,
        listing_selections=[],
    )
    apply_broker_stock_import(
        user,
        proposal_id=proposal["proposal_id"],
        portfolio_id=portfolio.id,
        revision=proposal["revision"],
    )
    return user


def _link(user, outgoing_id, incoming_id):
    close_old_connections()
    try:
        return link_broker_transfer_components(
            user,
            outgoing_component_id=outgoing_id,
            incoming_component_id=incoming_id,
        )
    finally:
        connections["default"].close()


def test_concurrent_link_posts_no_extra_cash_and_one_pair():
    user = _ready()
    outgoing = BrokerImportComponent.objects.get(provider_reference="R-OUT")
    incoming = BrokerImportComponent.objects.get(provider_reference="R-IN")
    before = CashLedgerEntry.objects.count()
    assert before == 3
    assert outgoing.ledger_entry.amount == Decimal("-40.0000")
    barrier = Barrier(2)
    results = []
    errors = []

    def run():
        close_old_connections()
        try:
            barrier.wait(5)
            results.append(_link(user, outgoing.id, incoming.id))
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
    assert BrokerTransferLink.objects.count() == 1
    assert sum(1 for result in results if result["replayed"]) == 1
    assert all(result["posted"] is False for result in results)
    assert all(result["created_ledger_entry_ids"] == [] for result in results)
    assert CashLedgerEntry.objects.count() == before
