from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from fx.services import upsert_fx_rate
from portfolios.seed import ensure_default_portfolio


@pytest.mark.django_db
def test_net_contributions_reports_gross_and_net(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("10000"),
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 2, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_WITHDRAWAL,
        amount=Decimal("-3000"),
    )
    res = api_client.get("/api/v1/portfolio/net-contributions?display_currency=EUR")
    assert res.status_code == 200
    data = res.json()
    assert data["gross_contributions"] == 10000.0
    assert data["gross_withdrawals"] == 3000.0
    assert data["net_contributions"] == 7000.0


@pytest.mark.django_db
def test_net_contributions_missing_fx_returns_unavailable(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="INR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("10000"),
    )
    res = api_client.get("/api/v1/portfolio/net-contributions?display_currency=EUR")
    assert res.status_code == 200
    data = res.json()
    assert data["net_contributions"] is None
    assert data["coverage_status"] == "needs_review"


@pytest.mark.django_db
def test_net_contributions_fx_converts_historical_dates(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="INR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("10000"),
    )
    upsert_fx_rate(from_currency="INR", to_currency="EUR", row_date=date(2026, 1, 1), rate=Decimal("0.01"))
    res = api_client.get("/api/v1/portfolio/net-contributions?display_currency=EUR")
    assert res.status_code == 200
    data = res.json()
    assert data["gross_contributions"] == pytest.approx(100.0)
