from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
import calendar

from cash.services import build_cash_value_timeseries, cash_ledger_inception_date, _pending_mutual_fund_purchase_points
from debt.portfolio_value import (
    _classify_asset_class_bucket,
    build_bank_cash_value_timeseries,
    build_fd_value_timeseries,
    value_timeseries_inception_date,
)
from finance.fifo import build_split_adjusted_lot_snapshots
from finance.performance_range import resolve_performance_range_start
from fx.lookup import convert_amount_with_fill_from_maps, load_fx_rate_maps
from market_data.models import Asset, AssetType
from market_data.nav_lookup import normalize_scheme_code
from market_data.nav_repository import (
    last_mutual_fund_navs_on_or_before,
    list_mutual_fund_navs_for_schemes,
)
from market_data.price_lookup import normalize_asset_symbol
from market_data.price_repository import (
    last_holding_prices_on_or_before,
    list_holding_prices_in_range,
)
from portfolios.bond_valuation import (
    security_price_kinds, bond_purchase_estimate, BOND_PURCHASE_QUALIFIER,
)
from portfolios import dates as portfolio_dates
from portfolios.mf_valuation import mutual_fund_unit_events
from portfolios.scope import ResolvedPortfolioScope
from portfolios.summary_service import (
    FX_LOOKBACK_DAYS,
    _data_load_start,
    _forward_fill_decimal,
    _last_on_or_before_optional,
    _last_on_or_before_optional_str,
    _norm_ccy,
    _to_fifo_dtos,
    fifo_eligible_queryset,
    transactions_by_mf_holding,
    transactions_by_symbol,
)
from finance.mutual_fund_valuation import replay_unit_timeline

SHORT_RANGES = {"7D", "30D"}


@dataclass(frozen=True)
class AllocationHistoryResult:
    currency: str
    range_code: str
    points: list[dict]
    warnings: list[str]


def _month_end_or_today(d: date, today: date) -> bool:
    if d == today:
        return True
    return d.day == calendar.monthrange(d.year, d.month)[1]


def _sample_dates(series_dates: list[date], *, range_code: str, today: date) -> list[date]:
    if range_code in SHORT_RANGES:
        return list(series_dates)
    selected: list[date] = []
    for d in series_dates:
        if _month_end_or_today(d, today):
            selected.append(d)
    return selected


def _build_daily_value_map(rows: list[dict], key: str) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for row in rows:
        out[row["date"]] = Decimal(str(row.get(key) or 0))
    return out


def _bucket_payload(value: Decimal, total: Decimal) -> dict:
    return {
        "value": float(value),
        "percentage": float((value / total) * Decimal("100")) if total > 0 else 0.0,
    }


def _unavailable_point(day: str, *, reason: str, total_value: float | None = None) -> dict:
    return {
        "date": day,
        "status": "unavailable",
        "reason": reason,
        "total_value": total_value,
        "equity": None,
        "debt": None,
        "cash": None,
        "other": None,
    }


def _current_class_map(
    symbols: list[str],
    *,
    bond_symbols: set[str] | None = None,
) -> dict[str, str]:
    if not symbols:
        return {}
    verified_bonds = bond_symbols or set()
    rows = Asset.objects.filter(symbol__in=symbols).values_list("symbol", "asset_type", "primary_asset_class")
    out: dict[str, str] = {}
    for symbol, asset_type, pac in rows:
        key = normalize_asset_symbol(symbol) if asset_type != AssetType.MUTUAL_FUND else normalize_scheme_code(symbol)
        if asset_type == AssetType.BOND:
            if key in verified_bonds:
                out[key] = "Debt"
            continue
        if key in out and out[key] == "Debt":
            continue
        if asset_type == AssetType.MUTUAL_FUND:
            out[key] = _classify_asset_class_bucket(pac)
        else:
            out[key] = "Equity"
    return out


def build_allocation_history(
    *,
    scope: ResolvedPortfolioScope,
    range_code: str,
    display_currency: str,
    user,
) -> AllocationHistoryResult:
    today = portfolio_dates.current_date()
    disp_ccy = (display_currency or "EUR").strip().upper() or "EUR"
    warnings: list[str] = [
        "Allocation history uses dated holdings with current classification and inclusion policy."
    ]

    queryset = fifo_eligible_queryset(scope.portfolio_ids)
    by_symbol = transactions_by_symbol(queryset)
    by_mf = transactions_by_mf_holding(queryset)
    all_txns = list(queryset)
    inception_candidates: list[date] = []
    if all_txns:
        inception_candidates.append(min(t.date for t in all_txns))
    cash_start = cash_ledger_inception_date(scope)
    if cash_start is not None:
        inception_candidates.append(cash_start)
    if user is not None:
        fd_bank_start = value_timeseries_inception_date(user, scope)
        if fd_bank_start is not None:
            inception_candidates.append(fd_bank_start)

    if not inception_candidates:
        return AllocationHistoryResult(currency=disp_ccy, range_code=range_code, points=[], warnings=[])

    inception = min(inception_candidates)
    start = resolve_performance_range_start(range_code, today, inception)
    if start < inception:
        start = inception

    # Build continuous date list for sampling
    series_dates: list[date] = []
    d = start
    while d <= today:
        series_dates.append(d)
        d += timedelta(days=1)
    selected_dates = _sample_dates(series_dates, range_code=range_code, today=today)
    if not selected_dates:
        return AllocationHistoryResult(currency=disp_ccy, range_code=range_code, points=[], warnings=warnings)

    load_start = _data_load_start(start, inception)

    # Stock price maps
    stock_syms = sorted(by_symbol.keys())
    kinds = security_price_kinds(by_symbol)
    hist_prices = (
        list_holding_prices_in_range(
            stock_syms,
            load_start,
            today,
            bond_symbols=kinds.bond_symbols,
            gap_symbols=kinds.gap_symbols,
        )
        if stock_syms
        else []
    )
    if stock_syms:
        seen = {(normalize_asset_symbol(hp.asset_symbol), hp.date) for hp in hist_prices}
        for hp in last_holding_prices_on_or_before(
            stock_syms,
            start,
            bond_symbols=kinds.bond_symbols,
            gap_symbols=kinds.gap_symbols,
        ):
            key = (normalize_asset_symbol(hp.asset_symbol), hp.date)
            if key not in seen:
                hist_prices.append(hp)
    price_dict: dict[str, dict[date, Decimal]] = {}
    price_ccy_dict: dict[str, dict[date, str]] = {}
    fx_pairs: set[tuple[str, str]] = set()
    for symbol in kinds.bond_symbols:
        fx_pairs.update((_norm_ccy(t.currency), disp_ccy) for t in by_symbol[symbol])
    for hp in hist_prices:
        k = normalize_asset_symbol(hp.asset_symbol)
        price_dict.setdefault(k, {})[hp.date] = Decimal(hp.close_price)
        price_ccy_dict.setdefault(k, {})[hp.date] = _norm_ccy(hp.currency)
        fx_pairs.add((_norm_ccy(hp.currency), disp_ccy))

    qty_dict: dict[str, dict[date, Decimal]] = {}
    for symbol, txns in by_symbol.items():
        timeline, _inv = build_split_adjusted_lot_snapshots(_to_fifo_dtos(txns))
        qty_dict[symbol] = timeline

    # MF NAV maps + unit timelines
    mf_schemes = sorted({normalize_scheme_code(txns[0].asset_symbol) for txns in by_mf.values()}) if by_mf else []
    hist_navs = list_mutual_fund_navs_for_schemes(mf_schemes, load_start, today) if mf_schemes else []
    if mf_schemes:
        seen_nav = {(normalize_scheme_code(r.asset_symbol), r.date) for r in hist_navs}
        for row in last_mutual_fund_navs_on_or_before(mf_schemes, start):
            key = (normalize_scheme_code(row.asset_symbol), row.date)
            if key not in seen_nav:
                hist_navs.append(row)
    nav_dict: dict[str, dict[date, Decimal]] = {}
    for row in hist_navs:
        scheme = normalize_scheme_code(row.asset_symbol)
        nav_dict.setdefault(scheme, {})[row.date] = Decimal(row.close_price)
        fx_pairs.add(("INR", disp_ccy))

    mf_units: dict[str, dict[date, Decimal]] = {}
    mf_scheme_by_key: dict[str, str] = {}
    for key, txns in by_mf.items():
        scheme = normalize_scheme_code(txns[0].asset_symbol)
        mf_scheme_by_key[key] = scheme
        mf_units[key] = replay_unit_timeline(mutual_fund_unit_events(txns))

    class_map = _current_class_map(
        [normalize_asset_symbol(s) for s in stock_syms] + mf_schemes,
        bond_symbols=set(kinds.bond_symbols),
    )

    pending_points = _pending_mutual_fund_purchase_points(scope, start, today)
    fx_pairs.update((p.currency, disp_ccy) for p in pending_points)
    from portfolios.pending_redemption_reporting import RedemptionValuations
    redemptions = RedemptionValuations(scope.portfolio_ids)
    fx_maps = load_fx_rate_maps(fx_pairs, load_start - timedelta(days=FX_LOOKBACK_DAYS), today)

    # Restrict cash/FD/bank maps to start..today
    cash_rows = build_cash_value_timeseries(scope, disp_ccy, start_date=start, end_date=today)
    broker_cash_by_date = _build_daily_value_map(cash_rows, "cash_value")
    fd_rows = (
        build_fd_value_timeseries(user, scope, display_currency=disp_ccy, start_date=start, end_date=today)
        if user
        else []
    )
    bank_rows = (
        build_bank_cash_value_timeseries(
            user, scope, display_currency=disp_ccy, start_date=start, end_date=today
        )
        if user
        else []
    )
    fd_by_date = _build_daily_value_map(fd_rows, "fd_value")
    bank_cash_by_date = _build_daily_value_map(bank_rows, "bank_cash_value")

    out_points: list[dict] = []
    missing_price_dates: dict[str, list[str]] = {}
    estimated_price_dates: dict[str, list[str]] = {}
    for sample_day in selected_dates:
        day = sample_day.isoformat()
        equity = Decimal("0")
        debt = Decimal("0")
        other = Decimal("0")
        incomplete = False
        fx_missing = False
        estimated_bonds = []

        for symbol, timeline in qty_dict.items():
            qty = _forward_fill_decimal(timeline, sample_day)
            if qty <= 0:
                continue
            sym_key = normalize_asset_symbol(symbol)
            price = _last_on_or_before_optional(price_dict.get(sym_key, {}), sample_day)
            price_ccy = _last_on_or_before_optional_str(price_ccy_dict.get(sym_key, {}), sample_day) or disp_ccy
            if price is None and sym_key in kinds.bond_symbols:
                estimate = bond_purchase_estimate(by_symbol[symbol], sample_day)
                if estimate is not None:
                    price, price_ccy = estimate
                    estimated_bonds.append(sym_key)
                    estimated_price_dates.setdefault(sym_key, []).append(day)
            if price is None:
                incomplete = True
                missing_price_dates.setdefault(sym_key, []).append(day)
                continue
            native = qty * price
            converted, fx_st = convert_amount_with_fill_from_maps(
                native, price_ccy, disp_ccy, sample_day, fx_maps
            )
            if converted is None:
                fx_missing = True
                continue
            bucket = class_map.get(sym_key, "Equity")
            if bucket == "Equity":
                equity += converted
            elif bucket == "Debt":
                debt += converted
            else:
                other += converted

        for key, timeline in mf_units.items():
            units = _forward_fill_decimal(timeline, sample_day)
            if units <= 0:
                continue
            scheme = mf_scheme_by_key[key]
            nav = _last_on_or_before_optional(nav_dict.get(scheme, {}), sample_day)
            if nav is None:
                incomplete = True
                missing_price_dates.setdefault(scheme, []).append(day)
                continue
            native = units * nav  # INR
            converted, fx_st = convert_amount_with_fill_from_maps(
                native, "INR", disp_ccy, sample_day, fx_maps
            )
            if converted is None:
                fx_missing = True
                continue
            bucket = class_map.get(scheme, "Other")
            if bucket == "Equity":
                equity += converted
            elif bucket == "Debt":
                debt += converted
            else:
                other += converted

        broker_cash = broker_cash_by_date.get(day, Decimal("0"))
        bank_cash = bank_cash_by_date.get(day, Decimal("0"))
        cash_val = broker_cash + bank_cash
        fd_val = fd_by_date.get(day, Decimal("0"))
        debt += fd_val

        pending_native = {}
        for point in pending_points:
            if point.date <= sample_day:
                pending_native[point.currency] = pending_native.get(point.currency, Decimal("0")) + point.amount
        pending_value = Decimal("0")
        for currency, amount in pending_native.items():
            if amount == 0:
                continue
            converted, _status = convert_amount_with_fill_from_maps(amount, currency, disp_ccy, sample_day, fx_maps)
            if converted is None:
                fx_missing = True
            else:
                pending_value += converted
        pending_report = redemptions.report(sample_day, disp_ccy)
        incomplete |= pending_report["unavailable"]
        if incomplete or fx_missing:
            point = _unavailable_point(
                day, reason="incomplete_valuation" if incomplete else "fx_unavailable",
            )
            if pending_report["unavailable"] or pending_value > 0:
                point["pending"] = {"value": None, "percentage": None}
                point["pending_valuation_status"] = pending_report["status"]
            out_points.append(point)
            continue

        total = equity + debt + cash_val + other + pending_value
        if total <= 0:
            out_points.append(
                _unavailable_point(day, reason="missing_or_nonpositive_total", total_value=float(total))
            )
            continue

        out_points.append(
            {
                "date": day,
                "status": "ok",
                "total_value": float(total),
                "equity": _bucket_payload(equity, total),
                "debt": _bucket_payload(debt, total),
                "cash": _bucket_payload(cash_val, total),
                "other": _bucket_payload(other, total),
                **({"estimated": True, "qualifier": BOND_PURCHASE_QUALIFIER,
                    "valuation_basis": "bond_purchase_price", "estimated_symbols": estimated_bonds,
                    "debt": {**_bucket_payload(debt, total), "estimated": True,
                             "qualifier": BOND_PURCHASE_QUALIFIER}} if estimated_bonds else {}),
                **({"pending": _bucket_payload(pending_value, total),
                    "pending_valuation_status": "estimated" if pending_value > Decimal(str(pending_report["value"] or 0)) else pending_report["status"]} if pending_value > 0 else {}),
            }
        )

    for symbol, days in sorted(estimated_price_dates.items()):
        warnings.append(
            f"Estimated bond value at fixed purchase price for {symbol}: "
            f"{days[0]} to {days[-1]} ({len(days)} allocation observations). "
            "Cached market prices take precedence when available."
        )
    if missing_price_dates:
        names = dict(Asset.objects.filter(symbol__in=missing_price_dates).values_list("symbol", "display_name"))
        for symbol, days in sorted(missing_price_dates.items()):
            name = names.get(symbol)
            label = f"{name} ({symbol})" if name else symbol
            warnings.append(
                f"Missing historical prices for {label}: {days[0]} to {days[-1]} "
                f"({len(days)} allocation observations). A held asset is unpriced, so these "
                "observations stay unavailable until its historical prices are cached."
            )

    return AllocationHistoryResult(
        currency=disp_ccy,
        range_code=range_code,
        points=out_points,
        warnings=warnings,
    )
