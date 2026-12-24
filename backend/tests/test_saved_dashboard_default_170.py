from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import override_settings
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from debt.models import BankAccount, FixedDeposit, FixedDepositStatus
from market_data.models import Asset, AssetType, HistoricalPrice
from portfolios.models import (
    DashboardBootstrapCursor,
    DashboardValuationPairPublication,
    DashboardValuationPairSet,
)
from portfolios.saved_dashboard_bootstrap import (
    bootstrap_saved_dashboard,
    rollback_saved_dashboard_reads,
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
NET_URL = "/api/v1/portfolio/net-contributions"
RECON_URL = "/api/v1/portfolio/reconciliation-report"
REVIEW_URL = "/api/v1/transactions/review"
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


@pytest.mark.django_db
def test_default_health_groups_match_independent_and_are_current(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["freshness"] == "current"
    assert pair["net_contributions"]["status"] == "saved"
    assert pair["reconciliation"]["status"] == "saved"
    assert pair["transaction_review"]["status"] == "saved"
    assert pair["net_contributions"]["freshness"] == "current"
    assert pair["reconciliation"]["freshness"] == "current"
    assert pair["transaction_review"]["freshness"] == "current"
    assert pair["metric_sheet"]["version"] == pair["version"]
    assert pair["allocation_history"]["version"] == pair["version"]
    assert pair["net_contributions"]["version"] == pair["version"]
    assert pair["reconciliation"]["version"] == pair["version"]
    assert pair["transaction_review"]["version"] == pair["version"]
    assert pair["net_contributions"]["payload"] == api_client.get(NET_URL, _scope_query()).json()
    assert pair["reconciliation"]["payload"] == api_client.get(RECON_URL, _scope_query()).json()
    review = api_client.get(REVIEW_URL, {"portfolio_scope": "all"}).json()
    assert pair["transaction_review"]["payload"] == review
    assert pair["reconciliation"]["payload"]["status"] != pair["transaction_review"]["payload"].get(
        "status"
    )
    check = api_client.post(
        CHECK_URL, {**_pair_query(), "held_version": pair["version"]}, format="json"
    )
    assert check.status_code == 200
    assert check.json()["freshness"] == "current"
    assert check["Cache-Control"] == "private, no-store"


@pytest.mark.django_db
def test_genuine_empty_and_cash_aware_health_match_independent(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio = _legacy_portfolio(test_user)
    publish_saved_dashboard_pair(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["net_contributions"]["payload"] == api_client.get(NET_URL, _scope_query()).json()
    assert pair["reconciliation"]["payload"] == api_client.get(RECON_URL, _scope_query()).json()
    empty = api_client.get(PAIR_URL, _pair_query()).json()
    assert empty["status"] == "saved"
    assert empty["freshness"] == "current"
    assert empty["net_contributions"]["payload"] == api_client.get(NET_URL, _scope_query()).json()
    assert empty["reconciliation"]["payload"] == api_client.get(RECON_URL, _scope_query()).json()
    assert empty["transaction_review"]["payload"] == api_client.get(
        REVIEW_URL, {"portfolio_scope": "all"}
    ).json()
    _seed_published(test_user, cash_aware=True)
    HistoricalPrice.objects.filter(asset_symbol="AAPL", date=PINNED_TODAY).delete()
    publish_saved_dashboard_pair(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["net_contributions"]["payload"] == api_client.get(NET_URL, _scope_query()).json()
    assert pair["reconciliation"]["payload"] == api_client.get(RECON_URL, _scope_query()).json()
    assert pair["transaction_review"]["payload"] == api_client.get(
        REVIEW_URL, {"portfolio_scope": "all"}
    ).json()
    independent_summary = api_client.get(
        "/api/v1/portfolio/summary",
        {**_scope_query(), "include_timeseries": "false"},
    ).json()
    assert pair["summary"] == independent_summary
    assert pair["summary"].get("cash_summary", {}).get("total_display_value") == 250.0
    assert portfolio.id


@pytest.mark.django_db
def test_fixed_deposit_health_payloads_match_independent_and_invalidate(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user, cash_aware=True)
    bank = BankAccount.objects.create(
        user=test_user,
        portfolio=portfolio,
        name="FD Bank",
        institution_name="HDFC",
        account_number="FD-170",
        currency="EUR",
    )
    fd = FixedDeposit.objects.create(
        user=test_user,
        portfolio=portfolio,
        bank_account=bank,
        institution_name="HDFC",
        deposit_account_number="FD-170",
        principal_amount=Decimal("1000"),
        currency="EUR",
        interest_rate_percent=Decimal("6"),
        interest_payout_frequency="ANNUALLY",
        investment_date=date(2025, 1, 1),
        maturity_date=date(2027, 1, 1),
        status=FixedDepositStatus.ACTIVE,
        is_active=True,
    )
    publish_saved_dashboard_pair(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["freshness"] == "current"
    assert pair["summary"].get("has_fixed_deposits") is True
    assert pair["net_contributions"]["payload"] == api_client.get(NET_URL, _scope_query()).json()
    assert pair["reconciliation"]["payload"] == api_client.get(RECON_URL, _scope_query()).json()
    assert pair["transaction_review"]["payload"] == api_client.get(
        REVIEW_URL, {"portfolio_scope": "all"}
    ).json()
    fd.interest_rate_percent = Decimal("7")
    fd.save(update_fields=["interest_rate_percent", "updated_at"])
    changed = api_client.get(PAIR_URL, _pair_query()).json()
    assert changed["status"] == "unavailable"


@pytest.mark.django_db
def test_group_miss_does_not_hide_other_health_inputs(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    publication = DashboardValuationPairPublication.objects.get(pair_set__user=test_user)
    publication.reconciliation_coverage = "0" * 64
    publication.save(update_fields=["reconciliation_coverage"])
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["reconciliation"]["status"] == "unavailable"
    assert pair["transaction_review"]["status"] == "saved"
    assert pair["net_contributions"]["status"] == "saved"


@pytest.mark.django_db
def test_market_change_and_valuation_rollover_invalidate_saved_current(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    _price("AAPL", "2026-03-20", "130")
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "unavailable"
    publish_saved_dashboard_pair(test_user)
    with patch("portfolios.dates.current_date", return_value=date(2026, 3, 21)):
        rolled = api_client.get(PAIR_URL, _pair_query()).json()
    assert rolled["status"] == "unavailable"


@pytest.mark.django_db
def test_covered_refresh_returns_current_health_groups(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
    before = api_client.get(PAIR_URL, _pair_query()).json()
    response = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-02-02",
            "type": "BUY",
            "quantity": "5",
            "price_per_share": "100",
            "currency": "EUR",
            "fees": "0",
        },
        format="json",
    )
    assert response.status_code == 201
    updating = api_client.get(PAIR_URL, _pair_query()).json()
    assert updating["freshness"] == "updating"
    process_one_refresh()
    refreshed = api_client.get(PAIR_URL, _pair_query()).json()
    assert refreshed["freshness"] == "current"
    assert refreshed["version"] > before["version"]
    assert refreshed["net_contributions"]["payload"] == api_client.get(
        NET_URL, _scope_query()
    ).json()
    assert refreshed["reconciliation"]["payload"] == api_client.get(
        RECON_URL, _scope_query()
    ).json()


@pytest.mark.django_db
def test_get_never_bootstraps_and_rollback_falls_back(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _legacy_portfolio(test_user)
    before = DashboardValuationPairPublication.objects.count()
    miss = api_client.get(PAIR_URL, _pair_query()).json()
    assert miss["status"] == "unavailable"
    assert DashboardValuationPairPublication.objects.count() == before
    publish_saved_dashboard_pair(test_user)
    hit = api_client.get(PAIR_URL, _pair_query()).json()
    assert hit["status"] == "saved"
    rollback_saved_dashboard_reads()
    rolled = api_client.get(PAIR_URL, _pair_query()).json()
    assert rolled["status"] == "unavailable"
    assert DashboardValuationPairSet.objects.get(user=test_user).serving_enabled is False
    assert Transaction.objects.filter(portfolio__user=test_user).count() == 0


@pytest.mark.django_db
def test_bootstrap_is_bounded_resumable_and_derive_only(
    seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    DashboardValuationPairPublication.objects.all().delete()
    DashboardValuationPairSet.objects.all().delete()
    other = get_user_model().objects.create_user(
        username="other170", email="other170@example.com", password="x"
    )
    ensure_default_portfolio(other)
    ensure_app_settings(other)
    update_settings(other, display_currency="EUR", dashboard_default_scope="all")
    source_before = Transaction.objects.count()
    first = bootstrap_saved_dashboard(max_owners=1, after_user_id=test_user.id - 1)
    assert first["processed"] == 1
    assert first["published"] == 1
    assert first["max_owners"] == 1
    assert first["max_concurrency"] == 1
    cursor = DashboardBootstrapCursor.objects.get(name="saved_default")
    assert cursor.last_user_id == first["last_user_id"]
    second = bootstrap_saved_dashboard(max_owners=8)
    assert second["processed"] >= 1
    assert Transaction.objects.count() == source_before
    assert DashboardValuationPairPublication.objects.filter(pair_set__user=test_user).exists()


@pytest.mark.django_db
def test_bootstrap_failure_does_not_advance_past_failed_owner(
    seeded, test_user, pair_enabled, pinned_today
):
    _legacy_portfolio(test_user)
    with patch(
        "portfolios.saved_dashboard_bootstrap.publish_saved_dashboard_pair",
        side_effect=RuntimeError("boom"),
    ):
        result = bootstrap_saved_dashboard(max_owners=1, after_user_id=test_user.id - 1)
    assert result["failed"] == 1
    cursor = DashboardBootstrapCursor.objects.get(name="saved_default")
    assert cursor.last_user_id == test_user.id - 1
    retry = bootstrap_saved_dashboard(max_owners=1, after_user_id=test_user.id - 1)
    assert retry["published"] == 1


@pytest.mark.django_db
def test_membership_loss_and_foreign_owner_do_not_serve_saved(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
    other = get_user_model().objects.create_user(
        username="foreign170", email="foreign170@example.com", password="x"
    )
    foreign = APIClient()
    foreign.force_authenticate(user=other)
    body = foreign.get(PAIR_URL, _pair_query()).json()
    assert body["status"] == "unavailable"
    portfolio.is_active = False
    portfolio.save(update_fields=["is_active", "updated_at"])
    lost = api_client.get(PAIR_URL, _pair_query()).json()
    assert lost["status"] == "unavailable"


@pytest.mark.django_db
def test_absent_provenance_and_untracked_writer_are_not_current(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["freshness"] == "current"
    publication = DashboardValuationPairPublication.objects.get(
        pair_set__user=test_user, version=published["version"]
    )
    publication.covered_fingerprint = ""
    publication.save(update_fields=["covered_fingerprint"])
    assert api_client.get(PAIR_URL, _pair_query()).json() == {"status": "unavailable"}
    publish_saved_dashboard_pair(test_user)
    Transaction.objects.create(
        portfolio=portfolio,
        asset_symbol="AAPL",
        date=date(2026, 2, 2),
        type=TransactionType.BUY,
        quantity=Decimal("1"),
        price_per_share=Decimal("100"),
        currency="EUR",
        fees=Decimal("0"),
    )
    missed = api_client.get(PAIR_URL, _pair_query()).json()
    assert missed == {"status": "unavailable"}


@pytest.mark.django_db
def test_rollback_persists_through_worker_and_publication(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
    source_before = list(
        Transaction.objects.filter(portfolio=portfolio).values_list("id", "quantity")
    )
    rollback_saved_dashboard_reads()
    assert DashboardValuationPairSet.objects.get(user=test_user).serving_enabled is False
    response = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-02-02",
            "type": "BUY",
            "quantity": "1",
            "price_per_share": "100",
            "currency": "EUR",
            "fees": "0",
        },
        format="json",
    )
    assert response.status_code == 201
    process_one_refresh()
    publish_saved_dashboard_pair(test_user)
    pair_set = DashboardValuationPairSet.objects.get(user=test_user)
    assert pair_set.serving_enabled is False
    assert api_client.get(PAIR_URL, _pair_query()).json()["status"] == "unavailable"
    source_after = list(
        Transaction.objects.filter(portfolio=portfolio).values_list("id", "quantity")
    )
    assert source_after[:-1] == source_before
    assert len(source_after) == len(source_before) + 1


@pytest.mark.django_db
def test_bootstrap_older_restart_does_not_rewind_cursor(
    seeded, test_user, pair_enabled, pinned_today
):
    _legacy_portfolio(test_user)
    other = get_user_model().objects.create_user(
        username="rewind170", email="rewind170@example.com", password="x"
    )
    ensure_default_portfolio(other)
    ensure_app_settings(other)
    update_settings(other, display_currency="EUR", dashboard_default_scope="all")
    first = bootstrap_saved_dashboard(max_owners=1, after_user_id=0)
    cursor = DashboardBootstrapCursor.objects.get(name="saved_default")
    advanced = cursor.last_user_id
    assert advanced == first["last_user_id"]
    again = bootstrap_saved_dashboard(max_owners=1, after_user_id=0)
    cursor.refresh_from_db()
    assert cursor.last_user_id >= advanced
    assert again["last_user_id"] >= advanced


@pytest.mark.django_db
def test_bootstrap_command_refuses_when_flag_off(seeded, test_user):
    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=False):
        with pytest.raises(Exception):
            call_command("bootstrap_saved_dashboard", max_owners=1)
