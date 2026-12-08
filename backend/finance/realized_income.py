"""Net credited income for realized performance. No Django imports.

Posted cash that is already net is not reduced by a second tax figure.
Gross and withholding are kept only when the source supplied them.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class IncomeAmount:
    net: Decimal
    gross: Decimal | None
    withholding: Decimal | None


def parse_supplied_withholding(value) -> Decimal | None:
    """Return a withholding the source actually stored.

    A missing or unreadable value stays unknown. It is not treated as zero.
    """
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def credited_from_posted_net(*, posted: Decimal, withholding: Decimal | None) -> IncomeAmount:
    """The posted amount is the cash credited.

    Known withholding is detail. It reconstructs gross and is not subtracted
    from the posted net, including when withholding is negative.
    """
    if withholding is None:
        return IncomeAmount(net=posted, gross=None, withholding=None)
    return IncomeAmount(net=posted, gross=posted + withholding, withholding=withholding)


def credited_from_gross(*, gross: Decimal, withholding: Decimal | None) -> IncomeAmount:
    """Gross was stored. Net subtracts withholding once when that figure was stored.

    Unknown withholding stays unknown. It is not recorded as zero. The stored
    gross remains usable, and the net stays that gross because no withholding
    was available to subtract.
    """
    if withholding is None:
        return IncomeAmount(net=gross, gross=gross, withholding=None)
    return IncomeAmount(net=gross - withholding, gross=gross, withholding=withholding)


def combine_income_amounts(parts: list[IncomeAmount]) -> IncomeAmount:
    """Sum credited nets. Keep gross, and withholding, only when every part has that figure."""
    if not parts:
        return IncomeAmount(net=Decimal("0"), gross=None, withholding=None)
    net = sum((part.net for part in parts), Decimal("0"))
    gross = None
    if all(part.gross is not None for part in parts):
        gross = sum((part.gross for part in parts), Decimal("0"))
    withholding = None
    if all(part.withholding is not None for part in parts):
        withholding = sum((part.withholding for part in parts), Decimal("0"))
    return IncomeAmount(net=net, gross=gross, withholding=withholding)
