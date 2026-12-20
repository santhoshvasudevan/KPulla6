from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal, Optional

import pandas as pd

from cash.services import (
    cash_ledger_inception_date,
    merge_cash_into_value_timeseries,
    scope_has_cash_ledger_entries,
)
from finance.benchmarks import PerformancePoint, merge_performance_and_benchmarks
from finance.performance_range import resolve_performance_range_start
from finance.performance_stats import contributions_and_withdrawals_through
from finance.twror import compute_twror_series
from fx.lookup import (
    convert_amount_with_fill_from_maps,
    fx_request_cache,
    load_fx_rate_maps,
)
from market_data.models import BenchmarkIndexConfig
from market_data.price_repository import list_index_prices_in_range
from portfolios import dates as portfolio_dates
from portfolios.bond_valuation import bond_estimate_warnings
from portfolios.external_flows_service import (
    build_all_scope_external_flows,
    portfolio_external_flows,
    portfolio_external_flows_for_scope,
    portfolio_flows_known_on_date,
)
from portfolios.mf_valuation import (
    PROVISIONAL_SERIES_WARNING,
    PendingRedemptionInputs,
    provisional_series_warnings,
)
from portfolios.models import Portfolio
from portfolios.scope import ResolvedPortfolioScope
from portfolios.summary_service import (
    _aggregate_timeseries_lists,
    _data_load_start,
    build_all_scope_portfolio_value_timeseries,
    build_portfolio_value_timeseries,
    compute_scope_current_value,
    fifo_eligible_queryset,
    norm_display_currency,
    portfolio_base_currency,
    transactions_by_mf_holding,
    transactions_by_symbol,
)
from debt.fd_attributed_income import merge_fd_attributed_income_into_return_timeseries
from debt.portfolio_value import (
    merge_fd_bank_into_value_timeseries,
    value_timeseries_inception_date,
)
from transactions.models import Transaction as TransactionModel

RETURN_FLOWS_FX_WARNING = (
    "FX rates are missing for some external cash flows; returns may be incomplete."
)

MetricCode = Literal["value", "cumulative_return", "twror"]


class BenchmarkConfigError(Exception):
    pass


@dataclass(frozen=True)
class PerformanceListResult:
    points: list[dict]


@dataclass(frozen=True)
class PerformanceSeriesResult:
    points: list[PerformancePoint]
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PerformanceComparisonResult:
    metric: str
    series: list[dict]
    warnings: list[str]


def _align_terminal_value_with_summary(
    timeseries_full: list[dict],
    *,
    scope: ResolvedPortfolioScope,
    disp_ccy: str,
    today: date,
    user,
) -> None:
    """Ensure value metric terminal point matches shared Current Value.

    Finds an eligible non-gap point on ``today`` first so gap / missing-date /
    historical-only series do not trigger Current Value reads. Uses
    ``compute_scope_current_value`` (not full Summary). Gates on valuation FX
    only so missing Realized P/L income FX does not block alignment. Skips when
    the captured valuation date disagrees with ``today``.
    """
    if user is None or not timeseries_full:
        return
    # Only align the matched valuation date. Overwriting the latest historical
    # point when today is absent (e.g. settled FD series ending earlier) would
    # destroy valid prior-day values once valuation FX is correctly available.
    terminal_iso = today.isoformat()
    target = None
    for point in reversed(timeseries_full):
        if point["date"] == terminal_iso:
            if point.get("portfolio_value") is None:
                return
            target = point
            break
        if point["date"] < terminal_iso:
            return
    if target is None:
        return

    current = compute_scope_current_value(
        scope=scope,
        display_currency=disp_ccy,
        user=user,
    )
    if current.valuation_date != today:
        return
    if current.valuation_fx_status == "fx_unavailable":
        return
    target["portfolio_value"] = (
        None if current.current_value is None else float(current.current_value)
    )


def _single_portfolio_cash_aware_returns(scope: ResolvedPortfolioScope) -> bool:
    portfolio = Portfolio.objects.filter(pk=scope.portfolio_ids[0]).only(
        "cash_aware_enabled"
    ).first()
    return portfolio is not None and portfolio.cash_aware_enabled


def _convert_investment_ts_to_display(
    raw_ts: list[dict],
    *,
    portfolio_base: str,
    disp_ccy: str,
    emit_start: date | None,
) -> list[dict]:
    if not raw_ts or portfolio_base == disp_ccy:
        return raw_ts
    series_start = date.fromisoformat(raw_ts[0]["date"])
    end = date.fromisoformat(raw_ts[-1]["date"])
    fx_start = _data_load_start(emit_start or series_start, series_start)
    fx_maps = load_fx_rate_maps({(portfolio_base, disp_ccy)}, fx_start, end)
    converted: list[dict] = []
    for p in raw_ts:
        pp = dict(p)
        pt_date = date.fromisoformat(pp["date"])
        if pp.get("portfolio_value") is not None:
            cv, _ = convert_amount_with_fill_from_maps(
                Decimal(str(pp["portfolio_value"])),
                portfolio_base,
                disp_ccy,
                pt_date,
                fx_maps,
            )
            pp["portfolio_value"] = float(cv) if cv is not None else None
        converted.append(pp)
    return converted


def _apply_fd_bank_to_return_timeseries(
    timeseries: list[dict],
    *,
    user,
    scope: ResolvedPortfolioScope,
    disp_ccy: str,
    today: date,
    emit_start: date | None,
    include_fd: bool = True,
    include_bank: bool = True,
    cash_inputs=None,
) -> tuple[list[dict], list[str]]:
    if user is None or (not include_fd and not include_bank):
        return timeseries, []
    fd_bank_start = value_timeseries_inception_date(
        user, scope, today=today, cash_inputs=cash_inputs
    )
    if not timeseries and not fd_bank_start:
        return timeseries, []
    if timeseries:
        ts_start = date.fromisoformat(timeseries[0]["date"])
        ts_end = date.fromisoformat(timeseries[-1]["date"])
        loop_start = min(ts_start, fd_bank_start) if fd_bank_start else ts_start
    else:
        ts_end = today
        loop_start = emit_start if emit_start is not None else (fd_bank_start or today)
    return merge_fd_bank_into_value_timeseries(
        timeseries,
        user=user,
        scope=scope,
        display_currency=disp_ccy,
        start_date=loop_start,
        end_date=ts_end,
        include_fd=include_fd,
        include_bank=include_bank,
        cash_inputs=cash_inputs,
    )


def _apply_fd_attributed_income_to_return_timeseries(
    timeseries: list[dict],
    warnings: list[str],
    *,
    user,
    scope: ResolvedPortfolioScope,
    disp_ccy: str,
    emit_start: date | None,
    today: date,
) -> tuple[list[dict], list[str]]:
    """FD-PERF-2: cumulative attributed payout income for return metrics only."""
    if user is None:
        return timeseries, warnings
    if timeseries:
        loop_start = date.fromisoformat(timeseries[0]["date"])
        loop_end = date.fromisoformat(timeseries[-1]["date"])
        if emit_start is not None:
            loop_start = min(loop_start, emit_start)
    else:
        loop_start = emit_start or today
        loop_end = today
    merged, attr_warnings = merge_fd_attributed_income_into_return_timeseries(
        timeseries,
        user=user,
        scope=scope,
        display_currency=disp_ccy,
        start_date=loop_start,
        end_date=loop_end,
    )
    return merged, warnings + attr_warnings


def build_return_value_timeseries(
    *,
    scope: ResolvedPortfolioScope,
    all_txns: list[TransactionModel],
    by_symbol: dict,
    by_mf: dict,
    disp_ccy: str,
    emit_start: date | None,
    today: date,
    user=None,
    pending_redemptions: PendingRedemptionInputs | None = None,
    cash_inputs=None,
) -> tuple[list[dict], list[str]]:
    """
    Daily portfolio values for TWROR / cumulative_return.

    Cash-aware portfolios: investment + cash (display currency).
    Legacy portfolios: investment-only (unchanged).
    All Portfolios: per-portfolio rules, then summed in display currency.
    """
    warnings: list[str] = []

    ledger_entries = None if cash_inputs is None else cash_inputs.ledger_entries
    if scope.kind == "all_active":
        portfolios = (
            cash_inputs.portfolios_by_id
            if cash_inputs is not None
            else {
                p.id: p
                for p in Portfolio.objects.filter(pk__in=scope.portfolio_ids).only(
                    "id", "cash_aware_enabled"
                )
            }
        )
        child_series: list[list[dict]] = []
        for portfolio_id in scope.portfolio_ids:
            portfolio = portfolios.get(portfolio_id)
            if portfolio is None:
                continue
            child_scope = ResolvedPortfolioScope(
                kind="single", portfolio_ids=[portfolio_id]
            )
            if cash_inputs is not None:
                child_txns = cash_inputs.transactions_for_scope(child_scope)
                queryset = child_txns
            else:
                queryset = fifo_eligible_queryset(child_scope.portfolio_ids)
                child_txns = list(queryset)
            if portfolio.cash_aware_enabled:
                if child_txns:
                    raw_ts = build_portfolio_value_timeseries(
                        child_txns,
                        transactions_by_symbol(queryset),
                        transactions_by_mf_holding(queryset),
                        emit_start_date=emit_start,
                        pending_redemptions=pending_redemptions,
                    )
                else:
                    raw_ts = []
                if child_txns:
                    raw_ts = _convert_investment_ts_to_display(
                        raw_ts,
                        portfolio_base=portfolio_base_currency(child_txns),
                        disp_ccy=disp_ccy,
                        emit_start=emit_start,
                    )
                cash_start = (
                    cash_ledger_inception_date(
                        child_scope, ledger_entries=ledger_entries
                    )
                    or today
                )
                loop_start = emit_start if emit_start is not None else cash_start
                merged, cash_warnings = merge_cash_into_value_timeseries(
                    raw_ts,
                    scope=child_scope,
                    display_currency=disp_ccy,
                    start_date=loop_start,
                    end_date=today,
                    ledger_entries=ledger_entries,
                )
                warnings.extend(cash_warnings)
                merged, fb_warnings = _apply_fd_bank_to_return_timeseries(
                    merged,
                    user=user,
                    scope=child_scope,
                    disp_ccy=disp_ccy,
                    today=today,
                    emit_start=emit_start,
                    include_fd=True,
                    include_bank=False,
                    cash_inputs=cash_inputs,
                )
                warnings.extend(fb_warnings)
                child_series.append(merged)
                continue

            if not child_txns:
                merged, fb_warnings = _apply_fd_bank_to_return_timeseries(
                    [],
                    user=user,
                    scope=child_scope,
                    disp_ccy=disp_ccy,
                    today=today,
                    emit_start=emit_start,
                    include_fd=True,
                    include_bank=False,
                    cash_inputs=cash_inputs,
                )
                if merged:
                    warnings.extend(fb_warnings)
                    child_series.append(merged)
                continue

            portfolio_base = portfolio_base_currency(child_txns)
            raw_ts = build_portfolio_value_timeseries(
                child_txns,
                transactions_by_symbol(queryset),
                transactions_by_mf_holding(queryset),
                emit_start_date=emit_start,
                pending_redemptions=pending_redemptions,
            )
            if not raw_ts:
                continue
            converted = _convert_investment_ts_to_display(
                raw_ts,
                portfolio_base=portfolio_base,
                disp_ccy=disp_ccy,
                emit_start=emit_start,
            )
            merged, fb_warnings = _apply_fd_bank_to_return_timeseries(
                converted,
                user=user,
                scope=child_scope,
                disp_ccy=disp_ccy,
                today=today,
                emit_start=emit_start,
                include_fd=True,
                include_bank=False,
                cash_inputs=cash_inputs,
            )
            warnings.extend(fb_warnings)
            child_series.append(merged)
        aggregated, agg_warnings = _aggregate_timeseries_lists(child_series), warnings
        merged, bank_warnings = _apply_fd_bank_to_return_timeseries(
            aggregated,
            user=user,
            scope=scope,
            disp_ccy=disp_ccy,
            today=today,
            emit_start=emit_start,
            include_fd=False,
            include_bank=True,
            cash_inputs=cash_inputs,
        )
        merged, warnings = _apply_fd_attributed_income_to_return_timeseries(
            merged,
            agg_warnings + bank_warnings,
            user=user,
            scope=scope,
            disp_ccy=disp_ccy,
            emit_start=emit_start,
            today=today,
        )
        return merged, warnings

    if cash_inputs is not None:
        portfolio = cash_inputs.portfolios_by_id.get(scope.portfolio_ids[0])
    else:
        portfolio = Portfolio.objects.filter(pk=scope.portfolio_ids[0]).first()
    if portfolio is None:
        return [], warnings

    if portfolio.cash_aware_enabled:
        if all_txns:
            raw_ts = build_portfolio_value_timeseries(
                all_txns,
                by_symbol,
                by_mf,
                emit_start_date=emit_start,
                pending_redemptions=pending_redemptions,
            )
        else:
            raw_ts = []
        if all_txns:
            raw_ts = _convert_investment_ts_to_display(
                raw_ts,
                portfolio_base=portfolio_base_currency(all_txns),
                disp_ccy=disp_ccy,
                emit_start=emit_start,
            )
        cash_start = (
            cash_ledger_inception_date(scope, ledger_entries=ledger_entries) or today
        )
        loop_start = emit_start if emit_start is not None else cash_start
        merged, cash_warnings = merge_cash_into_value_timeseries(
            raw_ts,
            scope=scope,
            display_currency=disp_ccy,
            start_date=loop_start,
            end_date=today,
            ledger_entries=ledger_entries,
        )
        warnings.extend(cash_warnings)
        merged, fb_warnings = _apply_fd_bank_to_return_timeseries(
            merged,
            user=user,
            scope=scope,
            disp_ccy=disp_ccy,
            today=today,
            emit_start=emit_start,
            cash_inputs=cash_inputs,
        )
        warnings.extend(fb_warnings)
        merged, warnings = _apply_fd_attributed_income_to_return_timeseries(
            merged,
            warnings,
            user=user,
            scope=scope,
            disp_ccy=disp_ccy,
            emit_start=emit_start,
            today=today,
        )
        return merged, warnings

    if not all_txns:
        merged, fb_warnings = _apply_fd_bank_to_return_timeseries(
            [],
            user=user,
            scope=scope,
            disp_ccy=disp_ccy,
            today=today,
            emit_start=emit_start,
            cash_inputs=cash_inputs,
        )
        merged, warnings = _apply_fd_attributed_income_to_return_timeseries(
            merged,
            warnings + fb_warnings,
            user=user,
            scope=scope,
            disp_ccy=disp_ccy,
            emit_start=emit_start,
            today=today,
        )
        return merged, warnings

    raw_ts = build_portfolio_value_timeseries(
        all_txns,
        by_symbol,
        by_mf,
        emit_start_date=emit_start,
        pending_redemptions=pending_redemptions,
    )
    portfolio_base = portfolio_base_currency(all_txns)
    converted = _convert_investment_ts_to_display(
        raw_ts,
        portfolio_base=portfolio_base,
        disp_ccy=disp_ccy,
        emit_start=emit_start,
    )
    merged, fb_warnings = _apply_fd_bank_to_return_timeseries(
        converted,
        user=user,
        scope=scope,
        disp_ccy=disp_ccy,
        today=today,
        emit_start=emit_start,
        cash_inputs=cash_inputs,
    )
    merged, warnings = _apply_fd_attributed_income_to_return_timeseries(
        merged,
        warnings + fb_warnings,
        user=user,
        scope=scope,
        disp_ccy=disp_ccy,
        emit_start=emit_start,
        today=today,
    )
    return merged, warnings


def _to_response_point(pt: PerformancePoint, *, label: str | None = None) -> dict:
    row: dict = {
        "date": pt.date,
        "value": pt.value,
        "metric": pt.metric,
        "label": label,
    }
    if pt.currency is not None:
        row["currency"] = pt.currency
    if pt.pending_valuation_status is not None:
        row["pending_valuation_status"] = pt.pending_valuation_status
    return row


def _get_benchmark_config(symbol: str) -> BenchmarkIndexConfig | None:
    sym = (symbol or "").strip().upper()
    if not sym:
        return None
    return (
        BenchmarkIndexConfig.objects.filter(symbol__iexact=sym, enabled=True).first()
    )


def _load_benchmark_series(symbol: str, start: date, end: date) -> pd.Series | None:
    rows = list_index_prices_in_range(symbol, start, end)
    if not rows:
        return None
    idx = pd.to_datetime([r.date for r in rows])
    return pd.Series([float(r.close_price) for r in rows], index=idx)


def _cumulative_return_points(
    timeseries_full: list[dict],
    flows_by_date: dict[date, Decimal],
    flows_unknown_from: Optional[date],
    *,
    range_start_iso: str,
    metric_currency: str,
) -> list[PerformancePoint]:
    out: list[PerformancePoint] = []
    for p in timeseries_full:
        d = date.fromisoformat(p["date"])
        if p["date"] < range_start_iso:
            continue
        pv = p.get("portfolio_value")
        if pv is None or not portfolio_flows_known_on_date(flows_unknown_from, d):
            out.append(
                PerformancePoint(
                    date=p["date"],
                    value=None,
                    metric="cumulative_return",
                    currency=metric_currency,
                )
            )
            continue
        contrib, withdraw = contributions_and_withdrawals_through(flows_by_date, d)
        if contrib <= 0:
            out.append(
                PerformancePoint(
                    date=p["date"],
                    value=None,
                    metric="cumulative_return",
                    currency=metric_currency,
                )
            )
            continue
        val = ((Decimal(str(pv)) + withdraw - contrib) / contrib) * Decimal("100")
        out.append(
            PerformancePoint(
                date=p["date"],
                value=float(val),
                metric="cumulative_return",
                currency=metric_currency,
            )
        )
    return out


def _merge_fd_bank_for_value_series(
    timeseries_full: list[dict],
    *,
    user,
    scope: ResolvedPortfolioScope,
    disp_ccy: str,
    start_date: date,
    end_date: date,
) -> tuple[list[dict], list[str]]:
    """FD-ACC-8B: add FD principal and included bank cash to value metric only."""
    return merge_fd_bank_into_value_timeseries(
        timeseries_full,
        user=user,
        scope=scope,
        display_currency=disp_ccy,
        start_date=start_date,
        end_date=end_date,
    )


def _build_portfolio_performance(
    *,
    scope: ResolvedPortfolioScope,
    metric: MetricCode,
    range_code: str,
    display_currency: str,
    today: date | None = None,
    user=None,
) -> PerformanceSeriesResult:
    today = today or portfolio_dates.current_date()
    queryset = fifo_eligible_queryset(scope.portfolio_ids)
    all_txns = list(queryset)
    disp_ccy = norm_display_currency(display_currency)
    use_all_scope_display = scope.kind == "all_active"

    if not all_txns:
        has_cash = scope_has_cash_ledger_entries(scope)
        cash_aware_only = (
            scope.kind == "all_active" or _single_portfolio_cash_aware_returns(scope)
        )
        if metric == "value":
            fd_bank_start = value_timeseries_inception_date(user, scope, today=today) if user else None
            cash_inception = cash_ledger_inception_date(scope) or today
            inception_candidates = [today]
            if fd_bank_start:
                inception_candidates.append(fd_bank_start)
            if has_cash:
                inception_candidates.append(cash_inception)
            series_inception = min(inception_candidates)
            range_start = resolve_performance_range_start(
                range_code, today, series_inception
            )
            emit_start = None if range_code == "ALL" else range_start
            loop_start = emit_start if emit_start is not None else series_inception
            timeseries_full, value_warnings = merge_cash_into_value_timeseries(
                [],
                scope=scope,
                display_currency=disp_ccy,
                start_date=loop_start,
                end_date=today,
            )
            timeseries_full, fb_warnings = _merge_fd_bank_for_value_series(
                timeseries_full,
                user=user,
                scope=scope,
                disp_ccy=disp_ccy,
                start_date=loop_start,
                end_date=today,
            )
            value_warnings = list(value_warnings) + list(fb_warnings)
            if not timeseries_full:
                return PerformanceSeriesResult(points=[])
            _align_terminal_value_with_summary(
                timeseries_full,
                scope=scope,
                disp_ccy=disp_ccy,
                today=today,
                user=user,
            )
            range_start_iso = range_start.isoformat()
            out: list[PerformancePoint] = []
            for p in timeseries_full:
                if p["date"] < range_start_iso:
                    continue
                pv = p.get("portfolio_value")
                out.append(
                    PerformancePoint(
                        date=p["date"],
                        value=float(pv) if pv is not None else None,
                        metric="value",
                        currency=disp_ccy,
                    )
                )
            return PerformanceSeriesResult(points=out, warnings=value_warnings)
        if metric in {"twror", "cumulative_return"}:
            fd_bank_start = (
                value_timeseries_inception_date(user, scope, today=today) if user else None
            )
            cash_inception = cash_ledger_inception_date(scope) or today
            inception_candidates = [today]
            if fd_bank_start:
                inception_candidates.append(fd_bank_start)
            if has_cash:
                inception_candidates.append(cash_inception)
            series_inception = min(inception_candidates)
            if not (has_cash and cash_aware_only) and not fd_bank_start:
                return PerformanceSeriesResult(points=[])
            range_start = resolve_performance_range_start(
                range_code, today, series_inception
            )
            emit_start = None if range_code == "ALL" else range_start
            timeseries_full, return_warnings = build_return_value_timeseries(
                scope=scope,
                all_txns=all_txns,
                by_symbol={},
                by_mf={},
                disp_ccy=disp_ccy,
                emit_start=emit_start,
                today=today,
                user=user,
            )
            if not timeseries_full:
                return PerformanceSeriesResult(points=[], warnings=return_warnings)
            range_start_iso = range_start.isoformat()
            if use_all_scope_display:
                flows_by_date, flows_unknown_from = build_all_scope_external_flows(
                    scope, disp_ccy, user=user
                )
            else:
                flows_by_date, flows_unknown_from = portfolio_external_flows_for_scope(
                    scope,
                    all_txns=all_txns,
                    calculation_currency=disp_ccy,
                    user=user,
                )
            metric_warnings = list(return_warnings)
            if flows_unknown_from is not None:
                from debt.cash_ledger_flows import unresolved_savings_funding_from, SAVINGS_PROVENANCE_WARNING
                metric_warnings.append(SAVINGS_PROVENANCE_WARNING if unresolved_savings_funding_from(user, scope) is not None else RETURN_FLOWS_FX_WARNING)
            if metric == "cumulative_return":
                out = _cumulative_return_points(
                    timeseries_full,
                    flows_by_date,
                    flows_unknown_from,
                    range_start_iso=range_start_iso,
                    metric_currency=disp_ccy,
                )
                return PerformanceSeriesResult(points=out, warnings=metric_warnings)
            ts_use = (
                timeseries_full
                if range_code == "ALL"
                else [p for p in timeseries_full if p["date"] >= range_start_iso]
            )
            twror_pts = compute_twror_series(
                ts_use, flows_by_date, flows_unknown_from=flows_unknown_from
            )
            return PerformanceSeriesResult(
                points=[
                    PerformancePoint(
                        date=p.date.isoformat(),
                        value=float(p.value) if p.value is not None else None,
                        metric="twror",
                        currency=disp_ccy,
                    )
                    for p in twror_pts
                ],
                warnings=metric_warnings,
            )
        return PerformanceSeriesResult(points=[])

    by_symbol = transactions_by_symbol(queryset)
    by_mf = transactions_by_mf_holding(queryset)
    base_currency = portfolio_base_currency(all_txns)

    inception = min(t.date for t in all_txns)
    fd_bank_start = (
        value_timeseries_inception_date(user, scope, today=today) if user else None
    )
    series_inception = min(inception, fd_bank_start) if fd_bank_start else inception
    if scope.kind == "all_active" or _single_portfolio_cash_aware_returns(scope):
        cash_start = cash_ledger_inception_date(scope)
        if cash_start:
            series_inception = min(series_inception, cash_start)
    range_start = resolve_performance_range_start(range_code, today, series_inception)
    range_start_iso = range_start.isoformat()
    emit_start = None if range_code == "ALL" else range_start
    emit_start_iso = None if emit_start is None else range_start_iso
    value_warnings: list[str] = []

    if use_all_scope_display:
        inv_ts = build_all_scope_portfolio_value_timeseries(
            scope, disp_ccy, emit_start_date=emit_start
        )
    else:
        inv_ts = build_portfolio_value_timeseries(
            all_txns, by_symbol, by_mf, emit_start_date=emit_start
        )

    if metric == "value":
        if not use_all_scope_display:
            inv_ts = _convert_investment_ts_to_display(
                inv_ts,
                portfolio_base=base_currency,
                disp_ccy=disp_ccy,
                emit_start=emit_start,
            )
        if inv_ts:
            ts_start = date.fromisoformat(inv_ts[0]["date"])
            ts_end = date.fromisoformat(inv_ts[-1]["date"])
            loop_start = min(ts_start, fd_bank_start) if fd_bank_start else ts_start
            cash_start = cash_ledger_inception_date(scope)
            if cash_start and range_code == "ALL":
                loop_start = min(loop_start, cash_start)
            timeseries_full, value_warnings = merge_cash_into_value_timeseries(
                inv_ts,
                scope=scope,
                display_currency=disp_ccy,
                start_date=loop_start,
                end_date=ts_end,
            )
        else:
            cash_start = cash_ledger_inception_date(scope) or today
            loop_start_candidates = [cash_start]
            if fd_bank_start:
                loop_start_candidates.append(fd_bank_start)
            loop_start = min(loop_start_candidates)
            if emit_start is not None:
                loop_start = min(loop_start, emit_start)
            timeseries_full, value_warnings = merge_cash_into_value_timeseries(
                [],
                scope=scope,
                display_currency=disp_ccy,
                start_date=loop_start,
                end_date=today,
            )
        ts_end = (
            date.fromisoformat(timeseries_full[-1]["date"])
            if timeseries_full
            else today
        )
        ts_start = (
            date.fromisoformat(timeseries_full[0]["date"]) if timeseries_full else loop_start
        )
        timeseries_full, fb_warnings = _merge_fd_bank_for_value_series(
            timeseries_full,
            user=user,
            scope=scope,
            disp_ccy=disp_ccy,
            start_date=ts_start,
            end_date=ts_end,
        )
        value_warnings = list(value_warnings) + list(fb_warnings)
        if not timeseries_full:
            return PerformanceSeriesResult(points=[])

        _align_terminal_value_with_summary(
            timeseries_full,
            scope=scope,
            disp_ccy=disp_ccy,
            today=today,
            user=user,
        )

        out: list[PerformancePoint] = []
        for p in timeseries_full:
            if range_code != "ALL" and p["date"] < range_start_iso:
                continue
            pv = p.get("portfolio_value")
            if pv is None:
                out.append(
                    PerformancePoint(
                        date=p["date"], value=None, metric="value", currency=disp_ccy
                    )
                )
                continue
            out.append(
                PerformancePoint(
                    date=p["date"], value=float(pv), metric="value", currency=disp_ccy
                )
            )
        value_warnings += provisional_series_warnings(timeseries_full, start_iso=emit_start_iso)
        value_warnings += bond_estimate_warnings(timeseries_full, start_iso=emit_start_iso)
        return PerformanceSeriesResult(points=out, warnings=value_warnings)

    timeseries_full, return_warnings = build_return_value_timeseries(
        scope=scope,
        all_txns=all_txns,
        by_symbol=by_symbol,
        by_mf=by_mf,
        disp_ccy=disp_ccy,
        emit_start=emit_start,
        today=today,
        user=user,
    )
    if not timeseries_full:
        return PerformanceSeriesResult(points=[], warnings=return_warnings)

    cash_aware_returns = (
        scope.kind == "all_active"
        or _single_portfolio_cash_aware_returns(scope)
    )
    has_fd_bank_wealth = (
        user is not None
        and value_timeseries_inception_date(user, scope, today=today) is not None
    )
    if use_all_scope_display or cash_aware_returns or has_fd_bank_wealth:
        flows_by_date, flows_unknown_from = build_all_scope_external_flows(
            scope, disp_ccy, user=user
        ) if use_all_scope_display else portfolio_external_flows_for_scope(
            scope, all_txns=all_txns, calculation_currency=disp_ccy, user=user
        )
        metric_currency = disp_ccy
    else:
        flows_by_date, flows_unknown_from = portfolio_external_flows_for_scope(
            scope, all_txns=all_txns, calculation_currency=base_currency, user=user
        )
        metric_currency = base_currency

    metric_warnings = list(return_warnings)
    if flows_unknown_from is not None:
        from debt.cash_ledger_flows import unresolved_savings_funding_from, SAVINGS_PROVENANCE_WARNING
        metric_warnings.append(SAVINGS_PROVENANCE_WARNING if unresolved_savings_funding_from(user, scope) is not None else RETURN_FLOWS_FX_WARNING)
    metric_warnings += provisional_series_warnings(timeseries_full, start_iso=emit_start_iso)
    metric_warnings += bond_estimate_warnings(timeseries_full, start_iso=emit_start_iso)

    if metric == "cumulative_return":
        return PerformanceSeriesResult(
            points=_cumulative_return_points(
                timeseries_full,
                flows_by_date,
                flows_unknown_from,
                range_start_iso=range_start_iso,
                metric_currency=metric_currency,
            ),
            warnings=metric_warnings,
        )

    ts_use = timeseries_full if range_code == "ALL" else [
        p for p in timeseries_full if p["date"] >= range_start_iso
    ]

    twror_pts = compute_twror_series(
        ts_use, flows_by_date, flows_unknown_from=flows_unknown_from
    )
    return PerformanceSeriesResult(
        points=[
            PerformancePoint(
                date=p.date.isoformat(),
                value=float(p.value) if p.value is not None else None,
                metric="twror",
                currency=metric_currency,
            )
            for p in twror_pts
        ],
        warnings=metric_warnings,
    )


def build_portfolio_performance(**kwargs):
    from dataclasses import replace
    from portfolios.pending_redemption_reporting import RedemptionValuations

    with fx_request_cache():
        result = _build_portfolio_performance(**kwargs)
        redemptions = RedemptionValuations(kwargs["scope"].portfolio_ids)
        if not redemptions.rows:
            return result
        points = []
        warnings = list(result.warnings)
        pending_reports = redemptions.reports(
            (date.fromisoformat(point.date) for point in result.points),
            kwargs.get("display_currency") or "EUR",
        )
        for point in result.points:
            day = date.fromisoformat(point.date)
            pending = pending_reports[day]
            unverified = redemptions.has_unverified(day)
            status = (
                pending["status"]
                if pending["items"]
                else "partial"
                if unverified
                else None
            )
            value = point.value
            if pending["unavailable"] or (
                kwargs["metric"] != "value" and unverified
            ):
                value = None
            points.append(
                replace(point, value=value, pending_valuation_status=status)
            )
        if any(p.pending_valuation_status for p in points):
            warnings.append(
                "Pending redemption receivable values are qualified; unsupported returns remain unavailable."
            )
        return replace(
            result, points=points, warnings=list(dict.fromkeys(warnings))
        )


def build_portfolio_performance_with_benchmarks(
    *,
    scope: ResolvedPortfolioScope,
    metric: Literal["cumulative_return", "twror"],
    benchmark_symbol: str,
    range_code: str,
    display_currency: str,
    today: date | None = None,
    user=None,
) -> PerformanceComparisonResult:
    cfg = _get_benchmark_config(benchmark_symbol)
    if not cfg:
        raise BenchmarkConfigError(
            f"Unknown or disabled benchmark symbol: {benchmark_symbol!r}"
        )

    result = build_portfolio_performance(
        scope=scope,
        metric=metric,
        range_code=range_code,
        display_currency=display_currency,
        today=today,
        user=user,
    )
    pts = result.points

    if not pts:
        raw = merge_performance_and_benchmarks(
            pts,
            metric,
            benchmark_symbol,
            benchmark_display_name=cfg.display_name,
            benchmark_price_series=None,
        )
        return PerformanceComparisonResult(
            metric=raw["metric"],
            series=raw["series"],
            warnings=raw["warnings"],
        )

    dates = [date.fromisoformat(p.date) for p in pts]
    bench_series = _load_benchmark_series(cfg.symbol, min(dates), max(dates))
    raw = merge_performance_and_benchmarks(
        pts,
        metric,
        cfg.symbol,
        benchmark_display_name=cfg.display_name,
        benchmark_price_series=bench_series,
    )
    quality = [w for w in result.warnings if w == PROVISIONAL_SERIES_WARNING or "redemption receivable" in w]
    return PerformanceComparisonResult(
        metric=raw["metric"],
        series=raw["series"],
        warnings=list(dict.fromkeys(list(raw["warnings"]) + quality)),
    )


def performance_list_payload(points: list[PerformancePoint]) -> list[dict]:
    return [_to_response_point(p) for p in points]
