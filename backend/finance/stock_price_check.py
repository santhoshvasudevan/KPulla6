"""Per-share plausibility only; no quantity, display FX or provider access."""
from decimal import Decimal


def check_stock_price(*, price, listing, currency, trading_date, session, provider_symbol, reference):
    result={'status':'unavailable','reason':'missing_reference','recorded_price':str(price),'reference':reference}
    if reference is None:return result
    comparisons=[('listing', listing),('currency',currency),('date',str(trading_date)),('session',session),('provider_symbol',provider_symbol)]
    for key,expected in comparisons:
        if not expected or expected=='UNKNOWN' or str(reference.get(key) or '').upper()!=str(expected).upper():
            return {**result,'reason':f'incompatible_{key}'}
    if reference.get('adjustment_basis')!='TRADE_DATE_UNADJUSTED':
        return {**result,'reason':'incompatible_adjustment_basis'}
    try:
        opened,high,low,close=[Decimal(str(reference[k])) for k in ['open','high','low','close']]
        observed=Decimal(str(price))
        if not all(v.is_finite() for v in [opened,high,low,close,observed]) or low<=0 or high<low or not low<=opened<=high or not low<=close<=high:
            raise ValueError('Invalid OHLC observation')
    except (ValueError,TypeError,KeyError,ArithmeticError):
        return {**result,'reason':'invalid_reference'}
    within=low<=observed<=high
    return {**result,'status':'within_range' if within else 'price_mismatch',
            'reason':'inclusive_low_high' if within else 'outside_low_high'}
