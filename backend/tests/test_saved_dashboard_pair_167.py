from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from rest_framework.test import APIClient

from market_data.models import AssetType, HistoricalPrice
from portfolios.models import (
    DashboardValuationPairPublication,
    DashboardValuationPairSet,
    Portfolio,
)
from portfolios import saved_dashboard_pair
from portfolios.saved_dashboard_pair import (
    SavedDashboardPairError,
    disposable_sqlite_name,
    publish_saved_dashboard_pair,
    require_disposable_sqlite_before_write,
)
from portfolios.seed import ensure_default_portfolio
from settings_app.models import AppSettings
from settings_app.services import update_settings
from transactions.models import Transaction, TransactionType


PAIR_URL = "/api/v1/portfolio/dashboard-valuation-pair"
PINNED_TODAY = date(2026, 3, 20)


def _price(symbol: str, d: str, close: str, *, currency: str = "EUR"):
    HistoricalPrice.objects.create(
        asset_symbol=symbol,
        date=date.fromisoformat(d),
        close_price=Decimal(close),
        currency=currency,
        source="test",
        asset_type=AssetType.STOCK,
    )


def _buy(portfolio, symbol="AAPL", qty="10", price="100"):
    return Transaction.objects.create(
        portfolio=portfolio,
        asset_symbol=symbol,
        date=date(2026, 1, 15),
        type=TransactionType.BUY,
        quantity=Decimal(qty),
        price_per_share=Decimal(price),
        currency="EUR",
        fees=Decimal("0"),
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


@pytest.fixture
def pair_enabled():
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        yield


@pytest.fixture
def pinned_today():
    with patch("portfolios.dates.current_date", return_value=PINNED_TODAY):
        yield PINNED_TODAY


@pytest.mark.django_db
def test_flag_off_ignores_store_and_does_not_build(api_client, seeded, test_user, pinned_today):
    portfolio = ensure_default_portfolio(test_user)
    _buy(portfolio)
    _price("AAPL", "2026-03-20", "120")
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        publish_saved_dashboard_pair(test_user)
    response = api_client.get(PAIR_URL, _pair_query())
    assert response.status_code == 404
    assert response.json() == {"detail": "Not found"}
    assert response["Cache-Control"] == "private, no-store"
    assert DashboardValuationPairPublication.objects.count() == 1


@pytest.mark.django_db
def test_nonempty_pair_matches_independent_summary_and_value_history(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(portfolio)
    _price("AAPL", "2026-03-20", "125")
    published = publish_saved_dashboard_pair(test_user)
    pair = api_client.get(PAIR_URL, _pair_query())
    summary = api_client.get(
        "/api/v1/portfolio/summary?include_timeseries=false&portfolio_scope=all&display_currency=EUR"
    )
    performance = api_client.get(
        "/api/v1/portfolio/performance?metric=value&range=1Y&portfolio_scope=all&display_currency=EUR"
    )
    assert pair.status_code == 200
    body = pair.json()
    assert body["status"] == "saved"
    assert body["freshness"] == "saved_not_established_current"
    assert body["version"] == published["version"]
    assert body["summary"] == summary.json()
    assert body["performance"] == performance.json()
    points = body["performance"]["points"] if isinstance(body["performance"], dict) else body["performance"]
    eligible = [point for point in points if point.get("value") is not None]
    assert eligible
    assert eligible[-1]["value"] == body["summary"]["current_value"]
    assert pair["Cache-Control"] == "private, no-store"


@pytest.mark.django_db
def test_genuine_empty_pair_matches_independent_reads(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    publish_saved_dashboard_pair(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    summary = api_client.get(
        "/api/v1/portfolio/summary?include_timeseries=false&portfolio_scope=all&display_currency=EUR"
    ).json()
    performance = api_client.get(
        "/api/v1/portfolio/performance?metric=value&range=1Y&portfolio_scope=all&display_currency=EUR"
    ).json()
    assert pair["status"] == "saved"
    assert pair["summary"] == summary
    assert pair["performance"] == performance
    assert pair["summary"]["current_value"] in (0, 0.0, None) or pair["summary"]["total_invested"] in (0, 0.0)


@pytest.mark.django_db
def test_warning_or_missing_input_pair_matches_independent_reads(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(portfolio, symbol="NOPRICE")
    publish_saved_dashboard_pair(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    summary = api_client.get(
        "/api/v1/portfolio/summary?include_timeseries=false&portfolio_scope=all&display_currency=EUR"
    ).json()
    performance = api_client.get(
        "/api/v1/portfolio/performance?metric=value&range=1Y&portfolio_scope=all&display_currency=EUR"
    ).json()
    assert pair["summary"] == summary
    assert pair["performance"] == performance
    warnings = list(pair["summary"].get("warnings") or [])
    if isinstance(pair["performance"], dict):
        warnings.extend(pair["performance"].get("warnings") or [])
    assert warnings or pair["summary"].get("fx_status") != "ok" or pair["summary"]["current_value"] in (None, 0, 0.0)


@pytest.mark.django_db
def test_anonymous_pair_read_is_rejected(anon_client, pair_enabled):
    response = anon_client.get(PAIR_URL, _pair_query())
    assert response.status_code in (401, 403)


@pytest.mark.django_db
def test_other_owner_cannot_read_saved_pair(
    api_client, seeded, test_user, other_user, pair_enabled, pinned_today
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(portfolio)
    _price("AAPL", "2026-03-20", "110")
    publish_saved_dashboard_pair(test_user)
    other = APIClient()
    other.force_authenticate(user=other_user)
    ensure_default_portfolio(other_user)
    from settings_app.seed import ensure_app_settings

    ensure_app_settings(other_user)
    response = other.get(PAIR_URL, _pair_query())
    assert response.status_code == 200
    assert response.json() == {"status": "unavailable"}
    assert "summary" not in response.json()
    assert str(test_user.id) not in response.content.decode()


@pytest.mark.django_db
def test_currency_scope_date_and_membership_mismatch_fall_back(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    default = ensure_default_portfolio(test_user)
    extra = Portfolio.objects.create(
        user=test_user, name="Growth", base_currency="EUR", is_active=True
    )
    _buy(default)
    _price("AAPL", "2026-03-20", "130")
    publish_saved_dashboard_pair(test_user)

    currency_miss = api_client.get(PAIR_URL, _pair_query(display_currency="USD"))
    assert currency_miss.json() == {"status": "unavailable"}

    scope_miss = api_client.get(
        PAIR_URL, {"portfolio_id": extra.id, "display_currency": "EUR", "metric": "value", "range": "1Y"}
    )
    assert scope_miss.json() == {"status": "unavailable"}

    update_settings(test_user, display_currency="USD")
    settings_miss = api_client.get(PAIR_URL, _pair_query(display_currency="USD"))
    assert settings_miss.json() == {"status": "unavailable"}
    update_settings(test_user, display_currency="EUR")

    extra.is_active = False
    extra.save(update_fields=["is_active"])
    shrink = api_client.get(PAIR_URL, _pair_query())
    assert shrink.json() == {"status": "unavailable"}

    extra.is_active = True
    extra.save(update_fields=["is_active"])
    Portfolio.objects.create(user=test_user, name="Income", base_currency="EUR", is_active=True)
    grow = api_client.get(PAIR_URL, _pair_query())
    assert grow.json() == {"status": "unavailable"}


@pytest.mark.django_db
def test_stale_valuation_date_is_not_served(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    publish_saved_dashboard_pair(test_user)
    with patch("portfolios.dates.current_date", return_value=PINNED_TODAY + timedelta(days=1)):
        response = api_client.get(PAIR_URL, _pair_query())
    assert response.json() == {"status": "unavailable"}


@pytest.mark.django_db
def test_incomplete_or_malformed_publication_is_unavailable(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    publish_saved_dashboard_pair(test_user)
    publication = DashboardValuationPairPublication.objects.get()
    publication.performance_payload = None
    publication.save(update_fields=["performance_payload"])
    response = api_client.get(PAIR_URL, _pair_query())
    assert response.json() == {"status": "unavailable"}

    publication.performance_payload = ["not", "checked"]
    publication.summary_payload = None
    publication.save(update_fields=["performance_payload", "summary_payload"])
    response = api_client.get(PAIR_URL, _pair_query())
    assert response.json() == {"status": "unavailable"}


@pytest.mark.django_db
def test_single_scope_store_is_not_served_as_all(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio = ensure_default_portfolio(test_user)
    update_settings(
        test_user,
        dashboard_default_scope="portfolio",
        dashboard_default_portfolio_id=portfolio.id,
    )
    publish_saved_dashboard_pair(test_user)
    update_settings(test_user, dashboard_default_scope="all")
    response = api_client.get(PAIR_URL, _pair_query())
    assert response.json() == {"status": "unavailable"}


@pytest.mark.django_db
def test_paired_get_does_not_build_or_write(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    before_sets = DashboardValuationPairSet.objects.count()
    before_pubs = DashboardValuationPairPublication.objects.count()
    response = api_client.get(PAIR_URL, _pair_query())
    assert response.json() == {"status": "unavailable"}
    assert DashboardValuationPairSet.objects.count() == before_sets
    assert DashboardValuationPairPublication.objects.count() == before_pubs


@pytest.mark.django_db
def test_failed_publication_keeps_previous_complete_pair(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(portfolio)
    _price("AAPL", "2026-03-20", "140")
    first = publish_saved_dashboard_pair(test_user)
    with patch(
        "portfolios.saved_dashboard_pair.build_value_performance_payload",
        side_effect=RuntimeError("calculator failed"),
    ):
        with pytest.raises(RuntimeError):
            publish_saved_dashboard_pair(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["version"] == first["version"]
    assert DashboardValuationPairPublication.objects.count() == 1


@pytest.mark.django_db
def test_late_publication_cannot_overwrite_newer_version(
    seeded, test_user, pair_enabled, pinned_today
):
    publish_saved_dashboard_pair(test_user)
    pair_set = DashboardValuationPairSet.objects.get(user=test_user)
    pair_set.current_version = 9
    pair_set.save(update_fields=["current_version"])
    with patch(
        "portfolios.saved_dashboard_pair.DashboardValuationPairSet.objects.select_for_update"
    ) as locked:
        # Force the publish path to observe a newer version than the build started with.
        queryset = DashboardValuationPairSet.objects
        real = queryset.select_for_update

        calls = {"n": 0}

        def wrapper(*args, **kwargs):
            calls["n"] += 1
            result = real(*args, **kwargs)
            if calls["n"] > 1:
                pair_set.current_version = 9
                pair_set.save(update_fields=["current_version"])
            return result

        locked.side_effect = wrapper
        # Simpler direct assertion: bumping version before the locked publish check.
    pair_set.refresh_from_db()
    start = pair_set.current_version
    pair_set.current_version = start + 3
    pair_set.save(update_fields=["current_version"])
    with pytest.raises(SavedDashboardPairError, match="newer publication"):
        # Rebuild begins by reading current version, then we cannot easily inject.
        # Call the locked section behavior by publishing after an intervening bump
        # inside the calculator.
        def bump_then_build(**kwargs):
            current = DashboardValuationPairSet.objects.get(user=test_user)
            current.current_version = current.current_version + 1
            current.save(update_fields=["current_version"])
            from portfolios.report_payloads import build_value_performance_payload as real_build

            return real_build(**kwargs)

        with patch(
            "portfolios.saved_dashboard_pair.build_value_performance_payload",
            side_effect=bump_then_build,
        ):
            publish_saved_dashboard_pair(test_user)


@pytest.mark.django_db
def test_retention_keeps_current_and_previous_versions(
    seeded, test_user, pair_enabled, pinned_today
):
    publish_saved_dashboard_pair(test_user)
    publish_saved_dashboard_pair(test_user)
    publish_saved_dashboard_pair(test_user)
    versions = list(
        DashboardValuationPairPublication.objects.order_by("version").values_list("version", flat=True)
    )
    assert versions == [2, 3]


@pytest.mark.django_db
def test_publish_command_refuses_when_flag_off(seeded, test_user):
    with pytest.raises(CommandError, match="flag is off"):
        call_command("publish_saved_dashboard_pair", username=test_user.username)


@pytest.mark.django_db
def test_disposable_guard_refuses_postgres_engine():
    with override_settings(
        SAVED_DASHBOARD_PAIR_ENABLED=True,
        DATABASES={
            "default": {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": "portfolio_insight_kpulla6",
            }
        },
    ):
        with patch(
            "portfolios.saved_dashboard_pair.connection.settings_dict",
            {"ENGINE": "django.db.backends.postgresql", "NAME": "portfolio_insight_kpulla6"},
        ):
            with pytest.raises(SavedDashboardPairError, match="non-sqlite"):
                require_disposable_sqlite_before_write()


@pytest.mark.django_db
def test_independent_summary_and_performance_unchanged_when_pair_exists(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(portfolio)
    _price("AAPL", "2026-03-20", "150")
    before_summary = api_client.get(
        "/api/v1/portfolio/summary?include_timeseries=false&portfolio_scope=all&display_currency=EUR"
    ).json()
    before_perf = api_client.get(
        "/api/v1/portfolio/performance?metric=value&range=1Y&portfolio_scope=all&display_currency=EUR"
    ).json()
    publish_saved_dashboard_pair(test_user)
    after_summary = api_client.get(
        "/api/v1/portfolio/summary?include_timeseries=false&portfolio_scope=all&display_currency=EUR"
    ).json()
    after_perf = api_client.get(
        "/api/v1/portfolio/performance?metric=value&range=1Y&portfolio_scope=all&display_currency=EUR"
    ).json()
    assert after_summary == before_summary
    assert after_perf == before_perf
    assert AppSettings.objects.filter(user=test_user).exists()


@pytest.mark.django_db
def test_lookup_fails_closed_when_default_changes_during_lookup(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio = ensure_default_portfolio(test_user)
    update_settings(
        test_user,
        dashboard_default_scope="portfolio",
        dashboard_default_portfolio_id=portfolio.id,
    )
    publish_saved_dashboard_pair(test_user)
    update_settings(test_user, dashboard_default_scope="all")

    real = saved_dashboard_pair.resolve_saved_pair_identity
    calls = {"n": 0}

    def wrapper(user):
        identity = real(user)
        calls["n"] += 1
        if calls["n"] == 1:
            update_settings(
                user,
                dashboard_default_scope="portfolio",
                dashboard_default_portfolio_id=portfolio.id,
            )
        return identity

    with patch(
        "portfolios.saved_dashboard_pair.resolve_saved_pair_identity",
        side_effect=wrapper,
    ):
        response = api_client.get(PAIR_URL, _pair_query())
    assert response.json() == {"status": "unavailable"}
    assert "summary" not in response.json()


@pytest.mark.django_db
def test_lookup_fails_closed_when_currency_changes_during_lookup(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    update_settings(test_user, display_currency="USD")
    publish_saved_dashboard_pair(test_user)
    update_settings(test_user, display_currency="EUR")

    real = saved_dashboard_pair.resolve_saved_pair_identity
    calls = {"n": 0}

    def wrapper(user):
        identity = real(user)
        calls["n"] += 1
        if calls["n"] == 1:
            update_settings(user, display_currency="USD")
        return identity

    with patch(
        "portfolios.saved_dashboard_pair.resolve_saved_pair_identity",
        side_effect=wrapper,
    ):
        response = api_client.get(PAIR_URL, _pair_query())
    assert response.json() == {"status": "unavailable"}
    assert "summary" not in response.json()


@pytest.mark.django_db
def test_first_build_failure_leaves_no_pair_set(
    seeded, test_user, pair_enabled, pinned_today
):
    with patch(
        "portfolios.saved_dashboard_pair.build_summary_payload",
        side_effect=RuntimeError("calculator failed"),
    ):
        with pytest.raises(RuntimeError):
            publish_saved_dashboard_pair(test_user)
    assert DashboardValuationPairSet.objects.count() == 0
    assert DashboardValuationPairPublication.objects.count() == 0


@pytest.mark.django_db
def test_failed_rebuild_keeps_previous_publication_rows(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    first = publish_saved_dashboard_pair(test_user)
    with patch(
        "portfolios.saved_dashboard_pair.build_summary_payload",
        side_effect=RuntimeError("calculator failed"),
    ):
        with pytest.raises(RuntimeError):
            publish_saved_dashboard_pair(test_user)
    pair_set = DashboardValuationPairSet.objects.get(user=test_user)
    assert pair_set.current_version == first["version"]
    assert list(
        DashboardValuationPairPublication.objects.values_list("version", flat=True)
    ) == [first["version"]]
    body = api_client.get(PAIR_URL, _pair_query()).json()
    assert body["version"] == first["version"]
    assert body["range_start"]
    assert body["range_end"] == PINNED_TODAY.isoformat()


@pytest.mark.django_db
def test_disposable_guard_requires_test_env_and_known_memory_name(monkeypatch):
    assert disposable_sqlite_name(":memory:")
    assert disposable_sqlite_name(
        "file:memorydb_default?mode=memory&cache=shared"
    )
    assert disposable_sqlite_name(
        "file:memorydb_default_gw0?mode=memory&cache=shared"
    )
    assert not disposable_sqlite_name("/tmp/foo.db?mode=memory")
    assert not disposable_sqlite_name("file:memorydb_default")

    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True):
        monkeypatch.delenv("DJANGO_TEST_USE_SQLITE", raising=False)
        with patch(
            "portfolios.saved_dashboard_pair.connection.settings_dict",
            {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"},
        ):
            with pytest.raises(SavedDashboardPairError, match="DJANGO_TEST_USE_SQLITE"):
                require_disposable_sqlite_before_write()

        monkeypatch.setenv("DJANGO_TEST_USE_SQLITE", "1")
        with patch(
            "portfolios.saved_dashboard_pair.connection.settings_dict",
            {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": "/tmp/foo.db?mode=memory",
            },
        ):
            with override_settings(
                DATABASES={
                    "default": {
                        "ENGINE": "django.db.backends.sqlite3",
                        "NAME": "/tmp/foo.db?mode=memory",
                    }
                }
            ):
                with pytest.raises(SavedDashboardPairError, match="non-disposable"):
                    require_disposable_sqlite_before_write()

        with patch(
            "portfolios.saved_dashboard_pair.connection.settings_dict",
            {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": "file:memorydb_default?mode=memory&cache=shared",
            },
        ):
            require_disposable_sqlite_before_write()


@pytest.mark.django_db
def test_published_range_uses_canonical_inception_clamp(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(portfolio)
    _price("AAPL", "2026-03-20", "125")
    publish_saved_dashboard_pair(test_user)
    body = api_client.get(PAIR_URL, _pair_query()).json()
    assert body["range_start"] == "2026-01-15"
    assert body["range_end"] == "2026-03-20"
    assert body["valuation_date"] == "2026-03-20"
