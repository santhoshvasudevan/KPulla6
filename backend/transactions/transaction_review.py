"""Owned transaction-review queue. Read-only; no provider calls and no writes.

The first reasons are the existing mutual-fund NAV review states and #105
statement evidence. Later pending and price reasons can be added beside them.
A transaction stays in the count while any required reason remains.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from market_data.models import AssetType, HistoricalPrice
from portfolios.scope import resolve_portfolio_scope
from transactions.mf_nav_review import classify_nav_review
from finance.mutual_fund_amounts import statement_nav_conflicts
from transactions.models import MutualFundTransactionDetail, Transaction

NAV_REASON_CODES = {
    "provisional": "nav_provisional",
    "legacy": "nav_legacy",
    "missing": "nav_missing",
    "cached_discrepancy": "nav_cached_discrepancy",
}
STATEMENT_NAV_CONFLICT = "statement_nav_conflict"
AMOUNT_UNRESOLVED = "amount_unresolved"

_LABELS = {
    "nav_provisional": "Provisional NAV is still unverified",
    "nav_legacy": "Recorded NAV has no provider source",
    "nav_missing": "The cached NAV for this date is missing",
    "nav_cached_discrepancy": "The cached NAV differs from the recorded NAV",
    STATEMENT_NAV_CONFLICT: "The statement NAV differs from the authoritative NAV",
    AMOUNT_UNRESOLVED: "The payment difference is unresolved",
    "pending_units_missing": "Units allotted are not known yet.",
    "pending_nav_missing": "The allotment NAV is not known yet.",
    "pending_redemption_nav": "The redemption NAV is not verified yet.",
    "pending_redemption_awaiting": "Payment is awaiting receipt. A statement amount is not cash.",
}


@dataclass(frozen=True)
class TransactionReviewRow:
    transaction: Transaction | None
    reasons: tuple[dict, ...]
    pending_purchase: object | None = None
    pending_redemption: object | None = None


@dataclass(frozen=True)
class TransactionReviewList:
    portfolio_scope: str
    portfolio_id: int | None
    rows: tuple[TransactionReviewRow, ...]

    @property
    def count(self) -> int:
        return len(self.rows)


def _reason(code: str) -> dict:
    return {"code": code, "label": _LABELS[code], "required": True}


def required_review_reasons(*, detail: MutualFundTransactionDetail, cached_nav: Decimal | None) -> tuple[dict, ...]:
    """Required reasons for one mutual-fund row. Evidence fields are not changed."""
    reasons: list[dict] = []
    review = classify_nav_review(
        nav_source=detail.nav_source,
        recorded_nav=detail.nav,
        price_per_share=detail.transaction.price_per_share,
        cached_nav=cached_nav,
    )
    if review is not None:
        reasons.append(_reason(NAV_REASON_CODES[review.review_class]))
    comparison = cached_nav if cached_nav is not None else detail.nav
    if detail.statement_nav is not None and statement_nav_conflicts(comparison, detail.statement_nav):
        reasons.append(_reason(STATEMENT_NAV_CONFLICT))
    if (detail.amount_difference_class or "") == "unresolved":
        reasons.append(_reason(AMOUNT_UNRESOLVED))
    return tuple(reasons)


def _cached_navs(details) -> dict[tuple[str, object], Decimal]:
    symbols = {detail.transaction.asset_symbol for detail in details}
    dates = {detail.nav_date for detail in details}
    if not symbols or not dates:
        return {}
    found: dict[tuple[str, object], Decimal] = {}
    rows = HistoricalPrice.objects.filter(
        asset_type=AssetType.MUTUAL_FUND,
        currency="INR",
        asset_symbol__in=symbols,
        date__in=dates,
    )
    for row in rows:
        price = Decimal(row.close_price)
        if price > 0:
            found[(row.asset_symbol, row.date)] = price
    return found


def list_transaction_reviews(
    user,
    *,
    portfolio_scope: str | None = None,
    portfolio_id: int | None = None,
) -> TransactionReviewList:
    """Distinct owned transactions that still have at least one required reason."""
    scope = resolve_portfolio_scope(
        user,
        portfolio_scope=portfolio_scope,
        portfolio_id=portfolio_id,
    )
    details = list(
        MutualFundTransactionDetail.objects.filter(
            transaction__portfolio_id__in=scope.portfolio_ids
        ).select_related(
            "transaction",
            "transaction__portfolio",
            "folio",
            "folio__asset",
            "folio__asset__mutual_fund_profile",
        ).order_by("transaction__date", "transaction_id")
    )
    cached = _cached_navs(details)
    rows: list[TransactionReviewRow] = []
    for detail in details:
        reasons = required_review_reasons(
            detail=detail,
            cached_nav=cached.get((detail.transaction.asset_symbol, detail.nav_date)),
        )
        if reasons:
            rows.append(TransactionReviewRow(detail.transaction, reasons))
    from transactions.models import StockTransactionIdentity
    from transactions.stock_price_checks import review_reasons
    for identity in StockTransactionIdentity.objects.filter(transaction__portfolio_id__in=scope.portfolio_ids).select_related("transaction"):
        reasons = review_reasons(identity)
        if reasons:
            rows.append(TransactionReviewRow(identity.transaction, reasons))
    rows.extend(_pending_purchase_reviews(scope))
    rows.extend(_pending_redemption_reviews(scope))
    kind = "all" if scope.kind == "all_active" else "single"
    single_id = scope.portfolio_ids[0] if kind == "single" else None
    return TransactionReviewList(kind, single_id, tuple(rows))


def _pending_purchase_reviews(scope) -> list[TransactionReviewRow]:
    from transactions.models import PendingMutualFundPurchase

    pending = PendingMutualFundPurchase.objects.filter(
        portfolio_id__in=scope.portfolio_ids,
        completed_transaction_id__isnull=True,
    ).select_related("folio", "folio__asset", "folio__asset__mutual_fund_profile")
    rows = []
    for row in pending:
        rows.append(
            TransactionReviewRow(
                None,
                (
                    _reason("pending_units_missing"),
                    _reason("pending_nav_missing"),
                ),
                row,
            )
        )
    return rows


def _pending_redemption_reviews(scope) -> list[TransactionReviewRow]:
    from transactions.models import PendingMutualFundRedemption

    pending = PendingMutualFundRedemption.objects.filter(
        portfolio_id__in=scope.portfolio_ids,
        completed_transaction_id__isnull=True,
    ).select_related("folio", "folio__asset", "folio__asset__mutual_fund_profile", "portfolio", "cash_entry")
    rows = []
    for row in pending:
        reasons = []
        if row.verified_nav is None:
            reasons.append(_reason("pending_redemption_nav"))
        if row.settlement == PendingMutualFundRedemption.Settlement.AWAITING:
            reasons.append(_reason("pending_redemption_awaiting"))
        if not reasons:
            continue
        rows.append(TransactionReviewRow(None, tuple(reasons), pending_redemption=row))
    return rows
