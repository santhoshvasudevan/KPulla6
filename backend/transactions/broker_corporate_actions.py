"""Corporate-action rows for the native broker stock import.

Splits, zero-cost receipts, cancellations, replacements, and an explicit
security migration are classified here. The broker import module posts them.
A reported notional is not cash. Nothing in this module edits or deletes a
posted transaction.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from cash.constants import SUPPORTED_CASH_CURRENCIES
from transactions.broker_stock_import import (
    ROLE_CASH,
    ROLE_EXCLUDED,
    ROLE_SECURITY,
    BrokerImportError,
    _CANCELLED,
    _CASH_Q,
    _EQUITY_INSTRUMENTS,
    _EXECUTED,
    _ISIN_RE,
    _PRICE_Q,
    _QTY_Q,
    OUTCOME_AMBIGUOUS,
    OUTCOME_EXCLUDED,
    OUTCOME_NEW,
    OUTCOME_REJECTED,
    OUTCOME_UNCHANGED,
    _base_row,
    _classify_economics,
    _content_digest,
    _fits,
    _mapping_body,
    _money,
    _optional_decimal,
    _parse_german_decimal,
    _parse_iso_date,
    _reject_raw,
    _resolve_listing,
)
from transactions.models import TransactionType

ROLE_SPLIT = "STOCK_SPLIT"
ROLE_RECEIPT = "ZERO_COST_RECEIPT"
ROLE_CANCELLATION = "CANCELLATION"
ROLE_REPLACEMENT = "REPLACEMENT"
ROLE_MIGRATION_DELIVERY = "MIGRATION_DELIVERY"
ROLE_MIGRATION_RECEIPT = "MIGRATION_RECEIPT"

CORPORATE_ACTIONS = frozenset(
    {
        "split",
        "receipt",
        "cancellation",
        "replacement",
        "migration_delivery",
        "migration_receipt",
    }
)
SECURITY_SOURCES = frozenset(
    {
        "buy",
        "sell",
        "split",
        "receipt",
        "replacement",
        "migration_delivery",
        "migration_receipt",
    }
)
ORIGINAL_ROLES = frozenset(
    {
        ROLE_SECURITY,
        ROLE_CASH,
        ROLE_SPLIT,
        ROLE_RECEIPT,
        ROLE_REPLACEMENT,
        ROLE_MIGRATION_DELIVERY,
        ROLE_MIGRATION_RECEIPT,
    }
)
_EVIDENCE = (
    "Reported amount, fee, and tax stay on the source row and are not cash."
)
_CHOOSE_PAIR = (
    "Choose the matching delivery or receipt. Equal quantities are not paired automatically."
)
_POSTED_CORRECTION = (
    "This reference is already posted. An audited correction is later work, so nothing was changed."
)


def parse_migration_decisions(raw: Any) -> list[dict[str, int]]:
    if raw in (None, ""):
        return []
    if isinstance(raw, list):
        data = raw
    else:
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError) as exc:
            raise BrokerImportError(
                "migration_decisions must be a JSON list.",
                code="migration_decisions",
                status=400,
            ) from exc
    if not isinstance(data, list):
        raise BrokerImportError(
            "migration_decisions must be a JSON list.",
            code="migration_decisions",
            status=400,
        )
    parsed: list[dict[str, int]] = []
    seen: set[int] = set()
    for item in data:
        if not isinstance(item, dict):
            raise BrokerImportError(
                "Each migration decision needs delivery_source_row and receipt_source_row.",
                code="migration_decisions",
                status=400,
            )
        try:
            delivery = _source_row_number(item.get("delivery_source_row"))
            receipt = _source_row_number(item.get("receipt_source_row"))
        except (TypeError, ValueError) as exc:
            raise BrokerImportError(
                "Each migration decision needs delivery_source_row and receipt_source_row.",
                code="migration_decisions",
                status=400,
            ) from exc
        if delivery == receipt or delivery in seen or receipt in seen:
            raise BrokerImportError(
                "Each source row can belong to only one migration pair.",
                code="migration_decisions",
                status=400,
            )
        seen.add(delivery)
        seen.add(receipt)
        parsed.append({"delivery_source_row": delivery, "receipt_source_row": receipt})
    return parsed


def classify_corporate_row(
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
    user,
    selection_by_isin: dict[str, str],
    mappings,
    components: dict[tuple[str, str], Any],
) -> dict[str, Any]:
    source_row = item["source_row"]
    if instrument not in _EQUITY_INSTRUMENTS and not (
        action_key == "cancellation" and not instrument
    ):
        return _reject(
            source_row,
            raw,
            "Only stock and ETF corporate actions are supported in this import.",
            action_key,
        )
    if status in _CANCELLED:
        return _cancelled_row(
            item=item,
            raw=raw,
            action_key=action_key,
            instrument=instrument,
            reference=reference,
            isin=isin,
            description=description,
            components=components,
        )
    if status not in _EXECUTED:
        return _reject(
            source_row,
            raw,
            "Status is not executed or cancelled, so the row cannot be posted or excluded.",
            action_key,
        )
    if not reference:
        return _reject(source_row, raw, "Provider reference is required.", action_key)
    if action_key != "cancellation" and not _ISIN_RE.match(isin):
        return _reject(
            source_row,
            raw,
            "ISIN must be 12 characters (two letters, then ten characters).",
            action_key,
        )
    if action_key == "cancellation" and isin and not _ISIN_RE.match(isin):
        return _reject(
            source_row,
            raw,
            "ISIN must be 12 characters (two letters, then ten characters).",
            action_key,
        )
    if action_key != "cancellation" and currency not in SUPPORTED_CASH_CURRENCIES:
        return _reject(source_row, raw, f"Unsupported currency {currency or 'blank'!r}.", action_key)
    try:
        event_date = _parse_iso_date(raw.get("date") or "")
    except ValueError as exc:
        return _reject(source_row, raw, str(exc), action_key)

    if action_key == "cancellation":
        return _cancellation_row(
            item=item,
            raw=raw,
            reference=reference,
            isin=isin,
            description=description,
            instrument=instrument,
            event_date=event_date,
            components=components,
        )
    if action_key == "replacement":
        return _replacement_row(
            item=item,
            raw=raw,
            user=user,
            reference=reference,
            isin=isin,
            description=description,
            instrument=instrument,
            currency=currency,
            event_date=event_date,
            selection_by_isin=selection_by_isin,
            mappings=mappings,
            components=components,
        )
    try:
        parsed = _parse_corporate_numbers(raw, action_key)
    except ValueError as exc:
        return _reject(source_row, raw, str(exc), action_key)

    asset_type = _EQUITY_INSTRUMENTS[instrument]
    state, asset, candidates, map_reason = _resolve_listing(
        user_mappings=mappings,
        selections=selection_by_isin,
        isin=isin,
        currency=currency,
        asset_type=asset_type,
    )
    return _position_row(
        item=item,
        raw=raw,
        action_key=action_key,
        parsed=parsed,
        instrument=instrument,
        reference=reference,
        isin=isin,
        description=description,
        currency=currency,
        event_date=event_date,
        state=state,
        asset=asset,
        candidates=candidates,
        map_reason=map_reason,
        components=components,
    )


def apply_corporate_file_rules(
    classified: list[dict[str, Any]],
    components: dict[tuple[str, str], Any],
    migration_decisions: list[dict[str, int]],
) -> None:
    _apply_cancellations(classified, components)
    _apply_migration_pairs(classified, migration_decisions)


def _source_row_number(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
    else:
        raise ValueError
    if number <= 0:
        raise ValueError
    return number


def _reject(source_row: int, raw: dict[str, str], reason: str, source_action: str) -> dict[str, Any]:
    row = _reject_raw(source_row, raw, reason)
    row["action"] = source_action
    row["source_action"] = source_action
    if source_action in {"migration_delivery", "migration_receipt"}:
        row["needs_migration_choice"] = True
    return row


def _evidence_reason(amount: Decimal, fee: Decimal, tax: Decimal, reason: str) -> str:
    if amount == 0 and fee == 0 and tax == 0:
        return reason
    if not reason:
        return _EVIDENCE
    if _EVIDENCE in reason:
        return reason
    return f"{reason} {_EVIDENCE}"


def _cancelled_row(
    *,
    item: dict[str, Any],
    raw: dict[str, str],
    action_key: str,
    instrument: str,
    reference: str,
    isin: str,
    description: str,
    components,
) -> dict[str, Any]:
    source_row = item["source_row"]
    if not reference or (isin and not _ISIN_RE.match(isin)):
        return _reject(
            source_row,
            raw,
            "A cancelled corporate action needs a provider reference and, when present, a 12-character ISIN.",
            action_key,
        )
    normalized = {
        "role": ROLE_EXCLUDED,
        "status": "cancelled",
        "action": action_key,
        "isin": isin,
        "reference": reference,
    }
    digest = _content_digest(normalized)
    existing = components.get((reference, ROLE_EXCLUDED))
    if existing is not None and existing.content_digest != digest:
        row = _base_row(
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
        row["source_action"] = action_key
        return row
    row = _base_row(
        source_row=source_row,
        reference=reference,
        status="cancelled",
        action=action_key,
        isin=isin,
        description=description,
        instrument_type=instrument,
        outcome=OUTCOME_EXCLUDED,
        reason="Cancelled corporate action is retained and not posted.",
        blocks_apply=False,
        mapping=_mapping_body("not_required"),
    )
    row.update(
        source_line=item["source_line"],
        normalized=normalized,
        content_digest=digest,
        component_role=ROLE_EXCLUDED,
        post=False,
        source_action=action_key,
        cash_free=True,
    )
    return row


def _cancellation_row(
    *,
    item: dict[str, Any],
    raw: dict[str, str],
    reference: str,
    isin: str,
    description: str,
    instrument: str,
    event_date: date,
    components,
) -> dict[str, Any]:
    source_row = item["source_row"]
    normalized = {
        "role": ROLE_CANCELLATION,
        "status": "executed",
        "action": "cancellation",
        "isin": isin,
        "reference": reference,
        "date": event_date.isoformat(),
    }
    digest = _content_digest(normalized)
    existing = components.get((reference, ROLE_CANCELLATION))
    if existing is not None and existing.content_digest != digest:
        row = _reject(
            source_row,
            raw,
            "This reference already records a different cancellation.",
            "cancellation",
        )
        row["outcome"] = OUTCOME_AMBIGUOUS
        return row
    outcome = OUTCOME_UNCHANGED if existing is not None else OUTCOME_EXCLUDED
    row = _base_row(
        source_row=source_row,
        reference=reference,
        status="executed",
        action="cancellation",
        isin=isin,
        description=description,
        instrument_type=instrument,
        outcome=outcome,
        reason="Cancellation is retained and does not post or edit a record.",
        blocks_apply=False,
        mapping=_mapping_body("not_required"),
        expected_units=None,
        expected_cash="0",
    )
    row.update(
        source_line=item["source_line"],
        normalized=normalized,
        content_digest=digest,
        component_role=ROLE_CANCELLATION,
        post=False,
        source_action="cancellation",
        cash_free=True,
        trade_date=event_date.isoformat(),
        cancellation_ready=True,
    )
    return row


def _replacement_row(
    *,
    item: dict[str, Any],
    raw: dict[str, str],
    user,
    reference: str,
    isin: str,
    description: str,
    instrument: str,
    currency: str,
    event_date: date,
    selection_by_isin: dict[str, str],
    mappings,
    components,
) -> dict[str, Any]:
    source_row = item["source_row"]
    try:
        price = _parse_german_decimal(raw.get("price") or "")
        fee = _optional_decimal(raw.get("fee") or "")
        tax = _optional_decimal(raw.get("tax") or "")
        quantity = _parse_german_decimal(raw.get("quantity") or "")
    except ValueError as exc:
        return _reject(source_row, raw, str(exc), "replacement")
    if price == 0 and fee == 0 and tax == 0:
        if quantity <= 0:
            return _reject(source_row, raw, "quantity must be greater than 0", "replacement")
        parsed = {
            "quantity": quantity,
            "price": Decimal("0"),
            "amount": _optional_decimal(raw.get("amount") or ""),
            "fee": Decimal("0"),
            "tax": Decimal("0"),
            "signed_quantity": quantity,
            "split_from": None,
            "split_to": None,
        }
        asset_type = _EQUITY_INSTRUMENTS[instrument]
        state, asset, candidates, map_reason = _resolve_listing(
            user_mappings=mappings,
            selections=selection_by_isin,
            isin=isin,
            currency=currency,
            asset_type=asset_type,
        )
        return _position_row(
            item=item,
            raw=raw,
            action_key="replacement",
            parsed=parsed,
            instrument=instrument,
            reference=reference,
            isin=isin,
            description=description,
            currency=currency,
            event_date=event_date,
            state=state,
            asset=asset,
            candidates=candidates,
            map_reason=map_reason,
            components=components,
        )
    if price <= 0 or fee < 0:
        return _reject(
            source_row,
            raw,
            "A replacement with no price is valid only when the fee and tax are also zero. A paid purchase must use BUY.",
            "replacement",
        )
    bought = dict(raw)
    bought["action"] = "BUY"
    try:
        economics = _classify_economics(bought)
    except ValueError as exc:
        return _reject(source_row, raw, str(exc), "replacement")
    asset_type = _EQUITY_INSTRUMENTS[instrument]
    state, asset, candidates, map_reason = _resolve_listing(
        user_mappings=mappings,
        selections=selection_by_isin,
        isin=isin,
        currency=currency,
        asset_type=asset_type,
    )
    common = dict(
        source_row=source_row,
        reference=reference,
        status="executed",
        action=TransactionType.BUY,
        isin=isin,
        description=description,
        instrument_type=instrument,
        expected_units=_money(economics["quantity"]),
        expected_cash=_money(economics["posted"]),
        currency=currency,
        fee=_money(economics["fee"]),
        tax=_money(economics["tax"]),
        amount_interpretation=economics["interpretation"],
    )
    if state != "mapped" or asset is None:
        outcome = OUTCOME_AMBIGUOUS if state == "ambiguous" else OUTCOME_REJECTED
        row = _base_row(
            **common,
            outcome=outcome,
            reason=map_reason,
            blocks_apply=True,
            mapping=_mapping_body(state, candidates=candidates, reason=map_reason),
        )
        row["source_action"] = "replacement"
        return row
    normalized = {
        "role": ROLE_REPLACEMENT,
        "status": "executed",
        "action": TransactionType.BUY,
        "isin": isin,
        "asset_symbol": asset.symbol,
        "date": event_date.isoformat(),
        "quantity": _money(economics["quantity"]),
        "price": _money(economics["price"]),
        "fee": _money(economics["fee"]),
        "tax": _money(economics["tax"]),
        "amount": _money(economics["amount"]),
        "posted": _money(economics["posted"]),
        "currency": currency,
        "reference": reference,
    }
    return _mapped_trade_like(
        item=item,
        common=common,
        normalized=normalized,
        asset=asset,
        event_date=event_date,
        economics=economics,
        components=components,
        component_role=ROLE_REPLACEMENT,
        source_action="replacement",
        post_cash=True,
    )


def _parse_corporate_numbers(raw: dict[str, str], action_key: str) -> dict[str, Any]:
    quantity = _parse_german_decimal(raw.get("quantity") or "")
    if action_key in {"migration_delivery", "migration_receipt"}:
        price = _optional_decimal(raw.get("price") or "")
    else:
        price = _parse_german_decimal(raw.get("price") or "")
    amount = _optional_decimal(raw.get("amount") or "")
    fee = _optional_decimal(raw.get("fee") or "")
    tax = _optional_decimal(raw.get("tax") or "")
    if action_key == "split":
        if quantity <= 0 or price <= 0:
            raise ValueError("A split needs quantity as split_from and price as split_to, both greater than 0.")
        if not _fits(quantity, _QTY_Q) or not _fits(price, _PRICE_Q):
            raise ValueError("split ratio does not fit the transaction precision")
        return {
            "quantity": Decimal("0"),
            "price": Decimal("0"),
            "amount": amount,
            "fee": fee,
            "tax": tax,
            "signed_quantity": Decimal("0"),
            "split_from": quantity,
            "split_to": price,
        }
    if action_key == "receipt":
        if quantity <= 0:
            raise ValueError("quantity must be greater than 0")
        if price != 0 or fee != 0 or tax != 0:
            raise ValueError(
                "A receipt with a price, fee, or tax is a paid purchase. Use BUY so the cash is posted once."
            )
        if not _fits(quantity, _QTY_Q) or not _fits(amount, _CASH_Q):
            raise ValueError("quantity or amount does not fit the stored precision")
        return {
            "quantity": quantity,
            "price": Decimal("0"),
            "amount": amount,
            "fee": Decimal("0"),
            "tax": Decimal("0"),
            "signed_quantity": quantity,
            "split_from": None,
            "split_to": None,
        }
    if action_key == "migration_delivery":
        if quantity >= 0:
            raise ValueError("A migration delivery quantity must be negative.")
    elif action_key == "migration_receipt":
        if quantity <= 0:
            raise ValueError("A migration receipt quantity must be positive.")
    else:
        raise ValueError("unsupported corporate action")
    absolute = abs(quantity)
    if not _fits(absolute, _QTY_Q):
        raise ValueError("quantity does not fit the transaction precision")
    for value in (price, amount, fee, tax):
        if not _fits(value, _CASH_Q) and not _fits(value, _PRICE_Q):
            raise ValueError("price, amount, fee, or tax does not fit the stored precision")
    return {
        "quantity": absolute,
        "price": price,
        "amount": amount,
        "fee": fee,
        "tax": tax,
        "signed_quantity": quantity,
        "split_from": None,
        "split_to": None,
    }


def _position_row(
    *,
    item: dict[str, Any],
    raw: dict[str, str],
    action_key: str,
    parsed: dict[str, Any],
    instrument: str,
    reference: str,
    isin: str,
    description: str,
    currency: str,
    event_date: date,
    state: str,
    asset,
    candidates,
    map_reason: str,
    components,
) -> dict[str, Any]:
    source_row = item["source_row"]
    role, txn_type, units = _role_for(action_key, parsed)
    evidence = _evidence_reason(parsed["amount"], parsed["fee"], parsed["tax"], "")
    expected_units = _money(units) if action_key != "split" else f"{_money(parsed['split_to'])}/{_money(parsed['split_from'])}"
    common = dict(
        source_row=source_row,
        reference=reference,
        status="executed",
        action=txn_type,
        isin=isin,
        description=description,
        instrument_type=instrument,
        expected_units=expected_units,
        expected_cash="0",
        currency=currency,
        fee=_money(parsed["fee"]),
        tax=_money(parsed["tax"]),
        amount_interpretation="not_cash",
    )
    if state != "mapped" or asset is None:
        outcome = OUTCOME_AMBIGUOUS if state == "ambiguous" else OUTCOME_REJECTED
        row = _base_row(
            **common,
            outcome=outcome,
            reason=map_reason,
            blocks_apply=True,
            mapping=_mapping_body(state, candidates=candidates, reason=map_reason),
        )
        row["source_action"] = action_key
        if action_key in {"migration_delivery", "migration_receipt"}:
            row["needs_migration_choice"] = True
        return row
    normalized = {
        "role": role,
        "status": "executed",
        "action": txn_type,
        "isin": isin,
        "asset_symbol": asset.symbol,
        "date": event_date.isoformat(),
        "quantity": _money(parsed["quantity"]),
        "signed_quantity": _money(parsed["signed_quantity"]),
        "price": _money(parsed["price"]),
        "split_from": None if parsed["split_from"] is None else _money(parsed["split_from"]),
        "split_to": None if parsed["split_to"] is None else _money(parsed["split_to"]),
        "amount": _money(parsed["amount"]),
        "fee": _money(parsed["fee"]),
        "tax": _money(parsed["tax"]),
        "currency": currency,
        "reference": reference,
    }
    digest = _content_digest(normalized)
    existing = components.get((reference, role))
    if existing is not None and existing.content_digest != digest:
        row = _base_row(
            **common,
            outcome=OUTCOME_AMBIGUOUS,
            reason="This reference already identifies a different security movement on this account.",
            blocks_apply=True,
            mapping=_mapping_body("mapped", asset),
        )
        row["source_action"] = action_key
        return row
    migration = action_key in {"migration_delivery", "migration_receipt"}
    if existing is not None:
        outcome = OUTCOME_UNCHANGED
        reason = "Already imported for this account and reference."
        blocks = migration
        post = False
        pair_ready = migration
    elif migration:
        outcome = OUTCOME_AMBIGUOUS
        reason = _evidence_reason(parsed["amount"], parsed["fee"], parsed["tax"], _CHOOSE_PAIR)
        blocks = True
        post = False
        pair_ready = True
    else:
        outcome = OUTCOME_NEW
        reason = evidence
        blocks = False
        post = True
        pair_ready = False
    row = {
        **_base_row(
            **common,
            outcome=outcome,
            reason=reason,
            blocks_apply=blocks,
            mapping=_mapping_body("mapped", asset),
        ),
        "source_line": item["source_line"],
        "normalized": normalized,
        "content_digest": digest,
        "component_role": role,
        "post": post,
        "asset_id": asset.id,
        "asset_symbol": asset.symbol,
        "trade_date": event_date.isoformat(),
        "quantity": _money(parsed["quantity"]),
        "price": _money(parsed["price"]),
        "fee": _money(parsed["fee"]),
        "tax": _money(parsed["tax"]),
        "posted_cash": "0",
        "signed_quantity": _money(parsed["signed_quantity"]),
        "source_action": action_key,
        "cash_free": True,
        "post_cash": False,
        "pair_ready": pair_ready,
        "needs_migration_choice": migration,
    }
    if parsed["split_from"] is not None:
        row["split_from"] = _money(parsed["split_from"])
        row["split_to"] = _money(parsed["split_to"])
    return row


def _role_for(action_key: str, parsed: dict[str, Any]) -> tuple[str, str, Decimal]:
    if action_key == "split":
        return ROLE_SPLIT, TransactionType.STOCK_SPLIT, Decimal("0")
    if action_key == "receipt":
        return ROLE_RECEIPT, TransactionType.BUY, parsed["quantity"]
    if action_key == "replacement":
        return ROLE_REPLACEMENT, TransactionType.BUY, parsed["quantity"]
    if action_key == "migration_delivery":
        return ROLE_MIGRATION_DELIVERY, TransactionType.SECURITY_DELIVERY, -parsed["quantity"]
    return ROLE_MIGRATION_RECEIPT, TransactionType.SECURITY_RECEIPT, parsed["quantity"]


def _mapped_trade_like(
    *,
    item: dict[str, Any],
    common: dict[str, Any],
    normalized: dict[str, Any],
    asset,
    event_date: date,
    economics: dict[str, Any],
    components,
    component_role: str,
    source_action: str,
    post_cash: bool,
) -> dict[str, Any]:
    digest = _content_digest(normalized)
    reference = common["reference"]
    existing = components.get((reference, component_role))
    if existing is not None and existing.content_digest != digest:
        row = _base_row(
            **common,
            outcome=OUTCOME_AMBIGUOUS,
            reason="This reference already identifies a different security movement on this account.",
            blocks_apply=True,
            mapping=_mapping_body("mapped", asset),
        )
        row["source_action"] = source_action
        return row
    outcome = OUTCOME_UNCHANGED if existing is not None else OUTCOME_NEW
    row = {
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
        "component_role": component_role,
        "post": outcome == OUTCOME_NEW,
        "asset_id": asset.id,
        "asset_symbol": asset.symbol,
        "trade_date": event_date.isoformat(),
        "quantity": _money(economics["quantity"]),
        "price": _money(economics["price"]),
        "fee": _money(economics["fee"]),
        "tax": _money(economics["tax"]),
        "posted_cash": _money(economics["posted"]),
        "source_action": source_action,
        "cash_free": not post_cash,
        "post_cash": post_cash,
    }
    return row


def _security_source(row: dict[str, Any]) -> str:
    source = str(row.get("source_action") or "")
    if source:
        return source
    action = str(row.get("action") or "")
    if action in {TransactionType.BUY, TransactionType.SELL}:
        return action.lower()
    if action == TransactionType.STOCK_SPLIT:
        return "split"
    return ""


def _apply_cancellations(classified: list[dict[str, Any]], components) -> None:
    for row in classified:
        if row.get("source_action") != "cancellation" or not row.get("cancellation_ready"):
            continue
        reference = row.get("provider_reference") or ""
        posted = any(
            component.transaction_id and role in ORIGINAL_ROLES
            for (ref, role), component in components.items()
            if ref == reference
        )
        if posted:
            row["outcome"] = OUTCOME_AMBIGUOUS
            row["blocks_apply"] = True
            row["post"] = False
            row["reason"] = _POSTED_CORRECTION
            continue
        originals = [
            other
            for other in classified
            if other is not row
            and other.get("provider_reference") == reference
            and _security_source(other) in SECURITY_SOURCES
            and _security_source(other) != "cancellation"
        ]
        stored = any(
            role in ORIGINAL_ROLES and not component.transaction_id
            for (ref, role), component in components.items()
            if ref == reference
        )
        if not originals and not stored and row.get("outcome") != OUTCOME_UNCHANGED:
            row["outcome"] = OUTCOME_REJECTED
            row["blocks_apply"] = True
            row["post"] = False
            row["reason"] = (
                "A cancellation needs the original event in this file. Nothing was posted."
            )
            continue
        for other in originals:
            other["post"] = False
            if other.get("outcome") == OUTCOME_NEW and other.get("content_digest"):
                other["record_without_posting"] = True
                other["outcome"] = OUTCOME_EXCLUDED
                other["blocks_apply"] = False
                other["reason"] = (
                    "Retained as source evidence because this file also cancels it. Not posted."
                )
        if row.get("outcome") != OUTCOME_UNCHANGED:
            row["outcome"] = OUTCOME_EXCLUDED
        row["blocks_apply"] = False
        row["post"] = False
        row["reason"] = "Cancellation is retained and does not post or edit a record."


def _apply_migration_pairs(
    classified: list[dict[str, Any]],
    migration_decisions: list[dict[str, int]],
) -> None:
    by_source = {row.get("source_row"): row for row in classified}
    used: set[int] = set()
    for decision in migration_decisions:
        delivery = by_source.get(decision["delivery_source_row"])
        receipt = by_source.get(decision["receipt_source_row"])
        if delivery is None or receipt is None:
            raise BrokerImportError(
                "A migration decision names a source row that is not in this file.",
                code="migration_decisions",
                status=400,
            )
        if (
            delivery.get("source_action") != "migration_delivery"
            or receipt.get("source_action") != "migration_receipt"
        ):
            raise BrokerImportError(
                "A migration pair must be one migration_delivery row and one migration_receipt row.",
                code="migration_decisions",
                status=400,
            )
        delivery["migration_counterpart"] = receipt.get("source_row")
        receipt["migration_counterpart"] = delivery.get("source_row")
        used.add(delivery["source_row"])
        used.add(receipt["source_row"])
        if not delivery.get("pair_ready") or not receipt.get("pair_ready"):
            continue
        problem = _pair_problem(delivery, receipt)
        if problem:
            for row in (delivery, receipt):
                row["outcome"] = OUTCOME_REJECTED
                row["blocks_apply"] = True
                row["post"] = False
                row["needs_migration_choice"] = False
                row["reason"] = problem
            continue
        for row in (delivery, receipt):
            row["needs_migration_choice"] = False
            if row.get("outcome") == OUTCOME_UNCHANGED:
                row["post"] = False
                row["blocks_apply"] = False
                continue
            row["outcome"] = OUTCOME_NEW
            row["blocks_apply"] = False
            row["post"] = True
            if _EVIDENCE not in (row.get("reason") or "") and _CHOOSE_PAIR in (row.get("reason") or ""):
                row["reason"] = ""
            elif _CHOOSE_PAIR in (row.get("reason") or ""):
                row["reason"] = _EVIDENCE
    for row in classified:
        if row.get("source_action") not in {"migration_delivery", "migration_receipt"}:
            continue
        if row.get("source_row") in used:
            continue
        if row.get("pair_ready"):
            row["needs_migration_choice"] = True
            row["blocks_apply"] = True
            row["post"] = False
            if row.get("outcome") != OUTCOME_UNCHANGED:
                row["outcome"] = OUTCOME_AMBIGUOUS
                if _CHOOSE_PAIR not in (row.get("reason") or ""):
                    row["reason"] = _evidence_reason(
                        Decimal("0"),
                        Decimal("0"),
                        Decimal("0"),
                        _CHOOSE_PAIR,
                    )


def _pair_problem(delivery: dict[str, Any], receipt: dict[str, Any]) -> str:
    try:
        signed_delivery = Decimal(delivery["signed_quantity"])
        signed_receipt = Decimal(receipt["signed_quantity"])
        delivery_date = date.fromisoformat(delivery["trade_date"])
        receipt_date = date.fromisoformat(receipt["trade_date"])
    except (KeyError, TypeError, ValueError):
        return "The migration pair is missing a signed quantity or a date."
    if signed_delivery >= 0 or signed_receipt <= 0 or abs(signed_delivery) != signed_receipt:
        return (
            "A migration pair needs a negative delivery quantity and an equal positive receipt quantity."
        )
    if receipt_date < delivery_date:
        return "The receipt date must be on or after the delivery date."
    if not delivery.get("asset_symbol") or not receipt.get("asset_symbol"):
        return "Each side of a migration needs an explicit listing."
    return ""
