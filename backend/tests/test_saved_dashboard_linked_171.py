from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import override_settings
from rest_framework.test import APIClient

from market_data.models import Asset, AssetType, HistoricalPrice
from portfolios.models import (
    DashboardLinkedRangeResult,
    DashboardValuationPairPublication,
    DashboardValuationPairSet,
    Portfolio,
)
from portfolios.saved_dashboard_linked_ranges import (
    STORED_LINKED_RANGES,
    SUPPORTED_LINKED_RANGES,
    publish_linked_ranges,
)
from portfolios.saved_dashboard_pair import publish_saved_dashboard_pair
from portfolios.seed import ensure_default_portfolio
from settings_app.seed import ensure_app_settings
from settings_app.services import update_settings
from transactions.models import Transaction, TransactionType
from transactions.services import create_transaction

PAIR_URL = "/api/v1/portfolio/dashboard-valuation-pair"
LINKED_URL = "/api/v1/portfolio/dashboard-linked-range"
CHECK_URL = "/api/v1/portfolio/dashboard-valuation-pair/check"
PERF_URL = "/api/v1/portfolio/performance"
METRIC_URL = "/api/v1/analytics/performance-metrics"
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


def _linked_query(range_code, **overrides):
    params = _pair_query(range=range_code)
    params.update(overrides)
    return params


@pytest.fixture
def pair_enabled():
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        yield


@pytest.fixture
def pinned_today():
    with patch("portfolios.dates.current_date", return_value=PINNED_TODAY):
        yield PINNED_TODAY


def _seed_published(user, *, empty=False, gap=False):
    portfolio = _legacy_portfolio(user)
    ensure_app_settings(user)
    update_settings(user, display_currency="EUR", dashboard_default_scope="all")
    if not empty:
        Transaction.objects.create(
            portfolio=portfolio,
            asset_symbol="AAPL",
            date=date(2025, 6, 2),
            type=TransactionType.BUY,
            quantity=Decimal("10"),
            price_per_share=Decimal("100"),
            currency="EUR",
            fees=Decimal("0"),
        )
        _price("AAPL", "2025-06-02", "100")
        _price("AAPL", "2026-01-15", "110")
        if not gap:
            _price("AAPL", "2026-03-19", "120")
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
    return portfolio, publish_saved_dashboard_pair(user)


def _points(payload):
    if isinstance(payload, list):
        return payload
    return payload.get("points") or []


def _covered_buy(user, portfolio, *, qty="2", day=date(2026, 2, 2)):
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


def _metric_sql_boom(*_args, **_kwargs):
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM kpulla6_171_missing_metric_table")


@pytest.mark.django_db
def test_linked_ranges_match_independent_daily_payloads(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["range"] == "1Y"
    rows = DashboardLinkedRangeResult.objects.filter(
        publication__pair_set__user=test_user,
        publication__version=pair["version"],
    )
    assert rows.count() == len(STORED_LINKED_RANGES)
    assert set(rows.values_list("range_code", flat=True)) == set(STORED_LINKED_RANGES)

    for range_code in SUPPORTED_LINKED_RANGES:
        linked = api_client.get(LINKED_URL, _linked_query(range_code))
        assert linked.status_code == 200
        body = linked.json()
        assert body["status"] == "saved"
        assert body["range"] == range_code
        assert body["freshness"] == "current"
        independent_perf = api_client.get(
            PERF_URL,
            {
                "portfolio_scope": "all",
                "display_currency": "EUR",
                "metric": "value",
                "range": range_code,
            },
        ).json()
        independent_metric = api_client.get(
            METRIC_URL,
            {
                "portfolio_scope": "all",
                "display_currency": "EUR",
                "range": range_code,
            },
        ).json()
        assert body["performance"] == independent_perf
        assert body["metric_sheet"]["status"] == "saved"
        assert body["metric_sheet"]["payload"] == independent_metric
        points = _points(body["performance"])
        independent_points = _points(independent_perf)
        assert [point["date"] for point in points] == [
            point["date"] for point in independent_points
        ]
        if points:
            assert points[-1]["date"] == independent_points[-1]["date"]
            assert points[-1]["value"] == independent_points[-1]["value"]
        returns = independent_metric["metrics"]["return"]
        if range_code in {"1Y", "3Y", "5Y", "ALL"}:
            assert returns["twror"] is not None
            assert returns["cumulative_return"] is not None
            assert body["metric_sheet"]["payload"]["metrics"]["return"]["twror"] == returns["twror"]
        assert linked["Cache-Control"] == "private, no-store"

    check = api_client.post(
        CHECK_URL,
        {**_pair_query(), "held_version": pair["version"], "linked_range": "3Y"},
        format="json",
    )
    assert check.status_code == 200
    assert check.json()["range"] == "1Y"
    assert check.json()["linked_range"]["range"] == "3Y"
    assert check.json()["linked_range"]["performance"] == api_client.get(
        PERF_URL,
        {
            "portfolio_scope": "all",
            "display_currency": "EUR",
            "metric": "value",
            "range": "3Y",
        },
    ).json()


@pytest.mark.django_db
def test_gap_dates_and_empty_scope_match_independent(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user, gap=True)
    linked = api_client.get(LINKED_URL, _linked_query("30D")).json()
    independent = api_client.get(
        PERF_URL,
        {
            "portfolio_scope": "all",
            "display_currency": "EUR",
            "metric": "value",
            "range": "30D",
        },
    ).json()
    assert linked["performance"] == independent
    assert [point["date"] for point in _points(linked["performance"])] == [
        point["date"] for point in _points(independent)
    ]


@pytest.mark.django_db
def test_empty_scope_linked_range_matches_independent(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user, empty=True)
    linked = api_client.get(LINKED_URL, _linked_query("ALL")).json()
    independent = api_client.get(
        PERF_URL,
        {
            "portfolio_scope": "all",
            "display_currency": "EUR",
            "metric": "value",
            "range": "ALL",
        },
    ).json()
    metric = api_client.get(
        METRIC_URL,
        {"portfolio_scope": "all", "display_currency": "EUR", "range": "ALL"},
    ).json()
    assert linked["status"] == "saved"
    assert linked["performance"] == independent
    assert linked["metric_sheet"]["payload"] == metric


@pytest.mark.django_db
def test_missing_unsupported_uncovered_and_auth_fail_closed(
    api_client, anon_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    DashboardLinkedRangeResult.objects.filter(range_code="5Y").delete()
    missing = api_client.get(LINKED_URL, _linked_query("5Y")).json()
    assert missing == {"status": "unavailable"}
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"

    unsupported = api_client.get(LINKED_URL, _linked_query("2Y")).json()
    assert unsupported == {"status": "unavailable"}
    benchmark = api_client.get(
        LINKED_URL, _linked_query("3Y", benchmark="SPX")
    ).json()
    assert benchmark == {"status": "unavailable"}
    pair_non_default = api_client.get(PAIR_URL, _pair_query(range="3Y")).json()
    assert pair_non_default == {"status": "unavailable"}

    before = DashboardLinkedRangeResult.objects.count()
    api_client.get(LINKED_URL, _linked_query("3Y"))
    assert DashboardLinkedRangeResult.objects.count() == before

    HistoricalPrice.objects.filter(asset_symbol="AAPL", date=date(2026, 3, 20)).update(
        close_price=Decimal("130")
    )
    uncovered = api_client.get(LINKED_URL, _linked_query("3Y")).json()
    assert uncovered == {"status": "unavailable"}

    denied = anon_client.get(LINKED_URL, _linked_query("3Y"))
    assert denied.status_code in {401, 403}


@pytest.mark.django_db
def test_flag_off_hides_linked_range(api_client, seeded, test_user, pinned_today):
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        _seed_published(test_user)
    response = api_client.get(LINKED_URL, _linked_query("3Y"))
    assert response.status_code == 404


@pytest.mark.django_db
def test_default_pair_readable_before_linked_ranges(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    with patch(
        "portfolios.saved_dashboard_linked_ranges.try_publish_linked_ranges",
        return_value={"published": 0, "reason": "held"},
    ):
        _seed_published(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["performance"]
    assert api_client.get(LINKED_URL, _linked_query("3Y")).json() == {
        "status": "unavailable"
    }
    published = publish_linked_ranges(test_user, expected_version=pair["version"])
    assert published["published"] == len(STORED_LINKED_RANGES)
    assert api_client.get(LINKED_URL, _linked_query("3Y")).json()["status"] == "saved"


@pytest.mark.django_db
def test_linked_publication_failure_does_not_poison_pair(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    with patch(
        "portfolios.saved_dashboard_linked_ranges.build_value_performance_payload",
        side_effect=RuntimeError("linked boom"),
    ):
        _seed_published(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["metric_sheet"]["status"] == "saved"
    assert api_client.get(LINKED_URL, _linked_query("ALL")).json() == {
        "status": "unavailable"
    }


@pytest.mark.django_db
def test_retention_keeps_current_and_previous_linked_versions(
    seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    first = DashboardValuationPairSet.objects.get(user=test_user).current_version
    publish_saved_dashboard_pair(test_user)
    publish_saved_dashboard_pair(test_user)
    versions = set(
        DashboardValuationPairPublication.objects.filter(
            pair_set__user=test_user
        ).values_list("version", flat=True)
    )
    assert first not in versions
    assert len(versions) == 2
    linked_versions = set(
        DashboardLinkedRangeResult.objects.filter(
            publication__pair_set__user=test_user
        ).values_list("publication__version", flat=True)
    )
    assert linked_versions <= versions
    assert (
        DashboardLinkedRangeResult.objects.filter(
            publication__pair_set__user=test_user,
            publication__version=max(versions),
        ).count()
        <= len(STORED_LINKED_RANGES)
    )


@pytest.mark.django_db
def test_covered_write_between_pair_and_linked_refuses_publish(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    with patch(
        "portfolios.saved_dashboard_linked_ranges.try_publish_linked_ranges",
        return_value={"published": 0, "reason": "held"},
    ):
        portfolio, published = _seed_published(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    parent_generation = DashboardValuationPairPublication.objects.get(
        pair_set__user=test_user, version=pair["version"]
    ).covered_generation
    _covered_buy(test_user, portfolio)
    result = publish_linked_ranges(test_user, expected_version=published["version"])
    assert result["published"] == 0
    assert DashboardLinkedRangeResult.objects.filter(
        publication__pair_set__user=test_user,
        publication__version=pair["version"],
    ).count() == 0
    still = api_client.get(PAIR_URL, _pair_query()).json()
    assert still["status"] == "saved"
    assert still["version"] == pair["version"]
    assert still["freshness"] == "updating"
    assert api_client.get(LINKED_URL, _linked_query("3Y")).json() == {
        "status": "unavailable"
    }
    publication = DashboardValuationPairPublication.objects.get(
        pair_set__user=test_user, version=pair["version"]
    )
    assert publication.covered_generation == parent_generation


@pytest.mark.django_db
def test_stale_linked_publish_keeps_same_version_rows(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    before = list(
        DashboardLinkedRangeResult.objects.filter(
            publication__pair_set__user=test_user,
            publication__version=published["version"],
        ).values_list("id", "range_code", "covered_generation")
    )
    assert len(before) == len(STORED_LINKED_RANGES)
    _covered_buy(test_user, portfolio)
    result = publish_linked_ranges(test_user, expected_version=published["version"])
    assert result["published"] == 0
    after = list(
        DashboardLinkedRangeResult.objects.filter(
            publication__pair_set__user=test_user,
            publication__version=published["version"],
        ).values_list("id", "range_code", "covered_generation")
    )
    assert after == before
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["freshness"] == "updating"
    linked = api_client.get(LINKED_URL, _linked_query("5Y")).json()
    assert linked["status"] == "saved"
    assert linked["freshness"] == "updating"
    assert linked["freshness"] != "current"


@pytest.mark.django_db
def test_after_snapshot_covered_write_refuses_linked_publish(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    with patch(
        "portfolios.saved_dashboard_linked_ranges.try_publish_linked_ranges",
        return_value={"published": 0, "reason": "held"},
    ):
        portfolio, published = _seed_published(test_user)
    from portfolios import saved_dashboard_linked_ranges as linked_mod

    real_build = linked_mod._build_one_range
    wrote = {"done": False}

    def build_then_write(**kwargs):
        row = real_build(**kwargs)
        if not wrote["done"]:
            _covered_buy(test_user, portfolio)
            wrote["done"] = True
        return row

    with patch.object(linked_mod, "_build_one_range", side_effect=build_then_write):
        result = publish_linked_ranges(test_user, expected_version=published["version"])
    assert wrote["done"] is True
    assert result["published"] == 0
    assert api_client.get(PAIR_URL, _pair_query()).json()["status"] == "saved"
    assert DashboardLinkedRangeResult.objects.filter(
        publication__pair_set__user=test_user
    ).count() == 0


@pytest.mark.django_db
def test_owner_membership_rollover_and_late_generation_refuse_linked_publish(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    kept = DashboardLinkedRangeResult.objects.filter(
        publication__pair_set__user=test_user,
        publication__version=published["version"],
    ).count()
    assert kept == len(STORED_LINKED_RANGES)

    get_user_model().objects.filter(pk=test_user.pk).update(is_active=False)
    assert publish_linked_ranges(test_user, expected_version=published["version"])[
        "published"
    ] == 0
    get_user_model().objects.filter(pk=test_user.pk).update(is_active=True)
    test_user.refresh_from_db()

    Portfolio.objects.filter(pk=portfolio.pk).update(is_active=False)
    assert publish_linked_ranges(test_user, expected_version=published["version"])[
        "published"
    ] == 0
    Portfolio.objects.filter(pk=portfolio.pk).update(is_active=True)

    with patch("portfolios.dates.current_date", return_value=date(2026, 3, 21)):
        assert publish_linked_ranges(test_user, expected_version=published["version"])[
            "published"
        ] == 0

    _covered_buy(test_user, portfolio, qty="3", day=date(2026, 2, 4))
    late = publish_linked_ranges(test_user, expected_version=published["version"])
    assert late["published"] == 0
    assert (
        DashboardLinkedRangeResult.objects.filter(
            publication__pair_set__user=test_user,
            publication__version=published["version"],
        ).count()
        == kept
    )
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"


@pytest.mark.django_db
def test_metric_sql_failure_keeps_value_history_and_parity(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    with patch(
        "portfolios.saved_dashboard_linked_ranges.try_publish_linked_ranges",
        return_value={"published": 0, "reason": "held"},
    ):
        _seed_published(test_user)
    with patch(
        "portfolios.saved_dashboard_linked_ranges.build_metric_sheet_payload",
        side_effect=_metric_sql_boom,
    ):
        published = publish_linked_ranges(test_user)
    assert published["published"] == len(STORED_LINKED_RANGES)
    linked = api_client.get(LINKED_URL, _linked_query("3Y")).json()
    independent_perf = api_client.get(
        PERF_URL,
        {
            "portfolio_scope": "all",
            "display_currency": "EUR",
            "metric": "value",
            "range": "3Y",
        },
    ).json()
    assert linked["status"] == "saved"
    assert linked["performance"] == independent_perf
    assert linked["metric_sheet"] == {"status": "unavailable"}
    row = DashboardLinkedRangeResult.objects.get(range_code="3Y")
    assert row.performance_payload == independent_perf
    assert row.metric_sheet_payload in (None, {})
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"


@pytest.mark.django_db
def test_pending_and_unsupported_are_not_current(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
    current = api_client.get(LINKED_URL, _linked_query("3Y")).json()
    assert current["freshness"] == "current"
    _covered_buy(test_user, portfolio)
    pending = api_client.get(LINKED_URL, _linked_query("3Y")).json()
    assert pending["status"] == "saved"
    assert pending["freshness"] == "updating"
    unsupported = api_client.get(LINKED_URL, _linked_query("2Y")).json()
    assert unsupported == {"status": "unavailable"}
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["freshness"] == "updating"
