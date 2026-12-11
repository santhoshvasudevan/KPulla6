"""Dated folio unit timeline. Exact at 8 decimal places; same-date order is the row id."""

from datetime import date
from decimal import Decimal

from finance.mutual_fund_units import (
    NEW_UNIT_EVENT,
    FolioUnitEvent,
    blocking_shortfall,
    format_units,
    unit_shortfalls,
)
from finance.mutual_fund_valuation import MutualFundUnitEvent, replay_unit_timeline
from finance.types import TransactionType

DAY = date(2026, 3, 15)


def event(identity, side, units, day=DAY, order=None):
    return FolioUnitEvent(
        identity=identity,
        day=day,
        side=side,
        units=Decimal(units),
        order=identity if order is None else order,
    )


def test_exact_full_and_fractional_redemption_boundaries():
    held = [event(1, "BUY", "10.12345678")]
    assert unit_shortfalls(held + [event(2, "SELL", "10.12345678")]) == []
    short = unit_shortfalls(held + [event(2, "SELL", "10.12345679")])
    assert len(short) == 1
    assert short[0].requested == Decimal("10.12345679")
    assert short[0].available == Decimal("10.12345678")
    assert format_units(short[0].available) == "10.12345678"


def test_same_day_order_follows_the_stable_id_used_by_holdings_replay():
    sale_first = [
        event(5, "SELL", "10", order=5),
        event(9, "BUY", "10", order=9),
    ]
    short = unit_shortfalls(sale_first)
    assert len(short) == 1
    assert short[0].available == Decimal("0.00000000")
    assert unit_shortfalls([
        event(5, "BUY", "10", order=5),
        event(9, "SELL", "10", order=9),
    ]) == []

    replay = replay_unit_timeline([
        MutualFundUnitEvent(
            trade_date=DAY, sequence=5, folio_id=1, type=TransactionType.SELL, units=Decimal("10"),
        ),
        MutualFundUnitEvent(
            trade_date=DAY, sequence=9, folio_id=1, type=TransactionType.BUY, units=Decimal("10"),
        ),
    ])
    assert replay[DAY] == Decimal("10")


def test_replacement_keeps_a_lower_sale_id_ahead_of_a_later_buy():
    before = [
        event(2, "SELL", "10", day=date(2026, 2, 1), order=2),
        event(9, "BUY", "10", day=date(2026, 3, 15), order=9),
    ]
    combined = [
        event(2, "SELL", "10", day=date(2026, 3, 15), order=2),
        event(9, "BUY", "10", day=date(2026, 3, 15), order=9),
    ]
    blocked = blocking_shortfall(before, combined, candidate_identity=2)
    assert blocked is not None
    assert blocked.day == date(2026, 3, 15)
    assert blocked.available == Decimal("0.00000000")
    funded = [
        event(2, "BUY", "10.12345678", day=DAY, order=2),
        event(9, "SELL", "10.12345678", day=DAY, order=9),
    ]
    assert blocking_shortfall(funded, funded, candidate_identity=9) is None


def test_later_purchase_does_not_fund_an_earlier_sale():
    short = unit_shortfalls([
        event(1, "BUY", "10", day=date(2026, 3, 1)),
        event(2, "SELL", "11", day=date(2026, 3, 10)),
        event(3, "BUY", "100", day=date(2026, 3, 20)),
    ])
    assert [(item.identity, item.available) for item in short] == [(2, Decimal("10.00000000"))]


def test_excess_does_not_consume_a_later_purchase():
    found = unit_shortfalls([
        event(1, "BUY", "10", day=date(2026, 3, 1)),
        event(2, "SELL", "15", day=date(2026, 3, 2)),
        event(3, "BUY", "20", day=date(2026, 3, 3)),
        event(4, "SELL", "10", day=date(2026, 3, 4)),
    ])
    assert [item.identity for item in found] == [2]


def test_unchanged_oversell_is_not_blocking_and_a_still_short_sale_is():
    before = [
        event(1, "BUY", "10", day=date(2026, 1, 1)),
        event(2, "SELL", "15", day=date(2026, 2, 1)),
    ]
    assert blocking_shortfall(before, before, candidate_identity=2) is None
    reduced = [
        event(1, "BUY", "10", day=date(2026, 1, 1)),
        event(2, "SELL", "12", day=date(2026, 2, 1)),
    ]
    blocked = blocking_shortfall(before, reduced, candidate_identity=2)
    assert blocked is not None and blocked.requested == Decimal("12.00000000")
    repaired = [
        event(1, "BUY", "10", day=date(2026, 1, 1)),
        event(2, "SELL", "10", day=date(2026, 2, 1)),
    ]
    assert blocking_shortfall(before, repaired, candidate_identity=2) is None


def test_new_sale_and_a_worse_later_sale_block():
    before = [event(1, "BUY", "10", day=date(2026, 1, 1))]
    after = before + [event(NEW_UNIT_EVENT, "SELL", "4", day=date(2026, 3, 1), order=10**18)]
    assert blocking_shortfall(before, after, candidate_identity=NEW_UNIT_EVENT) is None
    over = before + [event(NEW_UNIT_EVENT, "SELL", "11", day=date(2026, 3, 1), order=10**18)]
    assert blocking_shortfall(before, over, candidate_identity=NEW_UNIT_EVENT).available == Decimal("10")

    funded = [
        event(1, "BUY", "10", day=date(2026, 1, 1)),
        event(2, "SELL", "10", day=date(2026, 3, 1)),
    ]
    inserted = [
        event(1, "BUY", "10", day=date(2026, 1, 1)),
        event(NEW_UNIT_EVENT, "SELL", "1", day=date(2026, 2, 1), order=10**18),
        event(2, "SELL", "10", day=date(2026, 3, 1)),
    ]
    later = blocking_shortfall(funded, inserted, candidate_identity=NEW_UNIT_EVENT)
    assert later.identity == 2
    assert later.available == Decimal("9.00000000")
