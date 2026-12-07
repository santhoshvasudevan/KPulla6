"""Bond purchase, coupon, and principal redemption for native broker import.

A purchase uses the shared trade and settlement boundary. A coupon posts the
statement net once. A retirement and a principal payment post only after the
user pairs those two source rows, and then as one sale. Reported figures on an
unpaired row are not cash. Nothing here edits or deletes a posted transaction.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from cash.constants import SUPPORTED_CASH_CURRENCIES
from cash.models import CashEntryType
from finance.bond_lifecycle import bond_coupon_cash, bond_redemption_unit_price
from market_data.models import AssetType, PrimaryAssetClass
from transactions.broker_stock_import import (
    ROLE_EXCLUDED,
    ROLE_SECURITY,
    BrokerImportError,
    _CANCELLED,
    _CASH_Q,
    _EXECUTED,
    _ISIN_RE,
    _PRICE_Q,
    OUTCOME_AMBIGUOUS,
    OUTCOME_EXCLUDED,
    OUTCOME_NEW,
    OUTCOME_REJECTED,
    OUTCOME_UNCHANGED,
    _base_row,
    _classify_economics,
    _content_digest,
    _mapping_body,
    _money,
    _optional_decimal,
    _parse_german_decimal,
    _parse_iso_date,
    _reject_raw,
    _resolve_listing,
)
from transactions.models import TransactionType

ROLE_COUPON = "COUPON"
ROLE_BOND_RETIREMENT = "BOND_RETIREMENT"
ROLE_BOND_PRINCIPAL = "BOND_PRINCIPAL"

BOND_INSTRUMENTS = {"bond": AssetType.BOND}
_TRADE_ACTIONS = {"buy": TransactionType.BUY, "sell": TransactionType.SELL}
_RETIREMENT_ACTIONS = frozenset({"retirement", "redemption"})
_PRINCIPAL_ACTIONS = frozenset({"principal", "principal_payment"})
_CHOOSE_PAIR = (
    "Choose the matching retirement or principal payment. "
    "Equal amounts are not paired automatically."
)
_NOT_CASH = "Reported amount, fee, and tax stay on this row and are not cash until it is paired."
_PRINCIPAL_ONCE = (
    "Principal is the cash of the paired retirement, posted once, "
    "and is not a dividend or a contribution."
)
_UNITS_ONCE = (
    "Units retire once. Principal cash is posted once with this redemption and is not a dividend."
)


def parse_redemption_decisions(raw: Any) -> list[dict[str, int]]:
    if raw in (None, ""):
        return []
    if isinstance(raw, list):
        data = raw
    else:
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError) as exc:
            raise BrokerImportError(
                "redemption_decisions must be a JSON list.",
                code="redemption_decisions",
                status=400,
            ) from exc
    if not isinstance(data, list):
        raise BrokerImportError(
            "redemption_decisions must be a JSON list.",
            code="redemption_decisions",
            status=400,
        )
    parsed: list[dict[str, int]] = []
    seen: set[int] = set()
    for item in data:
        if not isinstance(item, dict):
            raise BrokerImportError(
                "Each redemption decision needs retirement_source_row and principal_source_row.",
                code="redemption_decisions",
                status=400,
            )
        try:
            retirement = int(item.get("retirement_source_row"))
            principal = int(item.get("principal_source_row"))
        except (TypeError, ValueError) as exc:
            raise BrokerImportError(
                "Each redemption decision needs retirement_source_row and principal_source_row.",
                code="redemption_decisions",
                status=400,
            ) from exc
        if retirement < 2 or principal < 2 or retirement == principal or retirement in seen or principal in seen:
            raise BrokerImportError(
                "Each source row can belong to only one redemption pair.",
                code="redemption_decisions",
                status=400,
            )
        seen.add(retirement)
        seen.add(principal)
        parsed.append(
            {"retirement_source_row": retirement, "principal_source_row": principal}
        )
    return parsed


SYMBOL_COLLISION = (
    "This symbol already identifies a different security. "
    "The bond was not imported, and that holding was left unchanged."
)


def _block_symbol_collision(user, row: dict[str, Any], cache: dict[str, bool]) -> dict[str, Any]:
    asset_id = row.get("asset_id")
    symbol = row.get("asset_symbol")
    if user is None or not asset_id or not symbol:
        return row
    if row.get("outcome") in {OUTCOME_REJECTED, OUTCOME_EXCLUDED}:
        return row
    key = str(symbol).strip().upper()
    if key not in cache:
        from portfolios.bond_valuation import other_security_uses_symbol

        cache[key] = other_security_uses_symbol(user, key)
    if not cache[key]:
        return row
    blocked = dict(row)
    blocked["outcome"] = OUTCOME_REJECTED
    blocked["reason"] = SYMBOL_COLLISION
    blocked["blocks_apply"] = True
    blocked["post"] = False
    blocked["needs_redemption_choice"] = False
    return blocked


def classify_bond_row(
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
    selection_by_isin: dict[str, str],
    mappings,
    components: dict[tuple[str, str], Any],
    user=None,
    collision_cache: dict[str, bool] | None = None,
) -> dict[str, Any]:
    source_row = item["source_row"]
    cache = collision_cache if collision_cache is not None else {}
    if instrument not in BOND_INSTRUMENTS:
        return _reject_raw(source_row, raw, "Unsupported bond instrument.")
    if not action_key and not any(
        str(raw.get(key) or "").strip()
        for key in ("amount", "quantity", "price", "isin", "reference")
    ):
        return _base_row(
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
    if action_key in _TRADE_ACTIONS:
        return _block_symbol_collision(user, _trade_row(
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
        ), cache)
    if action_key == "coupon":
        return _block_symbol_collision(user, _coupon_row(
            item=item,
            raw=raw,
            instrument=instrument,
            reference=reference,
            isin=isin,
            description=description,
            currency=currency,
            status=status,
            selection_by_isin=selection_by_isin,
            mappings=mappings,
            components=components,
        ), cache)
    if action_key in _RETIREMENT_ACTIONS:
        return _block_symbol_collision(user, _retirement_row(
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
        ), cache)
    if action_key in _PRINCIPAL_ACTIONS:
        return _block_symbol_collision(user, _principal_row(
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
        ), cache)
    return _reject_raw(
        source_row,
        raw,
        f"Unsupported bond action {raw.get('action')!r}. "
        "Supported bond rows are buy, sell, coupon, retirement, redemption, "
        "principal, and principal_payment. A dividend or interest row is not a coupon, "
        "and principal is not income.",
    )


def apply_bond_file_rules(
    classified: list[dict[str, Any]],
    redemption_decisions: list[dict[str, int]],
) -> None:
    by_source = {row.get("source_row"): row for row in classified}
    used: set[int] = set()
    for decision in redemption_decisions:
        retirement = by_source.get(decision["retirement_source_row"])
        principal = by_source.get(decision["principal_source_row"])
        if retirement is None or principal is None:
            raise BrokerImportError(
                "A redemption decision names a source row that is not in this file.",
                code="redemption_decisions",
                status=400,
            )
        if retirement.get("source_action") not in _RETIREMENT_ACTIONS or principal.get(
            "source_action"
        ) not in _PRINCIPAL_ACTIONS:
            raise BrokerImportError(
                "A redemption pair must be one retirement or redemption row and one principal row.",
                code="redemption_decisions",
                status=400,
            )
        retirement["redemption_counterpart"] = principal.get("source_row")
        principal["redemption_counterpart"] = retirement.get("source_row")
        used.add(retirement["source_row"])
        used.add(principal["source_row"])
        _bind_pair(retirement, principal)
    for row in classified:
        if row.get("source_action") not in _RETIREMENT_ACTIONS | _PRINCIPAL_ACTIONS:
            continue
        if row.get("source_row") in used:
            continue
        if row.get("pair_ready") and row.get("outcome") in {OUTCOME_NEW, OUTCOME_UNCHANGED}:
            if row.get("outcome") == OUTCOME_UNCHANGED:
                row["needs_redemption_choice"] = False
                row["blocks_apply"] = False
                row["post"] = False
                continue
            row["needs_redemption_choice"] = True
            row["blocks_apply"] = True
            row["post"] = False
            row["outcome"] = OUTCOME_AMBIGUOUS
            row["reason"] = _CHOOSE_PAIR


def _bind_pair(retirement: dict[str, Any], principal: dict[str, Any]) -> None:
    if not retirement.get("pair_ready") or not principal.get("pair_ready"):
        return
    outcomes = {retirement.get("outcome"), principal.get("outcome")}
    if outcomes == {OUTCOME_UNCHANGED}:
        for row in (retirement, principal):
            row["needs_redemption_choice"] = False
            row["blocks_apply"] = False
            row["post"] = False
        return
    if OUTCOME_UNCHANGED in outcomes:
        _reject_pair(retirement, principal, "This redemption is already partly imported.")
        return
    if outcomes != {OUTCOME_NEW}:
        return
    problem = _pair_problem(retirement, principal)
    if problem:
        _reject_pair(retirement, principal, problem)
        return
    price = retirement["redemption_price"]
    quantity = Decimal(retirement["quantity"])
    amount = Decimal(principal["posted_cash"])
    retirement["action"] = TransactionType.SELL
    retirement["price"] = _money(price)
    retirement["fee"] = "0"
    retirement["tax"] = "0"
    retirement["post"] = True
    retirement["outcome"] = OUTCOME_NEW
    retirement["blocks_apply"] = False
    retirement["needs_redemption_choice"] = False
    retirement["expected_units"] = _money(-quantity)
    retirement["expected_cash"] = _money(amount)
    retirement["reason"] = _UNITS_ONCE
    retirement["bond_principal"] = {
        "provider_reference": principal["provider_reference"],
        "content_digest": principal["content_digest"],
        "source_row": principal["source_row"],
        "source_line": principal.get("source_line") or "",
        "normalized": principal["normalized"],
        "amount": _money(amount),
    }
    principal["post"] = False
    principal["outcome"] = OUTCOME_NEW
    principal["blocks_apply"] = False
    principal["needs_redemption_choice"] = False
    principal["expected_cash"] = _money(amount)
    principal["reason"] = _PRINCIPAL_ONCE


def _reject_pair(retirement: dict[str, Any], principal: dict[str, Any], reason: str) -> None:
    for row in (retirement, principal):
        row["outcome"] = OUTCOME_REJECTED
        row["blocks_apply"] = True
        row["post"] = False
        row["needs_redemption_choice"] = False
        row["reason"] = reason


def _pair_problem(retirement: dict[str, Any], principal: dict[str, Any]) -> str:
    if retirement.get("isin") != principal.get("isin"):
        return "The retirement and principal payment are different securities."
    if retirement.get("currency") != principal.get("currency"):
        return "The retirement and principal payment use different currencies."
    if retirement.get("trade_date") != principal.get("trade_date"):
        return (
            "Retirement and principal payment use different dates. "
            "They are not combined, and nothing is posted."
        )
    if retirement.get("asset_symbol") != principal.get("asset_symbol"):
        return "The retirement and principal payment use different listings."
    try:
        price = bond_redemption_unit_price(
            quantity=Decimal(retirement["quantity"]),
            principal=Decimal(principal["posted_cash"]),
            price_quantum=_PRICE_Q,
        )
    except ValueError as exc:
        return str(exc)
    reported = Decimal(retirement.get("reported_price") or "0")
    if reported > 0 and reported != price:
        return "Reported price does not match principal divided by units, so no price was invented."
    retirement["redemption_price"] = price
    return ""


def _identity_gate(
    source_row: int,
    raw: dict[str, str],
    *,
    reference: str,
    isin: str,
    currency: str,
) -> str | None:
    if not reference:
        return "Provider reference is required."
    if not _ISIN_RE.match(isin):
        return "ISIN must be 12 characters (two letters, then ten characters)."
    if currency not in SUPPORTED_CASH_CURRENCIES:
        return f"Unsupported currency {currency or 'blank'!r}."
    return None


def _listing(mappings, selection_by_isin, isin: str, currency: str):
    state, asset, candidates, reason = _resolve_listing(
        user_mappings=mappings,
        selections=selection_by_isin,
        isin=isin,
        currency=currency,
        asset_type=AssetType.BOND,
    )
    if state == "mapped" and asset is not None and asset.primary_asset_class != PrimaryAssetClass.DEBT:
        return (
            "rejected",
            None,
            candidates,
            "The verified listing is not classified as Debt.",
        )
    return state, asset, candidates, reason


def _existing_conflict(components, reference: str, role: str, digest: str):
    existing = components.get((reference, role))
    if existing is None:
        return None, OUTCOME_NEW
    if existing.content_digest != digest:
        return existing, OUTCOME_AMBIGUOUS
    return existing, OUTCOME_UNCHANGED


def _trade_row(**kwargs) -> dict[str, Any]:
    item = kwargs["item"]
    raw = kwargs["raw"]
    action_key = kwargs["action_key"]
    source_row = item["source_row"]
    status = kwargs["status"]
    reference = kwargs["reference"]
    isin = kwargs["isin"]
    if status in _CANCELLED:
        if not reference or not _ISIN_RE.match(isin):
            return _reject_raw(
                source_row,
                raw,
                "A cancelled bond trade needs a reference and a 12-character ISIN.",
            )
        trade_action = _TRADE_ACTIONS[action_key]
        normalized = {
            "role": ROLE_EXCLUDED,
            "status": "cancelled",
            "action": trade_action,
            "isin": isin,
            "reference": reference,
            "instrument": "bond",
        }
        digest = _content_digest(normalized)
        _existing, outcome = _existing_conflict(
            kwargs["components"], reference, ROLE_EXCLUDED, digest
        )
        if outcome == OUTCOME_AMBIGUOUS:
            return _base_row(
                source_row=source_row,
                reference=reference,
                status="cancelled",
                action=trade_action,
                isin=isin,
                description=kwargs["description"],
                instrument_type=kwargs["instrument"],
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
                action=trade_action,
                isin=isin,
                description=kwargs["description"],
                instrument_type=kwargs["instrument"],
                outcome=OUTCOME_EXCLUDED,
                reason="Cancelled order is excluded.",
                blocks_apply=False,
                mapping=_mapping_body("not_required"),
            ),
            "source_line": item["source_line"],
            "normalized": normalized,
            "content_digest": digest,
            "component_role": ROLE_EXCLUDED,
            "source_action": action_key,
            "provider_reference": reference,
            "post": False,
        }
    if status not in _EXECUTED:
        return _reject_raw(
            source_row,
            raw,
            "Status is not executed or cancelled, so the row cannot be posted or excluded.",
        )
    problem = _identity_gate(
        source_row, raw, reference=reference, isin=isin, currency=kwargs["currency"]
    )
    if problem:
        return _reject_raw(source_row, raw, problem)
    try:
        economics = _classify_economics(raw)
    except ValueError as exc:
        return _reject_raw(source_row, raw, str(exc))
    state, asset, candidates, map_reason = _listing(
        kwargs["mappings"], kwargs["selection_by_isin"], isin, kwargs["currency"]
    )
    trade_action = economics["action"]
    units = economics["quantity"] if trade_action == TransactionType.BUY else -economics["quantity"]
    common = dict(
        source_row=source_row,
        reference=reference,
        status="executed",
        action=trade_action,
        isin=isin,
        description=kwargs["description"],
        instrument_type=kwargs["instrument"],
        expected_units=_money(units),
        expected_cash=_money(economics["posted"]),
        currency=kwargs["currency"],
        fee=_money(economics["fee"]),
        tax=_money(economics["tax"]),
        amount_interpretation=economics["interpretation"],
    )
    if state != "mapped" or asset is None:
        outcome = OUTCOME_AMBIGUOUS if state == "ambiguous" else OUTCOME_REJECTED
        return {
            **_base_row(
                **common,
                outcome=outcome,
                reason=map_reason,
                blocks_apply=True,
                mapping=_mapping_body(state, candidates=candidates, reason=map_reason),
            ),
            "source_action": action_key,
        }
    try:
        trade_date = _parse_iso_date(raw.get("date") or "")
    except ValueError as exc:
        return _reject_raw(source_row, raw, str(exc))
    normalized = {
        "role": ROLE_SECURITY,
        "status": "executed",
        "action": trade_action,
        "isin": isin,
        "asset_symbol": asset.symbol,
        "asset_type": asset.asset_type,
        "classification": PrimaryAssetClass.DEBT,
        "date": trade_date.isoformat(),
        "quantity": _money(economics["quantity"]),
        "price": _money(economics["price"]),
        "fee": _money(economics["fee"]),
        "tax": _money(economics["tax"]),
        "amount": _money(economics["amount"]),
        "currency": kwargs["currency"],
        "interpretation": economics["interpretation"],
        "posted": _money(economics["posted"]),
        "reference": reference,
    }
    digest = _content_digest(normalized)
    _existing, outcome = _existing_conflict(
        kwargs["components"], reference, ROLE_SECURITY, digest
    )
    if outcome == OUTCOME_AMBIGUOUS:
        return _base_row(
            **common,
            outcome=OUTCOME_AMBIGUOUS,
            reason="This reference already identifies a different security movement on this account.",
            blocks_apply=True,
            mapping=_mapping_body("mapped", asset),
        )
    return {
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
        "source_action": action_key,
        "provider_reference": reference,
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


def _coupon_row(**kwargs) -> dict[str, Any]:
    return _cash_like_bond_row(**kwargs)


def _retirement_row(**kwargs) -> dict[str, Any]:
    return _position_only_row(**kwargs)


def _principal_row(**kwargs) -> dict[str, Any]:
    item = kwargs["item"]
    raw = kwargs["raw"]
    source_row = item["source_row"]
    action_key = kwargs["action_key"]
    reference = kwargs["reference"]
    isin = kwargs["isin"]
    status = kwargs["status"]
    if status in _CANCELLED:
        return _cancelled_component(
            item, raw, kwargs, role=f"EXCLUDED_{ROLE_BOND_PRINCIPAL}", action_key=action_key
        )
    if status not in _EXECUTED:
        return _reject_raw(
            source_row,
            raw,
            "Status is not executed or cancelled, so the row cannot be posted or excluded.",
        )
    problem = _identity_gate(
        source_row, raw, reference=reference, isin=isin, currency=kwargs["currency"]
    )
    if problem:
        return _reject_raw(source_row, raw, problem)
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
            "A principal payment has no units or price. Those belong on the retirement row.",
        )
    if fee != 0 or tax != 0:
        return _reject_raw(
            source_row,
            raw,
            "A fee or tax on principal is a separate event. Principal is not income and is not taxed twice.",
        )
    if not _fits_cash(amount):
        return _reject_raw(source_row, raw, "amount does not fit the cash precision")
    if amount <= 0:
        return _reject_raw(source_row, raw, "Principal cash must increase broker cash.")
    state, asset, candidates, map_reason = _listing(
        kwargs["mappings"], kwargs["selection_by_isin"], isin, kwargs["currency"]
    )
    common = dict(
        source_row=source_row,
        reference=reference,
        status="executed",
        action=action_key,
        isin=isin,
        description=kwargs["description"],
        instrument_type=kwargs["instrument"],
        expected_units=None,
        expected_cash=_money(amount),
        currency=kwargs["currency"],
        fee="0",
        tax="0",
        amount_interpretation="principal",
    )
    if state != "mapped" or asset is None:
        outcome = OUTCOME_AMBIGUOUS if state == "ambiguous" else OUTCOME_REJECTED
        return {
            **_base_row(
                **common,
                outcome=outcome,
                reason=map_reason,
                blocks_apply=True,
                mapping=_mapping_body(state, candidates=candidates, reason=map_reason),
            ),
            "source_action": action_key,
        }
    normalized = {
        "role": ROLE_BOND_PRINCIPAL,
        "status": "executed",
        "action": action_key,
        "isin": isin,
        "asset_symbol": asset.symbol,
        "asset_type": AssetType.BOND,
        "classification": PrimaryAssetClass.DEBT,
        "date": event_date.isoformat(),
        "amount": _money(amount),
        "currency": kwargs["currency"],
        "reference": reference,
    }
    digest = _content_digest(normalized)
    _existing, outcome = _existing_conflict(
        kwargs["components"], reference, ROLE_BOND_PRINCIPAL, digest
    )
    if outcome == OUTCOME_AMBIGUOUS:
        return _base_row(
            **common,
            outcome=OUTCOME_AMBIGUOUS,
            reason="This reference already identifies a different principal payment on this account.",
            blocks_apply=True,
            mapping=_mapping_body("mapped", asset),
        )
    reason = _CHOOSE_PAIR if outcome == OUTCOME_NEW else "Already imported for this account and reference."
    return {
        **_base_row(
            **common,
            outcome=outcome,
            reason=reason,
            blocks_apply=outcome == OUTCOME_NEW,
            mapping=_mapping_body("mapped", asset),
        ),
        "source_line": item["source_line"],
        "normalized": normalized,
        "content_digest": digest,
        "component_role": ROLE_BOND_PRINCIPAL,
        "source_action": action_key,
        "provider_reference": reference,
        "post": False,
        "pair_ready": True,
        "needs_redemption_choice": outcome == OUTCOME_NEW,
        "asset_id": asset.id,
        "asset_symbol": asset.symbol,
        "trade_date": event_date.isoformat(),
        "posted_cash": _money(amount),
        "currency": kwargs["currency"],
    }


def _position_only_row(**kwargs) -> dict[str, Any]:
    item = kwargs["item"]
    raw = kwargs["raw"]
    source_row = item["source_row"]
    action_key = kwargs["action_key"]
    reference = kwargs["reference"]
    isin = kwargs["isin"]
    status = kwargs["status"]
    if status in _CANCELLED:
        return _cancelled_component(
            item, raw, kwargs, role=f"EXCLUDED_{ROLE_BOND_RETIREMENT}", action_key=action_key
        )
    if status not in _EXECUTED:
        return _reject_raw(
            source_row,
            raw,
            "Status is not executed or cancelled, so the row cannot be posted or excluded.",
        )
    problem = _identity_gate(
        source_row, raw, reference=reference, isin=isin, currency=kwargs["currency"]
    )
    if problem:
        return _reject_raw(source_row, raw, problem)
    try:
        event_date = _parse_iso_date(raw.get("date") or "")
        quantity = _parse_german_decimal(raw.get("quantity") or "")
        price = _optional_decimal(raw.get("price") or "")
        amount = _optional_decimal(raw.get("amount") or "")
        fee = _optional_decimal(raw.get("fee") or "")
        tax = _optional_decimal(raw.get("tax") or "")
    except ValueError as exc:
        return _reject_raw(source_row, raw, str(exc))
    if quantity <= 0:
        return _reject_raw(source_row, raw, "Retirement quantity must be greater than 0.")
    if fee != 0 or tax != 0:
        return _reject_raw(
            source_row,
            raw,
            "A fee or tax on a bond retirement is a separate event and is not cash on this row.",
        )
    from transactions.broker_stock_import import _fits

    if not _fits(quantity, Decimal("0.00000001")) or not _fits(price, _PRICE_Q) or not _fits(amount, _CASH_Q):
        return _reject_raw(source_row, raw, "quantity, price, or amount does not fit the stored precision")
    state, asset, candidates, map_reason = _listing(
        kwargs["mappings"], kwargs["selection_by_isin"], isin, kwargs["currency"]
    )
    common = dict(
        source_row=source_row,
        reference=reference,
        status="executed",
        action=action_key,
        isin=isin,
        description=kwargs["description"],
        instrument_type=kwargs["instrument"],
        expected_units=_money(-quantity),
        expected_cash=None,
        currency=kwargs["currency"],
        fee="0",
        tax="0",
        amount_interpretation="not_cash",
    )
    if state != "mapped" or asset is None:
        outcome = OUTCOME_AMBIGUOUS if state == "ambiguous" else OUTCOME_REJECTED
        return {
            **_base_row(
                **common,
                outcome=outcome,
                reason=map_reason,
                blocks_apply=True,
                mapping=_mapping_body(state, candidates=candidates, reason=map_reason),
            ),
            "source_action": action_key,
        }
    normalized = {
        "role": ROLE_BOND_RETIREMENT,
        "status": "executed",
        "action": action_key,
        "isin": isin,
        "asset_symbol": asset.symbol,
        "asset_type": AssetType.BOND,
        "classification": PrimaryAssetClass.DEBT,
        "date": event_date.isoformat(),
        "quantity": _money(quantity),
        "price": _money(price),
        "amount": _money(amount),
        "currency": kwargs["currency"],
        "reference": reference,
    }
    digest = _content_digest(normalized)
    _existing, outcome = _existing_conflict(
        kwargs["components"], reference, ROLE_BOND_RETIREMENT, digest
    )
    if outcome == OUTCOME_AMBIGUOUS:
        return _base_row(
            **common,
            outcome=OUTCOME_AMBIGUOUS,
            reason="This reference already identifies a different bond retirement on this account.",
            blocks_apply=True,
            mapping=_mapping_body("mapped", asset),
        )
    reason = _NOT_CASH if outcome == OUTCOME_NEW else "Already imported for this account and reference."
    if outcome == OUTCOME_NEW:
        reason = f"{_NOT_CASH} {_CHOOSE_PAIR}"
    return {
        **_base_row(
            **common,
            outcome=outcome,
            reason=reason,
            blocks_apply=outcome == OUTCOME_NEW,
            mapping=_mapping_body("mapped", asset),
        ),
        "source_line": item["source_line"],
        "normalized": normalized,
        "content_digest": digest,
        "component_role": ROLE_BOND_RETIREMENT,
        "source_action": action_key,
        "provider_reference": reference,
        "post": False,
        "pair_ready": True,
        "needs_redemption_choice": outcome == OUTCOME_NEW,
        "asset_id": asset.id,
        "asset_symbol": asset.symbol,
        "trade_date": event_date.isoformat(),
        "quantity": _money(quantity),
        "reported_price": _money(price),
        "currency": kwargs["currency"],
        "fee": "0",
        "tax": "0",
    }


def _cash_like_bond_row(**kwargs) -> dict[str, Any]:
    item = kwargs["item"]
    raw = kwargs["raw"]
    source_row = item["source_row"]
    reference = kwargs["reference"]
    isin = kwargs["isin"]
    status = kwargs["status"]
    if status in _CANCELLED:
        return _cancelled_component(
            item, raw, kwargs, role=f"EXCLUDED_{ROLE_COUPON}", action_key="coupon"
        )
    if status not in _EXECUTED:
        return _reject_raw(
            source_row,
            raw,
            "Status is not executed or cancelled, so the row cannot be posted or excluded.",
        )
    problem = _identity_gate(
        source_row, raw, reference=reference, isin=isin, currency=kwargs["currency"]
    )
    if problem:
        return _reject_raw(source_row, raw, problem)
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
            "A coupon cannot carry quantity or price. Those belong on a purchase or retirement.",
        )
    if fee != 0:
        return _reject_raw(source_row, raw, "A fee on a coupon is a separate event.")
    if not _fits_cash(amount) or not _fits_cash(tax):
        return _reject_raw(source_row, raw, "amount or tax does not fit the cash precision")
    try:
        coupon = bond_coupon_cash(amount=amount, withholding=tax)
    except ValueError as exc:
        return _reject_raw(source_row, raw, str(exc))
    state, asset, candidates, map_reason = _listing(
        kwargs["mappings"], kwargs["selection_by_isin"], isin, kwargs["currency"]
    )
    common = dict(
        source_row=source_row,
        reference=reference,
        status="executed",
        action="coupon",
        isin=isin,
        description=kwargs["description"],
        instrument_type=kwargs["instrument"],
        expected_units=None,
        expected_cash=_money(coupon.posted),
        currency=kwargs["currency"],
        fee="0",
        tax=_money(coupon.withholding),
        amount_interpretation="net",
    )
    if state != "mapped" or asset is None:
        outcome = OUTCOME_AMBIGUOUS if state == "ambiguous" else OUTCOME_REJECTED
        return {
            **_base_row(
                **common,
                outcome=outcome,
                reason=map_reason,
                blocks_apply=True,
                mapping=_mapping_body(state, candidates=candidates, reason=map_reason),
            ),
            "source_action": "coupon",
            "coupon_gross": _money(coupon.gross),
        }
    normalized = {
        "role": ROLE_COUPON,
        "status": "executed",
        "action": "coupon",
        "isin": isin,
        "asset_symbol": asset.symbol,
        "asset_type": AssetType.BOND,
        "classification": PrimaryAssetClass.DEBT,
        "date": event_date.isoformat(),
        "posted": _money(coupon.posted),
        "gross": _money(coupon.gross),
        "tax": _money(coupon.withholding),
        "currency": kwargs["currency"],
        "reference": reference,
    }
    digest = _content_digest(normalized)
    _existing, outcome = _existing_conflict(kwargs["components"], reference, ROLE_COUPON, digest)
    if outcome == OUTCOME_AMBIGUOUS:
        return _base_row(
            **common,
            outcome=OUTCOME_AMBIGUOUS,
            reason="This reference already identifies a different coupon on this account.",
            blocks_apply=True,
            mapping=_mapping_body("mapped", asset),
        )
    return {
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
        "component_role": ROLE_COUPON,
        "source_action": "coupon",
        "provider_reference": reference,
        "post": outcome == OUTCOME_NEW,
        "cash_event": True,
        "entry_type": CashEntryType.COUPON,
        "asset_id": asset.id,
        "asset_symbol": asset.symbol,
        "trade_date": event_date.isoformat(),
        "posted_cash": _money(coupon.posted),
        "coupon_gross": _money(coupon.gross),
        "currency": kwargs["currency"],
        "cash_note": "Bond coupon",
    }


def attach_bond_principal(
    *,
    user,
    portfolio,
    proposal,
    retirement_component,
    row: dict[str, Any],
    settlement,
) -> None:
    """Record the principal component and the explicit pair. No second cash row."""
    from transactions.models import BrokerBondRedemption, BrokerImportComponent

    principal = row.get("bond_principal")
    if not principal:
        raise BrokerImportError(
            "A bond retirement is posted only with its paired principal payment.",
            code="redemption_decisions",
            status=409,
        )
    principal_component = BrokerImportComponent.objects.create(
        portfolio=portfolio,
        proposal=proposal,
        provider_reference=principal["provider_reference"],
        component_role=ROLE_BOND_PRINCIPAL,
        content_digest=principal["content_digest"],
        source_row=principal["source_row"],
        source_line=principal.get("source_line") or "",
        normalized_json=principal["normalized"],
        transaction=retirement_component.transaction,
        ledger_entry=settlement,
    )
    BrokerBondRedemption.objects.create(
        user=user,
        portfolio=portfolio,
        retirement_component=retirement_component,
        principal_component=principal_component,
        quantity=Decimal(row["quantity"]),
        principal_amount=Decimal(principal["amount"]),
    )


def _cancelled_component(item, raw, kwargs, *, role: str, action_key: str) -> dict[str, Any]:
    source_row = item["source_row"]
    reference = kwargs["reference"]
    isin = kwargs["isin"]
    if not reference or not _ISIN_RE.match(isin):
        return _reject_raw(
            source_row,
            raw,
            "A cancelled bond event needs a reference and a 12-character ISIN.",
        )
    normalized = {
        "role": role,
        "status": "cancelled",
        "action": action_key,
        "isin": isin,
        "reference": reference,
    }
    digest = _content_digest(normalized)
    _existing, outcome = _existing_conflict(kwargs["components"], reference, role, digest)
    if outcome == OUTCOME_AMBIGUOUS:
        return _base_row(
            source_row=source_row,
            reference=reference,
            status="cancelled",
            action=action_key,
            isin=isin,
            description=kwargs["description"],
            instrument_type=kwargs["instrument"],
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
            description=kwargs["description"],
            instrument_type=kwargs["instrument"],
            outcome=OUTCOME_EXCLUDED,
            reason="Cancelled bond event is excluded.",
            blocks_apply=False,
            mapping=_mapping_body("not_required"),
        ),
        "source_line": item["source_line"],
        "normalized": normalized,
        "content_digest": digest,
        "component_role": role,
        "source_action": action_key,
        "provider_reference": reference,
        "post": False,
    }


def _fits_cash(value: Decimal) -> bool:
    from transactions.broker_stock_import import _fits

    return _fits(value, _CASH_Q)
