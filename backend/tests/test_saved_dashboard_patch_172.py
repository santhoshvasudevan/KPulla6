from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APIClient

from market_data.models import Asset, AssetType, HistoricalPrice
from portfolios.models import (
    DashboardLinkedRangeResult,
    DashboardValuationPairPublication,
    DashboardValuationPairSet,
    Portfolio,
)
from portfolios.saved_dashboard_pair import publish_saved_dashboard_pair
from portfolios.saved_dashboard_patch import apply_daily_patch, build_daily_patch
from portfolios.saved_dashboard_refresh import process_one_refresh
from portfolios.seed import ensure_default_portfolio
from settings_app.seed import ensure_app_settings
from settings_app.services import update_settings
from transactions.models import Transaction, TransactionType
from transactions.services import create_transaction

PAIR_URL = "/api/v1/portfolio/dashboard-valuation-pair"
LINKED_URL = "/api/v1/portfolio/dashboard-linked-range"
CHECK_URL = "/api/v1/portfolio/dashboard-valuation-pair/check"
PERF_URL = "/api/v1/portfolio/performance"
PINNED_TODAY = date(2026, 3, 20)


def _price(symbol: str, d: str, close: str):
    HistoricalPrice.objects.update_or_create(
        asset_symbol=symbol,
        date=date.fromisoformat(d),
        defaults={
            "close_price": Decimal(close),
            "currency": "EUR",
            "source": "test",
            "asset_type": AssetType.STOCK,
        },
    )


def _pair_query(**overrides):
    params = {
        "portfolio_scope": "all",
        "display_currency": "EUR",
        "metric": "value",
        "range": "1Y",
    }
    params.update(overrides)
    return params


def _patch_query(held_version, **overrides):
    params = {
        **_pair_query(),
        "held_version": held_version,
        "accept_patch": True,
        "held_payload_format": 1,
        "held_range": "1Y",
        "linked_range": "1Y",
    }
    params.update(overrides)
    return params


def _series(count, *, start_day=1, value_offset=0):
    return [
        {
            "date": f"2026-01-{day:02d}",
            "value": day + value_offset,
            "metric": "value",
            "currency": "EUR",
        }
        for day in range(start_day, start_day + count)
    ]


@pytest.fixture
def pair_enabled():
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        yield


@pytest.fixture
def pinned_today():
    with patch("portfolios.dates.current_date", return_value=PINNED_TODAY):
        yield PINNED_TODAY


def _seed_published(user, *, gap=False):
    portfolio = ensure_default_portfolio(user)
    if portfolio.cash_aware_enabled:
        portfolio.cash_aware_enabled = False
        portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
    ensure_app_settings(user)
    update_settings(user, display_currency="EUR", dashboard_default_scope="all")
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


def _advance(user, portfolio, *, day=date(2026, 2, 2)):
    create_transaction(
        user,
        validated_data={
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": day,
            "type": TransactionType.BUY,
            "quantity": Decimal("2"),
            "price_per_share": Decimal("100"),
            "currency": "EUR",
            "fees": Decimal("0"),
        },
    )
    result = process_one_refresh()
    assert result["published"] is True
    return DashboardValuationPairSet.objects.get(user=user).current_version


def _independent(api_client, range_code):
    return api_client.get(
        PERF_URL,
        {
            "portfolio_scope": "all",
            "display_currency": "EUR",
            "metric": "value",
            "range": range_code,
        },
    ).json()


def test_daily_patch_replay_covers_replace_remove_add_and_unavailable():
    base = _series(20)
    current = [dict(point) for point in base]
    current[10] = {**current[10], "value": None}
    current[-1] = {**current[-1], "date": "2026-01-22", "value": 40}
    patch = build_daily_patch(base, current, base_version=1, version=2, range_code="1Y")
    assert patch is not None
    assert patch["efficient"] is True
    assert {item["op"] for item in patch["operations"]} == {
        "unavailable",
        "replace",
        "remove",
    }
    patch.pop("efficient")
    assert apply_daily_patch(base, patch) == current


def test_shape_change_and_inefficient_patch_are_refused():
    base = _series(8)
    shaped = {"points": base, "warnings": ["gap"]}
    assert build_daily_patch(base, shaped, base_version=1, version=2, range_code="1Y") is None
    changed = _series(8, value_offset=10)
    patch = build_daily_patch(base, changed, base_version=1, version=2, range_code="1Y")
    assert patch is not None
    assert patch["efficient"] is False
    patch.pop("efficient")
    assert apply_daily_patch(base, patch) == changed


@pytest.mark.django_db
def test_check_without_accept_patch_keeps_full_path(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    response = api_client.post(
        CHECK_URL, {**_pair_query(), "held_version": 1}, format="json"
    )
    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "saved"
    assert "performance" in body
    assert "delivery" not in body
    assert response["Cache-Control"] == "private, no-store"


@pytest.mark.django_db
def test_default_and_linked_patch_replay_match_full_calculators(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    base_pair = api_client.get(PAIR_URL, _pair_query()).json()
    base_linked = api_client.get(LINKED_URL, {**_pair_query(), "range": "3Y"}).json()
    version = _advance(test_user, portfolio, day=date(2026, 3, 19))
    assert version == published["version"] + 1

    full_check = api_client.post(
        CHECK_URL, {**_pair_query(), "held_version": published["version"]}, format="json"
    ).json()
    patched = api_client.post(
        CHECK_URL, _patch_query(published["version"]), format="json"
    ).json()
    assert patched["delivery"] == "patch", patched.get("fallback_reason")
    assert "performance" not in patched
    replayed = apply_daily_patch(base_pair["performance"], patched["performance_patch"])
    assert replayed == full_check["performance"] == _independent(api_client, "1Y")
    assert patched["summary"] == full_check["summary"]
    assert patched["version"] == version
    assert patched["range_start"] == full_check["range_start"]
    assert patched["range_end"] == full_check["range_end"]

    linked_check = api_client.post(
        CHECK_URL,
        _patch_query(published["version"], held_range="3Y", linked_range="3Y"),
        format="json",
    ).json()
    linked = linked_check["linked_range"]
    linked_full = api_client.get(LINKED_URL, {**_pair_query(), "range": "3Y"}).json()
    if linked["delivery"] == "patch":
        linked_replay = apply_daily_patch(
            base_linked["performance"], linked["performance_patch"]
        )
        assert linked_replay == linked_full["performance"]
    else:
        assert linked["delivery"] == "full"
        assert linked["performance"] == linked_full["performance"]
    assert linked_full["performance"] == _independent(api_client, "3Y")
    assert linked["metric_sheet"]["payload"] == linked_full["metric_sheet"]["payload"]


@pytest.mark.django_db
def test_same_version_repeat_and_backdated_carry_forward(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user, gap=True)
    first = api_client.post(
        CHECK_URL, _patch_query(published["version"]), format="json"
    ).json()
    second = api_client.post(
        CHECK_URL, _patch_query(published["version"]), format="json"
    ).json()
    assert first["delivery"] == "unchanged"
    assert second["delivery"] == "unchanged"
    assert first["performance"] == second["performance"]

    base = api_client.get(PAIR_URL, _pair_query()).json()
    _advance(test_user, portfolio, day=date(2025, 7, 1))
    patched = api_client.post(
        CHECK_URL, _patch_query(published["version"]), format="json"
    ).json()
    current = api_client.get(PAIR_URL, _pair_query()).json()
    independent = _independent(api_client, "1Y")
    assert current["performance"] == independent
    if patched["delivery"] == "patch":
        replayed = apply_daily_patch(base["performance"], patched["performance_patch"])
        assert replayed == current["performance"]
        changed_dates = [
            item["date"]
            for item in patched["performance_patch"]["operations"]
            if item["op"] != "remove"
        ]
        assert changed_dates
        assert max(changed_dates) >= "2026-03-20"
    else:
        assert patched["delivery"] == "full"
        assert patched["fallback_reason"] in {"inefficient", "unsafe"}
        assert patched["performance"] == current["performance"]
    base_points = base["performance"] if isinstance(base["performance"], list) else base["performance"]["points"]
    current_points = (
        current["performance"]
        if isinstance(current["performance"], list)
        else current["performance"]["points"]
    )
    later = [
        point["date"]
        for point, before in zip(current_points, base_points)
        if point["date"] >= "2025-07-01" and point != before
    ]
    assert later


@pytest.mark.django_db
def test_missing_retained_wrong_format_and_range_fall_back_to_full(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    _advance(test_user, portfolio, day=date(2026, 3, 19))
    _advance(test_user, portfolio, day=date(2026, 3, 18))
    missing = api_client.post(
        CHECK_URL, _patch_query(published["version"]), format="json"
    ).json()
    assert missing["delivery"] == "full"
    assert missing["fallback_reason"] == "missing_retained"
    assert "performance" in missing

    current = DashboardValuationPairSet.objects.get(user=test_user).current_version
    wrong_format = api_client.post(
        CHECK_URL,
        _patch_query(current - 1, held_payload_format=9),
        format="json",
    ).json()
    assert wrong_format["delivery"] == "full"
    assert wrong_format["fallback_reason"] == "wrong_format"

    wrong_range = api_client.post(
        CHECK_URL,
        _patch_query(current - 1, held_range="1Y", linked_range="3Y"),
        format="json",
    ).json()
    assert wrong_range["delivery"] == "full"
    assert wrong_range["fallback_reason"] == "wrong_range"
    assert wrong_range["linked_range"]["status"] == "saved"
    assert "performance" in wrong_range["linked_range"]


@pytest.mark.django_db
def test_patch_check_is_private_and_scope_bound(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    anonymous = APIClient()
    denied = anonymous.post(CHECK_URL, _patch_query(1), format="json")
    assert denied.status_code in {401, 403}

    other = get_user_model().objects.create_user(
        username="other172", password="x", email="other172@example.com"
    )
    foreign = APIClient()
    foreign.force_authenticate(user=other)
    foreign_body = foreign.post(CHECK_URL, _patch_query(1), format="json").json()
    assert foreign_body == {"status": "unavailable"}

    wrong_currency = api_client.post(
        CHECK_URL,
        _patch_query(1, display_currency="USD"),
        format="json",
    ).json()
    assert wrong_currency == {"status": "unavailable"}

    pair_get = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair_get["performance"] == _independent(api_client, "1Y")
    assert (
        DashboardValuationPairPublication.objects.filter(pair_set__user=test_user).count()
        == 1
    )
    publication = DashboardValuationPairPublication.objects.get(pair_set__user=test_user)
    assert publication.identity_proven is True
    assert publication.owner_id == test_user.id


@pytest.mark.django_db
def test_rebind_with_same_bounds_and_legacy_rows_fall_back_to_full(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    default, published = _seed_published(test_user)
    update_settings(
        test_user,
        dashboard_default_scope="portfolio",
        dashboard_default_portfolio_id=default.id,
    )
    publish_saved_dashboard_pair(test_user)
    first = DashboardValuationPairSet.objects.get(user=test_user).current_version
    base = api_client.get(
        PAIR_URL,
        {
            "portfolio_id": default.id,
            "display_currency": "EUR",
            "metric": "value",
            "range": "1Y",
        },
    ).json()

    other = Portfolio.objects.create(
        user=test_user, name="Growth", base_currency="EUR", is_active=True
    )
    Transaction.objects.create(
        portfolio=other,
        asset_symbol="AAPL",
        date=date(2025, 6, 2),
        type=TransactionType.BUY,
        quantity=Decimal("4"),
        price_per_share=Decimal("100"),
        currency="EUR",
        fees=Decimal("0"),
    )
    update_settings(
        test_user,
        dashboard_default_scope="portfolio",
        dashboard_default_portfolio_id=other.id,
    )
    republished = publish_saved_dashboard_pair(test_user)
    current = api_client.get(
        PAIR_URL,
        {
            "portfolio_id": other.id,
            "display_currency": "EUR",
            "metric": "value",
            "range": "1Y",
        },
    ).json()
    assert current["range_start"] == base["range_start"]
    assert current["range_end"] == base["range_end"]
    assert current["performance"] != base["performance"]

    rebound = api_client.post(
        CHECK_URL,
        {
            "portfolio_id": other.id,
            "display_currency": "EUR",
            "metric": "value",
            "range": "1Y",
            "held_version": first,
            "accept_patch": True,
            "held_payload_format": 1,
            "held_range": "1Y",
            "linked_range": "1Y",
        },
        format="json",
    ).json()
    assert rebound["delivery"] == "full"
    assert rebound["fallback_reason"] == "wrong_identity"
    assert rebound["performance"] == current["performance"]
    assert rebound["portfolio_id"] == other.id
    assert republished["version"] == first + 1

    previous = DashboardValuationPairPublication.objects.get(
        pair_set__user=test_user, version=first
    )
    previous.identity_proven = False
    previous.save(update_fields=["identity_proven"])
    legacy = api_client.post(
        CHECK_URL,
        {
            "portfolio_id": other.id,
            "display_currency": "EUR",
            "metric": "value",
            "range": "1Y",
            "held_version": first,
            "accept_patch": True,
            "held_payload_format": 1,
            "held_range": "1Y",
            "linked_range": "1Y",
        },
        format="json",
    ).json()
    assert legacy["delivery"] == "full"
    assert legacy["fallback_reason"] == "unproven_identity"
    assert legacy["performance"] == current["performance"]

    plain = api_client.post(
        CHECK_URL,
        {
            "portfolio_id": other.id,
            "display_currency": "EUR",
            "metric": "value",
            "range": "1Y",
            "held_version": first,
        },
        format="json",
    ).json()
    assert "delivery" not in plain
    assert plain["performance"] == current["performance"]
    assert published["version"] >= 1


@pytest.mark.django_db
def test_unproven_linked_row_falls_back_without_hiding_pair(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    linked = DashboardLinkedRangeResult.objects.get(
        publication__pair_set__user=test_user,
        publication__version=published["version"],
        range_code="3Y",
    )
    assert linked.identity_proven is True
    assert linked.owner_id == test_user.id
    _advance(test_user, portfolio, day=date(2026, 3, 19))
    current = DashboardValuationPairSet.objects.get(user=test_user).current_version
    linked = DashboardLinkedRangeResult.objects.get(
        publication__pair_set__user=test_user,
        publication__version=published["version"],
        range_code="3Y",
    )
    linked.identity_proven = False
    linked.save(update_fields=["identity_proven"])
    body = api_client.post(
        CHECK_URL,
        _patch_query(published["version"], linked_range="3Y", held_range="3Y"),
        format="json",
    ).json()
    assert body["version"] == current
    assert body["delivery"] in {"patch", "full", "unchanged"}
    assert body["linked_range"]["delivery"] == "full"
    assert body["linked_range"]["fallback_reason"] == "missing_retained_range"
    assert "performance" in body["linked_range"]
