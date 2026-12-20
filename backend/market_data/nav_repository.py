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
from market_data.request_cache import (
    cache_get_nav,
    cache_get_nav_asof,
    cache_get_nav_range,
    cache_set_nav,
    cache_set_nav_asof,
    cache_set_nav_range,
)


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
    """Cached NAV rows for multiple scheme codes in [start, end] (DB only).

    One bounded range query for the scheme set — not one SQL call per scheme.
    """
    normalized = sorted({normalize_scheme_code(s) for s in scheme_codes if s})
    if not normalized:
        return []
    key = frozenset(normalized)
    hit, cached = cache_get_nav_range(key, start, end)
    if hit:
        return list(cached)
    from portfolios.metric_sheet_market_inputs import covered_navs_in_range

    covered, stored = covered_navs_in_range(normalized, start, end)
    if covered:
        cache_set_nav_range(key, start, end, stored)
        return list(stored)
    rows = list(
        HistoricalPrice.objects.filter(
            asset_symbol__in=normalized,
            asset_type=AssetType.MUTUAL_FUND,
            date__gte=start,
            date__lte=end,
        ).order_by("asset_symbol", "date")
    )
    cache_set_nav_range(key, start, end, rows)
    return rows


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
    """Latest cached NAV row per scheme with ``date <= as_of`` (for range bootstrap).

    Bounded windowed query — not a full history scan and not one LIMIT-1 per scheme.
    """
    normalized = sorted({normalize_scheme_code(s) for s in scheme_codes if s})
    rows: list[HistoricalPrice] = []
    missing: list[str] = []
    for scheme in normalized:
        hit, cached = cache_get_nav_asof(scheme, as_of)
        if hit:
            if cached is not None:
                rows.append(cached)
            continue
        missing.append(scheme)

    if missing:
        from portfolios.metric_sheet_market_inputs import covered_navs_on_or_before

        covered, stored = covered_navs_on_or_before(missing, as_of)
        if covered:
            found = {
                normalize_scheme_code(row.asset_symbol): row for row in stored
            }
            for scheme in missing:
                row = found.get(scheme)
                cache_set_nav_asof(scheme, as_of, row)
                if row is not None:
                    rows.append(row)
            return rows
        ranked = (
            HistoricalPrice.objects.filter(
                asset_symbol__in=missing,
                asset_type=AssetType.MUTUAL_FUND,
                date__lte=as_of,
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
            row = found.get(scheme)
            cache_set_nav_asof(scheme, as_of, row)
            if row is not None:
                rows.append(row)
    return rows
