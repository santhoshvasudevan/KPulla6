"""Cash ledger entry classification and external-flow amounts (TWROR / XIRR)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from cash.models import CashEntryType, CashLedgerEntry
from cash.services import historical_cash_ledger_entries
from portfolios.summary_service import norm_display_currency
from fx.lookup import convert_amount_with_fill_from_maps, load_fx_rate_maps

FX_LOOKBACK_DAYS = 7

CASH_AWARE_EXTERNAL_ENTRY_TYPES = frozenset(
    {
        CashEntryType.CASH_DEPOSIT,
        CashEntryType.CASH_WITHDRAWAL,
    }
)

CASH_AWARE_INTERNAL_ENTRY_TYPES = frozenset(
    {
        CashEntryType.BUY_SETTLEMENT,
        CashEntryType.PENDING_MF_PURCHASE,
        CashEntryType.PENDING_MF_REDEMPTION,
        CashEntryType.SELL_SETTLEMENT,
        CashEntryType.TAX_WITHHELD,
        CashEntryType.TAX_RELEASED,
        CashEntryType.DIVIDEND_CASH,
        CashEntryType.INTEREST,
        CashEntryType.COUPON,
        CashEntryType.FEE,
        CashEntryType.FEE_REFUND,
        CashEntryType.TAX,
        CashEntryType.FX_CONVERSION_OUT,
        CashEntryType.FX_CONVERSION_IN,
    }
)

CASH_AWARE_TRANSFER_ENTRY_TYPES = frozenset(
    {
        CashEntryType.TRANSFER_OUT,
        CashEntryType.TRANSFER_IN,
    }
)


def is_cash_aware_external_ledger_entry(
    entry: CashLedgerEntry,
    *,
    internal_broker_savings_ids: set[int] | None = None,
    broker_import_transfer_ids: set[int] | None = None,
) -> bool:
    if entry.linked_transaction_id is not None:
        return False
    if entry.entry_type in CASH_AWARE_TRANSFER_ENTRY_TYPES:
        # Inter-portfolio TRANSFER_IN/OUT stay external at single-portfolio scope.
        # A broker-to-savings leg is one internal movement inside the portfolio.
        # A broker-import transfer stays reviewable and is not external funding.
        if internal_broker_savings_ids is None:
            from cash.broker_savings import broker_savings_broker_entry_ids

            internal_broker_savings_ids = broker_savings_broker_entry_ids([entry.id])
        if entry.id in internal_broker_savings_ids:
            return False
        if broker_import_transfer_ids is None:
            from transactions.broker_stock_import import broker_import_transfer_entry_ids

            broker_import_transfer_ids = broker_import_transfer_entry_ids([entry.id])
        if entry.id in broker_import_transfer_ids:
            return False
        return True
    if entry.transfer_group_id is not None:
        return False
    if entry.entry_type in CASH_AWARE_INTERNAL_ENTRY_TYPES:
        return False
    if entry.entry_type in CASH_AWARE_EXTERNAL_ENTRY_TYPES:
        return True
    if entry.entry_type == CashEntryType.ADJUSTMENT:
        return True
    return False


def twror_flow_amount_from_ledger(entry: CashLedgerEntry) -> Decimal:
    """
    TWROR external flow in native ledger currency.

    Positive = contribution (``CASH_DEPOSIT``), negative = withdrawal.
    Uses signed ``entry.amount`` (deposit +, withdrawal −).
    """
    return entry.amount


def xirr_flow_amount_from_ledger(entry: CashLedgerEntry) -> Decimal:
    """Investor-perspective XIRR flow (deposit negative, withdrawal positive)."""
    return -entry.amount


def build_cash_aware_external_flows(
    portfolio_id: int,
    *,
    calculation_currency: str,
    amount_mapper,
    entries: list[CashLedgerEntry] | None = None,
) -> tuple[dict[date, Decimal], Optional[date]]:
    """
    External cash-ledger flows by date in ``calculation_currency``.

    ``amount_mapper`` maps each entry to a signed native amount (TWROR or XIRR convention).
    Returns ``(flows_by_date, flows_unknown_from)`` where ``flows_unknown_from`` is the
    earliest date with a flow that could not be FX-converted.

    ``entries is None`` loads ledger rows for ``portfolio_id``. An explicit list,
    including an empty list, is used as-is after restoring ``(date, id)`` order.
    """
    if entries is None:
        entries = list(
            CashLedgerEntry.objects.filter(portfolio_id=portfolio_id).order_by(
                "date", "id"
            )
        )
    else:
        entries = sorted(
            (entry for entry in entries if entry.portfolio_id == portfolio_id),
            key=lambda entry: (entry.date, entry.id),
        )
    historical = historical_cash_ledger_entries(entries)
    from cash.broker_savings import broker_savings_broker_entry_ids

    internal_ids = broker_savings_broker_entry_ids([entry.id for entry in historical])
    from transactions.broker_stock_import import broker_import_transfer_entry_ids

    imported_transfer_ids = broker_import_transfer_entry_ids(
        [entry.id for entry in historical]
    )
    external = [
        entry
        for entry in historical
        if is_cash_aware_external_ledger_entry(
            entry,
            internal_broker_savings_ids=internal_ids,
            broker_import_transfer_ids=imported_transfer_ids,
        )
    ]
    if not external:
        return {}, None

    calc_ccy = norm_display_currency(calculation_currency)
    flow_dates = [e.date for e in external]
    fx_pairs: set[tuple[str, str]] = set()
    for entry in external:
        ccy = (entry.currency or calc_ccy).strip().upper()
        if ccy != calc_ccy:
            fx_pairs.add((ccy, calc_ccy))

    fx_start = min(flow_dates) - timedelta(days=FX_LOOKBACK_DAYS)
    fx_end = max(flow_dates)
    fx_maps = load_fx_rate_maps(fx_pairs, fx_start, fx_end) if fx_pairs else {}

    flows_by_date: dict[date, Decimal] = {}
    flows_unknown_from: Optional[date] = None
    for entry in external:
        native = amount_mapper(entry)
        ccy = (entry.currency or calc_ccy).strip().upper()
        if ccy == calc_ccy:
            converted = native
        else:
            converted, _ = convert_amount_with_fill_from_maps(
                native,
                ccy,
                calc_ccy,
                entry.date,
                fx_maps,
            )
            if converted is None:
                flows_unknown_from = (
                    min(flows_unknown_from, entry.date)
                    if flows_unknown_from
                    else entry.date
                )
                continue
            native = converted
        flows_by_date[entry.date] = flows_by_date.get(entry.date, Decimal("0")) + native

    return flows_by_date, flows_unknown_from


def build_cash_aware_twror_external_flows(
    portfolio_id: int,
    *,
    calculation_currency: str,
    entries: list[CashLedgerEntry] | None = None,
) -> tuple[dict[date, Decimal], Optional[date]]:
    return build_cash_aware_external_flows(
        portfolio_id,
        calculation_currency=calculation_currency,
        amount_mapper=twror_flow_amount_from_ledger,
        entries=entries,
    )


def build_cash_aware_xirr_external_flows(
    portfolio_id: int,
    *,
    calculation_currency: str,
    entries: list[CashLedgerEntry] | None = None,
) -> tuple[dict[date, Decimal], bool]:
    """XIRR helper returns ``(flows_by_date, fx_missing)`` for compatibility."""
    flows, unknown = build_cash_aware_external_flows(
        portfolio_id,
        calculation_currency=calculation_currency,
        amount_mapper=xirr_flow_amount_from_ledger,
        entries=entries,
    )
    return flows, unknown is not None
