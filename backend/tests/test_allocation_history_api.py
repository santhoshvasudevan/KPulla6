from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from fx.services import upsert_fx_rate
from market_data.models import AssetType, HistoricalPrice
from portfolios.seed import ensure_default_portfolio


@pytest.mark.django_db
def test_allocation_history_returns_points_and_warnings(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    api_client.post(
        "/api/v1/transactions",
        {
            "asset_symbol": "AAPL",
            "date": "2026-01-01",
            "type": "BUY",
            "quantity": "10",
            "price_per_share": "100",
            "currency": "EUR",
            "fees": "0",
        },
        format="json",
    )
    HistoricalPrice.objects.create(
        asset_symbol="AAPL",
        date=date(2026, 1, 1),
        close_price=Decimal("110"),
        currency="EUR",
        source="test",
        asset_type=AssetType.STOCK,
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("500"),
    )

    response = api_client.get("/api/v1/portfolio/allocation-history?range=1Y&display_currency=EUR")
    assert response.status_code == 200
    payload = response.json()
    assert payload["currency"] == "EUR"
    assert isinstance(payload["points"], list)
    assert payload["warnings"]


@pytest.mark.django_db
def test_allocation_history_short_range_daily(api_client, legacy_seeded):
    response = api_client.get("/api/v1/portfolio/allocation-history?range=7D&display_currency=EUR")
    assert response.status_code == 200
    payload = response.json()
    assert payload["range"] == "7D"
    if payload["points"]:
        assert payload["as_of"] == payload["points"][-1]["date"]
    else:
        assert payload["as_of"] is None


@pytest.mark.django_db
def test_allocation_history_respects_scope_and_currency(api_client, seeded, test_user):
    p1 = ensure_default_portfolio(test_user)
    p2_resp = api_client.post("/api/v1/portfolios", {"name": "Second", "base_currency": "INR"}, format="json")
    p2 = p2_resp.json()["id"]
    api_client.post(
        "/api/v1/transactions",
        {
            "asset_symbol": "AAPL",
            "date": "2026-01-01",
            "type": "BUY",
            "quantity": "1",
            "price_per_share": "100",
            "currency": "EUR",
            "fees": "0",
            "portfolio_id": p1.id,
        },
        format="json",
    )
    HistoricalPrice.objects.create(
        asset_symbol="AAPL",
        date=date(2026, 1, 1),
        close_price=Decimal("100"),
        currency="EUR",
        source="test",
        asset_type=AssetType.STOCK,
    )
    upsert_fx_rate(from_currency="EUR", to_currency="INR", row_date=date(2026, 1, 1), rate=Decimal("90"))
    response = api_client.get(f"/api/v1/portfolio/allocation-history?portfolio_id={p1.id}&display_currency=INR")
    assert response.status_code == 200
    assert response.json()["currency"] == "INR"
    response_all = api_client.get("/api/v1/portfolio/allocation-history?portfolio_scope=all&display_currency=INR")
    assert response_all.status_code == 200
