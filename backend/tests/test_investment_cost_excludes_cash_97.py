"""#97 — remaining investment cost and unrealized P/L exclude cash principal."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from debt.bank_ledger_services import create_manual_cash_movement
from debt.services import create_fixed_deposit, update_bank_account
from fx.models import FXRate
from fx.services import upsert_fx_rate
from market_data.models import AssetType, HistoricalPrice
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from tests.conftest import cached_mf_nav
from tests.debt_test_helpers import create_test_bank_account, fund_bank_account

AS_OF = date(2026, 6, 15)


def _summary(api_client, **params):
    query = {"include_timeseries": "false", "display_currency": "EUR", **params}
    response = api_client.get("/api/v1/portfolio/summary", query)
    assert response.status_code == 200
    return response.json()


def _cash_bucket(data):
    buckets = {row["label"]: row["value"] for row in data["allocation_buckets"]["buckets"]}
    return buckets.get("Cash / Bank Cash", 0.0), data["allocation_buckets"]["cash_allocation"]


def _buy(api_client, **kwargs):
    payload = {
        "asset_symbol": "AAPL",
        "date": "2026-06-01",
        "type": "BUY",
        "quantity": "10",
        "price_per_share": "100",
        "currency": "EUR",
        "fees": "0",
    }
    payload.update(kwargs)
    response = api_client.post("/api/v1/transactions", payload, format="json")
    assert response.status_code == 201, response.content
    return response


def _sell(api_client, **kwargs):
    payload = {
        "asset_symbol": "AAPL",
        "date": "2026-06-10",
        "type": "SELL",
        "quantity": "4",
        "price_per_share": "150",
        "currency": "EUR",
        "fees": "0",
    }
    payload.update(kwargs)
    response = api_client.post("/api/v1/transactions", payload, format="json")
    assert response.status_code == 201, response.content
    return response


def _price(symbol, close, *, day=AS_OF, currency="EUR"):
    HistoricalPrice.objects.update_or_create(
        asset_symbol=symbol,
        date=day,
        defaults={
            "close_price": Decimal(close),
            "currency": currency,
            "source": "test",
            "asset_type": AssetType.STOCK,
        },
    )


def _broker_cash(portfolio, amount, *, entry_type=CashEntryType.CASH_DEPOSIT, day=AS_OF):
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=day,
        currency="EUR",
        entry_type=entry_type,
        amount=Decimal(amount),
    )


def _fund_bank(user, bank, amount, *, portfolio):
    create_manual_cash_movement(
        user,
        bank_account_id=bank.id,
        movement_type="MANUAL_DEPOSIT",
        amount=Decimal(str(amount)),
        movement_date=date(2026, 6, 1),
        portfolio_id=portfolio.id,
    )
    bank.refresh_from_db()
    return bank


def _included_eur_bank(user, portfolio, amount):
    bank = create_test_bank_account(
        user,
        portfolio=portfolio,
        currency="EUR",
        account_number=f"eur-{portfolio.id}-{amount}",
        name=f"Savings {portfolio.id}",
    )
    _fund_bank(user, bank, amount, portfolio=portfolio)
    return update_bank_account(user, bank.id, include_in_portfolio_value=True)


@pytest.fixture
def as_of(monkeypatch):
    monkeypatch.setattr("portfolios.dates.current_date", lambda: AS_OF)
    return AS_OF


@pytest.mark.django_db
def test_broker_cash_only_is_value_not_investment_cost(api_client, legacy_seeded, test_user, as_of):
    portfolio = ensure_default_portfolio(test_user)
    _broker_cash(portfolio, "1200")
    data = _summary(api_client, portfolio_id=portfolio.id)
    cash_value, cash_allocation = _cash_bucket(data)
    contributions = api_client.get(
        f"/api/v1/portfolio/net-contributions?portfolio_id={portfolio.id}&display_currency=EUR"
    )
    assert contributions.status_code == 200
    assert data["current_value"] == 1200.0
    assert data["total_invested"] == 0.0
    assert data["unrealized_pl"] == 0.0
    assert data["realized_pl"] == 0.0
    assert data["total_pl"] == 0.0
    assert cash_value == 1200.0
    assert cash_allocation["percentage"] == pytest.approx(100.0)
    assert contributions.json()["net_contributions"] == 1200.0
    assert data["fx_status"] == "ok"


@pytest.mark.django_db
def test_cash_aware_broker_cash_only_stays_profit_neutral(
    api_client, cash_aware_portfolio, as_of
):
    _broker_cash(cash_aware_portfolio, "800")
    data = _summary(api_client, portfolio_id=cash_aware_portfolio.id)
    assert data["current_value"] == 800.0
    assert data["total_invested"] == 0.0
    assert data["unrealized_pl"] == 0.0
    assert data["total_pl"] == 0.0


@pytest.mark.django_db
def test_included_bank_cash_is_excluded_from_invested_and_unrealized(
    api_client, legacy_seeded, test_user, as_of
):
    portfolio = ensure_default_portfolio(test_user)
    bank = _included_eur_bank(test_user, portfolio, "750")
    data = _summary(api_client, portfolio_id=portfolio.id)
    holdings = api_client.get(
        "/api/v1/portfolio/holdings",
        {"portfolio_id": portfolio.id, "display_currency": "EUR"},
    ).json()["holdings"]
    bank_rows = [row for row in holdings if row.get("asset_type") == "BANK_CASH"]
    assert data["current_value"] == 750.0
    assert data["total_invested"] == 0.0
    assert data["unrealized_pl"] == 0.0
    assert len(bank_rows) == 1
    assert bank_rows[0]["current_value"] == 750.0
    assert bank_rows[0]["invested_amount"] == 0.0
    assert bank_rows[0]["unrealized_pl"] == 0.0
    assert bank_rows[0]["bank_account_id"] == bank.id


@pytest.mark.django_db
def test_excluded_bank_cash_stays_out_of_value_cost_and_allocation(
    api_client, legacy_seeded, test_user, as_of
):
    portfolio = ensure_default_portfolio(test_user)
    bank = create_test_bank_account(test_user, portfolio=portfolio, currency="EUR")
    fund_bank_account(test_user, bank, "500", movement_date=date(2026, 6, 1))
    data = _summary(api_client, portfolio_id=portfolio.id)
    cash_value, _allocation = _cash_bucket(data)
    assert data["current_value"] == 0.0
    assert data["total_invested"] == 0.0
    assert data["unrealized_pl"] == 0.0
    assert cash_value == 0.0


@pytest.mark.django_db
def test_mixed_holding_keeps_cash_out_of_cost_and_profit(
    api_client, legacy_seeded, test_user, as_of
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(api_client, portfolio_id=portfolio.id, fees="25")
    _price("AAPL", "110")
    _broker_cash(portfolio, "400")
    _included_eur_bank(test_user, portfolio, "250")
    data = _summary(api_client, portfolio_id=portfolio.id, include_timeseries="true")
    cash_value, cash_allocation = _cash_bucket(data)
    latest = data["timeseries"][-1]
    assert data["total_invested"] == 1000.0
    assert data["unrealized_pl"] == 100.0
    assert data["current_value"] == 1750.0
    assert cash_value == 650.0
    assert cash_allocation["cash_value"] == 650.0
    assert cash_allocation["status"] == "ok"
    assert latest["invested_amount"] == 1000.0
    assert latest["portfolio_value"] == pytest.approx(1750.0)


@pytest.mark.django_db
def test_moving_principal_between_broker_and_bank_does_not_change_profit(
    api_client, legacy_seeded, test_user, as_of
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(api_client, portfolio_id=portfolio.id)
    _price("AAPL", "110")
    _broker_cash(portfolio, "500")
    before = _summary(api_client, portfolio_id=portfolio.id)
    before_cash, before_allocation = _cash_bucket(before)

    _broker_cash(portfolio, "-500", entry_type=CashEntryType.CASH_WITHDRAWAL)
    _included_eur_bank(test_user, portfolio, "500")
    after = _summary(api_client, portfolio_id=portfolio.id)
    after_cash, after_allocation = _cash_bucket(after)

    assert after["current_value"] == before["current_value"] == 1600.0
    assert after["total_invested"] == before["total_invested"] == 1000.0
    assert after["unrealized_pl"] == before["unrealized_pl"] == 100.0
    assert after["realized_pl"] == before["realized_pl"] == 0.0
    assert after_cash == before_cash == 500.0
    assert after_allocation["percentage"] == pytest.approx(before_allocation["percentage"])
    assert after_allocation["cash_value"] == before_allocation["cash_value"]


@pytest.mark.django_db
def test_fd_principal_stays_invested_while_remaining_bank_cash_does_not(
    api_client, legacy_seeded, test_user, as_of
):
    portfolio = ensure_default_portfolio(test_user)
    bank = create_test_bank_account(
        test_user, portfolio=portfolio, currency="EUR", account_number="fd-eur"
    )
    create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type="MANUAL_DEPOSIT",
        amount=Decimal("2000"),
        movement_date=date(2026, 1, 1),
        portfolio_id=portfolio.id,
    )
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    before = _summary(api_client, portfolio_id=portfolio.id)
    assert before["current_value"] == 2000.0
    assert before["total_invested"] == 0.0
    assert before["unrealized_pl"] == 0.0

    create_fixed_deposit(
        test_user,
        portfolio_id=portfolio.id,
        bank_account_id=bank.id,
        institution_name="HDFC",
        deposit_account_number="FD-97",
        principal_amount=Decimal("800"),
        currency="EUR",
        interest_rate_percent=Decimal("3"),
        interest_payout_frequency="QUARTERLY",
        investment_date=date(2026, 2, 1),
        maturity_date=date(2027, 2, 1),
    )
    after = _summary(api_client, portfolio_id=portfolio.id)
    buckets = {row["label"]: row["value"] for row in after["allocation_buckets"]["buckets"]}
    assert after["current_value"] == pytest.approx(2000.0)
    assert after["total_invested"] == pytest.approx(800.0)
    assert after["unrealized_pl"] == pytest.approx(0.0)
    assert buckets["Debt"] == pytest.approx(800.0)
    assert buckets["Cash / Bank Cash"] == pytest.approx(1200.0)
    assert sum(buckets.values()) == pytest.approx(before["current_value"])


@pytest.mark.django_db
def test_fees_and_sold_lots_leave_remaining_fifo_cost(api_client, legacy_seeded, test_user, as_of):
    portfolio = ensure_default_portfolio(test_user)
    _buy(api_client, portfolio_id=portfolio.id, fees="15")
    _price("AAPL", "110")
    opened = _summary(api_client, portfolio_id=portfolio.id)
    assert opened["total_invested"] == 1000.0
    assert opened["unrealized_pl"] == 100.0

    _sell(api_client, portfolio_id=portfolio.id, quantity="4", fees="8")
    partial = _summary(api_client, portfolio_id=portfolio.id)
    assert partial["total_invested"] == 600.0
    assert partial["unrealized_pl"] == 60.0
    assert partial["realized_breakdown"]["lines"][0]["key"] == "sale_gains"
    assert partial["realized_breakdown"]["lines"][0]["net"] == 200.0
    assert partial["realized_pl"] == 177.0
    assert partial["current_value"] == 660.0

    _sell(
        api_client,
        portfolio_id=portfolio.id,
        date="2026-06-12",
        quantity="6",
        price_per_share="120",
        fees="5",
    )
    closed = _summary(api_client, portfolio_id=portfolio.id)
    assert closed["total_invested"] == 0.0
    assert closed["unrealized_pl"] == 0.0
    assert closed["current_value"] == 0.0
    assert closed["realized_breakdown"]["lines"][0]["net"] == 320.0
    assert closed["realized_pl"] == 292.0


@pytest.mark.django_db
def test_mf_purchase_cost_uses_nav_not_paid_value(api_client, legacy_seeded, as_of):
    payload = {
        "asset_type": "MUTUAL_FUND",
        "scheme_code": "120503",
        "scheme_name": "Test Direct Growth Fund",
        "folio_number": "FOLIO-97",
        "type": "BUY",
        "investment_date": "2026-06-01",
        "nav_date": "2026-06-01",
        "nav": "42.500000",
        "units_allotted": "100.00000000",
        "paid_value": "4300.00",
        "market_value": "4250.00",
        "fund_house": "Test AMC",
    }
    cached_mf_nav(payload["scheme_code"], payload["nav_date"], payload["nav"])
    cached_mf_nav(payload["scheme_code"], AS_OF.isoformat(), "50.000000")
    assert api_client.post("/api/v1/transactions", payload, format="json").status_code == 201
    upsert_fx_rate(
        from_currency="INR", to_currency="EUR", row_date=date(2026, 6, 1), rate=Decimal("0.01")
    )
    upsert_fx_rate(from_currency="INR", to_currency="EUR", row_date=AS_OF, rate=Decimal("0.01"))
    data = _summary(api_client)
    assert data["total_invested"] == pytest.approx(42.5)
    assert data["current_value"] == pytest.approx(50.0)
    assert data["unrealized_pl"] == pytest.approx(7.5)
    assert data["fx_status"] in {"ok", "filled"}


@pytest.mark.django_db
def test_missing_bank_fx_does_not_invent_cost_or_profit(
    api_client, legacy_seeded, test_user, as_of
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(api_client, portfolio_id=portfolio.id)
    _price("AAPL", "110")
    bank = create_test_bank_account(
        test_user,
        portfolio=portfolio,
        currency="USD",
        account_number="usd-97",
        name="USD savings",
    )
    _fund_bank(test_user, bank, "1000", portfolio=portfolio)
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    missing = _summary(api_client, portfolio_id=portfolio.id)
    assert missing["total_invested"] == 1000.0
    assert missing["unrealized_pl"] == 100.0
    assert missing["current_value"] == 1100.0
    assert missing["fx_status"] == "fx_unavailable"

    FXRate.objects.update_or_create(
        from_currency="USD",
        to_currency="EUR",
        date=AS_OF,
        defaults={"rate": Decimal("0.9")},
    )
    converted = _summary(api_client, portfolio_id=portfolio.id)
    assert converted["total_invested"] == 1000.0
    assert converted["unrealized_pl"] == 100.0
    assert converted["current_value"] == pytest.approx(2000.0)
    assert converted["fx_status"] == "ok"


@pytest.mark.django_db
def test_all_scope_aggregates_investment_cost_without_cash_principal(
    api_client, legacy_seeded, test_user, as_of
):
    first = ensure_default_portfolio(test_user)
    second = Portfolio.objects.create(
        user=test_user, name="Second", base_currency="EUR", is_active=True, cash_aware_enabled=False
    )
    _buy(api_client, portfolio_id=first.id, asset_symbol="AAA")
    _buy(api_client, portfolio_id=second.id, asset_symbol="BBB", quantity="2", price_per_share="50")
    _price("AAA", "110")
    _price("BBB", "80")
    _broker_cash(first, "300")
    _included_eur_bank(test_user, first, "200")

    single_first = _summary(api_client, portfolio_id=first.id)
    single_second = _summary(api_client, portfolio_id=second.id)
    combined = _summary(api_client, portfolio_scope="all")
    cash_value, _allocation = _cash_bucket(combined)

    assert single_first["total_invested"] == 1000.0
    assert single_first["unrealized_pl"] == 100.0
    assert single_first["current_value"] == 1600.0
    assert single_second["total_invested"] == 100.0
    assert single_second["unrealized_pl"] == 60.0
    assert combined["total_invested"] == pytest.approx(
        single_first["total_invested"] + single_second["total_invested"]
    )
    assert combined["unrealized_pl"] == pytest.approx(
        single_first["unrealized_pl"] + single_second["unrealized_pl"]
    )
    assert combined["current_value"] == pytest.approx(
        single_first["current_value"] + single_second["current_value"]
    )
    assert cash_value == pytest.approx(500.0)
    assert combined["total_pl"] == pytest.approx(combined["realized_pl"] + combined["unrealized_pl"])
