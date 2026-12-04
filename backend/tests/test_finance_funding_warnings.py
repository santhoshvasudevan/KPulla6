
from decimal import Decimal

from finance.funding_warnings import excess_withdrawal_warning, known_funding_totals


def test_excess_withdrawal_warning_distinguishes_zero_and_negative():
    assert excess_withdrawal_warning(deposits=10, withdrawals=10) is None
    warning = excess_withdrawal_warning(deposits=10, withdrawals=12)
    assert warning["known_net_contributions"] == -2.0
    deposits, withdrawals = known_funding_totals(
        [("CASH_DEPOSIT", Decimal("5")), ("CASH_WITHDRAWAL", Decimal("-3")), ("CASH_WITHDRAWAL", Decimal("2"))],
        deposit_types={"CASH_DEPOSIT"},
        withdrawal_types={"CASH_WITHDRAWAL"},
    )
    assert deposits == Decimal("5")
    assert withdrawals == Decimal("5")
