"""Explicit reviewed exceptions retain statement price and comparison evidence."""
import pytest
from tests.test_stock_price_checks_api import reference, post
from tests.test_stock_name_search_api import catalog
from portfolios.seed import ensure_default_portfolio
pytestmark = pytest.mark.django_db


def test_exception_requires_reason_and_current_revision(api_client, legacy_seeded, test_user, catalog, reference):
    p = ensure_default_portfolio(test_user)
    saved = post(api_client, p, catalog, price_per_share='15').json()
    endpoint = f"/api/v1/transactions/{saved['id']}/stock-price/exception"
    revision = saved['stock_price_check']['revision']
    assert api_client.post(endpoint, {'revision': revision, 'reason': ''}, format='json').status_code == 400
    assert api_client.post(endpoint, {'revision': 'stale', 'reason': 'Statement execution confirmed'}, format='json').status_code == 409
    result = api_client.post(endpoint, {'revision': revision, 'reason': 'Statement execution confirmed'}, format='json')
    assert result.status_code == 200, result.json()
    assert result.json()['status'] == 'reviewed_exception'
    assert result.json()['comparison']['status'] == 'price_mismatch'
    assert result.json()['recorded_price'] == saved['stock_price_check']['recorded_price']
    assert api_client.get('/api/v1/transactions/review', {'portfolio_id': p.id}).json()['count'] == 0


def test_exception_does_not_clear_other_identity_reasons(api_client, legacy_seeded, test_user, catalog):
    p = ensure_default_portfolio(test_user)
    from tests.test_stock_name_search_api import trade
    saved = api_client.post('/api/v1/transactions', trade(p, stock_manual_identity={
        'company_name': 'Statement issuer', 'currency': 'USD', 'listing': 'Statement listing', 'reason': 'Missing catalog entry',
    }), format='json').json()
    endpoint = f"/api/v1/transactions/{saved['id']}/stock-price/exception"
    result = api_client.post(endpoint, {'revision': saved['stock_price_check']['revision'], 'reason': 'Checked statement'}, format='json')
    assert result.status_code == 200
    review = api_client.get('/api/v1/transactions/review', {'portfolio_id': p.id}).json()
    assert review['count'] == 1
    assert [r['code'] for r in review['transactions'][0]['reasons']] == ['stock_identity_manual']


def test_other_user_cannot_accept_exception(api_client, legacy_seeded, test_user, catalog, reference):
    p = ensure_default_portfolio(test_user)
    saved = post(api_client, p, catalog, price_per_share='15').json()
    from django.contrib.auth import get_user_model
    from rest_framework.test import APIClient
    other = APIClient()
    other.force_authenticate(user=get_user_model().objects.create_user(username='other-price-review'))
    assert other.post(f"/api/v1/transactions/{saved['id']}/stock-price/exception", {
        'revision': saved['stock_price_check']['revision'], 'reason': 'Not my trade',
    }, format='json').status_code == 404


def test_explicit_fetch_failure_has_cooldown_without_changing_transaction(api_client, legacy_seeded, test_user, catalog, monkeypatch):
    from unittest.mock import Mock
    provider = Mock(side_effect=TimeoutError('synthetic outage'))
    monkeypatch.setattr('market_data.services.stock_reference_fetch.fetch_reference', provider)
    body = {'stock_asset_id': catalog.id, 'date': '2026-03-01'}
    response = api_client.post('/api/v1/transactions/stock-price/fetch', body, format='json')
    assert response.status_code == 200 and response.json()['outcome'] == 'provider_failure'
    assert api_client.post('/api/v1/transactions/stock-price/fetch', body, format='json').json()['outcome'] == 'cooldown'
    assert provider.call_count == 1
    p = ensure_default_portfolio(test_user)
    saved = post(api_client, p, catalog, price_per_share='15')
    assert saved.status_code == 201 and saved.json()['stock_price_check']['status'] == 'unavailable'


def test_fetched_reference_is_date_scoped_and_preview_stays_cache_only(api_client, catalog, monkeypatch):
    from unittest.mock import Mock
    from datetime import date
    provider = Mock(return_value=dict(trading_date=date(2026,3,1),listing='NYSE:U',quote_currency='USD',
        provider_symbol='U',session='REGULAR',adjustment_basis='TRADE_DATE_UNADJUSTED',
        open_price=9,high_price=12,low_price=8,close_price=11,source='synthetic provider'))
    monkeypatch.setattr('market_data.services.stock_reference_fetch.fetch_reference', provider)
    body = dict(stock_asset_id=catalog.id,date='2026-03-01',price_per_share='10',currency='USD',stock_session='REGULAR')
    assert api_client.post('/api/v1/transactions/stock-price/preview',body,format='json').json()['status']=='unavailable'
    provider.assert_not_called()
    assert api_client.post('/api/v1/transactions/stock-price/fetch',body,format='json').json()['outcome']=='fetched'
    provider.assert_called_once_with(catalog,date(2026,3,1))
    assert api_client.post('/api/v1/transactions/stock-price/preview',body,format='json').json()['status']=='within_range'


def test_fetch_rejects_wrong_date_provider_evidence(api_client, catalog, monkeypatch):
    from datetime import date
    monkeypatch.setattr('market_data.services.stock_reference_fetch.fetch_reference', lambda *args: dict(
        trading_date=date(2026,3,2),listing='NYSE:U',quote_currency='USD',provider_symbol='U',
        session='REGULAR',adjustment_basis='TRADE_DATE_UNADJUSTED',open_price=9,high_price=12,
        low_price=8,close_price=11,source='wrong date'))
    body=dict(stock_asset_id=catalog.id,date='2026-03-01',price_per_share='10',currency='USD',stock_session='REGULAR')
    assert api_client.post('/api/v1/transactions/stock-price/fetch',body,format='json').json()['outcome']=='provider_failure'
    assert api_client.post('/api/v1/transactions/stock-price/preview',body,format='json').json()['status']=='unavailable'


def test_accepted_exception_survives_notes_edit_and_allows_delete(api_client, legacy_seeded, test_user, catalog, reference):
    p = ensure_default_portfolio(test_user)
    saved = post(api_client,p,catalog,price_per_share='15').json()
    endpoint=f"/api/v1/transactions/{saved['id']}"
    accepted=api_client.post(endpoint+'/stock-price/exception',{'revision':saved['stock_price_check']['revision'],'reason':'Statement confirmed'},format='json')
    assert accepted.status_code==200
    from tests.test_stock_name_search_api import trade
    body=trade(p,stock_asset_id=catalog.id,stock_session='REGULAR')
    body.update(price_per_share='15',notes='Added a note')
    edited=api_client.put(endpoint,body,format='json')
    assert edited.status_code==200 and edited.json()['stock_price_check']['status']=='reviewed_exception'
    assert api_client.delete(endpoint).status_code==204


def test_superseded_fetch_cannot_publish_obsolete_observation(api_client, catalog, monkeypatch):
    from datetime import date
    import uuid
    from market_data.models import StockReferenceFetchState
    def provider(asset, day):
        StockReferenceFetchState.objects.filter(asset=asset,trading_date=day).update(token=uuid.uuid4())
        return dict(trading_date=day,listing='NYSE:U',quote_currency='USD',provider_symbol='U',
            session='REGULAR',adjustment_basis='TRADE_DATE_UNADJUSTED',open_price=9,high_price=12,
            low_price=8,close_price=11,source='obsolete')
    monkeypatch.setattr('market_data.services.stock_reference_fetch.fetch_reference', provider)
    body=dict(stock_asset_id=catalog.id,date='2026-03-01',price_per_share='10',currency='USD',stock_session='REGULAR')
    assert api_client.post('/api/v1/transactions/stock-price/fetch',body,format='json').json()['outcome']=='superseded'
    assert api_client.post('/api/v1/transactions/stock-price/preview',body,format='json').json()['status']=='unavailable'


def test_price_correction_reopens_exception(api_client, legacy_seeded, test_user, catalog, reference):
    p=ensure_default_portfolio(test_user)
    saved=post(api_client,p,catalog,price_per_share='15').json()
    endpoint=f"/api/v1/transactions/{saved['id']}"
    assert api_client.post(endpoint+'/stock-price/exception',{'revision':saved['stock_price_check']['revision'],'reason':'Confirmed'},format='json').status_code==200
    from tests.test_stock_name_search_api import trade
    body=trade(p,stock_asset_id=catalog.id,stock_session='REGULAR');body['price_per_share']='16'
    corrected=api_client.put(endpoint,body,format='json')
    assert corrected.status_code==200 and corrected.json()['stock_price_check']['status']=='price_mismatch'
