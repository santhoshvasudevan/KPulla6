"""PostgreSQL locking for paid-only pending mutual-fund purchases (#108).

SQLite skips these tests. Run them only against the disposable kpulla6_108
database on 127.0.0.1:15508. Do not point this file at the dev portfolio database.
"""

from datetime import date
from decimal import Decimal
from threading import Barrier, Thread

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections

from cash.models import CashEntryType, CashLedgerEntry
from cash.services import FutureCashImpactError
from market_data.models import Asset, AssetType, MutualFundProfile
from portfolios.models import Portfolio
from transactions.models import PendingMutualFundPurchase
from transactions.pending_mf_purchase import record_pending_mf_purchase

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for pending-purchase locking")
    name = connection.settings_dict["NAME"]
    user = connection.settings_dict["USER"]
    port = str(connection.settings_dict["PORT"])
    host = connection.settings_dict["HOST"]
    assert name.startswith("test_"), name
    assert "kpulla6_108" in name, name
    assert "portfolio_insight" not in name
    assert user == "kpulla108", user
    assert host in {"127.0.0.1", "localhost"}, host
    assert port == "15508", port


def _ready(balance="1000"):
    user = get_user_model().objects.create_user(
        username="synthetic-pending",
        email="synthetic-pending@example.com",
        password="synthetic",
    )
    portfolio = Portfolio.objects.create(
        user=user,
        name="Synthetic Pending",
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
        amount=Decimal(balance),
    )
    asset = Asset.objects.create(
        asset_type=AssetType.MUTUAL_FUND,
        symbol="120504",
        display_name="Pending Fund",
        currency="INR",
        is_active=True,
    )
    MutualFundProfile.objects.create(
        asset=asset, scheme_code="120504", scheme_name="Pending Fund"
    )
    return user, portfolio


def _record(user, portfolio, request_id, paid="1000.00"):
    close_old_connections()
    try:
        return record_pending_mf_purchase(user, {
            "portfolio_id": portfolio.id,
            "scheme_code": "120504",
            "scheme_name": "Pending Fund",
            "folio_number": "007",
            "investment_date": "2026-03-01",
            "paid_value": paid,
            "currency": "INR",
            "client_request_id": request_id,
        })
    finally:
        connections["default"].close()


def test_same_request_posts_one_purchase_and_one_debit():
    user, portfolio = _ready()
    barrier = Barrier(2)
    saved = []
    failed = []

    def run():
        close_old_connections()
        try:
            barrier.wait(5)
            row, replayed = _record(user, portfolio, "same-key")
            saved.append((row.id, replayed))
        except Exception as exc:
            failed.append(exc)
        finally:
            connections["default"].close()

    threads = [Thread(target=run, daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
        assert not thread.is_alive()

    assert not failed, failed
    assert len(saved) == 2
    assert saved[0][0] == saved[1][0]
    assert PendingMutualFundPurchase.objects.count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_PURCHASE).count() == 1


def test_competing_purchases_accept_exactly_one_when_cash_covers_only_one():
    user, portfolio = _ready()
    barrier = Barrier(2)
    saved = []
    rejected = []

    def run(request_id):
        close_old_connections()
        try:
            barrier.wait(5)
            row, _replayed = _record(user, portfolio, request_id)
            saved.append(row.id)
        except FutureCashImpactError as exc:
            rejected.append(exc)
        finally:
            connections["default"].close()

    threads = [
        Thread(target=run, args=(f"race-{index}",), daemon=True) for index in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
        assert not thread.is_alive()

    assert len(saved) == 1, (saved, rejected)
    assert len(rejected) == 1
    assert PendingMutualFundPurchase.objects.count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_PURCHASE).count() == 1
