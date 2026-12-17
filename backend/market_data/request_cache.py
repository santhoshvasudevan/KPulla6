"""Request-scoped reuse for equivalent latest price/NAV observations."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterator, Optional

if TYPE_CHECKING:
    from market_data.models import HistoricalPrice
    from market_data.nav_lookup import NavLookupResult


@dataclass
class _LatestObservationCache:
    """Latest unlimited observations only — not as-of or range history."""

    prices: dict[tuple[str, str], Any] = field(default_factory=dict)
    navs: dict[str, Any] = field(default_factory=dict)


_latest_observation_cache: ContextVar[Optional[_LatestObservationCache]] = ContextVar(
    "latest_observation_cache", default=None
)


@contextmanager
def latest_observation_cache() -> Iterator[_LatestObservationCache]:
    """Reuse identical latest stock/bond/NAV lookups within one request."""
    existing = _latest_observation_cache.get()
    if existing is not None:
        yield existing
        return
    cache = _LatestObservationCache()
    token = _latest_observation_cache.set(cache)
    try:
        yield cache
    finally:
        _latest_observation_cache.reset(token)


def _active_cache() -> Optional[_LatestObservationCache]:
    return _latest_observation_cache.get()


def price_cache_key(symbol: str, *, asset_type: str | None) -> tuple[str, str]:
    from market_data.models import AssetType

    kind = "bond" if asset_type == AssetType.BOND else "stock"
    return (symbol, kind)


def cache_get_price(
    symbol: str, *, asset_type: str | None
) -> tuple[bool, Any]:
    cache = _active_cache()
    if cache is None:
        return False, None
    key = price_cache_key(symbol, asset_type=asset_type)
    if key in cache.prices:
        return True, cache.prices[key]
    return False, None


def cache_set_price(symbol: str, *, asset_type: str | None, row: Any) -> None:
    cache = _active_cache()
    if cache is None:
        return
    cache.prices[price_cache_key(symbol, asset_type=asset_type)] = row


def cache_get_nav(scheme_code: str) -> tuple[bool, Any]:
    cache = _active_cache()
    if cache is None:
        return False, None
    if scheme_code in cache.navs:
        return True, cache.navs[scheme_code]
    return False, None


def cache_set_nav(scheme_code: str, result: Any) -> None:
    cache = _active_cache()
    if cache is None:
        return
    cache.navs[scheme_code] = result
