"""#115 explicit fetch claim proof on disposable PostgreSQL only."""
from threading import Event, Thread
from datetime import date
import pytest
from django.db import connection, close_old_connections, connections
from market_data.models import Asset, AssetType
from market_data.services.stock_reference_fetch import fetch_missing_reference
pytestmark=pytest.mark.django_db(transaction=True)


def test_fetch_claim_prevents_duplicate_provider_request(monkeypatch):
    if connection.vendor!='postgresql': pytest.skip('Disposable PostgreSQL required')
    d=connection.settings_dict
    assert d['NAME']=='test_kpulla6_111' and d['USER']=='kpulla111' and str(d['PORT'])=='15511'
    assert d['HOST']=='127.0.0.1'
    asset=Asset.objects.create(asset_type=AssetType.STOCK,symbol='LOCK',currency='USD',listing='NYSE:LOCK')
    entered=Event();release=Event();results=[];errors=[]
    def provider(*args):
        entered.set();assert release.wait(5)
        return None
    monkeypatch.setattr('market_data.services.stock_reference_fetch.fetch_reference',provider)
    def worker():
        close_old_connections()
        try: results.append(fetch_missing_reference(asset,date(2026,3,1)))
        except Exception as exc: errors.append(exc)
        finally: connections['default'].close()
    thread=Thread(target=worker,daemon=True);thread.start()
    try:
        assert entered.wait(5)
        second=fetch_missing_reference(asset,date(2026,3,1))
        assert second['outcome']=='in_flight'
    finally:
        release.set();thread.join(10)
    assert not thread.is_alive() and not errors
    assert results==[{'outcome':'date_unavailable','retry_after_seconds':60}]
