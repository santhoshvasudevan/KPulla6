"""Bond coupon cash and redemption unit price. No Django imports.

A coupon's statement amount is the cash credited. Signed withholding is kept
beside that amount and is not applied a second time. Redemption principal is
the cash of one sale. It is not a dividend and it is not a second cash posting.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP


@dataclass(frozen=True)
class BondCoupon:
    posted: Decimal
    gross: Decimal
    withholding: Decimal


def bond_coupon_cash(*, amount: Decimal, withholding: Decimal) -> BondCoupon:
    """Return the credited coupon, its gross, and the signed withholding.

    ``amount`` is the net cash on the statement. ``withholding`` is positive
    when tax was withheld and negative when the statement records a refund
    inside that net. Gross is ``amount + withholding``. Neither figure is
    posted again.
    """
    if amount <= 0:
        raise ValueError("coupon cash must increase broker cash")
    gross = amount + withholding
    if gross <= 0:
        raise ValueError("signed withholding leaves no positive coupon gross")
    return BondCoupon(posted=amount, gross=gross, withholding=withholding)


def bond_redemption_unit_price(
    *,
    quantity: Decimal,
    principal: Decimal,
    price_quantum: Decimal,
) -> Decimal:
    """Unit price that makes quantity × price equal the principal exactly.

    The price is statement arithmetic. It is not a market price. When the
    principal does not divide into the stored price precision, the caller
    must refuse the row instead of rounding a residual into cash or profit.
    """
    if quantity <= 0 or principal <= 0:
        raise ValueError("redemption needs positive units and principal")
    price = (principal / quantity).quantize(price_quantum, rounding=ROUND_HALF_UP)
    if price <= 0 or price * quantity != principal:
        raise ValueError(
            "principal is not an exact quantity times price at the stored precision"
        )
    return price
