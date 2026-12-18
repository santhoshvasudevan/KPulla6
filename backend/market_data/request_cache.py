"""Request-scoped reuse for equivalent price/NAV observations."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any, Iterator, Optional

if TYPE_CHECKING:
    from market_data.models import HistoricalPrice
    from market_data.nav_lookup import NavLookupResult


@dataclass
class _ObservationCache:
    """Unlimited latest, as-of/bootstrap, and range observations.

    As-of and range keys stay separate from unlimited latest so eligibility
    windows are never conflated.
    """

    prices: dict[tuple[str, str], Any] = field(default_factory=dict)
    navs: dict[str, Any] = field(default_factory=dict)
    prices_asof: dict[tuple[str, str, date], Any] = field(default_factory=dict)
    navs_asof: dict[tuple[str, date], Any] = field(default_factory=dict)
    price_ranges: dict[tuple[frozenset[str], str, date, date], list] = field(
        default_factory=dict
    )
    nav_ranges: dict[tuple[frozenset[str], date, date], list] = field(
        default_factory=dict
    )


_observation_cache: ContextVar[Optional[_ObservationCache]] = ContextVar(
    "latest_observation_cache", default=None
)


@contextmanager
def latest_observation_cache() -> Iterator[_ObservationCache]:
    """Reuse identical price/NAV lookups within one request."""
    existing = _observation_cache.get()
    if existing is not None:
        yield existing
        return
    cache = _ObservationCache()
    token = _observation_cache.set(cache)
    try:
        yield cache
    finally:
        _observation_cache.reset(token)


def _active_cache() -> Optional[_ObservationCache]:
    return _observation_cache.get()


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


def cache_get_price_asof(
    symbol: str, *, asset_type: str | None, as_of: date
) -> tuple[bool, Any]:
    cache = _active_cache()
    if cache is None:
        return False, None
    kind = price_cache_key(symbol, asset_type=asset_type)[1]
    key = (symbol, kind, as_of)
    if key in cache.prices_asof:
        return True, cache.prices_asof[key]
    return False, None


def cache_set_price_asof(
    symbol: str, *, asset_type: str | None, as_of: date, row: Any
) -> None:
    cache = _active_cache()
    if cache is None:
        return
    kind = price_cache_key(symbol, asset_type=asset_type)[1]
    cache.prices_asof[(symbol, kind, as_of)] = row


def cache_get_nav_asof(scheme_code: str, as_of: date) -> tuple[bool, Any]:
    cache = _active_cache()
    if cache is None:
        return False, None
    key = (scheme_code, as_of)
    if key in cache.navs_asof:
        return True, cache.navs_asof[key]
    return False, None


def cache_set_nav_asof(scheme_code: str, as_of: date, row: Any) -> None:
    cache = _active_cache()
    if cache is None:
        return
    cache.navs_asof[(scheme_code, as_of)] = row


def cache_get_price_range(
    symbols: frozenset[str],
    *,
    asset_type: str | None,
    start: date,
    end: date,
) -> tuple[bool, list]:
    cache = _active_cache()
    if cache is None:
        return False, []
    from market_data.models import AssetType

    kind = "bond" if asset_type == AssetType.BOND else "stock"
    key = (symbols, kind, start, end)
    if key in cache.price_ranges:
        return True, cache.price_ranges[key]
    return False, []


def cache_set_price_range(
    symbols: frozenset[str],
    *,
    asset_type: str | None,
    start: date,
    end: date,
    rows: list,
) -> None:
    cache = _active_cache()
    if cache is None:
        return
    from market_data.models import AssetType

    kind = "bond" if asset_type == AssetType.BOND else "stock"
    cache.price_ranges[(symbols, kind, start, end)] = rows


def cache_get_nav_range(
    schemes: frozenset[str], start: date, end: date
) -> tuple[bool, list]:
    cache = _active_cache()
    if cache is None:
        return False, []
    key = (schemes, start, end)
    if key in cache.nav_ranges:
        return True, cache.nav_ranges[key]
    return False, []


def cache_set_nav_range(
    schemes: frozenset[str], start: date, end: date, rows: list
) -> None:
    cache = _active_cache()
    if cache is None:
        return
    cache.nav_ranges[(schemes, start, end)] = rows
