from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction as db_transaction
from django.test import override_settings
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from debt.models import BankAccount, FixedDeposit, FixedDepositStatus
from market_data.models import AssetType, HistoricalPrice
from portfolios.models import (
    DashboardRefreshWork,
    DashboardSourceRevision,
    DashboardValuationPairPublication,
    DashboardValuationPairSet,
    Portfolio,
)
from portfolios.saved_dashboard_pair import (
    SavedDashboardPairError,
    disposable_postgres_runtime,
    publish_saved_dashboard_pair,
    require_saved_pair_runtime_before_write,
)
from portfolios.saved_dashboard_refresh import (
    claim_refresh_work,
    process_claimed_work,
    process_one_refresh,
)
from portfolios.seed import ensure_default_portfolio
from settings_app.seed import ensure_app_settings
from settings_app.services import update_settings
from transactions.models import Transaction, TransactionType
from transactions.services import create_transaction

PAIR_URL = "/api/v1/portfolio/dashboard-valuation-pair"
CHECK_URL = "/api/v1/portfolio/dashboard-valuation-pair/check"
RETRY_URL = "/api/v1/portfolio/dashboard-valuation-pair/retry"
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


def _seed_published(user):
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
    return portfolio, publish_saved_dashboard_pair(user)


@pytest.mark.django_db
def test_covered_commit_advances_revision_and_work(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    before = api_client.get(PAIR_URL, _pair_query()).json()
    assert before["freshness"] == "saved_not_established_current"
    response = api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="5", date="2026-02-02"),
        format="json",
    )
    assert response.status_code == 201
    revision = DashboardSourceRevision.objects.get(user=test_user)
    work = DashboardRefreshWork.objects.get(pair_set__user=test_user)
    assert revision.covered_generation == 1
    assert work.generation == 1
    assert work.status == DashboardRefreshWork.STATUS_PENDING
    assert work.earliest_dirty_date == date(2026, 2, 2)
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["status"] == "saved"
    assert pair["freshness"] == "updating"
    assert pair["version"] == published["version"]
    assert pair["summary"]["current_value"] == before["summary"]["current_value"]
    check = api_client.post(CHECK_URL, {**_pair_query(), "held_version": published["version"]}, format="json")
    assert check.status_code == 200
    assert check.json()["freshness"] == "updating"
    assert DashboardRefreshWork.objects.count() == 1


@pytest.mark.django_db
def test_rollback_enqueues_neither_revision_nor_work(
    seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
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
    revision = DashboardSourceRevision.objects.get(user=test_user)
    work = DashboardRefreshWork.objects.get(pair_set__user=test_user)
    assert revision.covered_generation == 0
    assert work.status == DashboardRefreshWork.STATUS_IDLE
    assert Transaction.objects.filter(portfolio=portfolio).count() == 1


@pytest.mark.django_db
def test_refresh_publishes_matching_independent_pair(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, first = _seed_published(test_user)
    api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="5", date="2026-02-02"),
        format="json",
    )
    result = process_one_refresh()
    assert result["published"] is True
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    summary = api_client.get(
        "/api/v1/portfolio/summary?include_timeseries=false&portfolio_scope=all&display_currency=EUR"
    ).json()
    performance = api_client.get(
        "/api/v1/portfolio/performance?metric=value&range=1Y&portfolio_scope=all&display_currency=EUR"
    ).json()
    assert pair["freshness"] == "saved_not_established_current"
    assert pair["version"] == first["version"] + 1
    assert pair["summary"] == summary
    assert pair["performance"] == performance
    work = DashboardRefreshWork.objects.get()
    assert work.status == DashboardRefreshWork.STATUS_IDLE
    versions = list(
        DashboardValuationPairPublication.objects.order_by("version").values_list(
            "version", flat=True
        )
    )
    assert versions == [first["version"], first["version"] + 1]


@pytest.mark.django_db
def test_uncovered_price_or_cash_change_falls_back(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
    _price("AAPL", "2026-03-20", "200")
    missed = api_client.get(PAIR_URL, _pair_query()).json()
    assert missed == {"status": "unavailable"}
    _price("AAPL", "2026-03-20", "125")
    publish_saved_dashboard_pair(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 3, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("50"),
    )
    cash_miss = api_client.get(PAIR_URL, _pair_query()).json()
    assert cash_miss == {"status": "unavailable"}


@pytest.mark.django_db
def test_untracked_transaction_insert_falls_back(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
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
    assert api_client.get(PAIR_URL, _pair_query()).json() == {"status": "unavailable"}


@pytest.mark.django_db
def test_membership_loss_and_other_owner_fail_closed(
    api_client, seeded, test_user, other_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    extra = Portfolio.objects.create(
        user=test_user, name="Growth", base_currency="EUR", is_active=True
    )
    publish_saved_dashboard_pair(test_user)
    extra.is_active = False
    extra.save(update_fields=["is_active"])
    assert api_client.get(PAIR_URL, _pair_query()).json() == {"status": "unavailable"}
    other = APIClient()
    other.force_authenticate(user=other_user)
    ensure_default_portfolio(other_user)
    from settings_app.seed import ensure_app_settings

    ensure_app_settings(other_user)
    stolen = other.get(PAIR_URL, _pair_query())
    assert stolen.json() == {"status": "unavailable"}
    assert "summary" not in stolen.json()


@pytest.mark.django_db
def test_reads_do_not_enqueue_or_write(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    _seed_published(test_user)
    before_work = list(DashboardRefreshWork.objects.values_list("status", "generation"))
    before_pubs = DashboardValuationPairPublication.objects.count()
    api_client.get(PAIR_URL, _pair_query())
    api_client.post(CHECK_URL, {**_pair_query(), "held_version": 1}, format="json")
    assert list(DashboardRefreshWork.objects.values_list("status", "generation")) == before_work
    assert DashboardValuationPairPublication.objects.count() == before_pubs


@pytest.mark.django_db
def test_flag_off_write_does_not_touch_refresh_tables(api_client, seeded, test_user, pinned_today):
    portfolio = _legacy_portfolio(test_user)
    _price("AAPL", "2026-03-20", "125")
    response = api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio),
        format="json",
    )
    assert response.status_code == 201
    assert DashboardSourceRevision.objects.count() == 0
    assert DashboardRefreshWork.objects.count() == 0
    assert api_client.get(PAIR_URL, _pair_query()).status_code == 404


@pytest.mark.django_db
def test_late_generation_does_not_publish_or_ack_newer_work(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, first = _seed_published(test_user)
    api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="2", date="2026-02-02"),
        format="json",
    )
    from portfolios.saved_dashboard_refresh import claim_refresh_work

    claimed = claim_refresh_work()
    assert claimed is not None
    api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="3", date="2026-02-03"),
        format="json",
    )
    from portfolios.saved_dashboard_refresh import process_claimed_work

    result = process_claimed_work(claimed)
    assert result["published"] is False
    work = DashboardRefreshWork.objects.get()
    assert work.generation == 2
    assert work.status == DashboardRefreshWork.STATUS_PENDING
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["version"] == first["version"]
    later = process_one_refresh()
    assert later["published"] is True
    refreshed = api_client.get(PAIR_URL, _pair_query()).json()
    assert refreshed["version"] == first["version"] + 1
    assert refreshed["freshness"] == "saved_not_established_current"


@pytest.mark.django_db
def test_failed_refresh_retries_then_explicit_retry(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
    api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="4", date="2026-02-02"),
        format="json",
    )
    with patch(
        "portfolios.saved_dashboard_refresh.build_summary_payload",
        side_effect=RuntimeError("build failed"),
    ):
        for _ in range(5):
            with pytest.raises(RuntimeError):
                process_one_refresh()
    work = DashboardRefreshWork.objects.get()
    assert work.status == DashboardRefreshWork.STATUS_FAILED
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["freshness"] == "update_failed"
    retry = api_client.post(RETRY_URL, {}, format="json")
    assert retry.json() == {"status": "queued"}
    result = process_one_refresh()
    assert result["published"] is True


@pytest.mark.django_db
def test_refresh_command_refuses_live_postgres_shape():
    with override_settings(
        SAVED_DASHBOARD_PAIR_ENABLED=True,
        DATABASES={
            "default": {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": "portfolio_insight_kpulla6",
                "USER": "santhosh_admin",
                "HOST": "127.0.0.1",
                "PORT": "5432",
            }
        },
    ):
        with patch(
            "portfolios.saved_dashboard_pair.connection.settings_dict",
            {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": "portfolio_insight_kpulla6",
                "USER": "santhosh_admin",
                "HOST": "127.0.0.1",
                "PORT": "5432",
            },
        ):
            assert disposable_postgres_runtime() is False
            with pytest.raises(SavedDashboardPairError, match="non-disposable"):
                require_saved_pair_runtime_before_write()
            with pytest.raises(CommandError):
                call_command("refresh_saved_dashboard_pair")


@pytest.mark.django_db
def test_env_boolean_alone_does_not_allow_hosted_postgres(monkeypatch):
    monkeypatch.setenv("KPULLA6_SAVED_PAIR_PG_TOKEN", "not-proof")
    with override_settings(
        SAVED_DASHBOARD_PAIR_ENABLED=True,
        DATABASES={
            "default": {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": "kpulla6_168_refresh",
                "USER": "kpulla6_168",
                "HOST": "db.example.supabase.co",
                "PORT": "5432",
            }
        },
    ):
        with patch(
            "portfolios.saved_dashboard_pair.connection.settings_dict",
            {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": "kpulla6_168_refresh",
                "USER": "kpulla6_168",
                "HOST": "db.example.supabase.co",
                "PORT": "5432",
            },
        ):
            assert disposable_postgres_runtime() is False


def _legacy_buy(user, portfolio, *, symbol="AAPL", qty="5", day=date(2026, 2, 2)):
    return create_transaction(
        user,
        validated_data={
            "portfolio_id": portfolio.id,
            "asset_symbol": symbol,
            "date": day,
            "type": TransactionType.BUY,
            "quantity": Decimal(qty),
            "price_per_share": Decimal("100"),
            "currency": "EUR",
            "fees": Decimal("0"),
        },
    )


@pytest.mark.django_db
def test_untracked_edit_before_later_covered_commit_is_not_blessed(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
    Transaction.objects.filter(portfolio=portfolio).update(quantity=Decimal("11"))
    response = api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="5", date="2026-02-02"),
        format="json",
    )
    assert response.status_code == 201
    revision = DashboardSourceRevision.objects.get(user=test_user)
    assert revision.covered_generation == 0
    work = DashboardRefreshWork.objects.get(pair_set__user=test_user)
    assert work.status == DashboardRefreshWork.STATUS_IDLE
    assert api_client.get(PAIR_URL, _pair_query()).json() == {"status": "unavailable"}
    assert process_one_refresh() is None


@pytest.mark.django_db
def test_untracked_edit_after_enqueue_falls_back(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="5", date="2026-02-02"),
        format="json",
    )
    updating = api_client.get(PAIR_URL, _pair_query()).json()
    assert updating["freshness"] == "updating"
    Transaction.objects.filter(portfolio=portfolio, quantity=Decimal("10")).update(
        quantity=Decimal("12")
    )
    assert api_client.get(PAIR_URL, _pair_query()).json() == {"status": "unavailable"}
    with pytest.raises(SavedDashboardPairError, match="covered"):
        process_one_refresh()
    latest = DashboardValuationPairPublication.objects.order_by("-version").first()
    assert latest.version == published["version"]


@pytest.mark.django_db
def test_untracked_edit_during_worker_build_does_not_publish(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, published = _seed_published(test_user)
    api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="5", date="2026-02-02"),
        format="json",
    )
    from portfolios.saved_dashboard_refresh import build_summary_payload as real_build

    def _mutate_then_build(**kwargs):
        Transaction.objects.filter(portfolio=portfolio, quantity=Decimal("10")).update(
            quantity=Decimal("13")
        )
        return real_build(**kwargs)

    with patch(
        "portfolios.saved_dashboard_refresh.build_summary_payload",
        side_effect=_mutate_then_build,
    ):
        with pytest.raises(SavedDashboardPairError, match="covered"):
            process_one_refresh()
    latest = DashboardValuationPairPublication.objects.order_by("-version").first()
    assert latest.version == published["version"]
    assert api_client.get(PAIR_URL, _pair_query()).json() == {"status": "unavailable"}


@pytest.mark.django_db
def test_covered_insert_of_new_symbol_still_publishes(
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
    _price("MSFT", "2026-02-02", "200")
    _price("MSFT", "2026-03-20", "210")
    first = publish_saved_dashboard_pair(test_user)
    response = api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, asset_symbol="MSFT", quantity="2", date="2026-02-02"),
        format="json",
    )
    assert response.status_code == 201
    pair = api_client.get(PAIR_URL, _pair_query()).json()
    assert pair["freshness"] == "updating"
    result = process_one_refresh()
    assert result["published"] is True
    refreshed = api_client.get(PAIR_URL, _pair_query()).json()
    summary = api_client.get(
        "/api/v1/portfolio/summary?include_timeseries=false&portfolio_scope=all&display_currency=EUR"
    ).json()
    assert refreshed["version"] == first["version"] + 1
    assert refreshed["summary"] == summary


@pytest.mark.django_db
def test_fixed_deposit_rate_change_falls_back(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
    bank = BankAccount.objects.create(
        user=test_user,
        portfolio=portfolio,
        name="FD Bank",
        institution_name="HDFC",
        account_number="FD-168",
        currency="EUR",
    )
    fd = FixedDeposit.objects.create(
        user=test_user,
        portfolio=portfolio,
        bank_account=bank,
        institution_name="HDFC",
        deposit_account_number="FD-168",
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
    fd.interest_rate_percent = Decimal("7")
    fd.save(update_fields=["interest_rate_percent", "updated_at"])
    assert api_client.get(PAIR_URL, _pair_query()).json() == {"status": "unavailable"}


@pytest.mark.django_db
def test_obsolete_selection_does_not_publish_new_scope(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, first = _seed_published(test_user)
    api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="5", date="2026-02-02"),
        format="json",
    )
    update_settings(
        test_user,
        dashboard_default_scope="portfolio",
        dashboard_default_portfolio_id=portfolio.id,
    )
    result = process_one_refresh()
    assert result is None or result.get("published") is False
    pair_set = DashboardValuationPairSet.objects.get(user=test_user)
    assert pair_set.current_version == first["version"]
    assert pair_set.scope_kind == DashboardValuationPairSet.SCOPE_ALL
    assert api_client.get(PAIR_URL, _pair_query()).json() == {"status": "unavailable"}


@pytest.mark.django_db
def test_inactive_owner_refresh_is_rejected(
    seeded, test_user, pair_enabled, pinned_today
):
    portfolio, first = _seed_published(test_user)
    _legacy_buy(test_user, portfolio)
    test_user.is_active = False
    test_user.save(update_fields=["is_active"])
    result = process_one_refresh()
    assert result is None or result.get("published") is False
    pair_set = DashboardValuationPairSet.objects.get(user=test_user)
    assert pair_set.current_version == first["version"]


@pytest.mark.django_db
def test_obsolete_generation_failure_does_not_retry_newer_work(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
    api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="2", date="2026-02-02"),
        format="json",
    )
    claimed = claim_refresh_work()
    api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="3", date="2026-02-03"),
        format="json",
    )
    with patch(
        "portfolios.saved_dashboard_refresh.build_summary_payload",
        side_effect=RuntimeError("build failed"),
    ):
        with pytest.raises(RuntimeError):
            process_claimed_work(claimed)
    work = DashboardRefreshWork.objects.get()
    assert work.generation == 2
    assert work.retry_count == 0
    assert work.status == DashboardRefreshWork.STATUS_PENDING


@pytest.mark.django_db
def test_expired_lease_cannot_finish(seeded, test_user, pair_enabled, pinned_today):
    from django.utils import timezone

    portfolio, first = _seed_published(test_user)
    _legacy_buy(test_user, portfolio)
    claimed = claim_refresh_work()
    DashboardRefreshWork.objects.filter(pk=claimed.pk).update(
        lease_expires_at=timezone.now() - timedelta(seconds=1)
    )
    result = process_claimed_work(claimed)
    assert result["published"] is False
    pair_set = DashboardValuationPairSet.objects.get(user=test_user)
    assert pair_set.current_version == first["version"]


@pytest.mark.django_db
def test_coalescence_resets_retry_budget_and_idle_clears_dirty_date(
    api_client, seeded, test_user, pair_enabled, pinned_today
):
    portfolio, _published = _seed_published(test_user)
    api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="2", date="2026-02-02"),
        format="json",
    )
    DashboardRefreshWork.objects.filter(pair_set__user=test_user).update(retry_count=3)
    api_client.post(
        "/api/v1/transactions",
        _buy_payload(portfolio, quantity="3", date="2026-02-03"),
        format="json",
    )
    work = DashboardRefreshWork.objects.get()
    assert work.generation == 2
    assert work.retry_count == 0
    result = process_one_refresh()
    assert result["published"] is True
    work.refresh_from_db()
    assert work.status == DashboardRefreshWork.STATUS_IDLE
    assert work.earliest_dirty_date is None


@pytest.mark.django_db
def test_claim_skips_unexpired_leases_before_bound(
    seeded, test_user, pair_enabled, pinned_today
):
    from django.contrib.auth import get_user_model
    from django.utils import timezone

    User = get_user_model()
    for index in range(8):
        other = User.objects.create_user(
            username=f"lease{index}",
            email=f"lease{index}@example.com",
            password="testpass123",
        )
        other_portfolio = _legacy_portfolio(other)
        ensure_app_settings(other)
        update_settings(other, display_currency="EUR", dashboard_default_scope="all")
        Transaction.objects.create(
            portfolio=other_portfolio,
            asset_symbol="AAPL",
            date=date(2026, 1, 15),
            type=TransactionType.BUY,
            quantity=Decimal("10"),
            price_per_share=Decimal("100"),
            currency="EUR",
            fees=Decimal("0"),
        )
        publish_saved_dashboard_pair(other)
        DashboardRefreshWork.objects.filter(pair_set__user=other).update(
            status=DashboardRefreshWork.STATUS_CLAIMED,
            lease_token=f"lease-{index}",
            lease_expires_at=timezone.now() + timedelta(seconds=30),
            generation=1,
        )
    portfolio, _published = _seed_published(test_user)
    _legacy_buy(test_user, portfolio)
    claimed = claim_refresh_work()
    assert claimed is not None
    assert claimed.pair_set.user_id == test_user.id


@pytest.mark.django_db
def test_bind_mount_and_libpq_redirect_are_refused(monkeypatch, tmp_path):
    harness = {
        "token": "tok",
        "container_id": "abc",
        "container_name": "kpulla6_168_pg_test",
        "host": "127.0.0.1",
        "port": 55478,
        "database": "kpulla6_168_refresh",
        "user": "kpulla6_168",
        "tmpfs": True,
        "persistent_mounts": False,
        "binds": [],
    }
    path = tmp_path / "harness.json"
    path.write_text(json.dumps(harness))
    monkeypatch.setenv("KPULLA6_SAVED_PAIR_PG_HARNESS_FILE", str(path))
    monkeypatch.setenv("KPULLA6_SAVED_PAIR_PG_TOKEN", "tok")
    inspect = {
        "Name": "/kpulla6_168_pg_test",
        "HostConfig": {
            "Tmpfs": {"/var/lib/postgresql/data": "rw"},
            "Binds": ["/var/lib/postgresql/data:/var/lib/postgresql/data"],
        },
        "Mounts": [
            {
                "Destination": "/var/lib/postgresql/data",
                "Type": "bind",
                "Source": "/var/lib/postgresql/data",
            }
        ],
        "NetworkSettings": {
            "Ports": {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "55478"}]}
        },
    }
    cfg = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "kpulla6_168_refresh",
        "USER": "kpulla6_168",
        "HOST": "127.0.0.1",
        "PORT": "55478",
    }
    class _Cursor:
        def execute(self, *args, **kwargs):
            return None

        def fetchone(self):
            return ("kpulla6_168_refresh", "kpulla6_168", "172.17.0.2")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    with override_settings(SAVED_DASHBOARD_PAIR_ENABLED=True, DATABASES={"default": cfg}):
        with patch("portfolios.saved_dashboard_pair.connection.settings_dict", cfg):
            with patch(
                "portfolios.saved_dashboard_pair.connection.cursor", return_value=_Cursor()
            ):
                with patch(
                    "portfolios.saved_dashboard_pair._docker_inspect", return_value=inspect
                ):
                    assert disposable_postgres_runtime() is False
                inspect["HostConfig"]["Binds"] = []
                inspect["Mounts"] = [
                    {"Destination": "/var/lib/postgresql/data", "Type": "tmpfs"}
                ]
                monkeypatch.setenv("PGHOSTADDR", "10.0.0.8")
                with patch(
                    "portfolios.saved_dashboard_pair._docker_inspect", return_value=inspect
                ):
                    assert disposable_postgres_runtime() is False
                monkeypatch.delenv("PGHOSTADDR")
                harness["port"] = "55478"
                path.write_text(json.dumps(harness))
                with patch(
                    "portfolios.saved_dashboard_pair._docker_inspect", return_value=inspect
                ):
                    assert disposable_postgres_runtime() is False
