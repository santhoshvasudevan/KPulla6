"""Ticket #86 — broker and savings accounts stay separate inside one portfolio."""

from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from debt.bank_ledger_services import create_manual_cash_movement
from fx.models import FXRate
from debt.models import CashMovement
from debt.services import create_bank_account, update_bank_account
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from tests.debt_test_helpers import fund_bank_account
from transactions.models import Transaction


def _deposit(portfolio, *, amount, currency="EUR", day="2026-06-01"):
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date.fromisoformat(day),
        currency=currency,
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal(amount),
    )


def _bank(user, portfolio_id, **overrides):
    payload = dict(
        name="Savings",
        institution_name="Example Bank",
        account_number="SAV-86",
        currency="EUR",
        portfolio_id=portfolio_id,
    )
    payload.update(overrides)
    return create_bank_account(user, **payload)


def _stock_buy(**overrides):
    payload = {
        "asset_symbol": "AAPL",
        "date": "2026-06-15",
        "type": "BUY",
        "quantity": "10",
        "price_per_share": "100",
        "currency": "EUR",
        "fees": "5",
    }
    payload.update(overrides)
    return payload


def _kind(rows, kind):
    return [row for row in rows if row["account_kind"] == kind]


@pytest.mark.django_db
def test_cash_and_summary_list_distinct_native_account_balances(
    api_client, seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    _deposit(portfolio, amount="1000", currency="EUR")
    savings = _bank(
        test_user,
        portfolio.id,
        name="Tagesgeld",
        currency="INR",
        account_number="TG-1",
    )
    fund_bank_account(test_user, savings, "25000")

    overview = api_client.get(
        "/api/v1/cash/overview", {"portfolio_id": portfolio.id}
    )
    assert overview.status_code == 200
    accounts = overview.json()["accounts"]
    broker = _kind(accounts, "BROKER")
    bank = _kind(accounts, "BANK")
    assert len(broker) == 1
    assert broker[0]["account_name"] == "Broker Cash"
    assert broker[0]["portfolio_name"] == portfolio.name
    assert broker[0]["included_in_portfolio"] is True
    assert broker[0]["native_currency"] == "EUR"
    assert broker[0]["native_balance"] == 1000.0
    assert len(bank) == 1
    assert bank[0]["account_name"] == "Tagesgeld"
    assert bank[0]["bank_account_id"] == savings.id
    assert bank[0]["included_in_portfolio"] is True
    assert bank[0]["native_currency"] == "INR"
    assert bank[0]["native_balance"] == 25000.0
    assert bank[0]["counts_in_combined_value"] is False

    summary = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": portfolio.id,
            "display_currency": "EUR",
            "include_timeseries": "false",
        },
    )
    assert summary.status_code == 200
    body = summary.json()
    assert body["cash_accounts"] == accounts
    assert body["current_value"] == pytest.approx(1000.0)


@pytest.mark.django_db
def test_combined_value_counts_opted_in_savings_once(api_client, seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    other = Portfolio.objects.create(
        user=test_user, name="Empty book", base_currency="EUR", is_active=True
    )
    _deposit(portfolio, amount="100", currency="EUR")
    savings = _bank(test_user, portfolio.id, name="Savings", currency="EUR")
    create_manual_cash_movement(
        test_user,
        bank_account_id=savings.id,
        movement_type="MANUAL_DEPOSIT",
        amount=Decimal("40"),
        movement_date=date(2024, 1, 1),
        portfolio_id=portfolio.id,
    )
    update_bank_account(test_user, savings.id, include_in_portfolio_value=True)

    single = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": portfolio.id,
            "display_currency": "EUR",
            "include_timeseries": "false",
        },
    ).json()
    counted = [row for row in single["cash_accounts"] if row["counts_in_combined_value"]]
    assert sum(row["native_balance"] for row in counted) == pytest.approx(140.0)
    assert single["current_value"] == pytest.approx(140.0)
    assert len(_kind(single["cash_accounts"], "BANK")) == 1
    assert all(row["portfolio_id"] != other.id for row in single["cash_accounts"])

    whole = api_client.get(
        "/api/v1/portfolio/summary",
        {"portfolio_scope": "all", "display_currency": "EUR", "include_timeseries": "false"},
    ).json()
    bank_rows = [
        row
        for row in whole["cash_accounts"]
        if row["bank_account_id"] == savings.id
    ]
    assert len(bank_rows) == 1
    assert whole["current_value"] == pytest.approx(140.0)


@pytest.mark.django_db
def test_scope_excludes_other_portfolio_unlinked_and_foreign_accounts(
    api_client, seeded, test_user, other_user
):
    portfolio = ensure_default_portfolio(test_user)
    other_portfolio = Portfolio.objects.create(
        user=test_user, name="Other book", base_currency="EUR", is_active=True
    )
    _deposit(portfolio, amount="10")
    mine = _bank(test_user, portfolio.id, name="Included savings", account_number="IN")
    other_book = _bank(
        test_user,
        other_portfolio.id,
        name="Other savings",
        account_number="OUT",
    )
    unlinked = _bank(
        test_user,
        None,
        name="Unlinked savings",
        account_number="FREE",
    )
    fund_bank_account(test_user, mine, "5")
    fund_bank_account(test_user, other_book, "6")
    fund_bank_account(test_user, unlinked, "7")

    foreign_portfolio = Portfolio.objects.create(
        user=other_user, name="Foreign book", base_currency="EUR", is_active=True
    )
    foreign = _bank(
        other_user,
        foreign_portfolio.id,
        name="Foreign savings",
        account_number="FOR",
    )
    fund_bank_account(other_user, foreign, "8")

    scoped = api_client.get(
        "/api/v1/cash/overview", {"portfolio_id": portfolio.id}
    ).json()["accounts"]
    names = {row["account_name"] for row in scoped}
    assert "Included savings" in names
    assert "Other savings" not in names
    assert "Unlinked savings" not in names
    assert "Foreign savings" not in names

    visible = api_client.get(
        "/api/v1/cash/overview",
        {"portfolio_id": portfolio.id, "include_unassigned": "true"},
    ).json()["accounts"]
    unlinked_row = next(row for row in visible if row["account_name"] == "Unlinked savings")
    assert unlinked_row["included_in_portfolio"] is False
    assert unlinked_row["native_balance"] == 7.0

    summary_names = {
        row["account_name"]
        for row in api_client.get(
            "/api/v1/portfolio/summary",
            {
                "portfolio_id": portfolio.id,
                "display_currency": "EUR",
                "include_timeseries": "false",
            },
        ).json()["cash_accounts"]
    }
    assert "Unlinked savings" not in summary_names
    assert "Foreign savings" not in summary_names


@pytest.mark.django_db
def test_link_and_unlink_change_inclusion_without_ledger_movement(
    api_client, seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    savings = _bank(test_user, None, name="Savings", account_number="LINK")
    fund_bank_account(test_user, savings, "80")
    movements = CashMovement.objects.count()
    ledger = CashLedgerEntry.objects.count()

    linked = api_client.put(
        f"/api/v1/bank-accounts/{savings.id}",
        {"portfolio_id": portfolio.id},
        format="json",
    )
    assert linked.status_code == 200
    included = api_client.get(
        "/api/v1/cash/overview", {"portfolio_id": portfolio.id}
    ).json()["accounts"]
    bank = next(row for row in included if row["bank_account_id"] == savings.id)
    assert bank["included_in_portfolio"] is True
    assert bank["native_balance"] == 80.0
    broker = _kind(included, "BROKER")
    assert len(broker) == 1
    assert broker[0]["native_balance"] == 0.0
    assert broker[0]["counts_in_combined_value"] is False

    unlinked = api_client.put(
        f"/api/v1/bank-accounts/{savings.id}",
        {"portfolio_id": None},
        format="json",
    )
    assert unlinked.status_code == 200
    after = api_client.get(
        "/api/v1/cash/overview", {"portfolio_id": portfolio.id}
    ).json()["accounts"]
    assert all(row.get("bank_account_id") != savings.id for row in after)
    assert CashMovement.objects.count() == movements
    assert CashLedgerEntry.objects.count() == ledger
    savings.refresh_from_db()
    assert savings.current_balance == Decimal("80")


@pytest.mark.django_db
def test_savings_cash_does_not_fund_securities_buy(api_client, seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    portfolio.cash_aware_enabled = True
    portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
    _deposit(portfolio, amount="500")
    savings = _bank(test_user, portfolio.id, name="Savings", currency="EUR")
    create_manual_cash_movement(
        test_user,
        bank_account_id=savings.id,
        movement_type="MANUAL_DEPOSIT",
        amount=Decimal("50000"),
        movement_date=date(2024, 1, 1),
        portfolio_id=portfolio.id,
    )
    update_bank_account(test_user, savings.id, include_in_portfolio_value=True)

    rejected = api_client.post(
        "/api/v1/transactions",
        {**_stock_buy(), "portfolio_id": portfolio.id},
        format="json",
    )
    assert rejected.status_code == 400
    body = rejected.json()
    assert body["available"] == 500.0
    assert body["currency"] == "EUR"
    assert body["required"] == 1005.0
    assert Transaction.objects.filter(asset_symbol="AAPL").count() == 0
    savings.refresh_from_db()
    assert savings.current_balance == Decimal("50000")

    _deposit(portfolio, amount="1500")
    accepted = api_client.post(
        "/api/v1/transactions",
        {**_stock_buy(), "portfolio_id": portfolio.id},
        format="json",
    )
    assert accepted.status_code == 201
    settlement = CashLedgerEntry.objects.get(
        linked_transaction_id=accepted.json()["id"]
    )
    assert settlement.entry_type == CashEntryType.BUY_SETTLEMENT
    assert settlement.amount == Decimal("-1005")
    assert settlement.portfolio_id == portfolio.id
    savings.refresh_from_db()
    assert savings.current_balance == Decimal("50000")


@pytest.mark.django_db
def test_missing_display_fx_is_not_counted_in_combined_value(
    api_client, seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    _deposit(portfolio, amount="100", currency="EUR")
    _deposit(portfolio, amount="25", currency="USD")
    savings = _bank(
        test_user,
        portfolio.id,
        name="Dollar savings",
        currency="USD",
        account_number="USD-86",
    )
    create_manual_cash_movement(
        test_user,
        bank_account_id=savings.id,
        movement_type="MANUAL_DEPOSIT",
        amount=Decimal("40"),
        movement_date=date(2024, 1, 1),
        portfolio_id=portfolio.id,
    )
    update_bank_account(test_user, savings.id, include_in_portfolio_value=True)
    FXRate.objects.filter(from_currency="USD", to_currency="EUR").delete()

    summary = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": portfolio.id,
            "display_currency": "EUR",
            "include_timeseries": "false",
        },
    ).json()
    by_currency = {
        (row["account_kind"], row["native_currency"]): row
        for row in summary["cash_accounts"]
    }
    assert by_currency[("BROKER", "EUR")]["counts_in_combined_value"] is True
    assert by_currency[("BROKER", "USD")]["counts_in_combined_value"] is False
    assert by_currency[("BANK", "USD")]["counts_in_combined_value"] is False
    assert by_currency[("BANK", "USD")]["included_in_portfolio"] is True
    assert by_currency[("BANK", "USD")]["native_balance"] == 40.0
    assert summary["current_value"] == pytest.approx(100.0)

    overview = api_client.get(
        "/api/v1/cash/overview",
        {"portfolio_id": portfolio.id, "display_currency": "EUR"},
    ).json()
    overview_bank = next(
        row for row in overview["accounts"] if row["bank_account_id"] == savings.id
    )
    assert overview_bank["counts_in_combined_value"] is False
    usd_broker = next(
        row
        for row in overview["accounts"]
        if row["account_kind"] == "BROKER" and row["native_currency"] == "USD"
    )
    assert usd_broker["counts_in_combined_value"] is False


@pytest.mark.django_db
def test_all_portfolios_summary_lists_valued_unlinked_accounts_as_unassigned(
    api_client, seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    other = Portfolio.objects.create(
        user=test_user, name="Other book", base_currency="EUR", is_active=True
    )
    unlinked = _bank(
        test_user, None, name="Unlinked savings", currency="EUR", account_number="FREE-86"
    )
    fund_bank_account(test_user, unlinked, "15")
    update_bank_account(test_user, unlinked.id, include_in_portfolio_value=True)

    ambiguous = _bank(
        test_user, None, name="Ambiguous savings", currency="EUR", account_number="AMB-86"
    )
    create_manual_cash_movement(
        test_user,
        bank_account_id=ambiguous.id,
        movement_type="MANUAL_DEPOSIT",
        amount=Decimal("30"),
        movement_date=date(2024, 1, 1),
        portfolio_id=portfolio.id,
    )
    create_manual_cash_movement(
        test_user,
        bank_account_id=ambiguous.id,
        movement_type="MANUAL_DEPOSIT",
        amount=Decimal("20"),
        movement_date=date(2024, 1, 2),
        portfolio_id=other.id,
    )
    update_bank_account(test_user, ambiguous.id, include_in_portfolio_value=True)

    summary = api_client.get(
        "/api/v1/portfolio/summary",
        {"portfolio_scope": "all", "display_currency": "EUR", "include_timeseries": "false"},
    ).json()
    listed = {
        row["account_name"]: row
        for row in summary["cash_accounts"]
        if row["account_kind"] == "BANK"
    }
    assert set(listed) == {"Unlinked savings", "Ambiguous savings"}
    for row in listed.values():
        assert row["included_in_portfolio"] is False
        assert row["portfolio_id"] is None
        assert row["counts_in_combined_value"] is True
    assert listed["Unlinked savings"]["native_balance"] == 15.0
    assert listed["Ambiguous savings"]["native_balance"] == 50.0
    assert summary["current_value"] == pytest.approx(65.0)

    overview = api_client.get("/api/v1/cash/overview").json()
    assert all(row.get("account_kind") != "BANK" for row in overview["accounts"])
    assert overview["excluded_unassigned_bank_account_count"] == 1
    assert overview["excluded_ambiguous_bank_account_count"] == 1

    single = api_client.get(
        "/api/v1/portfolio/summary",
        {
            "portfolio_id": portfolio.id,
            "display_currency": "EUR",
            "include_timeseries": "false",
        },
    ).json()
    assert all(row.get("account_kind") != "BANK" for row in single["cash_accounts"])


@pytest.mark.django_db
def test_legacy_buy_ignores_savings_and_skips_settlement(api_client, seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    portfolio.cash_aware_enabled = False
    portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
    savings = _bank(test_user, portfolio.id, name="Savings", currency="EUR")
    fund_bank_account(test_user, savings, "50000")

    response = api_client.post(
        "/api/v1/transactions",
        {**_stock_buy(), "portfolio_id": portfolio.id},
        format="json",
    )
    assert response.status_code == 201
    assert not CashLedgerEntry.objects.filter(
        linked_transaction_id=response.json()["id"]
    ).exists()
    savings.refresh_from_db()
    assert savings.current_balance == Decimal("50000")
