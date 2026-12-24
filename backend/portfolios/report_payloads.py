"""Shared Summary and Value History response payloads.

Independent GET handlers and the saved Dashboard pair builder use these
helpers so a published pair matches the existing calculator contracts.
"""

from __future__ import annotations

from datetime import date

from cash.overview_service import scoped_cash_accounts
from cash.services import cash_ledger_inception_date, scope_has_cash_ledger_entries
from debt.portfolio_value import value_timeseries_inception_date
from finance.performance_range import resolve_performance_range_start
from portfolios import dates as portfolio_dates
from portfolios.models import Portfolio
from analytics.services import build_portfolio_performance_metrics
from portfolios.allocation_history_service import build_allocation_history
from portfolios.net_contributions_service import build_net_contributions_report
from portfolios.performance_service import (
    build_portfolio_performance,
    performance_list_payload,
)
from portfolios.reconciliation_service import build_reconciliation_report
from portfolios.scope import ResolvedPortfolioScope
from portfolios.summary_service import build_portfolio_summary, fifo_eligible_queryset
from settings_app.models import AppSettings


def _single_portfolio_cash_aware(scope: ResolvedPortfolioScope) -> bool:
    if scope.kind != "single" or not scope.portfolio_ids:
        return False
    portfolio = Portfolio.objects.filter(pk=scope.portfolio_ids[0]).only(
        "cash_aware_enabled"
    ).first()
    return portfolio is not None and portfolio.cash_aware_enabled


def nominal_value_history_range(
    *,
    user,
    scope: ResolvedPortfolioScope,
    range_code: str,
    today: date,
) -> tuple[date, date]:
    """Nominal chart window from the independent Value History range helper.

    The stored start is the helper's clamped window. Actual series coverage can
    be shorter when the first valued point is after that start.
    """
    all_txns = list(fifo_eligible_queryset(scope.portfolio_ids))
    fd_bank_start = (
        value_timeseries_inception_date(user, scope, today=today) if user else None
    )
    if not all_txns:
        cash_inception = cash_ledger_inception_date(scope) or today
        inception_candidates = [today]
        if fd_bank_start:
            inception_candidates.append(fd_bank_start)
        if scope_has_cash_ledger_entries(scope):
            inception_candidates.append(cash_inception)
        series_inception = min(inception_candidates)
    else:
        series_inception = min(txn.date for txn in all_txns)
        if fd_bank_start:
            series_inception = min(series_inception, fd_bank_start)
        if scope.kind == "all_active" or _single_portfolio_cash_aware(scope):
            cash_start = cash_ledger_inception_date(scope)
            if cash_start:
                series_inception = min(series_inception, cash_start)
    range_start = resolve_performance_range_start(range_code, today, series_inception)
    return range_start, today


def build_summary_payload(
    *,
    user,
    scope: ResolvedPortfolioScope,
    display_currency: str,
    include_timeseries: bool,
) -> dict:
    result = build_portfolio_summary(
        scope=scope,
        include_timeseries=include_timeseries,
        display_currency=display_currency,
        user=user,
    )
    last_sync = AppSettings.objects.values_list("last_sync_timestamp", flat=True).first()
    payload = {
        "market_data_last_sync_at": last_sync.isoformat() if last_sync else None,
        "total_invested": result.total_invested,
        "current_value": result.current_value,
        "realized_pl": result.realized_pl,
        "unrealized_pl": result.unrealized_pl,
        "total_pl": result.total_pl,
        "xirr": result.xirr,
        "base_currency": result.base_currency,
        "display_currency": result.display_currency,
        "fx_status": result.fx_status,
        "timeseries": [
            {key: value for key, value in point.items() if key != "_nav_missing"}
            for point in result.timeseries
        ],
    }
    if result.warnings:
        payload["warnings"] = result.warnings
    if result.cash_summary is not None:
        payload["cash_summary"] = result.cash_summary
    payload["cash_accounts"] = scoped_cash_accounts(
        user,
        scope,
        as_of_date=portfolio_dates.current_date(),
        display_currency=display_currency,
        include_valued_unassigned=True,
    )
    if result.allocation_buckets is not None:
        payload["allocation_buckets"] = result.allocation_buckets
    if result.has_fixed_deposits:
        payload["has_fixed_deposits"] = True
    if result.nav_provisional:
        payload["nav_provisional"] = True
    if result.realized_breakdown is not None:
        payload["realized_breakdown"] = result.realized_breakdown
    if result.pending_valuation is not None:
        payload["pending_valuation"] = result.pending_valuation
    return payload


def build_value_performance_payload(
    *,
    user,
    scope: ResolvedPortfolioScope,
    display_currency: str,
    range_code: str = "1Y",
):
    result = build_portfolio_performance(
        scope=scope,
        metric="value",
        range_code=range_code,
        display_currency=display_currency,
        user=user,
    )
    points = performance_list_payload(result.points)
    if result.warnings:
        return {"points": points, "warnings": result.warnings}
    return points


def build_metric_sheet_payload(
    *,
    user,
    scope: ResolvedPortfolioScope,
    display_currency: str,
    range_code: str = "1Y",
    benchmark_symbol: str | None = None,
) -> dict:
    """Independent portfolio Metric Sheet payload. No formula changes."""
    result = build_portfolio_performance_metrics(
        scope=scope,
        range_code=range_code,
        display_currency=display_currency,
        benchmark_symbol=benchmark_symbol,
        user=user,
    )
    return result.payload


def build_allocation_history_payload(
    *,
    user,
    scope: ResolvedPortfolioScope,
    display_currency: str,
    range_code: str = "ALL",
) -> dict:
    """Independent Allocation History payload. No formula changes."""
    result = build_allocation_history(
        scope=scope,
        range_code=range_code,
        display_currency=display_currency,
        user=user,
    )
    payload = {
        "currency": result.currency,
        "range": result.range_code,
        "as_of": result.points[-1]["date"] if result.points else None,
        "points": result.points,
    }
    if result.warnings:
        payload["warnings"] = result.warnings
    return payload


def build_net_contributions_payload(
    *,
    user,
    scope: ResolvedPortfolioScope,
    display_currency: str,
) -> dict:
    """Independent Known Net Contributions payload. No formula changes."""
    report = build_net_contributions_report(
        scope=scope,
        display_currency=display_currency,
        user=user,
    )
    payload = {
        "currency": report.currency,
        "gross_contributions": report.gross_contributions,
        "gross_withdrawals": report.gross_withdrawals,
        "net_contributions": report.net_contributions,
        "opening_capital": report.opening_capital,
        "coverage_status": report.coverage_status,
    }
    if report.warnings:
        payload["warnings"] = report.warnings
    return payload


def build_reconciliation_payload(
    *,
    user,
    scope: ResolvedPortfolioScope,
    display_currency: str,
) -> dict:
    """Independent contribution-coverage reconciliation payload. No formula changes."""
    report = build_reconciliation_report(
        user=user,
        scope=scope,
        display_currency=display_currency,
    )
    return {
        "revision": report.revision,
        "status": report.status,
        "coverage_since": report.coverage_since,
        "net_contributions": report.net_contributions,
        "warnings": report.warnings,
        "checkpoint": report.checkpoint,
        "checkpoints": report.checkpoints,
        "checkpoint_history": report.checkpoint_history,
        "evidence": report.evidence,
        "blockers": report.blockers,
        "evidence_candidates": report.evidence_candidates,
        "unresolved_adjustments": report.unresolved_adjustments,
        "account_findings": report.account_findings,
        "savings_funding_review": report.savings_funding_review,
    }


def build_transaction_review_payload(*, user, scope: ResolvedPortfolioScope) -> dict:
    """Independent transaction-review payload. Display currency is unused."""
    from transactions.transaction_review import list_transaction_reviews
    from transactions.views import _review_item_payload

    result = list_transaction_reviews(
        user,
        portfolio_scope="all" if scope.kind == "all_active" else None,
        portfolio_id=None if scope.kind == "all_active" else scope.portfolio_ids[0],
    )
    return {
        "portfolio_scope": result.portfolio_scope,
        "portfolio_id": result.portfolio_id,
        "count": result.count,
        "transactions": [_review_item_payload(row) for row in result.rows],
    }
