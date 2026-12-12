from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from fx.services import upsert_fx_rate
from market_data.models import AssetType, HistoricalPrice
from portfolios.seed import ensure_default_portfolio


@pytest.mark.django_db
def test_allocation_history_returns_points_and_warnings(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    api_client.post(
        "/api/v1/transactions",
        {
            "asset_symbol": "AAPL",
            "date": "2026-01-01",
            "type": "BUY",
            "quantity": "10",
            "price_per_share": "100",
            "currency": "EUR",
            "fees": "0",
        },
        format="json",
    )
    HistoricalPrice.objects.create(
        asset_symbol="AAPL",
        date=date(2026, 1, 1),
        close_price=Decimal("110"),
        currency="EUR",
        source="test",
        asset_type=AssetType.STOCK,
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("500"),
    )

    response = api_client.get("/api/v1/portfolio/allocation-history?range=1Y&display_currency=EUR")
    assert response.status_code == 200
    payload = response.json()
    assert payload["currency"] == "EUR"
    assert isinstance(payload["points"], list)
    assert payload["warnings"]


@pytest.mark.django_db
def test_allocation_history_short_range_daily(api_client, legacy_seeded):
    response = api_client.get("/api/v1/portfolio/allocation-history?range=7D&display_currency=EUR")
    assert response.status_code == 200
    payload = response.json()
    assert payload["range"] == "7D"
    if payload["points"]:
        assert payload["as_of"] == payload["points"][-1]["date"]
    else:
        assert payload["as_of"] is None


@pytest.mark.django_db
def test_allocation_history_respects_scope_and_currency(api_client, seeded, test_user):
    p1 = ensure_default_portfolio(test_user)
    p2_resp = api_client.post("/api/v1/portfolios", {"name": "Second", "base_currency": "INR"}, format="json")
    p2 = p2_resp.json()["id"]
    api_client.post(
        "/api/v1/transactions",
        {
            "asset_symbol": "AAPL",
            "date": "2026-01-01",
            "type": "BUY",
            "quantity": "1",
            "price_per_share": "100",
            "currency": "EUR",
            "fees": "0",
            "portfolio_id": p1.id,
        },
        format="json",
    )
    HistoricalPrice.objects.create(
        asset_symbol="AAPL",
        date=date(2026, 1, 1),
        close_price=Decimal("100"),
        currency="EUR",
        source="test",
        asset_type=AssetType.STOCK,
    )
    upsert_fx_rate(from_currency="EUR", to_currency="INR", row_date=date(2026, 1, 1), rate=Decimal("90"))
    response = api_client.get(f"/api/v1/portfolio/allocation-history?portfolio_id={p1.id}&display_currency=INR")
    assert response.status_code == 200
    assert response.json()["currency"] == "INR"
    response_all = api_client.get("/api/v1/portfolio/allocation-history?portfolio_scope=all&display_currency=INR")
    assert response_all.status_code == 200


@pytest.mark.django_db
def test_missing_bond_history_uses_labelled_purchase_price_until_cached_market_price(api_client, legacy_seeded, test_user, monkeypatch):
    from market_data.models import Asset
    from transactions.models import Transaction, BrokerTradeImportProposal, BrokerImportComponent
    from portfolios import dates
    monkeypatch.setattr(dates, 'current_date', lambda: date(2026, 3, 31))
    p = ensure_default_portfolio(test_user)
    symbol = 'DE000TESTB01'
    Asset.objects.create(symbol=symbol, asset_type='BOND', display_name='Synthetic fixed coupon bond', currency='EUR', primary_asset_class='DEBT')
    CashLedgerEntry.objects.create(portfolio=p, date=date(2023,4,1), currency='EUR', entry_type='CASH_DEPOSIT', amount=1000)
    proposal = BrokerTradeImportProposal.objects.create(user=test_user, portfolio=p, file_sha256='a'*64, history_digest='b'*64, plan_digest='c'*64, source_text='synthetic', status='APPLIED')
    for i, (kind, day) in enumerate([('BUY', date(2023,4,21)), ('SELL', date(2026,3,19))], 1):
        txn = Transaction.objects.create(portfolio=p, asset_symbol=symbol, date=day, type=kind, quantity=3, price_per_share=100, currency='EUR')
        BrokerImportComponent.objects.create(portfolio=p, proposal=proposal, provider_reference=f'synthetic-{i}', component_role='SECURITY_MOVEMENT', content_digest='d'*64, source_row=i, source_line='synthetic', normalized_json={'asset_symbol':symbol, 'asset_type':'BOND'}, transaction=txn)
    params = {'portfolio_id':p.id, 'range':'ALL', 'display_currency':'EUR'}
    response = api_client.get('/api/v1/portfolio/allocation-history', params)
    assert response.status_code == 200
    payload = response.json()
    assert all(point['status'] == 'ok' for point in payload['points'])
    estimated = [point for point in payload['points'] if point.get('estimated')]
    assert len(estimated) == 35
    assert all(point['debt']['value'] == 300 for point in estimated)
    assert all(point['debt']['estimated'] and 'purchase price' in point['qualifier'].lower() for point in estimated)
    assert payload['points'][-1]['debt']['value'] == 0
    assert not payload['points'][-1].get('estimated')
    assert any('purchase price' in warning.lower() and symbol in warning for warning in payload['warnings'])
    assert HistoricalPrice.objects.filter(asset_symbol=symbol).count() == 0
    summary = api_client.get('/api/v1/portfolio/summary', {'portfolio_id':p.id, 'display_currency':'EUR'}).json()
    summary_point = next(point for point in summary['timeseries'] if point['date']=='2024-12-31')
    assert summary_point['estimated'] and summary_point['valuation_basis']=='bond_purchase_price'
    metrics_response = api_client.get('/api/v1/analytics/performance-metrics', params)
    assert metrics_response.status_code == 200
    metrics = metrics_response.json()
    inspected = next(point for point in metrics['performance_panels']['points'] if point['date']=='2024-12-31')
    assert inspected['estimated'] and 'purchase price' in inspected['qualifier'].lower()
    assert any('purchase prices' in warning for warning in metrics['warnings'])
    # Cached closes only change observations on or after their actual date.
    HistoricalPrice.objects.create(asset_symbol=symbol, asset_type='BOND', date=date(2025,1,1), close_price=110, currency='EUR', source='synthetic')
    repaired = api_client.get('/api/v1/portfolio/allocation-history', params).json()
    january = next(point for point in repaired['points'] if point['date']=='2025-01-31')
    december = next(point for point in repaired['points'] if point['date']=='2024-12-31')
    assert january['debt']['value'] == 330 and not january.get('estimated')
    assert december['debt']['value'] == 300 and december['estimated']
    assert not any('Missing historical prices' in warning for warning in repaired['warnings'])
