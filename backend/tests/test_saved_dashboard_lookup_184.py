"""Saved Dashboard lookup reuses one uncovered digest per request (#184)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from market_data.models import Asset, AssetType, BenchmarkIndexConfig, HistoricalPrice
from portfolios.models import (
    DashboardRefreshWork,
    DashboardSourceRevision,
    DashboardValuationPairPublication,
    DashboardValuationPairSet,
)
from portfolios.saved_dashboard_pair import lookup_saved_pair, publish_saved_dashboard_pair
from portfolios.saved_dashboard_refresh import process_one_refresh, uncovered_digest
from portfolios.seed import ensure_default_portfolio
from settings_app.seed import ensure_app_settings
from transactions.models import Transaction, TransactionType

PAIR_URL = "/api/v1/portfolio/dashboard-valuation-pair"
METRIC_URL = "/api/v1/analytics/performance-metrics"
ALLOC_URL = "/api/v1/portfolio/allocation-history"
NET_URL = "/api/v1/portfolio/net-contributions"
RECON_URL = "/api/v1/portfolio/reconciliation-report"
REVIEW_URL = "/api/v1/transactions/review"
PINNED_TODAY = date(2026, 3, 20)

# Post-change ceiling: one freshness digest plus one lookup revalidation.
# Pre-change lookup recomputed the uncovered digest once per optional group.
LOOKUP_UNCOVERED_DIGEST_BUDGET = 2
LOOKUP_QUERY_GROWTH_SLACK = 4
# Default current hit after unused refresh-work reads are deferred.
LOOKUP_CURRENT_TOTAL = 78
LOOKUP_CURRENT_SELECT = 66
LOOKUP_CURRENT_SAVEPOINT = 12
PAIR_SET_TABLE = DashboardValuationPairSet._meta.db_table
REFRESH_WORK_TABLE = DashboardRefreshWork._meta.db_table

GROUP_KEYS = (
    "metric_sheet",
    "allocation_history",
    "net_contributions",
    "reconciliation",
    "transaction_review",
)

UNCOVERED_TABLE_MARKERS = (
    "historical_prices",
    "fx_fxrate",
    "fx_rates",
    "cash_cashledgerentry",
    "cash_ledger",
    "debt_bankaccount",
    "debt_cashmovement",
    "debt_fixeddeposit",
    "transactions_pendingmutualfund",
    "settings_app_appsettings",
    "portfolios_portfolio",
    "market_data_asset",
    "market_data_historicalprice",
)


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
        "date": "2026-02-02",
        "type": "BUY",
        "quantity": "5",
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


def _seed_published(user, *, extra_prices: int = 0):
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
    for offset in range(extra_prices):
        _price("AAPL", f"2025-{(offset % 12) + 1:02d}-{(offset % 27) + 1:02d}", "90")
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


def _group_statuses(pair: dict) -> dict:
    return {key: pair[key]["status"] for key in GROUP_KEYS}


def _count_uncovered_calls(fn):
    calls = {"count": 0}
    real = uncovered_digest

    def wrapped(user):
        calls["count"] += 1
        return real(user)

    with (
        patch("portfolios.saved_dashboard_refresh.uncovered_digest", side_effect=wrapped),
        patch("portfolios.saved_dashboard_groups.uncovered_digest", side_effect=wrapped),
        patch(
            "portfolios.saved_dashboard_health_groups.uncovered_digest",
            side_effect=wrapped,
        ),
    ):
        result = fn()
    return result, calls["count"]


def _statement_head(sql: str) -> str:
    stripped = sql.lstrip()
    if not stripped:
        return ""
    return stripped.split(None, 1)[0].upper()


def _categorize_queries(captured) -> dict:
    uncovered = 0
    select = 0
    savepoint = 0
    pair_set_selects = 0
    work_reads = 0
    for query in captured.captured_queries:
        sql = query["sql"]
        lowered = sql.lower()
        head = _statement_head(sql)
        if head == "SELECT":
            select += 1
            if PAIR_SET_TABLE in lowered:
                pair_set_selects += 1
        elif head in {"SAVEPOINT", "RELEASE"} or (
            head == "ROLLBACK" and "SAVEPOINT" in sql.upper()
        ):
            savepoint += 1
        if REFRESH_WORK_TABLE in lowered:
            work_reads += 1
        if any(marker in lowered for marker in UNCOVERED_TABLE_MARKERS):
            uncovered += 1
    return {
        "total": len(captured.captured_queries),
        "select": select,
        "savepoint": savepoint,
        "pair_set_selects": pair_set_selects,
        "work_reads": work_reads,
        "uncovered_table": uncovered,
        "other": len(captured.captured_queries) - uncovered,
    }


def measure_lookup(user, query=None):
    query = query or _pair_query()

    def _run():
        with CaptureQueriesContext(connection) as captured:
            pair = lookup_saved_pair(user, query)
        return pair, _categorize_queries(captured)

    (pair, categories), digest_calls = _count_uncovered_calls(_run)
    return {
        "pair": pair,
        "digest_calls": digest_calls,
        **categories,
    }


@pytest.mark.django_db
def test_measure_lookup_query_counts_for_all_saved_groups(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    measured = measure_lookup(test_user)
    pair = measured["pair"]
    assert pair["status"] == "saved"
    assert pair["freshness"] == "current"
    assert _group_statuses(pair) == {key: "saved" for key in GROUP_KEYS}
    api = api_client.get(PAIR_URL, _pair_query())
    assert api.status_code == 200
    assert api.json()["metric_sheet"]["payload"] == pair["metric_sheet"]["payload"]
    # Counts only: no SQL text is asserted or persisted here.
    print(
        "lookup_measure",
        {
            "total": measured["total"],
            "select": measured["select"],
            "savepoint": measured["savepoint"],
            "pair_set_selects": measured["pair_set_selects"],
            "work_reads": measured["work_reads"],
            "uncovered_table": measured["uncovered_table"],
            "other": measured["other"],
            "digest_calls": measured["digest_calls"],
        },
    )
    assert measured["total"] == LOOKUP_CURRENT_TOTAL
    assert measured["select"] == LOOKUP_CURRENT_SELECT
    assert measured["savepoint"] == LOOKUP_CURRENT_SAVEPOINT
    assert measured["pair_set_selects"] == 1
    assert measured["work_reads"] == 0
    assert measured["digest_calls"] == LOOKUP_UNCOVERED_DIGEST_BUDGET
    assert pair["version"] >= 1
    assert pair["refresh_status"] == "current"
    assert pair["covered_generation"] >= 0


@pytest.mark.django_db
def test_saved_lookup_matches_independent_payloads_and_stays_private(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    pair = api_client.get(PAIR_URL, _pair_query())
    body = pair.json()
    assert pair.status_code == 200
    assert pair["Cache-Control"] == "private, no-store"
    assert body["status"] == "saved"
    assert body["freshness"] == "current"
    assert body["refresh_status"] == "current"
    assert body["version"] >= 1
    assert "covered_generation" in body
    assert body["metric_sheet"]["payload"] == api_client.get(
        METRIC_URL, {**_scope_query(), "range": "1Y"}
    ).json()
    assert body["allocation_history"]["payload"] == api_client.get(
        ALLOC_URL, {**_scope_query(), "range": "ALL"}
    ).json()
    assert body["net_contributions"]["payload"] == api_client.get(
        NET_URL, _scope_query()
    ).json()
    assert body["reconciliation"]["payload"] == api_client.get(
        RECON_URL, _scope_query()
    ).json()
    assert body["transaction_review"]["payload"] == api_client.get(
        REVIEW_URL, _scope_query()
    ).json()


@pytest.mark.django_db
def test_lookup_query_budget_and_fixture_growth_stay_bounded(
    seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user, extra_prices=0)
    small = measure_lookup(test_user)
    DashboardValuationPairPublication.objects.filter(pair_set__user=test_user).delete()
    from portfolios.models import DashboardValuationPairSet

    DashboardValuationPairSet.objects.filter(user=test_user).delete()
    _seed_published(test_user, extra_prices=24)
    grown = measure_lookup(test_user)
    assert small["pair"]["status"] == "saved"
    assert grown["pair"]["status"] == "saved"
    assert small["digest_calls"] <= LOOKUP_UNCOVERED_DIGEST_BUDGET
    assert grown["digest_calls"] <= LOOKUP_UNCOVERED_DIGEST_BUDGET
    assert grown["total"] <= small["total"] + LOOKUP_QUERY_GROWTH_SLACK
    repeated = measure_lookup(test_user)
    assert repeated["digest_calls"] == grown["digest_calls"]
    assert repeated["total"] == grown["total"]
    assert repeated["pair"]["summary"] == grown["pair"]["summary"]


@pytest.mark.django_db
def test_updating_failed_and_unsupported_keep_existing_freshness(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    current = api_client.get(PAIR_URL, _pair_query()).json()
    assert current["freshness"] == "current"
    response = api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio),
        format="json",
    )
    assert response.status_code == 201
    updating = api_client.get(PAIR_URL, _pair_query()).json()
    assert updating["status"] == "saved"
    assert updating["freshness"] == "updating"
    assert updating["version"] == published["version"]
    assert updating["metric_sheet"]["status"] == "saved"
    with patch(
        "portfolios.saved_dashboard_refresh.build_summary_payload",
        side_effect=RuntimeError("build failed"),
    ):
        for _ in range(5):
            with pytest.raises(RuntimeError):
                process_one_refresh()
    failed = api_client.get(PAIR_URL, _pair_query()).json()
    assert failed["status"] == "saved"
    assert failed["freshness"] == "update_failed"
    unsupported = api_client.get(PAIR_URL, _pair_query(range="7D")).json()
    assert unsupported == {"status": "unavailable"}


def _freshness_fields(body: dict) -> dict:
    return {
        "status": body["status"],
        "freshness": body["freshness"],
        "refresh_status": body["refresh_status"],
        "version": body["version"],
        "covered_generation": body["covered_generation"],
        "next_check_ms": body["next_check_ms"],
    }


@pytest.mark.django_db
def test_current_hit_stays_saved_when_refresh_work_is_missing(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _portfolio, published = _seed_published(test_user)
    current = api_client.get(PAIR_URL, _pair_query())
    assert current.status_code == 200
    assert current["Cache-Control"] == "private, no-store"
    baseline = _freshness_fields(current.json())
    assert baseline["freshness"] == "current"
    assert baseline["version"] == published["version"]
    DashboardRefreshWork.objects.filter(pair_set__user=test_user).delete()
    again = api_client.get(PAIR_URL, _pair_query())
    assert again.status_code == 200
    assert again["Cache-Control"] == "private, no-store"
    assert _freshness_fields(again.json()) == baseline
    assert again.json()["summary"] == current.json()["summary"]


@pytest.mark.django_db
def test_newer_trusted_revision_uses_work_status_and_missing_work_is_updating(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    current = api_client.get(PAIR_URL, _pair_query()).json()
    response = api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio),
        format="json",
    )
    assert response.status_code == 201
    work = DashboardRefreshWork.objects.get(pair_set__user=test_user)
    assert work.status == DashboardRefreshWork.STATUS_PENDING
    pending = api_client.get(PAIR_URL, _pair_query()).json()
    assert pending["status"] == "saved"
    assert pending["freshness"] == "updating"
    assert pending["refresh_status"] == "updating"
    assert pending["version"] == published["version"]
    assert pending["covered_generation"] > current["covered_generation"]
    assert current["next_check_ms"] == 1000
    assert pending["next_check_ms"] == 400
    work.delete()
    missing = api_client.get(PAIR_URL, _pair_query()).json()
    assert missing["status"] == "saved"
    assert missing["freshness"] == "updating"
    assert missing["refresh_status"] == "updating"
    assert missing["version"] == published["version"]
    assert missing["covered_generation"] == pending["covered_generation"]
    DashboardRefreshWork.objects.create(
        pair_set=DashboardValuationPairSet.objects.get(user=test_user),
        generation=pending["covered_generation"],
        status=DashboardRefreshWork.STATUS_FAILED,
    )
    failed = api_client.get(PAIR_URL, _pair_query()).json()
    assert failed["status"] == "saved"
    assert failed["freshness"] == "update_failed"
    assert failed["refresh_status"] == "failed"
    assert failed["version"] == published["version"]
    assert failed["covered_generation"] == pending["covered_generation"]


@pytest.mark.django_db
def test_covered_fingerprint_change_without_trusted_revision_is_unavailable(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    revision = DashboardSourceRevision.objects.get(user=test_user)
    trusted_fingerprint = revision.covered_fingerprint
    trusted_generation = revision.covered_generation
    Transaction.objects.filter(portfolio=portfolio).update(quantity=Decimal("11"))
    revision.refresh_from_db()
    assert revision.covered_fingerprint == trusted_fingerprint
    assert revision.covered_generation == trusted_generation
    response = api_client.get(PAIR_URL, _pair_query())
    assert response.status_code == 200
    assert response.json() == {"status": "unavailable"}
    assert published["version"] >= 1
    direct = lookup_saved_pair(test_user, _pair_query())
    assert direct is None


@pytest.mark.django_db
def test_group_only_miss_does_not_hide_pair_or_other_groups(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    BenchmarkIndexConfig.objects.update_or_create(
        symbol="^GSPC",
        defaults={"display_name": "S&P 500 coverage", "enabled": False, "currency": "USD"},
    )
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["metric_sheet"] == {"status": "unavailable"}
    assert pair["allocation_history"]["status"] == "saved"
    assert pair["net_contributions"]["status"] == "saved"
    assert pair["reconciliation"]["status"] == "saved"
    assert pair["transaction_review"]["status"] == "saved"


@pytest.mark.django_db
def test_uncovered_mutation_during_lookup_falls_back(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    calls = {"count": 0}
    real = uncovered_digest

    def mutating(user):
        digest = real(user)
        calls["count"] += 1
        if calls["count"] == 1:
            HistoricalPrice.objects.filter(
                asset_symbol="AAPL", date=date(2026, 3, 20)
            ).update(close_price=Decimal("140"))
        return digest

    with patch(
        "portfolios.saved_dashboard_refresh.uncovered_digest", side_effect=mutating
    ):
        pair = lookup_saved_pair(test_user, _pair_query())
        response = api_client.get(PAIR_URL, _pair_query())
    assert pair is None
    assert calls["count"] >= 2
    assert response.status_code == 200
    assert response.json() == {"status": "unavailable"}
    assert "summary" not in response.json()
    assert "freshness" not in response.json()


@pytest.mark.django_db
def test_uncovered_recheck_failure_falls_back_without_poisoning(
    seeded, test_user, pair_enabled, pinned_today
):
    from django.db import transaction as db_transaction
    from portfolios.models import Portfolio

    _seed_published(test_user)
    calls = {"count": 0}
    real = uncovered_digest

    def failing(user):
        calls["count"] += 1
        if calls["count"] >= 2:
            raise RuntimeError("uncovered recheck failed")
        return real(user)

    with db_transaction.atomic():
        with patch(
            "portfolios.saved_dashboard_refresh.uncovered_digest", side_effect=failing
        ):
            pair = lookup_saved_pair(test_user, _pair_query())
        assert pair is None
        assert Portfolio.objects.filter(user=test_user).exists()
    assert calls["count"] >= 2


@pytest.mark.django_db
def test_stale_foreign_and_anonymous_scope_do_not_serve_saved(
    api_client, seeded, test_user, other_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    foreign = APIClient()
    foreign.force_authenticate(user=other_user)
    ensure_default_portfolio(other_user)
    ensure_app_settings(other_user)
    foreign_pair = foreign.get(PAIR_URL, _pair_query()).json()
    assert foreign_pair == {"status": "unavailable"}
    stale = api_client.get(
        PAIR_URL, {"portfolio_id": 999999, "display_currency": "EUR", "metric": "value", "range": "1Y"}
    ).json()
    assert stale == {"status": "unavailable"}
    anon = APIClient().get(PAIR_URL, _pair_query())
    assert anon.status_code in {401, 403}


@pytest.mark.django_db
def test_group_sql_failure_stays_isolated(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    with patch(
        "portfolios.saved_dashboard_groups.metric_sheet_coverage_digest",
        side_effect=RuntimeError("group sql failed"),
    ):
        pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["metric_sheet"] == {"status": "unavailable"}
    assert pair["allocation_history"]["status"] == "saved"
    assert pair["net_contributions"]["status"] == "saved"
    assert pair["summary"]["current_value"] is not None


@pytest.mark.django_db
def test_two_users_and_repeated_requests_do_not_share_lookup_state(
    api_client, seeded, test_user, other_user, pair_enabled, pinned_today
):
    other = APIClient()
    other.force_authenticate(user=other_user)
    ensure_default_portfolio(other_user)
    ensure_app_settings(other_user)
    _price("MSFT", "2026-01-15", "200")
    _price("MSFT", "2026-03-20", "210")
    other_portfolio = _legacy_portfolio(other_user)
    Transaction.objects.create(
        portfolio=other_portfolio,
        asset_symbol="MSFT",
        date=date(2026, 1, 16),
        type=TransactionType.BUY,
        quantity=Decimal("3"),
        price_per_share=Decimal("200"),
        currency="EUR",
        fees=Decimal("0"),
    )
    Asset.objects.update_or_create(
        symbol="MSFT",
        defaults={
            "display_name": "Microsoft",
            "asset_type": AssetType.STOCK,
            "currency": "EUR",
            "is_active": True,
        },
    )
    _seed_published(test_user)
    publish_saved_dashboard_pair(other_user)
    first = api_client.get(PAIR_URL, _pair_query()).json()
    other_pair = other.get(PAIR_URL, _pair_query()).json()
    again = api_client.get(PAIR_URL, _pair_query()).json()
    assert first["status"] == "saved"
    assert other_pair["status"] == "saved"
    assert again["summary"] == first["summary"]
    assert other_pair["summary"]["current_value"] != first["summary"]["current_value"]
    assert again["metric_sheet"]["payload"] == first["metric_sheet"]["payload"]
    User = get_user_model()
    assert User.objects.filter(pk=other_user.pk).exists()
