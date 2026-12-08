"""#116 classify imported external funding without another cash posting."""
import pytest
from tests.test_broker_stock_import_api import _preview as broker_preview, _apply as broker_apply, _csv, _cash
from tests.test_savings_statement_import_api import _portfolio, _savings, _preview, _apply, HEADER

pytestmark = pytest.mark.django_db


def test_proven_external_savings_funding_changes_contributions_not_wealth(api_client, legacy_seeded, test_user):
    portfolio = _portfolio(test_user)
    account = _savings(test_user, portfolio)
    broker = broker_preview(api_client, _csv(
        _cash(reference='FUNDING-116', amount='1000,00'),
        _cash(reference='INTEREST-116', action='interest', amount='10,00'),
    ), portfolio.id)
    assert broker.status_code == 200 and broker.json()['can_apply']
    assert broker_apply(api_client, broker, portfolio.id).status_code == 200
    savings = _preview(api_client, HEADER + 'Deposit,01-04-2026,500.00\nInterest,02-04-2026,5.00\n', account)
    assert savings.status_code == 200 and savings.json()['can_apply']
    assert _apply(api_client, savings, account).status_code == 200
    query = {'portfolio_id': portfolio.id, 'display_currency': 'EUR'}
    before = api_client.get('/api/v1/portfolio/summary', query).json()
    assert before['current_value'] == 1515 and before['realized_pl'] == 15
    review = api_client.get('/api/v1/savings-funding-review', query)
    assert review.status_code == 200, review.content
    item = review.json()['items'][0]
    preview = api_client.post('/api/v1/savings-funding-review/preview', {
        'movement_id': item['movement_id'], 'classification': 'external',
        'reason': 'Fresh investor funding from an outside account',
        'evidence_reference': 'Synthetic external-bank transfer statement',
        'revision': item['revision'],
    }, format='json')
    assert preview.status_code == 200, preview.content
    assert preview.json()['cash_change'] == '0.0000'
    confirmed = api_client.post('/api/v1/savings-funding-review/confirm', {
        **preview.json()['confirmation'], 'client_request_id': 'synthetic-funding-116',
    }, format='json')
    assert confirmed.status_code == 201, confirmed.content
    contributions = api_client.get('/api/v1/portfolio/net-contributions', query).json()
    assert contributions['net_contributions'] == 1500
    after = api_client.get('/api/v1/portfolio/summary', query).json()
    assert after['current_value'] == 1515 and after['realized_pl'] == 15


def _import(client, user, text=HEADER + 'Deposit,01-04-2026,500.00\n'):
    p = _portfolio(user)
    a = _savings(user, p)
    proposal = _preview(client, text, a)
    assert proposal.status_code == 200 and proposal.json()['can_apply'], proposal.content
    assert _apply(client, proposal, a).status_code == 200
    return p, a


def _items(client, portfolio):
    r = client.get('/api/v1/savings-funding-review', {'portfolio_id': portfolio.id})
    assert r.status_code == 200, r.content
    return r.json()['items']


def _funding_preview(client, item, classification='external', **overrides):
    data = dict(movement_id=item['movement_id'], classification=classification,
                reason='Verified outside-account funding', evidence_reference='Synthetic bank statement', revision=item['revision'])
    data.update(overrides)
    return client.post('/api/v1/savings-funding-review/preview', data, format='json')


def _confirm(client, preview, key='funding-116'):
    return client.post('/api/v1/savings-funding-review/confirm',
                       {**preview.json()['confirmation'], 'client_request_id': key}, format='json')


def test_funding_review_is_revision_bound_idempotent_and_revocable(api_client, legacy_seeded, test_user):
    p, a = _import(api_client, test_user)
    item = _items(api_client, p)[0]
    first = _funding_preview(api_client, item)
    competing = _funding_preview(api_client, item, reason='A concurrent review')
    assert _confirm(api_client, first).status_code == 201
    assert _confirm(api_client, first).json()['replayed'] is True
    stale = _confirm(api_client, competing, 'competitor')
    assert stale.status_code == 409 and stale.json()['code'] == 'stale_revision'
    current = _items(api_client, p)[0]
    assert current['classification'] == 'external' and len(current['history']) == 1
    revoked = _funding_preview(api_client, current, 'unresolved', reason='Evidence was for another account')
    assert _confirm(api_client, revoked, 'revoke').status_code == 201
    latest = _items(api_client, p)[0]
    assert latest['classification'] == 'unresolved' and len(latest['history']) == 2
    query = {'portfolio_id': p.id, 'display_currency': 'EUR'}
    assert api_client.get('/api/v1/portfolio/net-contributions', query).json()['net_contributions'] == 0
    assert api_client.get('/api/v1/portfolio/summary', query).json()['current_value'] == 500
    coverage = api_client.get('/api/v1/portfolio/reconciliation-report', query).json()
    assert 'unresolved_savings_funding' in coverage['blockers']


def test_unresolved_funding_qualifies_returns_and_external_flows_use_original_dates(api_client, legacy_seeded, test_user):
    p, a = _import(api_client, test_user, HEADER + 'Deposit,01-04-2026,500.00\nInterest,02-04-2026,5.00\nWithdrawal,03-04-2026,-100.00\n')
    query = {'portfolio_id': p.id, 'display_currency': 'EUR'}
    before = api_client.get('/api/v1/portfolio/summary', query).json()
    assert before['xirr'] is None
    assert any('unresolved' in w.lower() for w in before.get('warnings', []))
    for item in _items(api_client, p):
        assert _confirm(api_client, _funding_preview(api_client, item), f"movement-{item['movement_id']}").status_code == 201
    nc = api_client.get('/api/v1/portfolio/net-contributions', query).json()
    assert (nc['gross_contributions'], nc['gross_withdrawals'], nc['net_contributions']) == (500, 100, 400)
    after = api_client.get('/api/v1/portfolio/summary', query).json()
    assert after['current_value'] == 405 and after['realized_pl'] == 5
    import pyxirr
    from datetime import date
    expected = pyxirr.xirr([date(2026,4,1), date(2026,4,3), date.today()], [-500,100,405])
    assert after['xirr'] == pytest.approx(expected, abs=1e-9)
    performance = api_client.get('/api/v1/portfolio/performance', {**query, 'metric':'twror', 'range':'ALL'})
    assert performance.status_code == 200, performance.content
    points = performance.json()
    assert points[-1]['value'] == pytest.approx(1.0, abs=1e-9), points[-3:]


def test_external_classification_and_transfer_claim_are_mutually_exclusive(api_client, legacy_seeded, test_user):
    p, a = _import(api_client, test_user)
    item = _items(api_client, p)[0]
    assert _confirm(api_client, _funding_preview(api_client, item)).status_code == 201
    from cash.models import CashLedgerEntry, CashEntryType
    from datetime import date
    from decimal import Decimal
    outgoing = CashLedgerEntry.objects.create(portfolio=p, date=date(2026,4,1), currency='EUR',
                                              entry_type=CashEntryType.TRANSFER_OUT, amount=Decimal('-500'))
    observation_id = item['source_observations'][0]['id']
    link_data = {'observation_id': observation_id, 'broker_ledger_entry_id': outgoing.id}
    conflict = api_client.post('/api/v1/savings-statement-import/broker-links', link_data, format='json')
    assert conflict.status_code == 409, conflict.content
    assert conflict.json()['code'] == 'external_funding_conflict'
    current = _items(api_client, p)[0]
    assert _confirm(api_client, _funding_preview(api_client, current, 'unresolved'), 'revoke').status_code == 201
    stale_preview = _funding_preview(api_client, _items(api_client, p)[0])
    linked = api_client.post('/api/v1/savings-statement-import/broker-links', link_data, format='json')
    assert linked.status_code == 200 and linked.json()['posted'] is False, linked.content
    assert _confirm(api_client, stale_preview, 'stale-after-link').status_code == 409
    internal = _items(api_client, p)[0]
    assert internal['classification'] == 'internal' and internal['permitted_actions'] == []
    assert _funding_preview(api_client, internal).status_code == 409
    nc = api_client.get('/api/v1/portfolio/net-contributions', {'portfolio_id':p.id, 'display_currency':'EUR'}).json()
    assert nc['net_contributions'] == 0


def test_funding_review_enforces_auth_owner_scope_and_evidence(api_client, legacy_seeded, test_user, other_user, anon_client):
    p, a = _import(api_client, test_user)
    item = _items(api_client, p)[0]
    assert anon_client.get('/api/v1/savings-funding-review').status_code in (401,403)
    from rest_framework.test import APIClient
    other = APIClient()
    other.force_authenticate(user=other_user)
    assert other.get('/api/v1/savings-funding-review').json()['items'] == []
    assert other.get('/api/v1/savings-funding-review', {'portfolio_id':p.id}).status_code == 404
    assert _funding_preview(other, item).status_code == 404
    valid = _funding_preview(api_client, item)
    assert _confirm(other, valid).status_code == 404
    assert _funding_preview(api_client, item, evidence_reference=' ').status_code == 400
    assert _funding_preview(api_client, item, reason=' ').status_code == 400
    assert _funding_preview(api_client, item, classification='internal').status_code == 400
    invalid = api_client.post('/api/v1/savings-funding-review/confirm', {'token':'tampered','client_request_id':'forged'}, format='json')
    assert invalid.status_code == 400
    from portfolios.models import Portfolio
    unrelated = Portfolio.objects.create(user=test_user, name='Unrelated', base_currency='EUR')
    assert _items(api_client, unrelated) == []
    assert _confirm(api_client, valid).status_code == 201
    assert api_client.get('/api/v1/portfolio/net-contributions', {'portfolio_id':unrelated.id, 'display_currency':'EUR'}).json()['net_contributions'] == 0


def test_exact_reimport_and_request_replay_keep_one_posting_and_source_classification(api_client, legacy_seeded, test_user):
    text = HEADER + 'Deposit,01-04-2026,500.00\nInterest,02-04-2026,5.00\n'
    p, a = _import(api_client, test_user, text)
    item = _items(api_client, p)[0]
    preview = _funding_preview(api_client, item)
    first = _confirm(api_client, preview)
    assert first.status_code == 201
    source_revision = _items(api_client, p)[0]['revision']
    reimport = _preview(api_client, text, a)
    assert _apply(api_client, reimport, a).status_code == 200
    current = _items(api_client, p)
    assert len(current) == 1 and current[0]['classification'] == 'external'
    assert current[0]['revision'] == source_revision and len(current[0]['history']) == 1
    assert _confirm(api_client, preview).json()['decision_id'] == first.json()['decision_id']
    other_payload = _funding_preview(api_client, current[0], reason='Different review')
    conflict = _confirm(api_client, other_payload)
    assert conflict.status_code == 409 and conflict.json()['code'] == 'request_conflict'
    summary = api_client.get('/api/v1/portfolio/summary', {'portfolio_id':p.id, 'display_currency':'EUR'}).json()
    assert summary['current_value'] == 505 and summary['realized_pl'] == 5


def test_scope_change_stales_preview_and_classification_stales_coverage(api_client, legacy_seeded, test_user):
    p, a = _import(api_client, test_user)
    before = _funding_preview(api_client, _items(api_client, p)[0])
    changed = api_client.put(f'/api/v1/bank-accounts/{a.id}', {'include_in_portfolio_value':False}, format='json')
    assert changed.status_code == 200
    stale = _confirm(api_client, before)
    assert stale.status_code == 409 and stale.json()['code'] == 'stale_revision'
    assert api_client.put(f'/api/v1/bank-accounts/{a.id}', {'include_in_portfolio_value':True}, format='json').status_code == 200
    query = {'portfolio_id':p.id, 'display_currency':'EUR'}
    report_before = api_client.get('/api/v1/portfolio/reconciliation-report', query).json()
    assert _confirm(api_client, _funding_preview(api_client, _items(api_client, p)[0])).status_code == 201
    report_after = api_client.get('/api/v1/portfolio/reconciliation-report', query).json()
    assert report_before['revision'] != report_after['revision']
    assert report_after['status'] == 'needs_review'
    assert 'unresolved_savings_funding' not in report_after['blockers']
    stale_coverage = api_client.post(f'/api/v1/portfolio/reconciliation/confirm?portfolio_id={p.id}', {
        'reviewed_revision':report_before['revision'], 'status':'needs_review', 'evidence_summary':'Old review'}, format='json')
    assert stale_coverage.status_code == 409


def test_missing_fx_is_unavailable_then_uses_cached_original_date_rates(api_client, legacy_seeded, test_user):
    p = _portfolio(test_user)
    a = _savings(test_user, p, currency='USD')
    text = HEADER + 'Deposit,01-04-2026,500.00\nWithdrawal,03-04-2026,-100.00\n'
    proposal = _preview(api_client, text, a, currency='USD')
    assert _apply(api_client, proposal, a, currency='USD').status_code == 200
    for item in _items(api_client, p):
        assert _confirm(api_client, _funding_preview(api_client, item), f"fx-{item['movement_id']}").status_code == 201
    query = {'portfolio_id':p.id, 'display_currency':'EUR'}
    missing = api_client.get('/api/v1/portfolio/net-contributions', query).json()
    assert missing['net_contributions'] is None
    assert api_client.get('/api/v1/portfolio/summary', query).json()['xirr'] is None
    from fx.models import FXRate
    from datetime import date
    from decimal import Decimal
    FXRate.objects.create(from_currency='USD',to_currency='EUR',date=date(2026,4,1),rate=Decimal('0.8'),source='synthetic')
    FXRate.objects.create(from_currency='USD',to_currency='EUR',date=date(2026,4,3),rate=Decimal('0.9'),source='synthetic')
    # Historic deposit 500×0.8 minus withdrawal100×0.9 =310, regardless of today's FX.
    FXRate.objects.create(from_currency='USD',to_currency='EUR',date=date.today(),rate=Decimal('0.5'),source='synthetic')
    converted = api_client.get('/api/v1/portfolio/net-contributions', query).json()
    assert (converted['gross_contributions'], converted['gross_withdrawals'], converted['net_contributions']) == (400,90,310)


def test_reuse_transfer_rejects_external_credit_without_posting_cash(api_client, legacy_seeded, test_user):
    p, a = _import(api_client, test_user)
    deposit = api_client.post('/api/v1/cash/deposits', {'portfolio_id':p.id,'date':'2026-03-01','currency':'EUR','amount':'500'}, format='json')
    assert deposit.status_code == 201, deposit.content
    item = _items(api_client, p)[0]
    assert _confirm(api_client, _funding_preview(api_client, item)).status_code == 201
    body = dict(portfolio_id=p.id,bank_account_id=a.id,date='2026-04-01',currency='EUR',amount='500',
                direction='BROKER_TO_SAVINGS',request_key='reuse-external',savings_observation_id=item['source_observations'][0]['id'])
    conflict = api_client.post('/api/v1/cash/broker-savings-transfers', body, format='json')
    assert conflict.status_code == 409, conflict.content
    assert conflict.json()['code'] == 'external_funding_conflict'
    summary = api_client.get('/api/v1/portfolio/summary', {'portfolio_id':p.id,'display_currency':'EUR'}).json()
    assert summary['current_value'] == 1000


def test_reversal_preserves_proven_historical_flow_and_offsets_without_blocking(api_client, legacy_seeded, test_user):
    from datetime import date
    from decimal import Decimal
    from debt.models import CashMovement, CashMovementDirection
    p, a = _import(api_client, test_user)
    item = _items(api_client, p)[0]
    assert _confirm(api_client, _funding_preview(api_client, item)).status_code == 201
    original = CashMovement.objects.get(pk=item['movement_id'])
    CashMovement.objects.create(user=test_user, bank_account=a, portfolio=p, movement_type='REVERSAL',
        movement_date=date(2026, 4, 3), amount=Decimal('500'), currency='EUR',
        direction=CashMovementDirection.DEBIT, is_reversal=True, reverses=original)
    review = _items(api_client, p)[0]
    assert review['classification'] == 'reversed' and review['permitted_actions'] == []
    query = {'portfolio_id':p.id, 'display_currency':'EUR'}
    contributions = api_client.get('/api/v1/portfolio/net-contributions', query).json()
    assert (contributions['gross_contributions'], contributions['gross_withdrawals'], contributions['net_contributions']) == (500,500,0)
    report = api_client.get('/api/v1/portfolio/reconciliation-report', query).json()
    assert 'unresolved_savings_funding' not in report['blockers']
    from debt.cash_ledger_flows import build_bank_cash_twror_external_flows
    from portfolios.scope import resolve_portfolio_scope
    scope = resolve_portfolio_scope(user=test_user, portfolio_id=p.id)
    flows, unknown = build_bank_cash_twror_external_flows(test_user, scope, calculation_currency='EUR')
    assert flows == {date(2026,4,1):Decimal('500'), date(2026,4,3):Decimal('-500')}
    assert unknown is None


def test_review_queries_do_not_grow_with_movement_or_decision_history(api_client, legacy_seeded, test_user, django_assert_max_num_queries):
    p, a = _import(api_client, test_user, HEADER + ''.join(f'Deposit,{day:02d}-04-2026,10.00\n' for day in range(1,21)))
    for item in _items(api_client, p)[:1]:
        for index in range(6):
            current = _items(api_client, p)[0]
            assert _confirm(api_client, _funding_preview(api_client, current), f'history-{index}').status_code == 201
    with django_assert_max_num_queries(20):
        response = api_client.get('/api/v1/savings-funding-review', {'portfolio_id':p.id})
    assert response.status_code == 200 and len(response.json()['items']) == 20


def test_source_correction_invalidates_classification_and_pending_confirmation(api_client, legacy_seeded, test_user):
    from debt.models import SavingsStatementObservation
    p, a = _import(api_client, test_user)
    item = _items(api_client, p)[0]
    assert _confirm(api_client, _funding_preview(api_client, item)).status_code == 201
    pending = _funding_preview(api_client, _items(api_client, p)[0], 'unresolved')
    SavingsStatementObservation.objects.filter(pk=item['source_observations'][0]['id']).update(source_line='Corrected synthetic source')
    current = _items(api_client, p)[0]
    assert current['classification'] == 'unresolved' and current['history'][0]['source_current'] is False
    assert _confirm(api_client, pending, 'source-corrected').status_code == 409
    query = {'portfolio_id':p.id, 'display_currency':'EUR'}
    assert api_client.get('/api/v1/portfolio/net-contributions', query).json()['net_contributions'] == 0
    assert api_client.get('/api/v1/portfolio/summary', query).json()['xirr'] is None
    assert 'unresolved_savings_funding' in api_client.get('/api/v1/portfolio/reconciliation-report', query).json()['blockers']


def test_review_scope_matches_value_inclusion_and_indirect_associations(api_client, legacy_seeded, test_user):
    from debt.models import CashMovement
    p, a = _import(api_client, test_user)
    # A null current account link does not discard its historical association.
    a.portfolio = None
    a.save()
    assert len(_items(api_client, p)) == 1
    for field in ('include_in_portfolio_value', 'is_active'):
        setattr(a, field, False)
        a.save()
        assert _items(api_client, p) == []
        query = {'portfolio_id':p.id}
        assert 'unresolved_savings_funding' not in api_client.get('/api/v1/portfolio/reconciliation-report', query).json()['blockers']
        setattr(a, field, True)
        a.save()
    # Unassigned wealth participates only in the all-scope value boundary.
    CashMovement.objects.filter(bank_account=a).update(portfolio=None)
    assert _items(api_client, p) == []
    all_scope = api_client.get('/api/v1/savings-funding-review').json()
    assert all_scope['unresolved_count'] == 1


def test_funding_decision_stales_an_already_previewed_statement_correction():
    from tests.test_statement_correction_api import _books, _client, _preview as correction_preview, APPLY
    books = _books()
    client = _client(books['user'])
    p, _ = _import(client, books['user'])
    correction = correction_preview(client, books)
    assert correction.status_code == 200 and correction.json()['can_apply'], correction.content
    item = next(i for i in _items(client, p) if i['classification'] == 'unresolved')
    assert _confirm(client, _funding_preview(client, item)).status_code == 201
    response = client.post(APPLY, {'proposal_id':correction.json()['proposal_id'],
        'portfolio_id':p.id, 'revision':correction.json()['revision']}, format='json')
    assert response.status_code == 409 and response.json()['code'] == 'stale_proposal', response.content
