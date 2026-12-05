"""Acceptance-gap regressions promoted from #73–#78 Chrome/audit follow-up."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry, CashTransferGroup
from debt.bank_ledger_services import create_manual_cash_movement
from debt.models import CashMovementType
from debt.services import create_bank_account, update_bank_account
from market_data.models import HistoricalPrice
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio


@pytest.mark.django_db
def test_excluded_bank_cash_is_not_a_portfolio_contribution(api_client, legacy_seeded, test_user):
    p = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user,
        name="Excluded",
        institution_name="Synthetic",
        account_number="audit-excluded",
        currency="EUR",
        portfolio_id=p.id,
    )
    assert bank.include_in_portfolio_value is False
    create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("500"),
        movement_date=date(2026, 1, 1),
        portfolio_id=p.id,
    )
    body = api_client.get(
        f"/api/v1/portfolio/net-contributions?portfolio_id={p.id}&display_currency=EUR"
    ).json()
    assert body["net_contributions"] == 0, body
    assert any("excluded" in w.lower() for w in body.get("warnings", []))


@pytest.mark.django_db
def test_included_bank_deposit_counts_in_net_contributions(api_client, legacy_seeded, test_user):
    p = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user,
        name="Included",
        institution_name="Synthetic",
        account_number="audit-included",
        currency="EUR",
        portfolio_id=p.id,
    )
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("500"),
        movement_date=date(2026, 1, 1),
        portfolio_id=p.id,
    )
    body = api_client.get(
        f"/api/v1/portfolio/net-contributions?portfolio_id={p.id}&display_currency=EUR"
    ).json()
    assert body["net_contributions"] == pytest.approx(500.0)


@pytest.mark.django_db
def test_bank_inclusion_change_invalidates_review_revision(api_client, legacy_seeded, test_user):
    p = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user,
        name="Included",
        institution_name="Synthetic",
        account_number="audit-inclusion",
        currency="EUR",
        portfolio_id=p.id,
    )
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type=CashMovementType.MANUAL_DEPOSIT,
        amount=Decimal("500"),
        movement_date=date(2026, 1, 1),
        portfolio_id=p.id,
    )
    url = f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    before = api_client.get(url).json()["revision"]
    update_bank_account(test_user, bank.id, include_in_portfolio_value=False)
    after = api_client.get(url).json()["revision"]
    assert before != after, (before, after)


@pytest.mark.django_db
def test_unclassified_adjustment_is_visible_as_review_blocker(api_client, legacy_seeded, test_user):
    p = ensure_default_portfolio(test_user)
    adj = CashLedgerEntry.objects.create(
        portfolio=p,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.ADJUSTMENT,
        amount=Decimal("50"),
        note="Unknown funding provenance",
    )
    body = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    ).json()
    assert any("adjustment" in b for b in body["blockers"]), body["blockers"]
    assert any(row["id"] == adj.id for row in body.get("unresolved_adjustments", []))

    note = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={p.id}",
        {
            "classification": "PROVENANCE_NOTE",
            "source_identity": "generic note",
            "note": "looks fine",
        },
        format="json",
    )
    assert note.status_code == 201
    still = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    ).json()
    assert any("adjustment" in b for b in still["blockers"])

    resolved = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={p.id}",
        {
            "classification": "EXCLUDED_FUNDING",
            "source_identity": f"broker_ledger:{adj.id}",
            "evidence_reference": "adj-reviewed",
            "note": "Excluded from contributions",
        },
        format="json",
    )
    assert resolved.status_code == 201, resolved.content
    after = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={p.id}&display_currency=EUR"
    ).json()
    assert not any("adjustment" in b for b in after["blockers"])
    assert after.get("unresolved_adjustments") == []


@pytest.mark.django_db
def test_transfer_funded_withdrawal_does_not_get_false_excess_warning(
    api_client, seeded, test_user
):
    source = ensure_default_portfolio(test_user)
    target = Portfolio.objects.create(
        user=test_user, name="Transfer target", base_currency="EUR", cash_aware_enabled=True
    )
    CashLedgerEntry.objects.create(
        portfolio=source,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000"),
    )
    group = CashTransferGroup.objects.create(
        date=date(2026, 1, 2),
        source_portfolio=source,
        target_portfolio=target,
        source_currency="EUR",
        target_currency="EUR",
        source_amount=Decimal("1000"),
        target_amount=Decimal("1000"),
        user_rate=Decimal("1"),
    )
    CashLedgerEntry.objects.create(
        portfolio=source,
        date=date(2026, 1, 2),
        currency="EUR",
        entry_type=CashEntryType.TRANSFER_OUT,
        amount=Decimal("-1000"),
        transfer_group=group,
    )
    CashLedgerEntry.objects.create(
        portfolio=target,
        date=date(2026, 1, 2),
        currency="EUR",
        entry_type=CashEntryType.TRANSFER_IN,
        amount=Decimal("1000"),
        transfer_group=group,
    )
    response = api_client.post(
        "/api/v1/cash/withdrawals",
        {"portfolio_id": target.id, "date": "2026-01-03", "currency": "EUR", "amount": "500"},
        format="json",
    )
    assert response.status_code == 201, response.content
    assert response.json()["review_warning"] is None, response.json()["review_warning"]
    net = api_client.get(
        f"/api/v1/portfolio/net-contributions?portfolio_id={target.id}&display_currency=EUR"
    ).json()
    assert net["net_contributions"] == pytest.approx(500.0)

    # Combined scope cancels the paired transfer; only the €500 withdrawal remains external.
    combined = api_client.get(
        "/api/v1/portfolio/net-contributions?portfolio_scope=all&display_currency=EUR"
    ).json()
    assert combined["gross_contributions"] == pytest.approx(1000.0)
    assert combined["gross_withdrawals"] == pytest.approx(500.0)
    assert combined["net_contributions"] == pytest.approx(500.0)


@pytest.mark.django_db
def test_allocation_history_defaults_to_all_when_range_omitted(
    api_client, legacy_seeded, test_user
):
    ensure_default_portfolio(test_user)
    body = api_client.get(
        "/api/v1/portfolio/allocation-history?portfolio_scope=all&display_currency=EUR"
    ).json()
    assert body["range"] == "ALL"


@pytest.mark.django_db
def test_allocation_history_all_range_covers_activity_older_than_one_year(
    api_client, legacy_seeded, test_user
):
    from market_data.models import AssetType

    portfolio = ensure_default_portfolio(test_user)
    old_day = date.today() - timedelta(days=800)
    buy = api_client.post(
        "/api/v1/transactions",
        {
            "asset_symbol": "OLDSTOCK",
            "date": old_day.isoformat(),
            "type": "BUY",
            "quantity": "10",
            "price_per_share": "10",
            "currency": "EUR",
            "fees": "0",
            "portfolio_id": portfolio.id,
        },
        format="json",
    )
    assert buy.status_code == 201, buy.content

    day = old_day
    while day <= date.today():
        HistoricalPrice.objects.update_or_create(
            asset_symbol="OLDSTOCK",
            date=day,
            defaults={
                "close_price": Decimal("12"),
                "currency": "EUR",
                "source": "test",
                "asset_type": AssetType.STOCK,
            },
        )
        month = day.month + 1
        year = day.year + (1 if month > 12 else 0)
        month = 1 if month > 12 else month
        day = date(year, month, min(28, day.day))

    response = api_client.get(
        f"/api/v1/portfolio/allocation-history?portfolio_id={portfolio.id}"
        f"&range=ALL&display_currency=EUR"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["range"] == "ALL"
    dates = [p["date"] for p in body["points"] if p.get("date")]
    assert dates
    assert date.fromisoformat(dates[0]) <= old_day + timedelta(days=40)

    # 1Y window must not reach the >1Y buy observation.
    one_year = api_client.get(
        f"/api/v1/portfolio/allocation-history?portfolio_id={portfolio.id}"
        f"&range=1Y&display_currency=EUR"
    ).json()
    one_year_dates = [p["date"] for p in one_year["points"] if p.get("date")]
    assert one_year_dates
    assert date.fromisoformat(one_year_dates[0]) > old_day + timedelta(days=365)
