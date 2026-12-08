"""Native broker stock, bond, corporate action, and nontrade cash preview and apply.

Preview stores a review proposal only. It does not create trades, settlements,
listing mappings, or cash rows. Apply posts executed buys and sells once
through the shared transaction and settlement boundary, and posts supported
nontrade cash once through the cash ledger. A split, a zero-cost receipt, and
a security migration post no cash. A reported notional is not a cash movement.

Trade cash is quantity × price, plus the fee, plus signed tax, counted once.
The amount column must match the notional, the fee-included figure, or the net
cash figure (or the negation of one of those). It is not a second cash movement.
A name, provider reference, or price does not identify the listing.

For a nontrade row, the amount column is the posted cash. Fee and tax on an
income row are stored as source detail and are not subtracted again. A tax
refund is not a deposit. An explicit transfer row stays reviewable until its
counterpart is linked, and that link does not create cash.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from django.db import IntegrityError, transaction as db_transaction
from django.utils import timezone

from cash.constants import SUPPORTED_CASH_CURRENCIES
from cash.models import CashEntryType, CashLedgerEntry
from cash.services import InsufficientCashError, ledger_entry_to_point
from finance.cash import CashLedgerPoint, cash_balance_timeseries
from finance.oversell import detect_oversell
from finance.security_migration import carried_delivery_cost
from finance.types import Transaction as FinanceTransaction
from finance.types import TransactionType as FinanceTransactionType
from market_data.models import Asset, AssetType
from portfolios.constants import VIRTUAL_ALL_PORTFOLIOS_NAME
from portfolios.models import Portfolio
from portfolios.services import PortfolioNotFoundError
from transactions.cash_settlement import save_transaction_with_stock_settlement
from transactions.finance_adapter import transactions_to_finance_dtos
from transactions.models import (
    BrokerImportComponent,
    BrokerSecurityMigration,
    BrokerTradeImportProposal,
    BrokerTransferLink,
    SecurityListingMapping,
    Transaction,
    TransactionType,
)
from transactions.services import TransactionValidationError, validate_transaction_payload

ROLE_SECURITY = "SECURITY_MOVEMENT"
ROLE_CASH = "CASH_SETTLEMENT"
ROLE_EXCLUDED = "EXCLUDED_CANCELLATION"
ROLE_DEPOSIT = "CASH_DEPOSIT"
ROLE_WITHDRAWAL = "CASH_WITHDRAWAL"
ROLE_DIVIDEND = "DIVIDEND"
ROLE_INTEREST = "INTEREST"
ROLE_FEE = "FEE"
ROLE_FEE_REFUND = "FEE_REFUND"
ROLE_TAX = "TAX"
ROLE_TAX_REFUND = "TAX_REFUND"
ROLE_TRANSFER_IN = "TRANSFER_IN"
ROLE_TRANSFER_OUT = "TRANSFER_OUT"

OUTCOME_NEW = "new"
OUTCOME_UNCHANGED = "unchanged"
OUTCOME_AMBIGUOUS = "ambiguous"
OUTCOME_REJECTED = "rejected"
OUTCOME_EXCLUDED = "excluded"
OUTCOME_UNMATCHED = "unmatched"

_TRANSFER_ROLES = frozenset({ROLE_TRANSFER_IN, ROLE_TRANSFER_OUT})
_EXTERNAL_CASH_ACTIONS = frozenset({"deposit", "withdrawal"})

_MAX_CHARS = 1_000_000
_CASH_Q = Decimal("0.0001")
_PRICE_Q = Decimal("0.000001")
_QTY_Q = Decimal("0.00000001")
_ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REQUIRED_HEADERS = frozenset(
    {
        "date",
        "status",
        "reference",
        "description",
        "instrument type",
        "action",
        "isin",
        "quantity",
        "price",
        "amount",
        "fee",
        "tax",
        "currency",
    }
)
_EQUITY_INSTRUMENTS = {
    "stock": AssetType.STOCK,
    "equity": AssetType.STOCK,
    "share": AssetType.STOCK,
    "shares": AssetType.STOCK,
    "etf": AssetType.ETF,
}
_EXECUTED = frozenset({"executed"})
_CANCELLED = frozenset({"cancelled", "canceled"})
_TRADE_ACTIONS = {"buy": TransactionType.BUY, "sell": TransactionType.SELL}
# role, ledger entry type, required amount sign. Amount is the only posted cash.
_CASH_ACTIONS = {
    "deposit": (ROLE_DEPOSIT, CashEntryType.CASH_DEPOSIT, "positive"),
    "withdrawal": (ROLE_WITHDRAWAL, CashEntryType.CASH_WITHDRAWAL, "negative"),
    "dividend": (ROLE_DIVIDEND, CashEntryType.DIVIDEND_CASH, "positive"),
    "distribution": (ROLE_DIVIDEND, CashEntryType.DIVIDEND_CASH, "positive"),
    "interest": (ROLE_INTEREST, CashEntryType.INTEREST, "positive"),
    "fee": (ROLE_FEE, CashEntryType.FEE, "negative"),
    "fee_refund": (ROLE_FEE_REFUND, CashEntryType.FEE_REFUND, "positive"),
    "tax": (ROLE_TAX, CashEntryType.TAX, "negative"),
    "tax_refund": (ROLE_TAX_REFUND, CashEntryType.TAX_RELEASED, "positive"),
    "tax_release": (ROLE_TAX_REFUND, CashEntryType.TAX_RELEASED, "positive"),
    "transfer_in": (ROLE_TRANSFER_IN, CashEntryType.TRANSFER_IN, "positive"),
    "transfer_out": (ROLE_TRANSFER_OUT, CashEntryType.TRANSFER_OUT, "negative"),
    "transfer": (None, None, "signed"),
}
_CASH_INSTRUMENTS = frozenset({"", "cash", "account", "currency", "money", "balance", "none"})
_INCOME_ACTIONS = frozenset({"dividend", "distribution", "interest"})


class BrokerImportError(Exception):
    def __init__(self, message: str, *, code: str, status: int, **payload: Any):
        super().__init__(message)
        self.code = code
        self.status = status
        self.payload = payload


@dataclass
class ParsedFile:
    text: str
    file_sha256: str
    rows: list[dict[str, Any]]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def _money(value: Decimal) -> str:
    return format(value, "f")


def _fits(value: Decimal, quantum: Decimal) -> bool:
    return value == value.quantize(quantum)


def _header_key(value: str) -> str:
    text = (value or "").replace("\ufeff", "").strip().lower().replace("_", " ").replace("-", " ")
    return " ".join(text.split())


def _parse_german_decimal(raw: str) -> Decimal:
    text = (raw or "").strip().replace("\u00a0", "").replace(" ", "")
    if not text:
        raise ValueError("empty number")
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1]
    if text.endswith("-"):
        negative = True
        text = text[:-1]
    if text.startswith("+"):
        text = text[1:]
    elif text.startswith("-"):
        negative = True
        text = text[1:]
    if not text or any(ch not in "0123456789.," for ch in text):
        raise ValueError("invalid number")
    if "," in text and "." in text:
        if text.rfind(",") < text.rfind("."):
            raise ValueError("ambiguous number format")
        text = text.replace(".", "").replace(",", ".")
    elif "," in text:
        if text.count(",") != 1:
            raise ValueError("invalid number")
        text = text.replace(",", ".")
    elif "." in text:
        parts = text.split(".")
        if any(len(part) != 3 for part in parts[1:]):
            raise ValueError("number is not German thousands grouping")
        text = "".join(parts)
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("invalid number") from exc
    if negative:
        number = -number
    return number


def _optional_decimal(raw: str) -> Decimal:
    if raw is None or str(raw).strip() == "":
        return Decimal("0")
    return _parse_german_decimal(raw)


def _parse_iso_date(raw: str) -> date:
    text = (raw or "").strip()
    if not _DATE_RE.match(text):
        raise ValueError("Date must be YYYY-MM-DD")
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("Date must be YYYY-MM-DD") from exc


def parse_broker_stock_csv(text: str) -> ParsedFile:
    if text is None:
        raise BrokerImportError("A CSV file is required.", code="file", status=400)
    if text.startswith("\ufeff"):
        text = text[1:]
    if len(text) > _MAX_CHARS:
        raise BrokerImportError("The file is too large.", code="file", status=400)
    if not text.strip():
        raise BrokerImportError("Empty CSV.", code="file", status=400)

    reader = csv.reader(io.StringIO(text), delimiter=";")
    try:
        header_row = next(reader)
    except StopIteration as exc:
        raise BrokerImportError("Empty CSV.", code="file", status=400) from exc

    headers = [_header_key(cell) for cell in header_row]
    if any(not header for header in headers) or len(headers) != len(set(headers)):
        raise BrokerImportError(
            "The header row has a blank or duplicate column.",
            code="headers",
            status=400,
        )
    unknown = sorted(set(headers) - _REQUIRED_HEADERS)
    missing = sorted(_REQUIRED_HEADERS - set(headers))
    if unknown or missing:
        detail = []
        if missing:
            detail.append("missing " + ", ".join(missing))
        if unknown:
            detail.append("unsupported " + ", ".join(unknown))
        raise BrokerImportError(
            "Native broker stock columns are not accepted: " + "; ".join(detail) + ".",
            code="headers",
            status=400,
        )

    index = {header: position for position, header in enumerate(headers)}
    rows: list[dict[str, Any]] = []
    for line_no, values in enumerate(reader, start=2):
        if len(values) < len(headers):
            values = [*values, *([""] * (len(headers) - len(values)))]
        raw = {header: values[index[header]] for header in headers}
        source_line = ";".join(values[: len(headers)])
        if not any(str(cell).strip() for cell in values[: len(headers)]):
            rows.append(
                {
                    "source_row": line_no,
                    "source_line": source_line,
                    "kind": "blank",
                }
            )
            continue
        rows.append(
            {
                "source_row": line_no,
                "source_line": source_line,
                "kind": "data",
                "raw": raw,
            }
        )
    if not rows:
        raise BrokerImportError("The file has no data rows.", code="file", status=400)
    return ParsedFile(text=text, file_sha256=_sha(text), rows=rows)


def _owned_portfolio(user, portfolio_id: int | None) -> Portfolio:
    if portfolio_id is None:
        raise BrokerImportError(
            "portfolio_id is required. All Portfolios cannot receive this import.",
            code="portfolio",
            status=400,
        )
    portfolio = (
        Portfolio.objects.filter(pk=portfolio_id, user=user, is_active=True)
        .exclude(name=VIRTUAL_ALL_PORTFOLIOS_NAME)
        .first()
    )
    if portfolio is None:
        raise PortfolioNotFoundError("Portfolio not found")
    return portfolio


def _parse_selections(raw: Any) -> list[dict[str, str]]:
    if raw in (None, ""):
        return []
    if isinstance(raw, list):
        data = raw
    else:
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError) as exc:
            raise BrokerImportError(
                "listing_selections must be a JSON list.",
                code="listing_selections",
                status=400,
            ) from exc
    if not isinstance(data, list):
        raise BrokerImportError(
            "listing_selections must be a JSON list.",
            code="listing_selections",
            status=400,
        )
    selections = []
    seen: set[str] = set()
    for item in data:
        if not isinstance(item, dict):
            raise BrokerImportError(
                "Each listing selection needs an ISIN and asset_symbol.",
                code="listing_selections",
                status=400,
            )
        isin = str(item.get("isin") or "").strip().upper()
        symbol = str(item.get("asset_symbol") or "").strip().upper()
        if not _ISIN_RE.match(isin) or not symbol:
            raise BrokerImportError(
                "Each listing selection needs a 12-character ISIN and asset_symbol.",
                code="listing_selections",
                status=400,
            )
        if isin in seen:
            raise BrokerImportError(
                f"More than one listing was selected for {isin}.",
                code="listing_selections",
                status=400,
            )
        seen.add(isin)
        selections.append({"isin": isin, "asset_symbol": symbol})
    return selections


def _history_payload(portfolio: Portfolio, user) -> list[Any]:
    transactions = []
    for txn in Transaction.objects.filter(portfolio=portfolio).order_by("id"):
        transactions.append(
            [
                txn.id,
                txn.updated_at.isoformat(),
                txn.type,
                txn.asset_symbol,
                txn.date.isoformat(),
                _money(txn.quantity),
                _money(txn.price_per_share or Decimal("0")),
                _money(txn.fees),
                "" if txn.actual_cash_received is None else _money(txn.actual_cash_received),
                "" if txn.trade_tax is None else _money(txn.trade_tax),
            ]
        )
    ledger = []
    for entry in CashLedgerEntry.objects.filter(portfolio=portfolio).order_by("id"):
        ledger.append(
            [
                entry.id,
                entry.updated_at.isoformat(),
                entry.entry_type,
                _money(entry.amount),
                entry.date.isoformat(),
                entry.currency,
                entry.linked_transaction_id or "",
            ]
        )
    mappings = []
    for mapping in (
        SecurityListingMapping.objects.filter(user=user)
        .select_related("asset")
        .order_by("id")
    ):
        mappings.append(
            [
                mapping.id,
                mapping.isin,
                mapping.asset.symbol,
                mapping.asset.asset_type,
                mapping.asset.currency,
                mapping.asset.is_active,
                mapping.asset.primary_asset_class or "",
            ]
        )
    components = []
    for component in BrokerImportComponent.objects.filter(portfolio=portfolio).order_by("id"):
        components.append(
            [
                component.id,
                component.provider_reference,
                component.component_role,
                component.content_digest,
                component.transaction_id or "",
                component.ledger_entry_id or "",
            ]
        )
    migrations = []
    for migration in BrokerSecurityMigration.objects.filter(portfolio=portfolio).order_by("id"):
        migrations.append(
            [
                migration.id,
                migration.delivery_component_id,
                migration.receipt_component_id,
                _money(migration.quantity),
                _money(migration.carried_cost),
            ]
        )
    from transactions.models import BrokerBondRedemption

    redemptions = []
    for redemption in BrokerBondRedemption.objects.filter(portfolio=portfolio).order_by("id"):
        redemptions.append(
            [
                redemption.id,
                redemption.retirement_component_id,
                redemption.principal_component_id,
                _money(redemption.quantity),
                _money(redemption.principal_amount),
            ]
        )
    return [
        bool(portfolio.cash_aware_enabled),
        transactions,
        ledger,
        mappings,
        components,
        migrations,
        redemptions,
    ]


def _history_digest(portfolio: Portfolio, user) -> str:
    return _sha(_canonical(_history_payload(portfolio, user)))


def _base_row(
    *,
    source_row: int,
    reference: str,
    status: str,
    action: str,
    isin: str,
    description: str,
    instrument_type: str,
    outcome: str,
    reason: str,
    blocks_apply: bool,
    mapping: dict[str, Any],
    expected_units: str | None = None,
    expected_cash: str | None = None,
    currency: str = "",
    fee: str | None = None,
    tax: str | None = None,
    amount_interpretation: str = "",
) -> dict[str, Any]:
    return {
        "source_row": source_row,
        "provider_reference": reference,
        "status": status,
        "action": action,
        "isin": isin,
        "description": description,
        "instrument_type": instrument_type,
        "mapping": mapping,
        "outcome": outcome,
        "reason": reason,
        "blocks_apply": blocks_apply,
        "expected_units": expected_units,
        "expected_cash": expected_cash,
        "currency": currency,
        "fee": fee,
        "tax": tax,
        "amount_interpretation": amount_interpretation,
    }


def _mapping_body(state: str, asset: Asset | None = None, candidates: list[str] | None = None, reason: str = ""):
    return {
        "state": state,
        "asset_symbol": asset.symbol if asset else None,
        "asset_type": asset.asset_type if asset else None,
        "currency": asset.currency if asset else None,
        "candidates": candidates or [],
        "reason": reason,
    }


def _reject_raw(source_row: int, raw: dict[str, str], reason: str, **extra) -> dict[str, Any]:
    return _base_row(
        source_row=source_row,
        reference=str(raw.get("reference") or "").strip(),
        status=_header_key(raw.get("status") or ""),
        action=_header_key(raw.get("action") or ""),
        isin=str(raw.get("isin") or "").strip().upper(),
        description=str(raw.get("description") or "").strip(),
        instrument_type=_header_key(raw.get("instrument type") or ""),
        outcome=OUTCOME_REJECTED,
        reason=reason,
        blocks_apply=True,
        mapping=_mapping_body("not_required"),
        **extra,
    )


def _classify_economics(raw: dict[str, str]) -> dict[str, Any]:
    action_key = _header_key(raw.get("action") or "").replace(" ", "_")
    action = _TRADE_ACTIONS.get(action_key)
    if action is None:
        raise ValueError("unsupported action")
    quantity = _parse_german_decimal(raw.get("quantity") or "")
    price = _parse_german_decimal(raw.get("price") or "")
    amount = _parse_german_decimal(raw.get("amount") or "")
    fee = _optional_decimal(raw.get("fee") or "")
    tax = _optional_decimal(raw.get("tax") or "")
    if quantity <= 0:
        raise ValueError("quantity must be greater than 0")
    if price <= 0:
        raise ValueError("price must be greater than 0")
    if fee < 0:
        raise ValueError("a negative fee is outside this stock-trade import")
    if not _fits(quantity, _QTY_Q):
        raise ValueError("quantity does not fit the transaction precision")
    if not _fits(price, _PRICE_Q):
        raise ValueError("price does not fit the transaction precision")
    if not _fits(fee, _CASH_Q) or not _fits(tax, _CASH_Q) or not _fits(amount, _CASH_Q):
        raise ValueError("fee, tax, or amount does not fit the cash precision")
    notional = quantity * price
    buy_leg = notional + fee
    sell_leg = notional - fee
    posted = -(notional + fee + tax) if action == TransactionType.BUY else notional - fee - tax
    for value in (notional, buy_leg, sell_leg, posted):
        if not _fits(value, _CASH_Q):
            raise ValueError("trade cash does not fit the ledger precision")
    if action == TransactionType.BUY:
        candidates = [notional, buy_leg, notional + fee + tax]
    else:
        candidates = [notional, sell_leg, notional - fee - tax]
    accepted = {value for candidate in candidates for value in (candidate, -candidate)}
    if amount not in accepted:
        raise ValueError(
            "amount does not match quantity, price, fee, and tax without a second cash movement"
        )
    net = candidates[-1]
    fee_part = candidates[1]
    if amount in {net, -net}:
        interpretation = "net"
    elif amount in {fee_part, -fee_part}:
        interpretation = "fee_included"
    else:
        interpretation = "notional"
    if action == TransactionType.BUY and posted >= 0:
        raise ValueError("buy cash impact must reduce broker cash")
    if action == TransactionType.SELL and posted <= 0:
        raise ValueError("sell cash impact must increase broker cash")
    if action == TransactionType.SELL and sell_leg <= 0:
        raise ValueError("SELL proceeds must be greater than zero after fees")
    return {
        "action": action,
        "quantity": quantity,
        "price": price,
        "amount": amount,
        "fee": fee,
        "tax": tax,
        "notional": notional,
        "posted": posted,
        "interpretation": interpretation,
    }


def _resolve_listing(
    *,
    user_mappings: list[SecurityListingMapping],
    selections: dict[str, str],
    isin: str,
    currency: str,
    asset_type: str,
) -> tuple[str, Asset | None, list[str], str]:
    selected = selections.get(isin)
    if selected:
        assets = list(
            Asset.objects.filter(
                symbol=selected,
                is_active=True,
                currency=currency,
                asset_type=asset_type,
            ).order_by("id")
        )
        if len(assets) == 1:
            return "mapped", assets[0], [], ""
        if not assets:
            return (
                "rejected",
                None,
                [],
                "The selected listing is not an active asset of this instrument type and currency.",
            )
        symbols = sorted({asset.symbol for asset in assets})
        return "ambiguous", None, symbols, "More than one listing matches the selected symbol."

    candidates = [
        mapping.asset
        for mapping in user_mappings
        if mapping.isin == isin
        and mapping.asset.is_active
        and mapping.asset.currency == currency
        and mapping.asset.asset_type == asset_type
    ]
    symbols = sorted({asset.symbol for asset in candidates})
    if len(candidates) == 1:
        return "mapped", candidates[0], symbols, ""
    if not candidates:
        return (
            "unresolved",
            None,
            [],
            "ISIN has no verified listing for this currency and instrument type. "
            "Select the listing. A name, reference, or price is not identity.",
        )
    return (
        "ambiguous",
        None,
        symbols,
        "More than one verified listing matches this ISIN. Select one listing.",
    )


def _content_digest(normalized: dict[str, Any]) -> str:
    return _sha(_canonical(normalized))


def broker_import_transfer_entry_ids(entry_ids: list[int]) -> set[int]:
    """Ledger rows posted for imported transfer movements, matched or not."""
    ids = [entry_id for entry_id in entry_ids if entry_id]
    if not ids:
        return set()
    return set(
        BrokerImportComponent.objects.filter(
            ledger_entry_id__in=ids,
            component_role__in=_TRANSFER_ROLES,
        ).values_list("ledger_entry_id", flat=True)
    )


def _cash_instrument_allowed(action_key: str, instrument: str) -> bool:
    if instrument in _CASH_INSTRUMENTS:
        return True
    return action_key in _INCOME_ACTIONS and instrument in _EQUITY_INSTRUMENTS


def _classify_cash_row(
    *,
    item: dict[str, Any],
    raw: dict[str, str],
    action_key: str,
    instrument: str,
    reference: str,
    isin: str,
    description: str,
    currency: str,
    status: str,
    components: dict[tuple[str, str], BrokerImportComponent],
) -> dict[str, Any]:
    source_row = item["source_row"]
    role, entry_type, sign = _CASH_ACTIONS[action_key]
    if not _cash_instrument_allowed(action_key, instrument):
        return _reject_raw(
            source_row,
            raw,
            f"Unsupported instrument type {instrument or 'blank'!r} for {raw.get('action')!r}.",
        )
    if isin and not _ISIN_RE.match(isin):
        return _reject_raw(source_row, raw, "ISIN must be 12 characters when it is present.")
    if status in _CANCELLED:
        if not reference:
            return _reject_raw(source_row, raw, "A cancelled cash event needs a provider reference.")
        excluded_role = f"EXCLUDED_{role or 'TRANSFER'}"
        normalized = {
            "role": excluded_role,
            "status": "cancelled",
            "action": action_key,
            "reference": reference,
        }
        digest = _content_digest(normalized)
        existing = components.get((reference, excluded_role))
        if existing is not None and existing.content_digest != digest:
            return _base_row(
                source_row=source_row,
                reference=reference,
                status="cancelled",
                action=action_key,
                isin=isin,
                description=description,
                instrument_type=instrument,
                outcome=OUTCOME_AMBIGUOUS,
                reason="This reference already records a different cancellation.",
                blocks_apply=True,
                mapping=_mapping_body("not_required"),
            )
        return {
            **_base_row(
                source_row=source_row,
                reference=reference,
                status="cancelled",
                action=action_key,
                isin=isin,
                description=description,
                instrument_type=instrument,
                outcome=OUTCOME_EXCLUDED,
                reason="Cancelled cash event is excluded.",
                blocks_apply=False,
                mapping=_mapping_body("not_required"),
            ),
            "source_line": item["source_line"],
            "normalized": normalized,
            "content_digest": digest,
            "component_role": excluded_role,
            "post": False,
        }
    if status not in _EXECUTED:
        return _reject_raw(
            source_row,
            raw,
            "Status is not executed or cancelled, so the row cannot be posted or excluded.",
        )
    if not reference:
        return _reject_raw(source_row, raw, "Provider reference is required.")
    if currency not in SUPPORTED_CASH_CURRENCIES:
        return _reject_raw(source_row, raw, f"Unsupported currency {currency or 'blank'!r}.")
    try:
        event_date = _parse_iso_date(raw.get("date") or "")
        amount = _parse_german_decimal(raw.get("amount") or "")
        fee = _optional_decimal(raw.get("fee") or "")
        tax = _optional_decimal(raw.get("tax") or "")
        quantity = _optional_decimal(raw.get("quantity") or "")
        price = _optional_decimal(raw.get("price") or "")
    except ValueError as exc:
        return _reject_raw(source_row, raw, str(exc))
    if quantity != 0 or price != 0:
        return _reject_raw(
            source_row,
            raw,
            "A nontrade cash row cannot carry quantity or price. Those belong on a BUY or SELL.",
        )
    if not _fits(amount, _CASH_Q) or not _fits(fee, _CASH_Q) or not _fits(tax, _CASH_Q):
        return _reject_raw(source_row, raw, "amount, fee, or tax does not fit the cash precision")
    if amount == 0:
        return _reject_raw(source_row, raw, "amount must be the non-zero posted cash")
    if sign == "signed":
        role = ROLE_TRANSFER_IN if amount > 0 else ROLE_TRANSFER_OUT
        entry_type = CashEntryType.TRANSFER_IN if amount > 0 else CashEntryType.TRANSFER_OUT
    elif sign == "positive" and amount <= 0:
        return _reject_raw(source_row, raw, "This cash event must increase broker cash.")
    elif sign == "negative" and amount >= 0:
        return _reject_raw(source_row, raw, "This cash event must decrease broker cash.")
    if role == ROLE_FEE and fee not in {Decimal("0"), abs(amount)}:
        return _reject_raw(
            source_row,
            raw,
            "The fee column does not match the posted cash, so the fee would be counted twice.",
        )
    if role == ROLE_TAX and tax not in {Decimal("0"), abs(amount)}:
        return _reject_raw(
            source_row,
            raw,
            "The tax column does not match the posted cash, so the tax would be counted twice.",
        )
    if role == ROLE_FEE and tax != 0:
        return _reject_raw(source_row, raw, "Tax on a fee row is a separate event.")
    if role == ROLE_TAX and fee != 0:
        return _reject_raw(source_row, raw, "A fee on a tax row is a separate event.")
    if role == ROLE_FEE_REFUND and tax != 0:
        return _reject_raw(source_row, raw, "Tax on a fee refund is a separate event.")
    if role == ROLE_FEE_REFUND and fee not in {Decimal("0"), amount, -amount}:
        return _reject_raw(
            source_row,
            raw,
            "The fee column does not match the refund, so it would be counted twice.",
        )
    if role == ROLE_TAX_REFUND and fee != 0:
        return _reject_raw(source_row, raw, "A fee on a tax refund is a separate event.")
    if role == ROLE_TAX_REFUND and tax not in {Decimal("0"), amount, -amount}:
        return _reject_raw(
            source_row,
            raw,
            "The tax column does not match the refund, so it would be counted twice.",
        )
    normalized = {
        "role": role,
        "status": "executed",
        "action": action_key,
        "isin": isin,
        "date": event_date.isoformat(),
        "amount": _money(amount),
        "fee": _money(fee),
        "tax": _money(tax),
        "currency": currency,
        "posted": _money(amount),
        "reference": reference,
    }
    digest = _content_digest(normalized)
    existing = components.get((reference, role))
    transfer = role in _TRANSFER_ROLES
    common = dict(
        source_row=source_row,
        reference=reference,
        status="executed",
        action=action_key,
        isin=isin,
        description=description,
        instrument_type=instrument,
        expected_units=None,
        expected_cash=_money(amount),
        currency=currency,
        fee=_money(fee),
        tax=_money(tax),
        amount_interpretation="net",
    )
    if existing is not None and existing.content_digest != digest:
        return _base_row(
            **common,
            outcome=OUTCOME_AMBIGUOUS,
            reason="This reference already identifies a different cash event on this account.",
            blocks_apply=True,
            mapping=_mapping_body("not_required"),
        )
    if existing is not None:
        outcome = OUTCOME_UNCHANGED
        reason = "Already imported for this account and reference."
    elif transfer:
        outcome = OUTCOME_UNMATCHED
        reason = (
            "Unmatched transfer is kept for review. It is not an external deposit or withdrawal. "
            "Linking a counterpart does not create more cash."
        )
    else:
        outcome = OUTCOME_NEW
        reason = ""
    return {
        **_base_row(
            **common,
            outcome=outcome,
            reason=reason,
            blocks_apply=False,
            mapping=_mapping_body("not_required"),
        ),
        "source_line": item["source_line"],
        "normalized": normalized,
        "content_digest": digest,
        "component_role": role,
        "post": existing is None,
        "cash_event": True,
        "entry_type": entry_type,
        "trade_date": event_date.isoformat(),
        "posted_cash": _money(amount),
        "currency": currency,
    }


def _classify(
    user,
    portfolio: Portfolio,
    parsed: ParsedFile,
    selections: list[dict[str, str]],
    migration_decisions: list[dict[str, int]] | None = None,
    redemption_decisions: list[dict[str, int]] | None = None,
) -> list[dict[str, Any]]:
    from transactions.broker_bonds import (
        BOND_INSTRUMENTS,
        apply_bond_file_rules,
        classify_bond_row,
    )
    from transactions.broker_corporate_actions import (
        CORPORATE_ACTIONS,
        apply_corporate_file_rules,
        classify_corporate_row,
    )

    migration_decisions = migration_decisions or []
    redemption_decisions = redemption_decisions or []
    collision_cache: dict[str, bool] = {}
    selection_by_isin = {item["isin"]: item["asset_symbol"] for item in selections}
    mappings = list(
        SecurityListingMapping.objects.filter(user=user).select_related("asset").order_by("id")
    )
    components = {
        (row.provider_reference, row.component_role): row
        for row in BrokerImportComponent.objects.filter(portfolio=portfolio)
    }
    classified: list[dict[str, Any]] = []
    for item in parsed.rows:
        if item["kind"] == "blank":
            classified.append(
                _base_row(
                    source_row=item["source_row"],
                    reference="",
                    status="",
                    action="",
                    isin="",
                    description="",
                    instrument_type="",
                    outcome=OUTCOME_EXCLUDED,
                    reason="Blank row.",
                    blocks_apply=False,
                    mapping=_mapping_body("not_required"),
                )
            )
            continue
        raw = item["raw"]
        source_row = item["source_row"]
        status = _header_key(raw.get("status") or "")
        action_key = _header_key(raw.get("action") or "").replace(" ", "_")
        instrument = _header_key(raw.get("instrument type") or "")
        reference = str(raw.get("reference") or "").strip()
        isin = str(raw.get("isin") or "").strip().upper()
        description = str(raw.get("description") or "").strip()
        currency = str(raw.get("currency") or "").strip().upper()
        trade_action = _TRADE_ACTIONS.get(action_key)

        if instrument in BOND_INSTRUMENTS:
            classified.append(
                classify_bond_row(
                    item=item,
                    raw=raw,
                    action_key=action_key,
                    instrument=instrument,
                    reference=reference,
                    isin=isin,
                    description=description,
                    currency=currency,
                    status=status,
                    selection_by_isin=selection_by_isin,
                    mappings=mappings,
                    components=components,
                    user=user,
                    collision_cache=collision_cache,
                )
            )
            continue

        if status in _CANCELLED and trade_action is not None:
            if instrument and instrument not in _EQUITY_INSTRUMENTS:
                classified.append(
                    _reject_raw(
                        source_row,
                        raw,
                        f"Unsupported instrument type {instrument!r} is outside stock BUY/SELL import.",
                    )
                )
                continue
            if not reference or not _ISIN_RE.match(isin):
                classified.append(
                    _reject_raw(
                        source_row,
                        raw,
                        "A cancelled stock trade needs a reference and a 12-character ISIN.",
                    )
                )
                continue
            normalized = {
                "role": ROLE_EXCLUDED,
                "status": "cancelled",
                "action": trade_action,
                "isin": isin,
                "reference": reference,
            }
            digest = _content_digest(normalized)
            existing = components.get((reference, ROLE_EXCLUDED))
            if existing is not None and existing.content_digest != digest:
                classified.append(
                    _base_row(
                        source_row=source_row,
                        reference=reference,
                        status="cancelled",
                        action=trade_action,
                        isin=isin,
                        description=description,
                        instrument_type=instrument,
                        outcome=OUTCOME_AMBIGUOUS,
                        reason="This reference already records a different cancellation.",
                        blocks_apply=True,
                        mapping=_mapping_body("not_required"),
                    )
                )
                continue
            classified.append(
                {
                    **_base_row(
                        source_row=source_row,
                        reference=reference,
                        status="cancelled",
                        action=trade_action,
                        isin=isin,
                        description=description,
                        instrument_type=instrument,
                        outcome=OUTCOME_EXCLUDED,
                        reason="Cancelled order is excluded.",
                        blocks_apply=False,
                        mapping=_mapping_body("not_required"),
                    ),
                    "source_line": item["source_line"],
                    "normalized": normalized,
                    "content_digest": digest,
                    "component_role": ROLE_EXCLUDED,
                    "post": False,
                }
            )
            continue

        if trade_action is None and action_key in CORPORATE_ACTIONS:
            classified.append(
                classify_corporate_row(
                    item=item,
                    raw=raw,
                    action_key=action_key,
                    instrument=instrument,
                    reference=reference,
                    isin=isin,
                    description=description,
                    currency=currency,
                    status=status,
                    user=user,
                    selection_by_isin=selection_by_isin,
                    mappings=mappings,
                    components=components,
                )
            )
            continue

        if trade_action is None and action_key in _CASH_ACTIONS:
            classified.append(
                _classify_cash_row(
                    item=item,
                    raw=raw,
                    action_key=action_key,
                    instrument=instrument,
                    reference=reference,
                    isin=isin,
                    description=description,
                    currency=currency,
                    status=status,
                    components=components,
                )
            )
            continue

        if trade_action is None:
            if not action_key and not any(
                str(raw.get(key) or "").strip()
                for key in ("amount", "quantity", "price", "isin", "reference")
            ):
                classified.append(
                    _base_row(
                        source_row=source_row,
                        reference=reference,
                        status=status,
                        action="",
                        isin=isin,
                        description=description,
                        instrument_type=instrument,
                        outcome=OUTCOME_EXCLUDED,
                        reason="Nonfinancial row.",
                        blocks_apply=False,
                        mapping=_mapping_body("not_required"),
                    )
                )
                continue
            classified.append(
                _reject_raw(
                    source_row,
                    raw,
                    f"Unsupported action {raw.get('action')!r}. "
                    "Supported rows are stock BUY and SELL, split, receipt, cancellation, "
                    "replacement, migration_delivery, migration_receipt, or deposit, "
                    "withdrawal, dividend, distribution, interest, fee, fee refund, tax, tax refund, and transfer. "
                    "A bond purchase, coupon, retirement, or principal payment must use instrument type bond.",
                )
            )
            continue

        if status not in _EXECUTED:
            classified.append(
                _reject_raw(
                    source_row,
                    raw,
                    "Status is not executed or cancelled, so the row cannot be posted or excluded.",
                )
            )
            continue
        if instrument not in _EQUITY_INSTRUMENTS:
            classified.append(
                _reject_raw(
                    source_row,
                    raw,
                    f"Unsupported instrument type {instrument or 'blank'!r} is outside stock BUY/SELL import.",
                )
            )
            continue
        if not reference:
            classified.append(_reject_raw(source_row, raw, "Provider reference is required."))
            continue
        if not _ISIN_RE.match(isin):
            classified.append(
                _reject_raw(source_row, raw, "ISIN must be 12 characters (two letters, then ten characters).")
            )
            continue
        if currency not in SUPPORTED_CASH_CURRENCIES:
            classified.append(
                _reject_raw(source_row, raw, f"Unsupported currency {currency or 'blank'!r}.")
            )
            continue
        try:
            economics = _classify_economics(raw)
        except ValueError as exc:
            classified.append(_reject_raw(source_row, raw, str(exc)))
            continue

        asset_type = _EQUITY_INSTRUMENTS[instrument]
        state, asset, candidates, map_reason = _resolve_listing(
            user_mappings=mappings,
            selections=selection_by_isin,
            isin=isin,
            currency=currency,
            asset_type=asset_type,
        )
        units = economics["quantity"] if trade_action == TransactionType.BUY else -economics["quantity"]
        common = dict(
            source_row=source_row,
            reference=reference,
            status="executed",
            action=trade_action,
            isin=isin,
            description=description,
            instrument_type=instrument,
            expected_units=_money(units),
            expected_cash=_money(economics["posted"]),
            currency=currency,
            fee=_money(economics["fee"]),
            tax=_money(economics["tax"]),
            amount_interpretation=economics["interpretation"],
        )
        if state != "mapped" or asset is None:
            outcome = OUTCOME_AMBIGUOUS if state == "ambiguous" else OUTCOME_REJECTED
            classified.append(
                _base_row(
                    **common,
                    outcome=outcome,
                    reason=map_reason,
                    blocks_apply=True,
                    mapping=_mapping_body(state, candidates=candidates, reason=map_reason),
                )
            )
            continue

        normalized = {
            "role": ROLE_SECURITY,
            "status": "executed",
            "action": trade_action,
            "isin": isin,
            "asset_symbol": asset.symbol,
            "asset_type": asset.asset_type,
            "date": raw.get("date", "").strip(),
            "quantity": _money(economics["quantity"]),
            "price": _money(economics["price"]),
            "fee": _money(economics["fee"]),
            "tax": _money(economics["tax"]),
            "amount": _money(economics["amount"]),
            "currency": currency,
            "interpretation": economics["interpretation"],
            "posted": _money(economics["posted"]),
            "reference": reference,
        }
        digest = _content_digest(normalized)
        existing = components.get((reference, ROLE_SECURITY))
        if existing is not None and existing.content_digest != digest:
            classified.append(
                _base_row(
                    **common,
                    outcome=OUTCOME_AMBIGUOUS,
                    reason="This reference already identifies a different security movement on this account.",
                    blocks_apply=True,
                    mapping=_mapping_body("mapped", asset),
                )
            )
            continue
        outcome = OUTCOME_UNCHANGED if existing is not None else OUTCOME_NEW
        try:
            trade_date = _parse_iso_date(raw.get("date") or "")
        except ValueError as exc:
            classified.append(_reject_raw(source_row, raw, str(exc)))
            continue
        classified.append(
            {
                **_base_row(
                    **common,
                    outcome=outcome,
                    reason="" if outcome == OUTCOME_NEW else "Already imported for this account and reference.",
                    blocks_apply=False,
                    mapping=_mapping_body("mapped", asset),
                ),
                "source_line": item["source_line"],
                "normalized": normalized,
                "content_digest": digest,
                "component_role": ROLE_SECURITY,
                "post": outcome == OUTCOME_NEW,
                "asset_id": asset.id,
                "asset_symbol": asset.symbol,
                "trade_date": trade_date.isoformat(),
                "quantity": _money(economics["quantity"]),
                "price": _money(economics["price"]),
                "fee": _money(economics["fee"]),
                "tax": _money(economics["tax"]),
                "posted_cash": _money(economics["posted"]),
            }
        )

    reviewable_outcomes = {
        OUTCOME_NEW,
        OUTCOME_UNCHANGED,
        OUTCOME_EXCLUDED,
        OUTCOME_UNMATCHED,
    }
    by_role: dict[tuple[str, str], list[int]] = defaultdict(list)
    by_action: dict[tuple[str, str], list[int]] = defaultdict(list)
    for position, row in enumerate(classified):
        reference = row.get("provider_reference") or ""
        if not reference or row.get("outcome") not in reviewable_outcomes:
            continue
        role = row.get("component_role") or ""
        action = str(row.get("action") or "")
        if role:
            by_role[(reference, role)].append(position)
        if action:
            by_action[(reference, action)].append(position)

    def _mark_duplicate(positions: list[int], reason: str) -> None:
        for pos in positions:
            classified[pos]["outcome"] = OUTCOME_AMBIGUOUS
            classified[pos]["blocks_apply"] = True
            classified[pos]["post"] = False
            classified[pos]["reason"] = reason

    for positions in by_role.values():
        if len(positions) >= 2:
            _mark_duplicate(
                positions,
                "The same provider reference and component role appear more than once in this file.",
            )
    for (_reference, action), positions in by_action.items():
        if len(positions) < 2:
            continue
        statuses = {classified[pos].get("status") for pos in positions}
        if statuses == {"cancelled"}:
            _mark_duplicate(positions, "The same reference is cancelled more than once in this file.")
        elif "cancelled" in statuses and "executed" in statuses:
            _mark_duplicate(
                positions,
                "The same reference is both cancelled and executed in this file.",
            )
        elif statuses == {"executed"} and len(positions) >= 2 and action != "transfer":
            _mark_duplicate(
                positions,
                "The same provider reference appears on more than one executed row of this action.",
            )
    apply_corporate_file_rules(classified, components, migration_decisions)
    apply_bond_file_rules(classified, redemption_decisions)
    return classified


def _public_row(row: dict[str, Any]) -> dict[str, Any]:
    public = {key: row[key] for key in (
        "source_row",
        "provider_reference",
        "status",
        "action",
        "isin",
        "description",
        "instrument_type",
        "mapping",
        "outcome",
        "reason",
        "blocks_apply",
        "expected_units",
        "expected_cash",
        "currency",
        "fee",
        "tax",
        "amount_interpretation",
    )}
    public["source_action"] = row.get("source_action") or ""
    public["needs_migration_choice"] = bool(row.get("needs_migration_choice"))
    public["migration_counterpart"] = row.get("migration_counterpart")
    public["needs_redemption_choice"] = bool(row.get("needs_redemption_choice"))
    public["redemption_counterpart"] = row.get("redemption_counterpart")
    public["coupon_gross"] = row.get("coupon_gross")
    return public


def _plan_digest(rows: list[dict[str, Any]]) -> str:
    public = [_public_row(row) for row in rows]
    return _sha(_canonical(public))


def _reviewable(row: dict[str, Any]) -> bool:
    if row["outcome"] in {OUTCOME_NEW, OUTCOME_UNCHANGED, OUTCOME_UNMATCHED}:
        return True
    return row["outcome"] == OUTCOME_EXCLUDED and bool(row.get("provider_reference"))


def _file_errors(portfolio: Portfolio, rows: list[dict[str, Any]]) -> list[str]:
    errors = []
    if not portfolio.cash_aware_enabled:
        errors.append(
            "This portfolio is not cash-aware. Native broker rows are not posted and cash-aware mode is not changed."
        )
    if not any(_reviewable(row) for row in rows):
        errors.append("The file has no broker row that can be reviewed.")
    return errors


def _can_apply(portfolio: Portfolio, rows: list[dict[str, Any]], file_errors: list[str]) -> bool:
    if not portfolio.cash_aware_enabled:
        return False
    if any(row["blocks_apply"] for row in rows):
        return False
    if any(error.startswith("The file has no broker") for error in file_errors):
        return False
    return any(_reviewable(row) for row in rows)


def preview_broker_stock_import(
    user,
    *,
    csv_text: str,
    portfolio_id: int | None,
    listing_selections: Any = None,
    migration_decisions: Any = None,
    redemption_decisions: Any = None,
) -> dict[str, Any]:
    from transactions.broker_bonds import parse_redemption_decisions
    from transactions.broker_corporate_actions import parse_migration_decisions

    parsed = parse_broker_stock_csv(csv_text)
    portfolio = _owned_portfolio(user, portfolio_id)
    selections = _parse_selections(listing_selections)
    decisions = parse_migration_decisions(migration_decisions)
    redemptions = parse_redemption_decisions(redemption_decisions)
    rows = _classify(user, portfolio, parsed, selections, decisions, redemptions)
    file_errors = _file_errors(portfolio, rows)
    can_apply = _can_apply(portfolio, rows, file_errors)
    public_rows = [_public_row(row) for row in rows]
    proposal = BrokerTradeImportProposal.objects.create(
        user=user,
        portfolio=portfolio,
        file_sha256=parsed.file_sha256,
        history_digest=_history_digest(portfolio, user),
        plan_digest=_plan_digest(rows),
        source_text=parsed.text,
        selections_json=selections,
        migration_json=decisions,
        redemption_json=redemptions,
        plan_json=public_rows,
        status=BrokerTradeImportProposal.Status.OPEN,
    )
    return {
        "proposal_id": proposal.id,
        "revision": proposal.revision,
        "portfolio_id": portfolio.id,
        "posted": False,
        "can_apply": can_apply,
        "file_errors": file_errors,
        "rows": public_rows,
    }


def _proposed_points(row: dict[str, Any]) -> list[CashLedgerPoint]:
    if row.get("cash_free"):
        return []
    day = date.fromisoformat(row["trade_date"])
    currency = row["currency"]
    if row.get("cash_event"):
        return [CashLedgerPoint(day, currency, Decimal(row["posted_cash"]))]
    notional = Decimal(row["quantity"]) * Decimal(row["price"])
    fee = Decimal(row["fee"])
    tax = Decimal(row["tax"])
    points = []
    if row["action"] == TransactionType.BUY:
        points.append(CashLedgerPoint(day, currency, -(notional + fee)))
    else:
        points.append(CashLedgerPoint(day, currency, notional - fee))
    if tax != 0:
        points.append(CashLedgerPoint(day, currency, -tax))
    return points


def _assert_full_history(portfolio: Portfolio, new_rows: list[dict[str, Any]]) -> None:
    existing_points = [
        ledger_entry_to_point(entry)
        for entry in CashLedgerEntry.objects.filter(portfolio=portfolio).order_by("id")
    ]
    proposed: list[CashLedgerPoint] = []
    for row in new_rows:
        proposed.extend(_proposed_points(row))
    combined = [*existing_points, *proposed]
    if combined:
        start = min(point.date for point in combined)
        end = max(point.date for point in combined)
        series = cash_balance_timeseries(combined, start, end)
        for currency, days in series.items():
            for day, balance in days:
                if balance < 0:
                    raise BrokerImportError(
                        "Import would make broker cash negative.",
                        code="cash_history",
                        status=409,
                        currency=currency,
                        date=day.isoformat(),
                        balance=_money(balance),
                    )

    existing = list(Transaction.objects.filter(portfolio=portfolio).order_by("id"))
    dtos = transactions_to_finance_dtos(existing)
    trade_rows = [row for row in new_rows if not row.get("cash_event")]
    for row in trade_rows:
        dtos.append(
            FinanceTransaction(
                type=FinanceTransactionType(row["action"]),
                date=date.fromisoformat(row["trade_date"]),
                quantity=Decimal(row["quantity"]),
                price=Decimal(row["price"]),
                fees=Decimal(row["fee"]) if row.get("fee") not in (None, "") else Decimal("0"),
                asset_symbol=row["asset_symbol"],
                split_from=Decimal(row["split_from"]) if row.get("split_from") else None,
                split_to=Decimal(row["split_to"]) if row.get("split_to") else None,
            )
        )
    grouped: dict[str, list[FinanceTransaction]] = defaultdict(list)
    for dto in dtos:
        grouped[dto.asset_symbol or ""].append(dto)
    for symbol, group in grouped.items():
        if not detect_oversell(group):
            continue
        sell = next(
            (
                row
                for row in sorted(trade_rows, key=lambda item: (item["trade_date"], item["source_row"]))
                if row["asset_symbol"] == symbol
                and row["action"] in {TransactionType.SELL, TransactionType.SECURITY_DELIVERY}
            ),
            None,
        )
        raise BrokerImportError(
            f"Import would oversell {symbol}.",
            code="oversell",
            status=409,
            asset_symbol=symbol,
            source_row=None if sell is None else sell["source_row"],
        )


def _apply_order(role: str) -> int:
    from transactions.broker_corporate_actions import (
        ROLE_MIGRATION_DELIVERY,
        ROLE_MIGRATION_RECEIPT,
        ROLE_SPLIT,
    )

    from transactions.broker_bonds import ROLE_BOND_RETIREMENT

    return {
        ROLE_SPLIT: 0,
        ROLE_MIGRATION_DELIVERY: 2,
        ROLE_MIGRATION_RECEIPT: 3,
        ROLE_BOND_RETIREMENT: 4,
    }.get(role, 1)


def _create_corporate(portfolio: Portfolio, row: dict[str, Any]) -> Transaction:
    from transactions.broker_corporate_actions import (
        ROLE_MIGRATION_DELIVERY,
        ROLE_MIGRATION_RECEIPT,
        ROLE_SPLIT,
    )

    if row["component_role"] == ROLE_SPLIT:
        try:
            validated = validate_transaction_payload(
                txn_type=TransactionType.STOCK_SPLIT,
                asset_symbol=row["asset_symbol"],
                date=date.fromisoformat(row["trade_date"]),
                quantity=None,
                price_per_share=None,
                fees=Decimal("0"),
                currency=row["currency"],
                split_from=Decimal(row["split_from"]),
                split_to=Decimal(row["split_to"]),
            )
        except TransactionValidationError as exc:
            raise BrokerImportError(str(exc), code="validation", status=400) from exc
        txn = Transaction(portfolio=portfolio, trade_tax=None, **validated)
        save_transaction_with_stock_settlement(txn)
        return txn
    paired = row["component_role"] in {ROLE_MIGRATION_DELIVERY, ROLE_MIGRATION_RECEIPT}
    if paired and not row.get("migration_counterpart"):
        raise BrokerImportError(
            "A security delivery or receipt is posted only with its paired migration.",
            code="migration_decisions",
            status=409,
        )
    try:
        validated = validate_transaction_payload(
            txn_type=row["action"],
            asset_symbol=row["asset_symbol"],
            date=date.fromisoformat(row["trade_date"]),
            quantity=Decimal(row["quantity"]),
            price_per_share=Decimal(row["price"]),
            fees=Decimal("0"),
            currency=row["currency"],
            split_from=None,
            split_to=None,
            paired_security_migration=paired,
        )
    except TransactionValidationError as exc:
        raise BrokerImportError(str(exc), code="validation", status=400) from exc
    txn = Transaction(portfolio=portfolio, trade_tax=None, **validated)
    save_transaction_with_stock_settlement(txn)
    return txn


def _carried_unit_cost(portfolio: Portfolio, delivery_row: dict[str, Any]) -> tuple[Decimal, Decimal]:
    from transactions.broker_corporate_actions import ROLE_MIGRATION_DELIVERY

    existing = BrokerImportComponent.objects.filter(
        portfolio=portfolio,
        provider_reference=delivery_row["provider_reference"],
        component_role=ROLE_MIGRATION_DELIVERY,
    ).first()
    excluded = [existing.transaction_id] if existing and existing.transaction_id else []
    txns = transactions_to_finance_dtos(
        list(
            Transaction.objects.filter(portfolio=portfolio)
            .exclude(id__in=excluded)
            .order_by("id")
        )
    )
    quantity = Decimal(delivery_row["quantity"])
    total = carried_delivery_cost(
        txns,
        symbol=delivery_row["asset_symbol"],
        quantity=quantity,
        on_date=date.fromisoformat(delivery_row["trade_date"]),
    )
    if total is None:
        raise BrokerImportError(
            f"Import would oversell {delivery_row['asset_symbol']}.",
            code="oversell",
            status=409,
            asset_symbol=delivery_row["asset_symbol"],
            source_row=delivery_row["source_row"],
        )
    unit = (total / quantity).quantize(_PRICE_Q, rounding=ROUND_HALF_UP)
    return total, unit


def _receipt_for(delivery_row: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    counterpart = delivery_row.get("migration_counterpart")
    for row in rows:
        if row.get("source_row") == counterpart and row.get("source_action") == "migration_receipt":
            return row
    return None


def _delivery_for(receipt_row: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    counterpart = receipt_row.get("migration_counterpart")
    for row in rows:
        if row.get("source_row") == counterpart and row.get("source_action") == "migration_delivery":
            return row
    raise BrokerImportError(
        "The migration receipt has no explicit delivery in this file.",
        code="migration_decisions",
        status=409,
    )


def _stash_receipt_cost(portfolio: Portfolio, delivery_row: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    receipt = _receipt_for(delivery_row, rows)
    if receipt is None or not receipt.get("post") or receipt.get("price_ready"):
        return
    total, unit = _carried_unit_cost(portfolio, delivery_row)
    receipt["price"] = _money(unit)
    receipt["carried_cost"] = _money(total)
    receipt["price_ready"] = True


def _assign_receipt_price(portfolio: Portfolio, receipt_row: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    delivery = _delivery_for(receipt_row, rows)
    total, unit = _carried_unit_cost(portfolio, delivery)
    receipt_row["price"] = _money(unit)
    receipt_row["carried_cost"] = _money(total)
    receipt_row["price_ready"] = True


def _link_security_migrations(user, proposal: BrokerTradeImportProposal, portfolio: Portfolio, rows: list[dict[str, Any]]) -> None:
    from django.core.exceptions import ObjectDoesNotExist

    by_source = {row.get("source_row"): row for row in rows}
    for decision in proposal.migration_json or []:
        delivery = by_source.get(decision.get("delivery_source_row"))
        receipt = by_source.get(decision.get("receipt_source_row"))
        if not delivery or not receipt:
            continue
        delivery_component = BrokerImportComponent.objects.filter(
            portfolio=portfolio,
            provider_reference=delivery["provider_reference"],
            component_role=delivery["component_role"],
            transaction_id__isnull=False,
        ).first()
        receipt_component = BrokerImportComponent.objects.filter(
            portfolio=portfolio,
            provider_reference=receipt["provider_reference"],
            component_role=receipt["component_role"],
            transaction_id__isnull=False,
        ).first()
        if delivery_component is None or receipt_component is None:
            continue
        try:
            if delivery_component.delivery_security_migration is not None:
                continue
        except ObjectDoesNotExist:
            pass
        try:
            if receipt_component.receipt_security_migration is not None:
                continue
        except ObjectDoesNotExist:
            pass
        carried = Decimal(receipt.get("carried_cost") or "0")
        BrokerSecurityMigration.objects.create(
            user=user,
            portfolio=portfolio,
            delivery_component=delivery_component,
            receipt_component=receipt_component,
            quantity=Decimal(delivery["quantity"]),
            carried_cost=carried,
        )


def _create_trade(portfolio: Portfolio, row: dict[str, Any]) -> Transaction:
    tax = Decimal(row["tax"])
    actual = None
    note = None
    if row["action"] == TransactionType.SELL and tax != 0:
        actual = Decimal(row["quantity"]) * Decimal(row["price"]) - Decimal(row["fee"]) - tax
        note = "Broker trade tax"
    try:
        validated = validate_transaction_payload(
            txn_type=row["action"],
            asset_symbol=row["asset_symbol"],
            date=date.fromisoformat(row["trade_date"]),
            quantity=Decimal(row["quantity"]),
            price_per_share=Decimal(row["price"]),
            fees=Decimal(row["fee"]),
            currency=row["currency"],
            split_from=None,
            split_to=None,
            actual_cash_received=actual,
            settlement_note=note,
        )
    except TransactionValidationError as exc:
        raise BrokerImportError(str(exc), code="validation", status=400) from exc
    txn = Transaction(
        portfolio=portfolio,
        trade_tax=tax,
        **validated,
    )
    save_transaction_with_stock_settlement(txn)
    return txn


def _remember_mapping(user, row: dict[str, Any]) -> None:
    asset = Asset.objects.get(pk=row["asset_id"])
    SecurityListingMapping.objects.get_or_create(
        user=user,
        isin=row["isin"],
        asset=asset,
    )


def _record_component(
    *,
    portfolio: Portfolio,
    proposal: BrokerTradeImportProposal,
    row: dict[str, Any],
    role: str,
    transaction: Transaction | None,
    ledger_entry: CashLedgerEntry | None = None,
) -> BrokerImportComponent:
    return BrokerImportComponent.objects.create(
        portfolio=portfolio,
        proposal=proposal,
        provider_reference=row["provider_reference"],
        component_role=role,
        content_digest=row["content_digest"],
        source_row=row["source_row"],
        source_line=row.get("source_line") or "",
        normalized_json=row["normalized"],
        transaction=transaction,
        ledger_entry=ledger_entry,
    )


def _create_cash_entry(portfolio: Portfolio, row: dict[str, Any]) -> CashLedgerEntry:
    entry = CashLedgerEntry(
        portfolio=portfolio,
        date=date.fromisoformat(row["trade_date"]),
        currency=row["currency"],
        entry_type=row["entry_type"],
        amount=Decimal(row["posted_cash"]),
        note=row.get("cash_note") or "Broker import",
    )
    entry.full_clean()
    entry.save()
    return entry


def _apply_locked(user, proposal: BrokerTradeImportProposal, portfolio: Portfolio) -> dict[str, Any]:
    if proposal.status == BrokerTradeImportProposal.Status.APPLIED:
        stored = dict(proposal.result_json or {})
        stored["replayed"] = True
        stored["posted"] = False
        return stored

    if _history_digest(portfolio, user) != proposal.history_digest:
        raise BrokerImportError(
            "Preview is stale because the account history or listing mappings changed.",
            code="stale_proposal",
            status=409,
        )
    parsed = parse_broker_stock_csv(proposal.source_text)
    rows = _classify(
        user,
        portfolio,
        parsed,
        proposal.selections_json or [],
        proposal.migration_json or [],
        proposal.redemption_json or [],
    )
    if _plan_digest(rows) != proposal.plan_digest:
        raise BrokerImportError(
            "Preview is stale because classification no longer matches this revision.",
            code="stale_proposal",
            status=409,
        )
    file_errors = _file_errors(portfolio, rows)
    if not _can_apply(portfolio, rows, file_errors):
        code = "cash_aware_required" if not portfolio.cash_aware_enabled else "blocked"
        raise BrokerImportError(
            file_errors[0] if file_errors else "Import is blocked.",
            code=code,
            status=409,
            file_errors=file_errors,
            rows=[_public_row(row) for row in rows if row["blocks_apply"]],
        )

    from transactions.broker_bonds import ROLE_BOND_RETIREMENT, attach_bond_principal
    from transactions.broker_corporate_actions import (
        ROLE_CANCELLATION,
        ROLE_MIGRATION_DELIVERY,
        ROLE_MIGRATION_RECEIPT,
        ROLE_REPLACEMENT,
    )

    new_rows = [row for row in rows if row.get("post")]
    new_rows.sort(
        key=lambda row: (
            row["trade_date"],
            _apply_order(row.get("component_role") or ""),
            row["source_row"],
        )
    )
    _assert_full_history(portfolio, new_rows)

    created_ids: list[int] = []
    created_ledger_ids: list[int] = []
    for row in new_rows:
        try:
            if row.get("cash_event"):
                entry = _create_cash_entry(portfolio, row)
                _record_component(
                    portfolio=portfolio,
                    proposal=proposal,
                    row=row,
                    role=row["component_role"],
                    transaction=None,
                    ledger_entry=entry,
                )
                if row.get("asset_id"):
                    _remember_mapping(user, row)
                created_ledger_ids.append(entry.id)
                continue
            role = row.get("component_role") or ROLE_SECURITY
            if role == ROLE_MIGRATION_DELIVERY:
                _stash_receipt_cost(portfolio, row, rows)
            if role == ROLE_MIGRATION_RECEIPT and not row.get("price_ready"):
                _assign_receipt_price(portfolio, row, rows)
            if role in {ROLE_SECURITY, ROLE_BOND_RETIREMENT} or (
                role == ROLE_REPLACEMENT and row.get("post_cash")
            ):
                txn = _create_trade(portfolio, row)
                component = _record_component(
                    portfolio=portfolio,
                    proposal=proposal,
                    row=row,
                    role=role,
                    transaction=txn,
                )
                if role == ROLE_SECURITY:
                    _record_component(
                        portfolio=portfolio,
                        proposal=proposal,
                        row=row,
                        role=ROLE_CASH,
                        transaction=txn,
                    )
                if role == ROLE_BOND_RETIREMENT:
                    settlement = CashLedgerEntry.objects.filter(
                        linked_transaction=txn,
                        entry_type=CashEntryType.SELL_SETTLEMENT,
                    ).order_by("id").first()
                    if settlement is None:
                        raise BrokerImportError(
                            "Principal cash was not posted with the redemption.",
                            code="validation",
                            status=400,
                        )
                    attach_bond_principal(
                        user=user,
                        portfolio=portfolio,
                        proposal=proposal,
                        retirement_component=component,
                        row=row,
                        settlement=settlement,
                    )
            else:
                txn = _create_corporate(portfolio, row)
                _record_component(
                    portfolio=portfolio,
                    proposal=proposal,
                    row=row,
                    role=role,
                    transaction=txn,
                )
        except InsufficientCashError:
            raise
        except IntegrityError as exc:
            raise BrokerImportError(
                "This reference was imported by a concurrent apply.",
                code="identity_conflict",
                status=409,
            ) from exc
        _remember_mapping(user, row)
        created_ids.append(txn.id)

    for row in rows:
        role = row.get("component_role") or ""
        retain = (
            role == ROLE_EXCLUDED
            or role.startswith("EXCLUDED_")
            or role == ROLE_CANCELLATION
            or row.get("record_without_posting")
        )
        if not retain or row.get("post") or not row.get("content_digest"):
            continue
        if not row.get("provider_reference"):
            continue
        if BrokerImportComponent.objects.filter(
            portfolio=portfolio,
            provider_reference=row["provider_reference"],
            component_role=role,
        ).exists():
            continue
        _record_component(
            portfolio=portfolio,
            proposal=proposal,
            row=row,
            role=role,
            transaction=None,
        )
    _link_security_migrations(user, proposal, portfolio, rows)

    transfer_components = [
        {
            "id": component.id,
            "portfolio_id": component.portfolio_id,
            "provider_reference": component.provider_reference,
            "component_role": component.component_role,
        }
        for component in BrokerImportComponent.objects.filter(
            portfolio=portfolio,
            component_role__in=_TRANSFER_ROLES,
            provider_reference__in=[
                row["provider_reference"]
                for row in rows
                if row.get("component_role") in _TRANSFER_ROLES
            ],
        ).order_by("id")
    ]
    result = {
        "proposal_id": proposal.id,
        "revision": proposal.revision,
        "portfolio_id": portfolio.id,
        "replayed": False,
        "posted": True,
        "created_transaction_ids": created_ids,
        "created_ledger_entry_ids": created_ledger_ids,
        "transfer_components": transfer_components,
        "unchanged_count": sum(1 for row in rows if row["outcome"] == OUTCOME_UNCHANGED),
        "excluded_count": sum(1 for row in rows if row["outcome"] == OUTCOME_EXCLUDED),
    }
    proposal.status = BrokerTradeImportProposal.Status.APPLIED
    proposal.result_json = result
    proposal.applied_at = timezone.now()
    proposal.save(update_fields=["status", "result_json", "applied_at"])
    return result


def _plan_posts_external_cash(proposal: BrokerTradeImportProposal) -> bool:
    rows = proposal.plan_json or []
    if not isinstance(rows, list):
        return False
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("action") in _EXTERNAL_CASH_ACTIONS and row.get("outcome") == OUTCOME_NEW:
            return True
    return False


def apply_broker_stock_import(
    user,
    *,
    proposal_id: int,
    portfolio_id: int,
    revision: int,
) -> dict[str, Any]:
    try:
        with db_transaction.atomic():
            proposal = (
                BrokerTradeImportProposal.objects.select_for_update()
                .filter(pk=proposal_id, user=user)
                .first()
            )
            if proposal is None:
                raise BrokerImportError(
                    "Import preview not found.",
                    code="not_found",
                    status=404,
                )
            if proposal.portfolio_id != portfolio_id:
                raise BrokerImportError(
                    "Account binding does not match this preview.",
                    code="binding_changed",
                    status=409,
                )
            if proposal.revision != revision:
                raise BrokerImportError(
                    "Preview revision does not match.",
                    code="stale_revision",
                    status=409,
                )
            if proposal.status == BrokerTradeImportProposal.Status.APPLIED:
                stored = dict(proposal.result_json or {})
                stored["replayed"] = True
                stored["posted"] = False
                return stored
            # Same order as a manual deposit: bank accounts, this portfolio, then
            # the contribution-review guards, all before any later portfolio lock.
            # Replay and imports that do not post a new deposit or withdrawal skip it.
            if _plan_posts_external_cash(proposal):
                from portfolios.review_locks import acquire_contribution_review_locks

                acquire_contribution_review_locks(
                    user=user,
                    portfolio_ids=[proposal.portfolio_id],
                )
            portfolio = Portfolio.objects.select_for_update().get(pk=proposal.portfolio_id)
            if portfolio.user_id != user.id or portfolio.name == VIRTUAL_ALL_PORTFOLIOS_NAME:
                raise PortfolioNotFoundError("Portfolio not found")
            return _apply_locked(user, proposal, portfolio)
    except IntegrityError as exc:
        raise BrokerImportError(
            "This reference was imported by a concurrent apply.",
            code="identity_conflict",
            status=409,
        ) from exc


def list_unmatched_broker_transfers(user, *, portfolio_id: int) -> dict[str, Any]:
    """Read posted unmatched transfer movements owned by this user.

    ``portfolio_id`` must be one active account the caller owns. The rows are
    that account and the caller's other active accounts, so a counterpart
    posted by an earlier apply can be selected. The read does not write, and
    it does not return proposal text or another user's rows.
    """
    _owned_portfolio(user, portfolio_id)
    components = (
        BrokerImportComponent.objects.filter(
            portfolio__user=user,
            portfolio__is_active=True,
            component_role__in=_TRANSFER_ROLES,
            ledger_entry__isnull=False,
            outgoing_transfer_link__isnull=True,
            incoming_transfer_link__isnull=True,
        )
        .exclude(portfolio__name=VIRTUAL_ALL_PORTFOLIOS_NAME)
        .select_related("portfolio", "ledger_entry")
        .order_by("ledger_entry__date", "id")
    )
    rows = []
    for component in components:
        entry = component.ledger_entry
        rows.append(
            {
                "id": component.id,
                "portfolio_id": component.portfolio_id,
                "account": component.portfolio.name,
                "date": entry.date.isoformat(),
                "provider_reference": component.provider_reference,
                "component_role": component.component_role,
                "amount": _money(entry.amount),
                "currency": entry.currency,
            }
        )
    return {"rows": rows}


def _link_payload(link: BrokerTransferLink, *, replayed: bool) -> dict[str, Any]:
    return {
        "link_id": link.id,
        "replayed": replayed,
        "posted": False,
        "created_ledger_entry_ids": [],
        "outgoing_component_id": link.outgoing_component_id,
        "incoming_component_id": link.incoming_component_id,
    }


def link_broker_transfer_components(
    user,
    *,
    outgoing_component_id: int,
    incoming_component_id: int,
) -> dict[str, Any]:
    """Record an explicit transfer pair. This does not create or change cash."""
    if outgoing_component_id == incoming_component_id:
        raise BrokerImportError(
            "A transfer link needs two different components.",
            code="transfer_role",
            status=409,
        )
    try:
        with db_transaction.atomic():
            peeked = list(
                BrokerImportComponent.objects.filter(
                    pk__in=[outgoing_component_id, incoming_component_id],
                    portfolio__user=user,
                ).only("id", "portfolio_id")
            )
            if len(peeked) != 2:
                raise BrokerImportError(
                    "Transfer component not found.",
                    code="not_found",
                    status=404,
                )
            from portfolios.review_locks import acquire_contribution_review_locks

            acquire_contribution_review_locks(
                user=user,
                portfolio_ids=[row.portfolio_id for row in peeked],
            )
            locked = list(
                BrokerImportComponent.objects.select_for_update()
                .filter(
                    pk__in=[outgoing_component_id, incoming_component_id],
                    portfolio__user=user,
                )
                .order_by("id")
            )
            if len(locked) != 2:
                raise BrokerImportError(
                    "Transfer component not found.",
                    code="not_found",
                    status=404,
                )
            by_id = {component.id: component for component in locked}
            outgoing = by_id[outgoing_component_id]
            incoming = by_id[incoming_component_id]
            if (
                outgoing.component_role != ROLE_TRANSFER_OUT
                or incoming.component_role != ROLE_TRANSFER_IN
            ):
                raise BrokerImportError(
                    "Link the transfer out to the transfer in. Amounts are not matched automatically.",
                    code="transfer_role",
                    status=409,
                )
            out_entry = outgoing.ledger_entry
            in_entry = incoming.ledger_entry
            if out_entry is None or in_entry is None:
                raise BrokerImportError(
                    "Both transfer movements must already be posted.",
                    code="transfer_mismatch",
                    status=409,
                )
            if out_entry.currency != in_entry.currency or out_entry.amount != -in_entry.amount:
                raise BrokerImportError(
                    "The two movements are not the same currency and amount. No cash was created.",
                    code="transfer_mismatch",
                    status=409,
                )
            existing = (
                BrokerTransferLink.objects.filter(
                    outgoing_component=outgoing,
                    incoming_component=incoming,
                ).first()
            )
            if existing is not None:
                return _link_payload(existing, replayed=True)
            if (
                BrokerTransferLink.objects.filter(outgoing_component=outgoing).exists()
                or BrokerTransferLink.objects.filter(incoming_component=incoming).exists()
            ):
                raise BrokerImportError(
                    "One of these movements is already linked to a different counterpart.",
                    code="already_linked",
                    status=409,
                )
            link = BrokerTransferLink.objects.create(
                user=user,
                outgoing_component=outgoing,
                incoming_component=incoming,
            )
            return _link_payload(link, replayed=False)
    except IntegrityError as exc:
        existing = BrokerTransferLink.objects.filter(
            outgoing_component_id=outgoing_component_id,
            incoming_component_id=incoming_component_id,
            user=user,
        ).first()
        if existing is not None:
            return _link_payload(existing, replayed=True)
        raise BrokerImportError(
            "These transfer movements were linked concurrently.",
            code="already_linked",
            status=409,
        ) from exc
