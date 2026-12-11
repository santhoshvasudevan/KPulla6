"""Record an executed mutual-fund redemption without inventing a priced sale."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction as db_transaction
from django.db.models import Max
from django.utils import timezone

from cash.models import CashEntryType, CashLedgerEntry
from cash.services import _withdrawal_available_on_date
from finance.mutual_fund_amounts import ClassifiedAmountError, classified_fees, preview_confirmed_amount
from finance.mutual_fund_valuation import calculate_mutual_fund_market_value
from finance.pending_redemption import (
    PricedLotEvent,
    UnpricedRedemption,
    replay_ordered_lots,
)
from market_data.models import AssetType, MutualFundProfile
from portfolios.dates import current_date
from portfolios.scope import resolve_portfolio_scope
from portfolios.services import PortfolioNotFoundError
from transactions.mf_nav_validation import cached_nav_for_date
from transactions.mf_unit_guard import guard_mutual_fund_units, UNIT_ORDER_SCALE
from transactions.models import (
    MutualFundNavSource,
    MutualFundTransactionDetail,
    NavVerificationStatus,
    PendingMutualFundRedemption,
    PendingMutualFundRedemptionAudit,
    Transaction,
    TransactionType,
)
from transactions.mutual_fund_services import _ensure_folio
from transactions.pending_mf_purchase import _blank, _date as _purchase_date, PendingPurchaseError
from transactions.services import get_transaction

_MONEY = Decimal("0.0001")
_UNITS = Decimal("0.00000001")
_NAV = Decimal("0.000001")


class PendingRedemptionError(Exception):
    def __init__(self, detail: str, *, status_code: int = 400, code: str | None = None):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.code = code


def _date(value, label):
    try:
        return _purchase_date(value, label)
    except PendingPurchaseError as exc:
        raise PendingRedemptionError(exc.detail) from exc


def _request_id(data):
    value = str(data.get("client_request_id") or "").strip() or None
    if value and len(value) > 64:
        raise PendingRedemptionError("Client request id must be at most 64 characters.")
    return value


def _money(value, label: str) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(_MONEY)
    except Exception as exc:
        raise PendingRedemptionError(f"{label} must be a positive amount.") from exc
    if not amount.is_finite() or amount <= 0 or amount >= Decimal("1e14"):
        raise PendingRedemptionError(f"{label} must be a positive amount.")
    return amount


def _units(value) -> Decimal:
    try:
        units = Decimal(str(value)).quantize(_UNITS)
    except Exception as exc:
        raise PendingRedemptionError("Statement units must be a positive number.") from exc
    if not units.is_finite() or units <= 0 or units >= Decimal("1e10"):
        raise PendingRedemptionError("Statement units must be a positive number.")
    return units


def _optional_money(value, label: str):
    if _blank(value):
        return None
    return _money(value, label)


def _scheme_name(row: PendingMutualFundRedemption) -> str:
    profile = getattr(row.folio.asset, "mutual_fund_profile", None)
    return profile.scheme_name if profile is not None else row.folio.asset.display_name


def _fmt_money(value) -> str | None:
    if value is None:
        return None
    return format(Decimal(value).quantize(_MONEY), "f")


def _fmt_nav(value) -> str | None:
    if value is None:
        return None
    return format(Decimal(value).quantize(_NAV), "f")


def _audit(row: PendingMutualFundRedemption, action: str, user, detail: dict) -> None:
    PendingMutualFundRedemptionAudit.objects.create(
        redemption=row,
        action=action,
        actor=user,
        detail=detail,
    )


def _snapshot(row: PendingMutualFundRedemption) -> dict:
    return {
        "execution_date": row.execution_date.isoformat(),
        "units": format(row.units, "f"),
        "settlement": row.settlement,
        "statement_net_receivable": _fmt_money(row.statement_net_receivable),
        "receipt_amount": _fmt_money(row.receipt_amount),
        "receipt_date": row.receipt_date.isoformat() if row.receipt_date else None,
        "verified_nav": _fmt_nav(row.verified_nav),
        "cash_entry_id": row.cash_entry_id,
        "transaction_id": row.completed_transaction_id,
        "revision": row.revision,
    }


def _obligated_cost(row: PendingMutualFundRedemption) -> str | None:
    if row.completed_transaction_id is not None:
        return None
    details = MutualFundTransactionDetail.objects.filter(folio_id=row.folio_id).select_related(
        "transaction"
    )
    priced = []
    completed_orders = {
        item.completed_transaction_id: item.unit_order
        for item in PendingMutualFundRedemption.objects.filter(
            folio_id=row.folio_id,
            completed_transaction_id__isnull=False,
        )
    }
    for detail in details:
        txn = detail.transaction
        if txn.type not in {TransactionType.BUY, TransactionType.SELL}:
            continue
        priced.append(
            PricedLotEvent(
                day=txn.date,
                order=completed_orders.get(txn.id, txn.id * UNIT_ORDER_SCALE),
                side=txn.type,
                units=Decimal(txn.quantity),
                price=Decimal(txn.price_per_share or 0),
            )
        )
    others = PendingMutualFundRedemption.objects.filter(
        folio_id=row.folio_id,
        completed_transaction_id__isnull=True,
    )
    unpriced = [
        UnpricedRedemption(
            day=item.execution_date,
            order=item.unit_order,
            units=Decimal(item.units),
            identity=item.id,
        )
        for item in others
    ]
    replay = replay_ordered_lots(priced, unpriced)
    return format(replay.obligated_by_identity.get(row.id, Decimal("0")), "f")


def _sale_preview(row: PendingMutualFundRedemption, receipt):
    if row.verified_nav is None or receipt is None:
        return None
    amount = preview_confirmed_amount(
        nav=Decimal(row.verified_nav),
        units=Decimal(row.units),
        paid_value=receipt,
        txn_type="SELL",
    )
    return {
        "market_value": format(amount["market_value"], "f"),
        "difference": format(amount["difference"], "f"),
        "direction": amount["direction"],
        "charge_amount": format(amount["charge_amount"], "f") if amount["charge_amount"] is not None else None,
        "classification_required": amount["classification_required"],
        "classes": amount["classes"],
        "proceeds": format(receipt, "f"),
        "creates_sale": True,
    }


def redemption_payload(row: PendingMutualFundRedemption, *, replayed: bool) -> dict:
    receivable = row.statement_net_receivable
    from portfolios.pending_redemption_reporting import RedemptionValuations
    valuation = RedemptionValuations([row.portfolio_id]).value(row)
    if row.settlement == PendingMutualFundRedemption.Settlement.RECEIVED:
        receivable_status = "replaced"
    elif valuation.amount is None:
        receivable_status = "unavailable"
    elif valuation.estimated:
        receivable_status = "estimated"
    else:
        receivable_status = "statement"
    receipt = None if row.receipt_amount is None else Decimal(row.receipt_amount)
    return {
        "id": row.id,
        "portfolio_id": row.portfolio_id,
        "scheme_code": row.folio.asset.symbol,
        "scheme_name": _scheme_name(row),
        "folio_number": row.folio.folio_number,
        "execution_date": row.execution_date.isoformat(),
        "units": format(row.units, "f"),
        "currency": row.currency,
        "settlement": row.settlement,
        "statement_net_receivable": _fmt_money(receivable),
        "receivable_status": receivable_status,
        "receivable_counts_as_cash": False,
        "receivable_value": _fmt_money(valuation.amount),
        "receivable_basis": valuation.basis,
        "receivable_as_of": valuation.as_of.isoformat() if valuation.as_of else None,
        "receivable_estimated": valuation.estimated,
        "receipt_amount": _fmt_money(row.receipt_amount),
        "receipt_date": row.receipt_date.isoformat() if row.receipt_date else None,
        "proceeds": None if receipt is None else format(receipt, "f"),
        "counts_as_cash": row.cash_entry_id is not None,
        "cash_entry_id": row.cash_entry_id,
        "verified_nav": _fmt_nav(row.verified_nav),
        "nav": None if row.completed_transaction_id is None else _fmt_nav(row.verified_nav),
        "transaction_id": row.completed_transaction_id,
        "obligated_cost": _obligated_cost(row),
        "sale_preview": _sale_preview(row, receipt),
        "revision": row.revision,
        "client_request_id": row.client_request_id,
        "replayed": replayed,
        "audit_count": row.audits.count(),
        "audit_history": list(row.audits.order_by("id").values("id", "action", "detail", "created_at")),
    }


def _same_record(row: PendingMutualFundRedemption, data: dict) -> bool:
    try:
        units = _units(data.get("units"))
        day = _date(data.get("execution_date"), "Execution date")
        settlement = str(data.get("settlement") or "").strip().upper()
        receivable = _optional_money(data.get("statement_net_receivable"), "Statement net receivable")
        receipt = _optional_money(data.get("receipt_amount"), "Receipt amount")
        receipt_day = None
        if not _blank(data.get("receipt_date")):
            receipt_day = _date(data.get("receipt_date"), "Receipt date")
    except PendingRedemptionError:
        return False
    stored_receivable = None if row.statement_net_receivable is None else Decimal(row.statement_net_receivable)
    stored_receipt = None if row.receipt_amount is None else Decimal(row.receipt_amount)
    return (
        units == Decimal(row.units)
        and day == row.execution_date
        and settlement == row.settlement
        and receivable == stored_receivable
        and receipt == stored_receipt
        and receipt_day == row.receipt_date
        and str(data.get("folio_number") or "") == row.folio.folio_number
        and str(data.get("scheme_code") or "").strip() == row.folio.asset.symbol
    )


def _lock_portfolio(portfolio):
    from portfolios.models import Portfolio

    return Portfolio.objects.select_for_update().get(pk=portfolio.id)


def _observed_ok(portfolio, day: date, data: dict) -> None:
    if not portfolio.cash_aware_enabled or _blank(data.get("observed_cash_balance")):
        return
    try:
        observed = Decimal(str(data.get("observed_cash_balance"))).quantize(_MONEY)
    except Exception as exc:
        raise PendingRedemptionError("Observed cash balance must be an amount.") from exc
    available = _withdrawal_available_on_date(portfolio, "INR", day, exclude_entry_id=0).quantize(_MONEY)
    if not observed.is_finite() or observed != available:
        raise PendingRedemptionError(
            "The cash balance changed. Review the receipt and save it again.",
            status_code=409,
            code="stale_cash",
        )


def _post_receipt_cash(row: PendingMutualFundRedemption, amount: Decimal, day: date) -> None:
    portfolio = _lock_portfolio(row.portfolio)
    if not portfolio.cash_aware_enabled:
        return
    entry = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=day,
        currency="INR",
        entry_type=CashEntryType.PENDING_MF_REDEMPTION,
        amount=amount,
        note=f"Executed redemption {row.folio.asset.symbol} folio {row.folio.folio_number}",
    )
    row.cash_entry = entry


def _next_unit_order(folio_id: int) -> int:
    txn_max = (
        MutualFundTransactionDetail.objects.filter(folio_id=folio_id).aggregate(
            value=Max("transaction_id")
        )["value"]
        or 0
    )
    pending_max = (
        PendingMutualFundRedemption.objects.filter(folio_id=folio_id).aggregate(
            value=Max("unit_order")
        )["value"]
        or 0
    )
    return max(txn_max * UNIT_ORDER_SCALE, pending_max) + 1


@db_transaction.atomic
def record_pending_mf_redemption(user, data: dict) -> tuple[PendingMutualFundRedemption, bool]:
    """Save executed units. A repeated client request does not remove them again."""
    portfolio_id = data.get("portfolio_id")
    try:
        portfolio_id = int(portfolio_id)
    except (TypeError, ValueError) as exc:
        raise PendingRedemptionError("portfolio_id is required.") from exc
    try:
        scope = resolve_portfolio_scope(user, portfolio_id=portfolio_id)
    except PortfolioNotFoundError:
        raise
    request_id = _request_id(data)
    if request_id is not None:
        existing = (
            PendingMutualFundRedemption.objects.select_for_update(of=("self",))
            .filter(user=user, client_request_id=request_id)
            .select_related("folio", "folio__asset", "folio__asset__mutual_fund_profile", "cash_entry")
            .first()
        )
        if existing is not None:
            if existing.portfolio_id != portfolio_id or not _same_record(existing, data):
                raise PendingRedemptionError(
                    "This request was already saved with different redemption details.",
                    status_code=409,
                    code="identity_conflict",
                )
            return existing, True

    if not _blank(data.get("nav")) or not _blank(data.get("paid_value")) or not _blank(data.get("market_value")):
        raise PendingRedemptionError(
            "An executed redemption does not store a NAV or sale proceeds. Record the units, then verify and receive them."
        )
    scheme_code = str(data.get("scheme_code") or "").strip()
    scheme_name = str(data.get("scheme_name") or "").strip()
    folio_number = str(data.get("folio_number") or "")
    if folio_number.strip() != folio_number or not folio_number.strip():
        raise PendingRedemptionError("Folio number is required.")
    if not scheme_code or not scheme_name:
        raise PendingRedemptionError("Select a scheme.")
    currency = str(data.get("currency") or "INR").strip().upper()
    if currency != "INR":
        raise PendingRedemptionError("An executed mutual-fund redemption is recorded in INR.")
    units = _units(data.get("units"))
    execution_date = _date(data.get("execution_date"), "Execution date")
    if execution_date > current_date():
        raise PendingRedemptionError(
            "The execution date cannot be in the future.",
            code="future_execution",
        )
    settlement = str(data.get("settlement") or "").strip().upper()
    if settlement not in {
        PendingMutualFundRedemption.Settlement.AWAITING,
        PendingMutualFundRedemption.Settlement.RECEIVED,
    }:
        raise PendingRedemptionError("Settlement must be AWAITING or RECEIVED.")
    receivable = _optional_money(data.get("statement_net_receivable"), "Statement net receivable")
    receipt = _optional_money(data.get("receipt_amount"), "Receipt amount")
    receipt_day = None if _blank(data.get("receipt_date")) else _date(data.get("receipt_date"), "Receipt date")
    if settlement == PendingMutualFundRedemption.Settlement.AWAITING:
        if receipt is not None or receipt_day is not None:
            raise PendingRedemptionError("Awaiting payment does not include a receipt amount or date.")
    else:
        if receivable is not None:
            raise PendingRedemptionError("A received payment is cash, not a statement receivable.")
        if receipt is None or receipt_day is None:
            raise PendingRedemptionError("Payment received requires the amount and the receipt date.")
        if receipt_day < execution_date:
            raise PendingRedemptionError("The receipt date cannot be before the execution date.")
        if receipt_day > current_date():
            raise PendingRedemptionError("The receipt date cannot be in the future.", code="future_receipt")

    profile = (
        MutualFundProfile.objects.select_related("asset")
        .filter(scheme_code=scheme_code, asset__asset_type=AssetType.MUTUAL_FUND, asset__is_active=True)
        .first()
    )
    if profile is None or profile.scheme_name != scheme_name:
        raise PendingRedemptionError("Select a stored scheme. The name and code must match.")

    from portfolios.models import Portfolio

    portfolio = Portfolio.objects.get(pk=scope.portfolio_ids[0])
    if portfolio.user_id != user.id:
        raise PortfolioNotFoundError("Portfolio not found.")
    folio = _ensure_folio(portfolio_id=portfolio.id, asset=profile.asset, folio_number=folio_number)
    list(type(folio).objects.select_for_update().filter(pk=folio.id))
    if request_id is not None:
        existing = (
            PendingMutualFundRedemption.objects.filter(user=user, client_request_id=request_id)
            .select_related("folio", "folio__asset", "folio__asset__mutual_fund_profile", "cash_entry")
            .first()
        )
        if existing is not None:
            if existing.portfolio_id != portfolio.id or not _same_record(existing, data):
                raise PendingRedemptionError(
                    "This request was already saved with different redemption details.",
                    status_code=409,
                    code="identity_conflict",
                )
            return existing, True
    if settlement == PendingMutualFundRedemption.Settlement.RECEIVED:
        _observed_ok(portfolio, receipt_day, data)
    unit_order = _next_unit_order(folio.id)
    guard_mutual_fund_units(
        folio=folio,
        candidate_day=execution_date,
        candidate_side=TransactionType.SELL,
        candidate_units=units,
        candidate_order=unit_order,
    )
    try:
        with db_transaction.atomic():
            row = PendingMutualFundRedemption.objects.create(
                user=user,
                portfolio=portfolio,
                folio=folio,
                execution_date=execution_date,
                units=units,
                currency="INR",
                settlement=settlement,
                statement_net_receivable=receivable,
                receipt_amount=receipt,
                receipt_date=receipt_day,
                client_request_id=request_id,
                unit_order=unit_order,
            )
    except IntegrityError:
        if request_id is None:
            raise
        existing = PendingMutualFundRedemption.objects.select_related(
            "folio", "folio__asset", "folio__asset__mutual_fund_profile", "cash_entry"
        ).get(user=user, client_request_id=request_id)
        if existing.portfolio_id != portfolio.id or not _same_record(existing, data):
            raise PendingRedemptionError(
                "This request was already saved with different redemption details.",
                status_code=409,
                code="identity_conflict",
            )
        return existing, True
    if settlement == PendingMutualFundRedemption.Settlement.RECEIVED:
        _post_receipt_cash(row, receipt, receipt_day)
        row.save(update_fields=["cash_entry"])
    _audit(row, "recorded", user, _snapshot(row))
    row = PendingMutualFundRedemption.objects.select_related(
        "folio", "folio__asset", "folio__asset__mutual_fund_profile", "cash_entry", "portfolio"
    ).get(pk=row.pk)
    return row, False


def _owned(user, redemption_id) -> PendingMutualFundRedemption:
    try:
        redemption_id = int(redemption_id)
    except (TypeError, ValueError) as exc:
        raise PendingRedemptionError("Redemption id is required.") from exc
    row = (
        PendingMutualFundRedemption.objects.select_related(
            "folio",
            "folio__asset",
            "folio__asset__mutual_fund_profile",
            "portfolio",
            "cash_entry",
            "completed_transaction",
        )
        .filter(pk=redemption_id, user=user)
        .first()
    )
    if row is None:
        raise PendingRedemptionError("Executed redemption not found.", status_code=404)
    return row


def _amount_class(data) -> str:
    return str(data.get("amount_difference_class") or "").strip()


def _fees(data):
    if "fees" not in data or _blank(data.get("fees")):
        return None
    try:
        fee = Decimal(str(data.get("fees"))).quantize(_MONEY)
        if not fee.is_finite() or fee < 0 or fee >= Decimal("1e14"):
            raise ValueError("Invalid fee")
        return fee
    except Exception as exc:
        raise PendingRedemptionError("Fees must be an amount.") from exc


def _classification(nav: Decimal, units: Decimal, receipt: Decimal, data: dict) -> tuple[str, Decimal]:
    amount = preview_confirmed_amount(
        nav=nav, units=units, paid_value=receipt, txn_type="SELL"
    )
    amount_class = _amount_class(data)
    fees = _fees(data)
    if not amount["classification_required"]:
        if amount_class or (fees is not None and fees != 0):
            raise PendingRedemptionError(
                "The receipt matches the verified value, so it has no difference to classify."
            )
        return "", Decimal("0.0000")
    if not amount_class:
        raise PendingRedemptionError(
            "Confirm the proceeds difference with a class and fee that match this receipt."
        )
    try:
        stored = classified_fees(
            nav=nav,
            units=units,
            paid_value=receipt,
            txn_type="SELL",
            amount_class=amount_class,
            fees=fees,
        )
    except ClassifiedAmountError as exc:
        raise PendingRedemptionError(str(exc)) from exc
    return amount_class, stored


def _bound_nav(row: PendingMutualFundRedemption, data: dict) -> Decimal | None:
    supplied = data.get("nav_date")
    if not _blank(supplied) and _date(supplied, "NAV date") != row.execution_date:
        raise PendingRedemptionError(
            "The redemption date stays the execution date. NAV verification does not move the units."
        )
    if not _blank(data.get("nav")) or not _blank(data.get("provisional_nav")):
        raise PendingRedemptionError(
            "Verification uses the cached NAV for the execution date. It does not accept a typed price."
        )
    return cached_nav_for_date(scheme_code=row.folio.asset.symbol, nav_date=row.execution_date)


def _verification_revision(row: PendingMutualFundRedemption, nav, amount_class: str, fees) -> str:
    payload = {
        "id": row.id,
        "revision": row.revision,
        "units": format(row.units, "f"),
        "execution_date": row.execution_date.isoformat(),
        "receipt_amount": _fmt_money(row.receipt_amount),
        "receipt_date": row.receipt_date.isoformat() if row.receipt_date else None,
        "cash_entry_id": row.cash_entry_id,
        "cash_amount": _fmt_money(row.cash_entry.amount) if row.cash_entry_id else None,
        "nav": _fmt_nav(nav),
        "amount_class": amount_class,
        "fees": None if fees is None else _fmt_money(fees),
        "folio_id": row.folio_id,
        "portfolio_id": row.portfolio_id,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def preview_redemption_verification(user, redemption_id, data: dict) -> dict:
    row = _owned(user, redemption_id)
    if row.completed_transaction_id is not None:
        raise PendingRedemptionError(
            "This redemption already has its verified sale.",
            status_code=409,
            code="already_verified",
        )
    nav = _bound_nav(row, data)
    amount_class = _amount_class(data)
    fees = _fees(data)
    market = None
    gap = None
    ready = False
    classification_required = False
    classes: list[str] = []
    charge = None
    direction = None
    if nav is not None and row.receipt_amount is not None:
        amount = preview_confirmed_amount(
            nav=nav,
            units=Decimal(row.units),
            paid_value=Decimal(row.receipt_amount),
            txn_type="SELL",
        )
        market = amount["market_value"]
        gap = amount["difference"]
        direction = amount["direction"]
        classification_required = amount["classification_required"]
        classes = amount["classes"]
        charge = amount["charge_amount"]
        try:
            _classification(nav, Decimal(row.units), Decimal(row.receipt_amount), data)
            ready = True
        except PendingRedemptionError:
            ready = False
    return {
        "pending_redemption_id": row.id,
        "execution_date": row.execution_date.isoformat(),
        "units": format(row.units, "f"),
        "nav": _fmt_nav(nav),
        "proceeds": _fmt_money(row.receipt_amount),
        "market_value": _fmt_money(market) if market is not None else None,
        "difference": _fmt_money(gap) if gap is not None else None,
        "direction": direction,
        "classification_required": classification_required,
        "classes": classes,
        "charge_amount": _fmt_money(charge) if charge is not None else None,
        "amount_difference_class": amount_class,
        "fees": None if fees is None else _fmt_money(fees),
        "sale_ready": ready,
        "nav_ready": nav is not None,
        "revision": _verification_revision(row, nav, amount_class, fees),
        "writes": False,
    }


def _link_cash(row: PendingMutualFundRedemption, txn: Transaction) -> None:
    entry = row.cash_entry
    if entry is None:
        return
    entry.entry_type = CashEntryType.SELL_SETTLEMENT
    entry.linked_transaction = txn
    entry.save(update_fields=["entry_type", "linked_transaction", "updated_at"])


def _same_verification(row: PendingMutualFundRedemption, data: dict, nav) -> bool:
    if nav is None or row.verified_nav is None or Decimal(row.verified_nav) != nav:
        return False
    if row.completed_transaction_id is None:
        return _amount_class(data) == "" and _fees(data) in (None, Decimal("0.0000"))
    detail = getattr(row.completed_transaction, "mutual_fund_detail", None)
    if detail is None:
        detail = row.completed_transaction.mutual_fund_detail
    fees = _fees(data)
    stored_fees = Decimal(row.completed_transaction.fees or 0).quantize(_MONEY)
    posted = Decimal("0.0000") if fees is None else fees
    return _amount_class(data) == (detail.amount_difference_class or "") and posted == stored_fees


def _create_sale(row: PendingMutualFundRedemption, user, amount_class: str, fees: Decimal) -> Transaction:
    nav = Decimal(row.verified_nav)
    units = Decimal(row.units)
    receipt = Decimal(row.receipt_amount)
    market = calculate_mutual_fund_market_value(nav, units)
    guard_mutual_fund_units(
        folio=row.folio,
        exclude_id=-row.id,
        candidate_day=row.execution_date,
        candidate_side=TransactionType.SELL,
        candidate_units=units,
        candidate_order=row.unit_order,
    )
    txn = Transaction.objects.create(
        portfolio_id=row.portfolio_id,
        asset_symbol=row.folio.asset.symbol,
        date=row.execution_date,
        type=TransactionType.SELL,
        quantity=units,
        price_per_share=nav,
        currency="INR",
        fees=fees,
        actual_cash_received=receipt,
    )
    MutualFundTransactionDetail.objects.create(
        transaction=txn,
        folio=row.folio,
        investment_date=row.receipt_date,
        nav_date=row.execution_date,
        nav=nav,
        units_allotted=units,
        paid_value=receipt,
        market_value=market,
        nav_verification_status=NavVerificationStatus.VERIFIED,
        nav_verification_message="Verified from the cached NAV on the execution date.",
        nav_source=MutualFundNavSource.PROVIDER_CACHE,
        amount_difference_class=amount_class,
    )
    row.completed_transaction = txn
    row.completed_at = timezone.now()
    row.save(update_fields=["completed_transaction", "completed_at", "updated_at"])
    _link_cash(row, txn)
    _audit(row, "sale_posted", user, _snapshot(row))
    get_transaction(user, txn.id)
    return txn


def _reload(row: PendingMutualFundRedemption) -> PendingMutualFundRedemption:
    return PendingMutualFundRedemption.objects.select_related(
        "folio",
        "folio__asset",
        "folio__asset__mutual_fund_profile",
        "portfolio",
        "cash_entry",
        "completed_transaction",
        "completed_transaction__mutual_fund_detail",
    ).get(pk=row.pk)


@db_transaction.atomic
def confirm_redemption_verification(user, redemption_id, data: dict) -> tuple[PendingMutualFundRedemption, bool]:
    row = (
        PendingMutualFundRedemption.objects.select_for_update(of=("self",))
        .select_related(
            "folio",
            "folio__asset",
            "folio__asset__mutual_fund_profile",
            "portfolio",
            "cash_entry",
            "completed_transaction",
        )
        .filter(pk=_owned(user, redemption_id).id, user=user)
        .first()
    )
    if row is None:
        raise PendingRedemptionError("Executed redemption not found.", status_code=404)
    request_id = _request_id(data)
    nav = _bound_nav(row, data)
    amount_class = _amount_class(data)
    fees = _fees(data)
    expected = _verification_revision(row, nav, amount_class, fees)
    if row.verified_nav is not None or row.completed_transaction_id is not None:
        if request_id and row.verification_request_id == request_id and _same_verification(row, data, nav):
            return _reload(row), True
        if request_id and row.verification_request_id == request_id:
            raise PendingRedemptionError(
                "This verification request was already used with different details.",
                status_code=409,
                code="verification_conflict",
            )
        raise PendingRedemptionError(
            "This redemption already has its verified NAV.",
            status_code=409,
            code="already_verified",
        )
    if str(data.get("revision") or "") != expected:
        raise PendingRedemptionError(
            "The verification preview is stale. Preview the redemption again.",
            status_code=409,
            code="stale_revision",
        )
    if nav is None:
        raise PendingRedemptionError(
            "Exact-date cached NAV is required. Unknown value is left unavailable, not zero."
        )
    amount_class_stored = ""
    stored_fees = Decimal("0.0000")
    if row.receipt_amount is not None:
        amount_class_stored, stored_fees = _classification(
            nav, Decimal(row.units), Decimal(row.receipt_amount), data
        )
    list(type(row.folio).objects.select_for_update().filter(pk=row.folio_id))
    row.verified_nav = nav
    row.verification_request_id = request_id
    row.revision += 1
    row.save(update_fields=["verified_nav", "verification_request_id", "revision", "updated_at"])
    _audit(row, "nav_verified", user, _snapshot(row))
    if row.receipt_amount is not None:
        _create_sale(row, user, amount_class_stored, stored_fees)
    return _reload(row), False


def preview_redemption_receipt(user, redemption_id, data: dict) -> dict:
    row = _owned(user, redemption_id)
    if row.settlement == PendingMutualFundRedemption.Settlement.RECEIVED:
        raise PendingRedemptionError(
            "This redemption already has its receipt.",
            status_code=409,
            code="already_received",
        )
    amount = _money(data.get("receipt_amount"), "Receipt amount")
    day = _date(data.get("receipt_date"), "Receipt date")
    if day < row.execution_date:
        raise PendingRedemptionError("The receipt date cannot be before the execution date.")
    if day > current_date():
        raise PendingRedemptionError("The receipt date cannot be in the future.", code="future_receipt")
    preview = None
    ready = row.verified_nav is None
    if row.verified_nav is not None:
        preview = _sale_preview(row, amount)
        try:
            _classification(Decimal(row.verified_nav), Decimal(row.units), amount, data)
            ready = True
        except PendingRedemptionError:
            ready = False
    return {
        "pending_redemption_id": row.id,
        "receipt_amount": format(amount, "f"),
        "receipt_date": day.isoformat(),
        "proceeds": format(amount, "f"),
        "sale_preview": preview,
        "ready": ready,
        "revision": row.revision,
        "writes": False,
        "counts_as_cash": bool(row.portfolio.cash_aware_enabled),
    }


def _same_receipt(row: PendingMutualFundRedemption, amount: Decimal, day: date) -> bool:
    if row.receipt_amount is None or row.receipt_date is None:
        return False
    return Decimal(row.receipt_amount) == amount and row.receipt_date == day


@db_transaction.atomic
def confirm_redemption_receipt(user, redemption_id, data: dict) -> tuple[PendingMutualFundRedemption, bool]:
    row = (
        PendingMutualFundRedemption.objects.select_for_update(of=("self",))
        .select_related(
            "folio",
            "folio__asset",
            "folio__asset__mutual_fund_profile",
            "portfolio",
            "cash_entry",
            "completed_transaction",
        )
        .filter(pk=_owned(user, redemption_id).id, user=user)
        .first()
    )
    if row is None:
        raise PendingRedemptionError("Executed redemption not found.", status_code=404)
    request_id = _request_id(data)
    amount = _money(data.get("receipt_amount"), "Receipt amount")
    day = _date(data.get("receipt_date"), "Receipt date")
    try:
        revision = int(data.get("revision"))
    except (TypeError, ValueError) as exc:
        raise PendingRedemptionError(
            "The receipt preview is stale. Preview the receipt again.",
            status_code=409,
            code="stale_revision",
        ) from exc
    if row.settlement == PendingMutualFundRedemption.Settlement.RECEIVED:
        if request_id and row.receipt_request_id == request_id and _same_receipt(row, amount, day):
            return _reload(row), True
        if request_id and row.receipt_request_id == request_id:
            raise PendingRedemptionError(
                "This receipt request was already used with different details.",
                status_code=409,
                code="receipt_conflict",
            )
        raise PendingRedemptionError(
            "This redemption already has its receipt.",
            status_code=409,
            code="already_received",
        )
    if revision != row.revision:
        raise PendingRedemptionError(
            "The receipt preview is stale. Preview the receipt again.",
            status_code=409,
            code="stale_revision",
        )
    if day < row.execution_date:
        raise PendingRedemptionError("The receipt date cannot be before the execution date.")
    if day > current_date():
        raise PendingRedemptionError("The receipt date cannot be in the future.", code="future_receipt")
    list(type(row.folio).objects.select_for_update().filter(pk=row.folio_id))
    _observed_ok(row.portfolio, day, data)
    row.settlement = PendingMutualFundRedemption.Settlement.RECEIVED
    row.receipt_amount = amount
    row.receipt_date = day
    row.receipt_request_id = request_id
    row.revision += 1
    _post_receipt_cash(row, amount, day)
    row.save(
        update_fields=[
            "settlement",
            "statement_net_receivable",
            "receipt_amount",
            "receipt_date",
            "receipt_request_id",
            "revision",
            "cash_entry",
            "updated_at",
        ]
    )
    _audit(row, "receipt", user, _snapshot(row))
    if row.verified_nav is not None and row.completed_transaction_id is None:
        amount_class, stored_fees = _classification(
            Decimal(row.verified_nav), Decimal(row.units), amount, data
        )
        _create_sale(row, user, amount_class, stored_fees)
    return _reload(row), False


def redemption_sale_is_locked(transaction_id: int) -> bool:
    return PendingMutualFundRedemption.objects.filter(completed_transaction_id=transaction_id).exists()


@db_transaction.atomic
def correct_redemption(user, redemption_id, data):
    """Correct source details without undoing an actual receipt or an executed sale."""
    owned = _owned(user, redemption_id)
    row = PendingMutualFundRedemption.objects.select_for_update().get(pk=owned.id)
    if row.completed_transaction_id is not None or row.verified_nav is not None:
        raise PendingRedemptionError("Verified redemptions require the owning sale correction workflow.", status_code=409)
    if str(data.get("revision")) != str(row.revision):
        raise PendingRedemptionError("The correction is stale. Reload the redemption.", status_code=409, code="stale_revision")
    reason = str(data.get("reason") or "").strip()
    if not reason:
        raise PendingRedemptionError("A source-backed correction reason is required.")
    allowed = {"revision", "reason", "execution_date", "units", "statement_net_receivable"}
    if set(data) - allowed:
        raise PendingRedemptionError("Receipt cash and scheme/folio identity cannot be changed by this correction.")
    before = _snapshot(row)
    day = _date(data.get("execution_date", row.execution_date), "Execution date")
    units = _units(data.get("units", row.units))
    if day > current_date() or (row.receipt_date and day > row.receipt_date):
        raise PendingRedemptionError("Execution must be on or before today and the recorded receipt.")
    list(type(row.folio).objects.select_for_update().filter(pk=row.folio_id))
    guard_mutual_fund_units(folio=row.folio, exclude_id=-row.id, candidate_day=day,
                           candidate_side=TransactionType.SELL, candidate_units=units, candidate_order=row.unit_order)
    row.execution_date = day
    row.units = units
    if "statement_net_receivable" in data:
        if row.settlement != row.Settlement.AWAITING:
            raise PendingRedemptionError("A received redemption no longer has a receivable.")
        row.statement_net_receivable = _optional_money(data["statement_net_receivable"], "Statement net receivable")
    row.revision += 1
    row.save()
    _audit(row, "corrected", user, {"reason": reason, "before": before, "after": _snapshot(row)})
    return _reload(row)
