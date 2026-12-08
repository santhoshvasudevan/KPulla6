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
