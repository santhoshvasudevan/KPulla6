"""Record one paid mutual-fund purchase whose NAV or units are still unknown."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction as db_transaction

from cash.models import CashEntryType, CashLedgerEntry
from cash.services import (
    CashLedgerPoint,
    assert_proposed_ledger_non_negative,
    _withdrawal_available_on_date,
)
from market_data.models import AssetType, MutualFundProfile
from portfolios.scope import resolve_portfolio_scope
from portfolios.services import PortfolioNotFoundError
from transactions.models import PendingMutualFundPurchase
from transactions.mutual_fund_services import _ensure_folio

_MONEY = Decimal("0.0001")


class PendingPurchaseError(Exception):
    def __init__(self, detail: str, *, status_code: int = 400, code: str | None = None):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.code = code


def pending_purchase_payload(row: PendingMutualFundPurchase, *, replayed: bool) -> dict:
    profile = getattr(row.folio.asset, "mutual_fund_profile", None)
    scheme_name = profile.scheme_name if profile is not None else row.folio.asset.display_name
    return {
        "id": row.id,
        "portfolio_id": row.portfolio_id,
        "scheme_code": row.folio.asset.symbol,
        "scheme_name": scheme_name,
        "folio_number": row.folio.folio_number,
        "investment_date": row.investment_date.isoformat(),
        "nav_date": row.nav_date.isoformat() if row.nav_date else None,
        "paid_value": format(row.paid_value, "f"),
        "currency": row.currency,
        "estimated": True,
        "nav": None,
        "units_allotted": None,
        "client_request_id": row.client_request_id,
        "replayed": replayed,
    }


def _date(value, field: str) -> date:
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        raise PendingPurchaseError(f"{field} is required.")
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise PendingPurchaseError(f"{field} must be a date.") from exc


def _money(value) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(_MONEY)
    except Exception as exc:
        raise PendingPurchaseError("Paid value must be a positive amount.") from exc
    if amount <= 0:
        raise PendingPurchaseError("Paid value must be a positive amount.")
    return amount


def _blank(value) -> bool:
    return value is None or str(value).strip() == ""


@db_transaction.atomic
def record_pending_mf_purchase(user, data: dict) -> tuple[PendingMutualFundPurchase, bool]:
    """Save one owned pending purchase. A repeated client request posts cash once."""
    portfolio_id = data.get("portfolio_id")
    try:
        portfolio_id = int(portfolio_id)
    except (TypeError, ValueError) as exc:
        raise PendingPurchaseError("portfolio_id is required.") from exc
    try:
        scope = resolve_portfolio_scope(user, portfolio_id=portfolio_id)
    except PortfolioNotFoundError:
        raise
    portfolio = scope.portfolio_ids
    request_id = str(data.get("client_request_id") or "").strip() or None
    if request_id is not None:
        existing = (
            PendingMutualFundPurchase.objects.select_for_update(of=("self",))
            .filter(user=user, client_request_id=request_id)
            .select_related("folio", "folio__asset", "folio__asset__mutual_fund_profile", "cash_entry")
            .first()
        )
        if existing is not None:
            if existing.portfolio_id != portfolio_id:
                raise PendingPurchaseError(
                    "This request was already saved in another portfolio.",
                    status_code=409,
                    code="stale_request",
                )
            return existing, True

    from portfolios.models import Portfolio

    portfolio = Portfolio.objects.select_for_update().get(pk=portfolio[0])
    if portfolio.user_id != user.id:
        raise PortfolioNotFoundError("Portfolio not found.")
    if request_id is not None:
        existing = (
            PendingMutualFundPurchase.objects.filter(user=user, client_request_id=request_id)
            .select_related("folio", "folio__asset", "folio__asset__mutual_fund_profile", "cash_entry")
            .first()
        )
        if existing is not None:
            if existing.portfolio_id != portfolio.id:
                raise PendingPurchaseError(
                    "This request was already saved in another portfolio.",
                    status_code=409,
                    code="stale_request",
                )
            return existing, True

    scheme_code = str(data.get("scheme_code") or "").strip()
    scheme_name = str(data.get("scheme_name") or "").strip()
    folio_number = str(data.get("folio_number") or "")
    if folio_number.strip() != folio_number or not folio_number.strip():
        raise PendingPurchaseError("Folio number is required.")
    if not scheme_code or not scheme_name:
        raise PendingPurchaseError("Select a scheme.")
    if not _blank(data.get("nav")) or not _blank(data.get("units_allotted")):
        raise PendingPurchaseError(
            "A pending purchase cannot include a NAV or allotted units."
        )
    currency = str(data.get("currency") or "INR").strip().upper()
    if currency != "INR":
        raise PendingPurchaseError("A pending mutual fund purchase is recorded in INR.")
    paid = _money(data.get("paid_value"))
    investment_date = _date(data.get("investment_date"), "Investment date")
    nav_date = None if _blank(data.get("nav_date")) else _date(data.get("nav_date"), "NAV date")

    profile = (
        MutualFundProfile.objects.select_related("asset")
        .filter(scheme_code=scheme_code, asset__asset_type=AssetType.MUTUAL_FUND, asset__is_active=True)
        .first()
    )
    if profile is None or profile.scheme_name != scheme_name:
        raise PendingPurchaseError("Select a stored scheme. The name and code must match.")

    if portfolio.cash_aware_enabled and not _blank(data.get("observed_cash_balance")):
        try:
            observed = Decimal(str(data.get("observed_cash_balance"))).quantize(_MONEY)
        except Exception as exc:
            raise PendingPurchaseError("Observed cash balance must be an amount.") from exc
        available = _withdrawal_available_on_date(
            portfolio, "INR", investment_date, exclude_entry_id=0
        ).quantize(_MONEY)
        if observed != available:
            raise PendingPurchaseError(
                "The cash balance changed. Review the payment and save it again.",
                status_code=409,
                code="stale_cash",
            )

    if portfolio.cash_aware_enabled:
        assert_proposed_ledger_non_negative(
            portfolio,
            "INR",
            exclude_entry_ids=set(),
            proposed_points=[CashLedgerPoint(investment_date, "INR", -paid)],
            from_date=investment_date,
        )

    folio = _ensure_folio(portfolio_id=portfolio.id, asset=profile.asset, folio_number=folio_number)
    try:
        with db_transaction.atomic():
            row = PendingMutualFundPurchase.objects.create(
                user=user,
                portfolio=portfolio,
                folio=folio,
                investment_date=investment_date,
                nav_date=nav_date,
                paid_value=paid,
                currency="INR",
                client_request_id=request_id,
            )
    except IntegrityError:
        if request_id is None:
            raise
        existing = PendingMutualFundPurchase.objects.select_related(
            "folio", "folio__asset", "folio__asset__mutual_fund_profile", "cash_entry"
        ).get(user=user, client_request_id=request_id)
        return existing, True

    if portfolio.cash_aware_enabled:
        entry = CashLedgerEntry.objects.create(
            portfolio=portfolio,
            date=investment_date,
            currency="INR",
            entry_type=CashEntryType.PENDING_MF_PURCHASE,
            amount=-paid,
            note=f"Pending purchase {scheme_code} folio {folio_number}",
        )
        row.cash_entry = entry
        row.save(update_fields=["cash_entry"])
    row = PendingMutualFundPurchase.objects.select_related(
        "folio", "folio__asset", "folio__asset__mutual_fund_profile", "cash_entry"
    ).get(pk=row.pk)
    return row, False
