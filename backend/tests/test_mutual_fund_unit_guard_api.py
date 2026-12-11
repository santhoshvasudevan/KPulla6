"""#107 — reject a mutual-fund sale that the dated folio cannot fund."""

from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.contrib.auth import get_user_model
from tests.conftest import cached_mf_nav, historical_mf_transaction

from cash.models import CashEntryType, CashLedgerEntry
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from transactions.models import MutualFundTransactionDetail, Transaction

SCHEME = "120503"
FOLIO = "FOLIO-12345"


def _payload(**overrides):
    base = {
        "asset_type": "MUTUAL_FUND",
        "scheme_code": SCHEME,
        "scheme_name": "Test Direct Growth Fund",
        "folio_number": FOLIO,
        "type": "BUY",
        "investment_date": "2026-03-01",
        "nav_date": "2026-03-01",
        "nav": "10",
        "units_allotted": "10.00000000",
        "paid_value": "100.00",
        "market_value": "100.00",
        "fees": "0",
        "currency": "INR",
    }
    base.update(overrides)
    return base


def _cache(day, nav="10"):
    cached_mf_nav(SCHEME, day, nav)


def _post(api_client, **overrides):
    payload = _payload(**overrides)
    _cache(payload["nav_date"], payload["nav"])
    return api_client.post("/api/v1/transactions", payload, format="json")


def _put(api_client, transaction_id, **overrides):
    payload = _payload(**overrides)
    _cache(payload["nav_date"], payload["nav"])
    return api_client.put(f"/api/v1/transactions/{transaction_id}", payload, format="json")


def _cash():
    return list(
        CashLedgerEntry.objects.order_by("id").values_list(
            "id", "portfolio_id", "entry_type", "amount", "linked_transaction_id"
        )
    )


def _ids():
    return list(Transaction.objects.order_by("id").values_list("id", "type", "quantity", "date"))


def _enable_cash(portfolio):
    portfolio.cash_aware_enabled = True
    portfolio.save(update_fields=["cash_aware_enabled", "updated_at"])
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="INR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100000"),
    )
    return portfolio


def _assert_short(response, *, requested, available, day, folio=FOLIO):
    assert response.status_code == 400, response.json()
    body = response.json()
    assert body["code"] == "insufficient_units"
    assert body["requested"] == requested
    assert body["available"] == available
    assert body["date"] == day
    assert body["scope"]["scheme_code"] == SCHEME
    assert body["scope"]["folio_number"] == folio
    assert isinstance(body["scope"]["portfolio_id"], int)
    assert requested in body["detail"]
    assert available in body["detail"]
    assert day in body["detail"]
    assert folio in body["detail"]


@pytest.mark.django_db
def test_save_rejects_another_folio_portfolio_and_later_units(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    other = Portfolio.objects.create(
        user=test_user, name="Other", base_currency="INR", cash_aware_enabled=False
    )
    assert _post(api_client, portfolio_id=portfolio.id).status_code == 201
    assert _post(
        api_client, portfolio_id=other.id, nav_date="2026-03-01", units_allotted="100"
    ).status_code == 201
    assert _post(
        api_client, folio_number="OTHER-FOLIO", nav_date="2026-03-01", units_allotted="100"
    ).status_code == 201
    assert _post(
        api_client, nav_date="2026-04-01", investment_date="2026-04-01", units_allotted="100"
    ).status_code == 201

    exact = _post(
        api_client, type="SELL", nav_date="2026-03-15", investment_date="2026-03-15",
        units_allotted="10.00000000", paid_value="100", market_value="100",
    )
    assert exact.status_code == 201, exact.json()

    fractional = _post(
        api_client, type="SELL", nav_date="2026-03-16", investment_date="2026-03-16",
        units_allotted="0.00000001", paid_value="0.01", market_value="0.01",
    )
    _assert_short(fractional, requested="0.00000001", available="0.00000000", day="2026-03-16")
    later = _post(
        api_client, type="SELL", nav_date="2026-03-20", investment_date="2026-03-20",
        units_allotted="1", paid_value="10", market_value="10",
    )
    _assert_short(later, requested="1.00000000", available="0.00000000", day="2026-03-20")
    other_folio = _post(
        api_client, type="SELL", folio_number="OTHER-FOLIO", nav_date="2026-03-01",
        units_allotted="100.00000001", paid_value="1000", market_value="1000",
    )
    _assert_short(
        other_folio, requested="100.00000001", available="100.00000000",
        day="2026-03-01", folio="OTHER-FOLIO",
    )
    assert _post(
        api_client, type="SELL", portfolio_id=other.id, nav_date="2026-03-02",
        investment_date="2026-03-02", units_allotted="100", paid_value="1000", market_value="1000",
    ).status_code == 201


@pytest.mark.django_db
def test_other_user_units_do_not_fund_a_sale(api_client, legacy_seeded, test_user):
    owner = ensure_default_portfolio(test_user)
    outsider = get_user_model().objects.create_user(username="outsider", password="secret")
    outsider_portfolio = Portfolio.objects.create(
        user=outsider, name="Outsider", base_currency="INR", is_default=True, cash_aware_enabled=False
    )
    historical_mf_transaction(outsider_portfolio, _payload(units_allotted="100", nav_date="2026-01-01"))
    before = _ids()
    response = _post(
        api_client, type="SELL", units_allotted="1", nav_date="2026-03-15",
        investment_date="2026-03-15", paid_value="10", market_value="10",
        portfolio_id=owner.id,
    )
    _assert_short(response, requested="1.00000000", available="0.00000000", day="2026-03-15")
    assert _ids() == before
    assert Transaction.objects.filter(portfolio=outsider_portfolio).count() == 1


@pytest.mark.django_db
def test_backdated_sale_edit_and_move_recheck_later_units(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    buy = _post(api_client, portfolio_id=portfolio.id, units_allotted="10")
    assert buy.status_code == 201, buy.json()
    later = _post(
        api_client, type="SELL", nav_date="2026-05-01", investment_date="2026-05-01",
        units_allotted="10", paid_value="100", market_value="100", portfolio_id=portfolio.id,
    )
    assert later.status_code == 201, later.json()
    before = _ids()
    cash_before = _cash()

    inserted = _post(
        api_client, type="SELL", nav_date="2026-04-01", investment_date="2026-04-01",
        units_allotted="1", paid_value="10", market_value="10", portfolio_id=portfolio.id,
    )
    _assert_short(inserted, requested="10.00000000", available="9.00000000", day="2026-05-01")
    assert _ids() == before

    same_units = _put(
        api_client, later.json()["id"], type="SELL", nav_date="2026-05-01",
        investment_date="2026-05-01", units_allotted="10", paid_value="90", market_value="100",
        fees="10", portfolio_id=portfolio.id,
    )
    assert same_units.status_code == 200, same_units.json()

    enlarged = _put(
        api_client, later.json()["id"], type="SELL", nav_date="2026-05-01",
        investment_date="2026-05-01", units_allotted="10.00000001", paid_value="100",
        market_value="100", portfolio_id=portfolio.id,
    )
    _assert_short(enlarged, requested="10.00000001", available="10.00000000", day="2026-05-01")

    _post(api_client, folio_number="FOLIO-B", units_allotted="3", portfolio_id=portfolio.id)
    moved = _put(
        api_client, later.json()["id"], type="SELL", folio_number="FOLIO-B",
        nav_date="2026-05-01", investment_date="2026-05-01", units_allotted="4",
        paid_value="40", market_value="40", portfolio_id=portfolio.id,
    )
    _assert_short(moved, requested="4.00000000", available="3.00000000", day="2026-05-01", folio="FOLIO-B")
    assert Transaction.objects.get(pk=later.json()["id"]).mutual_fund_detail.folio.folio_number == FOLIO

    buy_id = buy.json()["id"]
    relocated = _put(
        api_client, buy_id, folio_number="FOLIO-B", units_allotted="10",
        portfolio_id=portfolio.id,
    )
    _assert_short(relocated, requested="10.00000000", available="0.00000000", day="2026-05-01")
    assert MutualFundTransactionDetail.objects.get(transaction_id=buy_id).folio.folio_number == FOLIO
    assert _cash() == cash_before


@pytest.mark.django_db
def test_existing_oversell_stays_visible_and_can_be_repaired(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    historical_mf_transaction(portfolio, _payload(units_allotted="10", nav_date="2026-01-01"))
    oversold = historical_mf_transaction(portfolio, _payload(
        type="SELL", units_allotted="15", nav_date="2026-02-01", investment_date="2026-02-01",
        paid_value="150", market_value="150",
    ))
    _cache("2026-06-01")
    holding = next(
        row for row in api_client.get("/api/v1/portfolio/holdings").json()["holdings"]
        if row.get("scheme_code") == SCHEME
    )
    assert holding["holding_status"] == "oversold"

    added = _post(
        api_client, nav_date="2026-03-01", investment_date="2026-03-01", units_allotted="4",
        paid_value="40", market_value="40", portfolio_id=portfolio.id,
    )
    assert added.status_code == 201, added.json()
    funded = _post(
        api_client, type="SELL", nav_date="2026-04-01", investment_date="2026-04-01",
        units_allotted="4", paid_value="40", market_value="40", portfolio_id=portfolio.id,
    )
    assert funded.status_code == 201, funded.json()

    still_short = _put(
        api_client, oversold.id, type="SELL", nav_date="2026-02-01", investment_date="2026-02-01",
        units_allotted="12", paid_value="120", market_value="120", portfolio_id=portfolio.id,
    )
    _assert_short(still_short, requested="12.00000000", available="10.00000000", day="2026-02-01")
    assert MutualFundTransactionDetail.objects.get(transaction_id=oversold.id).units_allotted == Decimal("15")

    repaired = _put(
        api_client, oversold.id, type="SELL", nav_date="2026-02-01", investment_date="2026-02-01",
        units_allotted="10", paid_value="100", market_value="100", portfolio_id=portfolio.id,
    )
    assert repaired.status_code == 200, repaired.json()
    holding = next(
        row for row in api_client.get("/api/v1/portfolio/holdings").json()["holdings"]
        if row.get("folio_number") == FOLIO
    )
    assert holding["holding_status"] != "oversold"


@pytest.mark.django_db
def test_rejected_sale_and_delete_do_not_change_cash(api_client, legacy_seeded, test_user):
    portfolio = _enable_cash(ensure_default_portfolio(test_user))
    buy = _post(api_client, portfolio_id=portfolio.id, units_allotted="10")
    assert buy.status_code == 201, buy.json()
    sell = _post(
        api_client, type="SELL", portfolio_id=portfolio.id, nav_date="2026-04-01",
        investment_date="2026-04-01", units_allotted="10", paid_value="100", market_value="100",
    )
    assert sell.status_code == 201, sell.json()
    before_cash = _cash()
    before_ids = _ids()

    rejected = _post(
        api_client, type="SELL", portfolio_id=portfolio.id, nav_date="2026-05-01",
        investment_date="2026-05-01", units_allotted="1", paid_value="10", market_value="10",
    )
    _assert_short(rejected, requested="1.00000000", available="0.00000000", day="2026-05-01")
    assert _cash() == before_cash
    assert _ids() == before_ids

    denied = api_client.delete(f"/api/v1/transactions/{buy.json()['id']}")
    _assert_short(denied, requested="10.00000000", available="0.00000000", day="2026-04-01")
    assert _cash() == before_cash
    assert Transaction.objects.filter(pk=buy.json()["id"]).exists()

    removed = api_client.delete(f"/api/v1/transactions/{sell.json()['id']}")
    assert removed.status_code == 204
    assert not CashLedgerEntry.objects.filter(linked_transaction_id=sell.json()["id"]).exists()
    assert CashLedgerEntry.objects.filter(linked_transaction_id=buy.json()["id"]).exists()


def _holding(api_client, folio):
    rows = [
        row for row in api_client.get("/api/v1/portfolio/holdings").json()["holdings"]
        if row.get("scheme_code") == SCHEME and row.get("folio_number") == folio
    ]
    assert len(rows) == 1, rows
    return rows[0]


@pytest.mark.django_db
def test_replacement_keeps_the_sale_ahead_of_a_later_buy(api_client, legacy_seeded, test_user):
    """A sale stored first stays first when a later edit puts it on the buy's NAV date."""
    portfolio = ensure_default_portfolio(test_user)
    folio = "FOLIO-ORDER"
    sale = historical_mf_transaction(portfolio, _payload(
        folio_number=folio, type="SELL", units_allotted="10",
        nav_date="2026-02-01", investment_date="2026-02-10",
        paid_value="100", market_value="100",
    ))
    buy = _post(
        api_client, folio_number=folio, portfolio_id=portfolio.id,
        nav_date="2026-03-15", investment_date="2026-03-01", units_allotted="10",
    )
    assert buy.status_code == 201, buy.json()
    assert sale.id < buy.json()["id"]
    before = _holding(api_client, folio)
    assert before["holding_status"] == "oversold"
    assert before["quantity"] == 10.0

    combined = _put(
        api_client, sale.id, folio_number=folio, portfolio_id=portfolio.id,
        type="SELL", nav_date="2026-03-15", investment_date="2026-03-20",
        units_allotted="10", paid_value="100", market_value="100",
    )
    _assert_short(combined, requested="10.00000000", available="0.00000000", day="2026-03-15", folio=folio)
    assert _holding(api_client, folio)["quantity"] == before["quantity"]
    assert _holding(api_client, folio)["holding_status"] == before["holding_status"]
    assert MutualFundTransactionDetail.objects.get(transaction_id=sale.id).nav_date == date(2026, 2, 1)


@pytest.mark.django_db
def test_holdings_match_exact_fractional_reorder_and_nav_date(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    folio = "FOLIO-DATES"
    buy = _post(
        api_client, folio_number=folio, portfolio_id=portfolio.id,
        nav="1", nav_date="2026-01-10", investment_date="2026-01-25",
        units_allotted="10.12345678", paid_value="10.1235", market_value="10.1235",
    )
    assert buy.status_code == 201, buy.json()
    partial = _post(
        api_client, folio_number=folio, portfolio_id=portfolio.id, type="SELL",
        nav="1", nav_date="2026-04-01", investment_date="2026-01-05",
        units_allotted="4", paid_value="4", market_value="4",
    )
    assert partial.status_code == 201, partial.json()
    held = _holding(api_client, folio)
    assert held["holding_status"] == "ok"
    assert held["quantity"] == pytest.approx(6.12345678, abs=1e-8)

    same_day = _put(
        api_client, partial.json()["id"], folio_number=folio, portfolio_id=portfolio.id,
        type="SELL", nav="1", nav_date="2026-01-10", investment_date="2026-01-05",
        units_allotted="4", paid_value="4", market_value="4",
    )
    assert same_day.status_code == 200, same_day.json()
    assert _holding(api_client, folio)["quantity"] == pytest.approx(6.12345678, abs=1e-8)

    exact = _put(
        api_client, partial.json()["id"], folio_number=folio, portfolio_id=portfolio.id,
        type="SELL", nav="1", nav_date="2026-01-10", investment_date="2026-01-05",
        units_allotted="10.12345678", paid_value="10.1235", market_value="10.1235",
    )
    assert exact.status_code == 200, exact.json()
    closed = _holding(api_client, folio)
    assert closed["quantity"] == 0.0
    assert closed["holding_status"] == "closed"

    extra = _post(
        api_client, folio_number=folio, portfolio_id=portfolio.id, type="SELL",
        nav="1", nav_date="2026-01-10", investment_date="2026-01-05",
        units_allotted="0.00000001", paid_value="0.0001", market_value="0.0001",
    )
    _assert_short(extra, requested="0.00000001", available="0.00000000", day="2026-01-10", folio=folio)
    assert _holding(api_client, folio)["holding_status"] == "closed"

    reorder = "FOLIO-REORDER"
    first = _post(
        api_client, folio_number=reorder, portfolio_id=portfolio.id,
        nav_date="2026-05-01", investment_date="2026-05-01", units_allotted="5",
        paid_value="50", market_value="50",
    )
    assert first.status_code == 201, first.json()
    sale = _post(
        api_client, folio_number=reorder, portfolio_id=portfolio.id, type="SELL",
        nav_date="2026-06-01", investment_date="2026-06-01", units_allotted="5",
        paid_value="50", market_value="50",
    )
    assert sale.status_code == 201, sale.json()
    later = _post(
        api_client, folio_number=reorder, portfolio_id=portfolio.id,
        nav_date="2026-07-01", investment_date="2026-07-01", units_allotted="5",
        paid_value="50", market_value="50",
    )
    assert later.status_code == 201, later.json()
    assert sale.json()["id"] < later.json()["id"]
    moved_sale = _put(
        api_client, sale.json()["id"], folio_number=reorder, portfolio_id=portfolio.id,
        type="SELL", nav_date="2026-07-01", investment_date="2026-06-01",
        units_allotted="5", paid_value="50", market_value="50",
    )
    assert moved_sale.status_code == 200, moved_sale.json()
    assert _holding(api_client, reorder)["quantity"] == 5.0
    relocated_buy = _put(
        api_client, first.json()["id"], folio_number=reorder, portfolio_id=portfolio.id,
        nav_date="2026-08-01", investment_date="2026-05-01", units_allotted="5",
        paid_value="50", market_value="50",
    )
    _assert_short(
        relocated_buy, requested="5.00000000", available="0.00000000",
        day="2026-07-01", folio=reorder,
    )
    assert _holding(api_client, reorder)["quantity"] == 5.0
    assert MutualFundTransactionDetail.objects.get(transaction_id=first.json()["id"]).nav_date == date(2026, 5, 1)


def _csv(*rows):
    header = (
        "Action,Scheme Code,Scheme Name,Folio Number,Investment Date,NAV Date,"
        "NAV,Units Allotted,Paid Value,Market Value,Fees,Currency\n"
    )
    lines = []
    for row in rows:
        lines.append(
            f"{row.get('action', 'BUY')},{SCHEME},Test Fund,{row.get('folio', FOLIO)},"
            f"{row.get('investment', '03/01/26')},{row.get('nav', '03/01/26')},10,"
            f"{row.get('units', '10')},100.00,100.00,0,INR\n"
        )
    return header + "".join(lines)


@pytest.mark.django_db
def test_csv_import_rolls_back_when_a_later_row_is_unfunded(api_client, legacy_seeded, test_user):
    portfolio = _enable_cash(ensure_default_portfolio(test_user))
    _cache("2026-03-01")
    _cache("2026-03-15")
    before_cash = _cash()
    failed = api_client.post(
        "/api/v1/transactions/import-csv",
        {"file": BytesIO(_csv(
            {"units": "10"},
            {"action": "SELL", "nav": "03/15/26", "investment": "03/15/26", "units": "10.00000001"},
        ).encode())},
        format="multipart",
    )
    assert failed.status_code == 200, failed.json()
    body = failed.json()
    assert body["success"] is False and body["imported_count"] == 0
    error = body["errors"][0]
    assert error["code"] == "insufficient_units"
    assert error["requested"] == "10.00000001"
    assert error["available"] == "10.00000000"
    assert error["date"] == "2026-03-15"
    assert error["scope"]["folio_number"] == FOLIO
    assert not Transaction.objects.filter(asset_symbol=SCHEME).exists()
    assert _cash() == before_cash

    ok = api_client.post(
        "/api/v1/transactions/import-csv",
        {"file": BytesIO(_csv(
            {"units": "10"},
            {"action": "SELL", "nav": "03/15/26", "investment": "03/15/26", "units": "10"},
        ).encode())},
        format="multipart",
    )
    assert ok.json()["success"] is True
    assert Transaction.objects.filter(portfolio=portfolio, type="SELL").count() == 1


@pytest.mark.django_db
def test_csv_same_day_sell_does_not_use_a_later_row_or_another_folio(api_client, legacy_seeded, test_user):
    portfolio = _enable_cash(ensure_default_portfolio(test_user))
    _cache("2026-03-01")
    before_cash = _cash()
    sell_first = api_client.post(
        "/api/v1/transactions/import-csv",
        {"file": BytesIO(_csv(
            {"action": "SELL", "units": "10"},
            {"units": "10"},
        ).encode())},
        format="multipart",
    )
    assert sell_first.status_code == 200, sell_first.json()
    assert sell_first.json()["success"] is False
    assert sell_first.json()["errors"][0]["code"] == "insufficient_units"
    assert sell_first.json()["errors"][0]["available"] == "0.00000000"
    assert not Transaction.objects.filter(asset_symbol=SCHEME).exists()
    assert _cash() == before_cash

    other_folio = api_client.post(
        "/api/v1/transactions/import-csv",
        {"file": BytesIO(_csv(
            {"folio": "FOLIO-OTHER", "units": "10"},
            {"action": "SELL", "units": "10"},
        ).encode())},
        format="multipart",
    )
    assert other_folio.json()["success"] is False
    assert other_folio.json()["errors"][0]["scope"]["folio_number"] == FOLIO
    assert not Transaction.objects.filter(asset_symbol=SCHEME).exists()

    buy_first = api_client.post(
        "/api/v1/transactions/import-csv",
        {"file": BytesIO(_csv(
            {"units": "10"},
            {"action": "SELL", "units": "10"},
        ).encode())},
        format="multipart",
    )
    assert buy_first.json()["success"] is True
    assert _holding(api_client, FOLIO)["quantity"] == 0.0
    assert _holding(api_client, FOLIO)["holding_status"] == "closed"
