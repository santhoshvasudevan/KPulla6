from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from finance.performance_range import (
    InvalidPerformanceRangeError,
    validate_performance_range,
)
from portfolios.allocation_history_service import build_allocation_history
from portfolios.holdings_service import HoldingsValidationError, validate_display_currency
from portfolios.scope import PortfolioScopeError, resolve_portfolio_scope
from portfolios.services import PortfolioNotFoundError


class PortfolioAllocationHistoryView(APIView):
    def get(self, request):
        # Allocation History defaults to inception→today; Performance Center keeps its own 1Y default.
        metric_range = request.query_params.get("range", "ALL")
        try:
            range_code = validate_performance_range(metric_range)
        except InvalidPerformanceRangeError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        portfolio_id = request.query_params.get("portfolio_id")
        parsed_portfolio_id = None
        if portfolio_id is not None:
            try:
                parsed_portfolio_id = int(portfolio_id)
            except (TypeError, ValueError):
                return Response({"detail": "portfolio_id must be an integer"}, status=status.HTTP_400_BAD_REQUEST)

        display_currency = request.query_params.get("display_currency")
        if display_currency is None:
            from settings_app.services import get_settings
            display_currency = get_settings(request.user).display_currency
        try:
            display_currency = validate_display_currency(display_currency)
        except HoldingsValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            scope = resolve_portfolio_scope(
                request.user,
                portfolio_scope=request.query_params.get("portfolio_scope"),
                portfolio_id=parsed_portfolio_id,
            )
        except PortfolioScopeError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        result = build_allocation_history(
            scope=scope,
            range_code=range_code,
            display_currency=display_currency,
            user=request.user,
        )
        payload = {
            "currency": result.currency,
            "range": result.range_code,
            "as_of": result.points[-1]["date"] if result.points else None,
            "points": result.points,
        }
        if result.warnings:
            payload["warnings"] = result.warnings
        return Response(payload)
