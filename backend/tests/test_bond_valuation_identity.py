"""Bond valuation uses the bond cache, and a shared symbol does not relabel a stock."""

import io
import json
from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import Asset, AssetType, HistoricalPrice, PrimaryAssetClass
from portfolios.seed import ensure_default_portfolio
from transactions.models import Transaction, TransactionType

HEADER = (
    "date;status;reference;description;instrument type;action;isin;"
    "quantity;price;amount;fee;tax;currency\n"
)
PREVIEW = "/api/v1/transactions/broker-stock-import/preview"
APPLY = "/api/v1/transactions/broker-stock-import/apply"
ISIN = "DE000BOND001"


@pytest.fixture
def portfolio(cash_aware_portfolio):
    return cash_aware_portfolio


def _file(text):
    payload = io.BytesIO(text.encode("utf-8"))
    payload.name = "broker.csv"
    return payload


def _bond_line():
    return (
        "2026-04-01;executed;R-BOND;Example Bond;bond;buy;DE000BOND001;"
        "10;100,00;-1000,00;0,00;0,00;EUR\n"
    )


def _price(symbol, close, asset_type, *, on=date(2026, 4, 2)):
    HistoricalPrice.objects.create(
        asset_symbol=symbol,
        asset_type=asset_type,
        date=on,
        close_price=Decimal(close),
        currency="EUR",
        source="test",
    )


def _point_value(point, bucket):
    raw = point.get(bucket)
    if not isinstance(raw, dict):
        return None
    return raw.get("value")


def _buy(portfolio, symbol, quantity):
    return Transaction.objects.create(
        portfolio=portfolio,
        asset_symbol=symbol,
        date=date(2026, 3, 1),
        type=TransactionType.BUY,
        quantity=Decimal(quantity),
        price_per_share=Decimal("10"),
        currency="EUR",
        fees=Decimal("0"),
    )


def _bucket(payload, label):
    return next(row["value"] for row in payload["allocation_buckets"]["buckets"] if row["label"] == label)


@pytest.mark.django_db
def test_verified_bond_ignores_stock_cache_and_uses_bond_cache(api_client, portfolio):
    Asset.objects.create(
        asset_type=AssetType.BOND,
        symbol="BOND.DE",
        display_name="Example Bond",
        currency="EUR",
        primary_asset_class=PrimaryAssetClass.DEBT,
        is_active=True,
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("5000"),
    )
    _buy(portfolio, "SHARE.DE", "1")
    _price("BOND.DE", "999", AssetType.STOCK)
    _price("SHARE.DE", "20", AssetType.STOCK)
    preview = api_client.post(
        PREVIEW,
        {
            "file": _file(HEADER + _bond_line()),
            "portfolio_id": str(portfolio.id),
            "listing_selections": json.dumps([{"isin": ISIN, "asset_symbol": "BOND.DE"}]),
        },
        format="multipart",
    )
    assert preview.status_code == 200, preview.json()
    applied = api_client.post(
        APPLY,
        {
            "proposal_id": preview.json()["proposal_id"],
            "portfolio_id": portfolio.id,
            "revision": preview.json()["revision"],
        },
        format="json",
    )
    assert applied.status_code == 200, applied.json()

    holdings = api_client.get("/api/v1/portfolio/holdings", {"portfolio_id": portfolio.id}).json()
    bond = next(row for row in holdings["holdings"] if row["asset_symbol"] == "BOND.DE")
    share = next(row for row in holdings["holdings"] if row["asset_symbol"] == "SHARE.DE")
    assert bond["price_status"] == "estimated_purchase_price"
    assert bond["current_price"] == pytest.approx(100)
    assert bond["asset_type"] == "BOND"
    assert share["current_price"] == pytest.approx(20)
    assert share.get("asset_type") != "BOND"

    summary = api_client.get(
        f"/api/v1/portfolio/summary?include_timeseries=true&portfolio_id={portfolio.id}"
    ).json()
    assert summary["current_value"] == pytest.approx(5020)
    assert summary["timeseries"][-1]["portfolio_value"] == pytest.approx(5020)
    assert summary["timeseries"][-1]["estimated"] is True
    assert any('purchase prices' in warning for warning in summary['warnings'])

    allocation = api_client.get(
        f"/api/v1/portfolio/allocation-history?range=YTD&portfolio_id={portfolio.id}"
    ).json()
    assert all(
        _point_value(point, "equity") != pytest.approx(9990)
        and _point_value(point, "debt") != pytest.approx(9990)
        for point in allocation["points"]
    )

    _price("BOND.DE", "101", AssetType.BOND, on=date(2026, 4, 3))
    holdings = api_client.get("/api/v1/portfolio/holdings", {"portfolio_id": portfolio.id}).json()
    bond = next(row for row in holdings["holdings"] if row["asset_symbol"] == "BOND.DE")
    share = next(row for row in holdings["holdings"] if row["asset_symbol"] == "SHARE.DE")
    assert bond["current_price"] == pytest.approx(101)
    assert bond["current_value"] == pytest.approx(1010)
    assert share["current_price"] == pytest.approx(20)
    summary = api_client.get(
        f"/api/v1/portfolio/summary?include_timeseries=true&portfolio_id={portfolio.id}"
    ).json()
    assert summary["current_value"] == pytest.approx(5030)
    assert summary["timeseries"][-1]["portfolio_value"] == pytest.approx(5030)
    assert _bucket(summary, "Debt") == pytest.approx(1010)
    assert _bucket(summary, "Equity") == pytest.approx(20)
    allocation = api_client.get(
        f"/api/v1/portfolio/allocation-history?range=YTD&portfolio_id={portfolio.id}"
    ).json()
    valued = [point for point in allocation["points"] if point["status"] == "ok"]
    assert valued[-1]["debt"]["value"] == pytest.approx(1010)
    assert valued[-1]["equity"]["value"] == pytest.approx(20)


@pytest.mark.django_db
def test_stock_keeps_its_price_when_a_bond_listing_shares_the_symbol(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    api_client.post(
        "/api/v1/transactions",
        {
            "asset_symbol": "SHARE.DE",
            "date": "2026-03-01",
            "type": "BUY",
            "quantity": "2",
            "price_per_share": "10",
            "currency": "EUR",
            "fees": "0",
            "portfolio_id": portfolio.id,
        },
        format="json",
    )
    Asset.objects.create(
        asset_type=AssetType.BOND,
        symbol="SHARE.DE",
        display_name="Not This Stock",
        currency="EUR",
        primary_asset_class=PrimaryAssetClass.DEBT,
        is_active=True,
    )
    _price("SHARE.DE", "15", AssetType.STOCK)
    _price("SHARE.DE", "3", AssetType.BOND, on=date(2026, 4, 3))
    holdings = api_client.get("/api/v1/portfolio/holdings", {"portfolio_id": portfolio.id}).json()
    row = next(item for item in holdings["holdings"] if item["asset_symbol"] == "SHARE.DE")
    assert row["quantity"] == pytest.approx(2)
    assert row["current_price"] == pytest.approx(15)
    assert row.get("asset_type") != "BOND"
    summary = api_client.get(
        f"/api/v1/portfolio/summary?include_timeseries=false&portfolio_id={portfolio.id}"
    ).json()
    assert summary["current_value"] == pytest.approx(30)


@pytest.mark.django_db
def test_bond_import_rejects_a_symbol_already_used_by_another_security(api_client, portfolio):
    Asset.objects.create(
        asset_type=AssetType.BOND,
        symbol="BOND.DE",
        display_name="Example Bond",
        currency="EUR",
        primary_asset_class=PrimaryAssetClass.DEBT,
        is_active=True,
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("5000"),
    )
    _buy(portfolio, "BOND.DE", "2")
    _buy(portfolio, "WIDGET.DE", "4")
    _price("BOND.DE", "15", AssetType.STOCK)
    _price("BOND.DE", "3", AssetType.BOND, on=date(2026, 4, 3))
    _price("WIDGET.DE", "8", AssetType.STOCK)
    before = api_client.get("/api/v1/portfolio/holdings", {"portfolio_id": portfolio.id}).json()
    stock = next(row for row in before["holdings"] if row["asset_symbol"] == "BOND.DE")
    widget = next(row for row in before["holdings"] if row["asset_symbol"] == "WIDGET.DE")
    assert stock["current_price"] == pytest.approx(15)
    assert stock["quantity"] == pytest.approx(2)
    assert widget["current_price"] == pytest.approx(8)

    preview = api_client.post(
        PREVIEW,
        {
            "file": _file(HEADER + _bond_line()),
            "portfolio_id": str(portfolio.id),
            "listing_selections": json.dumps([{"isin": ISIN, "asset_symbol": "BOND.DE"}]),
        },
        format="multipart",
    )
    assert preview.status_code == 200, preview.json()
    body = preview.json()
    assert body["can_apply"] is False
    assert body["rows"][0]["blocks_apply"] is True
    assert "different security" in body["rows"][0]["reason"]
    applied = api_client.post(
        APPLY,
        {
            "proposal_id": body["proposal_id"],
            "portfolio_id": portfolio.id,
            "revision": body["revision"],
        },
        format="json",
    )
    assert applied.status_code == 409
    assert Transaction.objects.count() == 2
    after = api_client.get("/api/v1/portfolio/holdings", {"portfolio_id": portfolio.id}).json()
    stock = next(row for row in after["holdings"] if row["asset_symbol"] == "BOND.DE")
    widget = next(row for row in after["holdings"] if row["asset_symbol"] == "WIDGET.DE")
    assert stock["quantity"] == pytest.approx(2)
    assert stock["current_price"] == pytest.approx(15)
    assert stock.get("asset_type") != "BOND"
    assert widget["quantity"] == pytest.approx(4)
    assert widget["current_price"] == pytest.approx(8)
