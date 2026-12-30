from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from django.core.exceptions import ObjectDoesNotExist
from django.db.models import QuerySet

from cash.services import (
    build_cash_display_summary,
    cash_ledger_inception_date,
    cash_summary_payload,
    merge_cash_into_value_timeseries,
)
from debt.portfolio_value import (
    BankCashHoldingsCalc,
    FixedDepositHoldingsCalc,
    allocation_buckets_payload,
    calculate_allocation_buckets,
    calculate_bank_cash_for_scope,
    calculate_fd_holdings_for_scope,
    merge_fd_bank_into_value_timeseries,
    scope_has_contributing_fixed_deposits,
    value_timeseries_inception_date,
)
from finance.fifo import build_split_adjusted_lot_snapshots, calculate_fifo_cost_basis_metrics
from finance.pending_redemption import invested_by_date
from finance.mutual_fund_cashflows import MutualFundCashflowEvent
from finance.mutual_fund_valuation import (
    DailyMutualFundValue,
    ScopedMutualFundValuation,
    daily_mutual_fund_values,
)
from finance.oversell import detect_oversell
from finance.splits import apply_stock_split_adjustments
from finance.types import TransactionType
from fx.lookup import (
    convert_amount_with_fill_from_maps,
    fx_lookup_from_maps,
    fx_request_cache,
    load_fx_rate_maps,
    load_fx_rate_maps_direct_for_dates,
)
from market_data.nav_lookup import normalize_scheme_code
from market_data.nav_repository import (
    last_mutual_fund_navs_on_or_before,
    latest_mutual_fund_navs_by_scheme,
    list_mutual_fund_navs_for_schemes,
)
from market_data.price_lookup import normalize_asset_symbol
from market_data.price_repository import (
    last_holding_prices_on_or_before,
    latest_holding_prices,
    list_holding_prices_in_range,
)
from market_data.request_cache import latest_observation_cache

from portfolios.bond_valuation import (
    security_price_kinds, bond_purchase_estimate, BOND_PURCHASE_QUALIFIER,
    BOND_PURCHASE_WARNING,
    bond_estimate_warnings,
)
from portfolios import dates as portfolio_dates
from portfolios.mf_valuation import (
    PendingRedemptionInputs,
    mutual_fund_recorded_oversold,
    mutual_fund_valuation_legs,
    provisional_valuation_warnings,
    redemption_lot_adjustment,
    scoped_mutual_fund_valuation,
)
from portfolios.models import Portfolio
from portfolios.realized_breakdown import build_realized_breakdown
from portfolios.scope import ResolvedPortfolioScope
from settings_app.services import get_settings
from transactions.finance_adapter import transaction_to_finance_dto
from transactions.models import Transaction as TransactionModel

MF_BASE_CURRENCY = "INR"
FX_LOOKBACK_DAYS = 7


def _forward_fill_decimal(timeline: dict[date, Decimal], as_of: date) -> Decimal:
    """Last event-based quantity/invested value on or before ``as_of``."""
    result = Decimal("0")
    for event_date in sorted(timeline.keys()):
        if event_date <= as_of:
            result = timeline[event_date]
        else:
            break
    return result


def _last_on_or_before_optional(
    mapping: dict[date, Decimal], as_of: date
) -> Decimal | None:
    result: Decimal | None = None
    for key in sorted(mapping.keys()):
        if key <= as_of:
            result = mapping[key]
        else:
            break
    return result


def _last_on_or_before_optional_str(
    mapping: dict[date, str], as_of: date
) -> str | None:
    result: str | None = None
    for key in sorted(mapping.keys()):
        if key <= as_of:
            result = mapping[key]
        else:
            break
    return result


def _data_load_start(emit_start_date: date | None, inception_date: date) -> date:
    if emit_start_date is None:
        return inception_date
    return emit_start_date - timedelta(days=FX_LOOKBACK_DAYS)


def _norm_ccy(value: str | None) -> str:
    return (value or "EUR").strip().upper() or "EUR"


def _symbol_base_currency(txns: list[TransactionModel]) -> str:
    for txn in txns:
        return _norm_ccy(txn.currency)
    return "EUR"


def _cash_series_currency(all_txns, scope, portfolio_base: str) -> str:
    """Keep a cash-only history in its own currency.

    With no transactions the investment base defaults to EUR. Converting an
    INR ledger into that default, then back, turns a missing rate into a zero.
    """
    if all_txns:
        return portfolio_base
    from cash.models import CashLedgerEntry

    currencies = {
        currency
        for currency in CashLedgerEntry.objects.filter(
            portfolio_id__in=scope.portfolio_ids
        ).values_list("currency", flat=True)
        if currency
    }
    if len(currencies) == 1:
        return next(iter(currencies))
    return portfolio_base


def _portfolio_base_currency(all_txns: list[TransactionModel]) -> str:
    if not all_txns:
        return "EUR"
    first = min(all_txns, key=lambda t: (t.date, t.id))
    return _norm_ccy(first.currency)


def _fifo_eligible_queryset(portfolio_ids: list[int]) -> QuerySet[TransactionModel]:
    return (
        TransactionModel.objects.filter(portfolio_id__in=portfolio_ids)
        .select_related(
            "mutual_fund_detail",
            "mutual_fund_detail__folio",
        )
        .order_by("date", "id")
    )


def _is_mutual_fund_transaction(txn: TransactionModel) -> bool:
    try:
        txn.mutual_fund_detail
    except ObjectDoesNotExist:
        return False
    return True


def _transactions_by_symbol(
    queryset: QuerySet[TransactionModel],
) -> dict[str, list[TransactionModel]]:
    by_symbol: dict[str, list[TransactionModel]] = {}
    for txn in queryset:
        if _is_mutual_fund_transaction(txn):
            continue
        sym = normalize_asset_symbol(txn.asset_symbol)
        by_symbol.setdefault(sym, []).append(txn)
    return by_symbol


def _mf_holding_key(scheme_code: str, folio_number: str) -> str:
    return f"{normalize_scheme_code(scheme_code)}:{folio_number.strip()}"


def transactions_by_mf_holding(
    queryset: QuerySet[TransactionModel],
) -> dict[str, list[TransactionModel]]:
    by_key: dict[str, list[TransactionModel]] = {}
    for txn in queryset:
        if not _is_mutual_fund_transaction(txn):
            continue
        detail = txn.mutual_fund_detail
        key = _mf_holding_key(txn.asset_symbol, detail.folio.folio_number)
        by_key.setdefault(key, []).append(txn)
    return by_key


def _mf_cashflow_events(db_txns: list[TransactionModel]) -> list[MutualFundCashflowEvent]:
    events: list[MutualFundCashflowEvent] = []
    for txn in db_txns:
        if not _is_mutual_fund_transaction(txn):
            continue
        detail = txn.mutual_fund_detail
        if txn.type == TransactionType.BUY.value:
            events.append(
                MutualFundCashflowEvent(
                    flow_date=detail.investment_date,
                    amount=-Decimal(detail.paid_value),
                )
            )
        elif txn.type == TransactionType.SELL.value:
            events.append(
                MutualFundCashflowEvent(
                    flow_date=detail.investment_date,
                    amount=Decimal(detail.paid_value),
                )
            )
    return events


def _convert_mf_amount_to_base(
    amount: Decimal,
    *,
    conv_date: date,
    portfolio_base: str,
    fx_maps: dict,
) -> tuple[Decimal, str]:
    """Convert MF INR amounts into the portfolio base; status follows fx_lookup_from_maps."""
    if portfolio_base == MF_BASE_CURRENCY:
        return amount, "ok"
    converted, fx_st = fx_lookup_from_maps(
        fx_maps, MF_BASE_CURRENCY, portfolio_base, conv_date
    )
    if converted is None:
        return Decimal("0"), "fx_unavailable"
    return amount * converted, fx_st


def _to_fifo_dtos(db_txns: list[TransactionModel]):
    return [
        transaction_to_finance_dto(t)
        for t in db_txns
        if t.type
        in {
            TransactionType.BUY.value,
            TransactionType.SELL.value,
            TransactionType.STOCK_SPLIT.value,
            TransactionType.SECURITY_DELIVERY.value,
            TransactionType.SECURITY_RECEIPT.value,
        }
    ]


@dataclass(frozen=True)
class HoldingsCalcResult:
    total_invested: Decimal
    current_value: Decimal | None
    realized_pl: Decimal
    unrealized_pl: Decimal | None
    total_pl: Decimal | None
    any_fx_missing: bool
    warnings: list[str]
    nav_provisional: bool = False


def _derived_pl(
    current_value: Decimal | None, total_invested: Decimal, realized_pl: Decimal
) -> tuple[Decimal | None, Decimal | None]:
    if current_value is None:
        return None, None
    unrealized = current_value - total_invested
    return unrealized, realized_pl + unrealized


def _merge_optional_current(
    left: Decimal | None, right: Decimal | None
) -> Decimal | None:
    if left is None or right is None:
        return None
    return left + right


def _calculate_holdings(
  by_symbol: dict[str, list[TransactionModel]],
) -> HoldingsCalcResult:
    symbols = list(by_symbol.keys())
    kinds = security_price_kinds(by_symbol)
    latest_rows = latest_holding_prices(
        symbols,
        bond_symbols=kinds.bond_symbols,
        gap_symbols=kinds.gap_symbols,
    )
    total_invested = Decimal("0")
    current_value = Decimal("0")
    realized_pl = Decimal("0")
    any_fx_missing = False
    warnings: list[str] = []

    fx_pairs: set[tuple[str, str]] = set()
    price_dates: list[date] = []
    for sym, txns in by_symbol.items():
        hp = latest_rows.get(sym)
        if hp:
            base = _symbol_base_currency(txns)
            fx_pairs.add((_norm_ccy(hp.currency), base))
            price_dates.append(hp.date)

    today = portfolio_dates.current_date()
    fx_start = min(price_dates) - timedelta(days=7) if price_dates else today - timedelta(days=7)
    fx_maps = load_fx_rate_maps(fx_pairs, fx_start, today)

    for symbol, txns in by_symbol.items():
        sym = normalize_asset_symbol(symbol)
        hp_row = latest_rows.get(sym)
        current_price: Optional[Decimal] = None
        base_currency = _symbol_base_currency(txns)

        if hp_row is not None:
            current_price = Decimal(hp_row.close_price)
            fx_rate, fx_st = fx_lookup_from_maps(
                fx_maps, _norm_ccy(hp_row.currency), base_currency, hp_row.date
            )
            if fx_rate is None:
                any_fx_missing = True
                current_price = None
            else:
                current_price = current_price * fx_rate
                if fx_st == "filled":
                    pass
        elif sym in kinds.bond_symbols:
            estimate = bond_purchase_estimate(txns, today)
            if estimate is not None:
                current_price, _currency = estimate
                warnings.append(BOND_PURCHASE_WARNING)

        fifo_dtos = _to_fifo_dtos(txns)
        if detect_oversell(fifo_dtos):
            warnings.append(f"Oversell detected for {sym}")

        fifo_metrics = calculate_fifo_cost_basis_metrics(
            fifo_dtos, current_price=current_price
        )
        qty = fifo_metrics.cumulative_qty
        invested = fifo_metrics.cumulative_invested_amount
        cv = (current_price or Decimal("0")) * qty

        total_invested += invested
        current_value += cv
        realized_pl += fifo_metrics.realized_pl

    unrealized_pl, total_pl = _derived_pl(current_value, total_invested, realized_pl)

    return HoldingsCalcResult(
        total_invested=total_invested,
        current_value=current_value,
        realized_pl=realized_pl,
        unrealized_pl=unrealized_pl,
        total_pl=total_pl,
        any_fx_missing=any_fx_missing,
        warnings=warnings,
    )


def _calculate_mf_holdings(
    by_mf: dict[str, list[TransactionModel]],
    *,
    portfolio_base: str,
    pending_redemptions: PendingRedemptionInputs | None = None,
) -> HoldingsCalcResult:
    if not by_mf:
        return HoldingsCalcResult(
            total_invested=Decimal("0"),
            current_value=Decimal("0"),
            realized_pl=Decimal("0"),
            unrealized_pl=Decimal("0"),
            total_pl=Decimal("0"),
            any_fx_missing=False,
            warnings=[],
        )

    schemes = sorted(
        {normalize_scheme_code(txns[0].asset_symbol) for txns in by_mf.values()}
    )
    latest_navs = latest_mutual_fund_navs_by_scheme(schemes)
    today = portfolio_dates.current_date()
    nav_dates: list[date] = []
    for nav in latest_navs.values():
        if nav.date is not None:
            nav_dates.append(nav.date)

    valued: list[tuple[str, list[TransactionModel], list, ScopedMutualFundValuation]] = []
    for _key, txns in by_mf.items():
        scheme = normalize_scheme_code(txns[0].asset_symbol)
        nav_result = latest_navs.get(scheme)
        provider_point = (
            (nav_result.date, nav_result.nav)
            if nav_result is not None and nav_result.status == "ok" and nav_result.nav is not None
            else None
        )
        fifo_txns = _to_fifo_dtos(txns)
        scoped = scoped_mutual_fund_valuation(
            txns,
            fifo_txns,
            provider_point=provider_point,
            pending_redemptions=pending_redemptions,
        )
        if scoped.valuation.nav_date is not None:
            nav_dates.append(scoped.valuation.nav_date)
        valued.append((scheme, txns, fifo_txns, scoped))

    fx_start = min(nav_dates) - timedelta(days=7) if nav_dates else today - timedelta(days=7)
    fx_pairs = {(MF_BASE_CURRENCY, portfolio_base)}
    fx_maps = load_fx_rate_maps(fx_pairs, fx_start, today)

    total_invested = Decimal("0")
    current_value = Decimal("0")
    realized_pl = Decimal("0")
    any_fx_missing = False
    warnings: list[str] = []

    nav_provisional = False
    any_value_missing = False
    for scheme, txns, fifo_txns, scoped in valued:
        valuation = scoped.valuation
        nav_date = valuation.nav_date or today
        if valuation.current_value is None:
            if not valuation.conflict_dates:
                warnings.append(f"Latest cached NAV missing for mutual fund {scheme}")
        if scoped.fifo.cumulative_qty > 0:
            warnings += provisional_valuation_warnings(
                valuation, scheme=scheme, folio_number=txns[0].mutual_fund_detail.folio.folio_number
            )
            nav_provisional = nav_provisional or valuation.provisional

        if mutual_fund_recorded_oversold(txns, pending_redemptions):
            warnings.append(f"Oversell detected for mutual fund {scheme}")

        fifo_metrics = scoped.fifo
        inv_inr = fifo_metrics.cumulative_invested_amount
        real_inr = fifo_metrics.realized_pl
        if fifo_metrics.cumulative_qty > 0 and scoped.current_value is None:
            any_value_missing = True

        inv_base, inv_fx = _convert_mf_amount_to_base(
            inv_inr, conv_date=nav_date, portfolio_base=portfolio_base, fx_maps=fx_maps
        )
        real_base, real_fx = _convert_mf_amount_to_base(
            real_inr, conv_date=nav_date, portfolio_base=portfolio_base, fx_maps=fx_maps
        )
        if inv_fx == "fx_unavailable" or real_fx == "fx_unavailable":
            any_fx_missing = True

        total_invested += inv_base
        realized_pl += real_base

        if fifo_metrics.cumulative_qty > 0 and scoped.current_value is None:
            continue

        cv_inr = scoped.current_value or Decimal("0")
        # Current value uses the portfolio valuation date so carried provisional
        # per-unit NAV does not freeze headline FX (#58).
        cv_base, cv_fx = _convert_mf_amount_to_base(
            cv_inr, conv_date=today, portfolio_base=portfolio_base, fx_maps=fx_maps
        )
        if cv_fx == "fx_unavailable":
            any_fx_missing = True
            any_value_missing = True
            continue
        current_value += cv_base

    if any_value_missing:
        current_value = None
    unrealized_pl, total_pl = _derived_pl(current_value, total_invested, realized_pl)

    return HoldingsCalcResult(
        total_invested=total_invested,
        current_value=current_value,
        realized_pl=realized_pl,
        unrealized_pl=unrealized_pl,
        total_pl=total_pl,
        any_fx_missing=any_fx_missing,
        warnings=warnings,
        nav_provisional=nav_provisional,
    )


def _merge_holdings_results(
    stock: HoldingsCalcResult, mf: HoldingsCalcResult
) -> HoldingsCalcResult:
    total_invested = stock.total_invested + mf.total_invested
    current_value = _merge_optional_current(stock.current_value, mf.current_value)
    realized_pl = stock.realized_pl + mf.realized_pl
    unrealized_pl, total_pl = _derived_pl(current_value, total_invested, realized_pl)
    return HoldingsCalcResult(
        total_invested=total_invested,
        current_value=current_value,
        realized_pl=realized_pl,
        unrealized_pl=unrealized_pl,
        total_pl=total_pl,
        any_fx_missing=stock.any_fx_missing or mf.any_fx_missing,
        warnings=stock.warnings + mf.warnings,
        nav_provisional=stock.nav_provisional or mf.nav_provisional,
    )


def _merge_with_bank_cash(
    base: HoldingsCalcResult, bank: BankCashHoldingsCalc
) -> HoldingsCalcResult:
    """Add bank cash to wealth only. It is not investment cost or unrealized P/L."""
    current_value = _merge_optional_current(base.current_value, bank.current_value)
    return HoldingsCalcResult(
        total_invested=base.total_invested,
        current_value=current_value,
        realized_pl=base.realized_pl + bank.realized_pl,
        unrealized_pl=base.unrealized_pl,
        total_pl=base.total_pl,
        any_fx_missing=base.any_fx_missing or bank.any_fx_missing,
        warnings=base.warnings + bank.warnings,
    )


def _merge_with_fd(
    base: HoldingsCalcResult, fd: FixedDepositHoldingsCalc
) -> HoldingsCalcResult:
    total_invested = base.total_invested + fd.total_invested
    current_value = _merge_optional_current(base.current_value, fd.current_value)
    realized_pl = base.realized_pl + fd.realized_pl
    unrealized_pl, total_pl = _derived_pl(current_value, total_invested, realized_pl)
    return HoldingsCalcResult(
        total_invested=total_invested,
        current_value=current_value,
        realized_pl=realized_pl,
        unrealized_pl=unrealized_pl,
        total_pl=total_pl,
        any_fx_missing=base.any_fx_missing or fd.any_fx_missing,
        warnings=base.warnings + fd.warnings,
    )


def _mf_timeseries_by_date(
    by_mf: dict[str, list[TransactionModel]],
    *,
    inception_date: date,
    today: date,
    portfolio_base: str,
    emit_start_date: date | None = None,
    pending_redemptions: PendingRedemptionInputs | None = None,
) -> dict[date, dict]:
    """Per-day MF portfolio value and invested amount in portfolio_base."""
    if not by_mf:
        return {}

    loop_start = emit_start_date if emit_start_date is not None else inception_date
    load_start = _data_load_start(emit_start_date, inception_date)

    schemes = sorted(
        {normalize_scheme_code(txns[0].asset_symbol) for txns in by_mf.values()}
    )
    hist_navs = list_mutual_fund_navs_for_schemes(schemes, load_start, today)
    if emit_start_date is not None:
        seen_nav = {(normalize_scheme_code(r.asset_symbol), r.date) for r in hist_navs}
        for row in last_mutual_fund_navs_on_or_before(schemes, loop_start):
            key = (normalize_scheme_code(row.asset_symbol), row.date)
            if key not in seen_nav:
                hist_navs.append(row)
        hist_navs.sort(key=lambda r: (r.asset_symbol, r.date))
    nav_dict: dict[str, dict[date, Decimal]] = {}
    for row in hist_navs:
        scheme = normalize_scheme_code(row.asset_symbol)
        nav_dict.setdefault(scheme, {})[row.date] = Decimal(row.close_price)

    fx_pairs = {(MF_BASE_CURRENCY, portfolio_base)}
    fx_start = min(load_start, loop_start - timedelta(days=FX_LOOKBACK_DAYS))
    fx_maps = load_fx_rate_maps(fx_pairs, fx_start, today)

    inv_dict: dict[str, dict[date, Decimal]] = {}
    values_by_key: dict[str, dict[date, DailyMutualFundValue]] = {}
    for key, txns in by_mf.items():
        scheme = normalize_scheme_code(txns[0].asset_symbol)
        adjustment = redemption_lot_adjustment(txns, pending_redemptions)
        if adjustment is None:
            _, inv_dict[key] = build_split_adjusted_lot_snapshots(_to_fifo_dtos(txns))
        else:
            inv_dict[key] = invested_by_date(adjustment[0], adjustment[1])
        values_by_key[key] = daily_mutual_fund_values(
            mutual_fund_valuation_legs(txns, pending_redemptions),
            nav_dict.get(scheme, {}),
            start=loop_start,
            end=today,
        )

    current_state: dict[str, dict] = {}
    for key in by_mf:
        current_state[key] = {
            "inv": _forward_fill_decimal(inv_dict.get(key, {}), loop_start),
        }

    daily: dict[date, dict] = {}
    d = loop_start
    while d <= today:
        daily_value_inr = Decimal("0")
        daily_inv_inr = Decimal("0")
        daily_fx_missing = False
        daily_nav_missing = False
        daily_provisional = False

        for key in by_mf:
            st = current_state[key]
            if d in inv_dict.get(key, {}):
                st["inv"] = inv_dict[key][d]
            daily_inv_inr += st["inv"]
            mf_value = values_by_key[key][d]
            daily_value_inr += mf_value.value
            daily_nav_missing = daily_nav_missing or mf_value.nav_missing
            daily_provisional = daily_provisional or mf_value.provisional

        value_base: Decimal | None = Decimal("0")
        if daily_value_inr > 0:
            converted, fx_st = _convert_mf_amount_to_base(
                daily_value_inr,
                conv_date=d,
                portfolio_base=portfolio_base,
                fx_maps=fx_maps,
            )
            if fx_st == "fx_unavailable":
                daily_fx_missing = True
                value_base = None
            else:
                value_base = converted

        inv_conv, inv_fx_st = _convert_mf_amount_to_base(
            daily_inv_inr, conv_date=d, portfolio_base=portfolio_base, fx_maps=fx_maps
        )
        inv_base = Decimal("0")
        if inv_fx_st == "fx_unavailable":
            daily_fx_missing = True
        else:
            inv_base = inv_conv

        daily[d] = {
            "value": None if daily_fx_missing or daily_nav_missing else value_base,
            "invested": inv_base,
            "fx_missing": daily_fx_missing,
            "nav_missing": daily_nav_missing,
            "nav_provisional": daily_provisional,
        }
        d += timedelta(days=1)

    return daily


def _build_portfolio_value_timeseries(
    all_txns: list[TransactionModel],
    by_symbol: dict[str, list[TransactionModel]],
    by_mf: dict[str, list[TransactionModel]] | None = None,
    *,
    emit_start_date: date | None = None,
    pending_redemptions: PendingRedemptionInputs | None = None,
) -> list[dict]:
    with latest_observation_cache():
        return _build_portfolio_value_timeseries_uncached(
            all_txns,
            by_symbol,
            by_mf,
            emit_start_date=emit_start_date,
            pending_redemptions=pending_redemptions,
        )


def _build_portfolio_value_timeseries_uncached(
    all_txns: list[TransactionModel],
    by_symbol: dict[str, list[TransactionModel]],
    by_mf: dict[str, list[TransactionModel]] | None = None,
    *,
    emit_start_date: date | None = None,
    pending_redemptions: PendingRedemptionInputs | None = None,
) -> list[dict]:
    if not all_txns:
        return []

    by_mf = by_mf or {}
    inception_date = min(t.date for t in all_txns)
    today = portfolio_dates.current_date()
    portfolio_base = _portfolio_base_currency(all_txns)
    loop_start = emit_start_date if emit_start_date is not None else inception_date
    load_start = _data_load_start(emit_start_date, inception_date)
    mf_daily = _mf_timeseries_by_date(
        by_mf,
        inception_date=inception_date,
        today=today,
        portfolio_base=portfolio_base,
        emit_start_date=emit_start_date,
        pending_redemptions=pending_redemptions,
    )

    syms = sorted(by_symbol.keys())
    kinds = security_price_kinds(by_symbol)
    hist_prices = list_holding_prices_in_range(
        syms,
        load_start,
        today,
        bond_symbols=kinds.bond_symbols,
        gap_symbols=kinds.gap_symbols,
    )
    if emit_start_date is not None:
        seen_price = {
            (normalize_asset_symbol(hp.asset_symbol), hp.date) for hp in hist_prices
        }
        for hp in last_holding_prices_on_or_before(
            syms,
            loop_start,
            bond_symbols=kinds.bond_symbols,
            gap_symbols=kinds.gap_symbols,
        ):
            key = (normalize_asset_symbol(hp.asset_symbol), hp.date)
            if key not in seen_price:
                hist_prices.append(hp)
        hist_prices.sort(key=lambda hp: (hp.asset_symbol, hp.date))

    price_dict: dict[str, dict[date, Decimal]] = {}
    price_ccy_dict: dict[str, dict[date, str]] = {}
    fx_pairs: set[tuple[str, str]] = set()

    for hp in hist_prices:
        k = normalize_asset_symbol(hp.asset_symbol)
        price_dict.setdefault(k, {})[hp.date] = Decimal(hp.close_price)
        price_ccy_dict.setdefault(k, {})[hp.date] = _norm_ccy(hp.currency)
        fx_pairs.add((_norm_ccy(hp.currency), portfolio_base))

    for symbol in kinds.bond_symbols:
        fx_pairs.update((_norm_ccy(t.currency), portfolio_base) for t in by_symbol[symbol])

    fx_maps = load_fx_rate_maps(fx_pairs, load_start, today)

    qty_dict: dict[str, dict[date, Decimal]] = {}
    inv_dict: dict[str, dict[date, Decimal]] = {}

    for symbol, txns in by_symbol.items():
        timeline, inv_timeline = build_split_adjusted_lot_snapshots(_to_fifo_dtos(txns))
        qty_dict[symbol] = timeline
        inv_dict[symbol] = inv_timeline

    current_state: dict[str, dict] = {}
    for sym in by_symbol:
        sym_key = normalize_asset_symbol(sym)
        current_state[sym] = {
            "qty": _forward_fill_decimal(qty_dict.get(sym, {}), loop_start),
            "inv": _forward_fill_decimal(inv_dict.get(sym, {}), loop_start),
            "price": _last_on_or_before_optional(price_dict.get(sym_key, {}), loop_start),
            "price_ccy": None,
        }
        if current_state[sym]["price"] is not None:
            current_state[sym]["price_ccy"] = _last_on_or_before_optional_str(
                price_ccy_dict.get(sym_key, {}), loop_start
            )

    timeseries: list[dict] = []
    d = loop_start
    while d <= today:
        daily_value = Decimal("0")
        daily_inv = Decimal("0")
        daily_fx_missing = False
        daily_nav_missing = False
        fx_status = "ok"
        estimated_bonds = []

        for sym in by_symbol:
            if d in qty_dict.get(sym, {}):
                current_state[sym]["qty"] = qty_dict[sym][d]
            if d in inv_dict.get(sym, {}):
                current_state[sym]["inv"] = inv_dict[sym][d]

            sym_key = normalize_asset_symbol(sym)
            if d in price_dict.get(sym_key, {}):
                current_state[sym]["price"] = price_dict[sym_key][d]
                current_state[sym]["price_ccy"] = price_ccy_dict[sym_key][d]

            daily_inv += current_state[sym]["inv"]

            if current_state[sym]["qty"] == 0:
                continue
            price = current_state[sym]["price"]
            price_ccy = current_state[sym]["price_ccy"]
            if price is None and sym_key in kinds.bond_symbols:
                estimate = bond_purchase_estimate(by_symbol[sym], d)
                if estimate is not None:
                    price, price_ccy = estimate
                    estimated_bonds.append(sym_key)
            if price is None:
                continue

            fx_rate, fx_st = fx_lookup_from_maps(
                fx_maps,
                price_ccy,
                portfolio_base,
                d,
            )
            if fx_rate is None:
                daily_fx_missing = True
                fx_status = "fx_unavailable"
                continue
            if fx_st == "filled" and fx_status == "ok":
                fx_status = "filled"

            daily_value += (
                current_state[sym]["qty"] * price * fx_rate
            )

        mf_pt = mf_daily.get(d)
        daily_provisional = False
        if mf_pt is not None:
            daily_inv += mf_pt["invested"]
            daily_nav_missing = mf_pt.get("nav_missing", False)
            daily_provisional = mf_pt.get("nav_provisional", False)
            if mf_pt.get("fx_missing"):
                if mf_pt["value"] is None:
                    daily_fx_missing = True
                    fx_status = "fx_unavailable"
            elif mf_pt["value"] is not None:
                daily_value += mf_pt["value"]

        point = {
            "date": d.isoformat(),
            "portfolio_value": None if daily_fx_missing or daily_nav_missing else float(daily_value),
            "invested_amount": float(daily_inv),
            "fx_status": fx_status,
            "_nav_missing": daily_nav_missing,
        }
        if daily_provisional:
            point["nav_provisional"] = True
        if estimated_bonds:
            point.update(estimated=True, qualifier=BOND_PURCHASE_QUALIFIER,
                         valuation_basis="bond_purchase_price", estimated_symbols=estimated_bonds)
        timeseries.append(point)
        d += timedelta(days=1)

    return timeseries


@dataclass
class PortfolioSummaryResult:
    total_invested: float | None
    current_value: float | None
    realized_pl: float | None
    unrealized_pl: float | None
    total_pl: float | None
    xirr: Optional[float]
    base_currency: str
    display_currency: str
    fx_status: str
    timeseries: list[dict]
    warnings: list[str]
    cash_summary: dict | None = None
    allocation_buckets: dict | None = None
    has_fixed_deposits: bool = False
    nav_provisional: bool = False
    realized_breakdown: dict | None = None
    pending_valuation: dict | None = None


@dataclass(frozen=True)
class CurrentValueResult:
    """Shared Current Value for Summary and Value History terminal alignment.

    ``valuation_fx_status`` reflects only FX needed to express Current Value in
    the display currency (holdings, FD, broker/bank cash, pending). It excludes
    Realized P/L / credited-income FX, which may still make Summary ``fx_status``
    unavailable without blocking chart alignment.
    """

    current_value: float | None
    valuation_fx_status: str
    warnings: list[str]
    base_currency: str
    display_currency: str
    valuation_date: date


@dataclass
class _ScopeValuation:
    """Internal valuation bundle shared by Current Value and Summary builders."""

    current_value: float | None
    valuation_fx_status: str
    holdings_fx_status: str
    valuation_warnings: list[str]
    base_currency: str
    display_currency: str
    valuation_date: date
    total_invested: Decimal | None
    sale_gains_realized: Decimal
    unrealized_pl: Decimal | None
    investment_holdings: HoldingsCalcResult
    fd_holdings: FixedDepositHoldingsCalc
    bank_cash_holdings: BankCashHoldingsCalc
    all_txns: list
    by_symbol: dict
    by_mf: dict
    cash_display: object | None
    cash_summary: dict | None
    pending_display: Decimal | None
    pending_fx_missing: bool
    series_base: str
    headline_cv: Decimal | None
    cost_fx_failed: bool = False
    current_fx_failed: bool = False
    realized_fx_failed: bool = False

    def as_current_value_result(self) -> CurrentValueResult:
        return CurrentValueResult(
            current_value=self.current_value,
            valuation_fx_status=self.valuation_fx_status,
            warnings=list(self.valuation_warnings),
            base_currency=self.base_currency,
            display_currency=self.display_currency,
            valuation_date=self.valuation_date,
        )


def _float(v: Decimal) -> float:
    return float(v)


def _float_optional(v: Decimal | None) -> float | None:
    return None if v is None else float(v)


def _combine_fx_status(statuses: list[str]) -> str:
    if any(s == "fx_unavailable" for s in statuses):
        return "fx_unavailable"
    if any(s == "fx_partial" for s in statuses):
        return "fx_partial"
    if any(s == "filled" for s in statuses):
        return "filled"
    return "ok"


def compute_scope_xirr(
    scope: ResolvedPortfolioScope,
    *,
    display_currency: str | None = None,
    user=None,
) -> Optional[float]:
    """Money-weighted XIRR for the full portfolio scope (inception through today).

    Legacy: BUY/SELL external flows and holdings + FD + included bank terminal.
    Cash-aware: cash ledger deposits/withdrawals and terminal including cash + FD + bank.
    Not sliced by performance ``range``. Shared by summary and analytics Metric Sheet.
    """
    from portfolios.xirr_service import compute_scope_xirr_detail

    return compute_scope_xirr_detail(
        scope, display_currency=display_currency, user=user
    ).value


def _aggregate_timeseries_lists(series_list: list[list[dict]]) -> list[dict]:
    by_date: dict[str, dict] = {}
    for timeseries in series_list:
        for pt in timeseries:
            d = pt["date"]
            if d not in by_date:
                by_date[d] = {
                    "date": d,
                    "portfolio_value": 0.0,
                    "invested_amount": 0.0,
                    "fx_status": "ok",
                    "_pv_known": False,
                    "_pv_unknown": False,
                }
            row = by_date[d]
            if pt.get("nav_provisional"):
                row["nav_provisional"] = True
            if pt.get("estimated"):
                row.update(estimated=True, qualifier=BOND_PURCHASE_QUALIFIER,
                           valuation_basis="bond_purchase_price")
            child_pv = pt.get("portfolio_value")
            # Preserve missing NAV even when FX gaps coexist; FX-only partial
            # aggregation retains its established behavior.
            if pt.get("_nav_missing"):
                row["_pv_unknown"] = True
            if child_pv is not None:
                if row["_pv_known"]:
                    row["portfolio_value"] = float(row["portfolio_value"]) + float(
                        child_pv
                    )
                else:
                    row["portfolio_value"] = float(child_pv)
                    row["_pv_known"] = True
            row["invested_amount"] = float(row["invested_amount"]) + float(
                pt.get("invested_amount") or 0
            )
            row["fx_status"] = _combine_fx_status(
                [row["fx_status"], pt.get("fx_status") or "ok"]
            )
    out: list[dict] = []
    for d in sorted(by_date.keys()):
        row = by_date[d]
        known = row.pop("_pv_known")
        unknown = row.pop("_pv_unknown")
        if unknown or not known:
            row["portfolio_value"] = None
        out.append(row)
    return out


def _aggregate_timeseries_from_children(
    children: list[PortfolioSummaryResult],
) -> list[dict]:
    return _aggregate_timeseries_lists([child.timeseries for child in children])


def build_all_scope_portfolio_value_timeseries(
    scope: ResolvedPortfolioScope,
    display_currency: str,
    *,
    emit_start_date: date | None = None,
) -> list[dict]:
    """Per-portfolio value history converted to display currency, then aggregated.

    When ``emit_start_date`` is set, each portfolio emits daily rows from that date
    only (opening holdings/prices/NAV are bootstrapped from all prior transactions).
    Equivalent range/as-of price and NAV reads reuse a request-scoped observation cache
    across child portfolios.
    """
    with latest_observation_cache():
        disp_ccy = norm_display_currency(display_currency)
        child_series: list[list[dict]] = []
        for portfolio_id in scope.portfolio_ids:
            child_scope = ResolvedPortfolioScope(
                kind="single", portfolio_ids=[portfolio_id]
            )
            queryset = _fifo_eligible_queryset(child_scope.portfolio_ids)
            all_txns = list(queryset)
            if not all_txns:
                continue
            by_symbol = _transactions_by_symbol(queryset)
            by_mf = transactions_by_mf_holding(queryset)
            portfolio_base = _portfolio_base_currency(all_txns)
            raw_ts = _build_portfolio_value_timeseries(
                all_txns, by_symbol, by_mf, emit_start_date=emit_start_date
            )
            if not raw_ts:
                continue
            series_start = date.fromisoformat(raw_ts[0]["date"])
            end = date.fromisoformat(raw_ts[-1]["date"])
            fx_maps: dict[tuple[str, str], dict[date, Decimal]] = {}
            if portfolio_base != disp_ccy:
                fx_start = _data_load_start(
                    emit_start_date or series_start, series_start
                )
                fx_maps = load_fx_rate_maps(
                    {(portfolio_base, disp_ccy)}, fx_start, end
                )
            converted: list[dict] = []
            for p in raw_ts:
                pp = dict(p)
                pt_date = date.fromisoformat(pp["date"])
                if pp.get("portfolio_value") is not None:
                    cv, _ = convert_amount_with_fill_from_maps(
                        Decimal(str(pp["portfolio_value"])),
                        portfolio_base,
                        disp_ccy,
                        pt_date,
                        fx_maps,
                    )
                    pp["portfolio_value"] = float(cv) if cv is not None else None
                converted.append(pp)
            child_series.append(converted)
        return _aggregate_timeseries_lists(child_series)


def _valuate_single_portfolio_scope(
    *,
    scope: ResolvedPortfolioScope,
    disp_ccy: str,
    include_cash: bool = True,
    user=None,
    pending_redemptions: PendingRedemptionInputs | None = None,
    for_current_value_only: bool = False,
) -> _ScopeValuation:
    """Value remaining investments, cash, FDs and pending amounts once.

    Does not compute Realized P/L income evidence, XIRR, allocation, or history.
    When ``for_current_value_only`` is True, skip Summary-only cost/sale-gain
    conversion work used solely for invested/realized presentation.
    """
    queryset = _fifo_eligible_queryset(scope.portfolio_ids)
    all_txns = list(queryset)
    by_symbol = _transactions_by_symbol(queryset)
    by_mf = transactions_by_mf_holding(queryset)
    if pending_redemptions is None:
        pending_redemptions = PendingRedemptionInputs.load_for_portfolios(scope.portfolio_ids)

    stock_holdings = _calculate_holdings(by_symbol)
    portfolio_base = _portfolio_base_currency(all_txns)
    mf_holdings = _calculate_mf_holdings(
        by_mf, portfolio_base=portfolio_base, pending_redemptions=pending_redemptions
    )
    investment_holdings = _merge_holdings_results(stock_holdings, mf_holdings)
    fd_holdings = calculate_fd_holdings_for_scope(scope, display_currency=disp_ccy)
    bank_cash_holdings = (
        calculate_bank_cash_for_scope(user, scope, display_currency=disp_ccy)
        if user is not None
        else BankCashHoldingsCalc(
            total_invested=Decimal("0"),
            current_value=Decimal("0"),
            realized_pl=Decimal("0"),
            unrealized_pl=Decimal("0"),
            total_pl=Decimal("0"),
            any_fx_missing=False,
            warnings=[],
        )
    )

    needs_display_conv = portfolio_base != disp_ccy
    initial_missing = (
        investment_holdings.any_fx_missing
        or fd_holdings.any_fx_missing
        or bank_cash_holdings.any_fx_missing
    )
    valuation_fx_status = "fx_unavailable" if initial_missing else "ok"
    holdings_fx_status = valuation_fx_status
    cost_fx_failed = False
    current_fx_failed = bool(initial_missing)
    realized_fx_failed = False

    today = portfolio_dates.current_date()
    display_fx_maps: dict[tuple[str, str], dict[date, Decimal]] = {}
    if needs_display_conv:
        display_fx_maps = load_fx_rate_maps_direct_for_dates(
            {(portfolio_base, disp_ccy)},
            {today},
            max_fill_days=FX_LOOKBACK_DAYS,
        )

    def _apply_status(target: str, st: str) -> str:
        if st == "fx_unavailable":
            return "fx_unavailable"
        if st == "filled" and target == "ok":
            return "filled"
        return target

    def _conv(
        v: Decimal,
        conv_date: date,
        *,
        for_current_value: bool,
        role: str = "",
    ) -> Decimal:
        nonlocal valuation_fx_status, holdings_fx_status
        nonlocal cost_fx_failed, current_fx_failed, realized_fx_failed
        if not needs_display_conv:
            return v
        if v == 0:
            return v
        cv, st = convert_amount_with_fill_from_maps(
            v,
            portfolio_base,
            disp_ccy,
            conv_date,
            display_fx_maps,
            max_fill_days=FX_LOOKBACK_DAYS,
        )
        if not for_current_value_only:
            holdings_fx_status = _apply_status(holdings_fx_status, st)
        if for_current_value:
            valuation_fx_status = _apply_status(valuation_fx_status, st)
            if for_current_value_only:
                # Chart path still tracks valuation FX via holdings_fx mirror for
                # callers that only inspect valuation_fx_status.
                pass
        if cv is None:
            if role == "cost":
                cost_fx_failed = True
            elif role == "realized":
                realized_fx_failed = True
            elif role == "current" or for_current_value:
                current_fx_failed = True
            return v
        return cv
    if for_current_value_only:
        total_invested = Decimal("0")
        sale_gains_realized = Decimal("0")
    else:
        total_invested = (
            _conv(
                investment_holdings.total_invested,
                today,
                for_current_value=False,
                role="cost",
            )
            + fd_holdings.total_invested
        )
        # Single-scope Summary historically included bank realized in sale gains.
        sale_gains_realized = (
            _conv(
                investment_holdings.realized_pl,
                today,
                for_current_value=False,
                role="realized",
            )
            + fd_holdings.realized_pl
            + bank_cash_holdings.realized_pl
        )

    inv_cv = investment_holdings.current_value
    if inv_cv is None:
        headline_cv: Decimal | None = None
        unrealized_pl = None
    else:
        investment_cv = (
            _conv(inv_cv, today, for_current_value=True, role="current")
            + fd_holdings.current_value
        )
        if for_current_value_only:
            unrealized_pl = None
        else:
            unrealized_pl = investment_cv - total_invested
        headline_cv = investment_cv + bank_cash_holdings.current_value

    cash_display = (
        build_cash_display_summary(scope, disp_ccy, as_of_date=today)
        if include_cash
        else None
    )
    if cash_display is not None:
        if headline_cv is not None:
            headline_cv = headline_cv + cash_display.total_display_value
        valuation_fx_status = _combine_fx_status(
            [valuation_fx_status, cash_display.fx_status]
        )
        if not for_current_value_only:
            holdings_fx_status = _combine_fx_status(
                [holdings_fx_status, cash_display.fx_status]
            )
        valuation_warnings = (
            list(investment_holdings.warnings)
            + list(fd_holdings.warnings)
            + list(bank_cash_holdings.warnings)
            + list(cash_display.warnings)
        )
        cash_summary = (
            cash_summary_payload(cash_display)
            if cash_display.balances or cash_display.total_display_value
            else None
        )
    else:
        valuation_warnings = (
            list(investment_holdings.warnings)
            + list(fd_holdings.warnings)
            + list(bank_cash_holdings.warnings)
        )
        cash_summary = None

    pending_display, pending_fx_missing = _pending_display_for_scope(
        scope, disp_ccy, today, include=include_cash
    )
    if include_cash and (pending_fx_missing or pending_display is None):
        headline_cv = None
        if pending_fx_missing:
            valuation_fx_status = _combine_fx_status(
                [valuation_fx_status, "fx_unavailable"]
            )
            if not for_current_value_only:
                # Single-scope Summary historically folded pending FX into aggregate.
                holdings_fx_status = _combine_fx_status(
                    [holdings_fx_status, "fx_unavailable"]
                )
        valuation_warnings.append(
            "Pending investment value is unavailable because valuation support or FX is missing."
        )
    elif (
        include_cash
        and pending_display is not None
        and pending_display > 0
        and headline_cv is not None
    ):
        headline_cv = headline_cv + pending_display

    if for_current_value_only:
        holdings_fx_status = valuation_fx_status

    series_base = _cash_series_currency(all_txns, scope, portfolio_base)
    return _ScopeValuation(
        current_value=_float_optional(headline_cv),
        valuation_fx_status=valuation_fx_status,
        holdings_fx_status=holdings_fx_status,
        valuation_warnings=list(dict.fromkeys(valuation_warnings)),
        base_currency=portfolio_base,
        display_currency=disp_ccy,
        valuation_date=today,
        total_invested=total_invested,
        sale_gains_realized=sale_gains_realized,
        unrealized_pl=unrealized_pl,
        investment_holdings=investment_holdings,
        fd_holdings=fd_holdings,
        bank_cash_holdings=bank_cash_holdings,
        all_txns=all_txns,
        by_symbol=by_symbol,
        by_mf=by_mf,
        cash_display=cash_display,
        cash_summary=cash_summary,
        pending_display=pending_display,
        pending_fx_missing=pending_fx_missing,
        series_base=series_base,
        headline_cv=headline_cv,
        cost_fx_failed=cost_fx_failed,
        current_fx_failed=current_fx_failed,
        realized_fx_failed=realized_fx_failed,
    )


def _valuate_all_active_portfolio_scope(
    *,
    scope: ResolvedPortfolioScope,
    disp_ccy: str,
    user=None,
    pending_redemptions: PendingRedemptionInputs | None = None,
    for_current_value_only: bool = False,
) -> tuple[_ScopeValuation, list[_ScopeValuation], dict[int, str]]:
    portfolio_names = {
        p.id: p.name
        for p in Portfolio.objects.filter(pk__in=scope.portfolio_ids).only("id", "name")
    }
    if pending_redemptions is None:
        pending_redemptions = PendingRedemptionInputs.load_for_portfolios(scope.portfolio_ids)

    child_valuations: list[_ScopeValuation] = []
    for portfolio_id in scope.portfolio_ids:
        child_scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio_id])
        child_valuations.append(
            _valuate_single_portfolio_scope(
                scope=child_scope,
                disp_ccy=disp_ccy,
                include_cash=False,
                user=None,
                pending_redemptions=pending_redemptions,
                for_current_value_only=for_current_value_only,
            )
        )

    today = portfolio_dates.current_date()
    all_cash = build_cash_display_summary(scope, disp_ccy)

    empty_holdings = HoldingsCalcResult(
        total_invested=Decimal("0"),
        current_value=Decimal("0"),
        realized_pl=Decimal("0"),
        unrealized_pl=Decimal("0"),
        total_pl=Decimal("0"),
        any_fx_missing=False,
        warnings=[],
    )
    empty_fd = FixedDepositHoldingsCalc(
        total_invested=Decimal("0"),
        current_value=Decimal("0"),
        realized_pl=Decimal("0"),
        unrealized_pl=Decimal("0"),
        total_pl=Decimal("0"),
        any_fx_missing=False,
        warnings=[],
    )
    empty_bank = BankCashHoldingsCalc(
        total_invested=Decimal("0"),
        current_value=Decimal("0"),
        realized_pl=Decimal("0"),
        unrealized_pl=Decimal("0"),
        total_pl=Decimal("0"),
        any_fx_missing=False,
        warnings=[],
    )

    # Pre-change empty all-scope used cash summary only (no bank scope calc).
    if not child_valuations:
        valuation = _ScopeValuation(
            current_value=_float(all_cash.total_display_value),
            valuation_fx_status=all_cash.fx_status,
            holdings_fx_status=all_cash.fx_status,
            valuation_warnings=list(all_cash.warnings),
            base_currency=disp_ccy,
            display_currency=disp_ccy,
            valuation_date=today,
            total_invested=Decimal("0"),
            sale_gains_realized=Decimal("0"),
            unrealized_pl=Decimal("0"),
            investment_holdings=empty_holdings,
            fd_holdings=empty_fd,
            bank_cash_holdings=empty_bank,
            all_txns=[],
            by_symbol={},
            by_mf={},
            cash_display=all_cash,
            cash_summary=(
                cash_summary_payload(all_cash)
                if all_cash.balances or all_cash.total_display_value
                else None
            ),
            pending_display=Decimal("0"),
            pending_fx_missing=False,
            series_base=disp_ccy,
            headline_cv=all_cash.total_display_value,
        )
        return valuation, child_valuations, portfolio_names

    if user is not None:
        bank_cash = calculate_bank_cash_for_scope(user, scope, display_currency=disp_ccy)
    else:
        bank_cash = empty_bank
    bank_warnings = list(bank_cash.warnings)
    bank_fx = "fx_unavailable" if bank_cash.any_fx_missing else "ok"

    # Pre-change sale_gains summed child realized only (no bank_cash.realized_pl).
    if for_current_value_only:
        total_invested = Decimal("0")
        sale_gains = Decimal("0")
    else:
        total_invested = sum((c.total_invested for c in child_valuations), Decimal("0"))
        sale_gains = sum((c.sale_gains_realized for c in child_valuations), Decimal("0"))
        if any(c.cost_fx_failed for c in child_valuations):
            total_invested = None

    valuation_warnings: list[str] = []
    for portfolio_id, child in zip(scope.portfolio_ids, child_valuations):
        name = portfolio_names.get(portfolio_id, f"Portfolio {portfolio_id}")
        for warning in child.valuation_warnings:
            valuation_warnings.append(f"{name}: {warning}")

    valuation_fx = _combine_fx_status(
        [c.valuation_fx_status for c in child_valuations] + [all_cash.fx_status, bank_fx]
    )
    # Summary aggregate FX historically excluded all-scope pending FX.
    holdings_fx = _combine_fx_status(
        [c.holdings_fx_status for c in child_valuations] + [all_cash.fx_status, bank_fx]
    )
    child_value_fx_missing = any(
        c.current_fx_failed or c.valuation_fx_status == "fx_unavailable"
        for c in child_valuations
    )
    child_cost_fx_missing = any(c.cost_fx_failed for c in child_valuations)
    if child_value_fx_missing:
        valuation_warnings.append(
            "All Portfolios current value is unavailable because display-currency FX is missing for one or more portfolios."
        )
    if child_cost_fx_missing:
        valuation_warnings.append(
            "All Portfolios invested cost is unavailable because display-currency FX is missing for one or more portfolios."
        )

    all_pending, all_pending_missing = _pending_display_for_scope(
        scope, disp_ccy, today, include=True
    )

    # Preserve float aggregation order for payload amounts.
    if child_value_fx_missing or any(c.current_value is None for c in child_valuations):
        current_value = None
        unrealized_pl = None
        headline_cv = None
    else:
        current_value = sum(c.current_value for c in child_valuations)
        current_value += _float(all_cash.total_display_value)
        if user is not None:
            current_value += _float(bank_cash.current_value)
        if all_pending_missing or all_pending is None:
            current_value = None
            unrealized_pl = None
            headline_cv = None
            # Pending FX may gate chart valuation availability without changing
            # Summary holdings_fx / warnings (pre-change contract).
            if all_pending_missing:
                valuation_fx = _combine_fx_status([valuation_fx, "fx_unavailable"])
        else:
            if all_pending is not None and all_pending > 0 and current_value is not None:
                current_value += _float(all_pending)
            if for_current_value_only:
                unrealized_pl = None
            elif child_cost_fx_missing:
                unrealized_pl = None
            else:
                unrealized_pl = sum(
                    (
                        float(c.unrealized_pl)
                        for c in child_valuations
                        if c.unrealized_pl is not None
                    ),
                    0.0,
                )
                unrealized_pl = Decimal(str(unrealized_pl))
            headline_cv = Decimal(str(current_value)) if current_value is not None else None

    first = child_valuations[0]
    valuation = _ScopeValuation(
        current_value=current_value,
        valuation_fx_status=valuation_fx,
        holdings_fx_status=holdings_fx,
        valuation_warnings=list(
            dict.fromkeys(valuation_warnings + list(all_cash.warnings) + bank_warnings)
        ),
        base_currency=disp_ccy,
        display_currency=disp_ccy,
        valuation_date=today,
        total_invested=total_invested,
        sale_gains_realized=sale_gains,
        unrealized_pl=unrealized_pl,
        investment_holdings=first.investment_holdings,
        fd_holdings=first.fd_holdings,
        bank_cash_holdings=bank_cash,
        all_txns=[],
        by_symbol={},
        by_mf={},
        cash_display=all_cash,
        cash_summary=(
            cash_summary_payload(all_cash)
            if all_cash.balances or all_cash.total_display_value
            else None
        ),
        pending_display=all_pending,
        pending_fx_missing=all_pending_missing,
        series_base=disp_ccy,
        headline_cv=headline_cv,
    )
    return valuation, child_valuations, portfolio_names


def compute_scope_current_value(
    *,
    scope: ResolvedPortfolioScope,
    display_currency: str | None = None,
    user=None,
    pending_redemptions: PendingRedemptionInputs | None = None,
) -> CurrentValueResult:
    """Canonical Current Value for a scope/date/display currency.

    Safe for Value History terminal alignment: does not build Summary, XIRR,
    realized-income evidence, allocation reports, or historical series.
    """
    with fx_request_cache():
        with latest_observation_cache():
            if display_currency is None and user is not None:
                settings = get_settings(user)
                display_currency = settings.display_currency
            disp_ccy = _norm_ccy(display_currency or "EUR")
            if pending_redemptions is None:
                pending_redemptions = PendingRedemptionInputs.load_for_portfolios(
                    scope.portfolio_ids
                )

            if scope.kind == "all_active":
                valuation, _children, _names = _valuate_all_active_portfolio_scope(
                    scope=scope,
                    disp_ccy=disp_ccy,
                    user=user,
                    pending_redemptions=pending_redemptions,
                    for_current_value_only=True,
                )
            else:
                valuation = _valuate_single_portfolio_scope(
                    scope=scope,
                    disp_ccy=disp_ccy,
                    include_cash=True,
                    user=user,
                    pending_redemptions=pending_redemptions,
                    for_current_value_only=True,
                )
            return valuation.as_current_value_result()


def _timeseries_from_valuation(
    valuation: _ScopeValuation,
    *,
    scope: ResolvedPortfolioScope,
    disp_ccy: str,
    user=None,
    pending_redemptions: PendingRedemptionInputs | None = None,
) -> list[dict]:
    """Build a value timeseries from an existing valuation without revaluing."""
    all_txns = valuation.all_txns
    by_symbol = valuation.by_symbol
    by_mf = valuation.by_mf
    portfolio_base = valuation.base_currency
    series_base = valuation.series_base
    today = valuation.valuation_date
    needs_display_conv = portfolio_base != disp_ccy

    raw_ts = _build_portfolio_value_timeseries(
        all_txns, by_symbol, by_mf, pending_redemptions=pending_redemptions
    )
    fd_bank_start = (
        value_timeseries_inception_date(user, scope, today=today) if user else None
    )
    if raw_ts:
        ts_start = date.fromisoformat(raw_ts[0]["date"])
        ts_end = date.fromisoformat(raw_ts[-1]["date"])
        loop_start = min(ts_start, fd_bank_start) if fd_bank_start else ts_start
        cash_start = cash_ledger_inception_date(scope)
        if cash_start:
            loop_start = min(loop_start, cash_start)
        timeseries, _ = merge_cash_into_value_timeseries(
            raw_ts,
            scope=scope,
            display_currency=series_base,
            start_date=loop_start,
            end_date=ts_end,
        )
    else:
        cash_start = cash_ledger_inception_date(scope) or today
        loop_candidates = [cash_start]
        if fd_bank_start:
            loop_candidates.append(fd_bank_start)
        loop_start = min(loop_candidates)
        timeseries, _ = merge_cash_into_value_timeseries(
            [],
            scope=scope,
            display_currency=series_base,
            start_date=loop_start,
            end_date=today,
        )

    ts_fx_maps: dict[tuple[str, str], dict[date, Decimal]] = {}
    if timeseries and needs_display_conv and series_base != disp_ccy:
        ts_dates = {date.fromisoformat(p["date"]) for p in timeseries}
        ts_fx_maps = load_fx_rate_maps_direct_for_dates(
            {(series_base, disp_ccy)},
            ts_dates,
            max_fill_days=FX_LOOKBACK_DAYS,
        )

    def _conv_ts_monetary(v: Decimal, conv_date: date) -> Decimal:
        if series_base == disp_ccy or not needs_display_conv:
            return v
        if v == 0:
            return v
        cv, _st = convert_amount_with_fill_from_maps(
            v,
            series_base,
            disp_ccy,
            conv_date,
            ts_fx_maps,
            max_fill_days=FX_LOOKBACK_DAYS,
        )
        if cv is None:
            return v
        return cv

    converted_investment_ts: list[dict] = []
    for p in timeseries:
        pp = dict(p)
        pt_date = date.fromisoformat(pp["date"])
        if pp.get("portfolio_value") is not None:
            pv = Decimal(str(pp["portfolio_value"]))
            pp["portfolio_value"] = float(_conv_ts_monetary(pv, pt_date))
        if pp.get("invested_amount") is not None:
            inv = Decimal(str(pp["invested_amount"]))
            pp["invested_amount"] = float(_conv_ts_monetary(inv, pt_date))
        converted_investment_ts.append(pp)
    timeseries = converted_investment_ts
    if user is not None and timeseries:
        ts_start = date.fromisoformat(timeseries[0]["date"])
        ts_end = date.fromisoformat(timeseries[-1]["date"])
        timeseries, _ = merge_fd_bank_into_value_timeseries(
            timeseries,
            user=user,
            scope=scope,
            display_currency=disp_ccy,
            start_date=ts_start,
            end_date=ts_end,
        )
    elif user is not None:
        loop_end = today
        loop_start = fd_bank_start or loop_end
        timeseries, _ = merge_fd_bank_into_value_timeseries(
            [],
            user=user,
            scope=scope,
            display_currency=disp_ccy,
            start_date=loop_start,
            end_date=loop_end,
        )
    return timeseries


def _build_single_portfolio_summary(
    *,
    scope: ResolvedPortfolioScope,
    include_timeseries: bool = True,
    disp_ccy: str,
    include_cash: bool = True,
    user=None,
    pending_redemptions: PendingRedemptionInputs | None = None,
) -> PortfolioSummaryResult:
    if pending_redemptions is None:
        pending_redemptions = PendingRedemptionInputs.load_for_portfolios(scope.portfolio_ids)

    valuation = _valuate_single_portfolio_scope(
        scope=scope,
        disp_ccy=disp_ccy,
        include_cash=include_cash,
        user=user,
        pending_redemptions=pending_redemptions,
        for_current_value_only=False,
    )

    from portfolios.xirr_service import compute_scope_xirr_detail

    xirr_result = compute_scope_xirr_detail(
        scope,
        display_currency=disp_ccy,
        user=user,
        pending_redemptions=pending_redemptions,
    )
    xirr: Optional[float] = xirr_result.value

    fx_status = valuation.holdings_fx_status
    realized_pl = valuation.sale_gains_realized
    unrealized_pl = valuation.unrealized_pl
    headline_cv = valuation.headline_cv
    total_invested = valuation.total_invested

    realized_breakdown = None
    if user is not None:
        realized_breakdown = build_realized_breakdown(
            user=user,
            scope=scope,
            display_currency=disp_ccy,
            sale_gains=realized_pl,
        )
        realized_pl = (
            realized_pl
            + realized_breakdown.included_income
            + realized_breakdown.included_charges
        )
        if realized_breakdown.fx_status == "fx_unavailable":
            fx_status = "fx_unavailable"
        elif realized_breakdown.fx_status == "fx_partial" and fx_status != "fx_unavailable":
            fx_status = "fx_partial"

    if headline_cv is None or unrealized_pl is None:
        total_pl = None
    else:
        total_pl = realized_pl + unrealized_pl

    timeseries: list[dict] = []
    if include_timeseries:
        timeseries = _timeseries_from_valuation(
            valuation,
            scope=scope,
            disp_ccy=disp_ccy,
            user=user,
            pending_redemptions=pending_redemptions,
        )

    # Preserve pre-change warning order: valuation, then XIRR, then realized income.
    summary_warnings = list(valuation.valuation_warnings)
    summary_warnings = list(dict.fromkeys(summary_warnings + xirr_result.warnings))
    if realized_breakdown is not None:
        summary_warnings = list(dict.fromkeys(summary_warnings + realized_breakdown.warnings))

    cash_total = (
        valuation.cash_display.total_display_value
        if valuation.cash_display is not None
        else Decimal("0")
    )
    allocation_buckets = _build_allocation_buckets_for_scope(
        scope,
        disp_ccy=disp_ccy,
        cash_display_total=cash_total,
        user=user,
        pending_display=valuation.pending_display,
        pending_fx_missing=valuation.pending_fx_missing,
        pending_redemptions=pending_redemptions,
    )

    return PortfolioSummaryResult(
        total_invested=_float(total_invested),
        current_value=valuation.current_value,
        realized_pl=_float(realized_pl),
        unrealized_pl=_float_optional(unrealized_pl),
        total_pl=_float_optional(total_pl),
        xirr=xirr,
        base_currency=valuation.base_currency,
        display_currency=disp_ccy,
        fx_status=fx_status,
        timeseries=timeseries,
        warnings=summary_warnings,
        cash_summary=valuation.cash_summary,
        allocation_buckets=allocation_buckets,
        has_fixed_deposits=scope_has_contributing_fixed_deposits(scope),
        nav_provisional=valuation.investment_holdings.nav_provisional,
        realized_breakdown=(
            realized_breakdown.payload() if realized_breakdown is not None else None
        ),
    )


def _pending_display_for_scope(scope, disp_ccy: str, as_of: date, *, include: bool):
    if not include:
        return Decimal("0"), False
    from cash.services import explicit_pending_display_value

    return explicit_pending_display_value(scope.portfolio_ids, disp_ccy, as_of)


def _build_allocation_buckets_for_scope(
    scope: ResolvedPortfolioScope,
    *,
    disp_ccy: str,
    cash_display_total: Decimal,
    user=None,
    pending_display: Decimal | None = None,
    pending_fx_missing: bool = False,
    pending_redemptions: PendingRedemptionInputs | None = None,
) -> dict:
    from portfolios.holdings_service import build_holdings

    holdings_for_buckets = build_holdings(
        scope=scope,
        display_currency=disp_ccy,
        user=user,
        pending_redemptions=pending_redemptions,
    )
    buckets = calculate_allocation_buckets(
        scope,
        display_currency=disp_ccy,
        stock_mf_holdings=holdings_for_buckets.holdings,
        cash_display_total=cash_display_total,
        pending_display=pending_display,
        pending_fx_missing=pending_fx_missing,
        pending_valuation_unavailable=pending_display is None and not pending_fx_missing,
    )
    return allocation_buckets_payload(buckets)


def _build_all_active_portfolio_summary(
    *,
    scope: ResolvedPortfolioScope,
    include_timeseries: bool = True,
    disp_ccy: str,
    user=None,
    pending_redemptions: PendingRedemptionInputs | None = None,
) -> PortfolioSummaryResult:
    if pending_redemptions is None:
        pending_redemptions = PendingRedemptionInputs.load_for_portfolios(scope.portfolio_ids)

    valuation, child_valuations, portfolio_names = _valuate_all_active_portfolio_scope(
        scope=scope,
        disp_ccy=disp_ccy,
        user=user,
        pending_redemptions=pending_redemptions,
        for_current_value_only=False,
    )

    if not child_valuations:
        empty_cash = valuation.cash_display
        allocation_buckets = _build_allocation_buckets_for_scope(
            scope,
            disp_ccy=disp_ccy,
            cash_display_total=empty_cash.total_display_value,
            user=user,
        )
        empty_breakdown = None
        empty_realized = 0.0
        empty_warnings = list(empty_cash.warnings)
        empty_fx = empty_cash.fx_status
        if user is not None:
            empty_breakdown = build_realized_breakdown(
                user=user,
                scope=scope,
                display_currency=disp_ccy,
                sale_gains=Decimal("0"),
            )
            empty_realized = float(
                empty_breakdown.included_income + empty_breakdown.included_charges
            )
            empty_warnings = list(dict.fromkeys(empty_warnings + empty_breakdown.warnings))
            empty_fx = _combine_fx_status([empty_fx, empty_breakdown.fx_status])
        return PortfolioSummaryResult(
            total_invested=0.0,
            current_value=_float(empty_cash.total_display_value),
            realized_pl=empty_realized,
            unrealized_pl=0.0,
            total_pl=empty_realized,
            xirr=None,
            base_currency=disp_ccy,
            display_currency=disp_ccy,
            fx_status=empty_fx,
            timeseries=[],
            warnings=empty_warnings,
            cash_summary=valuation.cash_summary,
            allocation_buckets=allocation_buckets,
            has_fixed_deposits=scope_has_contributing_fixed_deposits(scope),
            realized_breakdown=(
                empty_breakdown.payload() if empty_breakdown is not None else None
            ),
        )

    child_cost_fx_missing = any(c.cost_fx_failed for c in child_valuations)
    total_invested = (
        None
        if child_cost_fx_missing
        else sum(float(c.total_invested) for c in child_valuations)
    )
    child_realized_fx_missing = any(c.realized_fx_failed for c in child_valuations)
    realized_pl: float | None
    if child_realized_fx_missing:
        realized_pl = None
        realized_breakdown = None
        fx_status = valuation.holdings_fx_status
        warnings_realized = [
            "All Portfolios realized profit is unavailable because display-currency FX is missing for one or more portfolios."
        ]
    else:
        realized_pl = sum(float(c.sale_gains_realized) for c in child_valuations)
        realized_breakdown = None
        fx_status = valuation.holdings_fx_status
        warnings_realized = []
        if user is not None:
            sale_gains = Decimal(str(realized_pl))
            realized_breakdown = build_realized_breakdown(
                user=user,
                scope=scope,
                display_currency=disp_ccy,
                sale_gains=sale_gains,
            )
            realized_pl = float(
                sale_gains
                + realized_breakdown.included_income
                + realized_breakdown.included_charges
            )
            fx_status = _combine_fx_status([fx_status, realized_breakdown.fx_status])

    current_value = valuation.current_value
    if (
        current_value is None
        or valuation.unrealized_pl is None
        or realized_pl is None
    ):
        unrealized_pl = (
            None if valuation.unrealized_pl is None else float(valuation.unrealized_pl)
        )
        if current_value is None:
            unrealized_pl = None
        total_pl = None
    else:
        unrealized_pl = float(valuation.unrealized_pl)
        total_pl = realized_pl + unrealized_pl

    from portfolios.xirr_service import compute_scope_xirr_detail

    # Restore pre-change named child warnings: valuation then per-child XIRR
    # (user=None, same pending/display args as old child summaries). Summary path
    # only — Current Value / Value History never evaluate XIRR.
    warnings: list[str] = []
    for portfolio_id, child in zip(scope.portfolio_ids, child_valuations):
        name = portfolio_names.get(portfolio_id, f"Portfolio {portfolio_id}")
        child_scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio_id])
        child_xirr = compute_scope_xirr_detail(
            child_scope,
            display_currency=disp_ccy,
            user=None,
            pending_redemptions=pending_redemptions,
        )
        child_warnings = list(
            dict.fromkeys(list(child.valuation_warnings) + list(child_xirr.warnings))
        )
        for warning in child_warnings:
            warnings.append(f"{name}: {warning}")

    timeseries: list[dict] = []
    if include_timeseries:
        # Reuse the child valuations already computed above (no second pass).
        child_series = []
        for portfolio_id, child_val in zip(scope.portfolio_ids, child_valuations):
            child_scope = ResolvedPortfolioScope(kind="single", portfolio_ids=[portfolio_id])
            child_series.append(
                _timeseries_from_valuation(
                    child_val,
                    scope=child_scope,
                    disp_ccy=disp_ccy,
                    user=None,
                    pending_redemptions=pending_redemptions,
                )
            )
        timeseries = _aggregate_timeseries_lists(child_series)
        if user is not None and timeseries:
            today = valuation.valuation_date
            ts_start = date.fromisoformat(timeseries[0]["date"])
            ts_end = date.fromisoformat(timeseries[-1]["date"])
            fd_bank_start = value_timeseries_inception_date(user, scope, today=today)
            loop_start = min(ts_start, fd_bank_start) if fd_bank_start else ts_start
            timeseries, _ = merge_fd_bank_into_value_timeseries(
                timeseries,
                user=user,
                scope=scope,
                display_currency=disp_ccy,
                start_date=loop_start,
                end_date=ts_end,
            )
        elif user is not None:
            today = valuation.valuation_date
            fd_bank_start = value_timeseries_inception_date(user, scope, today=today)
            if fd_bank_start:
                timeseries, _ = merge_fd_bank_into_value_timeseries(
                    [],
                    user=user,
                    scope=scope,
                    display_currency=disp_ccy,
                    start_date=fd_bank_start,
                    end_date=today,
                )

    xirr_result = compute_scope_xirr_detail(
        scope,
        display_currency=disp_ccy,
        user=user,
        pending_redemptions=pending_redemptions,
    )

    all_cash = valuation.cash_display
    bank_warnings = list(valuation.bank_cash_holdings.warnings)
    warnings = list(
        dict.fromkeys(
            warnings
            + [
                warning
                for warning in valuation.valuation_warnings
                if warning.startswith("All Portfolios ")
            ]
            + list(all_cash.warnings)
            + bank_warnings
            + xirr_result.warnings
            + warnings_realized
            + (realized_breakdown.warnings if realized_breakdown is not None else [])
        )
    )

    allocation_buckets = _build_allocation_buckets_for_scope(
        scope,
        disp_ccy=disp_ccy,
        cash_display_total=all_cash.total_display_value,
        user=user,
        pending_display=valuation.pending_display,
        pending_fx_missing=valuation.pending_fx_missing,
        pending_redemptions=pending_redemptions,
    )

    return PortfolioSummaryResult(
        total_invested=total_invested,
        current_value=current_value,
        realized_pl=realized_pl,
        unrealized_pl=unrealized_pl,
        total_pl=total_pl,
        xirr=xirr_result.value,
        base_currency=disp_ccy,
        display_currency=disp_ccy,
        fx_status=fx_status,
        timeseries=timeseries,
        warnings=warnings,
        cash_summary=valuation.cash_summary,
        allocation_buckets=allocation_buckets,
        has_fixed_deposits=scope_has_contributing_fixed_deposits(scope),
        nav_provisional=any(c.investment_holdings.nav_provisional for c in child_valuations),
        realized_breakdown=(
            realized_breakdown.payload() if realized_breakdown is not None else None
        ),
    )



def build_portfolio_summary(
    *,
    scope: ResolvedPortfolioScope,
    include_timeseries: bool = True,
    display_currency: str | None = None,
    user=None,
) -> PortfolioSummaryResult:
    with fx_request_cache():
        with latest_observation_cache():
            if display_currency is None and user is not None:
                settings = get_settings(user)
                display_currency = settings.display_currency
            disp_ccy = _norm_ccy(display_currency or "EUR")
            pending_redemptions = PendingRedemptionInputs.load_for_portfolios(
                scope.portfolio_ids
            )

            if scope.kind == "all_active":
                result = _build_all_active_portfolio_summary(
                    scope=scope,
                    include_timeseries=include_timeseries,
                    disp_ccy=disp_ccy,
                    user=user,
                    pending_redemptions=pending_redemptions,
                )
            else:
                result = _build_single_portfolio_summary(
                    scope=scope,
                    include_timeseries=include_timeseries,
                    disp_ccy=disp_ccy,
                    user=user,
                    pending_redemptions=pending_redemptions,
                )
            from portfolios.pending_redemption_reporting import RedemptionValuations

            redemptions = RedemptionValuations(scope.portfolio_ids)
            as_of = portfolio_dates.current_date()
            pending = redemptions.report(as_of, disp_ccy)
            if pending["items"] and result.allocation_buckets:
                from transactions.models import PendingMutualFundPurchase

                purchase_estimate = PendingMutualFundPurchase.objects.filter(
                    portfolio_id__in=scope.portfolio_ids,
                    completed_transaction_id__isnull=True,
                    cash_entry_id__isnull=False,
                ).exists()
                for bucket in result.allocation_buckets.get("buckets", []):
                    if bucket["label"] == "Pending":
                        bucket["estimated"] = pending["estimated"] or purchase_estimate
            if redemptions.has_unverified(as_of):
                pending["known_realized_pl"] = result.realized_pl
                pending["profit_status"] = "partial"
                result = replace(
                    result,
                    realized_pl=None,
                    total_pl=None,
                    xirr=None,
                    pending_valuation=pending,
                    warnings=[
                        *result.warnings,
                        "Executed redemption proceeds or final NAV remain under review; profit and return totals are incomplete.",
                    ],
                )
            elif pending["items"]:
                result = replace(result, pending_valuation=pending)
            result = replace(
                result,
                warnings=list(
                    dict.fromkeys(
                        result.warnings + bond_estimate_warnings(result.timeseries)
                    )
                ),
            )
            return result


# Public helpers reused by portfolio performance service (Phase 10).
build_portfolio_value_timeseries = _build_portfolio_value_timeseries
fifo_eligible_queryset = _fifo_eligible_queryset
transactions_by_symbol = _transactions_by_symbol
portfolio_base_currency = _portfolio_base_currency
norm_display_currency = _norm_ccy
