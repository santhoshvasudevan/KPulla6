"""Savings funding versus competing confirmations and transfer writers (#116).

Only run using the isolated acceptance runner; SQLite skips these lock proofs.
"""
from datetime import date
from decimal import Decimal

import pytest
from django.db import connection, transaction
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from debt.models import BankAccount
from tests.test_review_scope_concurrency_pg import Worker, waits_for_lock, user_and_portfolio
from tests.test_savings_funding_classification_api import _import, _items, _funding_preview, _confirm

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def isolated_postgres():
    if connection.vendor != 'postgresql':
        pytest.skip('PostgreSQL required for savings-funding contention')
    assert connection.settings_dict['NAME'].startswith('test_kpulla6_acceptance_')


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def fixture():
    user, _ = user_and_portfolio()
    client = client_for(user)
    p, a = _import(client, user)
    item = _items(client, p)[0]
    proposal = _funding_preview(client, item)
    assert proposal.status_code == 200
    return user, client, p, a, item, proposal


def link_payload(p, item):
    outgoing = CashLedgerEntry.objects.create(portfolio=p, date=date(2026, 4, 1), currency='EUR',
        entry_type=CashEntryType.TRANSFER_OUT, amount=Decimal('-500'))
    return dict(observation_id=item['source_observations'][0]['id'], broker_ledger_entry_id=outgoing.id)


def test_transfer_claim_wins_and_waiting_external_confirmation_is_stale():
    user, client, p, a, item, proposal = fixture()
    payload = link_payload(p, item)
    with transaction.atomic():
        BankAccount.objects.select_for_update().get(pk=a.id)
        worker = Worker(lambda: _confirm(client_for(user), proposal, 'waiting-classification'))
        assert waits_for_lock(worker)
        linked = client.post('/api/v1/savings-statement-import/broker-links', payload, format='json')
        assert linked.status_code == 200, linked.content
    response = worker.finish()
    assert response.status_code == 409 and response.json()['code'] == 'stale_revision'
    assert _items(client, p)[0]['classification'] == 'internal'


def test_external_confirmation_wins_and_waiting_transfer_cannot_claim_credit():
    user, client, p, a, item, proposal = fixture()
    payload = link_payload(p, item)
    with transaction.atomic():
        BankAccount.objects.select_for_update().get(pk=a.id)
        worker = Worker(lambda: client_for(user).post('/api/v1/savings-statement-import/broker-links', payload, format='json'))
        assert waits_for_lock(worker)
        assert _confirm(client, proposal).status_code == 201
    response = worker.finish()
    assert response.status_code == 409 and response.json()['code'] == 'external_funding_conflict'
    assert _items(client, p)[0]['classification'] == 'external'


def test_concurrent_confirmation_has_one_current_decision_and_safe_replay():
    user, client, p, a, item, proposal = fixture()
    with transaction.atomic():
        BankAccount.objects.select_for_update().get(pk=a.id)
        worker = Worker(lambda: _confirm(client_for(user), proposal, 'competing-classification'))
        assert waits_for_lock(worker)
        first = _confirm(client, proposal)
        assert first.status_code == 201
    response = worker.finish()
    assert response.status_code == 409 and response.json()['code'] == 'stale_revision'
    assert _confirm(client, proposal).json()['decision_id'] == first.json()['decision_id']
    assert len(_items(client, p)[0]['history']) == 1
