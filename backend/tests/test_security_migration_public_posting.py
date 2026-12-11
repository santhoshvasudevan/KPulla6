"""Public writes cannot post an unpaired security migration (#91 correction)."""

import io
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from transactions.models import Transaction, TransactionType

STOCK_HEADER = "Action,Date,ASSET SYMBOL,Qty,Price/Share,FEES\n"
MF_HEADER = (
    "Action,Scheme Code,Scheme Name,Folio Number,Investment Date,NAV Date,"
    "NAV,Units Allotted,Paid Value,Market Value\n"
)
CODE = "security_migration_import_only"


def _buy(portfolio_id):
    return {
        "asset_symbol": "SAP.DE",
        "date": "2026-03-01",
        "type": "BUY",
        "quantity": "10",
        "price_per_share": "10",
        "fees": "0",
        "currency": "EUR",
        "portfolio_id": portfolio_id,
    }


def _migration(portfolio_id, txn_type, price="50"):
    return {
        "asset_symbol": "NEW.DE",
        "date": "2026-04-01",
        "type": txn_type,
        "quantity": "10",
        "price_per_share": price,
        "fees": "0",
        "currency": "EUR",
        "portfolio_id": portfolio_id,
    }


def _post_file(api_client, url, text, portfolio_id=None):
    if portfolio_id is not None:
        url = f"{url}?portfolio_id={portfolio_id}"
    return api_client.post(
        url,
        {"file": io.BytesIO(text.encode("utf-8"))},
        format="multipart",
    )


@pytest.mark.django_db
def test_public_create_and_update_reject_unpaired_security_migrations(
    api_client, cash_aware_portfolio, other_user
):
    portfolio = cash_aware_portfolio
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000"),
    )
    created = api_client.post("/api/v1/transactions", _buy(portfolio.id), format="json")
    assert created.status_code == 201, created.json()
    buy_id = created.json()["id"]
    cash_before = list(CashLedgerEntry.objects.order_by("id").values_list("id", "entry_type", "amount"))

    for txn_type in (
        "SECURITY_DELIVERY",
        "SECURITY_RECEIPT",
        " security_delivery ",
        "security_receipt",
    ):
        response = api_client.post(
            "/api/v1/transactions",
            _migration(portfolio.id, txn_type),
            format="json",
        )
        assert response.status_code == 400, response.json()
        assert response.json()["code"] == CODE
        assert "verified native broker security migration" in response.json()["detail"]

    disguised = api_client.post(
        "/api/v1/transactions",
        {
            "asset_type": "MUTUAL_FUND",
            "scheme_code": "120503",
            "scheme_name": "Example",
            "folio_number": "F1",
            "type": "SECURITY_RECEIPT",
            "investment_date": "2026-04-01",
            "nav_date": "2026-04-01",
            "nav": "10",
            "units_allotted": "10",
            "paid_value": "0",
            "portfolio_id": portfolio.id,
        },
        format="json",
    )
    assert disguised.status_code == 400
    assert disguised.json()["code"] == CODE

    listed = api_client.post(
        "/api/v1/transactions",
        _migration(portfolio.id, ["SECURITY_RECEIPT"]),
        format="json",
    )
    assert listed.status_code == 400

    edited = api_client.put(
        f"/api/v1/transactions/{buy_id}",
        _migration(portfolio.id, "SECURITY_DELIVERY", price="0"),
        format="json",
    )
    assert edited.status_code == 400
    assert edited.json()["code"] == CODE

    other = APIClient()
    other.force_authenticate(user=other_user)
    stolen = other.post(
        "/api/v1/transactions",
        _migration(portfolio.id, "SECURITY_RECEIPT"),
        format="json",
    )
    assert stolen.status_code == 400
    assert stolen.json()["code"] == CODE

    assert list(Transaction.objects.values_list("type", "quantity", "price_per_share")) == [
        (TransactionType.BUY, Decimal("10"), Decimal("10"))
    ]
    assert list(
        CashLedgerEntry.objects.order_by("id").values_list("id", "entry_type", "amount")
    ) == cash_before


@pytest.mark.django_db
def test_generic_csv_rejects_security_migration_types_and_keeps_ordinary_rows(
    api_client, legacy_seeded
):
    before = Transaction.objects.count()
    delivery = _post_file(
        api_client,
        "/api/v1/transactions/import-csv",
        STOCK_HEADER + "SECURITY_DELIVERY,04/01/26,SAP.DE,10,0,0\n",
    )
    assert delivery.status_code == 400, delivery.json()
    assert delivery.json()["code"] == CODE
    assert delivery.json()["errors"][0]["field"] == "Action"
    assert Transaction.objects.count() == before

    mixed = _post_file(
        api_client,
        "/api/v1/transactions/import-csv",
        STOCK_HEADER + "Buy,04/01/26,SAP.DE,2,10,0\nSECURITY_RECEIPT,04/02/26,NEW.DE,2,50,0\n",
    )
    assert mixed.status_code == 400
    assert mixed.json()["code"] == CODE
    assert Transaction.objects.count() == before

    preview = _post_file(
        api_client,
        "/api/v1/transactions/import-csv/preview-cash",
        STOCK_HEADER + "security_receipt,04/01/26,NEW.DE,2,50,0\n",
    )
    assert preview.status_code == 400
    assert preview.json()["code"] == CODE
    assert "proposed_deposits" not in preview.json()

    mutual_fund = _post_file(
        api_client,
        "/api/v1/transactions/import-csv",
        MF_HEADER + "SECURITY_RECEIPT,120503,Example,F1,04/01/26,04/01/26,10,2,0,20\n",
    )
    assert mutual_fund.status_code == 400
    assert mutual_fund.json()["code"] == CODE
    assert Transaction.objects.count() == before

    ordinary = _post_file(
        api_client,
        "/api/v1/transactions/import-csv",
        STOCK_HEADER + "Buy,04/01/26,SAP.DE,2,10,0\n",
    )
    assert ordinary.status_code == 200, ordinary.json()
    assert ordinary.json()["success"] is True
    assert ordinary.json()["imported_count"] == 1
    assert Transaction.objects.filter(type=TransactionType.BUY, asset_symbol="SAP.DE").count() == 1

    invalid = _post_file(
        api_client,
        "/api/v1/transactions/import-csv",
        STOCK_HEADER + "HOLD,04/01/26,SAP.DE,2,10,0\n",
    )
    assert invalid.status_code == 200
    assert invalid.json()["success"] is False
    assert Transaction.objects.filter(type=TransactionType.SECURITY_DELIVERY).count() == 0
    assert Transaction.objects.filter(type=TransactionType.SECURITY_RECEIPT).count() == 0
    assert CashLedgerEntry.objects.count() == 0


@pytest.mark.django_db
def test_other_owner_cannot_use_a_reserved_type_to_reach_a_foreign_portfolio(
    api_client, cash_aware_portfolio
):
    other = get_user_model().objects.create_user(username="reserved-other", password="synthetic")
    client = APIClient()
    client.force_authenticate(user=other)
    response = client.post(
        "/api/v1/transactions",
        _migration(cash_aware_portfolio.id, "SECURITY_DELIVERY", price="0"),
        format="json",
    )
    assert response.status_code == 400
    assert response.json()["code"] == CODE
    assert Transaction.objects.count() == 0
