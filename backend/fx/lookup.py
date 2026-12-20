from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterator, Optional

from fx.models import FXRate


def _norm_ccy(value: str | None) -> str:
    return (value or "").strip().upper()


@dataclass
class _FxRequestCache:
    """Request-scoped FX reuse: exact-date results and bulk map windows."""

    exact: dict[tuple[str, str, date], Optional[Decimal]] = field(default_factory=dict)
    maps: dict[
        tuple[str, frozenset[tuple[str, str]], date, date],
        dict[tuple[str, str], dict[date, Decimal]],
    ] = field(default_factory=dict)
    direct_maps: dict[
        tuple[frozenset[tuple[str, str]], frozenset[date], int],
        dict[tuple[str, str], dict[date, Decimal]],
    ] = field(default_factory=dict)
    fill: dict[
        tuple[str, str, date, int], tuple[Optional[Decimal], str]
    ] = field(default_factory=dict)


_fx_request_cache: ContextVar[Optional[_FxRequestCache]] = ContextVar(
    "fx_request_cache", default=None
)


@contextmanager
def fx_request_cache() -> Iterator[_FxRequestCache]:
    """Reuse FX point/bulk lookups within one request; nested calls share the cache."""
    existing = _fx_request_cache.get()
    if existing is not None:
        yield existing
        return
    cache = _FxRequestCache()
    token = _fx_request_cache.set(cache)
    try:
        yield cache
    finally:
        _fx_request_cache.reset(token)


def _cache_get_exact(frm: str, to: str, d: date) -> tuple[bool, Optional[Decimal]]:
    cache = _fx_request_cache.get()
    if cache is None:
        return False, None
    key = (frm, to, d)
    if key in cache.exact:
        return True, cache.exact[key]
    return False, None


def _cache_set_exact(frm: str, to: str, d: date, rate: Optional[Decimal]) -> None:
    cache = _fx_request_cache.get()
    if cache is None:
        return
    cache.exact[(frm, to, d)] = rate


def get_fx_rate_on_date(
    from_currency: str, to_currency: str, d: date
) -> Optional[Decimal]:
    """
    Same-date FX only (no latest-rate fallback for historical dates).
    Returns direct rate from_currency -> to_currency, or inverse-derived rate.
    Direct stored rows win over inverse when both directions exist.
    """
    frm = _norm_ccy(from_currency)
    to = _norm_ccy(to_currency)
    if not frm or not to:
        return None
    if frm == to:
        return Decimal("1")

    hit, cached = _cache_get_exact(frm, to, d)
    if hit:
        return cached

    direct = FXRate.objects.filter(
        from_currency=frm, to_currency=to, date=d
    ).first()
    if direct is not None:
        _cache_set_exact(frm, to, d, direct.rate)
        return direct.rate

    inverse = FXRate.objects.filter(
        from_currency=to, to_currency=frm, date=d
    ).first()
    if inverse is not None and inverse.rate != 0:
        rate = Decimal("1") / inverse.rate
        _cache_set_exact(frm, to, d, rate)
        return rate

    _cache_set_exact(frm, to, d, None)
    return None


def convert_amount_on_date(
    amount: float | Decimal,
    from_currency: str,
    to_currency: str,
    d: date,
) -> tuple[Optional[Decimal], str]:
    """Convert using same-date FX only. Status is ok or fx_unavailable."""
    frm = _norm_ccy(from_currency)
    to = _norm_ccy(to_currency)
    if frm == to:
        return Decimal(str(amount)), "ok"

    rate = get_fx_rate_on_date(frm, to, d)
    if rate is None:
        return None, "fx_unavailable"
    return Decimal(str(amount)) * rate, "ok"


def convert_amount_with_fill(
    amount: float | Decimal,
    from_currency: str,
    to_currency: str,
    d: date,
    *,
    max_fill_days: int = 7,
) -> tuple[Optional[Decimal], str]:
    """
    Convert using same-date FX, falling back to prior dates within max_fill_days.
    Used for summary display-currency conversion (KPulla5-compatible).
    """
    frm = _norm_ccy(from_currency)
    to = _norm_ccy(to_currency)
    if frm == to:
        return Decimal(str(amount)), "ok"

    cache = _fx_request_cache.get()
    fill_key = (frm, to, d, max_fill_days)
    if cache is not None and fill_key in cache.fill:
        rate, status = cache.fill[fill_key]
        if rate is None:
            return None, status
        return Decimal(str(amount)) * rate, status

    rate = get_fx_rate_on_date(frm, to, d)
    if rate is not None:
        if cache is not None:
            cache.fill[fill_key] = (rate, "ok")
        return Decimal(str(amount)) * rate, "ok"
    for days_back in range(1, max_fill_days + 1):
        prev = d - timedelta(days=days_back)
        rate = get_fx_rate_on_date(frm, to, prev)
        if rate is not None:
            if cache is not None:
                cache.fill[fill_key] = (rate, "filled")
            return Decimal(str(amount)) * rate, "filled"
    if cache is not None:
        cache.fill[fill_key] = (None, "fx_unavailable")
    return None, "fx_unavailable"


def convert_amount_with_fill_from_maps(
    amount: float | Decimal,
    from_currency: str,
    to_currency: str,
    d: date,
    fx_maps: dict[tuple[str, str], dict[date, Decimal]],
    *,
    max_fill_days: int = 7,
) -> tuple[Optional[Decimal], str]:
    """Same semantics as convert_amount_with_fill using preloaded FX maps (no DB)."""
    frm = _norm_ccy(from_currency)
    to = _norm_ccy(to_currency)
    if frm == to:
        return Decimal(str(amount)), "ok"
    fx_rate, status = fx_lookup_from_maps(
        fx_maps, frm, to, d, max_fill_days=max_fill_days
    )
    if fx_rate is None:
        return None, status
    return Decimal(str(amount)) * fx_rate, status


def _normalize_pairs(pairs: set[tuple[str, str]]) -> set[tuple[str, str]]:
    normalized: set[tuple[str, str]] = set()
    for frm, to in pairs:
        f = _norm_ccy(frm)
        t = _norm_ccy(to)
        if f and t and f != t:
            normalized.add((f, t))
    return normalized


def _pair_clauses(normalized: set[tuple[str, str]]):
    from django.db.models import Q

    clauses = Q()
    for frm, to in normalized:
        clauses |= Q(from_currency=frm, to_currency=to) | Q(
            from_currency=to, to_currency=frm
        )
    return clauses


def _apply_legacy_map_rows(
    rows, out: dict[tuple[str, str], dict[date, Decimal]]
) -> None:
    """Legacy map semantics: each row writes direct and unconditionally assigns inverse.

    Last processed observation wins for a given direction/date. Callers that need a
    deterministic result must control queryset order.
    """
    for row in rows:
        out.setdefault((row.from_currency, row.to_currency), {})[row.date] = row.rate
        if row.rate and row.rate != 0:
            out.setdefault((row.to_currency, row.from_currency), {})[row.date] = (
                Decimal("1") / row.rate
            )


def _apply_direct_preference_map_rows(
    rows, out: dict[tuple[str, str], dict[date, Decimal]]
) -> None:
    """Direct-preference maps: each row's from→to always wins; inverse only fills gaps."""
    for row in rows:
        out.setdefault((row.from_currency, row.to_currency), {})[row.date] = row.rate
        if row.rate and row.rate != 0:
            rev = out.setdefault((row.to_currency, row.from_currency), {})
            if row.date not in rev:
                rev[row.date] = Decimal("1") / row.rate


def load_fx_rate_maps(
    pairs: set[tuple[str, str]],
    start: date,
    end: date,
) -> dict[tuple[str, str], dict[date, Decimal]]:
    """Bulk-load FX rows for pairs into nested dicts (includes inverse rates).

    Legacy semantics: each stored row writes its direct rate and unconditionally
    assigns the derived inverse into the opposite direction (last observation in
    iteration order wins). Does not seed the request-scoped exact point cache.
    """
    if not pairs:
        return {}
    normalized = _normalize_pairs(pairs)
    if not normalized:
        return {}

    cache = _fx_request_cache.get()
    cache_key = ("legacy", frozenset(normalized), start, end)
    if cache is not None and cache_key in cache.maps:
        return cache.maps[cache_key]

    from portfolios.metric_sheet_market_inputs import covered_fx_rate_maps

    covered, stored = covered_fx_rate_maps(normalized, start, end)
    if covered:
        if cache is not None:
            cache.maps[cache_key] = stored
        return stored

    rows = FXRate.objects.filter(
        _pair_clauses(normalized), date__gte=start, date__lte=end
    )
    out: dict[tuple[str, str], dict[date, Decimal]] = {}
    _apply_legacy_map_rows(rows, out)
    if cache is not None:
        cache.maps[cache_key] = out
    return out


def _merge_date_windows(
    dates: list[date], *, max_fill_days: int
) -> list[tuple[date, date]]:
    """Build [date-fill, date] windows; merge only overlapping or adjacent ranges."""
    intervals = sorted(
        (d - timedelta(days=max_fill_days), d) for d in dates
    )
    merged: list[list[date]] = []
    for start, end in intervals:
        if not merged:
            merged.append([start, end])
            continue
        prev_start, prev_end = merged[-1]
        if start <= prev_end + timedelta(days=1):
            merged[-1][1] = max(prev_end, end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def load_fx_rate_maps_direct_for_dates(
    pairs: set[tuple[str, str]],
    dates: set[date] | list[date],
    *,
    max_fill_days: int = 7,
) -> dict[tuple[str, str], dict[date, Decimal]]:
    """Opt-in batch loader for point-lookup replacements.

    Direct stored rates win over inverse-derived values. Loads only the fill
    windows for requested dates, merging overlapping/adjacent windows and
    skipping intervening history between disjoint windows. Does not seed the
    exact point cache from map contents.
    """
    needed = sorted({d for d in dates if d is not None})
    normalized = _normalize_pairs(pairs)
    if not normalized or not needed:
        return {}

    cache = _fx_request_cache.get()
    cache_key = (frozenset(normalized), frozenset(needed), max_fill_days)
    if cache is not None and cache_key in cache.direct_maps:
        return cache.direct_maps[cache_key]

    from django.db.models import Q

    windows = _merge_date_windows(needed, max_fill_days=max_fill_days)
    date_clause = Q()
    for start, end in windows:
        date_clause |= Q(date__gte=start, date__lte=end)

    rows = FXRate.objects.filter(_pair_clauses(normalized) & date_clause)
    out: dict[tuple[str, str], dict[date, Decimal]] = {}
    _apply_direct_preference_map_rows(rows, out)
    if cache is not None:
        cache.direct_maps[cache_key] = out
    return out


def load_fx_rate_maps_for_dates(
    pairs: set[tuple[str, str]],
    dates: set[date] | list[date],
    *,
    max_fill_days: int = 7,
) -> dict[tuple[str, str], dict[date, Decimal]]:
    """Alias for the direct-preference sparse batch helper (point-lookup path)."""
    return load_fx_rate_maps_direct_for_dates(
        pairs, dates, max_fill_days=max_fill_days
    )


def fx_lookup_from_maps(
    fx_maps: dict[tuple[str, str], dict[date, Decimal]],
    from_currency: str,
    to_currency: str,
    d: date,
    *,
    max_fill_days: int = 7,
) -> tuple[Optional[Decimal], str]:
    frm = _norm_ccy(from_currency)
    to = _norm_ccy(to_currency)
    if frm == to:
        return Decimal("1"), "ok"
    m = fx_maps.get((frm, to), {})
    if d in m:
        return m[d], "ok"
    for days_back in range(1, max_fill_days + 1):
        prev = d - timedelta(days=days_back)
        if prev in m:
            return m[prev], "filled"
    return None, "fx_unavailable"
