"""Lock one mutual-fund folio and reject a write that breaks its unit timeline."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from finance.mutual_fund_units import (
    NEW_UNIT_EVENT,
    FolioUnitEvent,
    blocking_shortfall,
    format_units,
)
from transactions.models import Folio, MutualFundTransactionDetail, TransactionType

_NEW_EVENT_ORDER = 10**30
UNIT_ORDER_SCALE = 10**9


class InsufficientUnitsError(Exception):
    code = "insufficient_units"

    def __init__(
        self,
        *,
        detail: str,
        requested: str,
        available: str,
        day: date,
        portfolio_id: int,
        scheme_code: str,
        folio_number: str,
    ):
        super().__init__(detail)
        self.requested = requested
        self.available = available
        self.date = day
        self.scope = {
            "portfolio_id": portfolio_id,
            "scheme_code": scheme_code,
            "folio_number": folio_number,
        }

    def as_row_error(self, row: int) -> dict:
        return {
            "row": row,
            "field": "Units Allotted",
            "message": str(self),
            "code": self.code,
            "requested": self.requested,
            "available": self.available,
            "date": self.date.isoformat(),
            "scope": self.scope,
        }


def _as_date(value) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _events(folio_id: int) -> list[FolioUnitEvent]:
    from transactions.models import PendingMutualFundRedemption

    details = MutualFundTransactionDetail.objects.filter(folio_id=folio_id).select_related(
        "transaction"
    )
    completed = PendingMutualFundRedemption.objects.filter(
        folio_id=folio_id,
        completed_transaction_id__isnull=False,
    )
    sale_order = {
        row.completed_transaction_id: row.unit_order
        for row in completed
    }
    events: list[FolioUnitEvent] = []
    for detail in details:
        txn = detail.transaction
        if txn.type not in {TransactionType.BUY, TransactionType.SELL}:
            continue
        events.append(
            FolioUnitEvent(
                identity=txn.id,
                day=detail.nav_date,
                side=txn.type,
                units=Decimal(detail.units_allotted),
                order=sale_order.get(txn.id, txn.id * UNIT_ORDER_SCALE),
            )
        )
    open_rows = PendingMutualFundRedemption.objects.filter(
        folio_id=folio_id,
        completed_transaction_id__isnull=True,
    )
    for row in open_rows:
        events.append(
            FolioUnitEvent(
                identity=-row.id,
                day=row.execution_date,
                side=TransactionType.SELL,
                units=Decimal(row.units),
                order=row.unit_order,
            )
        )
    return events


def _candidate_event(*, identity: int, day, side: str, units, order: int | None = None) -> FolioUnitEvent:
    if order is None:
        order = _NEW_EVENT_ORDER if identity == NEW_UNIT_EVENT else identity * UNIT_ORDER_SCALE
    return FolioUnitEvent(
        identity=identity,
        day=_as_date(day),
        side=side,
        units=Decimal(units),
        order=order,
    )


def guard_mutual_fund_units(
    *,
    folio: Folio,
    previous_folio: Folio | None = None,
    candidate_day=None,
    candidate_side: str | None = None,
    candidate_units=None,
    candidate_order: int | None = None,
    exclude_id: int | None = None,
) -> None:
    """Validate the folio after this create, edit, move, or delete.

    ``exclude_id`` is the transaction being replaced or removed. A candidate
    describes the replacement; a delete has no candidate. Both folios are
    locked and checked when the write moves portfolio, scheme, or folio number.
    """
    folio_ids = [folio.id]
    if previous_folio is not None and previous_folio.id != folio.id:
        folio_ids.append(previous_folio.id)
    folio_ids = sorted(set(folio_ids))
    list(Folio.objects.select_for_update().filter(id__in=folio_ids).order_by("id"))

    candidate = None
    candidate_identity = None
    if candidate_side is not None:
        candidate_identity = exclude_id if exclude_id is not None else NEW_UNIT_EVENT
        candidate = _candidate_event(
            identity=candidate_identity,
            day=candidate_day,
            side=candidate_side,
            units=candidate_units,
            order=candidate_order,
        )

    for folio_id in folio_ids:
        before = _events(folio_id)
        after = [event for event in before if exclude_id is None or event.identity != exclude_id]
        if candidate is not None and folio_id == folio.id:
            after.append(candidate)
        short = blocking_shortfall(
            before,
            after,
            candidate_identity=candidate.identity if candidate is not None else None,
        )
        if short is None:
            continue
        row = Folio.objects.select_related("asset").get(pk=folio_id)
        scheme_code = row.asset.symbol
        requested = format_units(short.requested)
        available = format_units(short.available)
        if candidate_identity is not None and short.identity == candidate_identity:
            detail = (
                f"This sale requests {requested} units on {short.day.isoformat()}, "
                f"but only {available} are available in this portfolio "
                f"for scheme {scheme_code}, folio {row.folio_number}."
            )
        else:
            detail = (
                f"This change leaves a sale on {short.day.isoformat()} requesting {requested} units "
                f"with only {available} available in this portfolio "
                f"for scheme {scheme_code}, folio {row.folio_number}."
            )
        raise InsufficientUnitsError(
            detail=detail,
            requested=requested,
            available=available,
            day=short.day,
            portfolio_id=row.portfolio_id,
            scheme_code=scheme_code,
            folio_number=row.folio_number,
        )
