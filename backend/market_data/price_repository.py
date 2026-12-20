from __future__ import annotations

from datetime import date
from typing import Iterable

from django.db.models import F, Q, Window
from django.db.models.functions import RowNumber, Upper

from market_data.models import AssetType, HistoricalPrice
from market_data.price_lookup import normalize_asset_symbol
from market_data.request_cache import (
    cache_get_price,
    cache_get_price_asof,
    cache_get_price_range,
    cache_set_price,
    cache_set_price_asof,
    cache_set_price_range,
)


def _stock_filter() -> Q:
    return Q(asset_type=AssetType.STOCK) | Q(asset_type__isnull=True)


def _cache_filter(asset_type: str | None) -> Q:
    if asset_type == AssetType.BOND:
        return Q(asset_type=AssetType.BOND)
    return _stock_filter()


def _split_holding_symbols(
    symbols: Iterable[str],
    *,
    bond_symbols: Iterable[str],
    gap_symbols: Iterable[str],
) -> tuple[list[str], list[str]]:
    bond = {normalize_asset_symbol(symbol) for symbol in bond_symbols}
    gap = {normalize_asset_symbol(symbol) for symbol in gap_symbols}
    stocks = [
        symbol
        for symbol in symbols
        if normalize_asset_symbol(symbol) not in bond
        and normalize_asset_symbol(symbol) not in gap
    ]
    bonds = [symbol for symbol in symbols if normalize_asset_symbol(symbol) in bond]
    return stocks, bonds


def list_stock_prices_in_range(
    symbols: Iterable[str],
    start: date,
    end: date,
    *,
    asset_type: str | None = None,
) -> list[HistoricalPrice]:
    normalized = sorted({normalize_asset_symbol(s) for s in symbols if s})
    if not normalized:
        return []
    key_syms = frozenset(normalized)
    hit, cached = cache_get_price_range(
        key_syms, asset_type=asset_type, start=start, end=end
    )
    if hit:
        return list(cached)

    from portfolios.metric_sheet_market_inputs import covered_stock_prices_in_range

    covered, stored = covered_stock_prices_in_range(
        normalized, start, end, asset_type=asset_type
    )
    if covered:
        cache_set_price_range(
            key_syms, asset_type=asset_type, start=start, end=end, rows=stored
        )
        return list(stored)

    sym_filter = Q()
    for sym in normalized:
        sym_filter |= Q(asset_symbol__iexact=sym)
    rows = list(
        HistoricalPrice.objects.filter(
            sym_filter,
            _cache_filter(asset_type),
            date__gte=start,
            date__lte=end,
        ).order_by("asset_symbol", "date")
    )
    cache_set_price_range(
        key_syms, asset_type=asset_type, start=start, end=end, rows=rows
    )
    return rows


def list_holding_prices_in_range(
    symbols: Iterable[str],
    start: date,
    end: date,
    *,
    bond_symbols: Iterable[str],
    gap_symbols: Iterable[str],
) -> list[HistoricalPrice]:
    """Stock cache for stock symbols and bond cache for verified bonds.

    A gap symbol, or a bond that only has a stock close, contributes no row.
    """
    stocks, bonds = _split_holding_symbols(
        symbols, bond_symbols=bond_symbols, gap_symbols=gap_symbols
    )
    rows = list_stock_prices_in_range(stocks, start, end)
    rows.extend(
        list_stock_prices_in_range(bonds, start, end, asset_type=AssetType.BOND)
    )
    return rows


def list_index_prices_in_range(
    symbol: str,
    start: date,
    end: date,
) -> list[HistoricalPrice]:
    """Benchmark index rows (asset_type INDEX), ascending by date."""
    sym = normalize_asset_symbol(symbol)
    if not sym:
        return []
    return list(
        HistoricalPrice.objects.filter(
            Q(asset_symbol__iexact=sym),
            asset_type=AssetType.INDEX,
            date__gte=start,
            date__lte=end,
        ).order_by("date")
    )


def latest_stock_prices_by_symbol(
    symbols: Iterable[str],
    *,
    asset_type: str | None = None,
) -> dict[str, HistoricalPrice]:
    """Latest eligible close per symbol in a bounded query count.

    Uses one ranked read for uncached symbols (plus at most one id fetch).
    Does not load full histories. Request cache reuses identical eligibility.
    """
    normalized = sorted({normalize_asset_symbol(s) for s in symbols if s})
    out: dict[str, HistoricalPrice] = {}
    missing: list[str] = []
    for sym in normalized:
        hit, cached = cache_get_price(sym, asset_type=asset_type)
        if hit:
            if cached is not None:
                out[sym] = cached
            continue
        missing.append(sym)

    if missing:
        ranked = (
            HistoricalPrice.objects.annotate(_sym_key=Upper("asset_symbol"))
            .filter(_cache_filter(asset_type), _sym_key__in=missing)
            .annotate(
                _rn=Window(
                    expression=RowNumber(),
                    partition_by=[F("_sym_key")],
                    order_by=[F("date").desc(), F("id").desc()],
                )
            )
            .filter(_rn=1)
        )
        found: dict[str, HistoricalPrice] = {}
        for row in ranked:
            key = normalize_asset_symbol(row.asset_symbol)
            found[key] = row
            out[key] = row
        for sym in missing:
            row = found.get(sym)
            cache_set_price(sym, asset_type=asset_type, row=row)
    return out


def latest_holding_prices(
    symbols: Iterable[str],
    *,
    bond_symbols: Iterable[str],
    gap_symbols: Iterable[str],
) -> dict[str, HistoricalPrice]:
    stocks, bonds = _split_holding_symbols(
        symbols, bond_symbols=bond_symbols, gap_symbols=gap_symbols
    )
    rows = latest_stock_prices_by_symbol(stocks)
    rows.update(latest_stock_prices_by_symbol(bonds, asset_type=AssetType.BOND))
    return rows


def last_stock_prices_on_or_before(
    symbols: Iterable[str],
    as_of: date,
    *,
    asset_type: str | None = None,
) -> list[HistoricalPrice]:
    """Latest cached row per symbol with ``date <= as_of`` (for range bootstrap).

    Bounded windowed query — not a full-history scan and not one LIMIT-1 per
    symbol. Does not include future rows after ``as_of``.
    """
    normalized = sorted({normalize_asset_symbol(s) for s in symbols if s})
    rows: list[HistoricalPrice] = []
    missing: list[str] = []
    for sym in normalized:
        hit, cached = cache_get_price_asof(sym, asset_type=asset_type, as_of=as_of)
        if hit:
            if cached is not None:
                rows.append(cached)
            continue
        missing.append(sym)

    if missing:
        from portfolios.metric_sheet_market_inputs import (
            covered_stock_prices_on_or_before,
        )

        covered, stored = covered_stock_prices_on_or_before(
            missing, as_of, asset_type=asset_type
        )
        if covered:
            found = {
                normalize_asset_symbol(row.asset_symbol): row for row in stored
            }
            for sym in missing:
                row = found.get(sym)
                cache_set_price_asof(
                    sym, asset_type=asset_type, as_of=as_of, row=row
                )
                if row is not None:
                    rows.append(row)
            return rows
        ranked = (
            HistoricalPrice.objects.annotate(_sym_key=Upper("asset_symbol"))
            .filter(
                _cache_filter(asset_type),
                _sym_key__in=missing,
                date__lte=as_of,
            )
            .annotate(
                _rn=Window(
                    expression=RowNumber(),
                    partition_by=[F("_sym_key")],
                    order_by=[F("date").desc(), F("id").desc()],
                )
            )
            .filter(_rn=1)
        )
        found: dict[str, HistoricalPrice] = {}
        for row in ranked:
            key = normalize_asset_symbol(row.asset_symbol)
            found[key] = row
            rows.append(row)
        for sym in missing:
            cache_set_price_asof(
                sym, asset_type=asset_type, as_of=as_of, row=found.get(sym)
            )
    return rows


def last_holding_prices_on_or_before(
    symbols: Iterable[str],
    as_of: date,
    *,
    bond_symbols: Iterable[str],
    gap_symbols: Iterable[str],
) -> list[HistoricalPrice]:
    stocks, bonds = _split_holding_symbols(
        symbols, bond_symbols=bond_symbols, gap_symbols=gap_symbols
    )
    rows = last_stock_prices_on_or_before(stocks, as_of)
    rows.extend(
        last_stock_prices_on_or_before(bonds, as_of, asset_type=AssetType.BOND)
    )
    return rows
