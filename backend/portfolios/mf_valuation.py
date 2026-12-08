"""
Adapt loaded MF transactions to the scoped valuation in ``finance.mutual_fund_valuation``.

Provider NAVs come from cached HistoricalPrice rows. A provisional NAV recorded on
a BUY or SELL applies only to that transaction's folio (portfolio + scheme + folio
number) from its NAV date until the next cached provider NAV. Reads loaded
transactions only.

Holdings, Summary and value history share this decision; series consumers report
``PROVISIONAL_SERIES_WARNING`` when an emitted point used a provisional NAV.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from finance.mutual_fund_units import FolioUnitEvent, timeline_is_oversold
from transactions.mf_unit_guard import UNIT_ORDER_SCALE
from finance.pending_redemption import PricedLotEvent, UnpricedRedemption
from finance.mutual_fund_valuation import (
    MutualFundHoldingValuation,
    MutualFundUnitEvent,
    ScopedMutualFundValuation,
    ValuationLeg,
    valuation_legs,
    value_scoped_mutual_fund_holding,
)
from finance.types import TransactionType
from transactions.models import MutualFundNavSource

PROVISIONAL_SERIES_WARNING = (
    "Some portfolio values in this range use unverified provisional mutual fund NAVs; "
    "results are not fully verified."
)


def _redemption_context(db_txns):
    from transactions.models import PendingMutualFundRedemption

    folio_ids = set()
    txn_ids = []
    for txn in db_txns:
        detail = getattr(txn, "mutual_fund_detail", None)
        if detail is None:
            continue
        folio_ids.add(detail.folio_id)
        txn_ids.append(txn.id)
    if not folio_ids:
        return [], {}
    open_rows = list(
        PendingMutualFundRedemption.objects.filter(
            folio_id__in=folio_ids,
            completed_transaction_id__isnull=True,
        )
    )
    orders = {
        row.completed_transaction_id: row.unit_order
        for row in PendingMutualFundRedemption.objects.filter(
            completed_transaction_id__in=txn_ids
        )
    }
    return open_rows, orders


def holding_has_open_redemption(db_txns) -> bool:
    open_rows, _orders = _redemption_context(db_txns)
    return bool(open_rows)


def open_redemption_units_by_portfolio(db_txns) -> dict[int, Decimal]:
    open_rows, _orders = _redemption_context(db_txns)
    totals: dict[int, Decimal] = {}
    for row in open_rows:
        totals[row.portfolio_id] = totals.get(row.portfolio_id, Decimal("0")) + Decimal(row.units)
    return totals


def redemption_lot_adjustment(db_txns):
    """Priced lots plus open redemptions, or None when the priced FIFO path is enough."""
    open_rows, orders = _redemption_context(db_txns)
    if not open_rows and not orders:
        return None
    priced = []
    for txn in db_txns:
        if txn.type not in (TransactionType.BUY.value, TransactionType.SELL.value):
            continue
        priced.append(
            PricedLotEvent(
                day=txn.date,
                order=orders.get(txn.id, txn.id * UNIT_ORDER_SCALE),
                side=txn.type,
                units=Decimal(txn.quantity),
                price=Decimal(txn.price_per_share or 0),
            )
        )
    unpriced = [
        UnpricedRedemption(
            day=row.execution_date,
            order=row.unit_order,
            units=Decimal(row.units),
            identity=row.id,
        )
        for row in open_rows
    ]
    return priced, unpriced


def mutual_fund_recorded_oversold(db_txns) -> bool:
    """Whether one folio's stored BUY/SELL rows are short in NAV-date then id order.

    Reads do not rewrite those rows. Callers pass one portfolio, scheme, and folio.
    Open executed redemptions count as sales until a verified sale replaces them.
    """
    open_rows, orders = _redemption_context(db_txns)
    events: list[FolioUnitEvent] = []
    for txn in db_txns:
        if txn.type not in (TransactionType.BUY.value, TransactionType.SELL.value):
            continue
        detail = txn.mutual_fund_detail
        events.append(
            FolioUnitEvent(
                identity=txn.id,
                day=detail.nav_date,
                side=txn.type,
                units=Decimal(detail.units_allotted),
                order=orders.get(txn.id, txn.id * UNIT_ORDER_SCALE),
            )
        )
    for row in open_rows:
        events.append(
            FolioUnitEvent(
                identity=-row.id,
                day=row.execution_date,
                side=TransactionType.SELL.value,
                units=Decimal(row.units),
                order=row.unit_order,
            )
        )
    return timeline_is_oversold(events)


def mutual_fund_unit_events(db_txns) -> list[MutualFundUnitEvent]:
    open_rows, orders = _redemption_context(db_txns)
    events: list[MutualFundUnitEvent] = []
    for txn in db_txns:
        if txn.type not in (TransactionType.BUY.value, TransactionType.SELL.value):
            continue
        detail = txn.mutual_fund_detail
        events.append(
            MutualFundUnitEvent(
                trade_date=txn.date,
                sequence=orders.get(txn.id, txn.id * UNIT_ORDER_SCALE),
                folio_id=detail.folio_id,
                type=TransactionType(txn.type),
                units=Decimal(txn.quantity),
                nav_date=detail.nav_date,
                nav=Decimal(detail.nav),
                provisional=detail.nav_source == MutualFundNavSource.PROVISIONAL_USER,
            )
        )
    for row in open_rows:
        events.append(
            MutualFundUnitEvent(
                trade_date=row.execution_date,
                sequence=row.unit_order,
                folio_id=row.folio_id,
                type=TransactionType.SELL,
                units=Decimal(row.units),
                nav_date=row.execution_date,
                nav=None,
                provisional=False,
            )
        )
    return events


def mutual_fund_valuation_legs(db_txns) -> list[ValuationLeg]:
    return valuation_legs(mutual_fund_unit_events(db_txns))


def scoped_mutual_fund_valuation(
    db_txns,
    finance_txns,
    *,
    provider_point: tuple[date, Decimal] | None,
) -> ScopedMutualFundValuation:
    """Current valuation for one MF holding group (DB already loaded)."""
    return value_scoped_mutual_fund_holding(
        mutual_fund_unit_events(db_txns),
        finance_txns,
        provider_point=provider_point,
        lot_adjustment=redemption_lot_adjustment(db_txns),
    )


def provisional_valuation_warnings(
    valuation: MutualFundHoldingValuation, *, scheme: str, folio_number: str
) -> list[str]:
    warnings = [
        f"Mutual fund {scheme} folio {folio_number} is valued with an unverified provisional NAV "
        f"from {d.isoformat()}"
        for d in valuation.provisional_dates
    ]
    warnings += [
        f"Mutual fund {scheme} folio {folio_number} has conflicting provisional NAVs on "
        f"{d.isoformat()}; value unavailable"
        for d in valuation.conflict_dates
    ]
    return warnings


def provisional_series_warnings(points, *, start_iso: str | None = None) -> list[str]:
    """Quality warning when any emitted value-series point used a provisional NAV."""
    if any(
        p.get("nav_provisional") and (start_iso is None or p["date"] >= start_iso)
        for p in points
    ):
        return [PROVISIONAL_SERIES_WARNING]
    return []
