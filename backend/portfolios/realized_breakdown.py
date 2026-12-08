"""Portfolio realized breakdown: sale gains plus net credited income, once."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Prefetch

from cash.models import CashEntryType, CashLedgerEntry
from debt.models import (
    CashMovement,
    CashMovementDirection,
    CashMovementType,
    FixedDepositInterestPayment,
    FixedDepositSettlement,
)
from debt.portfolio_value import bank_account_includable_in_scope
from finance.realized_income import (
    IncomeAmount,
    combine_income_amounts,
    credited_from_gross,
    credited_from_posted_net,
    parse_supplied_withholding,
)
from fx.lookup import convert_amount_with_fill_from_maps, load_fx_rate_maps
from portfolios.scope import ResolvedPortfolioScope
from transactions.models import BrokerImportComponent, Transaction, TransactionType

FX_LOOKBACK_DAYS = 7

INCOME_ENTRY_TYPES = frozenset(
    {
        CashEntryType.DIVIDEND_CASH,
        CashEntryType.INTEREST,
        CashEntryType.COUPON,
    }
)

SALE_GAINS = "sale_gains"
DIVIDENDS = "dividends"
COUPONS = "coupons"
BROKER_CASH_INTEREST = "broker_cash_interest"
SAVINGS_CASH_INTEREST = "savings_cash_interest"
FIXED_DEPOSIT_INCOME = "fixed_deposit_income"

LINE_ORDER = (
    (SALE_GAINS, "Sale gains"),
    (DIVIDENDS, "Dividends"),
    (COUPONS, "Bond coupons"),
    (BROKER_CASH_INTEREST, "Broker cash interest"),
    (SAVINGS_CASH_INTEREST, "Savings cash interest"),
    (FIXED_DEPOSIT_INCOME, "Fixed-deposit income"),
)

INCOME_KEYS = frozenset(key for key, _label in LINE_ORDER if key != SALE_GAINS)

UNCONVERTED_INCOME_WARNING = (
    "Unconverted income is excluded from Realized P/L. "
    "The realized breakdown marks that line unavailable."
)
PARTIAL_INCOME_WARNING = (
    "Some income in a line could not be converted and is excluded from Realized P/L. "
    "That line includes only the converted amount."
)


@dataclass(frozen=True)
class _NativeIncome:
    kind: str
    amount: IncomeAmount
    currency: str
    on_date: date


@dataclass(frozen=True)
class RealizedLine:
    key: str
    label: str
    net: Decimal | None
    gross: Decimal | None
    withholding: Decimal | None
    detail_status: str


@dataclass(frozen=True)
class RealizedBreakdown:
    currency: str
    lines: list[RealizedLine]
    included_income: Decimal
    fx_status: str
    warnings: list[str]

    def payload(self) -> dict:
        return {
            "currency": self.currency,
            "fx_status": self.fx_status,
            "lines": [
                {
                    "key": line.key,
                    "label": line.label,
                    "net": _number(line.net),
                    "gross": _number(line.gross),
                    "withholding": _number(line.withholding),
                    "detail_status": line.detail_status,
                }
                for line in self.lines
            ],
            "warnings": list(self.warnings),
        }


def _number(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value)


def _detail_status(
    amount: IncomeAmount,
    *,
    had_events: bool,
    fx_gap: bool,
    fx_partial: bool = False,
) -> str:
    if fx_partial:
        return "fx_partial"
    if fx_gap:
        return "fx_unavailable"
    if not had_events:
        return "none"
    if amount.gross is not None and amount.withholding is not None:
        return "gross_and_withholding"
    if amount.gross is not None:
        return "withholding_unavailable"
    return "net_only"


def _header_key(value: str) -> str:
    text = (value or "").replace("\ufeff", "").strip().lower().replace("_", " ").replace("-", " ")
    return " ".join(text.split())


def _source_tax_cell_is_blank(component: BrokerImportComponent) -> bool:
    """True only when the retained source row shows a blank tax cell.

    A stored zero is explicit when the source cell is zero or when the
    original cell cannot be read. A blank cell is not turned into zero.
    """
    source_line = component.source_line or ""
    source_text = (component.proposal.source_text or "").lstrip("\ufeff")
    header_line = ""
    for line in source_text.splitlines():
        if line.strip():
            header_line = line
            break
    if not header_line or not source_line:
        return False
    headers = [_header_key(cell) for cell in header_line.split(";")]
    if headers.count("tax") != 1:
        return False
    cells = source_line.split(";")
    if len(cells) != len(headers):
        return False
    return cells[headers.index("tax")].strip() == ""


def _withholding_from_components(entry: CashLedgerEntry) -> Decimal | None:
    components = list(entry.broker_import_components.all())
    if not components:
        return None
    for component in components:
        normalized = component.normalized_json or {}
        if "tax" not in normalized and "withholding" not in normalized:
            continue
        raw = normalized["tax"] if "tax" in normalized else normalized["withholding"]
        parsed = parse_supplied_withholding(raw)
        if parsed is None:
            return None
        if parsed == 0 and _source_tax_cell_is_blank(component):
            return None
        return parsed
    return None


def _linked_dividend_amount(txn: Transaction) -> IncomeAmount | None:
    if txn.dividend_gross is None:
        return None
    return credited_from_gross(
        gross=txn.dividend_gross,
        withholding=txn.dividend_tax_withheld,
    )


def _collect_broker_income(scope: ResolvedPortfolioScope) -> list[_NativeIncome]:
    if not scope.portfolio_ids:
        return []
    entries = list(
        CashLedgerEntry.objects.filter(
            portfolio_id__in=scope.portfolio_ids,
            entry_type__in=INCOME_ENTRY_TYPES,
        )
        .select_related("linked_transaction")
        .prefetch_related(
            Prefetch(
                "broker_import_components",
                queryset=BrokerImportComponent.objects.select_related("proposal"),
            )
        )
        .order_by("date", "id")
    )
    income_ids = [entry.id for entry in entries]
    reversed_ids = set(
        CashLedgerEntry.objects.filter(is_reversal=True, reverses_id__in=income_ids).values_list(
            "reverses_id", flat=True
        )
    ) if income_ids else set()
    events: list[_NativeIncome] = []
    counted_dividends: set[int] = set()
    for entry in entries:
        if entry.is_reversal or entry.id in reversed_ids:
            continue
        txn = entry.linked_transaction
        if entry.entry_type == CashEntryType.DIVIDEND_CASH and txn is not None:
            if txn.type != TransactionType.DIVIDEND or txn.id in counted_dividends:
                continue
            counted_dividends.add(txn.id)
            amount = _linked_dividend_amount(txn)
            if amount is None:
                # Linked cash exists, but the transaction has no supported gross.
                # The ledger row for this path is the gross credit. Without a
                # stored withholding, keep the posted cash and do not invent tax.
                amount = credited_from_posted_net(posted=entry.amount, withholding=None)
            events.append(
                _NativeIncome(DIVIDENDS, amount, entry.currency, entry.date)
            )
            continue
        if entry.entry_type == CashEntryType.DIVIDEND_CASH:
            kind = DIVIDENDS
        elif entry.entry_type == CashEntryType.COUPON:
            kind = COUPONS
        else:
            kind = BROKER_CASH_INTEREST
        amount = credited_from_posted_net(
            posted=entry.amount,
            withholding=_withholding_from_components(entry),
        )
        events.append(_NativeIncome(kind, amount, entry.currency, entry.date))

    counted = counted_dividends
    leftovers = Transaction.objects.filter(
        portfolio_id__in=scope.portfolio_ids,
        type=TransactionType.DIVIDEND,
    ).order_by("date", "id")
    for txn in leftovers:
        if txn.id in counted or txn.dividend_gross is None:
            continue
        amount = _linked_dividend_amount(txn)
        if amount is None:
            continue
        events.append(
            _NativeIncome(DIVIDENDS, amount, txn.currency or "EUR", txn.date)
        )
    return events


def _fd_cash_movement_ids(user: AbstractBaseUser, scope: ResolvedPortfolioScope) -> set[int]:
    if not scope.portfolio_ids:
        return set()
    ids: set[int] = set()
    payment_rows = FixedDepositInterestPayment.objects.filter(
        user=user,
        fixed_deposit__portfolio_id__in=scope.portfolio_ids,
    ).values_list("cash_movement_id", flat=True)
    ids.update(row for row in payment_rows if row is not None)
    settlement_rows = FixedDepositSettlement.objects.filter(
        user=user,
        fixed_deposit__portfolio_id__in=scope.portfolio_ids,
    ).values_list("interest_cash_movement_id", "principal_cash_movement_id")
    for interest_id, principal_id in settlement_rows:
        if interest_id is not None:
            ids.add(interest_id)
        if principal_id is not None:
            ids.add(principal_id)
    return ids


def _collect_savings_interest(
    user: AbstractBaseUser,
    scope: ResolvedPortfolioScope,
    *,
    fd_cash_ids: set[int],
) -> list[_NativeIncome]:
    movements = list(
        CashMovement.objects.filter(
            user=user,
            movement_type=CashMovementType.SAVINGS_INTEREST,
        ).select_related("bank_account")
    )
    movement_ids = [movement.id for movement in movements]
    reversed_ids = set(
        CashMovement.objects.filter(is_reversal=True, reverses_id__in=movement_ids).values_list(
            "reverses_id", flat=True
        )
    ) if movement_ids else set()
    events: list[_NativeIncome] = []
    for movement in movements:
        if movement.is_reversal or movement.id in reversed_ids or movement.id in fd_cash_ids:
            continue
        if movement.direction != CashMovementDirection.CREDIT:
            continue
        if movement.linked_fixed_deposit_id is not None:
            continue
        account = movement.bank_account
        if account is None or not bank_account_includable_in_scope(account, scope):
            continue
        events.append(
            _NativeIncome(
                SAVINGS_CASH_INTEREST,
                credited_from_posted_net(posted=movement.amount, withholding=None),
                movement.currency,
                movement.movement_date,
            )
        )
    return events


def _collect_fd_income(
    user: AbstractBaseUser,
    scope: ResolvedPortfolioScope,
) -> list[_NativeIncome]:
    if not scope.portfolio_ids:
        return []
    events: list[_NativeIncome] = []
    payments = (
        FixedDepositInterestPayment.objects.filter(
            user=user,
            is_reversed=False,
            fixed_deposit__portfolio_id__in=scope.portfolio_ids,
        )
        .select_related("fixed_deposit")
        .order_by("payment_date", "id")
    )
    for payment in payments:
        events.append(
            _NativeIncome(
                FIXED_DEPOSIT_INCOME,
                credited_from_gross(
                    gross=payment.gross_interest,
                    withholding=payment.tax_withheld,
                ),
                payment.currency,
                payment.payment_date,
            )
        )
    settlements = (
        FixedDepositSettlement.objects.filter(
            user=user,
            fixed_deposit__portfolio_id__in=scope.portfolio_ids,
            net_interest__gt=0,
        )
        .select_related("fixed_deposit")
        .order_by("settlement_date", "id")
    )
    for settlement in settlements:
        events.append(
            _NativeIncome(
                FIXED_DEPOSIT_INCOME,
                credited_from_gross(
                    gross=settlement.gross_interest,
                    withholding=settlement.tax_withheld,
                ),
                settlement.currency,
                settlement.settlement_date,
            )
        )
    return events


def _convert_amount(
    amount: Decimal,
    *,
    currency: str,
    display_currency: str,
    on_date: date,
    fx_maps,
) -> Decimal | None:
    if currency == display_currency or amount == 0:
        return amount
    converted, _status = convert_amount_with_fill_from_maps(
        amount,
        currency,
        display_currency,
        on_date,
        fx_maps,
        max_fill_days=FX_LOOKBACK_DAYS,
    )
    return converted


def _convert_known(
    value: Decimal | None,
    *,
    currency: str,
    display_currency: str,
    on_date: date,
    fx_maps,
) -> Decimal | None:
    if value is None:
        return None
    return _convert_amount(
        value,
        currency=currency,
        display_currency=display_currency,
        on_date=on_date,
        fx_maps=fx_maps,
    )


def _convert_event(event: _NativeIncome, *, display_currency: str, fx_maps) -> IncomeAmount | None:
    currency = (event.currency or display_currency).strip().upper() or display_currency
    net = _convert_amount(
        event.amount.net,
        currency=currency,
        display_currency=display_currency,
        on_date=event.on_date,
        fx_maps=fx_maps,
    )
    if net is None:
        return None
    # Keep a stored gross when withholding is unknown. Drop only a detail
    # figure that itself has no cached rate. Do not infer one.
    return IncomeAmount(
        net=net,
        gross=_convert_known(
            event.amount.gross,
            currency=currency,
            display_currency=display_currency,
            on_date=event.on_date,
            fx_maps=fx_maps,
        ),
        withholding=_convert_known(
            event.amount.withholding,
            currency=currency,
            display_currency=display_currency,
            on_date=event.on_date,
            fx_maps=fx_maps,
        ),
    )


def build_realized_breakdown(
    *,
    user: AbstractBaseUser | None,
    scope: ResolvedPortfolioScope,
    display_currency: str,
    sale_gains: Decimal,
) -> RealizedBreakdown:
    """Sale gains plus each supported income source, in display currency.

    Cash principal, redemption principal, fees, standalone tax, and reversals
    are not income. A linked dividend transaction and its ledger cash are one
    credit. An FD payment or settlement is the FD return; its bank movement is
    not counted again. Savings interest outside the included bank scope is omitted.
    """
    display = (display_currency or "EUR").strip().upper() or "EUR"
    native: list[_NativeIncome] = []
    if user is not None:
        native.extend(_collect_broker_income(scope))
        fd_cash_ids = _fd_cash_movement_ids(user, scope)
        native.extend(_collect_savings_interest(user, scope, fd_cash_ids=fd_cash_ids))
        native.extend(_collect_fd_income(user, scope))

    fx_pairs = {
        ((event.currency or display).strip().upper(), display)
        for event in native
        if (event.currency or display).strip().upper() != display
    }
    fx_maps = {}
    if fx_pairs and native:
        start = min(event.on_date for event in native) - timedelta(days=FX_LOOKBACK_DAYS)
        end = max(event.on_date for event in native)
        fx_maps = load_fx_rate_maps(fx_pairs, start, end)

    converted: dict[str, list[IncomeAmount]] = {key: [] for key in INCOME_KEYS}
    gaps: set[str] = set()
    for event in native:
        amount = _convert_event(event, display_currency=display, fx_maps=fx_maps)
        if amount is None:
            gaps.add(event.kind)
            continue
        converted[event.kind].append(amount)

    lines: list[RealizedLine] = [
        RealizedLine(
            key=SALE_GAINS,
            label="Sale gains",
            net=sale_gains,
            gross=None,
            withholding=None,
            detail_status="not_income",
        )
    ]
    included = Decimal("0")
    any_partial = False
    any_unavailable = False
    for key, label in LINE_ORDER:
        if key == SALE_GAINS:
            continue
        had_events = bool(converted[key]) or key in gaps
        if key in gaps and not converted[key]:
            any_unavailable = True
            lines.append(
                RealizedLine(
                    key=key,
                    label=label,
                    net=None,
                    gross=None,
                    withholding=None,
                    detail_status="fx_unavailable",
                )
            )
            continue
        amount = combine_income_amounts(converted[key])
        included += amount.net
        partial = key in gaps
        if partial:
            any_partial = True
        lines.append(
            RealizedLine(
                key=key,
                label=label,
                net=amount.net,
                gross=amount.gross,
                withholding=amount.withholding,
                detail_status=_detail_status(
                    amount,
                    had_events=had_events,
                    fx_gap=False,
                    fx_partial=partial,
                ),
            )
        )

    warnings: list[str] = []
    if any_partial:
        warnings.append(PARTIAL_INCOME_WARNING)
    if any_unavailable:
        warnings.append(UNCONVERTED_INCOME_WARNING)
    if gaps and any(converted[key] for key in INCOME_KEYS):
        fx_status = "fx_partial"
    elif gaps:
        fx_status = "fx_unavailable"
    else:
        fx_status = "ok"
    return RealizedBreakdown(
        currency=display,
        lines=lines,
        included_income=included,
        fx_status=fx_status,
        warnings=warnings,
    )
