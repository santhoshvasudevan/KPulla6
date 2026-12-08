"""Claim/finalize explicit reference fetching without holding locks over network IO."""
import uuid
from datetime import timedelta
from django.db import transaction
from django.utils import timezone
from market_data.models import StockPriceReference, StockReferenceFetchState
from market_data.providers.stock_reference import fetch_reference


def fetch_missing_reference(asset, day):
    now = timezone.now()
    if StockPriceReference.objects.filter(asset=asset, trading_date=day, listing=asset.listing,
        quote_currency=asset.currency, provider_symbol=asset.provider_symbol or asset.symbol,
        session='REGULAR', adjustment_basis='TRADE_DATE_UNADJUSTED').exists():
        return {'outcome': 'cache_hit', 'retry_after_seconds': 0}
    with transaction.atomic():
        StockReferenceFetchState.objects.get_or_create(asset=asset, trading_date=day)
        state = StockReferenceFetchState.objects.select_for_update().get(asset=asset, trading_date=day)
        if state.lease_until and state.lease_until > now:
            return {'outcome': 'in_flight', 'retry_after_seconds': 30}
        if state.cooldown_until and state.cooldown_until > now:
            return {'outcome': 'cooldown', 'retry_after_seconds': max(1, int((state.cooldown_until-now).total_seconds()))}
        token = uuid.uuid4()
        state.token, state.lease_until = token, now + timedelta(seconds=30)
        state.save()
    try:
        observation = fetch_reference(asset, day)
        outcome = 'fetched' if observation else 'date_unavailable'
    except Exception:
        observation, outcome = None, 'provider_failure'
    with transaction.atomic():
        state = StockReferenceFetchState.objects.select_for_update().get(pk=state.pk)
        if state.token != token:
            return {'outcome': 'superseded', 'retry_after_seconds': 1}
        if observation:
            # Validate provider identity and numeric OHLC before persisting evidence.
            from decimal import Decimal
            try:
                values = [Decimal(str(observation[k])) for k in ['open_price','high_price','low_price','close_price']]
                opened, high, low, close = values
                valid = (observation['trading_date'] == day and observation['listing'] == asset.listing
                    and observation['provider_symbol'] == (asset.provider_symbol or asset.symbol)
                    and observation['quote_currency'] == asset.currency
                    and all(v.is_finite() for v in values) and low > 0
                    and low <= opened <= high and low <= close <= high)
            except (KeyError, ValueError, ArithmeticError, TypeError):
                valid = False
            if valid:
                StockPriceReference.objects.create(asset=asset, **observation)
            else:
                outcome = 'provider_failure'
        state.lease_until = None
        state.cooldown_until = timezone.now() + timedelta(seconds=60)
        state.outcome = outcome
        state.save()
    return {'outcome': outcome, 'retry_after_seconds': 60}
