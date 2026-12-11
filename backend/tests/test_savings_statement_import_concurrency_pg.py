"""PostgreSQL locking for savings statement apply (#90).

SQLite skips this test. Run only against disposable Postgres kpulla6_90_acceptance.
"""

from datetime import date
from decimal import Decimal
from threading import Barrier, Thread

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections

from cash.broker_savings import create_broker_savings_transfer
from cash.models import CashEntryType, CashLedgerEntry
from debt.models import CashMovement, CashMovementType, SavingsStatementBrokerLink
from debt.savings_statement_import import (
    SavingsStatementError,
    apply_savings_statement,
    link_savings_statement_broker_transfer,
    preview_savings_statement,
)
from debt.services import create_bank_account
from portfolios.models import Portfolio

pytestmark = pytest.mark.django_db(transaction=True)

STATEMENT = "type,date,amount\nDeposit,15-01-2026,12.00\n"


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for savings statement import locking")
    name = connection.settings_dict["NAME"]
    user = connection.settings_dict["USER"]
    port = str(connection.settings_dict["PORT"])
    host = connection.settings_dict["HOST"]
    assert name.startswith("test_"), name
    assert "kpulla6_90" in name, name
    assert "portfolio_insight" not in name
    assert user == "kpulla90", user
    assert host in {"127.0.0.1", "localhost"}, host
    assert port == "55490", port


def test_concurrent_apply_posts_one_deposit():
    user = get_user_model().objects.create_user(
        username="synthetic-savings",
        email="synthetic-savings@example.com",
        password="synthetic",
    )
    portfolio = Portfolio.objects.create(
        user=user,
        name="Synthetic Savings",
        base_currency="EUR",
        is_default=True,
        is_active=True,
        cash_aware_enabled=True,
    )
    account = create_bank_account(
        user,
        name="Tagesgeld",
        institution_name="Synthetic",
        account_number="TG-90-LOCK",
        currency="EUR",
        portfolio_id=portfolio.id,
        include_in_portfolio_value=True,
    )
    proposal = preview_savings_statement(
        user,
        csv_text=STATEMENT,
        bank_account_id=account.id,
        currency="EUR",
    )
    barrier = Barrier(2)
    results = []
    errors = []

    def run():
        close_old_connections()
        try:
            barrier.wait(5)
            results.append(
                apply_savings_statement(
                    user,
                    proposal_id=proposal["proposal_id"],
                    bank_account_id=account.id,
                    currency="EUR",
                    revision=proposal["revision"],
                )
            )
        except BaseException as exc:
            errors.append(exc)
        finally:
            connections["default"].close()

    threads = [Thread(target=run, daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()

    assert not errors, errors
    assert len(results) == 2
    assert sum(1 for result in results if result["replayed"]) == 1
    assert sum(1 for result in results if result["posted"]) == 1
    posted = [result for result in results if result["posted"]]
    assert len(posted[0]["created_movement_ids"]) == 1
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_DEPOSIT).count() == 1
    movement = CashMovement.objects.get(movement_type=CashMovementType.SAVINGS_DEPOSIT)
    assert movement.amount == Decimal("12.0000")
    assert movement.movement_date == date(2026, 1, 15)


def test_concurrent_links_claim_one_outgoing_leg():
    user = get_user_model().objects.create_user(
        username="synthetic-savings-link",
        email="synthetic-savings-link@example.com",
        password="synthetic",
    )
    portfolio = Portfolio.objects.create(
        user=user,
        name="Synthetic Savings Link",
        base_currency="EUR",
        is_default=True,
        is_active=True,
        cash_aware_enabled=True,
    )
    observations = []
    for suffix in ("A", "B"):
        account = create_bank_account(
            user,
            name=f"Tagesgeld {suffix}",
            institution_name="Synthetic",
            account_number=f"TG-90-LINK-{suffix}",
            currency="EUR",
            portfolio_id=portfolio.id,
            include_in_portfolio_value=True,
        )
        proposal = preview_savings_statement(
            user,
            csv_text="type,date,amount\nDeposit,15-01-2026,12.00\n",
            bank_account_id=account.id,
            currency="EUR",
        )
        applied = apply_savings_statement(
            user,
            proposal_id=proposal["proposal_id"],
            bank_account_id=account.id,
            currency="EUR",
            revision=proposal["revision"],
        )
        observations.extend(applied["observation_ids"])
    assert len(observations) == 2
    entry = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 20),
        currency="EUR",
        entry_type=CashEntryType.TRANSFER_OUT,
        amount=Decimal("-12.0000"),
    )
    before = CashMovement.objects.count()
    broker_before = CashLedgerEntry.objects.count()
    barrier = Barrier(2)
    results = []
    errors = []

    def run(observation_id):
        close_old_connections()
        try:
            barrier.wait(5)
            results.append(
                link_savings_statement_broker_transfer(
                    user,
                    observation_id=observation_id,
                    broker_ledger_entry_id=entry.id,
                )
            )
        except SavingsStatementError as exc:
            errors.append(exc)
        finally:
            connections["default"].close()

    threads = [Thread(target=run, args=(observation_id,), daemon=True) for observation_id in observations]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()

    assert len(results) == 1, (results, errors)
    assert len(errors) == 1
    assert errors[0].code == "already_linked"
    assert results[0]["posted"] is False
    assert results[0]["created_movement_ids"] == []
    assert SavingsStatementBrokerLink.objects.count() == 1
    assert CashMovement.objects.count() == before
    assert CashLedgerEntry.objects.count() == broker_before


def test_concurrent_reuses_claim_one_existing_deposit():
    user = get_user_model().objects.create_user(
        username="synthetic-savings-reuse",
        email="synthetic-savings-reuse@example.com",
        password="synthetic",
    )
    portfolio = Portfolio.objects.create(
        user=user,
        name="Synthetic Savings Reuse",
        base_currency="EUR",
        is_default=True,
        is_active=True,
        cash_aware_enabled=True,
    )
    account = create_bank_account(
        user,
        name="Tagesgeld",
        institution_name="Synthetic",
        account_number="TG-90-REUSE",
        currency="EUR",
        portfolio_id=portfolio.id,
        include_in_portfolio_value=True,
    )
    proposal = preview_savings_statement(
        user,
        csv_text=STATEMENT,
        bank_account_id=account.id,
        currency="EUR",
    )
    applied = apply_savings_statement(
        user,
        proposal_id=proposal["proposal_id"],
        bank_account_id=account.id,
        currency="EUR",
        revision=proposal["revision"],
    )
    observation_id = applied["observation_ids"][0]
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("12.0000"),
    )
    barrier = Barrier(2)
    results = []
    errors = []

    def run(request_key):
        close_old_connections()
        try:
            barrier.wait(5)
            results.append(
                create_broker_savings_transfer(
                    user,
                    portfolio_id=portfolio.id,
                    bank_account_id=account.id,
                    entry_date=date(2026, 1, 20),
                    currency="EUR",
                    amount=Decimal("12.0000"),
                    request_key=request_key,
                    savings_observation_id=observation_id,
                )
            )
        except SavingsStatementError as exc:
            errors.append(exc)
        finally:
            connections["default"].close()

    threads = [
        Thread(target=run, args=(f"reuse-{suffix}",), daemon=True) for suffix in ("a", "b")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()

    assert len(results) == 1, (results, errors)
    assert len(errors) == 1
    assert errors[0].code == "already_linked"
    assert results[0].replayed is False
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_DEPOSIT).count() == 1
    assert CashMovement.objects.filter(movement_type=CashMovementType.TRANSFER_IN).count() == 0
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.TRANSFER_OUT).count() == 1
    assert SavingsStatementBrokerLink.objects.count() == 1
