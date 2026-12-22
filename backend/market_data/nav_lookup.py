from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from market_data.models import Asset, AssetType, HistoricalPrice
from market_data.request_cache import (
    cache_get_nav,
    cache_get_nav_asof,
    cache_set_nav,
    cache_set_nav_asof,
)


def normalize_scheme_code(scheme_code: str) -> str:
    """AMFI scheme_code: strip whitespace only (do not uppercase numeric codes)."""
    return (scheme_code or "").strip()


def _resolve_scheme_code(asset_or_code: Asset | str) -> str:
    if isinstance(asset_or_code, Asset):
        return normalize_scheme_code(asset_or_code.symbol)
    return normalize_scheme_code(asset_or_code)


@dataclass(frozen=True)
class NavLookupResult:
    scheme_code: str
    nav: Decimal | None
    date: date | None
    currency: str
    status: str  # "ok" | "nav_missing"


def _nav_result_from_row(scheme_code: str, row: HistoricalPrice | None) -> NavLookupResult:
    if row is None:
        return NavLookupResult(
            scheme_code=scheme_code,
            nav=None,
            date=None,
            currency="INR",
            status="nav_missing",
        )
    return NavLookupResult(
        scheme_code=scheme_code,
        nav=Decimal(row.close_price),
        date=row.date,
        currency=(row.currency or "INR").strip().upper() or "INR",
        status="ok",
    )


def latest_nav_for_asset(
    asset_or_code: Asset | str,
    *,
    as_of: date | None = None,
    reuse_asof_cache: bool = False,
) -> NavLookupResult | None:
    """
    Latest cached NAV from HistoricalPrice (MUTUAL_FUND rows only).

    When ``as_of`` is set, only rows with ``date <= as_of`` are eligible.
    Reads DB only — never calls an external NAV provider.
    Unlimited latest (no ``as_of``) may reuse the request-scoped NAV cache;
    as-of lookups keep independent semantics and are not conflated with it.
    ``reuse_asof_cache`` is opt-in for the Holdings batch path only.
    """
    scheme_code = _resolve_scheme_code(asset_or_code)
    if not scheme_code:
        return None

    if as_of is None:
        hit, cached = cache_get_nav(scheme_code)
        if hit and cached is not None:
            return cached
    elif reuse_asof_cache:
        hit, cached_row = cache_get_nav_asof(scheme_code, as_of)
        if hit:
            return _nav_result_from_row(scheme_code, cached_row)

    qs = HistoricalPrice.objects.filter(
        asset_symbol=scheme_code,
        asset_type=AssetType.MUTUAL_FUND,
    )
    if as_of is not None:
        qs = qs.filter(date__lte=as_of)
    row = qs.order_by("-date", "-id").first()
    result = _nav_result_from_row(scheme_code, row)
    if as_of is None:
        cache_set_nav(scheme_code, result)
    elif reuse_asof_cache:
        cache_set_nav_asof(scheme_code, as_of, row)
    return result
