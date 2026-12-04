from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import calendar

from cash.services import build_cash_value_timeseries
from debt.portfolio_value import (
    build_bank_cash_value_timeseries,
    build_fd_value_timeseries,
)
from finance.performance_range import resolve_performance_range_start
from portfolios import dates as portfolio_dates
from portfolios.performance_service import build_portfolio_performance
from portfolios.scope import ResolvedPortfolioScope
from portfolios.summary_service import build_portfolio_summary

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


def _sample_dates(series_dates: list[date], *, range_code: str, today: date) -> set[date]:
    if range_code in SHORT_RANGES:
        return set(series_dates)
    selected: set[date] = set()
    for d in series_dates:
        if _month_end_or_today(d, today):
            selected.add(d)
    return selected


def _build_daily_value_map(rows: list[dict], key: str) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for row in rows:
        out[row["date"]] = Decimal(str(row.get(key) or 0))
    return out


def build_allocation_history(
    *,
    scope: ResolvedPortfolioScope,
    range_code: str,
    display_currency: str,
    user,
) -> AllocationHistoryResult:
    today = portfolio_dates.current_date()
    value_result = build_portfolio_performance(
        scope=scope,
        metric="value",
        range_code="ALL",
        display_currency=display_currency,
        user=user,
    )
    points_all = value_result.points
    if not points_all:
        return AllocationHistoryResult(
            currency=display_currency,
            range_code=range_code,
            points=[],
            warnings=[],
        )

    start = resolve_performance_range_start(
        range_code,
        today,
        date.fromisoformat(points_all[0].date),
    )
    raw_points = [p for p in points_all if date.fromisoformat(p.date) >= start]
    dates = [date.fromisoformat(p.date) for p in raw_points]
    selected_dates = _sample_dates(dates, range_code=range_code, today=today)

    summary = build_portfolio_summary(
        scope=scope,
        include_timeseries=False,
        display_currency=display_currency,
        user=user,
    )
    bucket_rows = (summary.allocation_buckets or {}).get("buckets", [])
    bucket_map = {row["label"]: Decimal(str(row.get("value") or 0)) for row in bucket_rows}
    current_fd = bucket_map.get("Debt", Decimal("0"))
    current_cash = bucket_map.get("Cash / Bank Cash", Decimal("0"))
    current_other = bucket_map.get("Other", Decimal("0"))
    current_equity = bucket_map.get("Equity", Decimal("0"))
    non_cash_total = current_equity + current_fd + current_other
    if non_cash_total > 0:
        equity_ratio = current_equity / non_cash_total
        other_ratio = current_other / non_cash_total
    else:
        equity_ratio = Decimal("1")
        other_ratio = Decimal("0")

    cash_rows = build_cash_value_timeseries(
        scope, display_currency, start_date=start, end_date=today
    )
    broker_cash_by_date = _build_daily_value_map(cash_rows, "cash_value")
    fd_rows = build_fd_value_timeseries(
        user, scope, display_currency=display_currency, start_date=start, end_date=today
    ) if user else []
    bank_rows = build_bank_cash_value_timeseries(
        user, scope, display_currency=display_currency, start_date=start, end_date=today
    ) if user else []
    fd_by_date = _build_daily_value_map(fd_rows, "fd_value")
    bank_cash_by_date = _build_daily_value_map(bank_rows, "bank_cash_value")

    warnings = list(dict.fromkeys(value_result.warnings))
    warnings.append("Allocation history is restated using current classification and inclusion policy.")

    out_points: list[dict] = []
    for p in raw_points:
        d = date.fromisoformat(p.date)
        if d not in selected_dates:
            continue
        total_val = None if p.value is None else Decimal(str(p.value))
        day = p.date
        broker_cash = broker_cash_by_date.get(day, Decimal("0"))
        bank_cash = bank_cash_by_date.get(day, Decimal("0"))
        cash_val = broker_cash + bank_cash
        fd_val = fd_by_date.get(day, Decimal("0"))

        if total_val is None or total_val <= 0:
            out_points.append(
                {
                    "date": day,
                    "status": "unavailable",
                    "reason": "missing_or_nonpositive_total",
                    "total_value": None if total_val is None else float(total_val),
                    "equity": None,
                    "debt": None,
                    "cash": None,
                    "other": None,
                }
            )
            continue

        remaining = total_val - cash_val - fd_val
        if remaining < 0:
            remaining = Decimal("0")
        equity_val = remaining * equity_ratio
        other_val = remaining * other_ratio
        debt_val = fd_val + (remaining - equity_val - other_val)
        buckets = {
            "equity": equity_val,
            "debt": debt_val,
            "cash": cash_val,
            "other": other_val,
        }
        out_points.append(
            {
                "date": day,
                "status": "ok",
                "total_value": float(total_val),
                "equity": {"value": float(buckets["equity"]), "percentage": float((buckets["equity"] / total_val) * Decimal("100"))},
                "debt": {"value": float(buckets["debt"]), "percentage": float((buckets["debt"] / total_val) * Decimal("100"))},
                "cash": {"value": float(buckets["cash"]), "percentage": float((buckets["cash"] / total_val) * Decimal("100"))},
                "other": {"value": float(buckets["other"]), "percentage": float((buckets["other"] / total_val) * Decimal("100"))},
            }
        )

    return AllocationHistoryResult(
        currency=display_currency,
        range_code=range_code,
        points=out_points,
        warnings=warnings,
    )
