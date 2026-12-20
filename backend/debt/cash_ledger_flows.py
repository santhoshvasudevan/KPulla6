"""Bank cash movement classification for portfolio return metrics (FD-ACC-8C)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from enum import Enum
from typing import Callable, Optional

from debt.bank_ledger_services import bank_account_has_ledger
from debt.models import (
    BankAccount,
    CashMovement,
    CashMovementDirection,
    CashMovementType,
)
from debt.portfolio_value import bank_account_includable_in_scope
from finance.bank_cash import signed_movement_amount
from fx.lookup import convert_amount_with_fill_from_maps, load_fx_rate_maps
from portfolios.scope import ResolvedPortfolioScope
from portfolios.summary_service import norm_display_currency

FX_LOOKBACK_DAYS = 7


class BankCashFlowKind(str, Enum):
    EXTERNAL_CONTRIBUTION = "external_contribution"
    EXTERNAL_WITHDRAWAL = "external_withdrawal"
    INTERNAL = "internal"
    INCOME_RETURN = "income_return"
    IGNORED = "ignored"


_INTERNAL_MOVEMENT_TYPES = frozenset(
    {
        CashMovementType.FD_OPENING,
        CashMovementType.FD_OPENING_REVERSAL,
        CashMovementType.FD_MATURITY_PRINCIPAL,
        CashMovementType.FD_CLOSURE_PRINCIPAL,
        CashMovementType.TRANSFER_IN,
        CashMovementType.TRANSFER_OUT,
    }
)

_INCOME_RETURN_MOVEMENT_TYPES = frozenset(
    {
        CashMovementType.FD_INTEREST,
        CashMovementType.FD_INTEREST_REVERSAL,
        CashMovementType.FD_MATURITY_INTEREST,
        CashMovementType.FD_CLOSURE_INTEREST,
        CashMovementType.SAVINGS_INTEREST,
    }
)

_EXTERNAL_CONTRIBUTION_TYPES = frozenset(
    {
        CashMovementType.MANUAL_DEPOSIT,
        CashMovementType.OPENING_BALANCE,
    }
)

_EXTERNAL_WITHDRAWAL_TYPES = frozenset(
    {
        CashMovementType.MANUAL_WITHDRAWAL,
    }
)


def _classify_non_reversal_movement(
    movement: CashMovement,
) -> BankCashFlowKind:
    movement_type = movement.movement_type
    from debt.savings_funding import TYPES, effective_external
    if movement_type in TYPES:
        if effective_external(movement):
            return (BankCashFlowKind.EXTERNAL_CONTRIBUTION if movement.direction == CashMovementDirection.CREDIT
                    else BankCashFlowKind.EXTERNAL_WITHDRAWAL)
        return BankCashFlowKind.IGNORED
    if movement_type in _INTERNAL_MOVEMENT_TYPES:
        return BankCashFlowKind.INTERNAL
    if movement_type in _INCOME_RETURN_MOVEMENT_TYPES:
        return BankCashFlowKind.INCOME_RETURN
    if movement_type in _EXTERNAL_CONTRIBUTION_TYPES:
        return BankCashFlowKind.EXTERNAL_CONTRIBUTION
    if movement_type in _EXTERNAL_WITHDRAWAL_TYPES:
        return BankCashFlowKind.EXTERNAL_WITHDRAWAL
    if movement_type == CashMovementType.ADJUSTMENT:
        if movement.direction == CashMovementDirection.CREDIT:
            return BankCashFlowKind.EXTERNAL_CONTRIBUTION
        if movement.direction == CashMovementDirection.DEBIT:
            return BankCashFlowKind.EXTERNAL_WITHDRAWAL
    return BankCashFlowKind.IGNORED


def _offset_kind(kind: BankCashFlowKind) -> BankCashFlowKind:
    if kind == BankCashFlowKind.EXTERNAL_CONTRIBUTION:
        return BankCashFlowKind.EXTERNAL_WITHDRAWAL
    if kind == BankCashFlowKind.EXTERNAL_WITHDRAWAL:
        return BankCashFlowKind.EXTERNAL_CONTRIBUTION
    return kind


def classify_bank_cash_movement(
    movement: CashMovement,
    *,
    bank_included: bool,
) -> BankCashFlowKind:
    """
    Classify a bank ``CashMovement`` for portfolio return metrics.

    Only movements on opt-in included accounts with a ledger participate in
    external-flow maps. FD system movements and interest credits are internal
    or income; manual deposits/withdrawals and opening-balance seeds are external.
    Reversal rows offset the classification of the movement they reverse.
    """
    if not bank_included:
        return BankCashFlowKind.IGNORED

    movement_type = movement.movement_type
    if movement_type == CashMovementType.FD_OPENING_REVERSAL:
        return BankCashFlowKind.INTERNAL

    if movement.is_reversal:
        if movement.reverses_id is None:
            return BankCashFlowKind.IGNORED
        original = movement.reverses
        if original is None:
            return BankCashFlowKind.IGNORED
        original_kind = _classify_non_reversal_movement(original)
        return _offset_kind(original_kind)

    return _classify_non_reversal_movement(movement)


def _eligible_accounts(
    user,
    scope: ResolvedPortfolioScope,
    *,
    accounts: list[BankAccount] | None = None,
) -> list[BankAccount]:
    if accounts is not None:
        return list(accounts)
    loaded = list(
        BankAccount.objects.filter(
            user=user,
            is_active=True,
            include_in_portfolio_value=True,
        ).order_by("name", "id")
    )
    return [
        account
        for account in loaded
        if bank_account_includable_in_scope(account, scope)
        and bank_account_has_ledger(account)
    ]


def _ensure_funding_evidence(movements: list[CashMovement]) -> None:
    if not movements:
        return
    if all(hasattr(row, "_funding_evidence") for row in movements):
        return
    from debt.savings_funding import load_funding_evidence

    load_funding_evidence(movements)


def _movements_for_flow_accounts(
    account_ids: list[int],
    *,
    movements: list[CashMovement] | None = None,
) -> list[CashMovement]:
    if movements is None:
        return list(
            CashMovement.objects.filter(bank_account_id__in=account_ids)
            .select_related("reverses")
            .order_by("movement_date", "id")
        )
    allowed = set(account_ids)
    rows = [row for row in movements if row.bank_account_id in allowed]
    rows.sort(key=lambda row: (row.movement_date, row.id))
    return rows



SAVINGS_PROVENANCE_WARNING = (
    'Imported savings funding has unresolved provenance; returns are unavailable from the first unresolved movement.'
)


def unresolved_savings_funding_from(
    user,
    scope,
    *,
    accounts: list[BankAccount] | None = None,
    movements: list[CashMovement] | None = None,
):
    if user is None:
        return None
    accounts = _eligible_accounts(user, scope, accounts=accounts)
    from debt.savings_funding import TYPES, effective_external, is_internal

    account_ids = [account.id for account in accounts]
    if movements is None:
        rows = list(
            CashMovement.objects.filter(
                bank_account_id__in=account_ids,
                movement_type__in=TYPES,
                is_reversal=False,
            )
        )
    else:
        allowed = set(account_ids)
        rows = [
            movement
            for movement in movements
            if movement.bank_account_id in allowed
            and movement.movement_type in TYPES
            and not movement.is_reversal
        ]
    _ensure_funding_evidence(rows)
    dates = [
        movement.movement_date
        for movement in rows
        if not effective_external(movement) and not is_internal(movement)
    ]
    return min(dates) if dates else None


def twror_flow_amount_from_bank_movement(movement: CashMovement) -> Decimal:
    """TWROR external flow in native currency (contribution +, withdrawal -)."""
    kind = classify_bank_cash_movement(movement, bank_included=True)
    signed = signed_movement_amount(movement.amount, movement.direction)
    if kind == BankCashFlowKind.EXTERNAL_CONTRIBUTION:
        return abs(signed)
    if kind == BankCashFlowKind.EXTERNAL_WITHDRAWAL:
        return -abs(signed)
    return Decimal("0")


def xirr_flow_amount_from_bank_movement(movement: CashMovement) -> Decimal:
    """Investor-perspective XIRR flow (contribution -, withdrawal +)."""
    twror_amt = twror_flow_amount_from_bank_movement(movement)
    if twror_amt == 0:
        return Decimal("0")
    return -twror_amt


def build_bank_cash_external_flows(
    user,
    scope: ResolvedPortfolioScope,
    *,
    calculation_currency: str,
    amount_mapper: Callable[[CashMovement], Decimal],
    accounts: list[BankAccount] | None = None,
    movements: list[CashMovement] | None = None,
) -> tuple[dict[date, Decimal], Optional[date]]:
    """External bank-cash flows by date for included accounts in scope.

    ``accounts is None`` / ``movements is None`` keep the uncached query path.
    Explicit lists, including empty lists, skip those reads.
    """
    if user is None:
        return {}, None

    accounts = _eligible_accounts(user, scope, accounts=accounts)
    if not accounts:
        return {}, None

    account_ids = [account.id for account in accounts]
    movements = _movements_for_flow_accounts(account_ids, movements=movements)
    _ensure_funding_evidence(movements)
    external_rows = [
        row
        for row in movements
        if classify_bank_cash_movement(row, bank_included=True)
        in {
            BankCashFlowKind.EXTERNAL_CONTRIBUTION,
            BankCashFlowKind.EXTERNAL_WITHDRAWAL,
        }
    ]
    from debt.savings_funding import TYPES, effective_external, is_internal
    unresolved_dates = [row.movement_date for row in movements
        if row.movement_type in TYPES and not row.is_reversal
        and not effective_external(row) and not is_internal(row)]
    provenance_unknown = min(unresolved_dates) if unresolved_dates else None
    if not external_rows:
        return {}, provenance_unknown

    calc_ccy = norm_display_currency(calculation_currency)
    flow_dates = [row.movement_date for row in external_rows]
    fx_pairs: set[tuple[str, str]] = set()
    for row in external_rows:
        ccy = (row.currency or calc_ccy).strip().upper()
        if ccy != calc_ccy:
            fx_pairs.add((ccy, calc_ccy))

    fx_start = min(flow_dates) - timedelta(days=FX_LOOKBACK_DAYS)
    fx_end = max(flow_dates)
    fx_maps = load_fx_rate_maps(fx_pairs, fx_start, fx_end) if fx_pairs else {}

    flows_by_date: dict[date, Decimal] = {}
    flows_unknown_from: Optional[date] = provenance_unknown
    for row in external_rows:
        native = amount_mapper(row)
        if native == 0:
            continue
        ccy = (row.currency or calc_ccy).strip().upper()
        if ccy == calc_ccy:
            converted = native
        else:
            converted, _ = convert_amount_with_fill_from_maps(
                native,
                ccy,
                calc_ccy,
                row.movement_date,
                fx_maps,
            )
            if converted is None:
                flows_unknown_from = (
                    min(flows_unknown_from, row.movement_date)
                    if flows_unknown_from
                    else row.movement_date
                )
                continue
            native = converted
        flows_by_date[row.movement_date] = (
            flows_by_date.get(row.movement_date, Decimal("0")) + native
        )
    return flows_by_date, flows_unknown_from


def build_bank_cash_twror_external_flows(
    user,
    scope: ResolvedPortfolioScope,
    *,
    calculation_currency: str,
    accounts: list[BankAccount] | None = None,
    movements: list[CashMovement] | None = None,
) -> tuple[dict[date, Decimal], Optional[date]]:
    return build_bank_cash_external_flows(
        user,
        scope,
        calculation_currency=calculation_currency,
        amount_mapper=twror_flow_amount_from_bank_movement,
        accounts=accounts,
        movements=movements,
    )


def build_bank_cash_xirr_external_flows(
    user,
    scope: ResolvedPortfolioScope,
    *,
    calculation_currency: str,
    accounts: list[BankAccount] | None = None,
    movements: list[CashMovement] | None = None,
) -> tuple[dict[date, Decimal], bool]:
    flows, unknown = build_bank_cash_external_flows(
        user,
        scope,
        calculation_currency=calculation_currency,
        amount_mapper=xirr_flow_amount_from_bank_movement,
        accounts=accounts,
        movements=movements,
    )
    return flows, unknown is not None
