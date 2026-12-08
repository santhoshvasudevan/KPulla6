"""Cash-4A — cash-aware BUY/SELL settlement on asset transactions."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from tests.conftest import cached_mf_nav, historical_mf_transaction

from cash.models import CashEntryType, CashLedgerEntry
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from transactions.models import MutualFundTransactionDetail, Transaction, TransactionType


def _stock_payload(**overrides):
    base = {
        "asset_symbol": "AAPL",
        "date": "2026-06-01",
        "type": "BUY",
        "quantity": "10",
        "price_per_share": "100",
        "currency": "EUR",
        "fees": "5",
    }
    base.update(overrides)
    return base


def _mf_payload(**overrides):
    base = {
        "asset_type": "MUTUAL_FUND",
        "scheme_code": "120503",
        "scheme_name": "Test Fund",
        "folio_number": "F1",
        "type": "BUY",
        "investment_date": "2026-03-10",
        "nav_date": "2026-03-15",
        "nav": "42.5",
        "units_allotted": "100",
        "paid_value": "4255.00",
        "market_value": "4250.00",
        "currency": "INR",
    }
    base.update(overrides)
    return base


def _enable_cash_aware(portfolio: Portfolio) -> Portfolio:
    portfolio.cash_aware_enabled = True
    portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
    return portfolio


def _legacy_portfolio(test_user) -> Portfolio:
    """Simulate a pre–Cash-4A.1 portfolio row (cash_aware_enabled=false)."""
    portfolio = ensure_default_portfolio(test_user)
    if portfolio.cash_aware_enabled:
        portfolio.cash_aware_enabled = False
        portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
    return portfolio


def _deposit(portfolio: Portfolio, *, day: str, amount: str, currency: str = "EUR"):
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date.fromisoformat(day),
        currency=currency,
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal(amount),
    )


def _split_payload(portfolio_id: int, **overrides):
    base = {
        "portfolio_id": portfolio_id,
        "asset_symbol": "AAPL",
        "date": "2026-06-01",
        "type": "STOCK_SPLIT",
        "currency": "EUR",
        "split_from": "1",
        "split_to": "2",
    }
    base.update(overrides)
    return base


@pytest.mark.django_db
def test_legacy_buy_creates_no_settlement(api_client, seeded, test_user):
    portfolio = _legacy_portfolio(test_user)
    assert portfolio.cash_aware_enabled is False
    response = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 201
    txn_id = response.json()["id"]
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=txn_id).exists()


@pytest.mark.django_db
def test_legacy_sell_creates_no_settlement(api_client, seeded, test_user):
    portfolio = _legacy_portfolio(test_user)
    response = api_client.post(
        "/api/v1/transactions",
        _stock_payload(type="SELL", portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 201
    assert not CashLedgerEntry.objects.filter(
        linked_transaction_id=response.json()["id"]
    ).exists()


@pytest.mark.django_db
def test_cash_aware_buy_creates_settlement(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="2000")
    response = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 201
    txn_id = response.json()["id"]
    entry = CashLedgerEntry.objects.get(linked_transaction_id=txn_id)
    assert entry.entry_type == CashEntryType.BUY_SETTLEMENT
    assert entry.amount == Decimal("-1005")
    assert entry.date == date(2026, 6, 1)
    assert entry.currency == "EUR"
    assert "AAPL" in entry.note


@pytest.mark.django_db
def test_cash_aware_zero_cost_buy_creates_no_settlement(api_client, seeded, test_user):
    """Spin-off / bonus receipts at price 0 and fees 0 do not write a zero cash row."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    response = api_client.post(
        "/api/v1/transactions",
        _stock_payload(
            portfolio_id=portfolio.id,
            asset_symbol="MBGL",
            quantity="25",
            price_per_share="0",
            fees="0",
        ),
        format="json",
    )
    assert response.status_code == 201
    data = response.json()
    assert data["asset_symbol"] == "MBGL"
    assert data["quantity"] == 25.0
    assert data["price_per_share"] == 0.0
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=data["id"]).exists()
    from diagnostics.settlement_integrity import check_settlement_integrity

    issues = check_settlement_integrity([portfolio])
    assert not any(issue.transaction_id == data["id"] for issue in issues)


@pytest.mark.django_db
def test_cash_aware_zero_price_buy_with_fees_settles_fees(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="10")
    response = api_client.post(
        "/api/v1/transactions",
        _stock_payload(
            portfolio_id=portfolio.id,
            asset_symbol="MBGL",
            quantity="25",
            price_per_share="0",
            fees="2",
        ),
        format="json",
    )
    assert response.status_code == 201
    entry = CashLedgerEntry.objects.get(linked_transaction_id=response.json()["id"])
    assert entry.entry_type == CashEntryType.BUY_SETTLEMENT
    assert entry.amount == Decimal("-2")


@pytest.mark.django_db
def test_cash_aware_buy_insufficient_cash(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="500")
    response = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 400
    data = response.json()
    assert data["detail"] == "Insufficient cash balance for purchase."
    assert data["required"] == 1005.0
    assert data["available"] == 500.0
    assert data["shortfall"] == 505.0
    assert data["currency"] == "EUR"
    assert Transaction.objects.filter(asset_symbol="AAPL").count() == 0
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).count() == 0


@pytest.mark.django_db
def test_cash_aware_sell_creates_settlement(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    response = api_client.post(
        "/api/v1/transactions",
        _stock_payload(type="SELL", portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 201
    entry = CashLedgerEntry.objects.get(
        linked_transaction_id=response.json()["id"]
    )
    assert entry.entry_type == CashEntryType.SELL_SETTLEMENT
    assert entry.amount == Decimal("995")


@pytest.mark.django_db
def test_cash_aware_sell_rejects_non_positive_proceeds(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    response = api_client.post(
        "/api/v1/transactions",
        _stock_payload(
            type="SELL",
            quantity="10",
            price_per_share="1",
            fees="20",
            portfolio_id=portfolio.id,
        ),
        format="json",
    )
    assert response.status_code == 400
    assert "proceeds" in response.json()["detail"].lower()


@pytest.mark.django_db
def test_cash_aware_stock_split_no_settlement(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    response = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-01",
            "type": "STOCK_SPLIT",
            "currency": "EUR",
            "split_from": "1",
            "split_to": "2",
        },
        format="json",
    )
    assert response.status_code == 201
    assert not CashLedgerEntry.objects.filter(
        linked_transaction_id=response.json()["id"]
    ).exists()


@pytest.mark.django_db
def test_cash_aware_buy_update_changes_settlement(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="5000")
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id, quantity="5"),
        format="json",
    ).json()
    entry = CashLedgerEntry.objects.get(linked_transaction_id=created["id"])
    assert entry.amount == Decimal("-505")

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(portfolio_id=portfolio.id, quantity="8"),
        format="json",
    )
    assert response.status_code == 200
    entry.refresh_from_db()
    assert entry.amount == Decimal("-805")


@pytest.mark.django_db
def test_cash_aware_buy_update_blocked_insufficient(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="2000")
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id, quantity="5"),
        format="json",
    ).json()

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(portfolio_id=portfolio.id, quantity="25"),
        format="json",
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Insufficient cash balance for purchase."
    entry = CashLedgerEntry.objects.get(linked_transaction_id=created["id"])
    assert entry.amount == Decimal("-505")


@pytest.mark.django_db
def test_cash_aware_delete_buy_removes_settlement(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="2000")
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    ).json()
    entry_id = CashLedgerEntry.objects.get(linked_transaction_id=created["id"]).id

    response = api_client.delete(f"/api/v1/transactions/{created['id']}")
    assert response.status_code == 204
    assert not Transaction.objects.filter(pk=created["id"]).exists()
    assert not CashLedgerEntry.objects.filter(pk=entry_id).exists()


@pytest.mark.django_db
def test_cash_aware_delete_sell_blocked_when_later_negative(
    api_client, seeded, test_user
):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-06-01", amount="1000")
    sell = api_client.post(
        "/api/v1/transactions",
        _stock_payload(
            type="SELL",
            date="2026-06-05",
            quantity="10",
            price_per_share="100",
            fees="0",
            portfolio_id=portfolio.id,
        ),
        format="json",
    ).json()
    api_client.post(
        "/api/v1/transactions",
        _stock_payload(
            date="2026-06-10",
            quantity="15",
            price_per_share="100",
            fees="0",
            portfolio_id=portfolio.id,
        ),
        format="json",
    )

    response = api_client.delete(f"/api/v1/transactions/{sell['id']}")
    assert response.status_code == 409
    data = response.json()
    assert "negative" in data["detail"].lower()
    assert data["currency"] == "EUR"
    assert data["earliest_negative_date"]
    assert data["lowest_balance"] < 0
    assert isinstance(data["affected_entries"], list)
    assert len(data["affected_entries"]) >= 1
    assert Transaction.objects.filter(pk=sell["id"]).exists()


@pytest.mark.django_db
def test_cash_aware_mf_buy_settlement(api_client, seeded, test_user):
    cached_mf_nav("120503", "2026-03-15", "42.5")
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-03-01", amount="10000", currency="INR")
    response = api_client.post(
        "/api/v1/transactions",
        _mf_payload(portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 201
    entry = CashLedgerEntry.objects.get(
        linked_transaction_id=response.json()["id"]
    )
    assert entry.entry_type == CashEntryType.BUY_SETTLEMENT
    assert entry.amount == Decimal("-4255")
    assert entry.date == date(2026, 3, 10)
    assert entry.currency == "INR"


@pytest.mark.django_db
def test_cash_aware_mf_buy_insufficient_inr(api_client, seeded, test_user):
    cached_mf_nav("120503", "2026-03-15", "42.5")
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-03-01", amount="1000", currency="INR")
    response = api_client.post(
        "/api/v1/transactions",
        _mf_payload(portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 400
    assert response.json()["currency"] == "INR"
    assert not MutualFundTransactionDetail.objects.filter(
        transaction__asset_symbol="120503"
    ).exists()


@pytest.mark.django_db
def test_cash_aware_mf_sell_settlement_uses_paid_value(api_client, seeded, test_user):
    cached_mf_nav("120503", "2026-03-15", "42.5")
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    historical_mf_transaction(portfolio, _mf_payload(units_allotted="100"))
    response = api_client.post(
        "/api/v1/transactions",
        _mf_payload(type="SELL", paid_value="5000.00", portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 201
    entry = CashLedgerEntry.objects.get(
        linked_transaction_id=response.json()["id"]
    )
    assert entry.entry_type == CashEntryType.SELL_SETTLEMENT
    assert entry.amount == Decimal("5000")
    assert entry.date == date(2026, 3, 10)


@pytest.mark.django_db
def test_legacy_mf_buy_no_settlement(api_client, seeded, test_user):
    cached_mf_nav("120503", "2026-03-15", "42.5")
    portfolio = _legacy_portfolio(test_user)
    assert portfolio.cash_aware_enabled is False
    response = api_client.post(
        "/api/v1/transactions",
        _mf_payload(portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 201
    assert not CashLedgerEntry.objects.filter(
        linked_transaction_id=response.json()["id"]
    ).exists()


@pytest.mark.django_db
def test_linked_settlement_not_manually_editable(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="5000")
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    ).json()
    entry = CashLedgerEntry.objects.get(linked_transaction_id=created["id"])
    response = api_client.put(
        f"/api/v1/cash/ledger/{entry.id}",
        {
            "date": "2026-06-02",
            "currency": "EUR",
            "amount": "100",
            "note": "",
            "source_of_funds": "",
        },
        format="json",
    )
    assert response.status_code == 409


def _balances_by_currency(api_client, portfolio: Portfolio) -> dict[str, float]:
    response = api_client.get(
        "/api/v1/cash/balances", {"portfolio_id": portfolio.id}
    )
    assert response.status_code == 200
    return {
        row["currency"]: row["balance"]
        for row in response.json()["balances"]
    }


@pytest.mark.django_db
def test_cash_aware_eur_buy_ignores_usd_only_deposit(api_client, seeded, test_user):
    """Same-currency enforcement: USD cash does not fund a EUR stock BUY."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="50000", currency="USD")
    response = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 400
    data = response.json()
    assert data["detail"] == "Insufficient cash balance for purchase."
    assert data["required"] == 1005.0
    assert data["available"] == 0.0
    assert data["shortfall"] == 1005.0
    assert data["currency"] == "EUR"
    assert Transaction.objects.filter(asset_symbol="AAPL").count() == 0
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).count() == 0
    balances = _balances_by_currency(api_client, portfolio)
    assert balances.get("USD") == 50000.0
    assert balances.get("EUR") is None


@pytest.mark.django_db
def test_cash_aware_eur_buy_uses_partial_eur_only(api_client, seeded, test_user):
    """EUR BUY considers EUR ledger only; USD balance is ignored for sufficiency."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="50000", currency="USD")
    _deposit(portfolio, day="2026-05-02", amount="500", currency="EUR")
    response = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 400
    data = response.json()
    assert data["currency"] == "EUR"
    assert data["required"] == 1005.0
    assert data["available"] == 500.0
    assert data["shortfall"] == 505.0
    assert Transaction.objects.filter(asset_symbol="AAPL").count() == 0
    balances = _balances_by_currency(api_client, portfolio)
    assert balances.get("USD") == 50000.0
    assert balances.get("EUR") == 500.0


@pytest.mark.django_db
def test_cash_aware_eur_buy_succeeds_usd_unchanged(api_client, seeded, test_user):
    """Sufficient EUR funds BUY; USD balance is not consumed or altered."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="25000", currency="USD")
    _deposit(portfolio, day="2026-05-02", amount="2000", currency="EUR")
    response = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 201
    txn_id = response.json()["id"]
    entry = CashLedgerEntry.objects.get(linked_transaction_id=txn_id)
    assert entry.entry_type == CashEntryType.BUY_SETTLEMENT
    assert entry.currency == "EUR"
    assert entry.amount == Decimal("-1005")
    balances = _balances_by_currency(api_client, portfolio)
    assert balances.get("USD") == 25000.0
    assert balances.get("EUR") == 995.0


# --- TXN-AUDIT-1: cash-aware edit/delete regression ---


@pytest.mark.django_db
def test_cash_aware_buy_update_settlement_and_balance_reflect_qty_price_fees(
    api_client, seeded, test_user
):
    """PUT BUY increases qty/price/fees → settlement amount and cash balance update."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="5000")
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id, quantity="5", fees="5"),
        format="json",
    ).json()
    entry = CashLedgerEntry.objects.get(linked_transaction_id=created["id"])
    assert entry.amount == Decimal("-505")
    assert _balances_by_currency(api_client, portfolio)["EUR"] == 4495.0

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(
            portfolio_id=portfolio.id,
            quantity="8",
            price_per_share="100",
            fees="10",
        ),
        format="json",
    )
    assert response.status_code == 200
    entry.refresh_from_db()
    assert entry.amount == Decimal("-810")  # 8×100 + 10
    assert _balances_by_currency(api_client, portfolio)["EUR"] == 4190.0


@pytest.mark.django_db
def test_cash_aware_buy_to_sell_morphs_settlement(api_client, seeded, test_user):
    """PUT BUY → SELL morphs linked row; proceeds positive."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="5000")
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    ).json()
    entry = CashLedgerEntry.objects.get(linked_transaction_id=created["id"])
    assert entry.entry_type == CashEntryType.BUY_SETTLEMENT
    entry_id = entry.id

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(type="SELL", portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 200
    entry = CashLedgerEntry.objects.get(pk=entry_id)
    assert entry.entry_type == CashEntryType.SELL_SETTLEMENT
    assert entry.amount == Decimal("995")  # 10×100 − 5 fees
    assert entry.linked_transaction_id == created["id"]


@pytest.mark.django_db
def test_cash_aware_buy_to_sell_rejects_non_positive_proceeds(
    api_client, seeded, test_user
):
    """PUT BUY → SELL blocked when proceeds ≤ 0 after fees."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="5000")
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    ).json()

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(
            type="SELL",
            quantity="10",
            price_per_share="1",
            fees="20",
            portfolio_id=portfolio.id,
        ),
        format="json",
    )
    assert response.status_code == 400
    assert "proceeds" in response.json()["detail"].lower()
    entry = CashLedgerEntry.objects.get(linked_transaction_id=created["id"])
    assert entry.entry_type == CashEntryType.BUY_SETTLEMENT


@pytest.mark.django_db
def test_cash_aware_buy_to_stock_split_removes_settlement(
    api_client, seeded, test_user
):
    """PUT BUY → STOCK_SPLIT removes linked settlement; no orphan ledger row."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="5000")
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    ).json()
    assert CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _split_payload(portfolio.id),
        format="json",
    )
    assert response.status_code == 200
    assert response.json()["type"] == "STOCK_SPLIT"
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()


@pytest.mark.django_db
def test_cash_aware_stock_split_to_buy_creates_settlement_when_funded(
    api_client, seeded, test_user
):
    """PUT STOCK_SPLIT → BUY creates BUY_SETTLEMENT when cash is sufficient."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="5000")
    created = api_client.post(
        "/api/v1/transactions",
        _split_payload(portfolio.id),
        format="json",
    ).json()
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 200
    entry = CashLedgerEntry.objects.get(linked_transaction_id=created["id"])
    assert entry.entry_type == CashEntryType.BUY_SETTLEMENT
    assert entry.amount == Decimal("-1005")


@pytest.mark.django_db
def test_cash_aware_stock_split_to_buy_blocked_insufficient_cash(
    api_client, seeded, test_user
):
    """PUT STOCK_SPLIT → BUY blocked when ledger cash cannot fund settlement."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="500")
    created = api_client.post(
        "/api/v1/transactions",
        _split_payload(portfolio.id),
        format="json",
    ).json()

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Insufficient cash balance for purchase."
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()


@pytest.mark.django_db
def test_cash_aware_buy_update_moves_settlement_date(api_client, seeded, test_user):
    """PUT changes transaction date → settlement date follows."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="5000")
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id, date="2026-06-10"),
        format="json",
    ).json()
    entry = CashLedgerEntry.objects.get(linked_transaction_id=created["id"])
    assert entry.date == date(2026, 6, 10)

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(portfolio_id=portfolio.id, date="2026-06-05"),
        format="json",
    )
    assert response.status_code == 200
    entry.refresh_from_db()
    assert entry.date == date(2026, 6, 5)


@pytest.mark.django_db
def test_cash_aware_buy_update_date_blocked_when_insufficient_on_new_date(
    api_client, seeded, test_user
):
    """PUT moves BUY earlier than deposit → blocked for insufficient cash on new date."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-06-15", amount="2000")
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id, date="2026-06-20"),
        format="json",
    ).json()

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(portfolio_id=portfolio.id, date="2026-06-10"),
        format="json",
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Insufficient cash balance for purchase."
    entry = CashLedgerEntry.objects.get(linked_transaction_id=created["id"])
    assert entry.date == date(2026, 6, 20)


@pytest.mark.django_db
def test_cash_aware_mf_buy_update_increases_paid_value_settlement(
    api_client, seeded, test_user
):
    cached_mf_nav("120503", "2026-03-15", "42.5")
    """PUT MF BUY increases paid_value → BUY_SETTLEMENT updates; date = investment_date."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-03-01", amount="10000", currency="INR")
    created = api_client.post(
        "/api/v1/transactions",
        _mf_payload(portfolio_id=portfolio.id, paid_value="4255.00"),
        format="json",
    ).json()
    entry = CashLedgerEntry.objects.get(linked_transaction_id=created["id"])
    assert entry.amount == Decimal("-4255")
    assert entry.date == date(2026, 3, 10)

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _mf_payload(
            portfolio_id=portfolio.id,
            paid_value="5000.00",
            market_value="4995.00",
            investment_date="2026-03-12",
        ),
        format="json",
    )
    assert response.status_code == 200
    entry.refresh_from_db()
    assert entry.amount == Decimal("-5000")
    assert entry.date == date(2026, 3, 12)


@pytest.mark.django_db
def test_cash_aware_mf_buy_update_blocked_insufficient_inr(
    api_client, seeded, test_user
):
    cached_mf_nav("120503", "2026-03-15", "42.5")
    """PUT MF BUY blocked when increased paid_value exceeds INR cash."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-03-01", amount="10000", currency="INR")
    created = api_client.post(
        "/api/v1/transactions",
        _mf_payload(portfolio_id=portfolio.id),
        format="json",
    ).json()

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _mf_payload(portfolio_id=portfolio.id, paid_value="15000.00", market_value="14995.00"),
        format="json",
    )
    assert response.status_code == 400
    assert response.json()["currency"] == "INR"
    entry = CashLedgerEntry.objects.get(linked_transaction_id=created["id"])
    assert entry.amount == Decimal("-4255")


@pytest.mark.django_db
def test_cash_aware_mf_delete_buy_removes_settlement(api_client, seeded, test_user):
    cached_mf_nav("120503", "2026-03-15", "42.5")
    """DELETE MF BUY removes linked BUY_SETTLEMENT atomically."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-03-01", amount="10000", currency="INR")
    created = api_client.post(
        "/api/v1/transactions",
        _mf_payload(portfolio_id=portfolio.id),
        format="json",
    ).json()
    entry_id = CashLedgerEntry.objects.get(linked_transaction_id=created["id"]).id

    response = api_client.delete(f"/api/v1/transactions/{created['id']}")
    assert response.status_code == 204
    assert not Transaction.objects.filter(pk=created["id"]).exists()
    assert not MutualFundTransactionDetail.objects.filter(
        transaction_id=created["id"]
    ).exists()
    assert not CashLedgerEntry.objects.filter(pk=entry_id).exists()


@pytest.mark.django_db
def test_cash_aware_mf_delete_sell_blocked_when_later_negative(
    api_client, seeded, test_user
):
    cached_mf_nav("120503", "2026-03-15", "42.5")
    cached_mf_nav("120503", "2026-03-25", "42.5")
    """DELETE MF SELL blocked when proceeds funded a later MF BUY."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    historical_mf_transaction(
        portfolio,
        _mf_payload(units_allotted="100", investment_date="2026-03-01", nav_date="2026-03-01"),
    )
    sell = api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            type="SELL",
            paid_value="8000.00",
            portfolio_id=portfolio.id,
        ),
        format="json",
    ).json()
    api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            portfolio_id=portfolio.id,
            paid_value="7500.00",
            market_value="7495.00",
            investment_date="2026-03-20",
            nav_date="2026-03-25",
        ),
        format="json",
    )

    response = api_client.delete(f"/api/v1/transactions/{sell['id']}")
    assert response.status_code == 409
    data = response.json()
    assert "negative" in data["detail"].lower()
    assert data["currency"] == "INR"
    assert data["earliest_negative_date"]
    assert data["lowest_balance"] < 0
    assert isinstance(data["affected_entries"], list)
    assert Transaction.objects.filter(pk=sell["id"]).exists()
    assert CashLedgerEntry.objects.filter(linked_transaction_id=sell["id"]).exists()


@pytest.mark.django_db
def test_cash_aware_put_sell_to_buy_returns_structured_future_impact(
    api_client, seeded, test_user
):
    """PUT SELL → BUY blocked when removing SELL proceeds breaks later BUY funding."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-06-01", amount="1000")
    sell = api_client.post(
        "/api/v1/transactions",
        _stock_payload(
            type="SELL",
            date="2026-06-05",
            quantity="10",
            price_per_share="100",
            fees="0",
            portfolio_id=portfolio.id,
        ),
        format="json",
    ).json()
    api_client.post(
        "/api/v1/transactions",
        _stock_payload(
            date="2026-06-10",
            quantity="15",
            price_per_share="100",
            fees="0",
            portfolio_id=portfolio.id,
        ),
        format="json",
    )

    response = api_client.put(
        f"/api/v1/transactions/{sell['id']}",
        _stock_payload(
            type="BUY",
            date="2026-06-05",
            quantity="10",
            price_per_share="100",
            fees="0",
            portfolio_id=portfolio.id,
        ),
        format="json",
    )
    assert response.status_code == 409
    data = response.json()
    assert "transaction change" in data["detail"].lower()
    assert data["currency"] == "EUR"
    assert data["earliest_negative_date"]
    assert data["lowest_balance"] < 0
    assert isinstance(data["affected_entries"], list)
    entry = CashLedgerEntry.objects.get(linked_transaction_id=sell["id"])
    assert entry.entry_type == CashEntryType.SELL_SETTLEMENT


@pytest.mark.django_db
def test_cash_aware_put_sell_to_stock_split_returns_structured_future_impact(
    api_client, seeded, test_user
):
    """PUT SELL → STOCK_SPLIT blocked when SELL proceeds funded a later BUY."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-06-01", amount="1000")
    sell = api_client.post(
        "/api/v1/transactions",
        _stock_payload(
            type="SELL",
            date="2026-06-05",
            quantity="10",
            price_per_share="100",
            fees="0",
            portfolio_id=portfolio.id,
        ),
        format="json",
    ).json()
    api_client.post(
        "/api/v1/transactions",
        _stock_payload(
            date="2026-06-10",
            quantity="15",
            price_per_share="100",
            fees="0",
            portfolio_id=portfolio.id,
        ),
        format="json",
    )

    response = api_client.put(
        f"/api/v1/transactions/{sell['id']}",
        _split_payload(portfolio.id, date="2026-06-05"),
        format="json",
    )
    assert response.status_code == 409
    data = response.json()
    assert data["currency"] == "EUR"
    assert data["earliest_negative_date"]
    assert data["lowest_balance"] < 0
    assert isinstance(data["affected_entries"], list)
    assert CashLedgerEntry.objects.filter(linked_transaction_id=sell["id"]).exists()


@pytest.mark.django_db
def test_cash_aware_buy_update_insufficient_still_returns_shortfall_payload(
    api_client, seeded, test_user
):
    """Insufficient BUY edit keeps required/available/shortfall — not future-impact."""
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-05-01", amount="2000")
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id, quantity="5"),
        format="json",
    ).json()

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(portfolio_id=portfolio.id, quantity="25"),
        format="json",
    )
    assert response.status_code == 400
    data = response.json()
    assert data["detail"] == "Insufficient cash balance for purchase."
    assert data["required"] == 2505.0
    assert data["available"] == 2000.0
    assert data["shortfall"] == 505.0
    assert data["currency"] == "EUR"
    assert "earliest_negative_date" not in data


@pytest.mark.django_db
def test_legacy_put_delete_stock_no_settlement_created(api_client, seeded, test_user):
    """Legacy portfolio PUT/DELETE never creates linked settlements."""
    portfolio = _legacy_portfolio(test_user)
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    ).json()
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(portfolio_id=portfolio.id, quantity="20"),
        format="json",
    )
    assert response.status_code == 200
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()

    response = api_client.delete(f"/api/v1/transactions/{created['id']}")
    assert response.status_code == 204
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()


@pytest.mark.django_db
def test_legacy_put_delete_mf_no_settlement_created(api_client, seeded, test_user):
    cached_mf_nav("120503", "2026-03-15", "42.5")
    """Legacy MF PUT/DELETE never creates linked settlements."""
    portfolio = _legacy_portfolio(test_user)
    created = api_client.post(
        "/api/v1/transactions",
        _mf_payload(portfolio_id=portfolio.id),
        format="json",
    ).json()
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _mf_payload(portfolio_id=portfolio.id, paid_value="5000.00", market_value="4995.00"),
        format="json",
    )
    assert response.status_code == 200
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()

    response = api_client.delete(f"/api/v1/transactions/{created['id']}")
    assert response.status_code == 204
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()


@pytest.mark.django_db
def test_legacy_txn_edit_after_cash_aware_enable_requires_funding(
    api_client, seeded, test_user
):
    """
    Historical txn created while legacy; portfolio later cash-aware; PUT syncs settlement.

    Current product behavior: first edit after enable attempts BUY_SETTLEMENT creation
    and fails when ledger funding is missing (no retroactive auto-deposit).
    """
    portfolio = _legacy_portfolio(test_user)
    created = api_client.post(
        "/api/v1/transactions",
        _stock_payload(portfolio_id=portfolio.id),
        format="json",
    ).json()
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()

    _enable_cash_aware(portfolio)

    response = api_client.put(
        f"/api/v1/transactions/{created['id']}",
        _stock_payload(portfolio_id=portfolio.id, quantity="10"),
        format="json",
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Insufficient cash balance for purchase."
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=created["id"]).exists()
    assert Transaction.objects.filter(pk=created["id"]).exists()


@pytest.mark.django_db
def test_cash_aware_dividend_records_gross_and_tax(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    _deposit(portfolio, day="2026-06-01", amount="1000")

    response = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-15",
            "type": "DIVIDEND",
            "currency": "EUR",
            "dividend_gross": "25.00",
            "dividend_tax_withheld": "6.60",
            "settlement_note": "Q2",
        },
        format="json",
    )
    assert response.status_code == 201
    body = response.json()
    assert body["dividend_gross"] == pytest.approx(25.0)
    assert body["dividend_tax_withheld"] == pytest.approx(6.6)
    assert body["quantity"] == 0

    rows = list(
        CashLedgerEntry.objects.filter(linked_transaction_id=body["id"]).order_by("id")
    )
    assert [(row.entry_type, row.amount) for row in rows] == [
        (CashEntryType.DIVIDEND_CASH, Decimal("25.0000")),
        (CashEntryType.TAX, Decimal("-6.6000")),
    ]
    from cash.ledger_details import build_ledger_entry_details

    assert "Dividend for AAPL" in build_ledger_entry_details(rows[0])
    assert "Net 18.4 EUR" in build_ledger_entry_details(rows[0])
    assert "Tax withheld for DIVIDEND AAPL" in build_ledger_entry_details(rows[1])


@pytest.mark.django_db
def test_cash_aware_dividend_rejects_tax_above_gross(api_client, seeded, test_user):
    portfolio = _enable_cash_aware(ensure_default_portfolio(test_user))
    response = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-15",
            "type": "DIVIDEND",
            "currency": "EUR",
            "dividend_gross": "10",
            "dividend_tax_withheld": "12",
        },
        format="json",
    )
    assert response.status_code == 400
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.DIVIDEND_CASH).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("scope", ["single", "all"])
def test_performance_carries_funded_mutual_fund_purchase_until_nav(
    api_client, cash_aware_portfolio, monkeypatch, scope
):
    cached_mf_nav("120503", "2026-03-16", "42.5")

    monkeypatch.setattr("portfolios.dates.current_date", lambda: date(2026, 3, 17))
    portfolio = cash_aware_portfolio
    _deposit(portfolio, day="2026-03-12", amount="10000", currency="INR")
    _deposit(portfolio, day="2026-03-13", amount="4250", currency="INR")
    response = api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            portfolio_id=portfolio.id, investment_date="2026-03-13",
            nav_date="2026-03-16", paid_value="4250.00",
        ),
        format="json",
    )
    assert response.status_code == 201, response.json()
    selector = "portfolio_scope=all" if scope == "all" else f"portfolio_id={portfolio.id}"
    url = f"/api/v1/portfolio/performance?{selector}&display_currency=INR&range=ALL"
    returns = {p["date"]: p["value"] for p in api_client.get(f"{url}&metric=twror").json()}
    assert {day: returns.get(day) for day in ("2026-03-13", "2026-03-15", "2026-03-16")} == {
        "2026-03-13": pytest.approx(0),
        "2026-03-15": pytest.approx(0),
        "2026-03-16": pytest.approx(0),
    }
    values = {p["date"]: p["value"] for p in api_client.get(f"{url}&metric=value").json()}
    assert {day: values.get(day) for day in ("2026-03-13", "2026-03-15", "2026-03-16")} == {
        "2026-03-13": pytest.approx(14250),
        "2026-03-15": pytest.approx(14250),
        "2026-03-16": pytest.approx(14250),
    }

    metrics = api_client.get(
        f"/api/v1/analytics/performance-metrics?{selector}&display_currency=INR&range=7D"
    ).json()
    march = next(row for row in metrics["periodic_returns"]["monthly"] if row["period"] == "2026-03")
    assert march["return"] == pytest.approx(0)
    assert metrics["drawdown_periods"]["worst"] == []


@pytest.mark.django_db
def test_same_day_mf_purchase_is_not_double_counted(api_client, cash_aware_portfolio, monkeypatch):
    cached_mf_nav("120503", "2026-03-16", "42.5")
    """Settlement and NAV on the same day must not invent pending value."""

    monkeypatch.setattr("portfolios.dates.current_date", lambda: date(2026, 3, 16))
    portfolio = cash_aware_portfolio
    _deposit(portfolio, day="2026-03-15", amount="10000", currency="INR")
    assert api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            portfolio_id=portfolio.id,
            investment_date="2026-03-16",
            nav_date="2026-03-16",
            paid_value="4250.00",
            market_value="4250.00",
        ),
        format="json",
    ).status_code == 201
    url = (
        f"/api/v1/portfolio/performance?portfolio_id={portfolio.id}"
        "&display_currency=INR&range=ALL&metric=value"
    )
    values = {p["date"]: p["value"] for p in api_client.get(url).json()}
    # Cash 5750 + units 4250; no pending add-on on the recognition date.
    assert values.get("2026-03-16") == pytest.approx(10000)


@pytest.mark.django_db
def test_overlapping_pending_mf_purchases_are_both_carried(
    api_client, cash_aware_portfolio, monkeypatch
):
    cached_mf_nav("120503", "2026-03-17", "42.5")
    cached_mf_nav("120503", "2026-03-18", "42.5")

    monkeypatch.setattr("portfolios.dates.current_date", lambda: date(2026, 3, 20))
    portfolio = cash_aware_portfolio
    _deposit(portfolio, day="2026-03-10", amount="20000", currency="INR")
    assert api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            portfolio_id=portfolio.id, folio_number="F1",
            investment_date="2026-03-13", nav_date="2026-03-17",
            paid_value="4250.00", market_value="4250.00",
        ),
        format="json",
    ).status_code == 201
    assert api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            portfolio_id=portfolio.id, folio_number="F2",
            investment_date="2026-03-14", nav_date="2026-03-18",
            paid_value="2125.00", market_value="2125.00",
            units_allotted="50", nav="42.5",
        ),
        format="json",
    ).status_code == 201
    url = (
        f"/api/v1/portfolio/performance?portfolio_id={portfolio.id}"
        "&display_currency=INR&range=ALL&metric=value"
    )
    values = {p["date"]: p["value"] for p in api_client.get(url).json()}
    # Both purchases pending on 15th: cash after buys + both pending amounts.
    assert values.get("2026-03-15") == pytest.approx(20000)
    assert values.get("2026-03-17") == pytest.approx(20000)
    assert values.get("2026-03-18") == pytest.approx(20000)
