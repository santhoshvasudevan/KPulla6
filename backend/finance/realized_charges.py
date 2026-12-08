"""Which recorded refunds are proven. No Django imports.

A service-fee refund or a tax refund counts only when the source role says so.
An amount with no proven role is not a refund and is not new funding.
"""

from __future__ import annotations

FEE_REFUND_ROLE = "FEE_REFUND"
TAX_REFUND_ROLE = "TAX_REFUND"

SERVICE_FEE_REFUND = "service_fee"
TAX_REFUND = "tax"


def proven_refund_role(role: str | None) -> str | None:
    """Return the refund kind a source role proves, or None when it does not."""
    if role == FEE_REFUND_ROLE:
        return SERVICE_FEE_REFUND
    if role == TAX_REFUND_ROLE:
        return TAX_REFUND
    return None
