from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import AssetType, HistoricalPrice
from portfolios.seed import ensure_default_portfolio


FIXED_TODAY = date(2026, 6, 30)


@pytest.fixture
def freeze_today(monkeypatch):
    monkeypatch.setattr("portfolios.dates.current_date", lambda: FIXED_TODAY)


@pytest.mark.django_db
def test_allocation_history_keeps_past_equity_after_holdings_become_debt(
    api_client, legacy_seeded, test_user, freeze_today
):
    """Equity owned early must remain Equity historically after later Debt-only holdings."""
    from tests.debt_test_helpers import (
        create_legacy_fixed_deposit_with_opening,
        create_test_bank_account,
        fund_bank_account,
    )

    portfolio = ensure_default_portfolio(test_user)

    buy = api_client.post(
        "/api/v1/transactions",
        {
            "asset_symbol": "AAPL",
            "date": "2026-01-15",
            "type": "BUY",
            "quantity": "10",
            "price_per_share": "100",
            "currency": "EUR",
            "fees": "0",
            "portfolio_id": portfolio.id,
        },
        format="json",
    )
    assert buy.status_code == 201, buy.json()
    sell = api_client.post(
        "/api/v1/transactions",
        {
            "asset_symbol": "AAPL",
            "date": "2026-02-15",
            "type": "SELL",
            "quantity": "10",
            "price_per_share": "110",
            "currency": "EUR",
            "fees": "0",
            "portfolio_id": portfolio.id,
        },
        format="json",
    )
    assert sell.status_code == 201

    for d, px in [
        (date(2026, 1, 15), "100"),
        (date(2026, 1, 31), "105"),
        (date(2026, 2, 15), "110"),
        (date(2026, 2, 28), "110"),
    ]:
        HistoricalPrice.objects.update_or_create(
            asset_symbol="AAPL",
            date=d,
            defaults={
                "close_price": Decimal(px),
                "currency": "EUR",
                "source": "test",
                "asset_type": AssetType.STOCK,
            },
        )

    bank = create_test_bank_account(
        user=test_user,
        portfolio=portfolio,
        currency="EUR",
        account_number="hist-1",
    )
    fund_bank_account(test_user, bank, Decimal("10000"), movement_date=date(2026, 3, 1))
    create_legacy_fixed_deposit_with_opening(
        test_user,
        portfolio=portfolio,
        bank=bank,
        deposit_account_number="FD-HIST",
        principal_amount=Decimal("5000"),
        currency="EUR",
        investment_date=date(2026, 3, 15),
        maturity_date=date(2027, 3, 15),
    )

    response = api_client.get(
        f"/api/v1/portfolio/allocation-history?portfolio_id={portfolio.id}&range=ALL&display_currency=EUR"
    )
    assert response.status_code == 200
    points = {p["date"]: p for p in response.json()["points"]}

    jan = points["2026-01-31"]
    assert jan["status"] == "ok"
    # Under the broken current-weight approach this would become Debt-heavy.
    assert jan["equity"]["percentage"] == pytest.approx(100.0, abs=0.05)
    assert jan["debt"]["percentage"] == pytest.approx(0.0, abs=0.05)
    assert jan["equity"]["value"] == pytest.approx(1050.0, abs=0.05)

    jun = points["2026-06-30"]
    assert jun["status"] == "ok"
    assert jun["equity"]["percentage"] == pytest.approx(0.0, abs=0.05)
    assert jun["debt"]["percentage"] == pytest.approx(100.0, abs=0.05)
    assert jun["debt"]["value"] == pytest.approx(5000.0, abs=0.05)


@pytest.mark.django_db
def test_allocation_history_cash_only_and_missing_price_gap(
    api_client, legacy_seeded, test_user, freeze_today
):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 10),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("2500"),
    )
    buy = api_client.post(
        "/api/v1/transactions",
        {
            "asset_symbol": "MSFT",
            "date": "2026-05-01",
            "type": "BUY",
            "quantity": "5",
            "price_per_share": "200",
            "currency": "EUR",
            "fees": "0",
            "portfolio_id": portfolio.id,
        },
        format="json",
    )
    assert buy.status_code == 201
    # No cached price for the open MSFT holding → unavailable gap (not partial 100%).

    response = api_client.get(
        f"/api/v1/portfolio/allocation-history?portfolio_id={portfolio.id}&range=ALL&display_currency=EUR"
    )
    assert response.status_code == 200
    body = response.json()
    points = {p["date"]: p for p in body["points"]}
    assert body["as_of"] == body["points"][-1]["date"]
    assert body["as_of"] == "2026-06-30"
    assert points[body["as_of"]]["status"] == "unavailable"

    jan = points["2026-01-31"]
    assert jan["status"] == "ok"
    assert jan["cash"]["percentage"] == pytest.approx(100.0)
    assert jan["cash"]["value"] == pytest.approx(2500.0)

    jun = points["2026-06-30"]
    assert jun["status"] == "unavailable"
    assert jun["equity"] is None
    assert jun["cash"] is None
