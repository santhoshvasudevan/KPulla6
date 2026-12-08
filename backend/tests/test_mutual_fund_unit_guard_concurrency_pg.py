"""PostgreSQL locking for mutual-fund folio unit sales (#107).

SQLite skips these tests. Run them only against the disposable kpulla6_107
database on 127.0.0.1:15507. Do not point this file at the dev portfolio database.
"""

from datetime import date
from decimal import Decimal
from threading import Barrier, Event, Thread
from time import monotonic

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections

from cash.models import CashEntryType, CashLedgerEntry
from portfolios.models import Portfolio
from tests.conftest import cached_mf_nav, historical_mf_transaction
from transactions.mf_unit_guard import InsufficientUnitsError
from transactions.models import Transaction
from transactions.mutual_fund_services import create_mutual_fund_transaction

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for mutual-fund unit locking")
    name = connection.settings_dict["NAME"]
    user = connection.settings_dict["USER"]
    port = str(connection.settings_dict["PORT"])
    host = connection.settings_dict["HOST"]
    assert name.startswith("test_"), name
    assert "kpulla6_107" in name, name
    assert "portfolio_insight" not in name
    assert user == "kpulla107", user
    assert host in {"127.0.0.1", "localhost"}, host
    assert port == "15507", port


def _ready():
    user = get_user_model().objects.create_user(
        username="synthetic-units",
        email="synthetic-units@example.com",
        password="synthetic",
    )
    portfolio = Portfolio.objects.create(
        user=user,
        name="Synthetic Units",
        base_currency="INR",
        is_default=True,
        is_active=True,
        cash_aware_enabled=True,
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="INR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100000"),
    )
    cached_mf_nav("120503", "2026-01-01", "10")
    cached_mf_nav("120503", "2026-03-15", "10")
    bought = historical_mf_transaction(portfolio, {
        "scheme_code": "120503",
        "scheme_name": "Synthetic Fund",
        "folio_number": "FOLIO-LOCK",
        "type": "BUY",
        "investment_date": date(2026, 1, 1),
        "nav_date": date(2026, 1, 1),
        "nav": "10",
        "units_allotted": "10",
        "paid_value": "100",
        "market_value": "100",
        "fees": "0",
    })
    return user, portfolio, bought.mutual_fund_detail.folio_id


def _sell(user, portfolio):
    close_old_connections()
    try:
        return create_mutual_fund_transaction(user, validated_data={
            "asset_type": "MUTUAL_FUND",
            "portfolio_id": portfolio.id,
            "scheme_code": "120503",
            "scheme_name": "Synthetic Fund",
            "folio_number": "FOLIO-LOCK",
            "type": "SELL",
            "investment_date": date(2026, 3, 15),
            "nav_date": date(2026, 3, 15),
            "nav": "10",
            "units_allotted": "10",
            "paid_value": "100",
            "market_value": "100",
            "fees": "0",
            "currency": "INR",
        })
    finally:
        connections["default"].close()


def test_competing_sales_accept_exactly_one():
    user, portfolio, _folio_id = _ready()
    barrier = Barrier(2)
    saved = []
    rejected = []

    def run():
        close_old_connections()
        try:
            barrier.wait(5)
            saved.append(_sell(user, portfolio).id)
        except InsufficientUnitsError as exc:
            rejected.append(exc)
        finally:
            connections["default"].close()

    threads = [Thread(target=run, daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
        assert not thread.is_alive()

    assert len(saved) == 1, (saved, rejected)
    assert len(rejected) == 1
    assert rejected[0].requested == "10.00000000"
    assert rejected[0].available == "0.00000000"
    assert Transaction.objects.filter(type="SELL").count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.SELL_SETTLEMENT).count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).count() == 0


def test_sale_waits_on_the_folio_row_lock():
    user, portfolio, folio_id = _ready()
    held = Event()
    release = Event()

    def hold_lock():
        close_old_connections()
        try:
            from django.db import transaction
            from transactions.models import Folio

            with transaction.atomic():
                Folio.objects.select_for_update().get(pk=folio_id)
                held.set()
                assert release.wait(8), "lock holder was not released"
        finally:
            connections["default"].close()

    holder = Thread(target=hold_lock, daemon=True)
    holder.start()
    assert held.wait(5), "folio lock was not acquired"
    outcome = {}

    def post():
        try:
            outcome["result"] = _sell(user, portfolio)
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
                  AND wait_event_type = 'Lock'
                """
            )
            rows = cursor.fetchall()
        if rows:
            waiting = True
            break
        worker.join(0.05)
    assert waiting, "sale did not enter a PostgreSQL lock wait"
    release.set()
    worker.join(8)
    holder.join(8)
    assert "error" not in outcome, outcome.get("error")
    assert Transaction.objects.filter(type="SELL").count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.SELL_SETTLEMENT).count() == 1
