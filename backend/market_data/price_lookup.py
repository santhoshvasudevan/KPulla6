from __future__ import annotations

from django.db.models import Q

from market_data.models import AssetType, HistoricalPrice


def normalize_asset_symbol(symbol: str) -> str:
    return (symbol or "").strip().upper()


def latest_historical_price(
    asset_symbol: str,
    *,
    asset_type: str | None = None,
) -> HistoricalPrice | None:
    """Latest cached close for symbol. Bonds use only bond prices.

    The default remains a stock or legacy null asset type. A bond never falls
    back to a stock close or to a transaction price.
    """
    sym = normalize_asset_symbol(asset_symbol)
    if not sym:
        return None
    if asset_type == AssetType.BOND:
        type_filter = Q(asset_type=AssetType.BOND)
    else:
        type_filter = Q(asset_type=AssetType.STOCK) | Q(asset_type__isnull=True)
    return (
        HistoricalPrice.objects.filter(Q(asset_symbol__iexact=sym), type_filter)
        .order_by("-date", "-id")
        .first()
    )
