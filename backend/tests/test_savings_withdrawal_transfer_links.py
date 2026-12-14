"""Evidence-only pairing of posted savings debits and imported broker credits."""
from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from debt.models import CashMovement, SavingsStatementBrokerLink, SavingsStatementObservation
from portfolios.models import ContributionEvidenceRecord
from tests.test_savings_statement_import_api import (
    HEADER, LINK, _apply, _portfolio, _preview, _savings,
)
from tests.test_imported_account_evidence_api import _proposal, _transfer_component

pytestmark = pytest.mark.django_db


def _books(client, user):
    p = _portfolio(user)
    a = _savings(user, p)
    preview = _preview(client, HEADER + 'Deposit,01-02-2026,100.00\nMovement,02-02-2026,-40.00\nMovement,03-02-2026,-40.00\n', a)
    assert preview.status_code == 200 and preview.json()['can_apply']
    assert _apply(client, preview, a).status_code == 200
    observations = list(SavingsStatementObservation.objects.filter(bank_account=a, signed_amount__lt=0).order_by('id'))
    component = _transfer_component(p, _proposal(user, p), role='TRANSFER_IN', amount=Decimal('40'), reference='synthetic-incoming', source_row=2)
    component.ledger_entry.date = date(2026, 2, 2)
    component.ledger_entry.save()
    return p, a, observations, component


def _post(client, observation, component):
    return client.post(LINK, {'observation_id': observation.id, 'broker_ledger_entry_id': component.ledger_entry_id}, format='json')


def test_withdrawal_link_and_coverage_evidence_preserve_both_ledgers(api_client, seeded, test_user):
    p, a, observations, component = _books(api_client, test_user)
    before = (list(CashLedgerEntry.objects.values()), list(CashMovement.objects.values()))
    linked = _post(api_client, observations[0], component)
    assert linked.status_code == 200, linked.content
    assert linked.json()['posted'] is False
    assert linked.json()['created_movement_ids'] == []
    replay = _post(api_client, observations[0], component)
    assert replay.status_code == 200 and replay.json()['replayed']
    conflict = _post(api_client, observations[1], component)
    assert conflict.status_code == 409
    identity = f"savings_broker_link:{linked.json()['link_id']}"
    evidence = api_client.post(f'/api/v1/portfolio/reconciliation/evidence?portfolio_id={p.id}', {
        'classification': 'TRANSFER_PAIR', 'source_identity': identity,
        'counterpart_identity': f'broker_ledger:{component.ledger_entry_id}',
        'evidence_reference': 'Synthetic statements: savings debit and broker credit',
    }, format='json')
    assert evidence.status_code == 201, evidence.content
    report = api_client.get('/api/v1/portfolio/reconciliation-report', {'portfolio_id': p.id}).json()
    assert 'unresolved_transfer' not in report['blockers']
    assert before == (list(CashLedgerEntry.objects.values()), list(CashMovement.objects.values()))
    assert SavingsStatementBrokerLink.objects.count() == 1
    assert ContributionEvidenceRecord.objects.filter(classification='TRANSFER_PAIR').count() == 1


@pytest.mark.parametrize('invalid', ['amount', 'direction', 'currency', 'portfolio', 'unimported', 'reversed', 'unposted', 'external', 'movement_type', 'observation_currency', 'unapplied'])
def test_withdrawal_link_rejects_invalid_or_unproven_pairs(api_client, seeded, test_user, invalid):
    p, a, observations, component = _books(api_client, test_user)
    entry = component.ledger_entry
    observation = observations[0]
    if invalid == 'amount':
        entry.amount = Decimal('41')
    elif invalid == 'direction':
        entry.entry_type = CashEntryType.CASH_DEPOSIT
    elif invalid == 'currency':
        entry.currency = 'USD'
    elif invalid == 'portfolio':
        from portfolios.models import Portfolio
        entry.portfolio = Portfolio.objects.create(user=test_user, name='Outside', base_currency='EUR')
    elif invalid == 'unimported':
        component.delete()  # Synthetic SQLite fixture; leave its cash posting intact.
    elif invalid == 'reversed':
        CashMovement.objects.create(user=test_user, bank_account=a, portfolio=p, movement_type='REVERSAL', amount=40, direction='CREDIT', currency='EUR', movement_date=date(2026,2,2), source='SYSTEM', is_reversal=True, reverses=observation.movement, reversal_reason='Synthetic reversal')
    elif invalid == 'unposted':
        observation.posted = False
        observation.save(update_fields=['posted'])
    elif invalid == 'movement_type':
        movement = observation.movement
        movement.movement_type = 'MANUAL_WITHDRAWAL'
        movement.save(update_fields=['movement_type'])
    elif invalid == 'observation_currency':
        observation.currency = 'USD'
        observation.save(update_fields=['currency'])
    elif invalid == 'unapplied':
        component.proposal.status = 'OPEN'
        component.proposal.save(update_fields=['status'])
    elif invalid == 'external':
        from debt.savings_funding import preview, confirm, review_revision
        observation.normalized_type = 'withdrawal'
        observation.save(update_fields=['normalized_type'])
        movement = observation.movement
        movement.movement_type = 'SAVINGS_WITHDRAWAL'
        movement.save(update_fields=['movement_type'])
        review = preview(test_user, movement_id=movement.id, classification='external', reason='Synthetic proven external withdrawal', evidence_reference='Outside account statement', revision=review_revision(movement))
        confirm(test_user, **review['confirmation'], client_request_id='synthetic-external-debit')
    entry.save()
    before = (list(CashLedgerEntry.objects.values()), list(CashMovement.objects.values()))
    result = _post(api_client, observation, component)
    assert result.status_code == 409, result.content
    assert not SavingsStatementBrokerLink.objects.exists()
    assert before == (list(CashLedgerEntry.objects.values()), list(CashMovement.objects.values()))
