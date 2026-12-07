"""Native broker splits, receipts, cancellations, and security migration (#91)."""

import io
import json
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import Asset, AssetType
from transactions.models import (
    BrokerImportComponent,
    BrokerSecurityMigration,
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
ISIN = "DE000TEST001"
ISIN_NEW = "DE000TEST002"
HOLDINGS = "/api/v1/portfolio/holdings"


def _file(text):
    payload = io.BytesIO(text.encode("utf-8"))
    payload.name = "broker.csv"
    return payload


def _line(**overrides):
    row = {
        "date": "2026-04-01",
        "status": "executed",
        "reference": "R-ROW",
        "description": "Example AG",
        "instrument": "stock",
        "action": "split",
        "isin": ISIN,
        "quantity": "1",
        "price": "2,00",
        "amount": "0,00",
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


def _csv(*lines):
    return HEADER + "".join(line if line.endswith("\n") else line + "\n" for line in lines)


def _preview(client, text, portfolio_id, selections=None, decisions=None):
    data = {"file": _file(text), "portfolio_id": str(portfolio_id)}
    if selections is not None:
        data["listing_selections"] = json.dumps(selections)
    if decisions is not None:
        data["migration_decisions"] = json.dumps(decisions)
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


def _fund(portfolio, amount="1000"):
    return CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal(amount),
    )


def _listing(symbol, name):
    return Asset.objects.create(
        asset_type=AssetType.STOCK,
        symbol=symbol,
        display_name=name,
        currency="EUR",
        is_active=True,
    )


def _select(*symbols):
    pairs = [(ISIN, "SAP.DE"), (ISIN_NEW, "NEW.DE")]
    return [{"isin": isin, "asset_symbol": symbol} for isin, symbol in pairs if symbol in symbols]


@pytest.fixture
def portfolio(cash_aware_portfolio):
    return cash_aware_portfolio


@pytest.mark.django_db
def test_split_posts_once_and_ignores_reported_cash(api_client, portfolio):
    _listing("SAP.DE", "Other Name")
    text = _csv(_line(amount="25,00", fee="1,00", tax="0,50"))
    preview = _preview(api_client, text, portfolio.id, _select("SAP.DE"))
    assert preview.status_code == 200, preview.json()
    row = preview.json()["rows"][0]
    assert row["source_action"] == "split"
    assert row["expected_cash"] == "0"
    assert preview.json()["can_apply"] is True

    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    assert applied.json()["posted"] is True
    split = Transaction.objects.get()
    assert split.type == TransactionType.STOCK_SPLIT
    assert split.quantity == 0
    assert split.split_from == Decimal("1")
    assert split.split_to == Decimal("2")
    assert CashLedgerEntry.objects.count() == 0
    assert list(split.broker_import_components.values_list("component_role", flat=True)) == ["STOCK_SPLIT"]

    replay = _apply(api_client, preview, portfolio.id)
    assert replay.status_code == 200, replay.json()
    assert replay.json()["replayed"] is True
    assert Transaction.objects.count() == 1

    again = _apply(
        api_client,
        _preview(api_client, text, portfolio.id, _select("SAP.DE")),
        portfolio.id,
    )
    assert again.status_code == 200, again.json()
    assert again.json()["created_transaction_ids"] == []
    assert Transaction.objects.count() == 1


@pytest.mark.django_db
def test_zero_cost_receipt_is_not_a_paid_buy(api_client, portfolio):
    _listing("SAP.DE", "Other Name")
    paid = _preview(
        api_client,
        _csv(_line(action="BUY", reference="R-PAID", quantity="5", price="0,00", amount="0,00")),
        portfolio.id,
        _select("SAP.DE"),
    )
    assert paid.json()["rows"][0]["outcome"] == "rejected"
    assert "price must be greater than 0" in paid.json()["rows"][0]["reason"]

    priced = _preview(
        api_client,
        _csv(_line(action="receipt", reference="R-FEE", quantity="5", price="1,00", amount="5,00")),
        portfolio.id,
        _select("SAP.DE"),
    )
    assert "Use BUY" in priced.json()["rows"][0]["reason"]

    preview = _preview(
        api_client,
        _csv(_line(action="receipt", reference="R-RCPT", quantity="5", price="0,00", amount="50,00")),
        portfolio.id,
        _select("SAP.DE"),
    )
    assert preview.json()["can_apply"] is True
    assert preview.json()["rows"][0]["expected_cash"] == "0"
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    txn = Transaction.objects.get()
    assert txn.type == TransactionType.BUY
    assert txn.quantity == Decimal("5")
    assert txn.price_per_share == 0
    assert txn.fees == 0
    assert CashLedgerEntry.objects.count() == 0
    assert txn.broker_import_components.get().component_role == "ZERO_COST_RECEIPT"


@pytest.mark.django_db
def test_same_file_cancellation_posts_only_the_replacement(api_client, portfolio):
    _listing("SAP.DE", "Other Name")
    _fund(portfolio)
    text = _csv(
        _line(
            date="2026-03-01",
            action="BUY",
            reference="R-BUY",
            quantity="10",
            price="10,00",
            amount="-100,00",
        ),
        _line(date="2026-03-02", action="cancellation", reference="R-BUY", quantity="10", price="10,00"),
        _line(
            date="2026-03-03",
            action="replacement",
            reference="R-NEW",
            quantity="4",
            price="10,00",
            amount="-40,00",
        ),
    )
    preview = _preview(api_client, text, portfolio.id, _select("SAP.DE"))
    assert preview.status_code == 200, preview.json()
    assert preview.json()["can_apply"] is True
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    txn = Transaction.objects.get()
    assert txn.type == TransactionType.BUY
    assert txn.quantity == Decimal("4")
    assert list(
        CashLedgerEntry.objects.order_by("id").values_list("entry_type", "amount")
    ) == [
        (CashEntryType.CASH_DEPOSIT, Decimal("1000")),
        (CashEntryType.BUY_SETTLEMENT, Decimal("-40")),
    ]
    original = BrokerImportComponent.objects.get(
        provider_reference="R-BUY", component_role="SECURITY_MOVEMENT"
    )
    assert original.transaction_id is None
    cancellation = BrokerImportComponent.objects.get(
        provider_reference="R-BUY", component_role="CANCELLATION"
    )
    assert cancellation.transaction_id is None


@pytest.mark.django_db
def test_posted_original_cancellation_changes_nothing(api_client, portfolio):
    _listing("SAP.DE", "Other Name")
    _fund(portfolio)
    posted = _apply(
        api_client,
        _preview(
            api_client,
            _csv(
                _line(
                    date="2026-03-01",
                    action="BUY",
                    reference="R-BUY",
                    quantity="10",
                    price="10,00",
                    amount="-100,00",
                )
            ),
            portfolio.id,
            _select("SAP.DE"),
        ),
        portfolio.id,
    )
    assert posted.status_code == 200, posted.json()
    before = Transaction.objects.count()
    components = BrokerImportComponent.objects.count()
    preview = _preview(
        api_client,
        _csv(_line(action="cancellation", reference="R-BUY")),
        portfolio.id,
        _select("SAP.DE"),
    )
    assert preview.json()["can_apply"] is False
    assert "already posted" in preview.json()["rows"][0]["reason"]
    blocked = _apply(api_client, preview, portfolio.id)
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "blocked"
    assert Transaction.objects.count() == before
    assert BrokerImportComponent.objects.count() == components
    assert Transaction.objects.get().quantity == Decimal("10")


@pytest.mark.django_db
def test_migration_moves_cost_and_units_without_notional_cash(api_client, portfolio):
    _listing("SAP.DE", "Other Name")
    _listing("NEW.DE", "New Name")
    _fund(portfolio)
    buy = _apply(
        api_client,
        _preview(
            api_client,
            _csv(
                _line(
                    date="2026-03-01",
                    action="BUY",
                    reference="R-BUY",
                    quantity="10",
                    price="10,00",
                    amount="-100,00",
                )
            ),
            portfolio.id,
            _select("SAP.DE"),
        ),
        portfolio.id,
    )
    assert buy.status_code == 200, buy.json()
    ledger_before = list(CashLedgerEntry.objects.order_by("id").values_list("id", "amount"))

    text = _csv(
        _line(
            action="migration_delivery",
            reference="R-OUT",
            quantity="-10",
            price="99,00",
            amount="-999,00",
            fee="1,00",
        ),
        _line(
            action="migration_receipt",
            reference="R-IN",
            isin=ISIN_NEW,
            description="New class",
            quantity="10",
            price="99,00",
            amount="999,00",
            fee="1,00",
        ),
    )
    unpaired = _preview(api_client, text, portfolio.id, _select("SAP.DE", "NEW.DE"))
    assert unpaired.json()["can_apply"] is False
    assert all(row["needs_migration_choice"] for row in unpaired.json()["rows"])
    delivery = next(row for row in unpaired.json()["rows"] if row["source_action"] == "migration_delivery")
    receipt = next(row for row in unpaired.json()["rows"] if row["source_action"] == "migration_receipt")
    paired = _preview(
        api_client,
        text,
        portfolio.id,
        _select("SAP.DE", "NEW.DE"),
        [
            {
                "delivery_source_row": delivery["source_row"],
                "receipt_source_row": receipt["source_row"],
            }
        ],
    )
    assert paired.json()["can_apply"] is True, paired.json()
    assert paired.json()["rows"][0]["expected_cash"] == "0"
    applied = _apply(api_client, paired, portfolio.id)
    assert applied.status_code == 200, applied.json()
    assert list(CashLedgerEntry.objects.order_by("id").values_list("id", "amount")) == ledger_before
    assert Transaction.objects.filter(type=TransactionType.SECURITY_DELIVERY).count() == 1
    assert Transaction.objects.filter(type=TransactionType.SECURITY_RECEIPT).count() == 1
    received = Transaction.objects.get(type=TransactionType.SECURITY_RECEIPT)
    assert received.quantity == Decimal("10")
    assert received.price_per_share == Decimal("10")
    assert received.fees == 0
    migration = BrokerSecurityMigration.objects.get()
    assert migration.portfolio_id == portfolio.id
    assert migration.quantity == Decimal("10")
    assert migration.carried_cost == Decimal("100")

    holdings = api_client.get(HOLDINGS, {"portfolio_id": portfolio.id})
    assert holdings.status_code == 200, holdings.json()
    by_symbol = {item["asset_symbol"]: item for item in holdings.json()["holdings"]}
    assert by_symbol["SAP.DE"]["quantity"] == pytest.approx(0)
    assert by_symbol["SAP.DE"]["invested_amount"] == pytest.approx(0)
    assert by_symbol["SAP.DE"]["realized_pl"] == pytest.approx(0)
    assert by_symbol["NEW.DE"]["quantity"] == pytest.approx(10)
    assert by_symbol["NEW.DE"]["invested_amount"] == pytest.approx(100)
    assert by_symbol["NEW.DE"]["realized_pl"] == pytest.approx(0)

    replay = _apply(api_client, paired, portfolio.id)
    assert replay.json()["replayed"] is True
    assert BrokerSecurityMigration.objects.count() == 1
    assert Transaction.objects.filter(type=TransactionType.SECURITY_RECEIPT).count() == 1


@pytest.mark.django_db
def test_migration_rejects_a_bad_pair_and_an_ambiguous_listing(api_client, portfolio):
    first = _listing("SAP.DE", "Other Name")
    second = _listing("SAP.F", "Frankfurt")
    user = portfolio.user
    SecurityListingMapping.objects.create(user=user, isin=ISIN, asset=first)
    SecurityListingMapping.objects.create(user=user, isin=ISIN, asset=second)
    _listing("NEW.DE", "New Name")
    text = _csv(
        _line(action="migration_delivery", reference="R-OUT", quantity="-10"),
        _line(
            action="migration_receipt",
            reference="R-IN",
            isin=ISIN_NEW,
            quantity="10",
            date="2026-03-01",
        ),
    )
    ambiguous = _preview(api_client, text, portfolio.id, _select("NEW.DE"))
    delivery = next(row for row in ambiguous.json()["rows"] if row["source_action"] == "migration_delivery")
    assert delivery["outcome"] == "ambiguous"
    assert ambiguous.json()["can_apply"] is False
    blocked = _apply(api_client, ambiguous, portfolio.id)
    assert blocked.status_code == 409
    assert Transaction.objects.count() == 0

    dated = _preview(
        api_client,
        text,
        portfolio.id,
        [{"isin": ISIN, "asset_symbol": "SAP.DE"}, {"isin": ISIN_NEW, "asset_symbol": "NEW.DE"}],
        [{"delivery_source_row": 2, "receipt_source_row": 3}],
    )
    assert dated.json()["can_apply"] is False
    assert any("on or after" in row["reason"] for row in dated.json()["rows"])


@pytest.mark.django_db
def test_invalid_row_and_oversell_roll_back_the_whole_file(api_client, portfolio):
    _listing("SAP.DE", "Other Name")
    _listing("NEW.DE", "New Name")
    _fund(portfolio)
    mixed = _preview(
        api_client,
        _csv(_line(reference="R-SPLIT"), _line(action="exercise", reference="R-BAD", quantity="1", price="1,00")),
        portfolio.id,
        _select("SAP.DE"),
    )
    assert mixed.json()["can_apply"] is False
    blocked = _apply(api_client, mixed, portfolio.id)
    assert blocked.status_code == 409
    assert Transaction.objects.count() == 0

    text = _csv(
        _line(
            date="2026-03-01",
            action="BUY",
            reference="R-BUY",
            quantity="1",
            price="10,00",
            amount="-10,00",
        ),
        _line(action="migration_delivery", reference="R-OUT", quantity="-5"),
        _line(action="migration_receipt", reference="R-IN", isin=ISIN_NEW, quantity="5"),
    )
    preview = _preview(
        api_client,
        text,
        portfolio.id,
        _select("SAP.DE", "NEW.DE"),
        [{"delivery_source_row": 3, "receipt_source_row": 4}],
    )
    assert preview.json()["can_apply"] is True, preview.json()
    failed = _apply(api_client, preview, portfolio.id)
    assert failed.status_code == 409
    assert failed.json()["code"] == "oversell"
    assert Transaction.objects.count() == 0
    assert CashLedgerEntry.objects.count() == 1


@pytest.mark.django_db
def test_stale_apply_and_other_owner_do_not_post(api_client, portfolio):
    _listing("SAP.DE", "Other Name")
    preview = _preview(api_client, _csv(_line()), portfolio.id, _select("SAP.DE"))
    _fund(portfolio, "1")
    stale = _apply(api_client, preview, portfolio.id)
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_proposal"
    assert Transaction.objects.count() == 0

    other = get_user_model().objects.create_user(username="other-owner", password="synthetic")
    client = APIClient()
    client.force_authenticate(user=other)
    foreign = _preview(client, _csv(_line()), portfolio.id, _select("SAP.DE"))
    assert foreign.status_code == 404
    stolen = client.post(
        APPLY,
        {
            "proposal_id": preview.json()["proposal_id"],
            "portfolio_id": portfolio.id,
            "revision": 1,
        },
        format="json",
    )
    assert stolen.status_code == 404
    assert Transaction.objects.count() == 0


@pytest.mark.django_db
def test_same_file_and_later_file_source_cancellations_post_nothing(api_client, portfolio):
    _listing("SAP.DE", "Other Name")
    _fund(portfolio)
    text = _csv(
        _line(action="split", reference="R-SPLIT"),
        _line(date="2026-04-02", action="cancellation", reference="R-SPLIT"),
    )
    preview = _preview(api_client, text, portfolio.id, _select("SAP.DE"))
    assert preview.json()["can_apply"] is True, preview.json()
    applied = _apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.json()
    assert Transaction.objects.count() == 0
    assert list(CashLedgerEntry.objects.values_list("entry_type", "amount")) == [
        (CashEntryType.CASH_DEPOSIT, Decimal("1000"))
    ]
    original = BrokerImportComponent.objects.get(
        provider_reference="R-SPLIT", component_role="STOCK_SPLIT"
    )
    assert original.transaction_id is None

    later_source = _apply(
        api_client,
        _preview(
            api_client,
            _csv(_line(action="split", reference="R-SPLIT")),
            portfolio.id,
            _select("SAP.DE"),
        ),
        portfolio.id,
    )
    assert later_source.status_code == 200, later_source.json()
    assert later_source.json()["created_transaction_ids"] == []
    later_cancel = _apply(
        api_client,
        _preview(
            api_client,
            _csv(_line(date="2026-04-02", action="cancellation", reference="R-SPLIT")),
            portfolio.id,
        ),
        portfolio.id,
    )
    assert later_cancel.status_code == 200, later_cancel.json()
    assert Transaction.objects.filter(type=TransactionType.SELL).count() == 0
    assert Transaction.objects.count() == 0
    assert CashLedgerEntry.objects.count() == 1


@pytest.mark.django_db
def test_already_applied_cancellation_does_not_create_an_offsetting_sell(api_client, portfolio):
    _listing("SAP.DE", "Other Name")
    _fund(portfolio)
    posted = _apply(
        api_client,
        _preview(
            api_client,
            _csv(
                _line(
                    date="2026-03-01",
                    action="BUY",
                    reference="R-BUY",
                    quantity="10",
                    price="10,00",
                    amount="-100,00",
                )
            ),
            portfolio.id,
            _select("SAP.DE"),
        ),
        portfolio.id,
    )
    assert posted.status_code == 200, posted.json()
    cash_before = list(CashLedgerEntry.objects.order_by("id").values_list("id", "amount"))
    later = _preview(
        api_client,
        _csv(
            _line(action="cancellation", reference="R-BUY"),
            _line(
                date="2026-04-02",
                action="SELL",
                reference="R-SELL",
                quantity="10",
                price="10,00",
                amount="100,00",
            ),
        ),
        portfolio.id,
        _select("SAP.DE"),
    )
    assert later.json()["can_apply"] is False
    blocked = _apply(api_client, later, portfolio.id)
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "blocked"
    assert list(Transaction.objects.values_list("type", "quantity")) == [
        (TransactionType.BUY, Decimal("10"))
    ]
    assert list(CashLedgerEntry.objects.order_by("id").values_list("id", "amount")) == cash_before


@pytest.mark.django_db
def test_typed_migration_names_are_not_a_public_broker_action(api_client, portfolio):
    _listing("SAP.DE", "Other Name")
    _fund(portfolio)
    preview = _preview(
        api_client,
        _csv(
            _line(action="SECURITY_DELIVERY", reference="R-TYPE", quantity="-10", price="10,00")
        ),
        portfolio.id,
        _select("SAP.DE"),
    )
    assert preview.json()["can_apply"] is False
    assert "Unsupported action" in preview.json()["rows"][0]["reason"]
    blocked = _apply(api_client, preview, portfolio.id)
    assert blocked.status_code == 409
    assert Transaction.objects.count() == 0
    assert CashLedgerEntry.objects.count() == 1


@pytest.mark.django_db
def test_public_update_cannot_unpair_or_offset_a_posted_migration(api_client, portfolio):
    _listing("SAP.DE", "Other Name")
    _listing("NEW.DE", "New Name")
    _fund(portfolio)
    buy = _apply(
        api_client,
        _preview(
            api_client,
            _csv(
                _line(
                    date="2026-03-01",
                    action="BUY",
                    reference="R-BUY",
                    quantity="10",
                    price="10,00",
                    amount="-100,00",
                )
            ),
            portfolio.id,
            _select("SAP.DE"),
        ),
        portfolio.id,
    )
    assert buy.status_code == 200, buy.json()
    text = _csv(
        _line(action="migration_delivery", reference="R-OUT", quantity="-10"),
        _line(
            action="migration_receipt",
            reference="R-IN",
            isin=ISIN_NEW,
            description="New class",
            quantity="10",
        ),
    )
    unpaired = _preview(api_client, text, portfolio.id, _select("SAP.DE", "NEW.DE"))
    delivery = next(row for row in unpaired.json()["rows"] if row["source_action"] == "migration_delivery")
    receipt = next(row for row in unpaired.json()["rows"] if row["source_action"] == "migration_receipt")
    paired = _preview(
        api_client,
        text,
        portfolio.id,
        _select("SAP.DE", "NEW.DE"),
        [{"delivery_source_row": delivery["source_row"], "receipt_source_row": receipt["source_row"]}],
    )
    applied = _apply(api_client, paired, portfolio.id)
    assert applied.status_code == 200, applied.json()
    received = Transaction.objects.get(type=TransactionType.SECURITY_RECEIPT)
    cash_before = list(CashLedgerEntry.objects.order_by("id").values_list("id", "amount"))
    cost_before = received.price_per_share

    edited = api_client.put(
        f"/api/v1/transactions/{received.id}",
        {
            "asset_symbol": "NEW.DE",
            "date": "2026-04-01",
            "type": "SECURITY_RECEIPT",
            "quantity": "10",
            "price_per_share": "50",
            "fees": "0",
            "currency": "EUR",
            "portfolio_id": portfolio.id,
        },
        format="json",
    )
    assert edited.status_code == 400
    assert edited.json()["code"] == "security_migration_import_only"
    removed = api_client.delete(f"/api/v1/transactions/{received.id}")
    assert removed.status_code == 409
    assert removed.json()["code"] == "broker_import_locked"
    rewritten = api_client.put(
        f"/api/v1/transactions/{received.id}",
        {
            "asset_symbol": "NEW.DE",
            "date": "2026-04-01",
            "type": "SELL",
            "quantity": "10",
            "price_per_share": "50",
            "fees": "0",
            "currency": "EUR",
            "portfolio_id": portfolio.id,
        },
        format="json",
    )
    assert rewritten.status_code == 409
    assert rewritten.json()["code"] == "broker_import_locked"

    other = get_user_model().objects.create_user(username="migration-other", password="synthetic")
    client = APIClient()
    client.force_authenticate(user=other)
    foreign = client.put(
        f"/api/v1/transactions/{received.id}",
        {
            "asset_symbol": "NEW.DE",
            "date": "2026-04-01",
            "type": "SECURITY_RECEIPT",
            "quantity": "1",
            "price_per_share": "1",
            "fees": "0",
            "currency": "EUR",
        },
        format="json",
    )
    assert foreign.status_code == 400
    assert foreign.json()["code"] == "security_migration_import_only"

    later = _preview(
        api_client,
        _csv(
            _line(action="cancellation", reference="R-OUT"),
            _line(
                date="2026-04-03",
                action="SELL",
                reference="R-OFFSET",
                isin=ISIN_NEW,
                description="New class",
                quantity="10",
                price="50,00",
                amount="500,00",
            ),
        ),
        portfolio.id,
        _select("NEW.DE"),
    )
    assert later.json()["can_apply"] is False
    blocked = _apply(api_client, later, portfolio.id)
    assert blocked.status_code == 409
    received.refresh_from_db()
    assert received.price_per_share == cost_before
    assert received.quantity == Decimal("10")
    assert Transaction.objects.filter(type=TransactionType.SELL).count() == 0
    assert list(CashLedgerEntry.objects.order_by("id").values_list("id", "amount")) == cash_before
    assert BrokerSecurityMigration.objects.get().carried_cost == Decimal("100")


@pytest.mark.django_db
def test_cancellation_without_an_original_is_rejected(api_client, portfolio):
    preview = _preview(
        api_client,
        _csv(_line(action="cancellation", reference="R-MISSING")),
        portfolio.id,
    )
    assert preview.json()["rows"][0]["outcome"] == "rejected"
    assert "original event" in preview.json()["rows"][0]["reason"]
    assert _apply(api_client, preview, portfolio.id).status_code == 409
    assert BrokerImportComponent.objects.count() == 0
