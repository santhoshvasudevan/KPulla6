"""Explicit date-scoped OHLC adapter; never part of valuation rendering."""
from datetime import timedelta
from decimal import Decimal


def fetch_reference(asset, day):
    import yfinance as yf
    ticker = yf.Ticker(asset.provider_symbol or asset.symbol)
    history = ticker.history(start=day, end=day + timedelta(days=1), auto_adjust=False, timeout=10)
    if history is None or history.empty:
        return None
    # Yahoo historical OHLC can be split-adjusted even with auto_adjust=False.
    # Preserve that provenance rather than claiming statement-price compatibility.
    metadata = ticker.get_history_metadata() or {}
    currency = metadata.get('currency')
    if not currency:
        raise ValueError('Provider did not establish quote currency')
    for index, row in history.iterrows():
        if index.date() == day:
            return dict(listing=asset.listing, quote_currency=currency,
                        provider_symbol=asset.provider_symbol or asset.symbol,
                        trading_date=day, session='REGULAR', adjustment_basis='SPLIT_ADJUSTED',
                        open_price=Decimal(str(row['Open'])), high_price=Decimal(str(row['High'])),
                        low_price=Decimal(str(row['Low'])), close_price=Decimal(str(row['Close'])),
                        source='yfinance daily OHLC')
    return None
