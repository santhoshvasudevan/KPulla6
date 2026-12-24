"""Disposable PostgreSQL proofs for saved linked ranges (#171)."""

from __future__ import annotations

import threading
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.test import override_settings

from market_data.models import Asset, AssetType, HistoricalPrice
from portfolios.models import DashboardLinkedRangeResult, DashboardValuationPairSet
from portfolios.saved_dashboard_linked_ranges import publish_linked_ranges
from portfolios.saved_dashboard_pair import publish_saved_dashboard_pair
from portfolios.seed import ensure_default_portfolio
from settings_app.seed import ensure_app_settings
from settings_app.services import update_settings
from transactions.models import Transaction, TransactionType
from transactions.services import create_transaction

pytestmark = pytest.mark.django_db(transaction=True)
PINNED_TODAY = date(2026, 3, 20)


def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("Disposable PostgreSQL required")


def _owner(username: str):
    user = get_user_model().objects.create_user(
        username=username, email=f"{username}@example.com", password="x"
    )
    portfolio = ensure_default_portfolio(user)
    if portfolio.cash_aware_enabled:
        portfolio.cash_aware_enabled = False
        portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
    ensure_app_settings(user)
    update_settings(user, display_currency="EUR", dashboard_default_scope="all")
    Transaction.objects.create(
        portfolio=portfolio,
        asset_symbol="AAPL",
        date=date(2026, 1, 15),
        type=TransactionType.BUY,
        quantity=Decimal("10"),
        price_per_share=Decimal("100"),
        currency="EUR",
        fees=Decimal("0"),
    )
    HistoricalPrice.objects.update_or_create(
        asset_symbol="AAPL",
        date=date(2026, 1, 15),
        defaults={
            "close_price": Decimal("100"),
            "currency": "EUR",
            "source": "test",
            "asset_type": AssetType.STOCK,
        },
    )
    HistoricalPrice.objects.update_or_create(
        asset_symbol="AAPL",
        date=PINNED_TODAY,
        defaults={
            "close_price": Decimal("125"),
            "currency": "EUR",
            "source": "test",
            "asset_type": AssetType.STOCK,
        },
    )
    Asset.objects.update_or_create(
        symbol="AAPL",
        defaults={
            "display_name": "Apple",
            "asset_type": AssetType.STOCK,
            "currency": "EUR",
            "is_active": True,
        },
    )
    return user


def test_linked_ranges_publish_and_cascade_on_disposable_postgres():
    postgres_only()
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True), patch(
        "portfolios.dates.current_date", return_value=PINNED_TODAY
    ):
        user = _owner("linked171")
        publish_saved_dashboard_pair(user)
        pair_set = DashboardValuationPairSet.objects.get(user=user)
        rows = DashboardLinkedRangeResult.objects.filter(
            publication__pair_set=pair_set,
            publication__version=pair_set.current_version,
        )
        assert rows.count() == 6
        publish_saved_dashboard_pair(user)
        publish_saved_dashboard_pair(user)
        pair_set.refresh_from_db()
        kept = set(
            DashboardLinkedRangeResult.objects.filter(
                publication__pair_set=pair_set
            ).values_list("publication__version", flat=True)
        )
        assert pair_set.current_version in kept
        assert len(kept) <= 2


def test_linked_publish_refuses_covered_write_from_separate_session():
    postgres_only()
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True), patch(
        "portfolios.dates.current_date", return_value=PINNED_TODAY
    ), patch(
        "portfolios.saved_dashboard_linked_ranges.try_publish_linked_ranges",
        return_value={"published": 0, "reason": "held"},
    ):
        user = _owner("linked171race")
        publish_saved_dashboard_pair(user)
        pair_set = DashboardValuationPairSet.objects.get(user=user)
        version = pair_set.current_version
        portfolio = user.portfolios.get()
        barrier = threading.Barrier(2)
        errors = []

        def writer():
            connections.close_all()
            try:
                barrier.wait(timeout=5)
                create_transaction(
                    user,
                    validated_data={
                        "portfolio_id": portfolio.id,
                        "asset_symbol": "AAPL",
                        "date": date(2026, 2, 2),
                        "type": TransactionType.BUY,
                        "quantity": Decimal("2"),
                        "price_per_share": Decimal("100"),
                        "currency": "EUR",
                        "fees": Decimal("0"),
                    },
                )
            except Exception as exc:  # pragma: no cover
                errors.append(exc)
            finally:
                connections.close_all()

        thread = threading.Thread(target=writer)
        thread.start()
        barrier.wait(timeout=5)
        thread.join(timeout=10)
        assert not errors
        result = publish_linked_ranges(user, expected_version=version)
        assert result["published"] == 0
        pair_set.refresh_from_db()
        assert pair_set.current_version == version
        assert pair_set.serving_enabled
        assert (
            DashboardLinkedRangeResult.objects.filter(
                publication__pair_set=pair_set,
                publication__version=version,
            ).count()
            == 0
        )


def test_stale_competing_linked_publish_keeps_same_version_rows():
    postgres_only()
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True), patch(
        "portfolios.dates.current_date", return_value=PINNED_TODAY
    ):
        user = _owner("linked171keep")
        publish_saved_dashboard_pair(user)
        pair_set = DashboardValuationPairSet.objects.get(user=user)
        version = pair_set.current_version
        before = list(
            DashboardLinkedRangeResult.objects.filter(
                publication__pair_set=pair_set,
                publication__version=version,
            ).values_list("id", flat=True)
        )
        assert len(before) == 6
        portfolio = user.portfolios.get()
        started = threading.Event()
        release = threading.Event()
        errors = []
        outcome = {}
        from portfolios import saved_dashboard_linked_ranges as linked_mod

        real_build = linked_mod._build_one_range

        def gated_build(**kwargs):
            started.set()
            if not release.wait(timeout=10):
                raise TimeoutError("linked build barrier")
            return real_build(**kwargs)

        def stale_publisher():
            connections.close_all()
            try:
                with patch.object(linked_mod, "_build_one_range", side_effect=gated_build):
                    outcome["result"] = publish_linked_ranges(
                        user, expected_version=version
                    )
            except Exception as exc:  # pragma: no cover
                errors.append(exc)
            finally:
                connections.close_all()

        thread = threading.Thread(target=stale_publisher)
        thread.start()
        assert started.wait(timeout=10)
        create_transaction(
            user,
            validated_data={
                "portfolio_id": portfolio.id,
                "asset_symbol": "AAPL",
                "date": date(2026, 2, 3),
                "type": TransactionType.BUY,
                "quantity": Decimal("3"),
                "price_per_share": Decimal("100"),
                "currency": "EUR",
                "fees": Decimal("0"),
            },
        )
        release.set()
        thread.join(timeout=20)
        assert not errors
        assert outcome["result"]["published"] == 0
        after = list(
            DashboardLinkedRangeResult.objects.filter(
                publication__pair_set=pair_set,
                publication__version=version,
            ).values_list("id", flat=True)
        )
        assert after == before
        pair_set.refresh_from_db()
        assert pair_set.serving_enabled
        assert pair_set.current_version == version
