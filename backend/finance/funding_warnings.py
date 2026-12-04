"""Framework-independent funding review warnings."""

from __future__ import annotations

from decimal import Decimal
from typing import Iterable


EXCESS_WITHDRAWAL_CODE = "withdrawals_exceed_recorded_contributions"
EXCESS_WITHDRAWAL_MESSAGE = (
    "Withdrawals exceed recorded contributions; this may reflect profit "
    "withdrawals or incomplete funding history."
)


def excess_withdrawal_warning(
    *,
    deposits: Decimal | float | int,
    withdrawals: Decimal | float | int,
) -> dict | None:
    """Return a review warning when known withdrawals exceed known deposits.

    Missing/unknown inputs should be handled by the caller; this helper only
    compares provided known subtotals and never invents a numeric verdict.
    """
    deposit_total = Decimal(str(deposits))
    withdrawal_total = Decimal(str(withdrawals))
    net = deposit_total - withdrawal_total
    if net >= 0:
        return None
    return {
        "code": EXCESS_WITHDRAWAL_CODE,
        "severity": "warning",
        "message": EXCESS_WITHDRAWAL_MESSAGE,
        "known_net_contributions": float(net),
    }


def known_funding_totals(
    rows: Iterable[tuple[str, Decimal | float | int]],
    *,
    deposit_types: set[str],
    withdrawal_types: set[str],
) -> tuple[Decimal, Decimal]:
    deposits = Decimal("0")
    withdrawals = Decimal("0")
    for entry_type, amount in rows:
        value = abs(Decimal(str(amount)))
        if entry_type in deposit_types:
            deposits += value
        elif entry_type in withdrawal_types:
            withdrawals += value
    return deposits, withdrawals
