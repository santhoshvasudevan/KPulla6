"""Native broker stock BUY/SELL preview and apply.

Preview stores a review proposal only. It does not create trades, settlements,
or listing mappings. Apply posts executed buys and sells once through the
shared transaction and settlement boundary.

Cash for an executed trade is quantity × price, plus the fee, plus signed tax,
counted once. The amount column must match the notional, the fee-included
figure, or the net cash figure (or the negation of one of those). It is not a
second cash movement. A negative tax is a refund. A name, provider reference,
or price does not identify the listing.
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
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import IntegrityError, transaction as db_transaction
from django.utils import timezone

from cash.constants import SUPPORTED_CASH_CURRENCIES
from cash.models import CashLedgerEntry
from cash.services import InsufficientCashError, ledger_entry_to_point
from finance.cash import CashLedgerPoint, cash_balance_timeseries
from finance.oversell import detect_oversell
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
    BrokerTradeImportProposal,
    SecurityListingMapping,
    Transaction,
    TransactionType,
)
from transactions.services import TransactionValidationError, validate_transaction_payload

ROLE_SECURITY = "SECURITY_MOVEMENT"
ROLE_CASH = "CASH_SETTLEMENT"
ROLE_EXCLUDED = "EXCLUDED_CANCELLATION"

OUTCOME_NEW = "new"
OUTCOME_UNCHANGED = "unchanged"
OUTCOME_AMBIGUOUS = "ambiguous"
OUTCOME_REJECTED = "rejected"
OUTCOME_EXCLUDED = "excluded"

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
            ]
        )
    return [bool(portfolio.cash_aware_enabled), transactions, ledger, mappings, components]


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


def _classify(user, portfolio: Portfolio, parsed: ParsedFile, selections: list[dict[str, str]]) -> list[dict[str, Any]]:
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
                    "This import posts stock BUY and SELL only.",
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

    by_reference: dict[str, list[int]] = defaultdict(list)
    for position, row in enumerate(classified):
        reference = row.get("provider_reference") or ""
        if reference and row.get("outcome") in {OUTCOME_NEW, OUTCOME_UNCHANGED, OUTCOME_EXCLUDED}:
            by_reference[reference].append(position)
    for positions in by_reference.values():
        if len(positions) < 2:
            continue
        roles = {classified[pos].get("status") for pos in positions}
        for pos in positions:
            classified[pos]["outcome"] = OUTCOME_AMBIGUOUS
            classified[pos]["blocks_apply"] = True
            classified[pos]["post"] = False
            if roles == {"cancelled"}:
                classified[pos]["reason"] = "The same reference is cancelled more than once in this file."
            elif "cancelled" in roles and "executed" in roles:
                classified[pos]["reason"] = "The same reference is both cancelled and executed in this file."
            else:
                classified[pos]["reason"] = "The same provider reference appears on more than one executed row."
    return classified


def _public_row(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in (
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


def _plan_digest(rows: list[dict[str, Any]]) -> str:
    public = [_public_row(row) for row in rows]
    return _sha(_canonical(public))


def _reviewable(row: dict[str, Any]) -> bool:
    if row["outcome"] in {OUTCOME_NEW, OUTCOME_UNCHANGED}:
        return True
    return row["outcome"] == OUTCOME_EXCLUDED and bool(row.get("provider_reference"))


def _file_errors(portfolio: Portfolio, rows: list[dict[str, Any]]) -> list[str]:
    errors = []
    if not portfolio.cash_aware_enabled:
        errors.append(
            "This portfolio is not cash-aware. Native broker trades are not posted and cash-aware mode is not changed."
        )
    if not any(_reviewable(row) for row in rows):
        errors.append("The file has no stock trade row that can be reviewed.")
    return errors


def _can_apply(portfolio: Portfolio, rows: list[dict[str, Any]], file_errors: list[str]) -> bool:
    if not portfolio.cash_aware_enabled:
        return False
    if any(row["blocks_apply"] for row in rows):
        return False
    if any(error.startswith("The file has no stock") for error in file_errors):
        return False
    return any(_reviewable(row) for row in rows)


def preview_broker_stock_import(
    user,
    *,
    csv_text: str,
    portfolio_id: int | None,
    listing_selections: Any = None,
) -> dict[str, Any]:
    parsed = parse_broker_stock_csv(csv_text)
    portfolio = _owned_portfolio(user, portfolio_id)
    selections = _parse_selections(listing_selections)
    rows = _classify(user, portfolio, parsed, selections)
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
    day = date.fromisoformat(row["trade_date"])
    currency = row["currency"]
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
    for row in new_rows:
        dtos.append(
            FinanceTransaction(
                type=FinanceTransactionType(row["action"]),
                date=date.fromisoformat(row["trade_date"]),
                quantity=Decimal(row["quantity"]),
                price=Decimal(row["price"]),
                fees=Decimal(row["fee"]),
                asset_symbol=row["asset_symbol"],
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
                for row in sorted(new_rows, key=lambda item: (item["trade_date"], item["source_row"]))
                if row["asset_symbol"] == symbol and row["action"] == TransactionType.SELL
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
) -> None:
    BrokerImportComponent.objects.create(
        portfolio=portfolio,
        proposal=proposal,
        provider_reference=row["provider_reference"],
        component_role=role,
        content_digest=row["content_digest"],
        source_row=row["source_row"],
        source_line=row.get("source_line") or "",
        normalized_json=row["normalized"],
        transaction=transaction,
    )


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
    rows = _classify(user, portfolio, parsed, proposal.selections_json or [])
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

    new_rows = [row for row in rows if row.get("post")]
    new_rows.sort(key=lambda row: (row["trade_date"], row["source_row"]))
    _assert_full_history(portfolio, new_rows)

    created_ids: list[int] = []
    for row in new_rows:
        try:
            txn = _create_trade(portfolio, row)
        except InsufficientCashError:
            raise
        except IntegrityError as exc:
            raise BrokerImportError(
                "This reference was imported by a concurrent apply.",
                code="identity_conflict",
                status=409,
            ) from exc
        _record_component(
            portfolio=portfolio,
            proposal=proposal,
            row=row,
            role=ROLE_SECURITY,
            transaction=txn,
        )
        _record_component(
            portfolio=portfolio,
            proposal=proposal,
            row=row,
            role=ROLE_CASH,
            transaction=txn,
        )
        _remember_mapping(user, row)
        created_ids.append(txn.id)

    for row in rows:
        if row.get("component_role") != ROLE_EXCLUDED:
            continue
        if BrokerImportComponent.objects.filter(
            portfolio=portfolio,
            provider_reference=row["provider_reference"],
            component_role=ROLE_EXCLUDED,
        ).exists():
            continue
        _record_component(
            portfolio=portfolio,
            proposal=proposal,
            row=row,
            role=ROLE_EXCLUDED,
            transaction=None,
        )

    result = {
        "proposal_id": proposal.id,
        "revision": proposal.revision,
        "portfolio_id": portfolio.id,
        "replayed": False,
        "posted": True,
        "created_transaction_ids": created_ids,
        "unchanged_count": sum(1 for row in rows if row["outcome"] == OUTCOME_UNCHANGED),
        "excluded_count": sum(1 for row in rows if row["outcome"] == OUTCOME_EXCLUDED),
    }
    proposal.status = BrokerTradeImportProposal.Status.APPLIED
    proposal.result_json = result
    proposal.applied_at = timezone.now()
    proposal.save(update_fields=["status", "result_json", "applied_at"])
    return result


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
