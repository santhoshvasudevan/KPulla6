"""Pure credited-income rules for realized performance (#98)."""

from decimal import Decimal

from finance.realized_income import (
    combine_income_amounts,
    credited_from_gross,
    credited_from_posted_net,
    parse_supplied_withholding,
)


def test_posted_net_keeps_withholding_as_detail():
    amount = credited_from_posted_net(posted=Decimal("10"), withholding=Decimal("2"))
    assert amount.net == Decimal("10")
    assert amount.gross == Decimal("12")
    assert amount.withholding == Decimal("2")


def test_negative_withholding_is_not_subtracted_from_posted_net():
    amount = credited_from_posted_net(posted=Decimal("8"), withholding=Decimal("-1"))
    assert amount.net == Decimal("8")
    assert amount.gross == Decimal("7")
    assert amount.withholding == Decimal("-1")


def test_missing_withholding_stays_unknown():
    assert parse_supplied_withholding(None) is None
    assert parse_supplied_withholding("") is None
    assert parse_supplied_withholding("not-a-number") is None
    amount = credited_from_posted_net(posted=Decimal("5"), withholding=None)
    assert amount.net == Decimal("5")
    assert amount.gross is None
    assert amount.withholding is None


def test_explicit_zero_withholding_is_known():
    amount = credited_from_posted_net(
        posted=Decimal("5"),
        withholding=parse_supplied_withholding("0.0000"),
    )
    assert amount.net == Decimal("5")
    assert amount.gross == Decimal("5")
    assert amount.withholding == Decimal("0")


def test_gross_dividend_subtracts_withholding_once():
    amount = credited_from_gross(gross=Decimal("25"), withholding=Decimal("6.60"))
    assert amount.net == Decimal("18.40")
    assert amount.gross == Decimal("25")
    assert amount.withholding == Decimal("6.60")


def test_unknown_gross_withholding_is_not_zero():
    amount = credited_from_gross(gross=Decimal("25"), withholding=None)
    assert amount.net == Decimal("25")
    assert amount.gross == Decimal("25")
    assert amount.withholding is None


def test_explicit_zero_on_gross_stays_zero():
    amount = credited_from_gross(gross=Decimal("4"), withholding=Decimal("0"))
    assert amount.net == Decimal("4")
    assert amount.gross == Decimal("4")
    assert amount.withholding == Decimal("0")


def test_combine_keeps_gross_when_withholding_is_unknown():
    known = credited_from_gross(gross=Decimal("10"), withholding=Decimal("1"))
    unknown = credited_from_gross(gross=Decimal("4"), withholding=None)
    combined = combine_income_amounts([known, unknown])
    assert combined.net == Decimal("13")
    assert combined.gross == Decimal("14")
    assert combined.withholding is None


def test_combine_drops_partial_tax_detail():
    known = credited_from_posted_net(posted=Decimal("5"), withholding=Decimal("1"))
    unknown = credited_from_posted_net(posted=Decimal("2"), withholding=None)
    combined = combine_income_amounts([known, unknown])
    assert combined.net == Decimal("7")
    assert combined.gross is None
    assert combined.withholding is None


def test_combine_of_nothing_does_not_invent_tax():
    combined = combine_income_amounts([])
    assert combined.net == Decimal("0")
    assert combined.gross is None
    assert combined.withholding is None
