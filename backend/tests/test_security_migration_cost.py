"""FIFO cost moved by a security delivery, with no realized gain."""

from datetime import date
from decimal import Decimal

from finance.fifo import calculate_fifo_cost_basis_metrics
from finance.oversell import detect_oversell
from finance.security_migration import carried_delivery_cost
from finance.types import Transaction, TransactionType


def _txn(kind, day, quantity, price, symbol, split_from=None, split_to=None):
    return Transaction(
        type=kind,
        date=day,
        quantity=Decimal(quantity),
        price=Decimal(price),
        asset_symbol=symbol,
        split_from=None if split_from is None else Decimal(split_from),
        split_to=None if split_to is None else Decimal(split_to),
    )


def test_delivery_removes_lots_without_realized_gain_and_receipt_keeps_cost():
    buy = _txn(TransactionType.BUY, date(2026, 3, 1), "10", "10", "SAP.DE")
    delivery = _txn(TransactionType.SECURITY_DELIVERY, date(2026, 4, 1), "10", "0", "SAP.DE")
    delivered = calculate_fifo_cost_basis_metrics([buy, delivery])
    assert delivered.cumulative_qty == 0
    assert delivered.realized_pl == 0

    receipt = _txn(TransactionType.SECURITY_RECEIPT, date(2026, 4, 1), "10", "10", "NEW.DE")
    received = calculate_fifo_cost_basis_metrics([receipt])
    assert received.cumulative_qty == Decimal("10")
    assert received.cumulative_invested_amount == Decimal("100")
    assert received.realized_pl == 0


def test_carried_cost_uses_split_adjusted_lots_and_rejects_a_short_delivery():
    buy = _txn(TransactionType.BUY, date(2026, 3, 1), "10", "10", "SAP.DE")
    split = _txn(
        TransactionType.STOCK_SPLIT,
        date(2026, 3, 15),
        "0",
        "0",
        "SAP.DE",
        split_from="1",
        split_to="2",
    )
    assert carried_delivery_cost(
        [buy, split],
        symbol="SAP.DE",
        quantity=Decimal("20"),
        on_date=date(2026, 4, 1),
    ) == Decimal("100")
    assert (
        carried_delivery_cost(
            [buy],
            symbol="SAP.DE",
            quantity=Decimal("11"),
            on_date=date(2026, 4, 1),
        )
        is None
    )
    assert detect_oversell(
        [buy, _txn(TransactionType.SECURITY_DELIVERY, date(2026, 4, 1), "11", "0", "SAP.DE")]
    )
