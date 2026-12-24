from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as date_type
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction as db_transaction
from django.db.models import Max, Min, QuerySet

from portfolios.models import Portfolio
from portfolios.scope import (
    PortfolioScopeError,
    resolve_portfolio_id_or_default,
    resolve_portfolio_scope,
)
from portfolios.services import PortfolioNotFoundError, list_active_portfolios
from finance.cash import mf_sell_cash_proceeds, stock_sell_cash_proceeds
from transactions.models import Transaction, TransactionType


class TransactionNotFoundError(Exception):
    pass


class TransactionValidationError(Exception):
    pass


PAIRED_SECURITY_MIGRATION_TYPES = frozenset(
    {TransactionType.SECURITY_DELIVERY, TransactionType.SECURITY_RECEIPT}
)
SECURITY_MIGRATION_PUBLIC_CODE = "security_migration_import_only"
SECURITY_MIGRATION_PUBLIC_DETAIL = (
    "SECURITY_DELIVERY and SECURITY_RECEIPT are posted only by a verified "
    "native broker security migration. Pair the delivery and receipt in that import."
)


class SecurityMigrationPostingError(TransactionValidationError):
    """A public write tried to post a security migration without the native pair."""

    code = SECURITY_MIGRATION_PUBLIC_CODE

    def __init__(self, message: str | None = None, errors: list[dict[str, Any]] | None = None):
        super().__init__(message or SECURITY_MIGRATION_PUBLIC_DETAIL)
        self.errors = errors or []


def raise_for_public_security_migration(payloads, errors) -> None:
    """Reject generic import rows that name a paired migration type."""
    reserved = [
        error
        for error in errors
        if error.get("code") == SECURITY_MIGRATION_PUBLIC_CODE
    ]
    if any(
        item.get("type") in PAIRED_SECURITY_MIGRATION_TYPES for item in payloads
    ) and not reserved:
        reserved = [
            {
                "row": 0,
                "field": "Action",
                "code": SECURITY_MIGRATION_PUBLIC_CODE,
                "message": SECURITY_MIGRATION_PUBLIC_DETAIL,
            }
        ]
    if reserved:
        raise SecurityMigrationPostingError(errors=reserved)


def _assert_public_transaction_type(validated_data: dict[str, Any]) -> None:
    if validated_data.get("type") in PAIRED_SECURITY_MIGRATION_TYPES:
        raise SecurityMigrationPostingError()


class AppliedBrokerImportError(Exception):
    """An applied broker stock trade is not a generic edit or delete."""

    code = "broker_import_locked"

    def __init__(self):
        super().__init__(
            "This transaction was posted by a broker stock import and cannot be "
            "edited or deleted. An audited correction uses the statement correction "
            "preview, not this import."
        )


def assert_transaction_mutable(transaction: Transaction) -> None:
    if transaction.broker_import_components.exists():
        raise AppliedBrokerImportError()


from transactions.cash_settlement import (  # noqa: E402 — after exception classes
    delete_linked_settlement_before_transaction,
    save_transaction_with_stock_settlement,
    sync_stock_settlement,
)


@dataclass
class PaginatedTransactions:
    items: list[Transaction]
    total: int
    page: int
    page_size: int
    pages: int


def _base_queryset() -> QuerySet[Transaction]:
    return (
        Transaction.objects.select_related(
            "portfolio",
            "stock_identity",
            "stock_identity__asset",
            "mutual_fund_detail",
            "mutual_fund_detail__folio",
            "mutual_fund_detail__folio__asset",
            "mutual_fund_detail__folio__asset__mutual_fund_profile",
        )
        .order_by("-date", "-id")
    )


def _normalize_symbols(
    asset_symbol: str | None,
    symbols: list[str] | None,
) -> list[str] | None:
    raw: list[str] = []
    if asset_symbol:
        raw.append(asset_symbol)
    if symbols:
        raw.extend(symbols)
    normalized = [s.strip().upper() for s in raw if s and s.strip()]
    if not normalized:
        return None
    # Preserve order while removing duplicates.
    seen: set[str] = set()
    unique: list[str] = []
    for sym in normalized:
        if sym not in seen:
            seen.add(sym)
            unique.append(sym)
    return unique


def _apply_transaction_filters(
    queryset: QuerySet[Transaction],
    *,
    asset_symbol: str | None,
    symbols: list[str] | None,
    date_from: date_type | None,
    date_to: date_type | None,
) -> QuerySet[Transaction]:
    normalized_symbols = _normalize_symbols(asset_symbol, symbols)
    if normalized_symbols:
        # asset_symbol is stored upper-cased, so an upper-cased __in is
        # effectively case-insensitive.
        queryset = queryset.filter(asset_symbol__in=normalized_symbols)
    if date_from is not None:
        queryset = queryset.filter(date__gte=date_from)
    if date_to is not None:
        queryset = queryset.filter(date__lte=date_to)
    return queryset


def list_transactions(
    user: AbstractBaseUser,
    *,
    page: int = 1,
    page_size: int = 20,
    asset_symbol: str | None = None,
    symbols: list[str] | None = None,
    date_from: date_type | None = None,
    date_to: date_type | None = None,
    portfolio_scope: str | None = None,
    portfolio_id: int | None = None,
) -> PaginatedTransactions:
    if date_from is not None and date_to is not None and date_from > date_to:
        raise TransactionValidationError("date_from must not be after date_to")

    try:
        scope = resolve_portfolio_scope(
            user,
            portfolio_scope=portfolio_scope,
            portfolio_id=portfolio_id,
        )
    except PortfolioScopeError as exc:
        raise TransactionValidationError(str(exc)) from exc
    except PortfolioNotFoundError as exc:
        raise exc

    queryset = _base_queryset()
    if scope.portfolio_ids is not None:
        if not scope.portfolio_ids:
            return PaginatedTransactions(
                items=[],
                total=0,
                page=page,
                page_size=page_size,
                pages=1 if page_size > 0 else 1,
            )
        queryset = queryset.filter(portfolio_id__in=scope.portfolio_ids)

    queryset = _apply_transaction_filters(
        queryset,
        asset_symbol=asset_symbol,
        symbols=symbols,
        date_from=date_from,
        date_to=date_to,
    )

    total = queryset.count()
    offset = (page - 1) * page_size
    items = list(queryset[offset : offset + page_size])
    pages = (total + page_size - 1) // page_size if page_size > 0 else 1

    return PaginatedTransactions(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


@dataclass
class TransactionFilterOptions:
    portfolios: list[dict[str, Any]] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    types: list[str] = field(default_factory=list)
    date_min: str | None = None
    date_max: str | None = None


def get_transaction_filter_options(
    user: AbstractBaseUser,
    *,
    portfolio_scope: str | None = None,
    portfolio_id: int | None = None,
) -> TransactionFilterOptions:
    """Distinct filter values for the transactions table, scoped to the
    requested portfolio selection. Portfolio options always list active real
    portfolios so the dropdown can broaden the current scope."""
    try:
        scope = resolve_portfolio_scope(
            user,
            portfolio_scope=portfolio_scope,
            portfolio_id=portfolio_id,
        )
    except PortfolioScopeError as exc:
        raise TransactionValidationError(str(exc)) from exc

    queryset = _base_queryset()
    if scope.portfolio_ids is not None:
        if not scope.portfolio_ids:
            queryset = queryset.none()
        else:
            queryset = queryset.filter(portfolio_id__in=scope.portfolio_ids)

    # Drop the base ORDER BY: Django appends ordering columns to the SELECT for
    # DISTINCT, which would otherwise break row-level distinctness.
    distinct_qs = queryset.order_by()
    symbols = sorted(
        distinct_qs.values_list("asset_symbol", flat=True).distinct()
    )
    types = sorted(
        distinct_qs.values_list("type", flat=True).distinct()
    )
    bounds = queryset.aggregate(date_min=Min("date"), date_max=Max("date"))

    portfolios = [
        {"id": p.id, "name": p.name}
        for p in list_active_portfolios(user)
    ]

    return TransactionFilterOptions(
        portfolios=portfolios,
        symbols=list(symbols),
        types=list(types),
        date_min=bounds["date_min"].isoformat() if bounds["date_min"] else None,
        date_max=bounds["date_max"].isoformat() if bounds["date_max"] else None,
    )


def get_transaction(user: AbstractBaseUser, transaction_id: int) -> Transaction:
    transaction = (
        _base_queryset()
        .filter(pk=transaction_id, portfolio__user=user)
        .first()
    )
    if not transaction:
        raise TransactionNotFoundError("Transaction not found")
    return transaction


@db_transaction.atomic
def create_transaction(user: AbstractBaseUser, *, validated_data: dict[str, Any]) -> Transaction:
    _assert_public_transaction_type(validated_data)
    portfolio_id = validated_data.pop("portfolio_id", None)
    try:
        resolved_id = resolve_portfolio_id_or_default(user, portfolio_id)
    except PortfolioNotFoundError:
        raise

    from transactions.stock_identity import identity_data, save_identity
    identity = identity_data(validated_data["asset_symbol"], validated_data.pop("stock_asset_id", None),
                             validated_data.pop("stock_manual_identity", None))
    stock_session = validated_data.pop("stock_session", "UNKNOWN")
    from portfolios.saved_dashboard_refresh import (
        begin_covered_transaction_commit,
        note_covered_transaction_commit,
    )

    baseline = begin_covered_transaction_commit(user)
    transaction = Transaction(portfolio_id=resolved_id, **validated_data)
    save_transaction_with_stock_settlement(transaction)
    save_identity(transaction, identity)
    from transactions.stock_price_checks import recheck_identity
    recheck_identity(transaction, stock_session)
    created = get_transaction(user, transaction.id)
    note_covered_transaction_commit(user, created, baseline)
    return created


@db_transaction.atomic
def update_transaction(
    user: AbstractBaseUser,
    transaction_id: int,
    *,
    validated_data: dict[str, Any],
    update_portfolio: bool,
) -> Transaction:
    transaction = get_transaction(user, transaction_id)
    _assert_public_transaction_type(validated_data)
    assert_transaction_mutable(transaction)

    if update_portfolio:
        portfolio_id = validated_data.pop("portfolio_id", None)
        try:
            transaction.portfolio_id = resolve_portfolio_id_or_default(user, portfolio_id)
        except PortfolioNotFoundError:
            raise
    else:
        validated_data.pop("portfolio_id", None)

    existing_identity = getattr(transaction, "stock_identity", None)
    if existing_identity is not None and not {"stock_asset_id", "stock_manual_identity"}.intersection(validated_data) and validated_data.get("asset_symbol", transaction.asset_symbol).upper() != existing_identity.symbol.upper():
        raise TransactionValidationError("Select the new stock identity before changing its symbol.")
    from transactions.stock_identity import identity_data, save_identity
    identity = identity_data(validated_data.get("asset_symbol", transaction.asset_symbol),
                             validated_data.pop("stock_asset_id", None), validated_data.pop("stock_manual_identity", None))
    stock_session = validated_data.pop("stock_session", None)
    for field, value in validated_data.items():
        setattr(transaction, field, value)
    transaction.save()
    sync_stock_settlement(transaction)
    save_identity(transaction, identity)
    from transactions.stock_price_checks import recheck_identity
    recheck_identity(get_transaction(user, transaction.id), stock_session)
    return get_transaction(user, transaction.id)


@db_transaction.atomic
def delete_transaction(user: AbstractBaseUser, transaction_id: int) -> None:
    transaction = get_transaction(user, transaction_id)
    assert_transaction_mutable(transaction)
    from django.core.exceptions import ObjectDoesNotExist

    try:
        detail = transaction.mutual_fund_detail
    except ObjectDoesNotExist:
        detail = None
    if (
        detail is not None
        and transaction.type in {TransactionType.BUY, TransactionType.SELL}
    ):
        from transactions.mf_unit_guard import guard_mutual_fund_units

        guard_mutual_fund_units(folio=detail.folio, exclude_id=transaction.id)
    from transactions.models import PendingMutualFundPurchase

    if PendingMutualFundPurchase.objects.filter(completed_transaction_id=transaction.id).exists():
        raise TransactionValidationError(
            "This purchase reuses its pending payment. Deleting the holding does not remove that cash posting."
        )
    from transactions.pending_mf_redemption import redemption_sale_is_locked

    if redemption_sale_is_locked(transaction.id):
        raise TransactionValidationError(
            "This sale replaced an executed redemption. Deleting it would put the units back without an audited reversal."
        )
    delete_linked_settlement_before_transaction(transaction)
    transaction.delete()


def normalize_asset_symbol(symbol: str) -> str:
    return (symbol or "").strip().upper()


@dataclass
class CsvImportResult:
    success: bool
    imported_count: int
    errors: list[dict[str, Any]]


class CsvImportAborted(TransactionValidationError):
    """A row failed after parsing; raised so the whole import transaction rolls back."""

    def __init__(self, errors: list[dict[str, Any]]):
        super().__init__(errors[0]["message"] if errors else "CSV import aborted")
        self.errors = errors


def preview_csv_cash_for_import(
    user: AbstractBaseUser,
    *,
    csv_text: str,
    portfolio_id: int | None = None,
):
    """Parse CSV and return cash shortfall preview for cash-aware portfolios."""
    from transactions.csv_cash_preview import (
        CsvCashPreviewResult,
        simulate_csv_cash_preview,
    )
    from transactions.csv_import import parse_import_csv

    csv_format, payloads, parse_errors = parse_import_csv(csv_text)
    raise_for_public_security_migration(payloads, parse_errors)
    if parse_errors:
        return CsvCashPreviewResult(
            cash_aware=False,
            can_import_without_deposits=False,
            row_errors=parse_errors,
        )

    try:
        target_portfolio_id = resolve_portfolio_id_or_default(user, portfolio_id)
    except PortfolioNotFoundError:
        raise

    portfolio = Portfolio.objects.get(pk=target_portfolio_id)
    preview = simulate_csv_cash_preview(
        portfolio, csv_format=csv_format or "stock", payloads=payloads
    )
    if parse_errors:
        preview.row_errors = parse_errors
    return preview


@db_transaction.atomic
def import_transactions_from_csv(
    user: AbstractBaseUser,
    *,
    csv_text: str,
    portfolio_id: int | None = None,
    create_cash_deposits: bool = False,
    cash_preview_confirmed: bool = False,
) -> CsvImportResult:
    from cash.services import create_cash_deposit
    from transactions.csv_cash_preview import (
        CsvImportCashPreviewRequired,
        simulate_csv_cash_preview,
    )
    from transactions.csv_import import _mf_error_field, parse_import_csv
    from transactions.mf_unit_guard import InsufficientUnitsError
    from transactions.mutual_fund_services import create_mutual_fund_transaction

    csv_format, payloads, parse_errors = parse_import_csv(csv_text)
    raise_for_public_security_migration(payloads, parse_errors)
    if parse_errors:
        return CsvImportResult(success=False, imported_count=0, errors=parse_errors)

    try:
        target_portfolio_id = resolve_portfolio_id_or_default(user, portfolio_id)
    except PortfolioNotFoundError:
        raise

    portfolio = Portfolio.objects.get(pk=target_portfolio_id)

    if portfolio.cash_aware_enabled:
        preview = simulate_csv_cash_preview(
            portfolio, csv_format=csv_format or "stock", payloads=payloads
        )
        if not preview.can_import_without_deposits:
            if not (create_cash_deposits and cash_preview_confirmed):
                raise CsvImportCashPreviewRequired(preview)
            for dep in preview.proposed_deposits:
                create_cash_deposit(
                    user,
                    portfolio_id=dep.portfolio_id,
                    entry_date=dep.date,
                    currency=dep.currency,
                    amount=dep.amount,
                    source_of_funds=dep.source_of_funds,
                    note=dep.note,
                )

    if csv_format == "stock":
        for data in payloads:
            validated = validate_transaction_payload(
                txn_type=data["type"],
                asset_symbol=data.get("asset_symbol"),
                date=data.get("date"),
                quantity=data.get("quantity"),
                price_per_share=data.get("price_per_share"),
                fees=data.get("fees"),
                currency=data.get("currency"),
                split_from=data.get("split_from"),
                split_to=data.get("split_to"),
            )
            create_transaction(
                user,
                validated_data={**validated, "portfolio_id": target_portfolio_id},
            )
    elif csv_format == "mf":
        # One payload per data row, in file order (any row error aborts parsing).
        for line_no, data in enumerate(payloads, start=2):
            try:
                create_mutual_fund_transaction(
                    user,
                    validated_data={**data, "portfolio_id": target_portfolio_id}
                )
            except InsufficientUnitsError as exc:
                raise CsvImportAborted([exc.as_row_error(line_no)]) from exc
            except TransactionValidationError as exc:
                raise CsvImportAborted(
                    [{"row": line_no, "field": _mf_error_field(str(exc)), "message": str(exc)}]
                ) from exc
    else:
        return CsvImportResult(
            success=False,
            imported_count=0,
            errors=[{"row": 1, "field": "headers", "message": "Unsupported CSV format"}],
        )

    return CsvImportResult(
        success=True,
        imported_count=len(payloads),
        errors=[],
    )


def _parse_optional_positive_decimal(
    value,
    *,
    field: str,
) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        dec = Decimal(str(value))
    except Exception as exc:
        raise TransactionValidationError(f"{field} must be a number") from exc
    if dec <= 0:
        raise TransactionValidationError(f"{field} must be greater than 0")
    return dec


def _validate_sell_cash_fields(
    *,
    txn_type: str,
    calculated_proceeds: Decimal | None,
    actual_cash_received: Decimal | None,
    settlement_note: str | None,
) -> tuple[Decimal | None, str | None]:
    note = (settlement_note or "").strip() or None
    if txn_type != TransactionType.SELL:
        if actual_cash_received is not None:
            raise TransactionValidationError(
                "actual_cash_received is only allowed for SELL transactions"
            )
        if note:
            raise TransactionValidationError(
                "settlement_note is only allowed for SELL transactions"
            )
        return None, None

    if actual_cash_received is None:
        return None, note

    if calculated_proceeds is None or calculated_proceeds <= 0:
        raise TransactionValidationError(
            "SELL proceeds must be greater than zero after fees"
        )
    return actual_cash_received, note


def validate_transaction_payload(
    *,
    txn_type: str,
    asset_symbol: str | None,
    date,
    quantity: Decimal | None,
    price_per_share: Decimal | None,
    fees: Decimal | None,
    currency: str | None,
    split_from: Decimal | None,
    split_to: Decimal | None,
    actual_cash_received=None,
    settlement_note: str | None = None,
    dividend_gross: Decimal | None = None,
    dividend_tax_withheld: Decimal | None = None,
    paired_security_migration: bool = False,
) -> dict[str, Any]:
    symbol = normalize_asset_symbol(asset_symbol or "")
    if not symbol:
        raise TransactionValidationError("asset_symbol is required")
    if date is None:
        raise TransactionValidationError("date is required")

    if txn_type == TransactionType.STOCK_SPLIT:
        if split_from is None or split_to is None:
            raise TransactionValidationError(
                "split_from and split_to are required for STOCK_SPLIT"
            )
        if split_from <= 0 or split_to <= 0:
            raise TransactionValidationError(
                "split_from and split_to must be greater than 0"
            )
        _validate_sell_cash_fields(
            txn_type=txn_type,
            calculated_proceeds=None,
            actual_cash_received=_parse_optional_positive_decimal(
                actual_cash_received, field="actual_cash_received"
            ),
            settlement_note=settlement_note,
        )
        return {
            "asset_symbol": symbol,
            "date": date,
            "type": txn_type,
            "quantity": Decimal("0"),
            "price_per_share": Decimal("0"),
            "fees": Decimal("0"),
            "currency": (currency or "EUR").strip().upper() or "EUR",
            "split_from": split_from,
            "split_to": split_to,
            "actual_cash_received": None,
            "settlement_note": None,
            "dividend_gross": None,
            "dividend_tax_withheld": None,
        }

    if txn_type == TransactionType.DIVIDEND:
        return _validate_dividend_payload(
            symbol=symbol,
            date=date,
            quantity=quantity,
            price_per_share=price_per_share,
            fees=fees,
            currency=currency,
            actual_cash_received=_parse_optional_positive_decimal(
                actual_cash_received, field="actual_cash_received"
            ),
            settlement_note=settlement_note,
            dividend_gross=dividend_gross,
            dividend_tax_withheld=dividend_tax_withheld,
        )

    if txn_type not in TransactionType.values:
        raise TransactionValidationError(f"Unsupported transaction type: {txn_type}")

    if txn_type in PAIRED_SECURITY_MIGRATION_TYPES:
        if not paired_security_migration:
            raise SecurityMigrationPostingError()
        if quantity is None or quantity <= 0:
            raise TransactionValidationError("quantity must be greater than 0")
        if price_per_share is None or price_per_share < 0:
            raise TransactionValidationError(
                "price_per_share must be greater than or equal to 0"
            )
        if fees not in (None, Decimal("0")):
            raise TransactionValidationError(
                "A security delivery or receipt does not post a fee. Use a fee row for cash."
            )
        if actual_cash_received not in (None, ""):
            raise TransactionValidationError(
                "A security delivery or receipt does not post cash."
            )
        return {
            "asset_symbol": symbol,
            "date": date,
            "type": txn_type,
            "quantity": quantity,
            "price_per_share": price_per_share,
            "fees": Decimal("0"),
            "currency": (currency or "EUR").strip().upper() or "EUR",
            "split_from": None,
            "split_to": None,
            "actual_cash_received": None,
            "settlement_note": None,
            "dividend_gross": None,
            "dividend_tax_withheld": None,
        }

    if quantity is None or quantity <= 0:
        raise TransactionValidationError("quantity must be greater than 0")
    if price_per_share is None or price_per_share < 0:
        raise TransactionValidationError(
            "price_per_share must be greater than or equal to 0"
        )
    fee_value = Decimal("0") if fees is None else fees
    if fee_value < 0:
        raise TransactionValidationError("fees must be greater than or equal to 0")

    parsed_actual = _parse_optional_positive_decimal(
        actual_cash_received, field="actual_cash_received"
    )
    calculated_proceeds = None
    if txn_type == TransactionType.SELL:
        calculated_proceeds = stock_sell_cash_proceeds(
            quantity, price_per_share, fee_value
        )
    validated_actual, validated_note = _validate_sell_cash_fields(
        txn_type=txn_type,
        calculated_proceeds=calculated_proceeds,
        actual_cash_received=parsed_actual,
        settlement_note=settlement_note,
    )

    return {
        "asset_symbol": symbol,
        "date": date,
        "type": txn_type,
        "quantity": quantity,
        "price_per_share": price_per_share,
        "fees": fee_value,
        "currency": (currency or "EUR").strip().upper() or "EUR",
        "split_from": None,
        "split_to": None,
        "actual_cash_received": validated_actual,
        "settlement_note": validated_note,
        "dividend_gross": None,
        "dividend_tax_withheld": None,
    }


def _validate_dividend_payload(
    *,
    symbol: str,
    date,
    quantity: Decimal | None,
    price_per_share: Decimal | None,
    fees: Decimal | None,
    currency: str | None,
    actual_cash_received: Decimal | None,
    settlement_note: str | None,
    dividend_gross: Decimal | None,
    dividend_tax_withheld: Decimal | None,
) -> dict[str, Any]:
    if actual_cash_received is not None:
        raise TransactionValidationError(
            "actual_cash_received is only allowed for SELL transactions"
        )
    note = (settlement_note or "").strip() or None
    currency_code = (currency or "EUR").strip().upper() or "EUR"

    if dividend_gross is None:
        if note:
            raise TransactionValidationError(
                "settlement_note is only allowed for SELL transactions"
            )
        if quantity is None or quantity <= 0:
            raise TransactionValidationError("quantity must be greater than 0")
        if price_per_share is None or price_per_share < 0:
            raise TransactionValidationError(
                "price_per_share must be greater than or equal to 0"
            )
        fee_value = Decimal("0") if fees is None else fees
        if fee_value < 0:
            raise TransactionValidationError("fees must be greater than or equal to 0")
        return {
            "asset_symbol": symbol,
            "date": date,
            "type": TransactionType.DIVIDEND,
            "quantity": quantity,
            "price_per_share": price_per_share,
            "fees": fee_value,
            "currency": currency_code,
            "split_from": None,
            "split_to": None,
            "actual_cash_received": None,
            "settlement_note": None,
            "dividend_gross": None,
            "dividend_tax_withheld": None,
        }

    if dividend_gross <= 0:
        raise TransactionValidationError("Gross dividend must be greater than 0")
    tax = Decimal("0") if dividend_tax_withheld is None else dividend_tax_withheld
    if tax < 0:
        raise TransactionValidationError("Tax withheld must be greater than or equal to 0")
    if tax > dividend_gross:
        raise TransactionValidationError("Tax withheld cannot exceed gross dividend")

    return {
        "asset_symbol": symbol,
        "date": date,
        "type": TransactionType.DIVIDEND,
        "quantity": Decimal("0"),
        "price_per_share": Decimal("0"),
        "fees": Decimal("0"),
        "currency": currency_code,
        "split_from": None,
        "split_to": None,
        "actual_cash_received": None,
        "settlement_note": note,
        "dividend_gross": dividend_gross,
        "dividend_tax_withheld": tax,
    }
