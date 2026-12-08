from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from cash.overview_service import scoped_cash_accounts
from portfolios import dates as portfolio_dates
from portfolios.holdings_service import HoldingsValidationError, validate_display_currency
from portfolios.scope import PortfolioScopeError, resolve_portfolio_scope
from portfolios.services import PortfolioNotFoundError
from portfolios.summary_service import build_portfolio_summary


def _parse_bool(value: str | None, *, default: bool) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


class PortfolioSummaryView(APIView):
    def get(self, request):
        portfolio_id_param = request.query_params.get("portfolio_id")
        portfolio_id: int | None = None
        if portfolio_id_param is not None:
            try:
                portfolio_id = int(portfolio_id_param)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "portfolio_id must be an integer"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        display_currency = request.query_params.get("display_currency")
        if display_currency is None:
            from settings_app.services import get_settings

            display_currency = get_settings(request.user).display_currency
        try:
            display_currency = validate_display_currency(display_currency)
        except HoldingsValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        include_timeseries = _parse_bool(
            request.query_params.get("include_timeseries"), default=True
        )

        try:
            scope = resolve_portfolio_scope(
                request.user,
                portfolio_scope=request.query_params.get("portfolio_scope"),
                portfolio_id=portfolio_id,
            )
        except PortfolioScopeError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        result = build_portfolio_summary(
            scope=scope,
            include_timeseries=include_timeseries,
            display_currency=display_currency,
            user=request.user,
        )

        # Sync commands currently record the shared cache refresh on the first settings row.
        from settings_app.models import AppSettings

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
            request.user,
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
        return Response(payload)
