"""Disposable PostgreSQL concurrency proofs for saved-pair refresh (#168)."""

from __future__ import annotations

import threading
import time
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.test import override_settings
from django.utils import timezone

from market_data.models import AssetType, HistoricalPrice
from portfolios.models import (
    DashboardRefreshWork,
    DashboardValuationPairPublication,
    DashboardValuationPairSet,
)
from portfolios.saved_dashboard_pair import SavedDashboardPairError, publish_saved_dashboard_pair
from portfolios.saved_dashboard_refresh import (
    claim_refresh_work,
    process_claimed_work,
    process_one_refresh,
)
from transactions.models import Transaction
from portfolios.seed import ensure_default_portfolio
from settings_app.seed import ensure_app_settings
from settings_app.services import update_settings
from transactions.models import TransactionType
from transactions.services import create_transaction

pytestmark = pytest.mark.django_db(transaction=True)


def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("Disposable PostgreSQL required")


@pytest.fixture
def pair_user():
    postgres_only()
    user = get_user_model().objects.create_user(
        username="pair168",
        email="pair168@example.com",
        password="testpass123",
    )
    portfolio = ensure_default_portfolio(user)
    if portfolio.cash_aware_enabled:
        portfolio.cash_aware_enabled = False
        portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
    ensure_app_settings(user)
    update_settings(user, display_currency="EUR", dashboard_default_scope="all")
    HistoricalPrice.objects.create(
        asset_symbol="AAPL",
        date=date(2026, 3, 20),
        close_price=Decimal("125"),
        currency="EUR",
        source="test",
        asset_type=AssetType.STOCK,
    )
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        publish_saved_dashboard_pair(user)
        yield user, portfolio


def _buy(user, portfolio, qty, day):
    return create_transaction(
        user,
        validated_data={
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": day,
            "type": TransactionType.BUY,
            "quantity": Decimal(qty),
            "price_per_share": Decimal("100"),
            "currency": "EUR",
            "fees": Decimal("0"),
        },
    )


def test_superseded_publication_keeps_newer_queued_work(pair_user):
    user, portfolio = pair_user
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        _buy(user, portfolio, "2", date(2026, 2, 2))
        claimed = claim_refresh_work()
        assert claimed is not None
        barrier = threading.Barrier(2)
        errors = []

        def writer():
            connections.close_all()
            try:
                barrier.wait(timeout=5)
                _buy(user, portfolio, "3", date(2026, 2, 3))
            except Exception as exc:  # pragma: no cover
                errors.append(exc)
            finally:
                connections.close_all()

        thread = threading.Thread(target=writer)
        thread.start()
        barrier.wait(timeout=5)
        thread.join(timeout=10)
        assert not errors
        result = process_claimed_work(claimed)
        work = DashboardRefreshWork.objects.get(pair_set__user=user)
        assert result["published"] is False
        assert work.generation == 2
        assert work.status == DashboardRefreshWork.STATUS_PENDING
        later = process_one_refresh()
        assert later["published"] is True
        pair_set = DashboardValuationPairSet.objects.get(user=user)
        assert pair_set.current_version == 2


def test_expired_lease_is_reclaimed_after_restart(pair_user):
    user, portfolio = pair_user
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        _buy(user, portfolio, "2", date(2026, 2, 2))
        claimed = claim_refresh_work()
        DashboardRefreshWork.objects.filter(pk=claimed.pk).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        connections.close_all()
        reclaimed = claim_refresh_work()
        assert reclaimed is not None
        assert reclaimed.pk == claimed.pk
        assert reclaimed.lease_token != claimed.lease_token
        result = process_claimed_work(reclaimed)
        assert result["published"] is True
        stale = process_claimed_work(claimed)
        assert stale["published"] is False


def test_retry_after_interrupted_claim(pair_user):
    user, portfolio = pair_user
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        _buy(user, portfolio, "2", date(2026, 2, 2))
        claimed = claim_refresh_work()
        DashboardRefreshWork.objects.filter(pk=claimed.pk).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1),
            retry_count=1,
        )
        time.sleep(0.05)
        result = process_one_refresh()
        assert result["published"] is True
        work = DashboardRefreshWork.objects.get()
        assert work.status == DashboardRefreshWork.STATUS_IDLE


def test_untracked_edit_during_claimed_build_does_not_publish(pair_user):
    user, portfolio = pair_user
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        _buy(user, portfolio, "2", date(2026, 2, 2))
        claimed = claim_refresh_work()
        assert claimed is not None
        barrier = threading.Barrier(2)
        errors = []

        def writer():
            connections.close_all()
            try:
                barrier.wait(timeout=5)
                Transaction.objects.filter(
                    portfolio=portfolio, quantity=Decimal("2")
                ).update(quantity=Decimal("11"))
            except Exception as exc:  # pragma: no cover
                errors.append(exc)
            finally:
                connections.close_all()

        from unittest.mock import patch
        from portfolios.saved_dashboard_refresh import build_summary_payload as real_build

        def _wait_writer_then_build(**kwargs):
            barrier.wait(timeout=5)
            thread.join(timeout=10)
            return real_build(**kwargs)

        thread = threading.Thread(target=writer)
        thread.start()
        with patch(
            "portfolios.saved_dashboard_refresh.build_summary_payload",
            side_effect=_wait_writer_then_build,
        ):
            with pytest.raises(SavedDashboardPairError, match="covered"):
                process_claimed_work(claimed)
        assert not errors
        pair_set = DashboardValuationPairSet.objects.get(user=user)
        assert pair_set.current_version == 1
        assert DashboardValuationPairPublication.objects.filter(pair_set=pair_set).count() == 1
