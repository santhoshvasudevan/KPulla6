"""Exact-date amount preview for one mutual-fund entry. Reads cache only."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from finance.mutual_fund_amounts import preview_confirmed_amount
from transactions.mf_nav_validation import cached_nav_for_date


def _text(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def preview_mutual_fund_amount(
    *,
    scheme_code: str,
    nav_date: date,
    investment_date: date,
    units: Decimal,
    paid_value: Decimal,
    txn_type: str,
    statement_nav: Decimal | None = None,
) -> dict:
    """Return the cached transaction value and the unpaid classification gap.

    Does not write a price, a transaction, or a fee.
    """
    nav = cached_nav_for_date(scheme_code=scheme_code, nav_date=nav_date)
    base = {
        "scheme_code": scheme_code,
        "nav_date": nav_date.isoformat(),
        "investment_date": investment_date.isoformat(),
        "type": txn_type,
        "units_allotted": _text(units),
        "paid_value": _text(paid_value),
        "statement_nav": _text(statement_nav),
        "fees_inferred": False,
    }
    if nav is None:
        return {
            **base,
            "status": "missing",
            "nav": None,
            "market_value": None,
            "difference": None,
            "direction": None,
            "charge_amount": None,
            "classification_required": False,
            "classes": [],
            "statement_conflict": False,
        }
    preview = preview_confirmed_amount(
        nav=nav,
        units=units,
        paid_value=paid_value,
        txn_type=txn_type,
        statement_nav=statement_nav,
    )
    return {
        **base,
        "status": "available",
        "nav": _text(nav),
        "market_value": _text(preview["market_value"]),
        "difference": _text(preview["difference"]),
        "direction": preview["direction"],
        "charge_amount": _text(preview["charge_amount"]),
        "classification_required": preview["classification_required"],
        "classes": preview["classes"],
        "statement_conflict": preview["statement_conflict"],
    }
