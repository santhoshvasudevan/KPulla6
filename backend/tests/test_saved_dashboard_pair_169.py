from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.db import connection, transaction as db_transaction
from django.test import override_settings
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import Asset, AssetType, BenchmarkIndexConfig, HistoricalPrice
from portfolios.models import (
    DashboardRefreshWork,
    DashboardSourceRevision,
    DashboardValuationPairPublication,
    Portfolio,
)
from portfolios.saved_dashboard_pair import publish_saved_dashboard_pair
from portfolios.saved_dashboard_refresh import process_one_refresh
from portfolios.seed import ensure_default_portfolio
from settings_app.seed import ensure_app_settings
from settings_app.services import update_settings
from transactions.models import Transaction, TransactionType
from transactions.services import create_transaction

PAIR_URL = "/api/v1/portfolio/dashboard-valuation-pair"
CHECK_URL = "/api/v1/portfolio/dashboard-valuation-pair/check"
METRIC_URL = "/api/v1/analytics/performance-metrics"
ALLOC_URL = "/api/v1/portfolio/allocation-history"
PINNED_TODAY = date(2026, 3, 20)


def _price(symbol: str, d: str, close: str, *, currency: str = "EUR"):
    HistoricalPrice.objects.update_or_create(
        asset_symbol=symbol,
        date=date.fromisoformat(d),
        defaults={
            "close_price": Decimal(close),
            "currency": currency,
            "source": "test",
            "asset_type": AssetType.STOCK,
        },
    )


def _legacy_portfolio(user):
    portfolio = ensure_default_portfolio(user)
    if portfolio.cash_aware_enabled:
        portfolio.cash_aware_enabled = False
        portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
    return portfolio


def _pair_query(**overrides):
    params = {
        "portfolio_scope": "all",
        "display_currency": "EUR",
        "metric": "value",
        "range": "1Y",
    }
    params.update(overrides)
    return params


def _scope_query(**overrides):
    params = {"portfolio_scope": "all", "display_currency": "EUR"}
    params.update(overrides)
    return params


def _buy_payload(portfolio, **overrides):
    payload = {
        "portfolio_id": portfolio.id,
        "asset_symbol": "AAPL",
        "date": "2026-01-15",
        "type": "BUY",
        "quantity": "10",
        "price_per_share": "100",
        "currency": "EUR",
        "fees": "0",
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def pair_enabled():
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        yield


@pytest.fixture
def pinned_today():
    with patch("portfolios.dates.current_date", return_value=PINNED_TODAY):
        yield PINNED_TODAY


def _seed_published(user, *, cash_aware=False):
    portfolio = ensure_default_portfolio(user) if cash_aware else _legacy_portfolio(user)
    if cash_aware and not portfolio.cash_aware_enabled:
        portfolio.cash_aware_enabled = True
        portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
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
    _price("AAPL", "2026-01-15", "100")
    _price("AAPL", "2026-03-20", "125")
    Asset.objects.update_or_create(
        symbol="AAPL",
        defaults={
            "display_name": "Apple",
            "asset_type": AssetType.STOCK,
            "currency": "EUR",
            "is_active": True,
        },
    )
    if cash_aware:
        CashLedgerEntry.objects.create(
            portfolio=portfolio,
            date=date(2026, 1, 10),
            currency="EUR",
            entry_type=CashEntryType.CASH_DEPOSIT,
            amount=Decimal("250"),
        )
    return portfolio, publish_saved_dashboard_pair(user)


def _independent_metric(api_client, **overrides):
    return api_client.get(METRIC_URL, {**_scope_query(), "range": "1Y", **overrides}).json()


def _independent_allocation(api_client, **overrides):
    return api_client.get(ALLOC_URL, {**_scope_query(), "range": "ALL", **overrides}).json()


@pytest.mark.django_db
def test_saved_groups_match_independent_payloads(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["freshness"] == "saved_not_established_current"
    assert pair["metric_sheet"]["status"] == "saved"
    assert pair["allocation_history"]["status"] == "saved"
    assert pair["metric_sheet"]["payload"] == _independent_metric(api_client)
    assert pair["allocation_history"]["payload"] == _independent_allocation(api_client)
    assert pair["metric_sheet"]["payload"]["metrics"]["return"]["twror"] is not None
    check = api_client.post(
        CHECK_URL, {**_pair_query(), "held_version": pair["version"]}, format="json"
    )
    assert check.status_code == 200
    assert check.json()["metric_sheet"]["payload"] == pair["metric_sheet"]["payload"]
    assert check["Cache-Control"] == "private, no-store"


@pytest.mark.django_db
def test_cash_aware_and_missing_observation_groups_match_independent(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user, cash_aware=True)
    HistoricalPrice.objects.filter(asset_symbol="AAPL", date=date(2026, 3, 20)).delete()
    publish_saved_dashboard_pair(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["metric_sheet"]["payload"] == _independent_metric(api_client)
    assert pair["allocation_history"]["payload"] == _independent_allocation(api_client)
    warnings = list(pair["metric_sheet"]["payload"].get("warnings") or [])
    alloc_warnings = list(pair["allocation_history"]["payload"].get("warnings") or [])
    assert warnings or alloc_warnings or pair["summary"]["current_value"] in (None, 0, 0.0)


@pytest.mark.django_db
def test_empty_scope_groups_match_independent(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _legacy_portfolio(test_user)
    publish_saved_dashboard_pair(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["metric_sheet"]["payload"] == _independent_metric(api_client)
    assert pair["allocation_history"]["payload"] == _independent_allocation(api_client)


@pytest.mark.django_db
def test_refresh_after_covered_writer_updates_groups(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, first = _seed_published(test_user)
    before = api_client.get(PAIR_URL, _pair_query()).json()
    response = api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="5", date="2026-02-02"),
        format="json",
    )
    assert response.status_code == 201
    updating = api_client.get(PAIR_URL, _pair_query()).json()
    assert updating["freshness"] == "updating"
    assert updating["version"] == first["version"]
    assert updating["metric_sheet"]["payload"] == before["metric_sheet"]["payload"]
    result = process_one_refresh()
    assert result["published"] is True
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["version"] == first["version"] + 1
    assert pair["freshness"] == "saved_not_established_current"
    assert pair["metric_sheet"]["payload"] == _independent_metric(api_client)
    assert pair["allocation_history"]["payload"] == _independent_allocation(api_client)
    assert pair["summary"] == api_client.get(
        "/api/v1/portfolio/summary?include_timeseries=false&portfolio_scope=all&display_currency=EUR"
    ).json()


@pytest.mark.django_db
def test_rollback_does_not_refresh_groups(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    before = api_client.get(PAIR_URL, _pair_query()).json()
    with pytest.raises(RuntimeError):
        with db_transaction.atomic():
            create_transaction(
                test_user,
                validated_data={
                    "portfolio_id": portfolio.id,
                    "asset_symbol": "AAPL",
                    "date": date(2026, 2, 2),
                    "type": TransactionType.BUY,
                    "quantity": Decimal("5"),
                    "price_per_share": Decimal("100"),
                    "currency": "EUR",
                    "fees": Decimal("0"),
                },
            )
            raise RuntimeError("force rollback")
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["version"] == published["version"]
    assert pair["freshness"] == "saved_not_established_current"
    assert pair["metric_sheet"]["payload"] == before["metric_sheet"]["payload"]
    assert DashboardSourceRevision.objects.get(user=test_user).covered_generation == 0
    assert DashboardRefreshWork.objects.get().status == DashboardRefreshWork.STATUS_IDLE


@pytest.mark.django_db
def test_one_group_coverage_miss_does_not_hide_the_other(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    BenchmarkIndexConfig.objects.update_or_create(
        symbol="^GSPC",
        defaults={"display_name": "S&P 500 coverage", "enabled": False, "currency": "USD"},
    )
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["summary"]["current_value"] is not None
    assert pair["metric_sheet"] == {"status": "unavailable"}
    assert pair["allocation_history"]["status"] == "saved"
    assert pair["allocation_history"]["payload"] == _independent_allocation(api_client)

    publish_saved_dashboard_pair(test_user)
    Asset.objects.filter(symbol="AAPL").update(display_name="Apple Inc")
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["allocation_history"] == {"status": "unavailable"}
    assert pair["metric_sheet"]["status"] == "saved"
    assert pair["metric_sheet"]["payload"] == _independent_metric(api_client)


@pytest.mark.django_db
def test_malformed_or_missing_group_keeps_pair_and_other_group(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    publication = DashboardValuationPairPublication.objects.get(version=1)
    publication.metric_sheet_payload = ["not", "a", "sheet"]
    publication.save(update_fields=["metric_sheet_payload"])
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["metric_sheet"] == {"status": "unavailable"}
    assert pair["allocation_history"]["status"] == "saved"

    publication.metric_sheet_payload = None
    publication.metric_sheet_coverage = ""
    publication.allocation_history_coverage = ""
    publication.save(
        update_fields=[
            "metric_sheet_payload",
            "metric_sheet_coverage",
            "allocation_history_coverage",
        ]
    )
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["metric_sheet"] == {"status": "unavailable"}
    assert pair["allocation_history"] == {"status": "unavailable"}
    assert pair["performance"] is not None


@pytest.mark.django_db
def test_group_build_failure_does_not_block_pair_publication(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio = _legacy_portfolio(test_user)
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
    _price("AAPL", "2026-01-15", "100")
    _price("AAPL", "2026-03-20", "125")
    with patch(
        "portfolios.saved_dashboard_groups.build_metric_sheet_payload",
        side_effect=RuntimeError("metric sheet failed"),
    ):
        published = publish_saved_dashboard_pair(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["version"] == published["version"]
    assert pair["metric_sheet"] == {"status": "unavailable"}
    assert pair["allocation_history"]["status"] == "saved"


@pytest.mark.django_db
def test_unsupported_foreign_default_and_currency_fail_closed(
    api_client, seeded, test_user, other_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    assert api_client.get(PAIR_URL, _pair_query(range="ALL")).json() == {
        "status": "unavailable"
    }
    assert api_client.get(PAIR_URL, _pair_query(benchmark="^GSPC")).json() == {
        "status": "unavailable"
    }
    other = APIClient()
    other.force_authenticate(user=other_user)
    ensure_default_portfolio(other_user)
    ensure_app_settings(other_user)
    stolen = other.get(PAIR_URL, _pair_query()).json()
    assert stolen == {"status": "unavailable"}
    assert "metric_sheet" not in stolen
    update_settings(test_user, display_currency="INR")
    assert api_client.get(PAIR_URL, _pair_query()).json() == {"status": "unavailable"}
    update_settings(test_user, display_currency="EUR")
    extra = Portfolio.objects.create(
        user=test_user, name="Growth", base_currency="EUR", is_active=True
    )
    publish_saved_dashboard_pair(test_user)
    extra.is_active = False
    extra.save(update_fields=["is_active"])
    missed = api_client.get(PAIR_URL, _pair_query()).json()
    assert missed == {"status": "unavailable"}
    assert "allocation_history" not in missed


@pytest.mark.django_db
def test_flag_off_hides_groups(api_client, seeded, test_user, pinned_today):
    _legacy_portfolio(test_user)
    response = api_client.get(PAIR_URL, _pair_query())
    assert response.status_code == 404
    assert "metric_sheet" not in response.json()


@pytest.mark.django_db
def test_supported_benchmark_metric_sheet_stays_independent(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    BenchmarkIndexConfig.objects.update_or_create(
        symbol="^GSPC",
        defaults={"display_name": "S&P 500", "enabled": True, "currency": "USD"},
    )
    _price("^GSPC", "2026-01-15", "5000", currency="USD")
    _price("^GSPC", "2026-03-20", "5200", currency="USD")
    publish_saved_dashboard_pair(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["metric_sheet"]["status"] == "saved"
    assert pair["metric_sheet"]["benchmark"] is None
    independent = _independent_metric(api_client, benchmark="^GSPC")
    assert independent.get("benchmark") is not None
    assert pair["metric_sheet"]["payload"] != independent
    assert pair["metric_sheet"]["payload"] == _independent_metric(api_client)


def _seed_unpublished(user):
    portfolio = _legacy_portfolio(user)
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
    _price("AAPL", "2026-01-15", "100")
    _price("AAPL", "2026-03-20", "125")
    Asset.objects.update_or_create(
        symbol="AAPL",
        defaults={
            "display_name": "Apple",
            "asset_type": AssetType.STOCK,
            "currency": "EUR",
            "is_active": True,
        },
    )
    return portfolio


@pytest.mark.django_db
def test_group_coverage_change_during_build_drops_only_that_group(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_unpublished(test_user)
    from portfolios.saved_dashboard_groups import build_metric_sheet_payload as real_metric

    def mutate_then_build(**kwargs):
        BenchmarkIndexConfig.objects.create(
            symbol="^GSPC",
            display_name="S&P during build",
            enabled=False,
            currency="USD",
        )
        return real_metric(**kwargs)

    with patch(
        "portfolios.saved_dashboard_groups.build_metric_sheet_payload",
        side_effect=mutate_then_build,
    ):
        publish_saved_dashboard_pair(test_user)
    publication = DashboardValuationPairPublication.objects.get(version=1)
    assert publication.summary_payload
    assert publication.metric_sheet_payload is None
    assert publication.metric_sheet_coverage == ""
    assert publication.allocation_history_payload is not None
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["metric_sheet"] == {"status": "unavailable"}
    assert pair["allocation_history"]["status"] == "saved"
    assert pair["allocation_history"]["payload"] == _independent_allocation(api_client)


@pytest.mark.django_db
def test_group_coverage_change_after_snapshot_drops_only_that_group(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_unpublished(test_user)
    from portfolios.saved_dashboard_groups import build_optional_groups as real_groups

    def snapshot_then_change(**kwargs):
        groups = real_groups(**kwargs)
        Asset.objects.filter(symbol="AAPL").update(display_name="Apple after snapshot")
        return groups

    with patch(
        "portfolios.saved_dashboard_groups.build_optional_groups",
        side_effect=snapshot_then_change,
    ):
        publish_saved_dashboard_pair(test_user)
    publication = DashboardValuationPairPublication.objects.get(version=1)
    assert publication.summary_payload
    assert publication.allocation_history_payload is None
    assert publication.allocation_history_coverage == ""
    assert publication.metric_sheet_payload is not None
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["allocation_history"] == {"status": "unavailable"}
    assert pair["metric_sheet"]["status"] == "saved"
    assert pair["metric_sheet"]["payload"] == _independent_metric(api_client)


@pytest.mark.django_db
def test_failed_group_sql_does_not_poison_pair_publication(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_unpublished(test_user)

    def fail_sql(**kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM kpulla6_169_missing_group_table")

    with patch(
        "portfolios.saved_dashboard_groups.build_metric_sheet_payload",
        side_effect=fail_sql,
    ):
        published = publish_saved_dashboard_pair(test_user)
    publication = DashboardValuationPairPublication.objects.get(version=published["version"])
    assert publication.summary_payload
    assert publication.metric_sheet_payload is None
    assert publication.allocation_history_payload is not None
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["metric_sheet"] == {"status": "unavailable"}
    assert pair["allocation_history"]["status"] == "saved"
    assert pair["summary"]["current_value"] is not None


@pytest.mark.django_db
def test_unsupported_group_payload_uses_independent_read(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    publication = DashboardValuationPairPublication.objects.get(version=1)
    payload = dict(publication.allocation_history_payload)
    payload["range"] = "1Y"
    publication.allocation_history_payload = payload
    publication.save(update_fields=["allocation_history_payload"])
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["allocation_history"] == {"status": "unavailable"}
    assert pair["metric_sheet"]["status"] == "saved"
