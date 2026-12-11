"""#111 locking proof; deliberately pinned to disposable PostgreSQL only."""
from threading import Barrier, Thread
import pytest
from django.db import connection, close_old_connections, connections
from tests.test_mutual_fund_unit_guard_concurrency_pg import _ready
from transactions.pending_mf_redemption import record_pending_mf_redemption, confirm_redemption_receipt, PendingRedemptionError
from transactions.mf_unit_guard import InsufficientUnitsError
from transactions.models import PendingMutualFundRedemption
from cash.models import CashLedgerEntry, CashEntryType
pytestmark=pytest.mark.django_db(transaction=True)

@pytest.fixture(autouse=True)
def isolated():
    if connection.vendor!='postgresql': pytest.skip('Disposable PostgreSQL required')
    d=connection.settings_dict
    assert d['NAME']=='test_kpulla6_111' and d['USER']=='kpulla111' and str(d['PORT'])=='15511'
    assert d['HOST']=='127.0.0.1'

def data(p,**extra):
    return dict(portfolio_id=p.id,scheme_code='120503',scheme_name='Synthetic Fund',folio_number='FOLIO-LOCK',execution_date='2026-03-15',units='10',settlement='AWAITING',**extra)

def race(fn):
    barrier=Barrier(2);out=[]
    def run(i):
        close_old_connections()
        try:
            barrier.wait(5);out.append(('ok',fn(i)))
        except Exception as exc: out.append(('error',exc))
        finally: connections['default'].close()
    ts=[Thread(target=run,args=(i,),daemon=True) for i in range(2)]
    for t in ts:t.start()
    for t in ts:t.join(20);assert not t.is_alive(), 'Possible lifecycle lock deadlock'
    return out

def test_competing_redemptions_consume_units_once():
    u,p,_=_ready()
    out=race(lambda i:record_pending_mf_redemption(u,data(p,client_request_id=f'executed-{i}')))
    assert sum(kind=='ok' for kind,_ in out)==1,out
    assert any(isinstance(v,InsufficientUnitsError) for _,v in out),out
    assert PendingMutualFundRedemption.objects.count()==1

def test_competing_receipts_post_cash_once():
    u,p,_=_ready()
    row,_=record_pending_mf_redemption(u,data(p))
    out=race(lambda i:confirm_redemption_receipt(u,row.id,dict(receipt_amount='100',receipt_date='2026-03-18',revision=1,client_request_id=f'receipt-{i}')))
    assert sum(kind=='ok' for kind,_ in out)==1,out
    assert any(isinstance(v,PendingRedemptionError) and v.status_code==409 for _,v in out),out
    assert CashLedgerEntry.objects.filter(entry_type=CashEntryType.PENDING_MF_REDEMPTION).count()==1
