"""#87 — paired same-currency Broker-to-savings transfers."""

from datetime import date
from decimal import Decimal

import pytest

from cash.models import (
    BrokerSavingsTransfer,
    CashEntryType,
    CashLedgerEntry,
    CashTransferGroup,
)
from debt.bank_ledger_services import create_manual_cash_movement
from debt.models import BankAccount, CashMovement, CashMovementType
from debt.services import create_bank_account, update_bank_account
from portfolios.cash_ledger_flows import is_cash_aware_external_ledger_entry
from portfolios.models import ContributionEvidenceRecord, Portfolio
from portfolios.seed import ensure_default_portfolio
from transactions.models import Transaction


def _portfolio(user, *, cash_aware=True, name="Scalablefolio"):
    portfolio = ensure_default_portfolio(user)
    portfolio.name = name
    portfolio.cash_aware_enabled = cash_aware
    portfolio.base_currency = "EUR"
    portfolio.save(update_fields=["name", "cash_aware_enabled", "base_currency", "updated_at"])
    return portfolio


def _deposit(portfolio, amount="100", day="2026-06-01", currency="EUR"):
    return CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date.fromisoformat(day),
        currency=currency,
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal(amount),
    )


def _savings(user, portfolio, **overrides):
    payload = dict(
        name="Tagesgeld",
        institution_name="Scalable",
        account_number="TG-87",
        currency="EUR",
        portfolio_id=portfolio.id,
        include_in_portfolio_value=True,
    )
    payload.update(overrides)
    return create_bank_account(user, **payload)


def _body(portfolio, savings, **overrides):
    body = {
        "portfolio_id": portfolio.id,
        "bank_account_id": savings.id,
        "date": "2026-06-15",
        "currency": "EUR",
        "amount": "40.0000",
        "note": "June sweep",
        "request_key": "broker-savings-87",
        "direction": "BROKER_TO_SAVINGS",
    }
    body.update(overrides)
    return body


def _post(api_client, body):
    return api_client.post("/api/v1/cash/broker-savings-transfers", body, format="json")


@pytest.mark.django_db
def test_records_one_identity_and_two_legs(api_client, seeded, test_user):
    portfolio = _portfolio(test_user, cash_aware=False)
    _deposit(portfolio, "100")
    savings = _savings(test_user, portfolio)
    aware_before = portfolio.cash_aware_enabled
    link_before = savings.portfolio_id
    included_before = savings.include_in_portfolio_value

    created = _post(api_client, _body(portfolio, savings))
    assert created.status_code == 201, created.content
    payload = created.json()
    assert payload["replayed"] is False
    assert payload["classification"] == "internal"
    assert payload["counts_as_external_contribution"] is False
    assert payload["date_policy"] == "both_legs_use_transfer_date"
    assert payload["identity"] == f"broker_savings_transfer:{payload['id']}"
    assert len(payload["legs"]) == 2

    transfer = BrokerSavingsTransfer.objects.get(pk=payload["id"])
    assert transfer.user_id == test_user.id
    assert transfer.broker_ledger_entry.entry_type == CashEntryType.TRANSFER_OUT
    assert transfer.broker_ledger_entry.amount == Decimal("-40")
    assert transfer.broker_ledger_entry.date == date(2026, 6, 15)
    assert transfer.broker_ledger_entry.transfer_group_id is None
    assert transfer.bank_movement.movement_type == CashMovementType.TRANSFER_IN
    assert transfer.bank_movement.direction == "CREDIT"
    assert transfer.bank_movement.amount == Decimal("40")
    assert transfer.bank_movement.movement_date == date(2026, 6, 15)
    assert transfer.bank_movement.portfolio_id == portfolio.id
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).count() == 1
    assert CashMovement.objects.filter(movement_type=CashMovementType.TRANSFER_IN).count() == 1
    assert not CashTransferGroup.objects.exists()

    portfolio.refresh_from_db()
    savings.refresh_from_db()
    assert portfolio.cash_aware_enabled is aware_before
    assert savings.portfolio_id == link_before
    assert savings.include_in_portfolio_value is included_before

    listed = api_client.get(
        "/api/v1/cash/broker-savings-transfers",
        {"portfolio_id": portfolio.id},
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    detail = api_client.get(f"/api/v1/cash/broker-savings-transfers/{payload['id']}")
    assert detail.status_code == 200
    assert detail.json()["broker_ledger_entry_id"] == transfer.broker_ledger_entry_id
    assert detail.json()["bank_movement_id"] == transfer.bank_movement_id


@pytest.mark.django_db
def test_preserves_value_contributions_and_investment_profit(api_client, seeded, test_user):
    portfolio = _portfolio(test_user, cash_aware=True)
    _deposit(portfolio, "100")
    savings = _savings(test_user, portfolio)
    params = {
        "portfolio_id": portfolio.id,
        "display_currency": "EUR",
        "include_timeseries": "false",
    }
    before = api_client.get("/api/v1/portfolio/summary", params).json()
    contributions_before = api_client.get(
        "/api/v1/portfolio/net-contributions",
        {"portfolio_id": portfolio.id, "display_currency": "EUR"},
    ).json()
    from portfolios.cash_ledger_flows import (
        build_cash_aware_twror_external_flows,
        build_cash_aware_xirr_external_flows,
    )

    twror_before = build_cash_aware_twror_external_flows(
        portfolio.id, calculation_currency="EUR"
    )
    xirr_before = build_cash_aware_xirr_external_flows(
        portfolio.id, calculation_currency="EUR"
    )

    assert _post(api_client, _body(portfolio, savings)).status_code == 201

    after = api_client.get("/api/v1/portfolio/summary", params).json()
    contributions_after = api_client.get(
        "/api/v1/portfolio/net-contributions",
        {"portfolio_id": portfolio.id, "display_currency": "EUR"},
    ).json()
    assert after["current_value"] == pytest.approx(before["current_value"])
    assert after["current_value"] == pytest.approx(100.0)
    assert after["total_invested"] == pytest.approx(before["total_invested"])
    assert after["unrealized_pl"] == pytest.approx(before["unrealized_pl"])
    assert contributions_after["gross_contributions"] == pytest.approx(
        contributions_before["gross_contributions"]
    )
    assert contributions_after["gross_withdrawals"] == pytest.approx(
        contributions_before["gross_withdrawals"]
    )
    assert contributions_after["net_contributions"] == pytest.approx(100.0)
    assert build_cash_aware_twror_external_flows(
        portfolio.id, calculation_currency="EUR"
    ) == twror_before
    assert build_cash_aware_xirr_external_flows(
        portfolio.id, calculation_currency="EUR"
    ) == xirr_before
    entry = CashLedgerEntry.objects.get(entry_type=CashEntryType.TRANSFER_OUT)
    assert is_cash_aware_external_ledger_entry(entry) is False

    whole = api_client.get(
        "/api/v1/portfolio/summary",
        {"portfolio_scope": "all", "display_currency": "EUR", "include_timeseries": "false"},
    ).json()
    assert whole["current_value"] == pytest.approx(100.0)


@pytest.mark.django_db
def test_savings_cash_does_not_fund_a_securities_buy(api_client, seeded, test_user):
    portfolio = _portfolio(test_user, cash_aware=True)
    _deposit(portfolio, "100")
    savings = _savings(test_user, portfolio)
    assert _post(api_client, _body(portfolio, savings, amount="100.0000")).status_code == 201
    response = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-20",
            "type": "BUY",
            "quantity": "1",
            "price_per_share": "10",
            "currency": "EUR",
            "fees": "0",
        },
        format="json",
    )
    assert response.status_code == 400
    assert response.json()["available"] == 0.0
    assert Transaction.objects.count() == 0
    portfolio.refresh_from_db()
    assert portfolio.cash_aware_enabled is True


@pytest.mark.django_db
def test_legacy_buy_stays_unenforced_and_mode_stays_off(api_client, seeded, test_user):
    portfolio = _portfolio(test_user, cash_aware=False)
    _deposit(portfolio, "100")
    savings = _savings(test_user, portfolio)
    assert _post(api_client, _body(portfolio, savings, amount="100.0000")).status_code == 201
    response = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "AAPL",
            "date": "2026-06-20",
            "type": "BUY",
            "quantity": "1",
            "price_per_share": "10",
            "currency": "EUR",
            "fees": "0",
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    portfolio.refresh_from_db()
    assert portfolio.cash_aware_enabled is False
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.BUY_SETTLEMENT).exists()


@pytest.mark.django_db
def test_replay_returns_the_same_pair_and_conflict_does_not(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    _deposit(portfolio, "100")
    savings = _savings(test_user, portfolio)
    first = _post(api_client, _body(portfolio, savings))
    assert first.status_code == 201
    second = _post(api_client, _body(portfolio, savings))
    assert second.status_code == 200
    assert second.json()["replayed"] is True
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["broker_ledger_entry_id"] == first.json()["broker_ledger_entry_id"]
    assert BrokerSavingsTransfer.objects.count() == 1
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).count() == 1

    conflict = _post(api_client, _body(portfolio, savings, amount="25.0000"))
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "idempotency_conflict"
    assert BrokerSavingsTransfer.objects.count() == 1
    assert BrokerSavingsTransfer.objects.get().amount == Decimal("40")


@pytest.mark.django_db
def test_invalid_counterpart_and_failed_second_leg_leave_no_orphan(
    api_client, seeded, test_user, other_user, monkeypatch
):
    portfolio = _portfolio(test_user)
    _deposit(portfolio, "100")
    other = Portfolio.objects.create(
        user=test_user, name="Elsewhere", base_currency="EUR", is_active=True
    )
    unlinked = _savings(test_user, portfolio, portfolio_id=None, name="Unlinked")
    inactive = _savings(test_user, portfolio, name="Closed", account_number="TG-OFF")
    BankAccount.objects.filter(pk=inactive.id).update(is_active=False)
    opted_out = _savings(
        test_user,
        portfolio,
        name="Outside",
        account_number="TG-OUT",
        include_in_portfolio_value=False,
    )
    wrong_currency = _savings(
        test_user,
        portfolio,
        name="Dollar",
        account_number="TG-USD",
        currency="USD",
    )
    foreign = create_bank_account(
        other_user,
        name="Foreign",
        institution_name="Other",
        account_number="NO",
        currency="EUR",
        portfolio_id=None,
    )
    ambiguous = _savings(test_user, portfolio, name="Split", account_number="TG-AMB")
    create_manual_cash_movement(
        test_user,
        bank_account_id=ambiguous.id,
        movement_type="MANUAL_DEPOSIT",
        amount=Decimal("5"),
        movement_date=date(2026, 6, 2),
        portfolio_id=other.id,
    )

    cases = [
        _body(portfolio, unlinked, request_key="unlinked"),
        _body(portfolio, inactive, request_key="inactive"),
        _body(portfolio, opted_out, request_key="opted-out"),
        _body(portfolio, wrong_currency, request_key="fx", currency="EUR"),
        _body(portfolio, foreign, request_key="foreign"),
        _body(portfolio, ambiguous, request_key="ambiguous"),
        _body(portfolio, _savings(test_user, portfolio, name="Ok", account_number="TG-OK"), request_key="reverse", direction="SAVINGS_TO_BROKER"),
    ]
    for body in cases:
        response = _post(api_client, body)
        assert response.status_code in {400, 404}, response.content
        assert BrokerSavingsTransfer.objects.count() == 0
        assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).exists()

    unlinked.refresh_from_db()
    opted_out.refresh_from_db()
    portfolio.refresh_from_db()
    assert unlinked.portfolio_id is None
    assert opted_out.include_in_portfolio_value is False
    assert portfolio.cash_aware_enabled is True

    savings = _savings(test_user, portfolio, name="Ready", account_number="TG-READY")
    import debt.bank_ledger_services as bank_ledger
    from cash.broker_savings import create_broker_savings_transfer

    original_create = bank_ledger.create_cash_movement

    def fail_second_leg(*args, **kwargs):
        raise RuntimeError("second leg failed")

    monkeypatch.setattr(bank_ledger, "create_cash_movement", fail_second_leg)
    with pytest.raises(RuntimeError, match="second leg failed"):
        create_broker_savings_transfer(
            test_user,
            portfolio_id=portfolio.id,
            bank_account_id=savings.id,
            entry_date="2026-06-15",
            currency="EUR",
            amount="40",
            note="June sweep",
            request_key="boom",
        )
    assert BrokerSavingsTransfer.objects.count() == 0
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).exists()
    assert not CashMovement.objects.filter(movement_type=CashMovementType.TRANSFER_IN).exists()

    monkeypatch.setattr(bank_ledger, "create_cash_movement", original_create)
    recovered = _post(api_client, _body(portfolio, savings, request_key="boom"))
    assert recovered.status_code == 201, recovered.content


@pytest.mark.django_db
def test_insufficient_cash_and_future_impact_reject_without_legs(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user)
    _deposit(portfolio, "30")
    savings = _savings(test_user, portfolio)
    short = _post(api_client, _body(portfolio, savings, amount="50.0000"))
    assert short.status_code == 400
    assert short.json()["available"] == 30.0
    assert short.json()["shortfall"] == 20.0
    assert BrokerSavingsTransfer.objects.count() == 0

    _deposit(portfolio, "100", day="2026-06-01")
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 6, 20),
        currency="EUR",
        entry_type=CashEntryType.CASH_WITHDRAWAL,
        amount=Decimal("-80"),
    )
    blocked = _post(
        api_client,
        _body(portfolio, savings, amount="60.0000", date="2026-06-10", request_key="future"),
    )
    assert blocked.status_code == 409
    assert blocked.json()["earliest_negative_date"] == "2026-06-20"
    assert BrokerSavingsTransfer.objects.count() == 0
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).count() == 0


@pytest.mark.django_db
def test_future_transfer_date_writes_nothing_and_keeps_current_value(
    api_client, seeded, test_user, monkeypatch
):
    canonical_today = date(2026, 6, 15)
    monkeypatch.setattr("portfolios.dates.current_date", lambda: canonical_today)
    portfolio = _portfolio(test_user, cash_aware=False)
    _deposit(portfolio, "100", day="2026-06-01")
    savings = _savings(test_user, portfolio)
    params = {
        "portfolio_id": portfolio.id,
        "display_currency": "EUR",
        "include_timeseries": "false",
    }
    before = api_client.get("/api/v1/portfolio/summary", params).json()
    assert before["current_value"] == pytest.approx(100.0)

    future = _post(
        api_client,
        _body(
            portfolio,
            savings,
            date="2026-06-16",
            request_key="future-value-date",
        ),
    )
    assert future.status_code == 400
    assert "cannot be after today" in future.json()["detail"]
    assert BrokerSavingsTransfer.objects.count() == 0
    assert not CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).exists()
    assert not CashMovement.objects.exists()
    savings.refresh_from_db()
    assert savings.current_balance == Decimal("0")
    after = api_client.get("/api/v1/portfolio/summary", params).json()
    assert after["current_value"] == pytest.approx(before["current_value"])

    accepted = _post(
        api_client,
        _body(
            portfolio,
            savings,
            date=canonical_today.isoformat(),
            request_key="canonical-today",
        ),
    )
    assert accepted.status_code == 201, accepted.content
    still = api_client.get("/api/v1/portfolio/summary", params).json()
    assert still["current_value"] == pytest.approx(100.0)


@pytest.mark.django_db
def test_linked_legs_cannot_be_edited_deleted_or_reversed(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    _deposit(portfolio, "100")
    savings = _savings(test_user, portfolio)
    created = _post(api_client, _body(portfolio, savings)).json()
    entry_id = created["broker_ledger_entry_id"]
    movement_id = created["bank_movement_id"]

    edited = api_client.put(
        f"/api/v1/cash/ledger/{entry_id}",
        {"date": "2026-06-15", "currency": "EUR", "amount": "40"},
        format="json",
    )
    assert edited.status_code == 409
    deleted = api_client.delete(f"/api/v1/cash/ledger/{entry_id}")
    assert deleted.status_code == 409
    reversed_entry = api_client.post(
        f"/api/v1/cash/ledger/{entry_id}/reverse",
        {"reason": "undo"},
        format="json",
    )
    assert reversed_entry.status_code == 400
    removed = api_client.delete(f"/api/v1/cash/broker-savings-transfers/{created['id']}")
    assert removed.status_code == 405
    reversed_movement = api_client.post(
        f"/api/v1/cash-movements/{movement_id}/reverse",
        {"reason": "undo"},
        format="json",
    )
    assert reversed_movement.status_code == 400
    assert BrokerSavingsTransfer.objects.count() == 1
    assert CashLedgerEntry.objects.filter(pk=entry_id).exists()
    assert CashMovement.objects.filter(pk=movement_id).exists()


@pytest.mark.django_db
def test_transfer_does_not_create_a_false_excess_withdrawal_warning(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user)
    _deposit(portfolio, "100")
    savings = _savings(test_user, portfolio)
    assert _post(api_client, _body(portfolio, savings, amount="80.0000")).status_code == 201
    broker = api_client.post(
        "/api/v1/cash/withdrawals",
        {
            "portfolio_id": portfolio.id,
            "date": "2026-06-16",
            "currency": "EUR",
            "amount": "15",
        },
        format="json",
    )
    assert broker.status_code == 201, broker.content
    assert broker.json()["review_warning"] is None
    bank = api_client.post(
        "/api/v1/cash-movements",
        {
            "bank_account_id": savings.id,
            "movement_type": "MANUAL_WITHDRAWAL",
            "amount": "20",
            "movement_date": "2026-06-16",
            "portfolio_id": portfolio.id,
        },
        format="json",
    )
    assert bank.status_code == 201, bank.content
    assert bank.json()["review_warning"] is None


@pytest.mark.django_db
def test_reconciliation_transfer_identity_stays_strict(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    _deposit(portfolio, "100")
    savings = _savings(test_user, portfolio)
    created = _post(api_client, _body(portfolio, savings)).json()
    evidence = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio.id}",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"broker_ledger:{created['broker_ledger_entry_id']}",
            "counterpart_identity": f"bank_movement:{created['bank_movement_id']}",
            "evidence_reference": "not a portfolio transfer group",
        },
        format="json",
    )
    assert evidence.status_code == 422
    assert "transfer_group" in evidence.json()["detail"]
    ledger_before = CashLedgerEntry.objects.count()
    movement_before = CashMovement.objects.count()
    transfer_before = BrokerSavingsTransfer.objects.count()
    named = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio.id}",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": created["identity"],
            "counterpart_identity": created["identity"],
            "evidence_reference": "verified broker savings transfer, not a cash transfer group",
        },
        format="json",
    )
    assert named.status_code == 201, named.content
    record = ContributionEvidenceRecord.objects.get(pk=named.json()["id"])
    assert record.source_identity == created["identity"]
    assert record.counterpart_identity == created["identity"]
    assert record.classification == "TRANSFER_PAIR"
    entry = CashLedgerEntry.objects.get(pk=created["broker_ledger_entry_id"])
    assert entry.transfer_group_id is None
    assert not CashTransferGroup.objects.exists()
    assert CashLedgerEntry.objects.count() == ledger_before
    assert CashMovement.objects.count() == movement_before
    assert BrokerSavingsTransfer.objects.count() == transfer_before


@pytest.mark.django_db
def test_inter_portfolio_transfer_contract_is_unchanged(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    other = Portfolio.objects.create(
        user=test_user, name="Other book", base_currency="EUR", is_active=True
    )
    _deposit(portfolio, "100")
    same = api_client.post(
        "/api/v1/cash/transfers",
        {
            "source_portfolio_id": portfolio.id,
            "target_portfolio_id": portfolio.id,
            "date": "2026-06-15",
            "currency": "EUR",
            "amount": "10",
        },
        format="json",
    )
    assert same.status_code == 400
    moved = api_client.post(
        "/api/v1/cash/transfers",
        {
            "source_portfolio_id": portfolio.id,
            "target_portfolio_id": other.id,
            "date": "2026-06-15",
            "currency": "EUR",
            "amount": "10",
        },
        format="json",
    )
    assert moved.status_code == 201, moved.content
    out_entry = CashLedgerEntry.objects.get(
        portfolio=portfolio, entry_type=CashEntryType.TRANSFER_OUT
    )
    in_entry = CashLedgerEntry.objects.get(
        portfolio=other, entry_type=CashEntryType.TRANSFER_IN
    )
    assert is_cash_aware_external_ledger_entry(out_entry) is True
    assert is_cash_aware_external_ledger_entry(in_entry) is True


@pytest.mark.django_db
def test_anonymous_client_cannot_record_a_transfer(anon_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    savings = _savings(test_user, portfolio)
    response = _post(anon_client, _body(portfolio, savings))
    assert response.status_code in {401, 403}
    assert BrokerSavingsTransfer.objects.count() == 0
