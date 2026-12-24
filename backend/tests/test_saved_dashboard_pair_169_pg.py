"""Disposable PostgreSQL savepoint proof for optional saved groups (#169)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import override_settings

from market_data.models import Asset, AssetType, HistoricalPrice
from portfolios.models import DashboardValuationPairPublication
from portfolios.saved_dashboard_pair import publish_saved_dashboard_pair
from portfolios.seed import ensure_default_portfolio
from settings_app.seed import ensure_app_settings
from settings_app.services import update_settings
from transactions.models import Transaction, TransactionType

pytestmark = pytest.mark.django_db(transaction=True)


def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("Disposable PostgreSQL required")


@pytest.fixture
def pair_user():
    postgres_only()
    user = get_user_model().objects.create_user(
        username="pair169",
        email="pair169@example.com",
        password="testpass123",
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
    HistoricalPrice.objects.create(
        asset_symbol="AAPL",
        date=date(2026, 1, 15),
        close_price=Decimal("100"),
        currency="EUR",
        source="test",
        asset_type=AssetType.STOCK,
    )
    HistoricalPrice.objects.create(
        asset_symbol="AAPL",
        date=date(2026, 3, 20),
        close_price=Decimal("125"),
        currency="EUR",
        source="test",
        asset_type=AssetType.STOCK,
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
    return user, portfolio


def test_failed_group_sql_preserves_pair_and_other_group(pair_user):
    user, _portfolio = pair_user

    def fail_sql(**kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM kpulla6_169_missing_group_table")

    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        with patch(
            "portfolios.saved_dashboard_groups.build_metric_sheet_payload",
            side_effect=fail_sql,
        ):
            published = publish_saved_dashboard_pair(user)
    publication = DashboardValuationPairPublication.objects.get(
        pair_set__user=user, version=published["version"]
    )
    assert publication.summary_payload
    assert publication.performance_payload
    assert publication.metric_sheet_payload is None
    assert publication.metric_sheet_coverage == ""
    assert publication.allocation_history_payload is not None
    assert publication.allocation_history_coverage
