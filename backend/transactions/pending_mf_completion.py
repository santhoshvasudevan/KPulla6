"""Confirm a paid pending purchase without posting its cash again."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal

from django.db import transaction as db_transaction
from django.utils import timezone

from cash.models import CashEntryType
from finance.mutual_fund_amounts import (
    ClassifiedAmountError,
    classified_fees,
    preview_confirmed_amount,
)
from finance.mutual_fund_valuation import calculate_mutual_fund_market_value
from portfolios.dates import current_date
from transactions.mf_nav_validation import cached_nav_for_date
from transactions.mf_provisional import has_provisional_request
from transactions.mf_unit_guard import guard_mutual_fund_units
from transactions.models import (
    MutualFundTransactionDetail,
    PendingMutualFundPurchase,
    Transaction,
    TransactionType,
)
from transactions.mutual_fund_services import (
    _nav_verification_for,
    _provenance_fields,
    validate_mutual_fund_transaction_payload,
)
from transactions.pending_mf_purchase import PendingPurchaseError, _blank, _date
from transactions.services import get_transaction

_UNITS = Decimal("0.00000001")
_NAV = Decimal("0.000001")
_CASH = Decimal("0.0001")


def _owned(user, purchase_id) -> PendingMutualFundPurchase:
    try:
        purchase_id = int(purchase_id)
    except (TypeError, ValueError) as exc:
        raise PendingPurchaseError("Pending purchase id is required.") from exc
    row = (
        PendingMutualFundPurchase.objects.select_related(
            "folio",
            "folio__asset",
            "folio__asset__mutual_fund_profile",
            "cash_entry",
            "completed_transaction",
            "completed_transaction__mutual_fund_detail",
        )
        .filter(pk=purchase_id, user=user)
        .first()
    )
    if row is None:
        raise PendingPurchaseError("Pending purchase not found.", status_code=404)
    return row


def _scheme_name(row: PendingMutualFundPurchase) -> str:
    profile = getattr(row.folio.asset, "mutual_fund_profile", None)
    return profile.scheme_name if profile is not None else row.folio.asset.display_name


def _units(value):
    if _blank(value):
        return None
    try:
        units = Decimal(str(value)).quantize(_UNITS)
    except Exception as exc:
        raise PendingPurchaseError("Statement units must be a positive number.") from exc
    if units <= 0:
        raise PendingPurchaseError("Statement units must be a positive number.")
    return units


def _nav_date(row, data) -> date:
    if not _blank(data.get("nav_date")):
        return _date(data.get("nav_date"), "NAV date")
    if row.nav_date is not None:
        return row.nav_date
    raise PendingPurchaseError("NAV date is required.")


def _money(value: Decimal) -> str:
    return format(Decimal(value).quantize(_CASH), "f")


def _statement_nav(data):
    if "statement_nav" not in data or _blank(data.get("statement_nav")):
        return None
    try:
        nav = Decimal(str(data.get("statement_nav"))).quantize(_NAV)
    except Exception as exc:
        raise PendingPurchaseError("statement_nav must be a number.") from exc
    if nav <= 0:
        raise PendingPurchaseError("statement_nav must be greater than 0.")
    return nav


def _consent(data, key: str) -> bool:
    return data.get(key) is True


def _revision(
    row,
    *,
    nav_date,
    nav,
    units,
    amount_class,
    fees,
    attempt_id,
    statement_nav,
    data,
) -> str:
    payload = {
        "id": row.id,
        "portfolio_id": row.portfolio_id,
        "paid_value": _money(row.paid_value),
        "investment_date": row.investment_date.isoformat(),
        "cash_entry_id": row.cash_entry_id,
        "cash_amount": _money(row.cash_entry.amount) if row.cash_entry_id else None,
        "nav_date": nav_date.isoformat(),
        "nav": format(nav.quantize(_NAV), "f") if nav is not None else None,
        "units": format(units, "f") if units is not None else None,
        "amount_class": amount_class or "",
        "fees": None if fees is None else _money(fees),
        "statement_nav": None if statement_nav is None else format(statement_nav, "f"),
        "confirm_provisional_nav": _consent(data, "confirm_provisional_nav"),
        "confirm_paid_value": _consent(data, "confirm_paid_value"),
        "attempt_id": None if not attempt_id else str(attempt_id),
        "folio_id": row.folio_id,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _bound_nav(row, data, nav_date):
    """Cached NAV wins. A provisional NAV is only the bound value while the cache is empty."""
    cached = cached_nav_for_date(scheme_code=row.folio.asset.symbol, nav_date=nav_date)
    if cached is not None:
        return cached, cached, None
    if not has_provisional_request(data):
        return None, None, None
    attempt = data.get("provisional_attempt_id")
    bound = None
    if not _blank(data.get("provisional_nav")):
        try:
            bound = Decimal(str(data.get("provisional_nav")))
        except Exception as exc:
            raise PendingPurchaseError("provisional_nav must be a number.") from exc
    return None, bound, attempt


def _amount_class(data) -> str:
    return str(data.get("amount_difference_class") or "").strip()


def _fees(data):
    if "fees" not in data or _blank(data.get("fees")):
        return None
    try:
        return Decimal(str(data.get("fees"))).quantize(_CASH)
    except Exception as exc:
        raise PendingPurchaseError("Fees must be an amount.") from exc


def _classification_holds(amount, *, nav, units, amount_class, fees) -> bool:
    if amount is None or nav is None or units is None:
        return False
    if not amount["classification_required"]:
        return not amount_class and (fees is None or fees == 0)
    if not amount_class:
        return False
    try:
        classified_fees(
            nav=nav,
            units=units,
            paid_value=amount["paid_value"],
            txn_type="BUY",
            amount_class=amount_class,
            fees=fees,
        )
    except ClassifiedAmountError:
        return False
    return True


def preview_pending_mf_completion(user, purchase_id, data: dict) -> dict:
    """Read-only completion figures. Does not infer units or write a holding."""
    row = _owned(user, purchase_id)
    if row.completed_transaction_id is not None:
        raise PendingPurchaseError(
            "This purchase is already completed.",
            status_code=409,
            code="already_completed",
        )
    nav_date = _nav_date(row, data)
    units = _units(data.get("units_allotted"))
    cached, nav, attempt_id = _bound_nav(row, data, nav_date)
    amount_class = _amount_class(data)
    fees = _fees(data)
    statement_nav = _statement_nav(data)
    price = cached if cached is not None else nav
    market = None
    amount = None
    if price is not None and units is not None:
        market = calculate_mutual_fund_market_value(price, units)
        amount = preview_confirmed_amount(
            nav=price,
            units=units,
            paid_value=row.paid_value,
            txn_type="BUY",
            statement_nav=statement_nav,
        )
    future_nav = nav_date > current_date()
    ready = (not future_nav) and _classification_holds(
        amount, nav=price, units=units, amount_class=amount_class, fees=fees
    )
    return {
        "pending_purchase_id": row.id,
        "portfolio_id": row.portfolio_id,
        "scheme_code": row.folio.asset.symbol,
        "scheme_name": _scheme_name(row),
        "folio_number": row.folio.folio_number,
        "investment_date": row.investment_date.isoformat(),
        "paid_value": format(row.paid_value, "f"),
        "nav_date": nav_date.isoformat(),
        "nav": format(nav, "f") if nav is not None else None,
        "units_allotted": format(units, "f") if units is not None else None,
        "market_value": format(market, "f") if market is not None else None,
        "difference": format(amount["difference"], "f") if amount else None,
        "direction": amount["direction"] if amount else None,
        "charge_amount": format(amount["charge_amount"], "f") if amount and amount["charge_amount"] is not None else None,
        "classification_required": bool(amount and amount["classification_required"]),
        "classes": amount["classes"] if amount else [],
        "amount_difference_class": amount_class,
        "fees": None if fees is None else _money(fees),
        "statement_nav": None if statement_nav is None else format(statement_nav, "f"),
        "statement_conflict": bool(amount and amount["statement_conflict"]),
        "future_nav": future_nav,
        "cash_entry_id": row.cash_entry_id,
        "revision": _revision(
            row,
            nav_date=nav_date,
            nav=nav,
            units=units,
            amount_class=amount_class,
            fees=fees,
            attempt_id=attempt_id,
            statement_nav=statement_nav,
            data=data,
        ),
        "ready": ready,
        "writes": False,
    }


def _completion_payload(row: PendingMutualFundPurchase, *, replayed: bool) -> dict:
    detail = row.completed_transaction.mutual_fund_detail
    return {
        "pending_purchase_id": row.id,
        "transaction_id": row.completed_transaction_id,
        "portfolio_id": row.portfolio_id,
        "cash_entry_id": row.cash_entry_id,
        "investment_date": detail.investment_date.isoformat(),
        "nav_date": detail.nav_date.isoformat(),
        "paid_value": format(detail.paid_value, "f"),
        "nav": format(detail.nav, "f"),
        "units_allotted": format(detail.units_allotted, "f"),
        "market_value": format(detail.market_value, "f"),
        "fees": format(row.completed_transaction.fees, "f"),
        "amount_difference_class": detail.amount_difference_class,
        "replayed": replayed,
    }


def _same_reviewed(row: PendingMutualFundPurchase, data: dict) -> bool:
    """True when this request repeats the units, date, class, fees, and statement NAV already stored."""
    detail = getattr(row.completed_transaction, "mutual_fund_detail", None)
    if detail is None:
        return False
    try:
        nav_date = _nav_date(row, data)
        units = _units(data.get("units_allotted"))
        amount_class = _amount_class(data)
        fees = _fees(data)
        statement_nav = _statement_nav(data)
    except PendingPurchaseError:
        return False
    if units is None or nav_date != detail.nav_date or units != detail.units_allotted:
        return False
    if amount_class != (detail.amount_difference_class or ""):
        return False
    stored_fees = Decimal(row.completed_transaction.fees or 0).quantize(_CASH)
    posted_fees = Decimal("0.0000") if fees is None else fees
    if posted_fees != stored_fees:
        return False
    stored_statement = detail.statement_nav
    if statement_nav is None or stored_statement is None:
        return statement_nav is None and stored_statement is None
    return statement_nav == Decimal(stored_statement).quantize(_NAV)


def _link_original_cash(row: PendingMutualFundPurchase, txn: Transaction) -> None:
    entry = row.cash_entry
    if entry is None:
        if row.portfolio.cash_aware_enabled:
            raise PendingPurchaseError(
                "The original payment is missing, so this purchase cannot be completed.",
                status_code=409,
                code="missing_payment",
            )
        return
    entry.entry_type = CashEntryType.BUY_SETTLEMENT
    entry.linked_transaction = txn
    entry.save(update_fields=["entry_type", "linked_transaction", "updated_at"])


@db_transaction.atomic
def confirm_pending_mf_completion(user, purchase_id, data: dict) -> tuple[PendingMutualFundPurchase, bool]:
    """Create the holding once and keep the original cash row."""
    row = (
        PendingMutualFundPurchase.objects.select_for_update(of=("self",))
        .select_related(
            "folio",
            "folio__asset",
            "folio__asset__mutual_fund_profile",
            "portfolio",
            "cash_entry",
            "completed_transaction",
            "completed_transaction__mutual_fund_detail",
        )
        .filter(pk=_owned(user, purchase_id).id, user=user)
        .first()
    )
    if row is None:
        raise PendingPurchaseError("Pending purchase not found.", status_code=404)
    request_id = str(data.get("client_request_id") or "").strip() or None
    if row.completed_transaction_id is not None:
        if request_id and row.completion_request_id == request_id and _same_reviewed(row, data):
            return row, True
        if request_id and row.completion_request_id == request_id:
            raise PendingPurchaseError(
                "This completion request was already used with different details.",
                status_code=409,
                code="completion_conflict",
            )
        raise PendingPurchaseError(
            "This purchase is already completed.",
            status_code=409,
            code="already_completed",
        )

    nav_date = _nav_date(row, data)
    units = _units(data.get("units_allotted"))
    if units is None:
        raise PendingPurchaseError("Statement units are required. They are not calculated from the payment.")
    cached, nav, attempt_id = _bound_nav(row, data, nav_date)
    amount_class = _amount_class(data)
    fees = _fees(data)
    statement_nav = _statement_nav(data)
    revision = str(data.get("revision") or "")
    expected = _revision(
        row,
        nav_date=nav_date,
        nav=nav,
        units=units,
        amount_class=amount_class,
        fees=fees,
        attempt_id=attempt_id,
        statement_nav=statement_nav,
        data=data,
    )
    if revision != expected:
        raise PendingPurchaseError(
            "The completion preview is stale. Preview the purchase again.",
            status_code=409,
            code="stale_revision",
        )
    if nav_date > current_date():
        raise PendingPurchaseError(
            "A future NAV date cannot complete this purchase.",
            code="future_nav",
        )
    if cached is None and not has_provisional_request(data):
        raise PendingPurchaseError(
            "Exact-date cached NAV is required before this purchase can be completed."
        )
    price = cached if cached is not None else nav
    market = calculate_mutual_fund_market_value(price, units) if price is not None else None
    if price is not None:
        amount = preview_confirmed_amount(
            nav=price,
            units=units,
            paid_value=row.paid_value,
            txn_type="BUY",
            statement_nav=statement_nav,
        )
        if not _classification_holds(
            amount, nav=price, units=units, amount_class=amount_class, fees=fees
        ):
            raise PendingPurchaseError(
                "Confirm the payment difference with a class and fee that match this preview."
            )

    payload_data = {
        "portfolio_id": row.portfolio_id,
        "scheme_code": row.folio.asset.symbol,
        "scheme_name": _scheme_name(row),
        "folio_number": row.folio.folio_number,
        "type": TransactionType.BUY,
        "investment_date": row.investment_date,
        "nav_date": nav_date,
        "units_allotted": units,
        "paid_value": row.paid_value,
        "currency": "INR",
    }
    if market is not None:
        payload_data["market_value"] = market
    if amount_class:
        payload_data["amount_difference_class"] = amount_class
    if fees is not None:
        payload_data["fees"] = fees
    if statement_nav is not None:
        payload_data["statement_nav"] = statement_nav
    if cached is None:
        for key in (
            "provisional_nav",
            "provisional_attempt_id",
            "confirm_provisional_nav",
            "confirm_paid_value",
        ):
            if key in data:
                payload_data[key] = data.get(key)
    payload = validate_mutual_fund_transaction_payload(
        payload_data,
        user_id=user.id,
        allow_provisional=cached is None,
        lock=True,
    )
    if payload.investment_date != row.investment_date or payload.paid_value != row.paid_value:
        raise PendingPurchaseError("The original payment and payment date stay on the completed purchase.")
    guard_mutual_fund_units(
        folio=row.folio,
        candidate_day=payload.nav_date,
        candidate_side=TransactionType.BUY,
        candidate_units=payload.units_allotted,
    )
    nav_status, nav_message = _nav_verification_for(payload)
    txn = Transaction.objects.create(
        portfolio_id=row.portfolio_id,
        asset_symbol=payload.scheme_code,
        date=payload.nav_date,
        type=TransactionType.BUY,
        quantity=payload.units_allotted,
        price_per_share=payload.nav,
        currency="INR",
        fees=payload.fees,
    )
    MutualFundTransactionDetail.objects.create(
        transaction=txn,
        folio=row.folio,
        investment_date=row.investment_date,
        nav_date=payload.nav_date,
        nav=payload.nav,
        units_allotted=payload.units_allotted,
        paid_value=row.paid_value,
        market_value=payload.market_value,
        nav_verification_status=nav_status,
        nav_verification_message=nav_message,
        statement_nav=payload.statement_nav,
        amount_difference_class=payload.amount_difference_class,
        **_provenance_fields(payload, user),
    )
    _link_original_cash(row, txn)
    row.completed_transaction = txn
    row.completion_request_id = request_id
    row.completed_at = timezone.now()
    row.save(update_fields=["completed_transaction", "completion_request_id", "completed_at"])
    completed = PendingMutualFundPurchase.objects.select_related(
        "completed_transaction",
        "completed_transaction__mutual_fund_detail",
        "cash_entry",
    ).get(pk=row.pk)
    get_transaction(user, txn.id)
    return completed, False
