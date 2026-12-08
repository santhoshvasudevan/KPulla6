"""FIFO lots with executed redemptions whose proceeds are not a price yet.

A priced sale realizes proceeds minus cost. An unpriced redemption removes the
same FIFO lots and keeps that cost as an obligation. It does not book a loss
and it does not invent proceeds of zero.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from finance.fifo import FifoCostBasisMetrics


@dataclass(frozen=True)
class PricedLotEvent:
    day: date
    order: int
    side: str
    units: Decimal
    price: Decimal


@dataclass(frozen=True)
class UnpricedRedemption:
    day: date
    order: int
    units: Decimal
    identity: int = 0


@dataclass(frozen=True)
class LotReplay:
    metrics: FifoCostBasisMetrics
    obligated_cost: Decimal
    obligated_by_identity: dict[int, Decimal]


def invested_by_date(
    priced: list[PricedLotEvent],
    unpriced: list[UnpricedRedemption],
) -> dict[date, Decimal]:
    """Remaining FIFO cost after each event date, including unpriced removals."""
    timeline: dict[date, Decimal] = {}
    lots: list[list[Decimal]] = []

    def _consume(units: Decimal) -> None:
        remaining = units
        while remaining > 0 and lots:
            lot = lots[0]
            take = min(lot[0], remaining)
            lot[0] -= take
            remaining -= take
            if lot[0] <= 0:
                lots.pop(0)

    ordered = _ordered(priced, unpriced)
    for kind, event in ordered:
        if kind == "priced" and event.side == "BUY" and event.units > 0:
            lots.append([event.units, event.price])
        elif kind == "priced" and event.side == "SELL" and event.units > 0:
            _consume(event.units)
        elif kind == "unpriced" and event.units > 0:
            _consume(event.units)
        timeline[event.day] = sum((lot[0] * lot[1] for lot in lots), Decimal("0"))
    return timeline


def replay_ordered_lots(
    priced: list[PricedLotEvent],
    unpriced: list[UnpricedRedemption],
    *,
    current_price: Decimal | None = None,
) -> LotReplay:
    """Replay buys, priced sales, and unpriced redemptions in date then order."""
    lots: list[list[Decimal]] = []
    realized = Decimal("0")
    obligated = Decimal("0")
    by_identity: dict[int, Decimal] = {}

    def _take(units: Decimal) -> Decimal:
        remaining = units
        cost = Decimal("0")
        while remaining > 0 and lots:
            lot = lots[0]
            take = min(lot[0], remaining)
            cost += take * lot[1]
            lot[0] -= take
            remaining -= take
            if lot[0] <= 0:
                lots.pop(0)
        return cost

    for kind, event in _ordered(priced, unpriced):
        if kind == "priced" and event.side == "BUY":
            if event.units > 0:
                lots.append([event.units, event.price])
            continue
        if kind == "priced" and event.side == "SELL":
            if event.units <= 0:
                continue
            cost = _take(event.units)
            realized += (event.units * event.price) - cost
            continue
        if kind == "unpriced":
            if event.units <= 0:
                continue
            cost = _take(event.units)
            obligated += cost
            by_identity[event.identity] = by_identity.get(event.identity, Decimal("0")) + cost

    qty = sum((lot[0] for lot in lots), Decimal("0"))
    invested = sum((lot[0] * lot[1] for lot in lots), Decimal("0"))
    if qty <= 0:
        metrics = FifoCostBasisMetrics(
            cumulative_qty=Decimal("0"),
            cumulative_invested_amount=Decimal("0"),
            avg_cost_per_share=Decimal("0"),
            realized_pl=realized,
            unrealized_pl=Decimal("0"),
        )
    else:
        price = current_price if current_price is not None else Decimal("0")
        metrics = FifoCostBasisMetrics(
            cumulative_qty=qty,
            cumulative_invested_amount=invested,
            avg_cost_per_share=invested / qty,
            realized_pl=realized,
            unrealized_pl=price * qty - invested,
        )
    return LotReplay(metrics, obligated, by_identity)


def _ordered(priced, unpriced):
    rows = [("priced", event) for event in priced]
    rows.extend(("unpriced", event) for event in unpriced)
    rows.sort(key=lambda item: (item[1].day, item[1].order))
    return rows

@dataclass(frozen=True)
class ReceivableValue:
    amount: Decimal | None
    basis: str
    as_of: date | None
    estimated: bool


def receivable_value(*, units: Decimal, execution: date, statement: Decimal | None,
                     nav_point: tuple[date, Decimal] | None) -> ReceivableValue:
    """Statement net first; an estimate cannot use a post-execution observation."""
    if statement is not None:
        return ReceivableValue(statement, 'statement_net', execution, False)
    if nav_point and nav_point[0] <= execution and nav_point[1] > 0:
        return ReceivableValue((units * nav_point[1]).quantize(Decimal('0.0001')),
                               'cached_nav_estimate', nav_point[0], True)
    return ReceivableValue(None, 'unavailable', None, False)
