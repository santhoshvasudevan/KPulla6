"""Coupon net cash and redemption unit price. No market price is invented."""

from decimal import Decimal

import pytest

from finance.bond_lifecycle import bond_coupon_cash, bond_redemption_unit_price

PRICE = Decimal("0.000001")


def test_coupon_posts_the_net_and_keeps_signed_withholding():
    credited = bond_coupon_cash(amount=Decimal("10.00"), withholding=Decimal("2.00"))
    assert credited.posted == Decimal("10.00")
    assert credited.gross == Decimal("12.00")
    assert credited.withholding == Decimal("2.00")
    refunded = bond_coupon_cash(amount=Decimal("10.00"), withholding=Decimal("-1.00"))
    assert refunded.posted == Decimal("10.00")
    assert refunded.gross == Decimal("9.00")
    assert refunded.posted - refunded.withholding != refunded.posted


def test_coupon_rejects_a_non_positive_gross_or_credit():
    with pytest.raises(ValueError):
        bond_coupon_cash(amount=Decimal("-1"), withholding=Decimal("0"))
    with pytest.raises(ValueError):
        bond_coupon_cash(amount=Decimal("5.00"), withholding=Decimal("-5.00"))


def test_redemption_price_matches_principal_exactly():
    price = bond_redemption_unit_price(
        quantity=Decimal("10"),
        principal=Decimal("1000.00"),
        price_quantum=PRICE,
    )
    assert price == Decimal("100.000000")
    assert price * Decimal("10") == Decimal("1000.00")


def test_redemption_price_is_refused_when_it_would_round():
    with pytest.raises(ValueError):
        bond_redemption_unit_price(
            quantity=Decimal("3"),
            principal=Decimal("100.00"),
            price_quantum=PRICE,
        )
