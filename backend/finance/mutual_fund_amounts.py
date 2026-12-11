"""Confirmed mutual-fund amount preview. No Django and no fee inference."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from finance.mutual_fund_valuation import (
    MARKET_VALUE_QUANT,
    calculate_mutual_fund_market_value,
)

CASH_QUANT = Decimal("0.0001")
STATEMENT_NAV_TOLERANCE = Decimal("0.01")
DIFFERENCE_CLASSES = ("charges", "tax", "rounding", "unresolved")


class ClassifiedAmountError(ValueError):
    """The posted class does not match the current cached NAV gap."""


def _cash(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CASH_QUANT, rounding=ROUND_HALF_UP)


def statement_nav_conflicts(cached_nav: Decimal, statement_nav: Decimal | None) -> bool:
    """True when a statement NAV is outside the shared 0.01 INR cache tolerance."""
    if statement_nav is None:
        return False
    return abs(Decimal(statement_nav) - Decimal(cached_nav)) > STATEMENT_NAV_TOLERANCE


def preview_confirmed_amount(
    *,
    nav: Decimal,
    units: Decimal,
    paid_value: Decimal,
    txn_type: str,
    statement_nav: Decimal | None = None,
) -> dict:
    """Transaction-date NAV × units and the signed payment or proceeds gap.

    ``difference`` is paid value minus transaction value. A positive BUY gap is
    money paid above that value. A negative SELL gap is proceeds below that value.
    Neither gap is a fee. ``charge_amount`` is only the positive gap a user may
    explicitly classify as charges.
    """
    if txn_type not in {"BUY", "SELL"}:
        raise ValueError("type must be BUY or SELL")
    market_value = calculate_mutual_fund_market_value(nav, units)
    paid = _cash(paid_value)
    difference = _cash(paid - market_value)
    if difference == 0:
        direction = "exact"
    elif txn_type == "BUY":
        direction = "payment_above_value" if difference > 0 else "payment_below_value"
    else:
        direction = "proceeds_above_value" if difference > 0 else "proceeds_below_value"
    charge_allowed = (txn_type == "BUY" and difference > 0) or (
        txn_type == "SELL" and difference < 0
    )
    return {
        "market_value": market_value.quantize(MARKET_VALUE_QUANT),
        "paid_value": paid,
        "difference": difference,
        "direction": direction,
        "charge_amount": abs(difference) if charge_allowed else None,
        "classification_required": difference != 0,
        "classes": list(DIFFERENCE_CLASSES) if difference != 0 else [],
        "statement_conflict": statement_nav_conflicts(nav, statement_nav),
        "fees_inferred": False,
    }


def classified_fees(
    *,
    nav: Decimal,
    units: Decimal,
    paid_value: Decimal,
    txn_type: str,
    amount_class: str,
    fees: Decimal | None,
) -> Decimal:
    """Fee to store for a classified completed write.

    The gap is paid value minus the current cached NAV times units. A tax,
    rounding, or unresolved class never turns that gap into a fee. Charges are
    stored only when the caller posts a fee equal to the current positive gap.
    """
    if amount_class not in DIFFERENCE_CLASSES:
        raise ClassifiedAmountError(
            "amount_difference_class must be charges, tax, rounding, or unresolved"
        )
    preview = preview_confirmed_amount(
        nav=nav,
        units=units,
        paid_value=paid_value,
        txn_type=txn_type,
    )
    difference = preview["difference"]
    charge = preview["charge_amount"]
    if difference == 0:
        raise ClassifiedAmountError(
            "The current cached NAV does not leave this difference. Preview the amount again."
        )
    if amount_class == "charges":
        if charge is None:
            raise ClassifiedAmountError("charges do not apply to this difference")
        if fees is None:
            raise ClassifiedAmountError(
                "fees is required when the difference is classified as charges"
            )
        posted = _cash(fees)
        if posted != charge:
            raise ClassifiedAmountError(
                "fees does not match the charge from the current cached NAV"
            )
        return posted
    if fees is not None and _cash(fees) != 0:
        raise ClassifiedAmountError(
            "A tax, rounding, or unresolved difference is not stored as a fee."
        )
    return Decimal("0.0000")
