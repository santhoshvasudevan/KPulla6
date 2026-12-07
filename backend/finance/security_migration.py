"""Carried cost of shares leaving a symbol. No cash and no realized gain."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from finance.splits import apply_stock_split_adjustments
from finance.types import Transaction, TransactionType


def carried_delivery_cost(
    transactions: list[Transaction],
    *,
    symbol: str,
    quantity: Decimal,
    on_date: date,
) -> Decimal | None:
    """FIFO cost of ``quantity`` shares of ``symbol`` held at ``on_date``.

    Splits dated on or before ``on_date`` scale earlier lots. The returned cost
    is the cost removed. It is not a sale and it is not cash. None means the
    dated holding is smaller than ``quantity``.
    """
    if quantity <= 0:
        return None
    target = symbol.strip()
    relevant = [
        txn
        for txn in transactions
        if txn.date <= on_date and (txn.asset_symbol or "").strip() == target
    ]
    adjusted = apply_stock_split_adjustments(relevant)
    lots: list[list[Decimal]] = []
    for txn in sorted(adjusted, key=lambda item: (item.date, item.type.value)):
        if (txn.asset_symbol or "").strip() != target:
            continue
        if txn.type in (TransactionType.BUY, TransactionType.SECURITY_RECEIPT) and txn.quantity > 0:
            lots.append([txn.quantity, txn.price])
        elif txn.type in (TransactionType.SELL, TransactionType.SECURITY_DELIVERY) and txn.quantity > 0:
            remaining = txn.quantity
            while remaining > 0 and lots:
                take = min(lots[0][0], remaining)
                lots[0][0] -= take
                remaining -= take
                if lots[0][0] <= 0:
                    lots.pop(0)
    remaining = quantity
    cost = Decimal("0")
    for lot_qty, unit_cost in lots:
        if remaining <= 0:
            break
        take = min(lot_qty, remaining)
        cost += take * unit_cost
        remaining -= take
    if remaining > 0:
        return None
    return cost
