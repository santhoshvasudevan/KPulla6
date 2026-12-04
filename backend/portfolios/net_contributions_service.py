from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from cash.models import CashEntryType, CashLedgerEntry
from debt.models import CashMovement, CashMovementDirection, CashMovementType
from fx.lookup import convert_amount_with_fill_from_maps, load_fx_rate_maps
from portfolios.scope import ResolvedPortfolioScope

FX_LOOKBACK_DAYS = 7


@dataclass(frozen=True)
class NetContributionsResult:
    currency: str
    gross_contributions: float | None
    gross_withdrawals: float | None
    net_contributions: float | None
    opening_capital: float | None
    coverage_status: str
    warnings: list[str]


def _convert(
    amount: Decimal,
    *,
    from_currency: str,
    to_currency: str,
    on_date: date,
    fx_maps: dict,
) -> Decimal | None:
    if from_currency == to_currency:
        return amount
    converted, _ = convert_amount_with_fill_from_maps(
        amount,
        from_currency,
        to_currency,
        on_date,
        fx_maps,
    )
    return converted


def build_net_contributions_report(
    *,
    scope: ResolvedPortfolioScope,
    display_currency: str,
    user,
) -> NetContributionsResult:
    ledger_entries = list(
        CashLedgerEntry.objects.filter(portfolio_id__in=scope.portfolio_ids).order_by("date", "id")
    )
    bank_entries = list(
        CashMovement.objects.filter(
            user=user,
            portfolio_id__in=scope.portfolio_ids,
            is_reversal=False,
        ).order_by("movement_date", "id")
    )
    if not ledger_entries and not bank_entries:
        return NetContributionsResult(
            currency=display_currency,
            gross_contributions=0.0,
            gross_withdrawals=0.0,
            net_contributions=0.0,
            opening_capital=None,
            coverage_status="needs_review",
            warnings=["No recorded funding entries found for the selected scope."],
        )

    min_date: date | None = None
    max_date: date | None = None
    fx_pairs: set[tuple[str, str]] = set()
    for e in ledger_entries:
        min_date = e.date if min_date is None else min(min_date, e.date)
        max_date = e.date if max_date is None else max(max_date, e.date)
        if e.currency != display_currency:
            fx_pairs.add((e.currency, display_currency))
    for e in bank_entries:
        min_date = e.movement_date if min_date is None else min(min_date, e.movement_date)
        max_date = e.movement_date if max_date is None else max(max_date, e.movement_date)
        if e.currency != display_currency:
            fx_pairs.add((e.currency, display_currency))

    assert min_date is not None and max_date is not None
    fx_maps = load_fx_rate_maps(
        fx_pairs,
        min_date - timedelta(days=FX_LOOKBACK_DAYS),
        max_date,
    ) if fx_pairs else {}

    gross_contrib = Decimal("0")
    gross_withdraw = Decimal("0")
    opening_capital = Decimal("0")
    fx_missing = False
    warnings: list[str] = []

    for entry in ledger_entries:
        mapped: Decimal | None = None
        if entry.entry_type == CashEntryType.CASH_DEPOSIT:
            mapped = entry.amount
            gross_bucket = "contrib"
        elif entry.entry_type == CashEntryType.CASH_WITHDRAWAL:
            mapped = abs(entry.amount)
            gross_bucket = "withdraw"
        elif entry.entry_type in {CashEntryType.TRANSFER_IN, CashEntryType.TRANSFER_OUT}:
            if scope.kind == "all_active":
                mapped = None
                gross_bucket = None
            elif entry.entry_type == CashEntryType.TRANSFER_IN:
                mapped = abs(entry.amount)
                gross_bucket = "contrib"
            else:
                mapped = abs(entry.amount)
                gross_bucket = "withdraw"
        else:
            mapped = None
            gross_bucket = None

        if mapped is None:
            continue
        converted = _convert(
            mapped,
            from_currency=entry.currency,
            to_currency=display_currency,
            on_date=entry.date,
            fx_maps=fx_maps,
        )
        if converted is None:
            fx_missing = True
            continue
        if gross_bucket == "contrib":
            gross_contrib += converted
        elif gross_bucket == "withdraw":
            gross_withdraw += converted

    for movement in bank_entries:
        if movement.movement_type == CashMovementType.OPENING_BALANCE:
            converted = _convert(
                movement.amount,
                from_currency=movement.currency,
                to_currency=display_currency,
                on_date=movement.movement_date,
                fx_maps=fx_maps,
            )
            if converted is None:
                fx_missing = True
                continue
            opening_capital += converted
            continue
        if movement.movement_type == CashMovementType.MANUAL_DEPOSIT:
            mapped = movement.amount
            bucket = "contrib"
        elif movement.movement_type == CashMovementType.MANUAL_WITHDRAWAL:
            mapped = movement.amount
            bucket = "withdraw"
        elif movement.movement_type in {CashMovementType.TRANSFER_IN, CashMovementType.TRANSFER_OUT}:
            if scope.kind == "all_active":
                continue
            bucket = "contrib" if movement.movement_type == CashMovementType.TRANSFER_IN else "withdraw"
            mapped = movement.amount
        else:
            continue

        converted = _convert(
            mapped,
            from_currency=movement.currency,
            to_currency=display_currency,
            on_date=movement.movement_date,
            fx_maps=fx_maps,
        )
        if converted is None:
            fx_missing = True
            continue
        if bucket == "contrib":
            gross_contrib += converted
        else:
            gross_withdraw += converted

    if fx_missing:
        warnings.append("Missing FX rates for one or more funding movements; converted totals are unavailable.")
        return NetContributionsResult(
            currency=display_currency,
            gross_contributions=None,
            gross_withdrawals=None,
            net_contributions=None,
            opening_capital=float(opening_capital),
            coverage_status="needs_review",
            warnings=warnings,
        )

    net = gross_contrib - gross_withdraw
    if opening_capital > 0:
        warnings.append("Opening Capital is tracked separately from known net contributions.")
    coverage_status = "partial_known" if opening_capital > 0 else "known_from_inception"
    return NetContributionsResult(
        currency=display_currency,
        gross_contributions=float(gross_contrib),
        gross_withdrawals=float(gross_withdraw),
        net_contributions=float(net),
        opening_capital=float(opening_capital) if opening_capital > 0 else None,
        coverage_status=coverage_status,
        warnings=warnings,
    )
