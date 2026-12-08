"""Dated pending value uses source proceeds or a pre-execution observation (#112)."""
from datetime import date
from decimal import Decimal
import pytest
from market_data.models import HistoricalPrice, AssetType
from fx.models import FXRate
from tests.conftest import cached_mf_nav
from tests.test_pending_mf_redemption_api import ready,opened,action
pytestmark=pytest.mark.django_db

@pytest.fixture
def asof(monkeypatch):
    monkeypatch.setattr('portfolios.dates.current_date',lambda:date(2026,3,20))

def summary(c,p=None,**extra):
    q={'portfolio_id':p.id} if p else {'portfolio_scope':'all'}
    r=c.get('/api/v1/portfolio/summary',{**q,'display_currency':'INR',**extra})
    assert r.status_code==200,r.json()
    return r.json()

def test_statement_receivable_is_value_not_cash_and_replaced_on_receipt(api_client,legacy_seeded,test_user,asof):
    p=ready(api_client,test_user);row=opened(api_client,p)
    cached_mf_nav('120503','2026-03-20','20')
    s=summary(api_client,p)
    assert s['current_value']==pytest.approx(100064)
    assert s['total_invested']==60
    assert s['realized_pl'] is None and s['total_pl'] is None
    assert s['pending_valuation']['value']==44
    assert s['pending_valuation']['status']=='supported'
    assert s['pending_valuation']['items'][0]['basis']=='statement_net'
    buckets={i['label']:i['value'] for i in s['allocation_buckets']['buckets']}
    assert buckets['Pending']==44 and buckets['Cash / Bank Cash']==99900
    before=next(v for v in s['timeseries'] if v['date']=='2026-03-16')
    assert before['portfolio_value']==100004
    prev=action(api_client,row,'receipt-preview',dict(receipt_amount='44',receipt_date='2026-03-18')).json()
    r=action(api_client,row,'receipt',dict(receipt_amount='44',receipt_date='2026-03-18',revision=prev['revision'],client_request_id='receive'))
    assert r.status_code==201,r.json()
    after=summary(api_client,p)
    assert after['current_value']==s['current_value']
    assert not any(b['label']=='Pending' for b in after['allocation_buckets']['buckets'])
    assert next(v for v in after['timeseries'] if v['date']=='2026-03-16')['portfolio_value']==100004
    assert next(v for v in after['timeseries'] if v['date']=='2026-03-18')['portfolio_value']==100004

def test_estimate_stops_at_execution_and_all_scope_converts_once(api_client,legacy_seeded,test_user,asof):
    p=ready(api_client,test_user);opened(api_client,p,statement_net_receivable=None)
    cached_mf_nav('120503','2026-03-20','20')
    s=summary(api_client,p)
    assert s['current_value']==100060
    item=s['pending_valuation']['items'][0]
    assert item['amount']==40 and item['as_of']=='2026-03-01' and item['estimated']
    assert item['basis']=='cached_nav_estimate'
    assert summary(api_client)['current_value']==s['current_value']
    FXRate.objects.create(from_currency='INR',to_currency='EUR',date=date(2026,3,20),rate=Decimal('0.01'))
    eur=summary(api_client,p,display_currency='EUR')
    assert eur['current_value']==pytest.approx(1000.6)
    assert eur['pending_valuation']['items'][0]['display_value']==pytest.approx(0.4)

def test_unknown_amount_is_not_zero_and_unaffected_holding_still_reports(api_client,legacy_seeded,test_user,asof):
    p=ready(api_client,test_user);opened(api_client,p,statement_net_receivable=None)
    HistoricalPrice.objects.filter(asset_type=AssetType.MUTUAL_FUND,date__lte='2026-03-15').delete()
    cached_mf_nav('120503','2026-03-20','20')
    s=summary(api_client,p)
    assert s['current_value'] is None and s['pending_valuation']['value'] is None
    assert s['pending_valuation']['status']=='unavailable'
    assert next(v for v in s['timeseries'] if v['date']=='2026-03-16')['portfolio_value'] is None
    h=api_client.get('/api/v1/portfolio/holdings',{'portfolio_id':p.id,'display_currency':'INR'})
    assert h.status_code==200

def test_history_pending_bucket_and_bounded_values(api_client,legacy_seeded,test_user,asof):
    p=ready(api_client,test_user);opened(api_client,p,statement_net_receivable=None)
    s=summary(api_client,p)
    h=api_client.get('/api/v1/portfolio/allocation-history',{'portfolio_id':p.id,'display_currency':'INR','range':'7D'})
    assert h.status_code==200,h.json()
    body=h.json()
    points=body.get('points',[])
    today=next(v for v in points if v['date']=='2026-03-20')
    assert today['pending']['value']==40
    assert today['cash']['value']==99900
    assert today['total_value']==100000
    for metric in ['value','twror']:
        r=api_client.get('/api/v1/portfolio/performance',{'portfolio_id':p.id,'display_currency':'INR','range':'7D','metric':metric})
        assert r.status_code==200,r.json()
        rows=r.json();rows=rows.get('points',[]) if isinstance(rows,dict) else rows
        final=next(v for v in rows if v['date']=='2026-03-20')
        assert final['value']==(100000 if metric=='value' else None)
        assert final.get('pending_valuation_status')=='estimated'

def test_legacy_receipt_does_not_invent_cash(api_client,legacy_seeded,test_user,asof):
    from portfolios.seed import ensure_default_portfolio
    from tests.test_mutual_fund_unit_guard_api import _post
    from cash.models import CashLedgerEntry
    p=ensure_default_portfolio(test_user)
    p.cash_aware_enabled=False;p.save(update_fields=['cash_aware_enabled'])
    assert _post(api_client,portfolio_id=p.id).status_code==201
    row=opened(api_client,p,statement_net_receivable='40')
    assert summary(api_client,p)['current_value']==100
    prev=action(api_client,row,'receipt-preview',dict(receipt_amount='40',receipt_date='2026-03-18')).json()
    r=action(api_client,row,'receipt',dict(receipt_amount='40',receipt_date='2026-03-18',revision=prev['revision']))
    assert r.status_code==201,r.json()
    assert not CashLedgerEntry.objects.exists()
    assert summary(api_client,p)['current_value']==60


def test_pending_unknown_is_distinct_from_missing_fx(api_client,legacy_seeded,test_user,asof):
    p=ready(api_client,test_user);opened(api_client,p,statement_net_receivable=None)
    HistoricalPrice.objects.filter(asset_type=AssetType.MUTUAL_FUND,date__lte='2026-03-15').delete()
    cached_mf_nav('120503','2026-03-20','20')
    s=summary(api_client,p)
    assert s['fx_status']=='ok'
    assert next(b for b in s['allocation_buckets']['buckets'] if b['label']=='Pending')['value'] is None

def test_metric_sheet_qualifies_returns_without_hiding_dated_values(api_client,legacy_seeded,test_user,asof):
    p=ready(api_client,test_user);opened(api_client,p)
    r=api_client.get('/api/v1/analytics/performance-metrics',{'portfolio_id':p.id,'display_currency':'INR','range':'ALL'})
    assert r.status_code==200,r.json()
    body=r.json()
    assert body['pending_valuation_status']=='partial'
    assert body['metrics']['return']['xirr'] is None
    assert body['metrics']['return']['twror'] is None

def test_shared_fund_metrics_never_use_pending_receivable_estimates(api_client,legacy_seeded,test_user,asof):
    p=ready(api_client,test_user)
    cached_mf_nav('120503','2026-03-20','20')
    url='/api/v1/analytics/assets/120503/performance-metrics'
    q={'portfolio_id':p.id,'range':'ALL','display_currency':'INR'}
    before=api_client.get(url,q)
    assert before.status_code==200,before.json()
    opened(api_client,p,statement_net_receivable='999')
    after=api_client.get(url,q)
    assert after.status_code==200,after.json()
    assert after.json()['metrics']==before.json()['metrics']
    assert list(HistoricalPrice.objects.filter(asset_symbol='120503').values_list('close_price',flat=True))==[Decimal('10'),Decimal('20')]
