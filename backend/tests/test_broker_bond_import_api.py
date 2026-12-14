"""Native broker bond purchase, coupon, and principal redemption (#92)."""

import io
import json
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import Asset, AssetType, HistoricalPrice, PrimaryAssetClass
from portfolios.cash_ledger_flows import is_cash_aware_external_ledger_entry
from portfolios.models import Portfolio
from portfolios.net_contributions_service import build_net_contributions_report
from portfolios.scope import resolve_portfolio_scope
from transactions.broker_stock_import import BrokerImportError, _create_trade
from transactions.models import (
    BrokerBondRedemption,
    BrokerImportComponent,
    Transaction,
    TransactionType,
)

HEADER = (
    "date;status;reference;description;instrument type;action;isin;"
    "quantity;price;amount;fee;tax;currency\n"
)
PREVIEW = "/api/v1/transactions/broker-stock-import/preview"
APPLY = "/api/v1/transactions/broker-stock-import/apply"
HOLDINGS = "/api/v1/portfolio/holdings"
ISIN = "DE000BOND001"


def _file(text):
    payload = io.BytesIO(text.encode("utf-8"))
    payload.name = "broker.csv"
    return payload


def _line(**overrides):
    row = {
        "date": "2026-04-01",
        "status": "executed",
        "reference": "R-BOND",
        "description": "Example Bond",
        "instrument": "bond",
        "action": "buy",
        "isin": ISIN,
        "quantity": "10",
        "price": "100,00",
        "amount": "-1000,50",
        "fee": "0,50",
        "tax": "0,00",
        "currency": "EUR",
    }
    row.update(overrides)
    return (
        f"{row['date']};{row['status']};{row['reference']};{row['description']};"
        f"{row['instrument']};{row['action']};{row['isin']};{row['quantity']};"
        f"{row['price']};{row['amount']};{row['fee']};{row['tax']};{row['currency']}"
    )


def _csv(*lines):
    return HEADER + "".join(line if line.endswith("\n") else line + "\n" for line in lines)


def _preview(client, text, portfolio_id, selections=None, decisions=None):
    data = {"file": _file(text), "portfolio_id": str(portfolio_id)}
    if selections is not None:
        data["listing_selections"] = json.dumps(selections)
    if decisions is not None:
        data["redemption_decisions"] = json.dumps(decisions)
    return client.post(PREVIEW, data, format="multipart")


def _apply(client, preview, portfolio_id):
    body = preview.json()
    return client.post(
        APPLY,
        {
            "proposal_id": body["proposal_id"],
            "portfolio_id": portfolio_id,
            "revision": body["revision"],
        },
        format="json",
    )


def _fund(portfolio, amount="5000"):
    return CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal(amount),
    )


def _bond(symbol="BOND.DE", classification=PrimaryAssetClass.DEBT, asset_type=AssetType.BOND):
    return Asset.objects.create(
        asset_type=asset_type,
        symbol=symbol,
        display_name="Not The ISIN",
        currency="EUR",
        primary_asset_class=classification,
        is_active=True,
    )


def _selection(symbol="BOND.DE"):
    return [{"isin": ISIN, "asset_symbol": symbol}]


@pytest.fixture
def portfolio(cash_aware_portfolio):
    return cash_aware_portfolio


@pytest.mark.django_db
def test_purchase_coupon_and_paired_principal_keep_their_roles(api_client, portfolio, test_user):
    _bond()
    _fund(portfolio)
    HistoricalPrice.objects.create(
        asset_symbol="BOND.DE",
        asset_type=AssetType.STOCK,
        date=date(2026, 4, 2),
        close_price=Decimal("150"),
        currency="EUR",
    )
    text = _csv(
        _line(reference="R-BUY", action="buy", fee="0,50", tax="0,00", amount="-1000,50"),
        _line(
            date="2026-05-01",
            reference="R-BUY",
            action="coupon",
            quantity="",
            price="",
            amount="10,00",
            fee="0,00",
            tax="2,00",
        ),
        _line(
            date="2026-06-01",
            reference="R-RET",
            action="retirement",
            quantity="10",
            price="100,00",
            amount="1000,00",
            fee="0,00",
        ),
        _line(
            date="2026-06-01",
            reference="R-PRIN",
            action="principal",
            quantity="",
            price="",
            amount="1000,00",
            fee="0,00",
        ),
    )
    selection = _selection()
    before = (
        Transaction.objects.count(),
        CashLedgerEntry.objects.count(),
        HistoricalPrice.objects.count(),
    )
    unpaired = _preview(api_client, text, portfolio.id, selection)
    assert unpaired.status_code == 200, unpaired.json()
    assert unpaired.json()["posted"] is False
    assert unpaired.json()["can_apply"] is False
    assert Transaction.objects.count() == before[0]
    assert CashLedgerEntry.objects.count() == before[1]
    retirement = next(row for row in unpaired.json()["rows"] if row["source_action"] == "retirement")
    principal = next(row for row in unpaired.json()["rows"] if row["source_action"] == "principal")
    assert retirement["needs_redemption_choice"] is True
    assert principal["expected_cash"] == "1000.00"
    assert "not cash" in retirement["reason"].lower() or "not paired" in retirement["reason"].lower() or "Choose" in retirement["reason"]

    preview = _preview(
        api_client,
        text,
        portfolio.id,
        selection,
        [
            {
                "retirement_source_row": retirement["source_row"],
                "principal_source_row": principal["source_row"],
            }
        ],
    )
    assert preview.json()["can_apply"] is True, preview.json()
    coupon = next(row for row in preview.json()["rows"] if row["source_action"] == "coupon")
    assert coupon["expected_cash"] == "10.00"
    assert coupon["tax"] == "2.00"
    assert coupon["coupon_gross"] == "12.00"
    assert coupon["amount_interpretation"] == "net"
    buy = next(row for row in preview.json()["rows"] if row["source_action"] == "buy")
    assert buy["fee"] == "0.50"
    assert Transaction.objects.count() == before[0]

    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    assert applied.json()["posted"] is True
    assert Transaction.objects.filter(type=TransactionType.BUY).count() == 1
    assert Transaction.objects.filter(type=TransactionType.SELL).count() == 1
    assert Transaction.objects.filter(type=TransactionType.DIVIDEND).count() == 0
    purchase = Transaction.objects.get(type=TransactionType.BUY)
    assert purchase.asset_symbol == "BOND.DE"
    assert purchase.quantity == Decimal("10")
    assert purchase.fees == Decimal("0.50")
    assert purchase.price_per_share == Decimal("100")
    redemption = Transaction.objects.get(type=TransactionType.SELL)
    assert redemption.quantity == Decimal("10")
    assert redemption.price_per_share == Decimal("100")
    assert redemption.fees == 0
    amounts = {(entry.entry_type, entry.amount) for entry in CashLedgerEntry.objects.all()}
    assert (CashEntryType.COUPON, Decimal("10.0000")) in amounts
    assert (CashEntryType.SELL_SETTLEMENT, Decimal("1000.0000")) in amounts
    assert (CashEntryType.BUY_SETTLEMENT, Decimal("-1000.5000")) in amounts
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.DIVIDEND_CASH).exists()
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.TAX, amount=Decimal("-2")).exists()
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.COUPON).count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.SELL_SETTLEMENT).count() == 1
    roles = set(
        BrokerImportComponent.objects.filter(provider_reference="R-BUY").values_list(
            "component_role", flat=True
        )
    )
    assert roles == {"SECURITY_MOVEMENT", "CASH_SETTLEMENT", "COUPON"}
    link = BrokerBondRedemption.objects.get()
    assert link.quantity == Decimal("10")
    assert link.principal_amount == Decimal("1000.0000")
    assert link.principal_component.ledger_entry.entry_type == CashEntryType.SELL_SETTLEMENT
    assert HistoricalPrice.objects.filter(asset_type=AssetType.BOND).count() == 0
    assert HistoricalPrice.objects.count() == before[2]

    holdings = api_client.get(HOLDINGS, {"portfolio_id": portfolio.id})
    assert holdings.status_code == 200, holdings.json()
    holding = next(item for item in holdings.json()["holdings"] if item["asset_symbol"] == "BOND.DE")
    assert holding["quantity"] == pytest.approx(0)
    assert holding["realized_pl"] == pytest.approx(0)
    assert holding["asset_type"] == "BOND"
    assert holding["primary_asset_class"] == "DEBT"
    assert holding["price_status"] == "price_missing"
    assert holding["current_price"] is None
    external = {
        entry.entry_type
        for entry in CashLedgerEntry.objects.filter(portfolio=portfolio)
        if is_cash_aware_external_ledger_entry(entry)
    }
    assert external == {CashEntryType.CASH_DEPOSIT}
    report = build_net_contributions_report(
        scope=resolve_portfolio_scope(test_user, portfolio_id=portfolio.id),
        display_currency="EUR",
        user=test_user,
    )
    assert report.gross_contributions == 5000.0

    again = _preview(
        api_client,
        text,
        portfolio.id,
        selection,
        [
            {
                "retirement_source_row": retirement["source_row"],
                "principal_source_row": principal["source_row"],
            }
        ],
    )
    assert again.json()["can_apply"] is True
    assert {row["outcome"] for row in again.json()["rows"]} == {"unchanged"}
    replay = _apply(api_client, again, portfolio.id)
    assert replay.status_code == 200, replay.json()
    assert replay.json()["created_transaction_ids"] == []
    assert Transaction.objects.count() == 2
    assert BrokerBondRedemption.objects.count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.COUPON).count() == 1


@pytest.mark.django_db
def test_same_reference_redemption_and_signed_coupon_do_not_double_post(
    api_client, portfolio
):
    _bond()
    _fund(portfolio)
    text = _csv(
        _line(date="2026-04-01", reference="R-SAME", action="buy", fee="0,00", tax="0,00", amount="-1000,00"),
        _line(
            date="2026-05-01",
            reference="R-SAME",
            action="coupon",
            quantity="",
            price="",
            amount="8,00",
            fee="0,00",
            tax="-1,00",
        ),
        _line(
            date="2026-06-01",
            reference="R-SAME",
            action="redemption",
            quantity="10",
            price="",
            amount="1000,00",
            fee="0,00",
        ),
        _line(
            date="2026-06-01",
            reference="R-SAME",
            action="principal_payment",
            quantity="",
            price="",
            amount="1000,00",
            fee="0,00",
        ),
    )
    selection = _selection()
    first = _preview(api_client, text, portfolio.id, selection)
    rows = first.json()["rows"]
    retirement = next(row for row in rows if row["source_action"] == "redemption")
    principal = next(row for row in rows if row["source_action"] == "principal_payment")
    preview = _preview(
        api_client,
        text,
        portfolio.id,
        selection,
        [
            {
                "retirement_source_row": retirement["source_row"],
                "principal_source_row": principal["source_row"],
            }
        ],
    )
    assert preview.json()["can_apply"] is True, preview.json()
    coupon = next(row for row in preview.json()["rows"] if row["action"] == "coupon")
    assert coupon["coupon_gross"] == "7.00"
    assert coupon["expected_cash"] == "8.00"
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.COUPON, amount=Decimal("8.0000")).count() == 1
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.TAX_RELEASED).exists()
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.DIVIDEND_CASH).exists()
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.SELL_SETTLEMENT).count() == 1
    roles = set(
        BrokerImportComponent.objects.filter(provider_reference="R-SAME").values_list(
            "component_role", flat=True
        )
    )
    assert "COUPON" in roles
    assert "BOND_RETIREMENT" in roles
    assert "BOND_PRINCIPAL" in roles
    assert "SECURITY_MOVEMENT" in roles


@pytest.mark.django_db
def test_principal_before_retirement_and_different_dates_fail_closed(api_client, portfolio):
    _bond()
    _fund(portfolio)
    text = _csv(
        _line(reference="R-BUY", action="buy", fee="0,00", tax="0,00", amount="-1000,00"),
        _line(
            date="2026-06-02",
            reference="R-CASH",
            action="principal",
            quantity="",
            price="",
            amount="1000,00",
            fee="0,00",
        ),
        _line(
            date="2026-06-01",
            reference="R-UNITS",
            action="retirement",
            quantity="10",
            price="",
            amount="0,00",
            fee="0,00",
        ),
    )
    selection = _selection()
    seen = _preview(api_client, text, portfolio.id, selection)
    cash = next(row for row in seen.json()["rows"] if row["source_action"] == "principal")
    units = next(row for row in seen.json()["rows"] if row["source_action"] == "retirement")
    paired = _preview(
        api_client,
        text,
        portfolio.id,
        selection,
        [{"retirement_source_row": units["source_row"], "principal_source_row": cash["source_row"]}],
    )
    assert paired.json()["can_apply"] is False
    assert any("different dates" in row["reason"] for row in paired.json()["rows"])
    refused = _apply(api_client, paired, portfolio.id)
    assert refused.status_code == 409
    assert Transaction.objects.count() == 0
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.SELL_SETTLEMENT).exists()


@pytest.mark.django_db
def test_unresolved_equity_and_dividend_labels_do_not_identify_a_bond(api_client, portfolio):
    _bond(symbol="EQ.DE", classification=PrimaryAssetClass.EQUITY, asset_type=AssetType.BOND)
    _bond(symbol="STOCK.DE", classification=PrimaryAssetClass.DEBT, asset_type=AssetType.STOCK)
    _fund(portfolio)
    named = _preview(api_client, _csv(_line(fee="0,00", tax="0,00", amount="-1000,00")), portfolio.id)
    assert named.json()["rows"][0]["outcome"] == "rejected"
    assert named.json()["rows"][0]["mapping"]["asset_symbol"] is None
    equity = _preview(
        api_client,
        _csv(_line(fee="0,00", tax="0,00", amount="-1000,00")),
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "EQ.DE"}],
    )
    assert equity.json()["rows"][0]["blocks_apply"] is True
    assert "Debt" in equity.json()["rows"][0]["reason"]
    stock = _preview(
        api_client,
        _csv(_line(fee="0,00", tax="0,00", amount="-1000,00")),
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "STOCK.DE"}],
    )
    assert stock.json()["rows"][0]["blocks_apply"] is True
    dividend = _preview(
        api_client,
        _csv(
            _line(
                action="dividend",
                quantity="",
                price="",
                amount="10,00",
                fee="0,00",
                tax="0,00",
            )
        ),
        portfolio.id,
        _selection(),
    )
    assert dividend.json()["can_apply"] is False
    assert "not a coupon" in dividend.json()["rows"][0]["reason"] or "not income" in dividend.json()["rows"][0]["reason"]
    assert Transaction.objects.count() == 0
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.DIVIDEND_CASH).exists()


@pytest.mark.django_db
def test_open_bond_uses_estimated_purchase_price_and_stays_classified_as_debt(api_client, portfolio):
    _bond()
    _fund(portfolio)
    HistoricalPrice.objects.create(
        asset_symbol="BOND.DE",
        asset_type=AssetType.STOCK,
        date=date(2026, 4, 2),
        close_price=Decimal("999"),
        currency="EUR",
    )
    text = _csv(_line(fee="0,00", tax="0,00", amount="-1000,00"))
    preview = _preview(api_client, text, portfolio.id, _selection())
    assert preview.json()["posted"] is False
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    holdings = api_client.get(HOLDINGS, {"portfolio_id": portfolio.id})
    holding = next(item for item in holdings.json()["holdings"] if item["asset_symbol"] == "BOND.DE")
    assert holding["quantity"] == pytest.approx(10)
    assert holding["invested_amount"] == pytest.approx(1000)
    assert holding["price_status"] == "estimated_purchase_price"
    assert holding["current_price"] == pytest.approx(100)
    assert holding["asset_type"] == "BOND"
    assert holding["primary_asset_class"] == "DEBT"
    assert holding["overview_class"] == "debt"
    assert holdings.json()["assets_overview"]["debt"] == pytest.approx(1000)
    assert HistoricalPrice.objects.filter(asset_type=AssetType.BOND).count() == 0


@pytest.mark.django_db
def test_stale_binding_and_other_owner_write_nothing(api_client, portfolio, test_user, other_user):
    _bond()
    _fund(portfolio)
    text = _csv(_line(fee="0,00", tax="0,00", amount="-1000,00"))
    preview = _preview(api_client, text, portfolio.id, _selection())
    other = Portfolio.objects.create(
        user=test_user,
        name="Other Book",
        base_currency="EUR",
        is_default=False,
        is_active=True,
        cash_aware_enabled=True,
    )
    wrong = _apply(api_client, preview, other.id)
    assert wrong.status_code == 409
    assert wrong.json()["code"] == "binding_changed"
    _fund(portfolio, amount="1")
    stale = _apply(api_client, preview, portfolio.id)
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_proposal"
    assert Transaction.objects.count() == 0
    stranger = APIClient()
    stranger.force_authenticate(user=other_user)
    hidden = _preview(stranger, text, portfolio.id, _selection())
    assert hidden.status_code == 404
    assert Transaction.objects.count() == 0


@pytest.mark.django_db
def test_failed_redemption_rolls_back_the_purchase_and_coupon(api_client, portfolio):
    _bond()
    _fund(portfolio)
    text = _csv(
        _line(reference="R-BUY", action="buy", fee="0,00", tax="0,00", amount="-1000,00"),
        _line(
            date="2026-05-01",
            reference="R-CPN",
            action="coupon",
            quantity="",
            price="",
            amount="4,00",
            fee="0,00",
            tax="0,00",
        ),
        _line(
            date="2026-06-01",
            reference="R-RET",
            action="retirement",
            quantity="10",
            price="",
            amount="0,00",
            fee="0,00",
        ),
        _line(
            date="2026-06-01",
            reference="R-PRIN",
            action="principal",
            quantity="",
            price="",
            amount="1000,00",
            fee="0,00",
        ),
    )
    selection = _selection()
    seen = _preview(api_client, text, portfolio.id, selection)
    retirement = next(row for row in seen.json()["rows"] if row["source_action"] == "retirement")
    principal = next(row for row in seen.json()["rows"] if row["source_action"] == "principal")
    preview = _preview(
        api_client,
        text,
        portfolio.id,
        selection,
        [
            {
                "retirement_source_row": retirement["source_row"],
                "principal_source_row": principal["source_row"],
            }
        ],
    )
    assert preview.json()["can_apply"] is True, preview.json()
    original = _create_trade

    def explode(portfolio_arg, row):
        if row["action"] == TransactionType.SELL:
            raise BrokerImportError("forced", code="validation", status=400)
        return original(portfolio_arg, row)

    with patch("transactions.broker_stock_import._create_trade", side_effect=explode):
        refused = _apply(api_client, preview, portfolio.id)
    assert refused.status_code == 400
    assert Transaction.objects.count() == 0
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.COUPON).exists()
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).exists()
    assert BrokerImportComponent.objects.count() == 0


@pytest.mark.django_db
def test_oversell_and_unfunded_purchase_leave_the_file_unposted(api_client, portfolio):
    _bond()
    text = _csv(_line(fee="0,00", tax="0,00", amount="-1000,00"))
    preview = _preview(api_client, text, portfolio.id, _selection())
    assert preview.json()["can_apply"] is True
    refused = _apply(api_client, preview, portfolio.id)
    assert refused.status_code == 409
    assert refused.json()["code"] == "cash_history"
    assert Transaction.objects.count() == 0

    _fund(portfolio)
    too_many = _csv(
        _line(reference="R-BUY", action="buy", fee="0,00", tax="0,00", amount="-1000,00"),
        _line(
            date="2026-06-01",
            reference="R-RET",
            action="retirement",
            quantity="11",
            price="",
            amount="0,00",
            fee="0,00",
        ),
        _line(
            date="2026-06-01",
            reference="R-PRIN",
            action="principal",
            quantity="",
            price="",
            amount="1100,00",
            fee="0,00",
        ),
    )
    seen = _preview(api_client, too_many, portfolio.id, _selection())
    retirement = next(row for row in seen.json()["rows"] if row["source_action"] == "retirement")
    principal = next(row for row in seen.json()["rows"] if row["source_action"] == "principal")
    paired = _preview(
        api_client,
        too_many,
        portfolio.id,
        _selection(),
        [
            {
                "retirement_source_row": retirement["source_row"],
                "principal_source_row": principal["source_row"],
            }
        ],
    )
    assert paired.json()["can_apply"] is True, paired.json()
    oversold = _apply(api_client, paired, portfolio.id)
    assert oversold.status_code == 409
    assert oversold.json()["code"] == "oversell"
    assert Transaction.objects.count() == 0
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.COUPON).count() == 0
    assert CashLedgerEntry.objects.filter(portfolio=portfolio).count() == 1
