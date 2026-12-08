"""Read compatible cached OHLC and persist the write-time review snapshot."""
import hashlib,json
from decimal import Decimal
from finance.stock_price_check import check_stock_price
from market_data.models import StockPriceReference


def reference_payload(row):
    return dict(id=row.id,listing=row.listing,currency=row.quote_currency,date=row.trading_date.isoformat(),
                provider_symbol=row.provider_symbol,session=row.session,adjustment_basis=row.adjustment_basis,
                open=str(row.open_price),high=str(row.high_price),low=str(row.low_price),close=str(row.close_price),
                source=row.source,fetched_at=row.fetched_at.isoformat())


def cached_check(*,asset,price,currency,day,session,listing=None,provider_symbol=None):
    if asset is None:
        return dict(status='unavailable',reason='manual_identity',recorded_price=str(price),reference=None)
    args=dict(price=price,currency=currency,trading_date=day,session=session,
              listing=asset.listing if listing is None else listing,
              provider_symbol=(asset.provider_symbol or asset.symbol) if provider_symbol is None else provider_symbol)
    rows=StockPriceReference.objects.filter(asset=asset,trading_date=day).order_by('-fetched_at','-id')
    first=None
    for row in rows:
        result=check_stock_price(**args,reference=reference_payload(row))
        if result['status']!='unavailable':return result
        if first is None:first=result
    return first or check_stock_price(**args,reference=None)


def snapshot_revision(identity):
    t=identity.transaction
    data=dict(id=t.id,symbol=t.asset_symbol,date=t.date.isoformat(),price=str(t.price_per_share),
              currency=t.currency,identity_id=identity.id,session=identity.execution_session,
              version=identity.price_check_revision,check=identity.price_check)
    return hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()


def recheck_identity(txn,session=None):
    identity=getattr(txn,'stock_identity',None)
    if identity is None or txn.type not in {'BUY','SELL'}:return
    if session is not None:identity.execution_session=session
    checked=cached_check(asset=identity.asset,price=txn.price_per_share,currency=txn.currency,
                         day=txn.date,session=identity.execution_session,listing=identity.listing,
                         provider_symbol=identity.provider_symbol or (identity.asset.provider_symbol or identity.symbol if identity.asset_id else identity.symbol))
    checked['execution']={'symbol':txn.asset_symbol,'date':txn.date.isoformat(),'currency':txn.currency,
                          'price':str(txn.price_per_share),'session':identity.execution_session}
    accepted = identity.price_check
    if accepted.get('status') == 'reviewed_exception' and accepted.get('comparison') == checked:
        return
    if checked!=identity.price_check:
        identity.price_check_revision+=1
        identity.price_check=checked
    identity.save(update_fields=['execution_session','price_check','price_check_revision'])


def public_check(identity):
    if not identity.price_check:return None
    return {**identity.price_check,'revision':snapshot_revision(identity)}


def review_reasons(identity):
    reasons=[]
    if identity.review_required:reasons.append(dict(code='stock_identity_manual',label='Statement stock identity requires review',required=True))
    status=identity.price_check.get('status')
    if status in {'unavailable','price_mismatch'}:
        label='Price mismatch: outside compatible Low–High' if status=='price_mismatch' else 'Stock price verification unavailable'
        reasons.append(dict(code=f'stock_price_{status}',label=label,required=True,detail=identity.price_check.get('reason')))
    return tuple(reasons)
