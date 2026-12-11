"""#114 price plausibility never changes execution price or financial validity."""
from datetime import date
from decimal import Decimal
import pytest
from market_data.models import StockPriceReference, HistoricalPrice, AssetType
from portfolios.seed import ensure_default_portfolio
from tests.test_stock_name_search_api import catalog, trade
pytestmark=pytest.mark.django_db

@pytest.fixture
def reference(catalog):
    return StockPriceReference.objects.create(asset=catalog,trading_date=date(2026,3,1),listing='NYSE:U',quote_currency='USD',provider_symbol='U',session='REGULAR',adjustment_basis='TRADE_DATE_UNADJUSTED',open_price=9,high_price=12,low_price=8,close_price=11,source='synthetic range')

def post(client,p,asset,**changes):
    body=trade(p,stock_asset_id=asset.id,stock_session='REGULAR');body.update(changes)
    return client.post('/api/v1/transactions',body,format='json')

@pytest.mark.parametrize('price',['8','12','9.5'])
def test_inclusive_low_high_ignores_quantity_and_open_close(api_client,legacy_seeded,test_user,catalog,reference,price):
    p=ensure_default_portfolio(test_user)
    r=post(api_client,p,catalog,price_per_share=price,quantity='99')
    assert r.status_code==201,r.json()
    assert r.json()['stock_price_check']['status']=='within_range'
    assert r.json()['stock_price_check']['reference']['open'].startswith('9')
    assert r.json()['stock_price_check']['reference']['source']=='synthetic range'
    assert api_client.get('/api/v1/transactions/review',{'portfolio_id':p.id}).json()['count']==0


def test_outlier_saves_price_and_review_details_without_rewriting_close(api_client,legacy_seeded,test_user,catalog,reference):
    p=ensure_default_portfolio(test_user)
    HistoricalPrice.objects.create(asset_type=AssetType.STOCK,asset_symbol='U',date=date(2026,3,1),close_price=9,currency='USD',source='adjusted valuation')
    r=post(api_client,p,catalog,price_per_share='15')
    assert r.status_code==201,r.json()
    assert r.json()['stock_price_check']['status']=='price_mismatch'
    assert Decimal(r.json()['price_per_share'])==15
    assert HistoricalPrice.objects.get(asset_symbol='U').close_price==9
    review=api_client.get('/api/v1/transactions/review',{'portfolio_id':p.id}).json()
    assert review['count']==1 and review['transactions'][0]['reasons'][0]['code']=='stock_price_price_mismatch'
    summary=api_client.get('/api/v1/portfolio/summary',{'portfolio_id':p.id,'display_currency':'USD','include_timeseries':'false'}).json()
    assert summary['current_value']==9 and summary['unrealized_pl']==-6

@pytest.mark.parametrize('changes,reason',[
    ({'currency':'EUR'},'incompatible_currency'),
    ({'stock_session':'EXTENDED'},'incompatible_session'),
    ({'date':'2026-03-02'},'missing_reference'),
])
def test_incompatible_reference_never_claims_pass_or_mismatch(api_client,legacy_seeded,test_user,catalog,reference,changes,reason):
    p=ensure_default_portfolio(test_user)
    r=post(api_client,p,catalog,**changes)
    assert r.status_code==201,r.json()
    check=r.json()['stock_price_check']
    assert check['status']=='unavailable' and check['reason']==reason


def test_adjusted_or_wrong_listing_observations_are_unavailable(api_client,legacy_seeded,test_user,catalog,reference):
    p=ensure_default_portfolio(test_user)
    reference.adjustment_basis='SPLIT_ADJUSTED';reference.save()
    r=post(api_client,p,catalog)
    assert r.json()['stock_price_check']['reason']=='incompatible_adjustment_basis'
    reference.adjustment_basis='TRADE_DATE_UNADJUSTED';reference.listing='OTHER:U';reference.save()
    r=post(api_client,p,catalog)
    assert r.json()['stock_price_check']['reason']=='incompatible_listing'


def test_preview_is_read_only_and_edit_refreshes_persisted_review(api_client,legacy_seeded,test_user,catalog,reference):
    p=ensure_default_portfolio(test_user)
    r=post(api_client,p,catalog,price_per_share='15');tx=r.json()
    assert tx['stock_price_check']['status']=='price_mismatch'
    body=trade(p,stock_asset_id=catalog.id,stock_session='REGULAR');body['price_per_share']='10'
    preview=api_client.post('/api/v1/transactions/stock-price/preview',body,format='json')
    assert preview.status_code==200 and preview.json()['status']=='within_range'
    assert api_client.get('/api/v1/transactions/review',{'portfolio_id':p.id}).json()['count']==1
    saved=api_client.put(f"/api/v1/transactions/{tx['id']}",body,format='json')
    assert saved.status_code==200 and saved.json()['stock_price_check']['status']=='within_range'
    assert api_client.get('/api/v1/transactions/review',{'portfolio_id':p.id}).json()['count']==0

def test_price_warning_does_not_bypass_cash_or_ownership(api_client,legacy_seeded,test_user,catalog,reference):
    p=ensure_default_portfolio(test_user);p.cash_aware_enabled=True;p.save(update_fields=['cash_aware_enabled'])
    r=post(api_client,p,catalog,price_per_share='15')
    assert r.status_code==400 and 'cash' in str(r.json()).lower()
    from transactions.models import Transaction,StockTransactionIdentity
    assert not Transaction.objects.exists() and not StockTransactionIdentity.objects.exists()
    from django.contrib.auth import get_user_model
    other=get_user_model().objects.create_user(username='other-ohlc')
    otherp=ensure_default_portfolio(other)
    assert post(api_client,otherp,catalog).status_code==404
