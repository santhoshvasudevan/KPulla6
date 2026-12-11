"""#99 — recorded costs, sale withholding, and proven refunds join realized performance once."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from market_data.models import AssetType, HistoricalPrice
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from tests.conftest import cached_mf_nav
from transactions.models import BrokerImportComponent, BrokerTradeImportProposal

DAY = date(2026, 6, 15)


def _summary(api_client, **params):
    query = {"include_timeseries": "false", "display_currency": "EUR", **params}
    response = api_client.get("/api/v1/portfolio/summary", query)
    assert response.status_code == 200, response.content
    return response.json()


def _line(body, key):
    rows = {row["key"]: row for row in body["realized_breakdown"]["lines"]}
    return rows[key]


def _portfolio(user, *, name="Main", cash_aware=True, currency="EUR"):
    portfolio = ensure_default_portfolio(user)
    portfolio.name = name
    portfolio.cash_aware_enabled = cash_aware
    portfolio.base_currency = currency
    portfolio.save(update_fields=["name", "cash_aware_enabled", "base_currency", "updated_at"])
    return portfolio


def _other(user, name, *, currency="EUR"):
    return Portfolio.objects.create(
        user=user,
        name=name,
        base_currency=currency,
        is_active=True,
        cash_aware_enabled=True,
    )


def _price(symbol="AAPL", close="12"):
    HistoricalPrice.objects.update_or_create(
        asset_symbol=symbol,
        date=DAY,
        defaults={
            "close_price": Decimal(close),
            "currency": "EUR",
            "source": "test",
            "asset_type": AssetType.STOCK,
        },
    )


def _ledger(portfolio, entry_type, amount, *, currency="EUR", day=DAY, linked=None):
    return CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=day,
        currency=currency,
        entry_type=entry_type,
        amount=Decimal(amount),
        linked_transaction=linked,
    )


def _proposal(user, portfolio):
    return BrokerTradeImportProposal.objects.create(
        user=user,
        portfolio=portfolio,
        file_sha256="d" * 64,
        history_digest="e" * 64,
        plan_digest="f" * 64,
        source_text="synthetic",
        status=BrokerTradeImportProposal.Status.APPLIED,
    )


def _role(portfolio, proposal, entry, role, reference):
    BrokerImportComponent.objects.create(
        portfolio=portfolio,
        proposal=proposal,
        provider_reference=reference,
        component_role=role,
        content_digest=reference.ljust(64, "0")[:64],
        source_row=1,
        source_line="",
        normalized_json={"role": role, "posted": format(entry.amount, "f")},
        ledger_entry=entry,
    )


@pytest.mark.django_db
def test_fractional_sale_deducts_paid_fee_and_withholding_once(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    _price(close="10")
    _ledger(portfolio, CashEntryType.CASH_DEPOSIT, "1000", day=date(2026, 5, 1))
    buy = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-01",
            "type": "BUY",
            "quantity": "1.5",
            "price_per_share": "10",
            "currency": "EUR",
            "fees": "0.25",
        },
        format="json",
    )
    assert buy.status_code == 201, buy.content
    sell = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-10",
            "type": "SELL",
            "quantity": "0.5",
            "price_per_share": "12",
            "currency": "EUR",
            "fees": "0.10",
            "actual_cash_received": "5.70",
        },
        format="json",
    )
    assert sell.status_code == 201, sell.content

    body = _summary(api_client, portfolio_id=portfolio.id)
    assert _line(body, "sale_gains")["label"] == "Sale gains"
    assert _line(body, "sale_gains")["net"] == pytest.approx(1)
    assert _line(body, "trading_costs")["label"] == "Trading costs"
    assert _line(body, "trading_costs")["net"] == pytest.approx(-0.35)
    assert _line(body, "sale_withholding")["label"] == "Sale withholding"
    assert _line(body, "sale_withholding")["net"] == pytest.approx(-0.20)
    assert _line(body, "refunds")["net"] == pytest.approx(0)
    assert body["realized_pl"] == pytest.approx(0.45)
    assert body["total_invested"] == pytest.approx(10)
    assert body["total_pl"] == pytest.approx(body["realized_pl"] + body["unrealized_pl"])
    contributions = api_client.get(
        "/api/v1/portfolio/net-contributions",
        {"portfolio_id": portfolio.id, "display_currency": "EUR"},
    )
    assert contributions.status_code == 200
    assert contributions.json()["net_contributions"] == pytest.approx(1000)


@pytest.mark.django_db
def test_signed_sale_tax_refund_is_added_once_on_a_legacy_book(api_client, seeded, test_user):
    portfolio = _portfolio(test_user, cash_aware=False)
    buy = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-01",
            "type": "BUY",
            "quantity": "2",
            "price_per_share": "50",
            "currency": "EUR",
            "fees": "0",
        },
        format="json",
    )
    assert buy.status_code == 201, buy.content
    sell = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-10",
            "type": "SELL",
            "quantity": "2",
            "price_per_share": "50",
            "currency": "EUR",
            "fees": "0",
            "actual_cash_received": "101.25",
        },
        format="json",
    )
    assert sell.status_code == 201, sell.content
    assert not CashLedgerEntry.objects.filter(portfolio=portfolio).exists()
    body = _summary(api_client, portfolio_id=portfolio.id)
    assert _line(body, "sale_gains")["net"] == pytest.approx(0)
    assert _line(body, "refunds")["net"] == pytest.approx(1.25)
    assert _line(body, "sale_withholding")["net"] == pytest.approx(0)
    assert body["realized_pl"] == pytest.approx(1.25)
    assert body["total_pl"] == pytest.approx(body["realized_pl"] + body["unrealized_pl"])


@pytest.mark.django_db
def test_proven_refunds_are_not_funding_and_unclassified_cash_is_not_a_refund(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user)
    other = _other(test_user, "Second")
    _ledger(portfolio, CashEntryType.CASH_DEPOSIT, "100", day=date(2026, 5, 1))
    _ledger(portfolio, CashEntryType.FEE, "-3")
    _ledger(portfolio, CashEntryType.ADJUSTMENT, "4")
    naked = _ledger(portfolio, CashEntryType.TAX_RELEASED, "9")
    fee_refund = _ledger(portfolio, CashEntryType.FEE_REFUND, "1.50")
    tax_refund = _ledger(portfolio, CashEntryType.TAX_RELEASED, "2")
    misread = _ledger(portfolio, CashEntryType.TAX_RELEASED, "8")
    proposal = _proposal(test_user, portfolio)
    _role(portfolio, proposal, fee_refund, "FEE_REFUND", "FEE-REF")
    _role(portfolio, proposal, tax_refund, "TAX_REFUND", "TAX-REF")
    _role(portfolio, proposal, misread, "FEE_REFUND", "NOT-A-FEE")
    imported = _ledger(portfolio, CashEntryType.DIVIDEND_CASH, "10")
    BrokerImportComponent.objects.create(
        portfolio=portfolio,
        proposal=proposal,
        provider_reference="DIV-FEE",
        component_role="DIVIDEND",
        content_digest="1" * 64,
        source_row=2,
        source_line="",
        normalized_json={"role": "DIVIDEND", "posted": "10", "fee": "0.50", "tax": "1.00"},
        ledger_entry=imported,
    )
    _ledger(other, CashEntryType.FEE, "-2")

    body = _summary(api_client, portfolio_id=portfolio.id)
    assert _line(body, "trading_costs")["net"] == pytest.approx(-3)
    assert _line(body, "refunds")["net"] == pytest.approx(3.5)
    assert _line(body, "dividends")["net"] == pytest.approx(10)
    assert _line(body, "standalone_tax")["net"] == pytest.approx(0)
    assert naked.amount == Decimal("9")
    assert body["realized_pl"] == pytest.approx(10.5)
    contributions = api_client.get(
        "/api/v1/portfolio/net-contributions",
        {"portfolio_id": portfolio.id, "display_currency": "EUR"},
    )
    assert contributions.status_code == 200, contributions.content
    reported = contributions.json()["net_contributions"]
    assert reported == pytest.approx(100) or reported == pytest.approx(104)
    assert reported != pytest.approx(100 + 4 + 1.5 + 2 + 9)

    other_body = _summary(api_client, portfolio_id=other.id)
    assert _line(other_body, "trading_costs")["net"] == pytest.approx(-2)
    combined = _summary(api_client, portfolio_scope="all")
    assert _line(combined, "trading_costs")["net"] == pytest.approx(-5)
    assert _line(combined, "refunds")["net"] == pytest.approx(3.5)
    assert combined["realized_pl"] == pytest.approx(body["realized_pl"] + other_body["realized_pl"])
    assert combined["total_pl"] == pytest.approx(combined["realized_pl"] + combined["unrealized_pl"])


@pytest.mark.django_db
def test_convertible_fee_stays_when_a_sibling_has_no_fx(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    missing = _other(test_user, "Missing fee FX")
    _ledger(portfolio, CashEntryType.FEE, "-2", currency="EUR")
    _ledger(portfolio, CashEntryType.FEE, "-3", currency="USD")
    _ledger(missing, CashEntryType.FEE, "-4", currency="USD")

    body = _summary(api_client, portfolio_id=portfolio.id)
    costs = _line(body, "trading_costs")
    assert costs["net"] == pytest.approx(-2)
    assert costs["detail_status"] == "fx_partial"
    assert body["realized_breakdown"]["fx_status"] == "fx_partial"
    assert body["realized_pl"] == pytest.approx(-2)
    assert body["total_pl"] == pytest.approx(body["realized_pl"] + body["unrealized_pl"])

    missing_body = _summary(api_client, portfolio_id=missing.id)
    assert _line(missing_body, "trading_costs")["net"] is None
    assert _line(missing_body, "trading_costs")["detail_status"] == "fx_unavailable"
    assert missing_body["realized_pl"] == pytest.approx(0)

    combined = _summary(api_client, portfolio_scope="all")
    assert _line(combined, "trading_costs")["net"] == pytest.approx(-2)
    assert _line(combined, "trading_costs")["detail_status"] == "fx_partial"
    assert combined["realized_pl"] == pytest.approx(-2)
    assert combined["total_pl"] == pytest.approx(combined["realized_pl"] + combined["unrealized_pl"])


@pytest.mark.django_db
def test_mutual_fund_fee_reduces_portfolio_realized_and_not_nav_only_metrics(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user, cash_aware=False, currency="INR")
    payload = {
        "portfolio_id": portfolio.id,
        "asset_type": "MUTUAL_FUND",
        "scheme_code": "120503",
        "scheme_name": "Test Direct Growth Fund",
        "folio_number": "FOLIO-99",
        "type": "BUY",
        "investment_date": "2026-03-10",
        "nav_date": "2026-03-15",
        "nav": "42.500000",
        "units_allotted": "100.00000000",
        "paid_value": "4255.00",
        "market_value": "4250.00",
        "fund_house": "Test AMC",
        "fees": "5.00",
    }
    cached_mf_nav(payload["scheme_code"], payload["nav_date"], payload["nav"])
    created = api_client.post("/api/v1/transactions", payload, format="json")
    assert created.status_code == 201, created.content

    body = _summary(api_client, portfolio_id=portfolio.id, display_currency="INR")
    assert _line(body, "trading_costs")["net"] == pytest.approx(-5)
    assert _line(body, "sale_gains")["net"] == pytest.approx(0)
    assert body["realized_pl"] == pytest.approx(-5)
    assert body["total_invested"] == pytest.approx(4250)

    metrics = api_client.get(
        "/api/v1/analytics/assets/120503/performance-metrics",
        {"range": "ALL", "portfolio_id": portfolio.id},
    )
    assert metrics.status_code == 200, metrics.content
    assert metrics.json()["metrics"]["return"]["xirr"] is None
