"""#106 scoped transaction review. NAV review and statement evidence stay distinct."""

from datetime import date
from decimal import Decimal

import pytest

from market_data.models import AssetType, HistoricalPrice
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from tests.conftest import historical_mf_transaction
from tests.test_cash_aware_transactions_api import _mf_payload
from transactions.models import Transaction

URL = "/api/v1/transactions/review"
REPORT = "/api/v1/portfolio/reconciliation-report"


def _cache(day="2026-03-15", nav="42.5"):
    HistoricalPrice.objects.create(
        asset_type=AssetType.MUTUAL_FUND,
        asset_symbol="120503",
        date=date.fromisoformat(day),
        close_price=Decimal(nav),
        currency="INR",
    )


@pytest.mark.django_db
def test_review_counts_distinct_transactions_and_keeps_each_reason(
    api_client, legacy_seeded, test_user, other_user
):
    _cache()
    home = ensure_default_portfolio(test_user)
    other = Portfolio.objects.create(
        user=test_user, name="Retirement", base_currency="INR", cash_aware_enabled=False
    )
    both = api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            portfolio_id=home.id,
            statement_nav="42.620000",
            amount_difference_class="unresolved",
            fees="0",
        ),
        format="json",
    )
    assert both.status_code == 201, both.json()
    clean = api_client.post(
        "/api/v1/transactions",
        _mf_payload(portfolio_id=home.id, folio_number="CLEAN", paid_value="4250.00", fees="0"),
        format="json",
    )
    assert clean.status_code == 201, clean.json()
    elsewhere = api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            portfolio_id=other.id,
            folio_number="ELSE",
            amount_difference_class="unresolved",
            fees="0",
        ),
        format="json",
    )
    assert elsewhere.status_code == 201, elsewhere.json()
    stranger_portfolio = ensure_default_portfolio(other_user)
    historical_mf_transaction(
        stranger_portfolio,
        {
            "scheme_code": "120503",
            "scheme_name": "Hidden",
            "folio_number": "SECRET",
            "type": "BUY",
            "investment_date": date(2026, 3, 10),
            "nav_date": date(2026, 3, 15),
            "nav": "10",
            "units_allotted": "1",
            "paid_value": "10",
            "market_value": "10",
        },
    )
    price = HistoricalPrice.objects.get(asset_symbol="120503", date=date(2026, 3, 15))
    price.close_price = Decimal("43.000000")
    price.save(update_fields=["close_price"])
    clean_txn = Transaction.objects.get(id=clean.json()["id"])
    clean_txn.price_per_share = Decimal("43.000000")
    clean_txn.save(update_fields=["price_per_share", "updated_at"])
    clean_detail = clean_txn.mutual_fund_detail
    clean_detail.nav = Decimal("43.000000")
    clean_detail.save(update_fields=["nav", "updated_at"])
    before_txns = Transaction.objects.count()
    before_price = price.close_price
    report_before = api_client.get(REPORT, {"portfolio_id": home.id})
    assert report_before.status_code == 200

    scoped = api_client.get(URL, {"portfolio_id": home.id})
    assert scoped.status_code == 200, scoped.json()
    body = scoped.json()
    assert body["portfolio_scope"] == "single"
    assert body["portfolio_id"] == home.id
    assert body["count"] == 1
    row = body["transactions"][0]
    assert row["transaction_id"] == both.json()["id"]
    assert row["transaction"]["id"] == both.json()["id"]
    assert row["transaction"]["statement_nav"] == 42.62
    assert row["transaction"]["amount_difference_class"] == "unresolved"
    codes = [reason["code"] for reason in row["reasons"]]
    assert codes == [
        "nav_cached_discrepancy",
        "statement_nav_conflict",
        "amount_unresolved",
    ]
    assert all(reason["required"] is True for reason in row["reasons"])
    assert Transaction.objects.count() == before_txns
    price.refresh_from_db()
    assert price.close_price == before_price
    report_after = api_client.get(REPORT, {"portfolio_id": home.id})
    assert report_after.json()["status"] == report_before.json()["status"]
    assert report_after.json()["evidence"] == report_before.json()["evidence"]

    everyone = api_client.get(URL, {"portfolio_scope": "all"})
    assert everyone.status_code == 200
    assert everyone.json()["count"] == 2
    assert {item["transaction_id"] for item in everyone.json()["transactions"]} == {
        both.json()["id"],
        elsewhere.json()["id"],
    }
    assert stranger_portfolio.id not in {
        item["portfolio_id"] for item in everyone.json()["transactions"]
    }


@pytest.mark.django_db
def test_clearing_the_nav_reason_keeps_statement_evidence_and_coverage(
    api_client, legacy_seeded, test_user
):
    _cache()
    home = ensure_default_portfolio(test_user)
    created = api_client.post(
        "/api/v1/transactions",
        _mf_payload(
            portfolio_id=home.id,
            statement_nav="42.620000",
            amount_difference_class="unresolved",
            fees="0",
        ),
        format="json",
    )
    assert created.status_code == 201, created.json()
    txn_id = created.json()["id"]
    price = HistoricalPrice.objects.get(asset_symbol="120503", date=date(2026, 3, 15))
    price.close_price = Decimal("43.000000")
    price.save(update_fields=["close_price"])
    report_before = api_client.get(REPORT, {"portfolio_id": home.id}).json()

    updated = api_client.put(
        f"/api/v1/transactions/{txn_id}",
        _mf_payload(portfolio_id=home.id, fees="0"),
        format="json",
    )
    assert updated.status_code == 200, updated.json()
    assert updated.json()["nav"] == 43
    assert updated.json()["statement_nav"] == 42.62
    assert updated.json()["amount_difference_class"] == "unresolved"
    assert updated.json()["id"] == txn_id

    reviewed = api_client.get(URL, {"portfolio_id": home.id})
    assert reviewed.status_code == 200, reviewed.json()
    assert reviewed.json()["count"] == 1
    codes = [reason["code"] for reason in reviewed.json()["transactions"][0]["reasons"]]
    assert codes == ["statement_nav_conflict", "amount_unresolved"]
    assert "nav_cached_discrepancy" not in codes
    report_after = api_client.get(REPORT, {"portfolio_id": home.id}).json()
    assert report_after["status"] == report_before["status"]
    assert report_after["evidence"] == report_before["evidence"]


@pytest.mark.django_db
def test_review_is_empty_for_a_matching_row_and_rejects_bad_scope(
    api_client, anon_client, legacy_seeded, test_user
):
    _cache()
    home = ensure_default_portfolio(test_user)
    created = api_client.post(
        "/api/v1/transactions",
        _mf_payload(portfolio_id=home.id, paid_value="4250.00", fees="0"),
        format="json",
    )
    assert created.status_code == 201, created.json()
    empty = api_client.get(URL, {"portfolio_id": home.id})
    assert empty.status_code == 200
    assert empty.json()["count"] == 0
    assert empty.json()["transactions"] == []

    denied = anon_client.get(URL, {"portfolio_scope": "all"})
    assert denied.status_code in (401, 403)
    missing = api_client.get(URL, {"portfolio_id": 999999})
    assert missing.status_code == 404
    both = api_client.get(URL, {"portfolio_scope": "all", "portfolio_id": home.id})
    assert both.status_code == 422
