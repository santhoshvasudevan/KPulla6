from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from portfolios.seed import ensure_default_portfolio


@pytest.mark.django_db
def test_withdrawal_over_known_contributions_returns_review_warning(api_client, seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("10000"),
    )
    # Simulate profit-funded available cash (internal, not a contribution).
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 15),
        currency="EUR",
        entry_type=CashEntryType.SELL_SETTLEMENT,
        amount=Decimal("5000"),
    )
    res = api_client.post(
        "/api/v1/cash/withdrawals",
        {
            "portfolio_id": portfolio.id,
            "date": "2026-01-20",
            "currency": "EUR",
            "amount": "12000",
            "source_of_funds": "test",
        },
        format="json",
    )
    assert res.status_code == 201
    payload = res.json()
    assert payload["entry_type"] == "CASH_WITHDRAWAL"
    assert payload["review_warning"] is not None
    assert payload["review_warning"]["code"] == "withdrawals_exceed_recorded_contributions"
    assert payload["review_warning"]["known_net_contributions"] == pytest.approx(-2000.0)


@pytest.mark.django_db
def test_insufficient_cash_withdrawal_is_rejected_without_record(api_client, seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000"),
    )
    before = CashLedgerEntry.objects.filter(portfolio=portfolio).count()
    res = api_client.post(
        "/api/v1/cash/withdrawals",
        {
            "portfolio_id": portfolio.id,
            "date": "2026-01-10",
            "currency": "EUR",
            "amount": "1500",
        },
        format="json",
    )
    assert res.status_code == 400
    after = CashLedgerEntry.objects.filter(portfolio=portfolio).count()
    assert after == before


@pytest.mark.django_db
def test_bank_manual_withdrawal_can_include_review_warning(api_client, seeded, test_user):
    from debt.services import create_bank_account

    portfolio = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user,
        name="Review Bank",
        institution_name="Test",
        account_number="rw-1",
        currency="EUR",
    )
    deposit = api_client.post(
        "/api/v1/cash-movements",
        {
            "bank_account_id": bank.id,
            "movement_type": "MANUAL_DEPOSIT",
            "amount": "10000",
            "movement_date": "2026-01-01",
            "portfolio_id": portfolio.id,
        },
        format="json",
    )
    assert deposit.status_code == 201
    adjustment = api_client.post(
        "/api/v1/cash-movements",
        {
            "bank_account_id": bank.id,
            "movement_type": "ADJUSTMENT",
            "amount": "5000",
            "movement_date": "2026-01-10",
            "direction": "CREDIT",
            "portfolio_id": portfolio.id,
            "description": "non-contribution credit",
        },
        format="json",
    )
    assert adjustment.status_code == 201
    res = api_client.post(
        "/api/v1/cash-movements",
        {
            "bank_account_id": bank.id,
            "movement_type": "MANUAL_WITHDRAWAL",
            "amount": "12000",
            "movement_date": "2026-01-20",
            "portfolio_id": portfolio.id,
            "description": "profit funded",
        },
        format="json",
    )
    assert res.status_code == 201
    assert res.json()["review_warning"] is not None
    assert res.json()["review_warning"]["code"] == "withdrawals_exceed_recorded_contributions"
