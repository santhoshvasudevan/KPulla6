"""#98 — net credited income joins realized performance once, with a breakdown."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from debt.interest_payment_services import create_fixed_deposit_interest_payment
from debt.models import CashMovement, CashMovementDirection, CashMovementType
from debt.reversal_services import reverse_fixed_deposit_interest_payment
from debt.services import create_fixed_deposit, update_bank_account
from debt.settlement_services import create_fixed_deposit_settlement
from market_data.models import AssetType, HistoricalPrice
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from tests.debt_test_helpers import create_test_bank_account, fund_bank_account
from transactions.models import BrokerImportComponent, BrokerTradeImportProposal, Transaction, TransactionType

DAY = date(2026, 6, 15)


def _summary(api_client, **params):
    query = {"include_timeseries": "false", "display_currency": "EUR", **params}
    response = api_client.get("/api/v1/portfolio/summary", query)
    assert response.status_code == 200, response.content
    return response.json()


def _line(body, key):
    rows = {row["key"]: row for row in body["realized_breakdown"]["lines"]}
    return rows[key]


def _portfolio(user, *, name="Main", cash_aware=True):
    portfolio = ensure_default_portfolio(user)
    portfolio.name = name
    portfolio.cash_aware_enabled = cash_aware
    portfolio.base_currency = "EUR"
    portfolio.save(update_fields=["name", "cash_aware_enabled", "base_currency", "updated_at"])
    return portfolio


def _other_portfolio(user, name):
    return Portfolio.objects.create(
        user=user,
        name=name,
        base_currency="EUR",
        is_active=True,
        cash_aware_enabled=True,
    )


def _price(symbol="AAPL"):
    HistoricalPrice.objects.update_or_create(
        asset_symbol=symbol,
        date=DAY,
        defaults={
            "close_price": Decimal("150"),
            "currency": "EUR",
            "source": "test",
            "asset_type": AssetType.STOCK,
        },
    )


def _ledger(portfolio, entry_type, amount, *, currency="EUR", day=DAY):
    return CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=day,
        currency=currency,
        entry_type=entry_type,
        amount=Decimal(amount),
    )


def _proposal(user, portfolio):
    return BrokerTradeImportProposal.objects.create(
        user=user,
        portfolio=portfolio,
        file_sha256="a" * 64,
        history_digest="b" * 64,
        plan_digest="c" * 64,
        source_text="synthetic",
        status=BrokerTradeImportProposal.Status.APPLIED,
    )


def _dividend_row(portfolio, *, gross, tax, symbol="AAPL", currency="EUR"):
    return Transaction.objects.create(
        portfolio=portfolio,
        asset_symbol=symbol,
        date=DAY,
        type=TransactionType.DIVIDEND,
        quantity=Decimal("0"),
        price_per_share=Decimal("0"),
        currency=currency,
        fees=Decimal("0"),
        dividend_gross=Decimal(gross),
        dividend_tax_withheld=tax,
    )


NATIVE_HEADER = (
    "date;status;reference;description;instrument type;action;isin;"
    "quantity;price;amount;fee;tax;currency\n"
)


def _imported_dividend(user, portfolio, *, tax_cell, reference):
    entry = _ledger(portfolio, CashEntryType.DIVIDEND_CASH, "10")
    source_line = ";".join(
        [
            "2026-06-15",
            "executed",
            reference,
            "Example",
            "cash",
            "dividend",
            "",
            "",
            "",
            "10,00",
            "0,00",
            tax_cell,
            "EUR",
        ]
    )
    proposal = _proposal(user, portfolio)
    proposal.source_text = NATIVE_HEADER + source_line + "\n"
    proposal.save(update_fields=["source_text"])
    BrokerImportComponent.objects.create(
        portfolio=portfolio,
        proposal=proposal,
        provider_reference=reference,
        component_role="DIVIDEND",
        content_digest=reference.ljust(64, "0")[:64],
        source_row=1,
        source_line=source_line,
        normalized_json={
            "role": "DIVIDEND",
            "posted": "10",
            "amount": "10",
            "tax": "0",
        },
        ledger_entry=entry,
    )
    return entry


def _component(proposal, entry, *, role, reference, tax):
    normalized = {
        "role": role,
        "posted": format(entry.amount, "f"),
        "amount": format(entry.amount, "f"),
    }
    if tax is not None:
        normalized["tax"] = tax
    return BrokerImportComponent.objects.create(
        portfolio=entry.portfolio,
        proposal=proposal,
        provider_reference=reference,
        component_role=role,
        content_digest=reference.ljust(64, "0")[:64],
        source_row=1,
        source_line="",
        normalized_json=normalized,
        ledger_entry=entry,
    )


def _savings(user, bank, portfolio, amount, *, day=DAY):
    return CashMovement.objects.create(
        user=user,
        bank_account=bank,
        portfolio=portfolio,
        movement_type=CashMovementType.SAVINGS_INTEREST,
        amount=Decimal(amount),
        direction=CashMovementDirection.CREDIT,
        currency=bank.currency,
        movement_date=day,
        description="Savings interest",
    )


def _eur_fd(user, portfolio, bank, principal="1000"):
    fund_bank_account(user, bank, "5000", movement_date=date(2026, 1, 1))
    return create_fixed_deposit(
        user,
        portfolio_id=portfolio.id,
        bank_account_id=bank.id,
        institution_name="Bank",
        deposit_account_number=f"FD-{bank.id}",
        principal_amount=Decimal(principal),
        currency="EUR",
        interest_rate_percent=Decimal("2"),
        interest_payout_frequency="QUARTERLY",
        investment_date=date(2026, 1, 2),
        maturity_date=date(2027, 1, 2),
    )


@pytest.mark.django_db
def test_mixed_income_joins_realized_once_and_stays_out_of_contributions(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    other = _other_portfolio(test_user, "Second")
    _price()
    _ledger(portfolio, CashEntryType.CASH_DEPOSIT, "5000", day=date(2026, 5, 1))

    buy = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-01",
            "type": "BUY",
            "quantity": "10",
            "price_per_share": "100",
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
            "quantity": "4",
            "price_per_share": "150",
            "currency": "EUR",
            "fees": "10",
        },
        format="json",
    )
    assert sell.status_code == 201, sell.content
    dividend = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-12",
            "type": "DIVIDEND",
            "currency": "EUR",
            "dividend_gross": "25.00",
            "dividend_tax_withheld": "6.60",
        },
        format="json",
    )
    assert dividend.status_code == 201, dividend.content
    other_dividend = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": other.id,
            "asset_symbol": "MSFT",
            "date": "2026-06-12",
            "type": "DIVIDEND",
            "currency": "EUR",
            "dividend_gross": "4.00",
            "dividend_tax_withheld": "0",
        },
        format="json",
    )
    assert other_dividend.status_code == 201, other_dividend.content

    proposal = _proposal(test_user, portfolio)
    imported_dividend = _ledger(portfolio, CashEntryType.DIVIDEND_CASH, "10")
    _component(proposal, imported_dividend, role="DIVIDEND", reference="DIV-1", tax="2.0000")
    coupon_known = _ledger(portfolio, CashEntryType.COUPON, "10")
    _component(proposal, coupon_known, role="COUPON", reference="CPN-1", tax="0")
    coupon_refund = _ledger(portfolio, CashEntryType.COUPON, "8")
    _component(proposal, coupon_refund, role="COUPON", reference="CPN-2", tax="-1.0000")
    interest = _ledger(portfolio, CashEntryType.INTEREST, "5")
    _component(proposal, interest, role="INTEREST", reference="INT-1", tax="1.0000")
    void_interest = _ledger(portfolio, CashEntryType.INTEREST, "7", day=date(2026, 6, 11))
    _ledger_reversal = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=DAY,
        currency="EUR",
        entry_type=CashEntryType.ADJUSTMENT,
        amount=Decimal("-7"),
        is_reversal=True,
        reverses=void_interest,
        reversal_reason="void interest",
    )
    assert _ledger_reversal.reverses_id == void_interest.id
    _ledger(portfolio, CashEntryType.TAX, "-4")
    _ledger(portfolio, CashEntryType.FEE, "-1")

    included = create_test_bank_account(
        test_user,
        portfolio=portfolio,
        currency="EUR",
        account_number="sav-included",
        name="Included savings",
    )
    _savings(test_user, included, portfolio, "0.40")
    void_savings = _savings(test_user, included, portfolio, "3.00", day=date(2026, 6, 2))
    CashMovement.objects.create(
        user=test_user,
        bank_account=included,
        portfolio=portfolio,
        movement_type=CashMovementType.REVERSAL,
        amount=Decimal("3.00"),
        direction=CashMovementDirection.DEBIT,
        currency="EUR",
        movement_date=DAY,
        is_reversal=True,
        reverses=void_savings,
        reversal_reason="void savings interest",
    )
    update_bank_account(test_user, included.id, include_in_portfolio_value=True)

    excluded = create_test_bank_account(
        test_user,
        portfolio=portfolio,
        currency="EUR",
        account_number="sav-excluded",
        name="Excluded savings",
    )
    _savings(test_user, excluded, portfolio, "9.00")

    fd_bank = create_test_bank_account(
        test_user,
        portfolio=portfolio,
        currency="EUR",
        account_number="fd-bank",
        name="FD bank",
    )
    fd = _eur_fd(test_user, portfolio, fd_bank)
    payment = create_fixed_deposit_interest_payment(
        test_user,
        fd.id,
        payment_date=date(2026, 4, 1),
        gross_interest=Decimal("25"),
        tax_withheld=Decimal("5"),
    )
    assert payment.payment.cash_movement.movement_type == CashMovementType.FD_INTEREST

    body = _summary(api_client, portfolio_id=portfolio.id)
    assert _line(body, "sale_gains")["label"] == "Sale gains"
    assert _line(body, "sale_gains")["net"] == pytest.approx(200)
    dividends = _line(body, "dividends")
    assert dividends["label"] == "Dividends"
    assert dividends["net"] == pytest.approx(28.4)
    assert dividends["gross"] == pytest.approx(37)
    assert dividends["withholding"] == pytest.approx(8.6)
    coupons = _line(body, "coupons")
    assert coupons["label"] == "Bond coupons"
    assert coupons["net"] == pytest.approx(18)
    assert coupons["gross"] == pytest.approx(17)
    assert coupons["withholding"] == pytest.approx(-1)
    broker_interest = _line(body, "broker_cash_interest")
    assert broker_interest["label"] == "Broker cash interest"
    assert broker_interest["net"] == pytest.approx(5)
    assert broker_interest["gross"] == pytest.approx(6)
    assert broker_interest["withholding"] == pytest.approx(1)
    savings = _line(body, "savings_cash_interest")
    assert savings["label"] == "Savings cash interest"
    assert savings["net"] == pytest.approx(0.4)
    assert savings["gross"] is None
    assert savings["withholding"] is None
    assert savings["detail_status"] == "net_only"
    fd_income = _line(body, "fixed_deposit_income")
    assert fd_income["label"] == "Fixed-deposit income"
    assert fd_income["net"] == pytest.approx(20)
    assert fd_income["gross"] == pytest.approx(25)
    assert fd_income["withholding"] == pytest.approx(5)

    assert _line(body, "trading_costs")["net"] == pytest.approx(-11)
    assert _line(body, "sale_withholding")["net"] == pytest.approx(0)
    assert _line(body, "standalone_tax")["net"] == pytest.approx(-4)
    assert _line(body, "refunds")["net"] == pytest.approx(0)
    assert body["realized_pl"] == pytest.approx(256.8)
    assert body["unrealized_pl"] == pytest.approx(300)
    assert body["total_pl"] == pytest.approx(body["realized_pl"] + body["unrealized_pl"])
    assert body["total_invested"] == pytest.approx(1600)
    assert body["current_value"] - body["total_invested"] != pytest.approx(body["unrealized_pl"])

    contributions = api_client.get(
        "/api/v1/portfolio/net-contributions",
        {"portfolio_id": portfolio.id, "display_currency": "EUR"},
    )
    assert contributions.status_code == 200, contributions.content
    assert contributions.json()["net_contributions"] == pytest.approx(5000)

    other_body = _summary(api_client, portfolio_id=other.id)
    assert _line(other_body, "dividends")["net"] == pytest.approx(4)
    assert _line(other_body, "sale_gains")["net"] == pytest.approx(0)
    assert other_body["realized_pl"] == pytest.approx(4)

    combined = _summary(api_client, portfolio_scope="all")
    assert combined["realized_pl"] == pytest.approx(body["realized_pl"] + other_body["realized_pl"])
    assert _line(combined, "dividends")["net"] == pytest.approx(32.4)
    assert _line(combined, "fixed_deposit_income")["net"] == pytest.approx(20)
    assert _line(combined, "savings_cash_interest")["net"] == pytest.approx(0.4)


@pytest.mark.django_db
def test_missing_tax_detail_is_not_invented(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    _ledger(portfolio, CashEntryType.INTEREST, "5")
    body = _summary(api_client, portfolio_id=portfolio.id)
    interest = _line(body, "broker_cash_interest")
    assert interest["net"] == pytest.approx(5)
    assert interest["gross"] is None
    assert interest["withholding"] is None
    assert interest["detail_status"] == "net_only"
    assert body["realized_pl"] == pytest.approx(5)


@pytest.mark.django_db
def test_legacy_dividend_without_gross_is_not_invented(api_client, seeded, test_user):
    portfolio = _portfolio(test_user, cash_aware=False)
    response = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-01",
            "type": "DIVIDEND",
            "quantity": "5",
            "price_per_share": "2",
            "currency": "EUR",
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    body = _summary(api_client, portfolio_id=portfolio.id)
    assert _line(body, "dividends")["net"] == pytest.approx(0)
    assert _line(body, "dividends")["detail_status"] == "none"
    assert body["realized_pl"] == pytest.approx(0)
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.DIVIDEND_CASH).exists()


@pytest.mark.django_db
def test_unknown_dividend_withholding_is_not_reported_as_zero(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    _dividend_row(portfolio, gross="25", tax=None, symbol="AAPL")
    body = _summary(api_client, portfolio_id=portfolio.id)
    dividends = _line(body, "dividends")
    assert dividends["net"] == pytest.approx(25)
    assert dividends["gross"] == pytest.approx(25)
    assert dividends["withholding"] is None
    assert dividends["detail_status"] == "withholding_unavailable"
    assert body["realized_pl"] == pytest.approx(25)
    assert body["total_pl"] == pytest.approx(body["realized_pl"] + body["unrealized_pl"])


@pytest.mark.django_db
def test_explicit_zero_dividend_withholding_stays_zero(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    _dividend_row(portfolio, gross="4", tax=Decimal("0"), symbol="MSFT")
    body = _summary(api_client, portfolio_id=portfolio.id)
    dividends = _line(body, "dividends")
    assert dividends["net"] == pytest.approx(4)
    assert dividends["gross"] == pytest.approx(4)
    assert dividends["withholding"] == pytest.approx(0)
    assert dividends["detail_status"] == "gross_and_withholding"
    assert body["realized_pl"] == pytest.approx(4)
    assert body["total_pl"] == pytest.approx(body["realized_pl"] + body["unrealized_pl"])


@pytest.mark.django_db
def test_blank_imported_tax_is_not_explicit_zero(api_client, seeded, test_user):
    blank_portfolio = _portfolio(test_user, name="Blank tax")
    zero_portfolio = _other_portfolio(test_user, "Explicit zero")
    _imported_dividend(test_user, blank_portfolio, tax_cell="", reference="DIV-BLANK")
    _imported_dividend(test_user, zero_portfolio, tax_cell="0,00", reference="DIV-ZERO")

    blank = _summary(api_client, portfolio_id=blank_portfolio.id)
    blank_dividends = _line(blank, "dividends")
    assert blank_dividends["net"] == pytest.approx(10)
    assert blank_dividends["gross"] is None
    assert blank_dividends["withholding"] is None
    assert blank_dividends["detail_status"] == "net_only"
    assert blank["realized_pl"] == pytest.approx(10)

    zero = _summary(api_client, portfolio_id=zero_portfolio.id)
    zero_dividends = _line(zero, "dividends")
    assert zero_dividends["net"] == pytest.approx(10)
    assert zero_dividends["gross"] == pytest.approx(10)
    assert zero_dividends["withholding"] == pytest.approx(0)
    assert zero_dividends["detail_status"] == "gross_and_withholding"
    assert zero["realized_pl"] == pytest.approx(10)


@pytest.mark.django_db
def test_convertible_sibling_stays_in_realized_when_one_event_lacks_fx(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user)
    missing_only = _other_portfolio(test_user, "Missing FX")
    _dividend_row(portfolio, gross="10", tax=Decimal("0"), symbol="AAPL", currency="EUR")
    _dividend_row(portfolio, gross="4", tax=Decimal("0"), symbol="MSFT", currency="USD")
    _dividend_row(missing_only, gross="7", tax=Decimal("0"), symbol="IBM", currency="USD")

    body = _summary(api_client, portfolio_id=portfolio.id)
    dividends = _line(body, "dividends")
    assert dividends["net"] == pytest.approx(10)
    assert dividends["gross"] == pytest.approx(10)
    assert dividends["withholding"] == pytest.approx(0)
    assert dividends["detail_status"] == "fx_partial"
    assert body["realized_breakdown"]["fx_status"] == "fx_partial"
    assert body["fx_status"] == "fx_partial"
    assert body["realized_pl"] == pytest.approx(10)
    assert body["unrealized_pl"] == pytest.approx(0)
    assert body["total_pl"] == pytest.approx(body["realized_pl"] + body["unrealized_pl"])
    assert any("only the converted amount" in warning for warning in body["warnings"])

    missing = _summary(api_client, portfolio_id=missing_only.id)
    missing_dividends = _line(missing, "dividends")
    assert missing_dividends["net"] is None
    assert missing_dividends["gross"] is None
    assert missing_dividends["withholding"] is None
    assert missing_dividends["detail_status"] == "fx_unavailable"
    assert missing["realized_breakdown"]["fx_status"] == "fx_unavailable"
    assert missing["realized_pl"] == pytest.approx(0)
    assert missing["total_pl"] == pytest.approx(missing["realized_pl"] + missing["unrealized_pl"])
    assert any("Unconverted income" in warning for warning in missing["warnings"])

    combined = _summary(api_client, portfolio_scope="all")
    combined_dividends = _line(combined, "dividends")
    assert combined_dividends["net"] == pytest.approx(10)
    assert combined_dividends["detail_status"] == "fx_partial"
    assert combined["realized_breakdown"]["fx_status"] == "fx_partial"
    assert combined["realized_pl"] == pytest.approx(body["realized_pl"] + missing["realized_pl"])
    assert combined["total_pl"] == pytest.approx(combined["realized_pl"] + combined["unrealized_pl"])


@pytest.mark.django_db
def test_unconverted_income_stays_unavailable(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    _ledger(portfolio, CashEntryType.INTEREST, "3", currency="USD")
    body = _summary(api_client, portfolio_id=portfolio.id)
    interest = _line(body, "broker_cash_interest")
    assert interest["net"] is None
    assert interest["gross"] is None
    assert interest["withholding"] is None
    assert interest["detail_status"] == "fx_unavailable"
    assert body["realized_pl"] == pytest.approx(0)
    assert body["fx_status"] == "fx_unavailable"
    assert any("Unconverted income" in warning for warning in body["warnings"])


@pytest.mark.django_db
def test_reversed_fd_income_is_omitted_and_its_cash_is_not_savings(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    bank = create_test_bank_account(
        test_user,
        portfolio=portfolio,
        currency="EUR",
        account_number="fd-reverse",
        name="FD reverse",
    )
    fd = _eur_fd(test_user, portfolio, bank, principal="1000")
    created = create_fixed_deposit_interest_payment(
        test_user,
        fd.id,
        payment_date=date(2026, 4, 1),
        gross_interest=Decimal("25"),
        tax_withheld=Decimal("5"),
    )
    before = _summary(api_client, portfolio_id=portfolio.id)
    assert _line(before, "fixed_deposit_income")["net"] == pytest.approx(20)
    assert _line(before, "savings_cash_interest")["net"] == pytest.approx(0)

    reverse_fixed_deposit_interest_payment(
        test_user,
        created.payment.id,
        reason="posted in error",
    )
    after = _summary(api_client, portfolio_id=portfolio.id)
    assert _line(after, "fixed_deposit_income")["net"] == pytest.approx(0)
    assert _line(after, "savings_cash_interest")["net"] == pytest.approx(0)
    assert after["realized_pl"] == pytest.approx(0)


@pytest.mark.django_db
def test_fd_settlement_counts_interest_and_not_principal(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    bank = create_test_bank_account(
        test_user,
        portfolio=portfolio,
        currency="EUR",
        account_number="fd-settle",
        name="FD settle",
    )
    fd = _eur_fd(test_user, portfolio, bank, principal="1000")
    create_fixed_deposit_settlement(
        test_user,
        fd.id,
        settlement_type="MATURITY",
        settlement_date=date(2026, 6, 1),
        principal_returned=Decimal("1000"),
        gross_interest=Decimal("30"),
        tax_withheld=Decimal("5"),
    )
    body = _summary(api_client, portfolio_id=portfolio.id)
    assert _line(body, "fixed_deposit_income")["net"] == pytest.approx(25)
    assert _line(body, "fixed_deposit_income")["gross"] == pytest.approx(30)
    assert _line(body, "fixed_deposit_income")["withholding"] == pytest.approx(5)
    assert _line(body, "savings_cash_interest")["net"] == pytest.approx(0)
    assert body["realized_pl"] == pytest.approx(25)


@pytest.mark.django_db
def test_redemption_principal_is_sale_cash_not_income(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    _price("BOND")
    HistoricalPrice.objects.filter(asset_symbol="BOND").update(close_price=Decimal("100"))
    _ledger(portfolio, CashEntryType.CASH_DEPOSIT, "1000", day=date(2026, 5, 1))
    buy = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "BOND",
            "date": "2026-06-01",
            "type": "BUY",
            "quantity": "10",
            "price_per_share": "100",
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
            "asset_symbol": "BOND",
            "date": "2026-06-10",
            "type": "SELL",
            "quantity": "10",
            "price_per_share": "100",
            "currency": "EUR",
            "fees": "0",
        },
        format="json",
    )
    assert sell.status_code == 201, sell.content
    proposal = _proposal(test_user, portfolio)
    coupon = _ledger(portfolio, CashEntryType.COUPON, "10")
    _component(proposal, coupon, role="COUPON", reference="CPN-BOND", tax="1.5000")
    body = _summary(api_client, portfolio_id=portfolio.id)
    assert _line(body, "sale_gains")["net"] == pytest.approx(0)
    assert _line(body, "coupons")["net"] == pytest.approx(10)
    assert _line(body, "coupons")["gross"] == pytest.approx(11.5)
    assert _line(body, "dividends")["net"] == pytest.approx(0)
    assert body["realized_pl"] == pytest.approx(10)
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.SELL_SETTLEMENT).exists()
