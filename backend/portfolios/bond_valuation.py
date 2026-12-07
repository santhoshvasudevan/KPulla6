"""Which symbol-only holdings may use the bond price cache.

Transactions do not store an asset type. A symbol is a verified bond only when
every transaction in the group is tied to that bond by its import component.
Anything else keeps the stock cache. A mixture uses neither cache.
"""

from __future__ import annotations

from dataclasses import dataclass

from market_data.models import AssetType
from market_data.price_lookup import normalize_asset_symbol


@dataclass(frozen=True)
class SecurityPriceKinds:
    bond_symbols: frozenset[str]
    gap_symbols: frozenset[str]


def security_price_kinds(by_symbol: dict) -> SecurityPriceKinds:
    transaction_ids = [
        txn.id
        for txns in by_symbol.values()
        for txn in txns
        if getattr(txn, "id", None)
    ]
    payloads: dict[int, list] = {}
    if transaction_ids:
        from transactions.models import BrokerImportComponent

        for txn_id, payload in BrokerImportComponent.objects.filter(
            transaction_id__in=transaction_ids
        ).values_list("transaction_id", "normalized_json"):
            payloads.setdefault(txn_id, []).append(payload if isinstance(payload, dict) else {})
    bonds: set[str] = set()
    gaps: set[str] = set()
    for symbol, txns in by_symbol.items():
        key = normalize_asset_symbol(symbol)
        if not key or not txns:
            continue
        marks = [
            _transaction_mark(key, payloads.get(txn.id, []))
            for txn in txns
        ]
        if all(mark == "bond" for mark in marks):
            bonds.add(key)
        elif any(mark == "bond" for mark in marks):
            gaps.add(key)
    return SecurityPriceKinds(frozenset(bonds), frozenset(gaps))


def _transaction_mark(symbol: str, payloads: list[dict]) -> str:
    for payload in payloads:
        if normalize_asset_symbol(str(payload.get("asset_symbol") or "")) != symbol:
            continue
        if payload.get("asset_type") == AssetType.BOND:
            return "bond"
    return "other"


def other_security_uses_symbol(user, symbol: str) -> bool:
    """True when this user already has a different security under ``symbol``."""
    from transactions.models import Transaction

    key = normalize_asset_symbol(symbol)
    if not key:
        return False
    txns = list(
        Transaction.objects.filter(portfolio__user=user, asset_symbol__iexact=key)
    )
    if not txns:
        return False
    return key not in security_price_kinds({key: txns}).bond_symbols
