"""Executed units and actual receipts are independent, retry-safe events (#111)."""
from decimal import Decimal
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from cash.models import CashLedgerEntry, CashEntryType
from portfolios.seed import ensure_default_portfolio
from tests.conftest import cached_mf_nav
from tests.test_mutual_fund_unit_guard_api import _post, _enable_cash
from transactions.models import PendingMutualFundRedemption, Transaction
URL = '/api/v1/transactions/pending-redemptions'
pytestmark = pytest.mark.django_db

def ready(client, user):
    p = _enable_cash(ensure_default_portfolio(user))
    r = _post(client, portfolio_id=p.id)
    assert r.status_code == 201, r.json()
    return p

def payload(p, **changes):
    d = dict(portfolio_id=p.id, scheme_code='120503', scheme_name='Test Direct Growth Fund',
             folio_number='FOLIO-12345', execution_date='2026-03-15', units='4',
             settlement='AWAITING', statement_net_receivable='44', client_request_id='redeem-1')
    d.update(changes)
    return d

def opened(client, p, **changes):
    r = client.post(URL, payload(p, **changes), format='json')
    assert r.status_code == 201, r.json()
    return r.json()

def action(client, row, name, data):
    return client.post(f"{URL}/{row['id']}/{name}", data, format='json')

def test_awaited_units_leave_holdings_once_without_cash(api_client, legacy_seeded, test_user):
    p = ready(api_client, test_user)
    count = CashLedgerEntry.objects.count()
    row = opened(api_client, p)
    assert Decimal(row['obligated_cost']) == Decimal('40')
    assert row['counts_as_cash'] is False and row['transaction_id'] is None
    assert CashLedgerEntry.objects.count() == count
    again = api_client.post(URL, payload(p), format='json')
    assert again.status_code == 200 and again.json()['replayed']
    assert PendingMutualFundRedemption.objects.count() == 1
    bad = _post(api_client, portfolio_id=p.id, type='SELL', investment_date='2026-03-16',
                nav_date='2026-03-16', units_allotted='7', paid_value='70', market_value='70')
    assert bad.status_code == 400 and bad.json()['available'] == '6.00000000'

def test_receipt_then_nav_neither_posts_cash_nor_consumes_units_twice(api_client, legacy_seeded, test_user):
    p = ready(api_client, test_user)
    row = opened(api_client, p)
    body = dict(receipt_amount='44', receipt_date='2026-03-18')
    preview = action(api_client,row,'receipt-preview',body)
    assert preview.status_code == 200
    body.update(revision=preview.json()['revision'], client_request_id='receipt-1')
    received = action(api_client,row,'receipt',body)
    assert received.status_code == 201, received.json()
    cashid = received.json()['cash_entry_id']
    assert action(api_client,row,'receipt',body).status_code == 200
    assert CashLedgerEntry.objects.get(pk=cashid).date.isoformat() == '2026-03-18'
    cached_mf_nav('120503','2026-03-15','11')
    preview = action(api_client,row,'verification-preview',{})
    assert preview.status_code == 200 and preview.json()['sale_ready']
    verify = dict(revision=preview.json()['revision'],client_request_id='verify-1')
    done = action(api_client,row,'verify',verify)
    assert done.status_code == 201, done.json()
    assert done.json()['cash_entry_id'] == cashid
    assert action(api_client,row,'verify',verify).status_code == 200
    assert Transaction.objects.filter(type='SELL').count() == 1
    entry = CashLedgerEntry.objects.get(pk=cashid)
    assert entry.amount == Decimal('44') and entry.entry_type == CashEntryType.SELL_SETTLEMENT
    assert entry.date.isoformat() == '2026-03-18'
    remaining = _post(api_client,portfolio_id=p.id,type='SELL',investment_date='2026-03-19',
                      nav_date='2026-03-19',units_allotted='6',paid_value='60',market_value='60')
    assert remaining.status_code == 201, remaining.json()
    assert api_client.delete(f"/api/v1/transactions/{done.json()['transaction_id']}").status_code == 400

def test_nav_before_receipt_and_stale_preview(api_client, legacy_seeded, test_user):
    p = ready(api_client,test_user)
    row = opened(api_client,p)
    cached_mf_nav('120503','2026-03-15','11')
    prev = action(api_client,row,'verification-preview',{}).json()
    assert prev['nav_ready'] and not prev['sale_ready']
    done = action(api_client,row,'verify',dict(revision=prev['revision'],client_request_id='verify'))
    assert done.status_code == 201 and done.json()['transaction_id'] is None
    old = action(api_client,row,'receipt',dict(revision=1,receipt_amount='44',receipt_date='2026-03-18'))
    assert old.status_code == 409
    prev = action(api_client,row,'receipt-preview',dict(receipt_amount='44',receipt_date='2026-03-18')).json()
    done = action(api_client,row,'receipt',dict(revision=prev['revision'],receipt_amount='44',receipt_date='2026-03-18',client_request_id='receipt'))
    assert done.status_code == 201 and done.json()['transaction_id']

@pytest.mark.parametrize('changes', [dict(units='NaN'),dict(units='Infinity'),dict(execution_date='bad'),dict(receipt_amount='1',settlement='RECEIVED',receipt_date='bad'),dict(units='0'),dict(units='11'),dict(execution_date='2099-01-01')])
def test_invalid_record_is_400_and_atomic(api_client,legacy_seeded,test_user,changes):
    p=ready(api_client,test_user)
    r=api_client.post(URL,payload(p,**changes),format='json')
    assert r.status_code == 400, r.json()
    assert not PendingMutualFundRedemption.objects.exists()

def test_owner_scope_and_request_identity(api_client,legacy_seeded,test_user):
    p=ready(api_client,test_user)
    row=opened(api_client,p)
    other=get_user_model().objects.create_user(username='other-redeem')
    c=APIClient();c.force_authenticate(user=other)
    assert action(c,row,'verification-preview',{}).status_code == 404
    conflict=api_client.post(URL,payload(p,units='3'),format='json')
    assert conflict.status_code == 409
    review=api_client.get('/api/v1/transactions/review',{'portfolio_id':p.id}).json()
    item=next(i for i in review['transactions'] if i['pending_redemption_id']==row['id'])
    assert len(item['reasons']) == 2

def test_audited_correction_cannot_reverse_cash_and_rechecks_later_sales(api_client, legacy_seeded, test_user):
    p=ready(api_client,test_user)
    row=opened(api_client,p)
    cash=list(CashLedgerEntry.objects.values_list('id','amount'))
    assert action(api_client,row,'correct',dict(revision=1,units='3')).status_code==400
    good=action(api_client,row,'correct',dict(revision=1,units='3',reason='Corrected statement units'))
    assert good.status_code==200,good.json()
    assert good.json()['audit_history'][-1]['detail']['before']['units'].startswith('4')
    assert action(api_client,row,'correct',dict(revision=1,units='2',reason='stale')).status_code==409
    assert action(api_client,row,'correct',dict(revision=2,units='11',reason='oversell')).status_code==400
    assert action(api_client,row,'correct',dict(revision=2,receipt_amount='1',reason='not allowed')).status_code==400
    assert list(CashLedgerEntry.objects.values_list('id','amount'))==cash


def test_received_at_create_posts_once_without_nav(api_client,legacy_seeded,test_user):
    p=ready(api_client,test_user)
    row=opened(api_client,p,settlement='RECEIVED',statement_net_receivable=None,receipt_amount='44',receipt_date='2026-03-18')
    assert row['counts_as_cash'] and row['verified_nav'] is None
    assert CashLedgerEntry.objects.get(pk=row['cash_entry_id']).amount==Decimal('44')
    retry=api_client.post(URL,payload(p,settlement='RECEIVED',statement_net_receivable=None,receipt_amount='44',receipt_date='2026-03-18'),format='json')
    assert retry.status_code==200
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_REDEMPTION).count()==1


def test_backdated_purchase_change_cannot_refund_executed_units(api_client,legacy_seeded,test_user):
    p=ready(api_client,test_user)
    opened(api_client,p,units='10')
    buy=Transaction.objects.get(type='BUY')
    assert api_client.delete(f'/api/v1/transactions/{buy.id}').status_code==400


def test_same_day_later_purchase_cannot_fund_earlier_pending_sale(api_client,legacy_seeded,test_user):
    p=ready(api_client,test_user)
    opened(api_client,p,units='10',execution_date='2026-03-01')
    assert _post(api_client,portfolio_id=p.id,units_allotted='10').status_code==201
    # Editing the original buy down would leave the earlier executed redemption short,
    # even though another buy was recorded later on that same date.
    first=Transaction.objects.filter(type='BUY').order_by('id').first()
    from tests.test_mutual_fund_unit_guard_api import _put
    bad=_put(api_client,first.id,portfolio_id=p.id,units_allotted='9',paid_value='90',market_value='90')
    assert bad.status_code==400,bad.json()

def test_receipt_identity_cannot_be_reused_on_another_redemption(api_client,legacy_seeded,test_user):
    p=ready(api_client,test_user)
    first=opened(api_client,p,units='1')
    second=opened(api_client,p,units='1',client_request_id='other')
    body=dict(receipt_amount='11',receipt_date='2026-03-18',revision=1,client_request_id='shared-receipt')
    assert action(api_client,first,'receipt',body).status_code==201
    assert action(api_client,second,'receipt',body).status_code==409
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_REDEMPTION).count()==1
