"""#113 explicit catalog selection, private manual identities and scoped ranking."""
import pytest
from django.contrib.auth import get_user_model
from market_data.models import Asset, AssetType
from portfolios.seed import ensure_default_portfolio
from transactions.models import Transaction, StockTransactionIdentity
pytestmark=pytest.mark.django_db

@pytest.fixture
def catalog():
    unity=Asset.objects.create(asset_type=AssetType.STOCK,symbol='U',display_name='Unity Software',currency='USD',listing='NYSE:U',aliases=['Unity'])
    Asset.objects.create(asset_type=AssetType.STOCK,symbol='ULVR.L',display_name='Unilever',currency='GBP',listing='LSE:ULVR')
    Asset.objects.create(asset_type=AssetType.STOCK,symbol='UNP',display_name='Union Pacific',currency='USD',listing='NYSE:UNP')
    Asset.objects.create(asset_type=AssetType.STOCK,symbol='GONE',display_name='Unity inactive',currency='USD',is_active=False)
    return unity

def trade(p,**extra):
    return dict(portfolio_id=p.id,asset_symbol='U',type='BUY',date='2026-03-01',quantity='1',price_per_share='10',fees='0',currency='USD',**extra)

def test_uni_and_short_tickers_require_stored_identity(api_client,catalog):
    r=api_client.get('/api/v1/stocks/search',{'q':'Uni'})
    assert r.status_code==200
    rows=r.json()['results']
    assert rows[0]['symbol']=='U' and {r['symbol'] for r in rows}=={'U','ULVR.L','UNP'}
    assert rows[0]['listing']=='NYSE:U' and rows[0]['currency']=='USD'
    assert api_client.get('/api/v1/stocks/search',{'q':'U'}).json()['results'][0]['asset_id']==catalog.id
    assert api_client.get('/api/v1/stocks/search',{'q':'Un'}).json()['results']==[]
    assert api_client.get('/api/v1/stocks/search',{'q':'x'*129}).status_code==400


def test_selection_symbol_binding_and_manual_private_review(api_client,legacy_seeded,test_user,catalog):
    p=ensure_default_portfolio(test_user)
    body=trade(p,stock_asset_id=catalog.id)
    r=api_client.post('/api/v1/transactions',body,format='json')
    assert r.status_code==201,r.json()
    assert r.json()['stock_identity']['company_name']=='Unity Software'
    body['asset_symbol']='UNP'
    assert api_client.post('/api/v1/transactions',body,format='json').status_code==400
    body=trade(p,stock_manual_identity={'company_name':'Private statement issuer','currency':'USD','listing':'Statement venue','reason':'Not in the local directory'})
    body['asset_symbol']='PRIVATE'
    manual=api_client.post('/api/v1/transactions',body,format='json')
    assert manual.status_code==201,manual.json()
    assert not Asset.objects.filter(symbol='PRIVATE').exists()
    review=api_client.get('/api/v1/transactions/review',{'portfolio_id':p.id}).json()
    assert any(v['transaction_id']==manual.json()['id'] for v in review['transactions'])
    user=get_user_model().objects.create_user(username='other-stock')
    from rest_framework.test import APIClient
    other=APIClient();other.force_authenticate(user=user)
    assert other.get('/api/v1/transactions/review',{'portfolio_scope':'all'}).json()['count']==0

def test_owned_history_breaks_comparable_matches_without_other_user_leak(api_client,legacy_seeded,test_user,catalog):
    p=ensure_default_portfolio(test_user)
    Transaction.objects.create(portfolio=p,asset_symbol='UNP',type='BUY',date='2026-03-01',quantity=1,price_per_share=10,currency='USD')
    assert api_client.get('/api/v1/stocks/search',{'q':'Uni'}).json()['results'][0]['symbol']=='UNP'
    user=get_user_model().objects.create_user(username='stock-history-other')
    other=ensure_default_portfolio(user)
    Transaction.objects.create(portfolio=other,asset_symbol='U',type='BUY',date='2026-03-01',quantity=99,price_per_share=10,currency='USD')
    assert api_client.get('/api/v1/stocks/search',{'q':'Uni'}).json()['results'][0]['symbol']=='UNP'
