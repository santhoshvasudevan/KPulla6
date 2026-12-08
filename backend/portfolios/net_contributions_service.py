from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from cash.models import CashEntryType, CashLedgerEntry
from debt.models import CashMovement, CashMovementType
from debt.portfolio_value import bank_account_includable_in_scope
from fx.lookup import convert_amount_with_fill_from_maps, load_fx_rate_maps
from portfolios.scope import ResolvedPortfolioScope

FX_LOOKBACK_DAYS = 7


def _effective_bank_movements(rows: list[CashMovement]) -> list[CashMovement]:
    """Drop reversal rows and originals that have been reversed (canonical funding view)."""
    if not rows:
        return []
    ids = [row.id for row in rows]
    reversed_ids = set(
        CashMovement.objects.filter(is_reversal=True, reverses_id__in=ids).values_list(
            "reverses_id", flat=True
        )
    )
    from debt.savings_funding import TYPES
    return [row for row in rows if (row.movement_type in TYPES or (row.is_reversal and row.reverses_id and row.reverses.movement_type in TYPES)) or ((not row.is_reversal) and row.id not in reversed_ids)]


def _effective_broker_entries(rows: list[CashLedgerEntry]) -> list[CashLedgerEntry]:
    """Drop reversal rows and originals that have been reversed."""
    if not rows:
        return []
    ids = [row.id for row in rows]
    reversed_ids = set(
        CashLedgerEntry.objects.filter(is_reversal=True, reverses_id__in=ids).values_list(
            "reverses_id", flat=True
        )
    )
    return [row for row in rows if (not row.is_reversal) and row.id not in reversed_ids]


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
    ledger_entries = _effective_broker_entries(
        list(
            CashLedgerEntry.objects.filter(portfolio_id__in=scope.portfolio_ids).order_by(
                "date", "id"
            )
        )
    )
    bank_candidates = list(
        CashMovement.objects.filter(
            user=user,
        )
        .filter(
            # Candidate rows: associated to scope portfolios OR bank accounts that may be included.
            portfolio_id__in=scope.portfolio_ids
        )
        .select_related("bank_account", "reverses")
        .order_by("movement_date", "id")
    )
    # Also include movements on includable accounts even if movement.portfolio_id differs/missing.
    from debt.models import BankAccount

    candidate_accounts = list(
        BankAccount.objects.filter(user=user, is_active=True).select_related("portfolio")
    )
    includable_account_ids = {
        account.id
        for account in candidate_accounts
        if bank_account_includable_in_scope(account, scope)
    }
    extra_bank_candidates = list(
        CashMovement.objects.filter(
            user=user,
            bank_account_id__in=includable_account_ids,
        )
        .exclude(id__in=[row.id for row in bank_candidates])
        .select_related("bank_account", "reverses")
        .order_by("movement_date", "id")
    )
    bank_entries = _effective_bank_movements(bank_candidates + extra_bank_candidates)
    from debt.savings_funding import load_funding_evidence
    load_funding_evidence(bank_entries)

    if not ledger_entries and not bank_entries:
        # Still surface excluded-account activity warnings when present.
        excluded_only = _effective_bank_movements(
            list(
                CashMovement.objects.filter(
                    user=user,
                    portfolio_id__in=scope.portfolio_ids,
                ).select_related("bank_account", "reverses")
            )
        )
        warnings = []
        if any(
            row.bank_account_id and not bank_account_includable_in_scope(row.bank_account, scope)
            for row in excluded_only
        ):
            warnings.append(
                "Excluded-account bank movements are outside portfolio value and are not counted "
                "as Known Net Contributions."
            )
        return NetContributionsResult(
            currency=display_currency,
            gross_contributions=0.0,
            gross_withdrawals=0.0,
            net_contributions=0.0,
            opening_capital=None,
            coverage_status="needs_review" if warnings else "needs_review",
            warnings=warnings or ["No recorded funding entries found for the selected scope."],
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
    unresolved_funding = False
    excluded_account_funding = False

    from cash.broker_savings import (
        broker_savings_bank_movement_ids,
        broker_savings_broker_entry_ids,
    )

    internal_broker_ids = broker_savings_broker_entry_ids(
        [entry.id for entry in ledger_entries]
    )
    from transactions.broker_stock_import import broker_import_transfer_entry_ids

    imported_transfer_ids = broker_import_transfer_entry_ids(
        [entry.id for entry in ledger_entries]
    )
    internal_bank_ids = broker_savings_bank_movement_ids(
        [movement.id for movement in bank_entries]
    )

    for entry in ledger_entries:
        mapped: Decimal | None = None
        if entry.id in internal_broker_ids or entry.id in imported_transfer_ids:
            # Broker-to-savings and imported transfer movements are internal.
            # They are not a contribution or withdrawal, matched or unmatched.
            mapped = None
            gross_bucket = None
        elif entry.entry_type == CashEntryType.CASH_DEPOSIT:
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
            # Adjustments and settlements are not contributions.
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
        account = movement.bank_account
        includable = account is not None and bank_account_includable_in_scope(account, scope)
        if movement.id in internal_bank_ids:
            continue
        if not includable:
            if movement.portfolio_id in scope.portfolio_ids:
                excluded_account_funding = True
            continue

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
        from debt.savings_funding import TYPES, effective_external
        if movement.movement_type in TYPES or (movement.is_reversal and movement.reverses_id and movement.reverses.movement_type in TYPES):
            if not effective_external(movement):
                from debt.savings_funding import is_internal
                if not is_internal(movement):
                    unresolved_funding = True
                continue
            mapped = movement.amount
            bucket = 'contrib' if movement.direction == 'CREDIT' else 'withdraw'
        elif movement.movement_type == CashMovementType.MANUAL_DEPOSIT:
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

    # Catch excluded-account movements associated to the scope even when not in bank_entries merge.
    if not excluded_account_funding:
        for movement in _effective_bank_movements(
            list(
                CashMovement.objects.filter(
                    user=user,
                    portfolio_id__in=scope.portfolio_ids,
                ).select_related("bank_account", "reverses")
            )
        ):
            if movement.bank_account_id and not bank_account_includable_in_scope(
                movement.bank_account, scope
            ):
                excluded_account_funding = True
                break

    if excluded_account_funding:
        warnings.append(
            "Excluded-account bank movements are outside portfolio value and are not counted "
            "as Known Net Contributions; review boundary-crossing funding if investments were funded "
            "from those accounts."
        )

    if unresolved_funding:
        warnings.append('Imported savings funding has unresolved provenance; Known Net Contributions are partial and cash-aware returns are unavailable from the first unresolved movement.')
    if fx_missing:
        warnings.append("Missing FX rates for one or more funding movements; converted totals are unavailable.")
        return NetContributionsResult(
            currency=display_currency,
            gross_contributions=None,
            gross_withdrawals=None,
            net_contributions=None,
            opening_capital=float(opening_capital) if opening_capital > 0 else None,
            coverage_status="needs_review",
            warnings=warnings,
        )

    net = gross_contrib - gross_withdraw
    if opening_capital > 0:
        warnings.append("Opening Capital is tracked separately from known net contributions.")
    coverage_status = "partial_known" if opening_capital > 0 or unresolved_funding else "known_from_inception"
    if not ledger_entries and not any(
        bank_account_includable_in_scope(m.bank_account, scope)
        for m in bank_entries
        if m.bank_account_id
    ):
        # Only excluded activity existed.
        if excluded_account_funding and gross_contrib == 0 and gross_withdraw == 0:
            coverage_status = "needs_review"
    return NetContributionsResult(
        currency=display_currency,
        gross_contributions=float(gross_contrib),
        gross_withdrawals=float(gross_withdraw),
        net_contributions=float(net),
        opening_capital=float(opening_capital) if opening_capital > 0 else None,
        coverage_status=coverage_status,
        warnings=warnings,
    )
