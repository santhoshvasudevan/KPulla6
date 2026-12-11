"""Proven refund roles for realized performance (#99)."""

from finance.realized_charges import (
    SERVICE_FEE_REFUND,
    TAX_REFUND,
    proven_refund_role,
)


def test_service_fee_refund_role_is_proven():
    assert proven_refund_role("FEE_REFUND") == SERVICE_FEE_REFUND


def test_tax_refund_role_is_proven():
    assert proven_refund_role("TAX_REFUND") == TAX_REFUND


def test_unclassified_roles_are_not_refunds():
    assert proven_refund_role(None) is None
    assert proven_refund_role("") is None
    assert proven_refund_role("CASH_DEPOSIT") is None
    assert proven_refund_role("FEE") is None
    assert proven_refund_role("ADJUSTMENT") is None
