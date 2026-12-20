"""Request-scoped price, NAV and FX windows for Portfolio Metric Sheet.

Compatible overlapping windows are batched across authorized portfolio children,
then filtered back to each original instrument, asset type, pair and date bound.
Disjoint windows stay separate. Exact/as-of and unlimited-latest lookups keep
their own coverage. Callers outside this Metric Sheet path keep querying
independently.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable, Iterator, Optional

from django.db.models import Q

from fx.lookup import _apply_legacy_map_rows, _normalize_pairs, _pair_clauses
from fx.models import FXRate
from market_data.models import AssetType, HistoricalPrice
from market_data.nav_lookup import normalize_scheme_code
from market_data.price_lookup import normalize_asset_symbol
from portfolios.bond_valuation import security_price_kinds
from portfolios.scope import ResolvedPortfolioScope
from portfolios.summary_service import (
    FX_LOOKBACK_DAYS,
    _data_load_start,
    portfolio_base_currency,
    transactions_by_mf_holding,
    transactions_by_symbol,
)

_MF_BASE = "INR"


def _fx_rows_have_dual_directions(rows: Iterable[FXRate]) -> bool:
    """True when the same unordered pair stores both directions on one date."""
    seen: dict[tuple[frozenset[str], date], tuple[str, str]] = {}
    for row in rows:
        key = (frozenset((row.from_currency, row.to_currency)), row.date)
        direction = (row.from_currency, row.to_currency)
        prior = seen.get(key)
        if prior is not None and prior != direction:
            return True
        seen[key] = direction
    return False


def _kind_for_asset_type(asset_type: str | None) -> str:
    return "bond" if asset_type == AssetType.BOND else "stock"


def _merge_overlapping(windows: list[tuple[date, date]]) -> list[tuple[date, date]]:
    """Merge overlapping date windows; leave disjoint windows separate."""
    if not windows:
        return []
    ordered = sorted(windows)
    merged: list[list[date]] = [[ordered[0][0], ordered[0][1]]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1][1] = max(prev_end, end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


@dataclass
class _PriceCoverage:
    kind: str
    symbols: frozenset[str]
    start: date
    end: date
    rows: list[HistoricalPrice]


@dataclass
class _NavCoverage:
    schemes: frozenset[str]
    start: date
    end: date
    rows: list[HistoricalPrice]


@dataclass
class _AsofPriceCoverage:
    kind: str
    as_of: date
    rows_by_symbol: dict[str, HistoricalPrice | None]


@dataclass
class _AsofNavCoverage:
    as_of: date
    rows_by_scheme: dict[str, HistoricalPrice | None]


@dataclass
class _FxCoverage:
    pairs: frozenset[tuple[str, str]]
    start: date
    end: date
    rows: list[FXRate]


@dataclass
class MetricSheetMarketInputs:
    """Authorized-scope market windows with explicit coverage."""

    price_ranges: list[_PriceCoverage] = field(default_factory=list)
    nav_ranges: list[_NavCoverage] = field(default_factory=list)
    price_asof: list[_AsofPriceCoverage] = field(default_factory=list)
    nav_asof: list[_AsofNavCoverage] = field(default_factory=list)
    fx_maps: list[_FxCoverage] = field(default_factory=list)

    @classmethod
    def prepare(
        cls,
        *,
        cash_inputs,
        emit_start: date | None,
        today: date,
        display_currency: str,
    ) -> "MetricSheetMarketInputs":
        store = cls()
        price_windows: dict[tuple[str, str], list[tuple[date, date]]] = defaultdict(list)
        nav_windows: dict[str, list[tuple[date, date]]] = defaultdict(list)
        price_asof_needed: dict[tuple[str, date], set[str]] = defaultdict(set)
        nav_asof_needed: dict[date, set[str]] = defaultdict(set)
        fx_windows: dict[tuple[str, str], list[tuple[date, date]]] = defaultdict(list)

        disp_ccy = (display_currency or "EUR").strip().upper() or "EUR"
        scope = cash_inputs.scope
        portfolio_ids = [pid for pid in scope.portfolio_ids if pid is not None]

        for portfolio_id in portfolio_ids:
            child_scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio_id])
            txns = cash_inputs.transactions_for_scope(child_scope)
            portfolio = cash_inputs.portfolios_by_id.get(portfolio_id)
            base = (
                (portfolio.base_currency or "EUR").strip().upper()
                if portfolio is not None
                else "EUR"
            )
            if txns:
                base = portfolio_base_currency(txns) or base
                inception = min(txn.date for txn in txns)
                loop_start = emit_start if emit_start is not None else inception
                load_start = _data_load_start(emit_start, inception)
                by_symbol = transactions_by_symbol(txns)
                by_mf = transactions_by_mf_holding(txns)
                kinds = security_price_kinds(by_symbol)
                for symbol in by_symbol:
                    key = normalize_asset_symbol(symbol)
                    if not key or key in kinds.gap_symbols:
                        continue
                    kind = "bond" if key in kinds.bond_symbols else "stock"
                    price_windows[(kind, key)].append((load_start, today))
                    price_asof_needed[(kind, loop_start)].add(key)
                    for txn in by_symbol[symbol]:
                        ccy = (txn.currency or base).strip().upper() or base
                        if ccy != base:
                            fx_windows[(ccy, base)].append((load_start, today))
                for txns_mf in by_mf.values():
                    scheme = normalize_scheme_code(txns_mf[0].asset_symbol)
                    if not scheme:
                        continue
                    nav_windows[scheme].append((load_start, today))
                    nav_asof_needed[loop_start].add(scheme)
                    if _MF_BASE != base:
                        fx_windows[(_MF_BASE, base)].append(
                            (min(load_start, loop_start - timedelta(days=FX_LOOKBACK_DAYS)), today)
                        )
                if base != disp_ccy:
                    fx_windows[(base, disp_ccy)].append((load_start, today))

            ledger = cash_inputs.ledger_for_portfolio(portfolio_id)
            if ledger:
                cash_start = min(entry.date for entry in ledger)
                loop_start = emit_start if emit_start is not None else cash_start
                fx_start = loop_start - timedelta(days=FX_LOOKBACK_DAYS)
                for entry in ledger:
                    ccy = (entry.currency or disp_ccy).strip().upper() or disp_ccy
                    if ccy != disp_ccy:
                        fx_windows[(ccy, disp_ccy)].append((fx_start, today))

        store._load_price_windows(price_windows)
        store._load_nav_windows(nav_windows)
        store._load_price_asof(price_asof_needed)
        store._load_nav_asof(nav_asof_needed)
        store._add_price_currency_fx_windows(
            cash_inputs=cash_inputs,
            emit_start=emit_start,
            today=today,
            fx_windows=fx_windows,
        )
        store._load_fx_windows(fx_windows)
        return store

    def _load_price_windows(
        self, windows: dict[tuple[str, str], list[tuple[date, date]]]
    ) -> None:
        grouped: dict[tuple[str, date, date], set[str]] = defaultdict(set)
        for (kind, symbol), ranges in windows.items():
            for start, end in _merge_overlapping(ranges):
                grouped[(kind, start, end)].add(symbol)
        for (kind, start, end), symbols in grouped.items():
            rows = _query_price_range(symbols, kind=kind, start=start, end=end)
            self.price_ranges.append(
                _PriceCoverage(
                    kind=kind,
                    symbols=frozenset(symbols),
                    start=start,
                    end=end,
                    rows=rows,
                )
            )

    def _add_price_currency_fx_windows(
        self,
        *,
        cash_inputs,
        emit_start: date | None,
        today: date,
        fx_windows: dict[tuple[str, str], list[tuple[date, date]]],
    ) -> None:
        currencies_by_symbol: dict[tuple[str, str], set[str]] = defaultdict(set)
        for coverage in self.price_ranges:
            for row in coverage.rows:
                symbol = normalize_asset_symbol(row.asset_symbol)
                ccy = (row.currency or "").strip().upper()
                if symbol and ccy:
                    currencies_by_symbol[(coverage.kind, symbol)].add(ccy)
        for coverage in self.price_asof:
            for symbol, row in coverage.rows_by_symbol.items():
                if row is None:
                    continue
                ccy = (row.currency or "").strip().upper()
                if ccy:
                    currencies_by_symbol[(coverage.kind, symbol)].add(ccy)

        scope = cash_inputs.scope
        for portfolio_id in [pid for pid in scope.portfolio_ids if pid is not None]:
            child_scope = ResolvedPortfolioScope(
                kind="single", portfolio_ids=[portfolio_id]
            )
            txns = cash_inputs.transactions_for_scope(child_scope)
            if not txns:
                continue
            portfolio = cash_inputs.portfolios_by_id.get(portfolio_id)
            base = portfolio_base_currency(txns) or (
                (portfolio.base_currency or "EUR").strip().upper()
                if portfolio is not None
                else "EUR"
            )
            inception = min(txn.date for txn in txns)
            load_start = _data_load_start(emit_start, inception)
            by_symbol = transactions_by_symbol(txns)
            kinds = security_price_kinds(by_symbol)
            for symbol in by_symbol:
                key = normalize_asset_symbol(symbol)
                if not key or key in kinds.gap_symbols:
                    continue
                kind = "bond" if key in kinds.bond_symbols else "stock"
                for ccy in currencies_by_symbol.get((kind, key), ()):
                    if ccy != base:
                        fx_windows[(ccy, base)].append((load_start, today))

    def _load_nav_windows(
        self, windows: dict[str, list[tuple[date, date]]]
    ) -> None:
        grouped: dict[tuple[date, date], set[str]] = defaultdict(set)
        for scheme, ranges in windows.items():
            for start, end in _merge_overlapping(ranges):
                grouped[(start, end)].add(scheme)
        for (start, end), schemes in grouped.items():
            rows = list(
                HistoricalPrice.objects.filter(
                    asset_symbol__in=sorted(schemes),
                    asset_type=AssetType.MUTUAL_FUND,
                    date__gte=start,
                    date__lte=end,
                ).order_by("asset_symbol", "date")
            )
            self.nav_ranges.append(
                _NavCoverage(
                    schemes=frozenset(schemes),
                    start=start,
                    end=end,
                    rows=rows,
                )
            )

    def _load_price_asof(self, needed: dict[tuple[str, date], set[str]]) -> None:
        from market_data.price_repository import last_stock_prices_on_or_before

        for (kind, as_of), symbols in needed.items():
            asset_type = AssetType.BOND if kind == "bond" else None
            rows = last_stock_prices_on_or_before(
                sorted(symbols), as_of, asset_type=asset_type
            )
            found = {normalize_asset_symbol(row.asset_symbol): row for row in rows}
            self.price_asof.append(
                _AsofPriceCoverage(
                    kind=kind,
                    as_of=as_of,
                    rows_by_symbol={
                        symbol: found.get(symbol) for symbol in sorted(symbols)
                    },
                )
            )

    def _load_nav_asof(self, needed: dict[date, set[str]]) -> None:
        from market_data.nav_repository import last_mutual_fund_navs_on_or_before

        for as_of, schemes in needed.items():
            rows = last_mutual_fund_navs_on_or_before(sorted(schemes), as_of)
            found = {normalize_scheme_code(row.asset_symbol): row for row in rows}
            self.nav_asof.append(
                _AsofNavCoverage(
                    as_of=as_of,
                    rows_by_scheme={
                        scheme: found.get(scheme) for scheme in sorted(schemes)
                    },
                )
            )

    def _load_fx_windows(
        self, windows: dict[tuple[str, str], list[tuple[date, date]]]
    ) -> None:
        grouped: dict[tuple[date, date], set[tuple[str, str]]] = defaultdict(set)
        for pair, ranges in windows.items():
            normalized = _normalize_pairs({pair})
            if not normalized:
                continue
            for start, end in _merge_overlapping(ranges):
                grouped[(start, end)].update(normalized)
        for (start, end), pairs in grouped.items():
            rows = list(
                FXRate.objects.filter(
                    _pair_clauses(pairs), date__gte=start, date__lte=end
                )
            )
            self.fx_maps.append(
                _FxCoverage(
                    pairs=frozenset(pairs),
                    start=start,
                    end=end,
                    rows=rows,
                )
            )

    def prices_in_range(
        self,
        symbols: Iterable[str],
        start: date,
        end: date,
        *,
        asset_type: str | None,
    ) -> tuple[bool, list[HistoricalPrice]]:
        kind = _kind_for_asset_type(asset_type)
        wanted = frozenset(normalize_asset_symbol(s) for s in symbols if s)
        if not wanted:
            return True, []
        rows: list[HistoricalPrice] = []
        seen: set[tuple[str, date, int | None]] = set()
        covered: set[str] = set()
        for coverage in self.price_ranges:
            if coverage.kind != kind:
                continue
            if coverage.start > start or coverage.end < end:
                continue
            overlap = wanted & coverage.symbols
            if not overlap:
                continue
            covered.update(overlap)
            for row in coverage.rows:
                symbol = normalize_asset_symbol(row.asset_symbol)
                if symbol not in overlap:
                    continue
                if row.date < start or row.date > end:
                    continue
                key = (symbol, row.date, getattr(row, "id", None))
                if key in seen:
                    continue
                seen.add(key)
                rows.append(row)
        if covered != wanted:
            return False, []
        rows.sort(key=lambda row: (row.asset_symbol, row.date))
        return True, rows

    def navs_in_range(
        self, schemes: Iterable[str], start: date, end: date
    ) -> tuple[bool, list[HistoricalPrice]]:
        wanted = frozenset(normalize_scheme_code(s) for s in schemes if s)
        if not wanted:
            return True, []
        rows: list[HistoricalPrice] = []
        seen: set[tuple[str, date, int | None]] = set()
        covered: set[str] = set()
        for coverage in self.nav_ranges:
            if coverage.start > start or coverage.end < end:
                continue
            overlap = wanted & coverage.schemes
            if not overlap:
                continue
            covered.update(overlap)
            for row in coverage.rows:
                scheme = normalize_scheme_code(row.asset_symbol)
                if scheme not in overlap:
                    continue
                if row.date < start or row.date > end:
                    continue
                key = (scheme, row.date, getattr(row, "id", None))
                if key in seen:
                    continue
                seen.add(key)
                rows.append(row)
        if covered != wanted:
            return False, []
        rows.sort(key=lambda row: (row.asset_symbol, row.date))
        return True, rows

    def prices_on_or_before(
        self,
        symbols: Iterable[str],
        as_of: date,
        *,
        asset_type: str | None,
    ) -> tuple[bool, list[HistoricalPrice]]:
        kind = _kind_for_asset_type(asset_type)
        wanted = [normalize_asset_symbol(s) for s in symbols if s]
        if not wanted:
            return True, []
        for coverage in self.price_asof:
            if coverage.kind != kind or coverage.as_of != as_of:
                continue
            if any(symbol not in coverage.rows_by_symbol for symbol in wanted):
                continue
            rows = [
                coverage.rows_by_symbol[symbol]
                for symbol in wanted
                if coverage.rows_by_symbol[symbol] is not None
            ]
            return True, rows
        return False, []

    def navs_on_or_before(
        self, schemes: Iterable[str], as_of: date
    ) -> tuple[bool, list[HistoricalPrice]]:
        wanted = [normalize_scheme_code(s) for s in schemes if s]
        if not wanted:
            return True, []
        for coverage in self.nav_asof:
            if coverage.as_of != as_of:
                continue
            if any(scheme not in coverage.rows_by_scheme for scheme in wanted):
                continue
            rows = [
                coverage.rows_by_scheme[scheme]
                for scheme in wanted
                if coverage.rows_by_scheme[scheme] is not None
            ]
            return True, rows
        return False, []

    def fx_rate_maps(
        self, pairs: set[tuple[str, str]], start: date, end: date
    ) -> tuple[bool, dict]:
        normalized = _normalize_pairs(pairs)
        if not normalized:
            return True, {}
        covered: set[tuple[str, str]] = set()
        filtered: list[FXRate] = []
        seen_ids: set[int] = set()
        for coverage in self.fx_maps:
            if coverage.start > start or coverage.end < end:
                continue
            covered_pairs = set(coverage.pairs) | {
                (dst, src) for src, dst in coverage.pairs
            }
            overlap = normalized & covered_pairs
            if not overlap:
                continue
            covered.update(overlap)
            for row in coverage.rows:
                if row.date < start or row.date > end:
                    continue
                pair = (row.from_currency, row.to_currency)
                inverse = (row.to_currency, row.from_currency)
                if pair not in normalized and inverse not in normalized:
                    continue
                row_id = getattr(row, "id", None)
                if row_id is not None:
                    if row_id in seen_ids:
                        continue
                    seen_ids.add(row_id)
                filtered.append(row)
        if covered != normalized:
            return False, {}
        # Legacy maps assign last processed observation and write the reciprocal.
        # Dual stored directions make that result order-dependent, so decline
        # coverage and let the original unbatched window query run instead.
        if _fx_rows_have_dual_directions(filtered):
            return False, {}
        out: dict = {}
        _apply_legacy_map_rows(filtered, out)
        return True, out

    @contextmanager
    def activate(self) -> Iterator["MetricSheetMarketInputs"]:
        token = _market_inputs.set(self)
        try:
            yield self
        finally:
            _market_inputs.reset(token)


_market_inputs: ContextVar[Optional[MetricSheetMarketInputs]] = ContextVar(
    "metric_sheet_market_inputs", default=None
)


def active_metric_sheet_market_inputs() -> Optional[MetricSheetMarketInputs]:
    return _market_inputs.get()


def _query_price_range(
    symbols: Iterable[str], *, kind: str, start: date, end: date
) -> list[HistoricalPrice]:
    normalized = sorted({normalize_asset_symbol(s) for s in symbols if s})
    if not normalized:
        return []
    type_filter = (
        Q(asset_type=AssetType.BOND)
        if kind == "bond"
        else (Q(asset_type=AssetType.STOCK) | Q(asset_type__isnull=True))
    )
    sym_filter = Q()
    for sym in normalized:
        sym_filter |= Q(asset_symbol__iexact=sym)
    return list(
        HistoricalPrice.objects.filter(
            sym_filter,
            type_filter,
            date__gte=start,
            date__lte=end,
        ).order_by("asset_symbol", "date")
    )


def covered_stock_prices_in_range(
    symbols: Iterable[str],
    start: date,
    end: date,
    *,
    asset_type: str | None,
) -> tuple[bool, list[HistoricalPrice]]:
    store = active_metric_sheet_market_inputs()
    if store is None:
        return False, []
    return store.prices_in_range(symbols, start, end, asset_type=asset_type)


def covered_navs_in_range(
    schemes: Iterable[str], start: date, end: date
) -> tuple[bool, list[HistoricalPrice]]:
    store = active_metric_sheet_market_inputs()
    if store is None:
        return False, []
    return store.navs_in_range(schemes, start, end)


def covered_stock_prices_on_or_before(
    symbols: Iterable[str],
    as_of: date,
    *,
    asset_type: str | None,
) -> tuple[bool, list[HistoricalPrice]]:
    store = active_metric_sheet_market_inputs()
    if store is None:
        return False, []
    return store.prices_on_or_before(symbols, as_of, asset_type=asset_type)


def covered_navs_on_or_before(
    schemes: Iterable[str], as_of: date
) -> tuple[bool, list[HistoricalPrice]]:
    store = active_metric_sheet_market_inputs()
    if store is None:
        return False, []
    return store.navs_on_or_before(schemes, as_of)


def covered_fx_rate_maps(
    pairs: set[tuple[str, str]], start: date, end: date
) -> tuple[bool, dict]:
    store = active_metric_sheet_market_inputs()
    if store is None:
        return False, {}
    return store.fx_rate_maps(pairs, start, end)
