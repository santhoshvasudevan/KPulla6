"""Dated mutual-fund unit timeline for one portfolio, scheme, and folio.

Recognition uses the NAV date, then the stable transaction id. That is the same
order holdings replay uses. A buy funds a same-date sale only when the buy's id
is earlier. A later purchase does not fund an earlier sell. Replacing a row
keeps its id. A row that is not saved yet sorts after every stored id.

Units are exact at the stored 8 decimal places. A sell that asks for more than
the units held is a shortfall; the extra units do not reduce a later balance
below zero.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable

UNIT_QUANT = Decimal("0.00000001")
NEW_UNIT_EVENT = 0
_NEW_EVENT_ORDER = 10**18


def quantize_units(value: Decimal) -> Decimal:
    return Decimal(value).quantize(UNIT_QUANT, rounding=ROUND_HALF_UP)


def format_units(value: Decimal) -> str:
    return format(quantize_units(value), "f")


def mutual_fund_recognition_order(day: date, sequence: int) -> tuple[date, int]:
    """NAV date, then the stable transaction id.

    Holdings replay and this timeline both use the key. A replacement keeps the
    stored id, so it does not jump ahead of a row saved earlier. A row that is
    not saved yet uses a sequence after every stored id.
    """
    return (day, sequence)


@dataclass(frozen=True)
class FolioUnitEvent:
    """One BUY or SELL. ``identity`` is the stored transaction id, or ``NEW_UNIT_EVENT``."""

    identity: int
    day: date
    side: str
    units: Decimal
    order: int


@dataclass(frozen=True)
class UnitShortfall:
    identity: int
    day: date
    requested: Decimal
    available: Decimal


def timeline_is_oversold(events: Iterable[FolioUnitEvent]) -> bool:
    """True when the stored timeline contains a sale the dated order cannot fund."""
    return bool(unit_shortfalls(events))


def unit_shortfalls(events: Iterable[FolioUnitEvent]) -> list[UnitShortfall]:
    held = Decimal("0")
    found: list[UnitShortfall] = []
    ordered = sorted(
        events,
        key=lambda event: mutual_fund_recognition_order(event.day, event.order),
    )
    for event in ordered:
        if event.side not in {"BUY", "SELL"}:
            continue
        units = quantize_units(event.units)
        if units <= 0:
            continue
        if event.side == "BUY":
            held = quantize_units(held + units)
            continue
        if units > held:
            found.append(
                UnitShortfall(
                    identity=event.identity,
                    day=event.day,
                    requested=units,
                    available=held,
                )
            )
            held = Decimal("0")
        else:
            held = quantize_units(held - units)
    return found


def blocking_shortfall(
    before: Iterable[FolioUnitEvent],
    after: Iterable[FolioUnitEvent],
    *,
    candidate_identity: int | None = None,
) -> UnitShortfall | None:
    """The earliest shortfall this write must not save.

    A new shortfall is rejected. An existing shortfall is rejected when this
    write makes it worse, or when the saved sale itself still asks for more
    units than are available. An unchanged oversold sale stays visible, and a
    purchase that only adds units does not have to clear it.
    """
    prior = {item.identity: item for item in unit_shortfalls(before)}
    for short in unit_shortfalls(after):
        old = prior.get(short.identity)
        if old is None:
            return short
        changed = (
            old.day != short.day
            or old.requested != short.requested
            or old.available != short.available
        )
        if not changed:
            continue
        worse = (
            short.day != old.day
            or short.requested > old.requested
            or short.available < old.available
        )
        if worse or short.identity == candidate_identity:
            return short
    return None
