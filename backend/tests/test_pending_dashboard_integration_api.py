"""#117 combined pending purchase/redemption has one shared reporting value."""
from datetime import date
import pytest
from tests.test_pending_mf_redemption_api import ready, opened, action
from tests.test_pending_mf_purchase_api import _payload, URL
pytestmark=pytest.mark.django_db


def test_purchase_and_redemption_share_summary_history_and_contribution_scope(api_client, legacy_seeded, test_user, monkeypatch):
    monkeypatch.setattr('portfolios.dates.current_date',lambda:date(2026,3,20))
    p=ready(api_client,test_user)
    redemption=opened(api_client,p)
    purchase=api_client.post(URL,_payload(p),format='json')
    assert purchase.status_code==201,purchase.json()
    q={'portfolio_id':p.id,'display_currency':'INR'}
    summary=api_client.get('/api/v1/portfolio/summary',q).json()
    assert summary['current_value']==100004
    buckets={b['label']:b['value'] for b in summary['allocation_buckets']['buckets']}
    assert buckets['Pending']==1044
    assert buckets['Cash / Bank Cash']==98900
    assert summary['total_invested']==60
    contributions=api_client.get('/api/v1/portfolio/net-contributions',q).json()
    assert contributions['net_contributions']==100000
    history=api_client.get('/api/v1/portfolio/allocation-history',{**q,'range':'7D'}).json()
    last=next(point for point in history['points'] if point['date']=='2026-03-20')
    assert last['pending']['value']==1044 and last['total_value']==100004
    assert api_client.get('/api/v1/transactions/review',q).json()['count']==2
    preview=action(api_client,redemption,'receipt-preview',{'receipt_amount':'44','receipt_date':'2026-03-18'}).json()
    receipt=action(api_client,redemption,'receipt',{'receipt_amount':'44','receipt_date':'2026-03-18','revision':preview['revision']})
    assert receipt.status_code==201,receipt.json()
    after=api_client.get('/api/v1/portfolio/summary',q).json()
    assert after['current_value']==100004
    buckets={b['label']:b['value'] for b in after['allocation_buckets']['buckets']}
    assert buckets['Pending']==1000 and buckets['Cash / Bank Cash']==98944


def test_unknown_pending_value_retains_pending_history_bucket(api_client, legacy_seeded, test_user, monkeypatch):
    monkeypatch.setattr('portfolios.dates.current_date',lambda:date(2026,3,20))
    from market_data.models import HistoricalPrice
    p=ready(api_client,test_user);opened(api_client,p,statement_net_receivable=None)
    HistoricalPrice.objects.filter(asset_symbol='120503').delete()
    history=api_client.get('/api/v1/portfolio/allocation-history',{'portfolio_id':p.id,'display_currency':'INR','range':'7D'}).json()
    last=next(point for point in history['points'] if point['date']=='2026-03-20')
    assert last['status']=='unavailable'
    assert last['pending']['value'] is None
    assert last['pending']['percentage'] is None


def test_imported_funding_pending_lifecycle_and_all_scope_fx(api_client, legacy_seeded, test_user, monkeypatch):
    """Independent oracle: INR100000 + EUR1515; pending exchanges no money."""
    from decimal import Decimal
    from portfolios.seed import ensure_default_portfolio
    from portfolios.models import Portfolio
    from fx.models import FXRate
    from tests.conftest import cached_mf_nav
    from tests.test_mutual_fund_unit_guard_api import _post
    from tests.test_broker_stock_import_api import _preview as bp, _apply as ba, _csv, _cash
    from tests.test_savings_statement_import_api import _savings, _preview as sp, _apply as sa, HEADER
    from tests.test_savings_funding_classification_api import _items, _funding_preview, _confirm
    from tests.test_pending_mf_completion_api import _preview, _complete

    monkeypatch.setattr('portfolios.dates.current_date', lambda: date(2026, 4, 20))
    p = ensure_default_portfolio(test_user)
    p.cash_aware_enabled = True
    p.save()
    imported = bp(api_client, _csv(_cash(date='2026-02-01', amount='100000,00', currency='INR')), p.id)
    assert imported.status_code == 200 and imported.json()['can_apply'], imported.content
    assert ba(api_client, imported, p.id).status_code == 200
    assert _post(api_client, portfolio_id=p.id).status_code == 201
    redemption = opened(api_client, p)
    purchase_response = api_client.post(URL, _payload(p), format='json')
    assert purchase_response.status_code == 201, purchase_response.content
    purchase = purchase_response.json()

    other = Portfolio.objects.create(user=test_user, name='Imported EUR', base_currency='EUR', cash_aware_enabled=True)
    broker = bp(api_client, _csv(_cash(reference='EUR-FUND', amount='1000,00'),
        _cash(reference='EUR-INCOME', action='interest', amount='10,00')), other.id)
    assert ba(api_client, broker, other.id).status_code == 200
    bank = _savings(test_user, other)
    savings = sp(api_client, HEADER + 'Deposit,01-04-2026,500.00\nInterest,02-04-2026,5.00\n', bank)
    assert sa(api_client, savings, bank).status_code == 200
    q = {'display_currency': 'INR'}
    assert api_client.get('/api/v1/portfolio/net-contributions', q).json()['net_contributions'] is None
    from datetime import timedelta
    FXRate.objects.bulk_create([FXRate(from_currency='EUR', to_currency='INR', date=date(2026, 2, 1) + timedelta(days=n), rate=Decimal('100'), source='synthetic') for n in range(79)])
    item = _items(api_client, other)[0]
    preview = _funding_preview(api_client, item)
    assert _confirm(api_client, preview, 'combined-funding').status_code == 201
    assert _confirm(api_client, preview, 'combined-funding').json()['replayed']
    baseline = api_client.get('/api/v1/portfolio/summary', {'portfolio_id': other.id, **q}).json()
    assert (baseline['current_value'], baseline['realized_pl']) == (151500, 1500)

    def assert_shared(pending, cash):
        summary = api_client.get('/api/v1/portfolio/summary', q).json()
        assert summary['current_value'] == 251504
        assert summary['realized_pl'] is None
        assert summary['pending_valuation']['profit_status'] == 'partial'
        buckets = {b['label']: b['value'] for b in summary['allocation_buckets']['buckets']}
        assert buckets.get('Pending', 0) == pending
        assert buckets['Cash / Bank Cash'] == cash
        assert api_client.get('/api/v1/portfolio/net-contributions', q).json()['net_contributions'] == 250000
        history = api_client.get('/api/v1/portfolio/allocation-history', {**q, 'range': '7D'}).json()
        current = next(point for point in history['points'] if point['date'] == '2026-04-20')
        assert current['total_value'] == 251504
        assert current.get('pending', {}).get('value', 0) == pending
        for metric, expected in [('value', 251504), ('twror', None)]:
            response = api_client.get('/api/v1/portfolio/performance', {**q, 'range': '7D', 'metric': metric})
            assert response.status_code == 200, response.content
            rows = response.json()
            rows = rows['points'] if isinstance(rows, dict) else rows
            point = next(row for row in rows if row['date'] == '2026-04-20')
            assert point['value'] == expected
        panels_response = api_client.get('/api/v1/analytics/performance-metrics', {**q, 'range': 'ALL'})
        assert panels_response.status_code == 200, panels_response.content
        panels = panels_response.json()['performance_panels']['points']
        executed = next(row for row in panels if row['date'] == '2026-03-16')
        assert executed['qualifier'] == 'Statement-supported pending proceeds'
        assert executed['daily_return'] is None
        assert executed['portfolio_value'] == 201004
        assert api_client.get('/api/v1/portfolio/summary', {'portfolio_id': other.id, **q}).json() == baseline

    assert_shared(1044, 250400)
    receipt_body = {'receipt_amount': '44', 'receipt_date': '2026-03-18'}
    receipt_preview = action(api_client, redemption, 'receipt-preview', receipt_body).json()
    receipt_body.update(revision=receipt_preview['revision'], client_request_id='combined-receipt')
    assert action(api_client, redemption, 'receipt', receipt_body).status_code == 201
    assert action(api_client, redemption, 'receipt', receipt_body).status_code == 200
    assert_shared(1000, 250444)
    cached_mf_nav('120504', '2026-03-10', '40')
    body = {'nav_date': '2026-03-10', 'units_allotted': '25'}
    complete_preview = api_client.post(_preview(purchase['id']), body, format='json')
    assert complete_preview.status_code == 200, complete_preview.content
    body.update(revision=complete_preview.json()['revision'], client_request_id='combined-complete')
    assert api_client.post(_complete(purchase['id']), body, format='json').status_code == 201
    assert api_client.post(_complete(purchase['id']), body, format='json').status_code == 200
    assert_shared(0, 250444)

    cached_mf_nav('120503', '2026-03-15', '11')
    verification = action(api_client, redemption, 'verification-preview', {}).json()
    verified = action(api_client, redemption, 'verify', {
        'revision': verification['revision'], 'client_request_id': 'combined-verify'})
    assert verified.status_code == 201, verified.content
    final = api_client.get('/api/v1/portfolio/summary', q).json()
    assert final['current_value'] == 251510  # Remaining6 units now priced11 instead of10.
    assert final['realized_pl'] == 1504  # EUR15 income + INR4 sale gain.
    assert final['total_invested'] == 1060
    assert api_client.get('/api/v1/transactions/review', q).json()['count'] == 0

    # Changed source invalidates funding evidence without changing either ledger.
    from debt.models import SavingsStatementObservation
    source = item['source_observations'][0]['id']
    stale = _funding_preview(api_client, _items(api_client, other)[0], 'unresolved')
    SavingsStatementObservation.objects.filter(pk=source).update(source_line='Revised synthetic source evidence')
    assert _confirm(api_client, stale, 'combined-stale').status_code == 409
    revised = api_client.get('/api/v1/portfolio/summary', q).json()
    assert (revised['current_value'], revised['realized_pl']) == (251510, 1504)
    assert revised['xirr'] is None
    assert api_client.get('/api/v1/portfolio/net-contributions', q).json()['net_contributions'] == 200000
    assert _confirm(api_client, _funding_preview(api_client, _items(api_client, other)[0]), 'combined-revised').status_code == 201
    assert api_client.get('/api/v1/portfolio/net-contributions', q).json()['net_contributions'] == 250000


@pytest.mark.parametrize('missing', [False, True])
def test_performance_panels_retain_estimate_or_unavailable_receivable(api_client, legacy_seeded, test_user, monkeypatch, missing):
    from market_data.models import HistoricalPrice
    monkeypatch.setattr('portfolios.dates.current_date', lambda: date(2026, 3, 20))
    p = ready(api_client, test_user)
    opened(api_client, p, statement_net_receivable=None)
    if missing:
        HistoricalPrice.objects.filter(asset_symbol='120503').delete()
    response = api_client.get('/api/v1/analytics/performance-metrics', {
        'portfolio_id': p.id, 'display_currency': 'INR', 'range': 'ALL'})
    assert response.status_code == 200, response.content
    point = next(row for row in response.json()['performance_panels']['points'] if row['date'] == '2026-03-20')
    assert point['pending_valuation_status'] == ('unavailable' if missing else 'estimated')
    assert point['qualifier'] == ('Pending proceeds unavailable' if missing else 'Estimated pending proceeds')
    assert point['portfolio_value'] == (None if missing else 100000)
    assert point['daily_return'] is None
    assert point['cumulative_return'] is None
    assert point['drawdown'] is None


@pytest.mark.parametrize('with_fx', [True, False])
def test_pending_panel_fx_queries_are_bounded_by_request(
    api_client, legacy_seeded, test_user, monkeypatch, with_fx,
):
    """An outstanding cross-currency receivable must not query FX per day."""
    from decimal import Decimal
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from fx.models import FXRate

    today = [date(2026, 3, 20)]
    monkeypatch.setattr('portfolios.dates.current_date', lambda: today[0])
    p = ready(api_client, test_user)
    opened(api_client, p)
    if with_fx:
        from datetime import timedelta
        FXRate.objects.bulk_create([
            FXRate(from_currency='INR', to_currency='EUR',
                   date=date(2026, 1, 1) + timedelta(days=n),
                   rate=Decimal('0.01'), source='synthetic')
            for n in range(120)
        ])

    def read():
        with CaptureQueriesContext(connection) as captured:
            response = api_client.get('/api/v1/analytics/performance-metrics', {
                'portfolio_id': p.id, 'display_currency': 'EUR', 'range': 'ALL',
            })
        assert response.status_code == 200, response.content
        fx_queries = [q for q in captured if '"fx_rates"' in q['sql']]
        points = response.json()['performance_panels']['points']
        return len(fx_queries), points

    short_count, short = read()
    today[0] = date(2026, 4, 20)
    long_count, long = read()
    assert len(long) > len(short)
    assert long_count <= short_count + 2
    point = next(row for row in long if row['date'] == '2026-03-20')
    assert point['pending_valuation_status'] == ('supported' if with_fx else 'unavailable')
    assert point['qualifier'] == ('Statement-supported pending proceeds' if with_fx else 'Pending proceeds unavailable')
    assert point['estimated'] is False
    assert point['daily_return'] is None
    if with_fx:
        assert point['portfolio_value'] == pytest.approx(1000.04)


def test_purchase_only_panels_label_dated_cost_estimate(
    api_client, legacy_seeded, test_user, monkeypatch,
):
    monkeypatch.setattr('portfolios.dates.current_date', lambda: date(2026, 3, 20))
    p = ready(api_client, test_user)
    purchase = api_client.post(URL, _payload(p, investment_date='2026-03-10'), format='json')
    assert purchase.status_code == 201, purchase.content
    response = api_client.get('/api/v1/analytics/performance-metrics', {
        'portfolio_id': p.id, 'display_currency': 'INR', 'range': 'ALL',
    })
    assert response.status_code == 200, response.content
    points = {row['date']: row for row in response.json()['performance_panels']['points']}
    assert 'estimated' not in points['2026-03-01']
    point = points['2026-03-20']
    assert point.get('pending_valuation_status') == 'estimated'
    assert point['estimated'] is True
    assert point['qualifier'] == 'Estimated pending investment value'
    assert point['portfolio_value'] == 100000


def test_all_scope_cash_history_matches_summary_with_interleaved_currencies(
    api_client, legacy_seeded, test_user, monkeypatch,
):
    from decimal import Decimal
    from cash.models import CashLedgerEntry, CashEntryType
    from fx.models import FXRate
    from portfolios.models import Portfolio
    monkeypatch.setattr('portfolios.dates.current_date', lambda: date(2026, 3, 20))
    p = ready(api_client, test_user)
    opened(api_client, p)
    other = Portfolio.objects.create(user=test_user, name='Synthetic EUR', cash_aware_enabled=True)
    for day, currency, amount in [
        ('2026-03-02', 'EUR', '1000'), ('2026-03-18', 'EUR', '-100'),
        ('2026-03-03', 'USD', '500'), ('2026-03-19', 'USD', '-50'),
    ]:
        CashLedgerEntry.objects.create(portfolio=other, date=day, currency=currency,
            amount=Decimal(amount), entry_type=CashEntryType.CASH_DEPOSIT if Decimal(amount)>0 else CashEntryType.CASH_WITHDRAWAL)
    for currency, rate in [('USD', '0.9'), ('INR', '0.01')]:
        FXRate.objects.create(from_currency=currency, to_currency='EUR', date=date(2026,3,20),rate=Decimal(rate),source='synthetic')
    q = {'display_currency':'EUR'}
    summary=api_client.get('/api/v1/portfolio/summary',q).json()
    history=api_client.get('/api/v1/portfolio/allocation-history',{**q,'range':'30D'}).json()
    current=history['points'][-1]
    assert summary['current_value'] == pytest.approx(2305.04)
    assert current['total_value'] == pytest.approx(2305.04)
    assert current['cash']['value'] == pytest.approx(2304)


def test_purchase_completion_preserves_historical_estimate_until_nav_date(
    api_client, legacy_seeded, test_user, monkeypatch,
):
    from tests.conftest import cached_mf_nav
    from tests.test_pending_mf_completion_api import _preview, _complete

    monkeypatch.setattr('portfolios.dates.current_date', lambda: date(2026, 3, 20))
    p = ready(api_client, test_user)
    purchase = api_client.post(URL, _payload(p, investment_date='2026-03-10'), format='json')
    assert purchase.status_code == 201, purchase.content
    query = {'portfolio_id': p.id, 'display_currency': 'INR', 'range': 'ALL'}

    def panels():
        response = api_client.get('/api/v1/analytics/performance-metrics', query)
        assert response.status_code == 200, response.content
        return {row['date']: row for row in response.json()['performance_panels']['points']}

    before = panels()
    cached_mf_nav('120504', '2026-03-15', '40')
    body = {'nav_date': '2026-03-15', 'units_allotted': '25'}
    preview = api_client.post(_preview(purchase.json()['id']), body, format='json')
    assert preview.status_code == 200, preview.content
    body.update(revision=preview.json()['revision'], client_request_id='dated-estimate-complete')
    completed = api_client.post(_complete(purchase.json()['id']), body, format='json')
    assert completed.status_code == 201, completed.content
    after = panels()

    assert 'estimated' not in after['2026-03-09']
    for day in range(10, 15):
        key = f'2026-03-{day:02d}'
        assert after[key] == before[key]
        assert after[key]['estimated'] is True
        assert after[key]['pending_valuation_status'] == 'estimated'
        assert after[key]['qualifier'] == 'Estimated pending investment value'
        assert after[key]['portfolio_value'] == 100000
    assert 'estimated' not in after['2026-03-15']
    assert after['2026-03-15']['portfolio_value'] == 100000
    assert after['2026-03-20']['portfolio_value'] == 100000


def test_delayed_completed_buy_panels_use_same_pending_estimate_interval(
    api_client, legacy_seeded, test_user, monkeypatch,
):
    from tests.test_mutual_fund_unit_guard_api import _post

    monkeypatch.setattr('portfolios.dates.current_date', lambda: date(2026, 3, 20))
    p = ready(api_client, test_user)
    buy = _post(api_client, portfolio_id=p.id,
                investment_date='2026-03-10', nav_date='2026-03-15')
    assert buy.status_code == 201, buy.content
    response = api_client.get('/api/v1/analytics/performance-metrics', {
        'portfolio_id': p.id, 'display_currency': 'INR', 'range': 'ALL',
    })
    assert response.status_code == 200, response.content
    points = {row['date']: row for row in response.json()['performance_panels']['points']}
    assert 'estimated' not in points['2026-03-09']
    for day in range(10, 15):
        point = points[f'2026-03-{day:02d}']
        assert point['estimated'] is True
        assert point['qualifier'] == 'Estimated pending investment value'
        assert point['portfolio_value'] == 100000
    assert 'estimated' not in points['2026-03-15']
    assert points['2026-03-15']['portfolio_value'] == 100000


@pytest.mark.parametrize('pending_first', [True, False])
@pytest.mark.parametrize('all_scope', [True, False])
def test_fresh_purchase_preserves_cash_inception_in_bounded_panels(
    api_client, test_user, monkeypatch, pending_first, all_scope,
):
    """Cash predates the first investment; completion must not shorten history."""
    from portfolios.models import Portfolio
    from tests.test_cash_api import _post_deposit
    from tests.conftest import cached_mf_nav
    from tests.test_pending_mf_completion_api import _preview, _complete
    from tests.test_mutual_fund_unit_guard_api import _post

    monkeypatch.setattr('portfolios.dates.current_date', lambda: date(2026, 12, 9))
    monkeypatch.setattr('transactions.pending_mf_completion.current_date',
                        lambda: date(2026, 12, 9))
    p = Portfolio.objects.create(user=test_user, name='Fresh synthetic INR',
                                 base_currency='INR', cash_aware_enabled=True)
    deposit = _post_deposit(api_client, p.id, date='2026-12-01', currency='INR')
    assert deposit.status_code == 201, deposit.content
    query = {'display_currency': 'INR'}
    if not all_scope:
        query['portfolio_id'] = p.id

    def panels():
        results = []
        for range_code in ('ALL', '1Y'):
            response = api_client.get('/api/v1/analytics/performance-metrics',
                                      {**query, 'range': range_code})
            assert response.status_code == 200, response.content
            rows = response.json()['performance_panels']['points']
            assert rows[0]['date'] == '2026-12-01'
            assert rows[-1]['date'] == '2026-12-09'
            assert len(rows) == 9
            assert all(row['portfolio_value'] == 1000 for row in rows)
            assert all(row['daily_return'] in (None, 0) for row in rows)
            results.append({row['date']: row for row in rows})
        assert results[0] == results[1]
        return results[0]

    if pending_first:
        purchase = api_client.post(URL, _payload(p, investment_date='2026-12-08',
            nav_date='2026-12-09', paid_value='100'), format='json')
        assert purchase.status_code == 201, purchase.content
        before = panels()
        cached_mf_nav('120504', '2026-12-09', '10')
        body = {'nav_date': '2026-12-09', 'units_allotted': '10'}
        preview = api_client.post(_preview(purchase.json()['id']), body, format='json')
        assert preview.status_code == 200, preview.content
        body.update(revision=preview.json()['revision'], client_request_id='fresh-complete')
        completed = api_client.post(_complete(purchase.json()['id']), body, format='json')
        assert completed.status_code == 201, completed.content
        after = panels()
        assert after['2026-12-08'] == before['2026-12-08']
    else:
        buy = _post(api_client, portfolio_id=p.id,
                    investment_date='2026-12-08', nav_date='2026-12-09')
        assert buy.status_code == 201, buy.content
        after = panels()
    assert after['2026-12-08']['qualifier'] == 'Estimated pending investment value'
    assert after['2026-12-08']['estimated'] is True
    assert 'estimated' not in after['2026-12-09']
    summary = api_client.get('/api/v1/portfolio/summary', query).json()
    assert summary['current_value'] == 1000


def test_legacy_panels_keep_investment_inception_despite_old_ledger_row(
    api_client, test_user, monkeypatch,
):
    from portfolios.models import Portfolio
    from tests.test_cash_aware_transactions_api import _deposit
    from tests.test_mutual_fund_unit_guard_api import _post

    monkeypatch.setattr('portfolios.dates.current_date', lambda: date(2026, 12, 9))
    p = Portfolio.objects.create(user=test_user, name='Synthetic legacy INR',
                                 base_currency='INR', cash_aware_enabled=False)
    _deposit(p, day='2026-12-01', amount='1000', currency='INR')
    buy = _post(api_client, portfolio_id=p.id,
                investment_date='2026-12-09', nav_date='2026-12-09')
    assert buy.status_code == 201, buy.content
    for range_code in ('ALL', '1Y'):
        response = api_client.get('/api/v1/analytics/performance-metrics', {
            'portfolio_id': p.id, 'display_currency': 'INR', 'range': range_code,
        })
        assert response.status_code == 200, response.content
        points = response.json()['performance_panels']['points']
        assert [point['date'] for point in points] == ['2026-12-09']
        assert points[0]['portfolio_value'] == 100
