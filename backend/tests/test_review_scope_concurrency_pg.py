"""Real PostgreSQL contention coverage for contribution review (#77).

SQLite skips these tests. Run only on a separate disposable PostgreSQL instance,
never the development database. The acceptance runner asserts an isolated host,
port and database before pytest creates its test database.
"""

from datetime import date
from decimal import Decimal
from threading import Event, Thread, current_thread
from time import monotonic

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections, transaction
from rest_framework.test import APIClient

from cash.services import create_cash_deposit, create_cash_transfer
from debt.bank_ledger_services import create_manual_cash_movement
from debt.services import create_bank_account, update_bank_account
from portfolios import review_locks
from portfolios.models import ContributionCoverageConfirmation, ContributionReviewGuard
from portfolios.reconciliation_service import (
    compute_reconciliation_revision,
    create_coverage_confirmation,
    create_evidence,
)
from portfolios.scope import resolve_portfolio_scope
from portfolios.seed import ensure_default_portfolio
from portfolios.services import create_portfolio, update_portfolio

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def postgres_only():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL required for contribution-review contention")
    assert connection.settings_dict["NAME"].startswith("test_"), "Use a disposable test database"


class Worker:
    def __init__(self, fn):
        self.started = Event()
        self.done = Event()
        self.error = None
        self.value = None
        self.pid = None
        self.fn = fn
        self.thread = Thread(target=self.run, daemon=True)
        self.thread.start()
        assert self.started.wait(5), "Worker did not start"

    def run(self):
        close_old_connections()
        try:
            with connections["default"].cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                self.pid = cursor.fetchone()[0]
            self.started.set()
            self.value = self.fn()
        except BaseException as exc:
            self.error = exc
        finally:
            self.started.set()
            connections["default"].close()
            self.done.set()

    def finish(self):
        self.thread.join(8)
        assert not self.thread.is_alive(), "Worker did not finish"
        assert self.error is None, repr(self.error)
        return self.value


def waits_for_lock(worker):
    """Observe an actual database wait, rather than assuming slow scheduling is a lock."""
    deadline = monotonic() + 5
    while monotonic() < deadline:
        if worker.done.is_set():
            return False
        with connection.cursor() as cursor:
            cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [worker.pid])
            row = cursor.fetchone()
        if row and row[0] == "Lock":
            return True
        worker.done.wait(0.01)
    raise AssertionError("Worker neither completed nor entered a PostgreSQL lock wait")


def user_and_portfolio():
    user = get_user_model().objects.create_user(username="synthetic-review-race")
    return user, ensure_default_portfolio(user)


def evidence_for_complete_broker_scope(user):
    client = APIClient()
    client.force_authenticate(user=user)
    portfolio = ensure_default_portfolio(user)
    checkpoint = client.post(
        "/api/v1/portfolio/reconciliation/checkpoints?portfolio_scope=all",
        {
            "opening_date": "2026-01-01",
            "checkpoint_date": "2026-01-31",
            "account_kind": "BROKER",
            "currency": "EUR",
            "portfolio_id": portfolio.id,
            "opening_cash_native": "0",
            "closing_cash_native": "1000",
            "evidence_reference": "Synthetic broker statement",
        },
        format="json",
    )
    assert checkpoint.status_code == 201, checkpoint.content
    evidence = client.post(
        "/api/v1/portfolio/reconciliation/evidence?portfolio_scope=all",
        {
            "classification": "OPENING_CAPITAL",
            "source_identity": "broker_opening:2026-01-01",
            "evidence_reference": "Synthetic inception statement",
        },
        format="json",
    )
    assert evidence.status_code == 201, evidence.content
    report = client.get(
        "/api/v1/portfolio/reconciliation-report?portfolio_scope=all&display_currency=EUR"
    ).json()
    assert report["blockers"] == [], report


@pytest.mark.parametrize("kind", ["broker_deposit", "bank_deposit", "new_portfolio", "new_bank"])
def test_source_first_rejects_stale_confirmation(kind, monkeypatch):
    user, portfolio = user_and_portfolio()
    bank = create_bank_account(
        user, name="Synthetic", institution_name="Synthetic", account_number="race",
        currency="EUR", portfolio_id=portfolio.id,
    )
    update_bank_account(user, bank.id, include_in_portfolio_value=True)
    scope = resolve_portfolio_scope(user, portfolio_scope="all")
    revision = compute_reconciliation_revision(user=user, scope=scope)
    held, release = Event(), Event()
    real_lock = review_locks.acquire_contribution_review_locks

    def gated_lock(**kwargs):
        result = real_lock(**kwargs)
        if current_thread().name == "held-source":
            held.set()
            assert release.wait(5), "Source gate timed out"
        return result

    monkeypatch.setattr(review_locks, "acquire_contribution_review_locks", gated_lock)

    def write():
        current_thread().name = "held-source"
        if kind == "broker_deposit":
            create_cash_deposit(
                user, portfolio_id=portfolio.id, entry_date=date(2026, 1, 1), currency="EUR", amount="25"
            )
        elif kind == "bank_deposit":
            create_manual_cash_movement(
                user, bank_account_id=bank.id, movement_type="MANUAL_DEPOSIT",
                amount=Decimal("25"), movement_date=date(2026, 1, 1), portfolio_id=portfolio.id,
            )
        elif kind == "new_portfolio":
            create_portfolio(user, name="Added during review")
        else:
            create_bank_account(
                user, name="New bank", institution_name="Synthetic", account_number="new",
                currency="EUR", portfolio_id=portfolio.id,
            )

    def confirm():
        try:
            create_coverage_confirmation(
                user=user, scope=scope, status="needs_review", reviewed_revision=revision,
                evidence_summary="Prior revision",
            )
            return "accepted"
        except ValueError as exc:
            return str(exc)

    writer = Worker(write)
    confirmer = None
    try:
        assert held.wait(3), "Source writer did not acquire the review lock"
        confirmer = Worker(confirm)
        blocked = waits_for_lock(confirmer)
    finally:
        release.set()
        writer.finish()
        if confirmer is not None:
            result = confirmer.finish()
    assert blocked, "Confirmation did not wait for the source writer"
    assert result == "stale_review_revision"
    assert not ContributionCoverageConfirmation.objects.filter(user=user).exists()


@pytest.mark.parametrize(
    "kind",
    ["broker_deposit", "bank_deposit", "evidence", "transfer", "new_portfolio",
     "new_bank", "activate_portfolio", "deactivate_portfolio"],
)
def test_confirmation_first_serializes_source_changes(kind, monkeypatch):
    user, portfolio = user_and_portfolio()
    target = create_portfolio(user, name="Existing second")
    if kind == "activate_portfolio":
        update_portfolio(user, target.id, is_active=False)
    bank = create_bank_account(
        user, name="Synthetic", institution_name="Synthetic", account_number="race",
        currency="EUR", portfolio_id=portfolio.id,
    )
    update_bank_account(user, bank.id, include_in_portfolio_value=True)
    create_cash_deposit(
        user, portfolio_id=portfolio.id, entry_date=date(2026, 1, 10), currency="EUR", amount="1000"
    )
    evidence_for_complete_broker_scope(user)
    scope = resolve_portfolio_scope(user, portfolio_scope="all")
    revision = compute_reconciliation_revision(user=user, scope=scope)
    paused, release = Event(), Event()
    manager = ContributionCoverageConfirmation.objects
    real_create = manager.create

    def gated_create(**kwargs):
        paused.set()
        assert release.wait(5), "Confirmation gate timed out"
        return real_create(**kwargs)

    monkeypatch.setattr(manager, "create", gated_create)

    def confirm():
        return create_coverage_confirmation(
            user=user, scope=scope, status="complete_from_inception", reviewed_revision=revision,
            evidence_summary="Reviewed inception evidence",
        ).pk

    def write():
        if kind == "broker_deposit":
            create_cash_deposit(
                user, portfolio_id=portfolio.id, entry_date=date(2026, 1, 20), currency="EUR", amount="25"
            )
        elif kind == "bank_deposit":
            create_manual_cash_movement(
                user, bank_account_id=bank.id, movement_type="MANUAL_DEPOSIT",
                amount=Decimal("25"), movement_date=date(2026, 1, 20), portfolio_id=portfolio.id,
            )
        elif kind == "evidence":
            create_evidence(
                user=user, scope=scope, classification="PROVENANCE_NOTE",
                source_identity="synthetic:race", evidence_reference="Synthetic",
            )
        elif kind == "transfer":
            create_cash_transfer(
                user, source_portfolio_id=portfolio.id, target_portfolio_id=target.id,
                entry_date=date(2026, 1, 20), source_currency="EUR", source_amount="25",
                target_currency="EUR", target_amount="25",
            )
        elif kind == "new_portfolio":
            create_portfolio(user, name="Added during confirmation")
        elif kind == "new_bank":
            create_bank_account(
                user, name="Added bank", institution_name="Synthetic", account_number="new",
                currency="EUR", portfolio_id=portfolio.id,
            )
        else:
            update_portfolio(user, target.id, is_active=(kind == "activate_portfolio"))

    confirmer = Worker(confirm)
    writer = None
    try:
        assert paused.wait(5), "Confirmation did not reach its final write"
        writer = Worker(write)
        blocked = waits_for_lock(writer)
    finally:
        release.set()
        confirmation_id = confirmer.finish()
        if writer is not None:
            writer.finish()
    assert blocked, f"{kind} committed after the final revision check but before confirmation"
    assert confirmation_id
    fresh_scope = resolve_portfolio_scope(user, portfolio_scope="all")
    assert compute_reconciliation_revision(user=user, scope=fresh_scope) != revision


def test_first_review_guard_is_shared_by_concurrent_creators():
    user = get_user_model().objects.create_user(username="fresh-guard-owner")
    assert not ContributionReviewGuard.objects.filter(user=user).exists()

    def create_guard():
        with transaction.atomic():
            review_locks.acquire_contribution_review_locks(user=user, portfolio_ids=[])

    workers = []
    try:
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=user.pk)
            workers = [Worker(create_guard), Worker(create_guard)]
            assert all(waits_for_lock(worker) for worker in workers)
    finally:
        for worker in workers:
            worker.finish()
    assert ContributionReviewGuard.objects.filter(
        user=user, scope_kind="all", portfolio__isnull=True
    ).count() == 1



def test_concurrent_default_portfolio_creation_uses_one_membership():
    user = get_user_model().objects.create_user(username="fresh-default-owner")
    workers = []
    try:
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=user.pk)
            workers = [
                Worker(lambda: ensure_default_portfolio(user).pk),
                Worker(lambda: ensure_default_portfolio(user).pk),
            ]
            assert all(waits_for_lock(worker) for worker in workers)
    finally:
        results = [worker.finish() for worker in workers]
    assert len(set(results)) == 1
    from portfolios.models import Portfolio

    assert Portfolio.objects.filter(user=user, is_default=True).count() == 1
