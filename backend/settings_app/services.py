from decimal import Decimal

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction

from portfolios.models import Portfolio
from settings_app.models import AppSettings, DashboardDefaultScope, DisplayCurrency
from settings_app.seed import ensure_app_settings

UNSET = object()


class DashboardDefaultPortfolioError(Exception):
    """Raised when a dashboard default Portfolio is missing, inactive, or not owned."""


def get_settings(user: AbstractBaseUser) -> AppSettings:
    return ensure_app_settings(user)


def resolve_dashboard_default(settings: AppSettings) -> tuple[str, int | None]:
    if (
        settings.dashboard_default_scope != DashboardDefaultScope.PORTFOLIO
        or settings.dashboard_default_portfolio_id is None
    ):
        return DashboardDefaultScope.ALL, None
    eligible = Portfolio.objects.filter(
        pk=settings.dashboard_default_portfolio_id,
        user_id=settings.user_id,
        is_active=True,
    ).exists()
    if not eligible:
        return DashboardDefaultScope.ALL, None
    return DashboardDefaultScope.PORTFOLIO, settings.dashboard_default_portfolio_id


def _owned_active_portfolio(user: AbstractBaseUser, portfolio_id: int) -> Portfolio:
    portfolio = Portfolio.objects.filter(user=user, pk=portfolio_id).first()
    if portfolio is None or not portfolio.is_active:
        raise DashboardDefaultPortfolioError("Portfolio not found.")
    return portfolio


def update_settings(
    user: AbstractBaseUser,
    *,
    tax_rate_percentage: Decimal | None = None,
    display_currency: str | None = None,
    dashboard_default_scope=UNSET,
    dashboard_default_portfolio_id=UNSET,
) -> AppSettings:
    settings = get_settings(user)
    update_fields = []
    with transaction.atomic():
        if tax_rate_percentage is not None:
            settings.tax_rate_percentage = tax_rate_percentage
            update_fields.append("tax_rate_percentage")
        if display_currency is not None:
            settings.display_currency = display_currency
            update_fields.append("display_currency")
        if dashboard_default_scope is not UNSET or dashboard_default_portfolio_id is not UNSET:
            _apply_dashboard_default(
                settings,
                user,
                dashboard_default_scope=dashboard_default_scope,
                dashboard_default_portfolio_id=dashboard_default_portfolio_id,
            )
            update_fields.extend(
                ["dashboard_default_scope", "dashboard_default_portfolio"]
            )
        if update_fields:
            update_fields.append("updated_at")
            settings.save(update_fields=update_fields)
            settings.refresh_from_db()
    return settings


def _apply_dashboard_default(
    settings: AppSettings,
    user: AbstractBaseUser,
    *,
    dashboard_default_scope,
    dashboard_default_portfolio_id,
) -> None:
    scope = None if dashboard_default_scope is UNSET else dashboard_default_scope
    portfolio_id = (
        UNSET if dashboard_default_portfolio_id is UNSET else dashboard_default_portfolio_id
    )

    if scope is None:
        if portfolio_id is UNSET:
            return
        scope = (
            DashboardDefaultScope.ALL
            if portfolio_id is None
            else DashboardDefaultScope.PORTFOLIO
        )

    if scope == DashboardDefaultScope.ALL:
        if portfolio_id not in (UNSET, None):
            raise DashboardDefaultPortfolioError("Portfolio not found.")
        settings.dashboard_default_scope = DashboardDefaultScope.ALL
        settings.dashboard_default_portfolio = None
        return

    if scope != DashboardDefaultScope.PORTFOLIO:
        raise DashboardDefaultPortfolioError("Portfolio not found.")
    if portfolio_id in (UNSET, None):
        raise DashboardDefaultPortfolioError("Portfolio not found.")
    portfolio = _owned_active_portfolio(user, int(portfolio_id))
    settings.dashboard_default_scope = DashboardDefaultScope.PORTFOLIO
    settings.dashboard_default_portfolio = portfolio


def is_valid_display_currency(value: str) -> bool:
    normalized = (value or "").strip().upper()
    return normalized in {c.value for c in DisplayCurrency}
