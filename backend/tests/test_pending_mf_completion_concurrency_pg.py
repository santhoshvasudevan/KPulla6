"""PostgreSQL locking for pending mutual-fund completion (#109).

SQLite skips these tests. Run them only against the disposable kpulla6_109
database on 127.0.0.1:15509. Do not point this file at the dev portfolio database.
"""

from datetime import date
from decimal import Decimal
from threading import Barrier, Thread

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import Asset, AssetType, MutualFundProfile
from portfolios.models import Portfolio
from tests.conftest import cached_mf_nav
from transactions.models import PendingMutualFundPurchase, Transaction
from transactions.pending_mf_completion import confirm_pending_mf_completion
from transactions.pending_mf_purchase import PendingPurchaseError, record_pending_mf_purchase

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for pending-completion locking")
    name = connection.settings_dict["NAME"]
    user = connection.settings_dict["USER"]
    port = str(connection.settings_dict["PORT"])
    host = connection.settings_dict["HOST"]
    assert name.startswith("test_"), name
    assert "kpulla6_109" in name, name
    assert "portfolio_insight" not in name
    assert user == "kpulla109", user
    assert host in {"127.0.0.1", "localhost"}, host
    assert port == "15509", port


def _ready():
    user = get_user_model().objects.create_user(
        username="synthetic-complete",
        email="synthetic-complete@example.com",
        password="synthetic",
    )
    portfolio = Portfolio.objects.create(
        user=user,
        name="Synthetic Complete",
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
        amount=Decimal("5000"),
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
    cached_mf_nav("120504", "2026-03-10", "40")
    row, _replayed = record_pending_mf_purchase(user, {
        "portfolio_id": portfolio.id,
        "scheme_code": "120504",
        "scheme_name": "Pending Fund",
        "folio_number": "007",
        "investment_date": "2026-03-01",
        "nav_date": "2026-03-10",
        "paid_value": "1000.00",
        "currency": "INR",
        "client_request_id": "pending",
    })
    return user, row


def _confirm(user, row, request_id, revision):
    close_old_connections()
    try:
        return confirm_pending_mf_completion(user, row.id, {
            "nav_date": "2026-03-10",
            "units_allotted": "25",
            "revision": revision,
            "client_request_id": request_id,
        })
    finally:
        connections["default"].close()


def test_competing_confirmations_create_one_holding_and_keep_one_debit():
    from transactions.pending_mf_completion import preview_pending_mf_completion

    user, row = _ready()
    revision = preview_pending_mf_completion(user, row.id, {
        "nav_date": "2026-03-10",
        "units_allotted": "25",
    })["revision"]
    barrier = Barrier(2)
    saved = []
    rejected = []

    def run(request_id):
        close_old_connections()
        try:
            barrier.wait(5)
            completed, _replayed = _confirm(user, row, request_id, revision)
            saved.append(completed.completed_transaction_id)
        except PendingPurchaseError as exc:
            rejected.append(exc)
        finally:
            connections["default"].close()

    threads = [Thread(target=run, args=(f"race-{index}",), daemon=True) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
        assert not thread.is_alive()

    assert len(saved) == 1, (saved, rejected)
    assert len(rejected) == 1
    assert rejected[0].code == "already_completed"
    assert Transaction.objects.count() == 1
    assert PendingMutualFundPurchase.objects.filter(completed_transaction_id__isnull=False).count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_PURCHASE).count() == 0


def test_same_request_with_different_units_conflicts_and_posts_once():
    from transactions.pending_mf_completion import preview_pending_mf_completion

    user, row = _ready()
    exact = preview_pending_mf_completion(user, row.id, {
        "nav_date": "2026-03-10",
        "units_allotted": "25",
    })
    other = preview_pending_mf_completion(user, row.id, {
        "nav_date": "2026-03-10",
        "units_allotted": "20",
        "amount_difference_class": "rounding",
    })
    bodies = [
        {"nav_date": "2026-03-10", "units_allotted": "25", "revision": exact["revision"]},
        {
            "nav_date": "2026-03-10",
            "units_allotted": "20",
            "amount_difference_class": "rounding",
            "revision": other["revision"],
        },
    ]
    barrier = Barrier(2)
    saved = []
    rejected = []

    def run(body):
        close_old_connections()
        try:
            barrier.wait(5)
            completed, _replayed = confirm_pending_mf_completion(user, row.id, {
                **body,
                "client_request_id": "same-request",
            })
            saved.append(completed.completed_transaction_id)
        except PendingPurchaseError as exc:
            rejected.append(exc)
        finally:
            connections["default"].close()

    threads = [Thread(target=run, args=(body,), daemon=True) for body in bodies]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
        assert not thread.is_alive()

    assert len(saved) == 1, (saved, rejected)
    assert len(rejected) == 1
    assert rejected[0].code == "completion_conflict"
    assert Transaction.objects.count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).count() == 1
