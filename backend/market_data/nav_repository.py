from __future__ import annotations

from datetime import date
from typing import Iterable

from django.db.models import F, Window
from django.db.models.functions import RowNumber

from market_data.models import Asset, AssetType, HistoricalPrice
from market_data.nav_lookup import (
    NavLookupResult,
    _nav_result_from_row,
    normalize_scheme_code,
)
from market_data.request_cache import cache_get_nav, cache_set_nav


def list_mutual_fund_navs_in_range(
    asset_or_code: Asset | str,
    start: date,
    end: date,
) -> list[HistoricalPrice]:
    """
    Cached MUTUAL_FUND HistoricalPrice rows for scheme_code in [start, end].

    Reads DB only — never calls an external NAV provider.
    """
    scheme_code = (
        normalize_scheme_code(asset_or_code.symbol)
        if isinstance(asset_or_code, Asset)
        else normalize_scheme_code(asset_or_code)
    )
    if not scheme_code:
        return []
    return list(
        HistoricalPrice.objects.filter(
            asset_symbol=scheme_code,
            asset_type=AssetType.MUTUAL_FUND,
            date__gte=start,
            date__lte=end,
        ).order_by("date")
    )


def list_mutual_fund_navs_for_schemes(
    scheme_codes: Iterable[str],
    start: date,
    end: date,
) -> list[HistoricalPrice]:
    """Cached NAV rows for multiple scheme codes in [start, end] (DB only)."""
    normalized = sorted({normalize_scheme_code(s) for s in scheme_codes if s})
    if not normalized:
        return []
    rows: list[HistoricalPrice] = []
    for scheme in normalized:
        rows.extend(list_mutual_fund_navs_in_range(scheme, start, end))
    return sorted(rows, key=lambda r: (r.asset_symbol, r.date))


def latest_mutual_fund_navs_by_scheme(
    scheme_codes: Iterable[str],
) -> dict[str, NavLookupResult]:
    """Latest MUTUAL_FUND NAV per scheme with bounded queries (not full histories)."""
    normalized = sorted({normalize_scheme_code(s) for s in scheme_codes if s})
    out: dict[str, NavLookupResult] = {}
    missing: list[str] = []
    for scheme in normalized:
        hit, cached = cache_get_nav(scheme)
        if hit and cached is not None:
            out[scheme] = cached
            continue
        missing.append(scheme)

    if missing:
        ranked = (
            HistoricalPrice.objects.filter(
                asset_symbol__in=missing,
                asset_type=AssetType.MUTUAL_FUND,
            )
            .annotate(
                _rn=Window(
                    expression=RowNumber(),
                    partition_by=[F("asset_symbol")],
                    order_by=[F("date").desc(), F("id").desc()],
                )
            )
            .filter(_rn=1)
        )
        found: dict[str, HistoricalPrice] = {
            normalize_scheme_code(row.asset_symbol): row for row in ranked
        }
        for scheme in missing:
            result = _nav_result_from_row(scheme, found.get(scheme))
            cache_set_nav(scheme, result)
            out[scheme] = result
    return out


def last_mutual_fund_navs_on_or_before(
    scheme_codes: Iterable[str], as_of: date
) -> list[HistoricalPrice]:
    """Latest cached NAV row per scheme with ``date <= as_of`` (for range bootstrap)."""
    normalized = sorted({normalize_scheme_code(s) for s in scheme_codes if s})
    rows: list[HistoricalPrice] = []
    for scheme in normalized:
        row = (
            HistoricalPrice.objects.filter(
                asset_symbol=scheme,
                asset_type=AssetType.MUTUAL_FUND,
                date__lte=as_of,
            )
            .order_by("-date", "-id")
            .first()
        )
        if row:
            rows.append(row)
    return rows
