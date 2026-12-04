from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from portfolios.holdings_service import HoldingsValidationError, validate_display_currency
from portfolios.net_contributions_service import build_net_contributions_report
from portfolios.scope import PortfolioScopeError, resolve_portfolio_scope
from portfolios.services import PortfolioNotFoundError


class PortfolioNetContributionsView(APIView):
    def get(self, request):
        portfolio_id_param = request.query_params.get("portfolio_id")
        portfolio_id = None
        if portfolio_id_param is not None:
            try:
                portfolio_id = int(portfolio_id_param)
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
                portfolio_id=portfolio_id,
            )
        except PortfolioScopeError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        report = build_net_contributions_report(
            scope=scope,
            display_currency=display_currency,
            user=request.user,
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
        return Response(payload)
