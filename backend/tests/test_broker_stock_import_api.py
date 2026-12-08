"""Authenticated native broker stock BUY/SELL preview and apply (#88)."""

import io
import json
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import Asset, AssetType
from portfolios import review_locks
from portfolios.models import Portfolio
from portfolios.cash_ledger_flows import is_cash_aware_external_ledger_entry
from portfolios.net_contributions_service import build_net_contributions_report
from portfolios.scope import resolve_portfolio_scope
from transactions.models import (
    BrokerImportComponent,
    BrokerTradeImportProposal,
    BrokerTransferLink,
    SecurityListingMapping,
    Transaction,
    TransactionType,
)

HEADER = (
    "date;status;reference;description;instrument type;action;isin;"
    "quantity;price;amount;fee;tax;currency\n"
)
PREVIEW = "/api/v1/transactions/broker-stock-import/preview"
APPLY = "/api/v1/transactions/broker-stock-import/apply"
LINK = "/api/v1/transactions/broker-stock-import/transfer-links"
TRANSFER_ROWS = "/api/v1/transactions/broker-stock-import/transfer-components"
ISIN = "DE000TEST001"
GENERIC = "Action,Date,ASSET SYMBOL,Qty,Price/Share,FEES\n"


def _file(text):
    payload = io.BytesIO(text.encode("utf-8"))
    payload.name = "broker.csv"
    return payload


def _csv(*lines, bom=False):
    text = HEADER + "".join(line if line.endswith("\n") else line + "\n" for line in lines)
    return ("\ufeff" + text) if bom else text


def _buy(**overrides):
    row = {
        "date": "2026-03-01",
        "status": "executed",
        "reference": "R-BUY",
        "description": "Example AG",
        "instrument": "stock",
        "action": "BUY",
        "isin": ISIN,
        "quantity": "10",
        "price": "10,00",
        "amount": "-100,50",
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


def _cash(**overrides):
    row = {
        "date": "2026-03-02",
        "status": "executed",
        "reference": "R-CASH",
        "description": "Cash event",
        "instrument": "cash",
        "action": "deposit",
        "isin": "",
        "quantity": "",
        "price": "",
        "amount": "100,00",
        "fee": "0,00",
        "tax": "0,00",
        "currency": "EUR",
    }
    row.update(overrides)
    return (
        f"{row['date']};{row['status']};{row['reference']};{row['description']};"
        f"{row['instrument']};{row['action']};{row['isin']};{row['quantity']};"
        f"{row['price']};{row['amount']};{row['fee']};{row['tax']};{row['currency']}"
    )


def _preview(client, text, portfolio_id, selections=None):
    data = {"file": _file(text), "portfolio_id": str(portfolio_id)}
    if selections is not None:
        data["listing_selections"] = json.dumps(selections)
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


def _fund(portfolio, amount="1000", when=date(2026, 1, 1), currency="EUR"):
    return CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=when,
        currency=currency,
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal(amount),
    )


def _listing(symbol="SAP.DE", currency="EUR", asset_type=AssetType.STOCK, name="Other Name"):
    return Asset.objects.create(
        asset_type=asset_type,
        symbol=symbol,
        display_name=name,
        currency=currency,
        is_active=True,
    )


def _linked(txn):
    return list(txn.cash_ledger_entries.order_by("entry_type"))


@pytest.fixture
def portfolio(cash_aware_portfolio):
    return cash_aware_portfolio


@pytest.mark.django_db
def test_preview_does_not_post_trades_settlements_or_mappings(api_client, portfolio):
    _listing()
    before = {
        "transactions": Transaction.objects.count(),
        "ledger": CashLedgerEntry.objects.count(),
        "mappings": SecurityListingMapping.objects.count(),
        "components": BrokerImportComponent.objects.count(),
    }
    response = _preview(api_client, _csv(_buy()), portfolio.id, [{"isin": ISIN, "asset_symbol": "SAP.DE"}])
    assert response.status_code == 200
    body = response.json()
    assert body["posted"] is False
    assert body["can_apply"] is True
    assert body["rows"][0]["outcome"] == "new"
    assert body["rows"][0]["expected_units"] == "10"
    assert body["rows"][0]["expected_cash"] == "-100.50"
    assert body["rows"][0]["mapping"]["asset_symbol"] == "SAP.DE"
    assert Transaction.objects.count() == before["transactions"]
    assert CashLedgerEntry.objects.count() == before["ledger"]
    assert SecurityListingMapping.objects.count() == before["mappings"]
    assert BrokerImportComponent.objects.count() == before["components"]
    assert BrokerTradeImportProposal.objects.filter(status="OPEN").count() == 1


@pytest.mark.django_db
def test_german_bom_buy_posts_one_trade_and_both_roles(api_client, portfolio):
    _listing()
    _fund(portfolio, amount="3000")
    text = _csv(
        _buy(
            price="1.250,00",
            quantity="2",
            amount="-2.500,00",
            fee="0,00",
            description="Example AG",
        ),
        bom=True,
    )
    preview = _preview(api_client, text, portfolio.id, [{"isin": ISIN, "asset_symbol": "SAP.DE"}])
    assert preview.status_code == 200
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200
    body = applied.json()
    assert body["posted"] is True
    assert body["replayed"] is False
    assert len(body["created_transaction_ids"]) == 1
    txn = Transaction.objects.get(pk=body["created_transaction_ids"][0])
    assert txn.type == TransactionType.BUY
    assert txn.quantity == Decimal("2")
    assert txn.price_per_share == Decimal("1250.00")
    assert txn.fees == Decimal("0")
    assert txn.trade_tax == Decimal("0")
    rows = _linked(txn)
    assert [row.entry_type for row in rows] == [CashEntryType.BUY_SETTLEMENT]
    assert rows[0].amount == Decimal("-2500.0000")
    roles = set(
        BrokerImportComponent.objects.filter(provider_reference="R-BUY").values_list(
            "component_role", flat=True
        )
    )
    assert roles == {"SECURITY_MOVEMENT", "CASH_SETTLEMENT"}
    assert BrokerImportComponent.objects.filter(provider_reference="R-BUY").count() == 2


@pytest.mark.django_db
def test_buy_tax_and_fee_are_counted_once(api_client, portfolio):
    _listing()
    _fund(portfolio)
    preview = _preview(
        api_client,
        _csv(_buy(amount="-100,75", fee="0,50", tax="0,25")),
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "SAP.DE"}],
    )
    assert preview.json()["rows"][0]["amount_interpretation"] == "net"
    assert preview.json()["rows"][0]["expected_cash"] == "-100.75"
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200
    txn = Transaction.objects.get()
    assert txn.fees == Decimal("0.50")
    assert txn.trade_tax == Decimal("0.25")
    amounts = {row.entry_type: row.amount for row in _linked(txn)}
    assert amounts[CashEntryType.BUY_SETTLEMENT] == Decimal("-100.50")
    assert amounts[CashEntryType.TAX] == Decimal("-0.25")
    assert CashEntryType.FEE not in amounts
    assert sum(amounts.values(), Decimal("0")) == Decimal("-100.75")


@pytest.mark.django_db
def test_notional_amount_still_posts_fee_and_tax_once(api_client, portfolio):
    _listing()
    _fund(portfolio)
    preview = _preview(
        api_client,
        _csv(_buy(amount="100,00", fee="0,50", tax="0,25")),
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "SAP.DE"}],
    )
    assert preview.json()["rows"][0]["amount_interpretation"] == "notional"
    assert preview.json()["rows"][0]["expected_cash"] == "-100.75"
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200
    txn = Transaction.objects.get()
    assert sum((row.amount for row in _linked(txn)), Decimal("0")) == Decimal("-100.75")


@pytest.mark.django_db
def test_sell_tax_withheld_and_refund_are_not_double_counted(api_client, portfolio):
    _listing()
    _fund(portfolio)
    text = _csv(
        _buy(reference="B1", amount="-100,00", fee="0,00", tax="0,00"),
        _buy(
            date="2026-03-02",
            reference="S-TAX",
            action="SELL",
            quantity="2",
            price="50,00",
            amount="97,00",
            fee="1,00",
            tax="2,00",
        ),
        _buy(
            date="2026-03-03",
            reference="S-REFUND",
            action="SELL",
            quantity="2",
            price="50,00",
            amount="101,25",
            fee="0,00",
            tax="-1,25",
        ),
    )
    preview = _preview(api_client, text, portfolio.id, [{"isin": ISIN, "asset_symbol": "SAP.DE"}])
    assert preview.status_code == 200, preview.json()
    assert preview.json()["can_apply"] is True
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    withheld = Transaction.objects.get(type=TransactionType.SELL, date=date(2026, 3, 2))
    refund = Transaction.objects.get(type=TransactionType.SELL, date=date(2026, 3, 3))
    withheld_amounts = {row.entry_type: row.amount for row in _linked(withheld)}
    assert withheld_amounts[CashEntryType.SELL_SETTLEMENT] == Decimal("99.0000")
    assert withheld_amounts[CashEntryType.TAX_WITHHELD] == Decimal("-2.0000")
    assert sum(withheld_amounts.values(), Decimal("0")) == Decimal("97.0000")
    refund_amounts = {row.entry_type: row.amount for row in _linked(refund)}
    assert refund_amounts[CashEntryType.SELL_SETTLEMENT] == Decimal("100.0000")
    assert refund_amounts[CashEntryType.TAX_RELEASED] == Decimal("1.2500")
    assert sum(refund_amounts.values(), Decimal("0")) == Decimal("101.2500")
    assert refund.trade_tax == Decimal("-1.25")


@pytest.mark.django_db
def test_name_reference_and_price_do_not_identify_a_listing(api_client, portfolio):
    _listing(name="Example AG")
    response = _preview(api_client, _csv(_buy()), portfolio.id)
    row = response.json()["rows"][0]
    assert row["outcome"] == "rejected"
    assert row["mapping"]["state"] == "unresolved"
    assert row["mapping"]["asset_symbol"] is None
    assert response.json()["can_apply"] is False
    blocked = _apply(api_client, response, portfolio.id)
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "blocked"
    assert Transaction.objects.count() == 0


@pytest.mark.django_db
def test_ambiguous_mappings_require_an_explicit_listing(api_client, portfolio):
    first = _listing(symbol="SAP.DE")
    second = _listing(symbol="SAP.F")
    user = portfolio.user
    SecurityListingMapping.objects.create(user=user, isin=ISIN, asset=first)
    SecurityListingMapping.objects.create(user=user, isin=ISIN, asset=second)
    _fund(portfolio)
    preview = _preview(api_client, _csv(_buy(fee="0,00", amount="-100,00")), portfolio.id)
    row = preview.json()["rows"][0]
    assert row["outcome"] == "ambiguous"
    assert sorted(row["mapping"]["candidates"]) == ["SAP.DE", "SAP.F"]
    assert preview.json()["can_apply"] is False
    chosen = _preview(
        api_client,
        _csv(_buy(fee="0,00", amount="-100,00")),
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "SAP.F"}],
    )
    assert chosen.json()["can_apply"] is True
    assert chosen.json()["rows"][0]["mapping"]["asset_symbol"] == "SAP.F"
    applied = _apply(api_client, chosen, portfolio.id)
    assert applied.status_code == 200
    assert Transaction.objects.get().asset_symbol == "SAP.F"


@pytest.mark.django_db
def test_selected_listing_must_match_currency_and_instrument(api_client, portfolio):
    _listing(symbol="SAP.DE", currency="USD")
    _listing(symbol="BOND.DE", asset_type=AssetType.ETF)
    preview = _preview(
        api_client,
        _csv(_buy()),
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "SAP.DE"}],
    )
    assert preview.json()["rows"][0]["outcome"] == "rejected"
    etf = _preview(
        api_client,
        _csv(_buy(instrument="etf")),
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "SAP.DE"}],
    )
    assert etf.json()["rows"][0]["mapping"]["state"] == "rejected"


@pytest.mark.django_db
def test_cancelled_rows_are_excluded_and_unsupported_rows_block(api_client, portfolio):
    _listing()
    _fund(portfolio)
    cancelled = _preview(
        api_client,
        _csv(_buy(status="cancelled", reference="CX")),
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "SAP.DE"}],
    )
    assert cancelled.json()["rows"][0]["outcome"] == "excluded"
    assert cancelled.json()["can_apply"] is True
    applied = _apply(api_client, cancelled, portfolio.id)
    assert applied.status_code == 200
    assert applied.json()["created_transaction_ids"] == []
    assert Transaction.objects.count() == 0
    assert BrokerImportComponent.objects.filter(component_role="EXCLUDED_CANCELLATION").count() == 1

    blocked = _preview(
        api_client,
        _csv(
            _buy(reference="OK", fee="0,00", amount="-100,00"),
            _buy(reference="DIV", action="DIVIDEND", amount="-100,00", fee="0,00"),
        ),
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "SAP.DE"}],
    )
    assert blocked.json()["can_apply"] is False
    assert any(row["outcome"] == "rejected" and row["blocks_apply"] for row in blocked.json()["rows"])
    refused = _apply(api_client, blocked, portfolio.id)
    assert refused.status_code == 409
    assert Transaction.objects.count() == 0

    bond = _preview(
        api_client,
        _csv(_buy(instrument="bond", fee="0,00", amount="-100,00")),
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "SAP.DE"}],
    )
    assert bond.json()["rows"][0]["blocks_apply"] is True
    assert Transaction.objects.count() == 0


@pytest.mark.django_db
def test_blank_row_does_not_drop_a_valid_trade(api_client, portfolio):
    _listing()
    _fund(portfolio)
    text = _csv(";;;;;;;;;;;;", _buy(fee="0,00", amount="-100,00"))
    preview = _preview(api_client, text, portfolio.id, [{"isin": ISIN, "asset_symbol": "SAP.DE"}])
    assert preview.json()["can_apply"] is True
    outcomes = [row["outcome"] for row in preview.json()["rows"]]
    assert outcomes == ["excluded", "new"]
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200
    assert Transaction.objects.count() == 1


@pytest.mark.django_db
def test_exact_replay_does_not_duplicate_and_changed_reference_blocks(api_client, portfolio):
    _listing()
    _fund(portfolio)
    selection = [{"isin": ISIN, "asset_symbol": "SAP.DE"}]
    text = _csv(_buy(fee="0,00", amount="-100,00"))
    first = _preview(api_client, text, portfolio.id, selection)
    applied = _apply(api_client, first, portfolio.id)
    assert applied.status_code == 200
    again = _apply(api_client, first, portfolio.id)
    assert again.status_code == 200
    assert again.json()["replayed"] is True
    assert again.json()["created_transaction_ids"] == applied.json()["created_transaction_ids"]
    assert Transaction.objects.count() == 1
    assert BrokerImportComponent.objects.filter(provider_reference="R-BUY").count() == 2

    second = _preview(api_client, text, portfolio.id, selection)
    assert second.json()["rows"][0]["outcome"] == "unchanged"
    replay_apply = _apply(api_client, second, portfolio.id)
    assert replay_apply.status_code == 200
    assert replay_apply.json()["created_transaction_ids"] == []
    assert Transaction.objects.count() == 1

    changed = _preview(
        api_client,
        _csv(_buy(quantity="11", amount="-110,00", fee="0,00")),
        portfolio.id,
        selection,
    )
    assert changed.json()["rows"][0]["outcome"] == "ambiguous"
    refused = _apply(api_client, changed, portfolio.id)
    assert refused.status_code == 409
    assert Transaction.objects.get().quantity == Decimal("10")


@pytest.mark.django_db
def test_same_reference_on_another_portfolio_is_a_different_event(api_client, portfolio, test_user):
    _listing()
    _fund(portfolio)
    other = Portfolio.objects.create(
        user=test_user,
        name="Second Broker",
        base_currency="EUR",
        is_default=False,
        is_active=True,
        cash_aware_enabled=True,
    )
    _fund(other)
    selection = [{"isin": ISIN, "asset_symbol": "SAP.DE"}]
    text = _csv(_buy(fee="0,00", amount="-100,00"))
    first = _apply(api_client, _preview(api_client, text, portfolio.id, selection), portfolio.id)
    second = _apply(api_client, _preview(api_client, text, other.id, selection), other.id)
    assert first.status_code == 200
    assert second.status_code == 200
    assert Transaction.objects.count() == 2
    assert set(Transaction.objects.values_list("portfolio_id", flat=True)) == {portfolio.id, other.id}


@pytest.mark.django_db
def test_stale_preview_changed_binding_and_ownership(api_client, portfolio, test_user, other_user):
    _listing()
    _fund(portfolio)
    selection = [{"isin": ISIN, "asset_symbol": "SAP.DE"}]
    preview = _preview(api_client, _csv(_buy(fee="0,00", amount="-100,00")), portfolio.id, selection)
    _fund(portfolio, amount="1", when=date(2026, 2, 1))
    stale = _apply(api_client, preview, portfolio.id)
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_proposal"
    assert Transaction.objects.count() == 0

    fresh = _preview(api_client, _csv(_buy(fee="0,00", amount="-100,00")), portfolio.id, selection)
    other = Portfolio.objects.create(
        user=test_user,
        name="Bound Elsewhere",
        base_currency="EUR",
        cash_aware_enabled=True,
    )
    rebound = api_client.post(
        APPLY,
        {
            "proposal_id": fresh.json()["proposal_id"],
            "portfolio_id": other.id,
            "revision": fresh.json()["revision"],
        },
        format="json",
    )
    assert rebound.status_code == 409
    assert rebound.json()["code"] == "binding_changed"
    assert Transaction.objects.count() == 0

    outsider = APIClient()
    outsider.force_authenticate(user=other_user)
    hidden = outsider.post(
        APPLY,
        {
            "proposal_id": fresh.json()["proposal_id"],
            "portfolio_id": portfolio.id,
            "revision": fresh.json()["revision"],
        },
        format="json",
    )
    assert hidden.status_code == 404
    assert Transaction.objects.count() == 0

    anon = APIClient()
    assert anon.post(PREVIEW, {"file": _file(_csv(_buy())), "portfolio_id": str(portfolio.id)}, format="multipart").status_code in (401, 403)


@pytest.mark.django_db
def test_two_previews_cannot_post_the_same_new_reference_twice(api_client, portfolio):
    _listing()
    _fund(portfolio)
    selection = [{"isin": ISIN, "asset_symbol": "SAP.DE"}]
    text = _csv(_buy(fee="0,00", amount="-100,00"))
    first = _preview(api_client, text, portfolio.id, selection)
    second = _preview(api_client, text, portfolio.id, selection)
    assert _apply(api_client, first, portfolio.id).status_code == 200
    stale = _apply(api_client, second, portfolio.id)
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_proposal"
    assert Transaction.objects.count() == 1


@pytest.mark.django_db
def test_full_history_blocks_later_negative_cash_and_backdated_oversell(api_client, portfolio):
    _listing()
    _fund(portfolio, amount="100")
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 10),
        currency="EUR",
        entry_type=CashEntryType.CASH_WITHDRAWAL,
        amount=Decimal("-80"),
    )
    selection = [{"isin": ISIN, "asset_symbol": "SAP.DE"}]
    short = _preview(
        api_client,
        _csv(_buy(date="2026-01-05", quantity="5", price="10,00", amount="-50,00", fee="0,00")),
        portfolio.id,
        selection,
    )
    refused = _apply(api_client, short, portfolio.id)
    assert refused.status_code == 409
    assert refused.json()["code"] == "cash_history"
    assert Transaction.objects.count() == 0
    assert portfolio.cash_ledger_entries.count() == 2

    oversell = _preview(
        api_client,
        _csv(
            _buy(
                date="2026-03-02",
                reference="LATE-BUY",
                quantity="1",
                amount="-10,00",
                fee="0,00",
            ),
            _buy(
                date="2026-03-01",
                reference="EARLY-SELL",
                action="SELL",
                quantity="1",
                amount="10,00",
                fee="0,00",
            ),
        ),
        portfolio.id,
        selection,
    )
    blocked = _apply(api_client, oversell, portfolio.id)
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "oversell"
    assert Transaction.objects.count() == 0


@pytest.mark.django_db
def test_file_order_does_not_reject_a_chronological_buy_then_sell(api_client, portfolio):
    _listing()
    _fund(portfolio)
    selection = [{"isin": ISIN, "asset_symbol": "SAP.DE"}]
    text = _csv(
        _buy(
            date="2026-03-02",
            reference="SELL-1",
            action="SELL",
            quantity="4",
            price="10,00",
            amount="40,00",
            fee="0,00",
        ),
        _buy(
            date="2026-03-01",
            reference="BUY-1",
            quantity="4",
            amount="-40,00",
            fee="0,00",
        ),
    )
    applied = _apply(api_client, _preview(api_client, text, portfolio.id, selection), portfolio.id)
    assert applied.status_code == 200, applied.json()
    assert Transaction.objects.filter(type=TransactionType.BUY).count() == 1
    assert Transaction.objects.filter(type=TransactionType.SELL).count() == 1


@pytest.mark.django_db
def test_mismatch_duplicate_precision_and_legacy_write_nothing(api_client, portfolio, test_user):
    _listing()
    _fund(portfolio)
    selection = [{"isin": ISIN, "asset_symbol": "SAP.DE"}]
    mismatch = _preview(
        api_client,
        _csv(_buy(amount="-90,00")),
        portfolio.id,
        selection,
    )
    assert mismatch.json()["rows"][0]["outcome"] == "rejected"
    assert _apply(api_client, mismatch, portfolio.id).status_code == 409

    duplicate = _preview(
        api_client,
        _csv(
            _buy(reference="DUP", fee="0,00", amount="-100,00"),
            _buy(reference="DUP", fee="0,00", amount="-100,00"),
        ),
        portfolio.id,
        selection,
    )
    assert duplicate.json()["can_apply"] is False
    assert _apply(api_client, duplicate, portfolio.id).status_code == 409

    precise = _preview(
        api_client,
        _csv(_buy(price="1,1234567", amount="-11,234567", fee="0,00")),
        portfolio.id,
        selection,
    )
    assert precise.json()["rows"][0]["blocks_apply"] is True
    assert Transaction.objects.count() == 0

    legacy = Portfolio.objects.create(
        user=test_user,
        name="Legacy Book",
        base_currency="EUR",
        is_default=False,
        is_active=True,
        cash_aware_enabled=False,
    )
    assert legacy.cash_aware_enabled is False
    legacy_preview = _preview(
        api_client,
        _csv(_buy(fee="0,00", amount="-100,00")),
        legacy.id,
        selection,
    )
    assert legacy_preview.json()["can_apply"] is False
    legacy_apply = _apply(api_client, legacy_preview, legacy.id)
    assert legacy_apply.status_code == 409
    assert legacy_apply.json()["code"] == "cash_aware_required"
    legacy.refresh_from_db()
    assert legacy.cash_aware_enabled is False
    assert Transaction.objects.count() == 0

    generic = api_client.post(
        f"/api/v1/transactions/import-csv?portfolio_id={legacy.id}",
        {"file": _file(GENERIC + "Buy,01/15/24,AAPL,10,150.00,\n")},
        format="multipart",
    )
    assert generic.status_code == 200
    assert generic.json()["success"] is True
    assert Transaction.objects.filter(asset_symbol="AAPL").count() == 1
    native_reject = _preview(
        api_client,
        GENERIC + "Buy,01/15/24,AAPL,10,150.00,\n",
        portfolio.id,
    )
    assert native_reject.status_code == 400
    assert native_reject.json()["code"] == "headers"


@pytest.mark.django_db
def test_missing_portfolio_and_wrong_revision_are_rejected(api_client, portfolio):
    _listing()
    missing = api_client.post(PREVIEW, {"file": _file(_csv(_buy()))}, format="multipart")
    assert missing.status_code == 400
    assert missing.json()["code"] == "portfolio"
    preview = _preview(
        api_client,
        _csv(_buy(fee="0,00", amount="-100,00")),
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "SAP.DE"}],
    )
    bad_revision = api_client.post(
        APPLY,
        {
            "proposal_id": preview.json()["proposal_id"],
            "portfolio_id": portfolio.id,
            "revision": preview.json()["revision"] + 1,
        },
        format="json",
    )
    assert bad_revision.status_code == 409
    assert bad_revision.json()["code"] == "stale_revision"
    assert Transaction.objects.count() == 0
    assert get_user_model().objects.count() >= 1


def _import_fingerprint(transaction_id):
    txn = Transaction.objects.get(pk=transaction_id)
    ledger = list(
        txn.cash_ledger_entries.order_by("id").values_list(
            "id", "portfolio_id", "entry_type", "amount", "date", "currency"
        )
    )
    components = list(
        BrokerImportComponent.objects.filter(transaction_id=transaction_id)
        .order_by("id")
        .values_list(
            "id",
            "portfolio_id",
            "provider_reference",
            "component_role",
            "content_digest",
            "source_line",
            "transaction_id",
        )
    )
    return (
        txn.portfolio_id,
        txn.asset_symbol,
        txn.type,
        txn.date,
        txn.quantity,
        txn.price_per_share,
        txn.fees,
        txn.trade_tax,
        tuple(ledger),
        tuple(components),
    )


@pytest.mark.django_db
def test_applied_broker_trade_rejects_generic_edit_and_delete(
    api_client, portfolio, test_user, other_user
):
    _listing()
    _fund(portfolio)
    text = _csv(_buy())
    preview = _preview(
        api_client, text, portfolio.id, [{"isin": ISIN, "asset_symbol": "SAP.DE"}]
    )
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    txn_id = applied.json()["created_transaction_ids"][0]
    before = _import_fingerprint(txn_id)
    other_book = Portfolio.objects.create(
        user=test_user,
        name="Other Book",
        base_currency="EUR",
        is_default=False,
        is_active=True,
        cash_aware_enabled=True,
    )
    edit = api_client.put(
        f"/api/v1/transactions/{txn_id}",
        {
            "asset_symbol": "SAP.DE",
            "date": "2026-03-02",
            "type": "BUY",
            "quantity": "99",
            "price_per_share": "10",
            "fees": "0.50",
            "currency": "EUR",
            "portfolio_id": other_book.id,
        },
        format="json",
    )
    assert edit.status_code == 409
    assert edit.json()["code"] == "broker_import_locked"
    assert "audited correction" in edit.json()["detail"]
    remove = api_client.delete(f"/api/v1/transactions/{txn_id}")
    assert remove.status_code == 409
    assert remove.json()["code"] == "broker_import_locked"
    assert _import_fingerprint(txn_id) == before

    stranger = APIClient()
    stranger.force_authenticate(user=other_user)
    assert stranger.put(
        f"/api/v1/transactions/{txn_id}",
        {
            "asset_symbol": "SAP.DE",
            "date": "2026-03-01",
            "type": "BUY",
            "quantity": "10",
            "price_per_share": "10",
            "fees": "0.50",
            "currency": "EUR",
        },
        format="json",
    ).status_code == 404
    assert stranger.delete(f"/api/v1/transactions/{txn_id}").status_code == 404
    assert _import_fingerprint(txn_id) == before

    replay = _apply(api_client, preview, portfolio.id)
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert replay.json()["created_transaction_ids"] == [txn_id]
    assert Transaction.objects.filter(pk=txn_id).count() == 1
    assert BrokerImportComponent.objects.filter(transaction_id=txn_id).count() == 2
    assert _import_fingerprint(txn_id) == before

    legacy = Portfolio.objects.create(
        user=test_user,
        name="Ordinary Book",
        base_currency="EUR",
        is_default=False,
        is_active=True,
        cash_aware_enabled=False,
    )
    generic = api_client.post(
        f"/api/v1/transactions/import-csv?portfolio_id={legacy.id}",
        {"file": _file(GENERIC + "Buy,01/15/24,AAPL,10,150.00,\n")},
        format="multipart",
    )
    assert generic.status_code == 200
    assert generic.json()["success"] is True
    ordinary = Transaction.objects.get(asset_symbol="AAPL")
    changed = api_client.put(
        f"/api/v1/transactions/{ordinary.id}",
        {
            "asset_symbol": "MSFT",
            "date": "2024-01-15",
            "type": "BUY",
            "quantity": "10",
            "price_per_share": "150",
            "fees": "0",
            "currency": "EUR",
            "portfolio_id": legacy.id,
        },
        format="json",
    )
    assert changed.status_code == 200
    assert changed.json()["asset_symbol"] == "MSFT"
    assert api_client.delete(f"/api/v1/transactions/{ordinary.id}").status_code == 204
    assert not Transaction.objects.filter(pk=ordinary.id).exists()
    assert _import_fingerprint(txn_id) == before


@pytest.mark.django_db
def test_nontrade_cash_posts_net_once_and_keeps_transfer_reviewable(
    api_client, portfolio, test_user, other_user
):
    _listing()
    text = _csv(
        _cash(date="2026-03-01", reference="R-DEP", action="deposit", amount="1.000,00"),
        _buy(date="2026-03-02", reference="R-SHARED", fee="0,50", amount="-100,50"),
        _cash(
            date="2026-03-03",
            reference="R-SHARED",
            action="dividend",
            instrument="stock",
            isin=ISIN,
            description="Example AG",
            amount="10,00",
            tax="2,00",
        ),
        _cash(date="2026-03-04", reference="R-INT", action="interest", amount="1,50"),
        _cash(date="2026-03-05", reference="R-FEE", action="fee", amount="-0,40", fee="0,40"),
        _cash(date="2026-03-06", reference="R-TAX", action="tax", amount="-0,25", tax="0,25"),
        _cash(date="2026-03-07", reference="R-REF", action="tax_refund", amount="0,10", tax="-0,10"),
        _cash(date="2026-03-08", reference="R-OUT", action="transfer_out", amount="-40,00"),
        _cash(date="2026-03-09", reference="R-IN", action="transfer_in", amount="40,00"),
        _cash(date="2026-03-10", reference="R-WD", action="withdrawal", amount="-20,00"),
    )
    selection = [{"isin": ISIN, "asset_symbol": "SAP.DE"}]
    preview = _preview(api_client, text, portfolio.id, selection)
    assert preview.status_code == 200, preview.json()
    body = preview.json()
    assert body["posted"] is False
    assert body["can_apply"] is True
    dividend = next(row for row in body["rows"] if row["action"] == "dividend")
    assert dividend["expected_cash"] == "10.00"
    assert dividend["tax"] == "2.00"
    assert dividend["outcome"] == "new"
    transfer = next(row for row in body["rows"] if row["provider_reference"] == "R-OUT")
    assert transfer["outcome"] == "unmatched"
    assert "not an external deposit" in transfer["reason"]
    assert Transaction.objects.count() == 0
    assert CashLedgerEntry.objects.count() == 0

    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    assert applied.json()["replayed"] is False
    assert len(applied.json()["created_transaction_ids"]) == 1
    assert len(applied.json()["created_ledger_entry_ids"]) == 9
    amounts = {
        (entry.entry_type, entry.amount)
        for entry in CashLedgerEntry.objects.all()
    }
    assert (CashEntryType.CASH_DEPOSIT, Decimal("1000.0000")) in amounts
    assert (CashEntryType.DIVIDEND_CASH, Decimal("10.0000")) in amounts
    assert (CashEntryType.INTEREST, Decimal("1.5000")) in amounts
    assert (CashEntryType.FEE, Decimal("-0.4000")) in amounts
    assert (CashEntryType.TAX, Decimal("-0.2500")) in amounts
    assert (CashEntryType.TAX_RELEASED, Decimal("0.1000")) in amounts
    assert (CashEntryType.TRANSFER_OUT, Decimal("-40.0000")) in amounts
    assert (CashEntryType.TRANSFER_IN, Decimal("40.0000")) in amounts
    assert (CashEntryType.CASH_WITHDRAWAL, Decimal("-20.0000")) in amounts
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.DIVIDEND_CASH).count() == 1
    assert not CashLedgerEntry.objects.filter(
        entry_type=CashEntryType.TAX, amount=Decimal("-2.0000")
    ).exists()
    roles = set(
        BrokerImportComponent.objects.filter(provider_reference="R-SHARED").values_list(
            "component_role", flat=True
        )
    )
    assert roles == {"SECURITY_MOVEMENT", "CASH_SETTLEMENT", "DIVIDEND"}
    external = {
        entry.entry_type
        for entry in CashLedgerEntry.objects.all()
        if is_cash_aware_external_ledger_entry(entry)
    }
    assert external == {CashEntryType.CASH_DEPOSIT, CashEntryType.CASH_WITHDRAWAL}
    report = build_net_contributions_report(
        scope=resolve_portfolio_scope(test_user, portfolio_id=portfolio.id),
        display_currency="EUR",
        user=test_user,
    )
    assert report.gross_contributions == 1000.0
    assert report.gross_withdrawals == 20.0
    assert report.net_contributions == 980.0
    assert BrokerTransferLink.objects.count() == 0

    ledger_count = CashLedgerEntry.objects.count()
    again = _preview(api_client, text, portfolio.id, selection)
    assert {row["outcome"] for row in again.json()["rows"]} <= {"unchanged", "unmatched"}
    assert all(
        row["outcome"] == "unchanged"
        for row in again.json()["rows"]
        if row["provider_reference"] in {"R-OUT", "R-IN"}
    )
    reapplied = _apply(api_client, again, portfolio.id)
    assert reapplied.status_code == 200, reapplied.json()
    assert reapplied.json()["created_transaction_ids"] == []
    assert reapplied.json()["created_ledger_entry_ids"] == []
    assert CashLedgerEntry.objects.count() == ledger_count
    replay = _apply(api_client, preview, portfolio.id)
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert CashLedgerEntry.objects.count() == ledger_count

    out_id = next(
        row["id"] for row in applied.json()["transfer_components"] if row["provider_reference"] == "R-OUT"
    )
    in_id = next(
        row["id"] for row in applied.json()["transfer_components"] if row["provider_reference"] == "R-IN"
    )
    linked = api_client.post(
        LINK,
        {"outgoing_component_id": out_id, "incoming_component_id": in_id},
        format="json",
    )
    assert linked.status_code == 200, linked.json()
    assert linked.json()["posted"] is False
    assert linked.json()["replayed"] is False
    assert linked.json()["created_ledger_entry_ids"] == []
    assert CashLedgerEntry.objects.count() == ledger_count
    second_link = api_client.post(
        LINK,
        {"outgoing_component_id": out_id, "incoming_component_id": in_id},
        format="json",
    )
    assert second_link.status_code == 200
    assert second_link.json()["replayed"] is True
    assert second_link.json()["link_id"] == linked.json()["link_id"]
    assert BrokerTransferLink.objects.count() == 1
    assert is_cash_aware_external_ledger_entry(
        CashLedgerEntry.objects.get(entry_type=CashEntryType.TRANSFER_OUT)
    ) is False

    stranger = APIClient()
    stranger.force_authenticate(user=other_user)
    hidden = stranger.post(
        LINK,
        {"outgoing_component_id": out_id, "incoming_component_id": in_id},
        format="json",
    )
    assert hidden.status_code == 404
    mismatch = api_client.post(
        LINK,
        {"outgoing_component_id": in_id, "incoming_component_id": out_id},
        format="json",
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["code"] == "transfer_role"
    deposit = CashLedgerEntry.objects.get(entry_type=CashEntryType.CASH_DEPOSIT)
    removed = api_client.delete(f"/api/v1/cash/ledger/{deposit.id}")
    assert removed.status_code == 409
    assert "audited correction" in removed.json()["detail"]
    assert CashLedgerEntry.objects.filter(pk=deposit.id).exists()


@pytest.mark.django_db
def test_unknown_cash_classification_blocks_and_amount_is_not_auto_matched(api_client, portfolio):
    blocked = _preview(
        api_client,
        _csv(
            _cash(reference="R-DEP", amount="50,00"),
            _cash(reference="R-BAD", action="spinoff", amount="5,00"),
        ),
        portfolio.id,
    )
    assert blocked.json()["can_apply"] is False
    assert _apply(api_client, blocked, portfolio.id).status_code == 409
    assert CashLedgerEntry.objects.count() == 0

    _fund(portfolio, amount="100")
    paired = _preview(
        api_client,
        _csv(
            _cash(reference="R-A", action="transfer_out", amount="-25,00"),
            _cash(reference="R-B", action="transfer_out", amount="-25,00"),
        ),
        portfolio.id,
    )
    assert paired.json()["can_apply"] is True
    assert all(row["outcome"] == "unmatched" for row in paired.json()["rows"])
    applied = _apply(api_client, paired, portfolio.id)
    assert applied.status_code == 200, applied.json()
    assert BrokerTransferLink.objects.count() == 0
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).count() == 2
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.CASH_WITHDRAWAL).count() == 0

    stale_preview = _preview(
        api_client,
        _csv(_cash(reference="R-LATER", action="interest", amount="1,00")),
        portfolio.id,
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 4, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("5"),
    )
    stale = _apply(api_client, stale_preview, portfolio.id)
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_proposal"
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.INTEREST).exists()


@pytest.mark.django_db
def test_fee_refund_posts_once_and_is_not_a_tax_release_or_deposit(api_client, portfolio, test_user):
    text = _csv(
        _cash(date="2026-03-01", reference="R-DEP", action="deposit", amount="100,00"),
        _cash(date="2026-03-02", reference="R-FEE-BACK", action="fee_refund", amount="1,50", fee="1,50"),
        _cash(date="2026-03-03", reference="R-TAX-BACK", action="tax_refund", amount="0,25", tax="-0,25"),
    )
    preview = _preview(api_client, text, portfolio.id)
    assert preview.status_code == 200, preview.json()
    assert preview.json()["can_apply"] is True
    assert preview.json()["posted"] is False
    fee_row = next(row for row in preview.json()["rows"] if row["provider_reference"] == "R-FEE-BACK")
    assert fee_row["outcome"] == "new"
    assert fee_row["action"] == "fee_refund"
    assert CashLedgerEntry.objects.count() == 0

    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    assert applied.json()["replayed"] is False
    fee_entry = CashLedgerEntry.objects.get(entry_type=CashEntryType.FEE_REFUND)
    tax_entry = CashLedgerEntry.objects.get(entry_type=CashEntryType.TAX_RELEASED)
    assert fee_entry.amount == Decimal("1.5000")
    assert tax_entry.amount == Decimal("0.2500")
    assert BrokerImportComponent.objects.get(ledger_entry=fee_entry).component_role == "FEE_REFUND"
    assert BrokerImportComponent.objects.get(ledger_entry=tax_entry).component_role == "TAX_REFUND"
    assert not BrokerImportComponent.objects.filter(
        ledger_entry=fee_entry, component_role="TAX_REFUND"
    ).exists()

    summary = api_client.get(
        "/api/v1/portfolio/summary",
        {"portfolio_id": portfolio.id, "include_timeseries": "false", "display_currency": "EUR"},
    )
    assert summary.status_code == 200, summary.content
    body = summary.json()
    refunds = next(row for row in body["realized_breakdown"]["lines"] if row["key"] == "refunds")
    assert refunds["net"] == pytest.approx(1.75)
    assert body["realized_pl"] == pytest.approx(1.75)
    assert body["total_pl"] == pytest.approx(body["realized_pl"] + body["unrealized_pl"])
    contributions = api_client.get(
        "/api/v1/portfolio/net-contributions",
        {"portfolio_id": portfolio.id, "display_currency": "EUR"},
    )
    assert contributions.status_code == 200, contributions.content
    assert contributions.json()["net_contributions"] == pytest.approx(100)
    assert body["current_value"] == pytest.approx(101.75)

    again = _preview(api_client, text, portfolio.id)
    assert {row["outcome"] for row in again.json()["rows"]} == {"unchanged"}
    replay = _apply(api_client, preview, portfolio.id)
    assert replay.status_code == 200, replay.json()
    assert replay.json()["replayed"] is True
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.FEE_REFUND).count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.TAX_RELEASED).count() == 1

    negative = _preview(
        api_client,
        _csv(_cash(reference="R-NEG", action="fee_refund", amount="-1,50", fee="1,50")),
        portfolio.id,
    )
    assert negative.json()["can_apply"] is False
    assert negative.json()["rows"][0]["outcome"] == "rejected"
    assert "increase broker cash" in negative.json()["rows"][0]["reason"]
    unknown = _preview(
        api_client,
        _csv(_cash(reference="R-UNKNOWN", action="fee_release", amount="1,50")),
        portfolio.id,
    )
    assert unknown.json()["can_apply"] is False
    assert unknown.json()["rows"][0]["outcome"] == "rejected"
    assert "Unsupported action" in unknown.json()["rows"][0]["reason"]
    positive_fee = _preview(
        api_client,
        _csv(_cash(reference="R-POS-FEE", action="fee", amount="1,50", fee="1,50")),
        portfolio.id,
    )
    assert positive_fee.json()["rows"][0]["outcome"] == "rejected"
    deposit = _preview(
        api_client,
        _csv(_cash(reference="R-ONLY-DEP", action="deposit", amount="4,00")),
        portfolio.id,
    )
    assert deposit.json()["can_apply"] is True
    posted = _apply(api_client, deposit, portfolio.id)
    assert posted.status_code == 200, posted.json()
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.FEE_REFUND).count() == 1
    assert not BrokerImportComponent.objects.filter(
        provider_reference="R-ONLY-DEP", component_role="FEE_REFUND"
    ).exists()


def _cash_aware(user, name):
    return Portfolio.objects.create(
        user=user,
        name=name,
        base_currency="EUR",
        is_default=False,
        is_active=True,
        cash_aware_enabled=True,
    )


@pytest.mark.django_db
def test_unmatched_transfer_list_is_cross_apply_and_owner_scoped(
    api_client, portfolio, test_user, other_user
):
    secret = "HIDDEN-DRAFT-SOURCE"
    draft = _preview(
        api_client,
        _csv(_cash(reference="R-SECRET", action="transfer_out", amount="-1,00", description=secret)),
        portfolio.id,
    )
    assert draft.status_code == 200
    before = api_client.get(TRANSFER_ROWS, {"portfolio_id": portfolio.id})
    assert before.status_code == 200
    assert before.json() == {"rows": []}
    assert secret not in before.content.decode()
    assert BrokerTransferLink.objects.count() == 0
    assert api_client.get(TRANSFER_ROWS).status_code == 400

    _fund(portfolio)
    outgoing = _apply(
        api_client,
        _preview(
            api_client,
            _csv(_cash(date="2026-03-08", reference="R-OUT", action="transfer_out", amount="-40,00")),
            portfolio.id,
        ),
        portfolio.id,
    )
    assert outgoing.status_code == 200, outgoing.json()
    later = _cash_aware(test_user, "Later Broker")
    incoming = _apply(
        api_client,
        _preview(
            api_client,
            _csv(_cash(date="2026-04-02", reference="R-IN", action="transfer_in", amount="40,00")),
            later.id,
        ),
        later.id,
    )
    assert incoming.status_code == 200, incoming.json()
    deposited = _apply(
        api_client,
        _preview(
            api_client,
            _csv(_cash(date="2026-04-03", reference="R-DEP", action="deposit", amount="5,00")),
            portfolio.id,
        ),
        portfolio.id,
    )
    assert deposited.status_code == 200, deposited.json()

    with CaptureQueriesContext(connection) as captured:
        listed = api_client.get(TRANSFER_ROWS, {"portfolio_id": portfolio.id})
    assert listed.status_code == 200, listed.json()
    component_queries = [
        query for query in captured.captured_queries if "broker_import_components" in query["sql"]
    ]
    assert len(component_queries) == 1
    assert "source_text" not in component_queries[0]["sql"]
    rows = listed.json()["rows"]
    assert [row["provider_reference"] for row in rows] == ["R-OUT", "R-IN"]
    assert rows[0]["account"] == portfolio.name
    assert rows[0]["date"] == "2026-03-08"
    assert rows[0]["component_role"] == "TRANSFER_OUT"
    assert rows[0]["amount"].startswith("-40")
    assert rows[0]["currency"] == "EUR"
    assert rows[1]["account"] == "Later Broker"
    assert rows[1]["portfolio_id"] == later.id
    assert rows[1]["component_role"] == "TRANSFER_IN"
    assert rows[1]["amount"].startswith("40")
    allowed = {
        "id",
        "portfolio_id",
        "account",
        "date",
        "provider_reference",
        "component_role",
        "amount",
        "currency",
    }
    assert all(set(row) == allowed for row in rows)
    same_user_other_scope = api_client.get(TRANSFER_ROWS, {"portfolio_id": later.id})
    assert [row["id"] for row in same_user_other_scope.json()["rows"]] == [
        row["id"] for row in rows
    ]

    stranger = APIClient()
    stranger.force_authenticate(user=other_user)
    assert stranger.get(TRANSFER_ROWS, {"portfolio_id": portfolio.id}).status_code == 404
    foreign = _cash_aware(other_user, "Other Broker")
    assert stranger.get(TRANSFER_ROWS, {"portfolio_id": foreign.id}).json() == {"rows": []}
    assert secret not in listed.content.decode()

    cash_count = CashLedgerEntry.objects.count()
    linked = api_client.post(
        LINK,
        {
            "outgoing_component_id": rows[0]["id"],
            "incoming_component_id": rows[1]["id"],
        },
        format="json",
    )
    assert linked.status_code == 200, linked.json()
    assert linked.json()["posted"] is False
    assert CashLedgerEntry.objects.count() == cash_count
    assert api_client.get(TRANSFER_ROWS, {"portfolio_id": portfolio.id}).json() == {"rows": []}


@pytest.mark.django_db
def test_imported_deposit_and_withdrawal_lock_review_before_portfolio(
    monkeypatch, api_client, portfolio
):
    order = []
    calls = []
    real_guard = review_locks.acquire_contribution_review_locks

    def wrapped(**kwargs):
        order.append("review")
        calls.append(kwargs)
        return real_guard(**kwargs)

    monkeypatch.setattr(review_locks, "acquire_contribution_review_locks", wrapped)
    real_lock = Portfolio.objects.select_for_update

    def locked(*args, **kwargs):
        order.append("portfolio")
        return real_lock(*args, **kwargs)

    monkeypatch.setattr(Portfolio.objects, "select_for_update", locked)
    _fund(portfolio, amount="50")
    preview = _preview(
        api_client,
        _csv(
            _cash(date="2026-03-01", reference="R-DEP", action="deposit", amount="10,00"),
            _cash(date="2026-03-02", reference="R-WD", action="withdrawal", amount="-5,00"),
        ),
        portfolio.id,
    )
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    assert order[0] == "review"
    assert order.index("review") < order.index("portfolio")
    assert len(calls) == 1
    assert calls[0]["portfolio_ids"] == [portfolio.id]
    assert calls[0].get("include_bank_accounts", True) is True
    assert CashLedgerEntry.objects.filter(
        entry_type=CashEntryType.CASH_DEPOSIT, amount=Decimal("10.0000")
    ).exists()
    assert CashLedgerEntry.objects.filter(
        entry_type=CashEntryType.CASH_WITHDRAWAL, amount=Decimal("-5.0000")
    ).exists()

    order.clear()
    replay = _apply(api_client, preview, portfolio.id)
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert order == []

    order.clear()
    calls.clear()
    interest = _preview(
        api_client,
        _csv(_cash(date="2026-03-03", reference="R-INT", action="interest", amount="1,00")),
        portfolio.id,
    )
    posted = _apply(api_client, interest, portfolio.id)
    assert posted.status_code == 200, posted.json()
    assert calls == []
    assert "review" not in order
    assert "portfolio" in order
