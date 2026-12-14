"""Deterministic cost estimates; purchase lots stay fixed until disposed."""
from datetime import date
from decimal import Decimal as D

from finance.bond_valuation import bond_purchase_price
from finance.types import Transaction, TransactionType


def tx(kind, day, quantity, price, fees='0'):
    return Transaction(type=TransactionType(kind), date=date(2026, 1, day), quantity=D(quantity), price=D(price), fees=D(fees), asset_symbol='BOND')


def test_purchase_price_stays_fixed_without_using_future_transactions_or_fees():
    rows = [tx('BUY', 2, '3', '997.8', '4.99'), tx('SELL', 20, '3', '1000')]
    assert bond_purchase_price(rows, date(2026, 1, 1)) is None
    assert bond_purchase_price(rows, date(2026, 1, 2)) == D('997.8')
    assert bond_purchase_price(rows, date(2026, 1, 19)) == D('997.8')
    assert bond_purchase_price(rows, date(2026, 1, 20)) is None


def test_remaining_fifo_lots_keep_their_own_purchase_prices():
    rows = [tx('BUY', 2, '2', '90'), tx('BUY', 4, '3', '110'), tx('SELL', 6, '3', '120'), tx('BUY', 9, '1', '80')]
    assert bond_purchase_price(rows, date(2026, 1, 3)) == D('90')
    assert bond_purchase_price(rows, date(2026, 1, 4)) == D('102')
    assert bond_purchase_price(rows, date(2026, 1, 6)) == D('110')
    assert bond_purchase_price(rows, date(2026, 1, 9)) == D('100')
