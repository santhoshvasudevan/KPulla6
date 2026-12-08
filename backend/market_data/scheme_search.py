"""Stored mutual-fund scheme search. No market-data provider calls."""

from __future__ import annotations

import re

from django.db.models import Case, IntegerField, Q, Value, When
from django.db.models.functions import Length, Lower

from market_data.models import MutualFundProfile

MIN_QUERY_LENGTH = 3
MAX_QUERY_LENGTH = 128
RESULT_LIMIT = 20
SCAN_LIMIT = 500

_SPACE = re.compile(r"\s+")

PUBLIC_SCHEME_FIELDS = (
    "scheme_code",
    "scheme_name",
    "fund_house",
    "scheme_type",
    "scheme_category",
    "direct_or_regular",
    "growth_or_idcw",
)


class SchemeQueryError(ValueError):
    """The search text is outside the accepted bounds."""


def normalize_scheme_query(value: str) -> str:
    return _SPACE.sub(" ", value.strip()).casefold()


def validated_scheme_query(value: object) -> str:
    if not isinstance(value, str):
        raise SchemeQueryError("Enter at least 3 characters.")
    query = normalize_scheme_query(value)
    if len(query) < MIN_QUERY_LENGTH:
        raise SchemeQueryError("Enter at least 3 characters.")
    if len(query) > MAX_QUERY_LENGTH:
        raise SchemeQueryError("Scheme search is limited to 128 characters.")
    return query


def scheme_rank_key(query: str, scheme_name: str, scheme_code: str) -> tuple | None:
    """Lower sorts first. None means the row is not a match for this query."""
    name = normalize_scheme_query(scheme_name or "")
    code = (scheme_code or "").strip().casefold()
    if not query or (not name and not code):
        return None
    if name == query:
        rank = 0
    elif code == query:
        rank = 1
    elif name.startswith(query):
        rank = 2
    elif f" {query}" in f" {name}":
        rank = 3
    elif query in name:
        rank = 4
    elif code.startswith(query):
        rank = 5
    else:
        return None
    return (rank, len(name), name, code)


def rank_schemes(rows: list[dict], query: str, *, limit: int = RESULT_LIMIT) -> tuple[list[dict], bool]:
    ranked: list[tuple[tuple, dict]] = []
    for row in rows:
        key = scheme_rank_key(query, row.get("scheme_name", ""), row.get("scheme_code", ""))
        if key is not None:
            ranked.append((key, row))
    ranked.sort(key=lambda item: item[0])
    return [item[1] for item in ranked[:limit]], len(ranked) > limit


def public_scheme_row(row: dict) -> dict:
    return {field: row.get(field) or "" for field in PUBLIC_SCHEME_FIELDS}


def search_stored_schemes(query: str) -> dict:
    """Rank active stored profiles. `query` must already be validated."""
    match_rank = Case(
        When(scheme_name__iexact=query, then=Value(0)),
        When(scheme_code__iexact=query, then=Value(1)),
        When(scheme_name__istartswith=query, then=Value(2)),
        When(scheme_name__icontains=query, then=Value(4)),
        When(scheme_code__istartswith=query, then=Value(5)),
        default=Value(9),
        output_field=IntegerField(),
    )
    rows = list(
        MutualFundProfile.objects.filter(asset__is_active=True)
        .filter(Q(scheme_name__icontains=query) | Q(scheme_code__istartswith=query))
        .annotate(match_rank=match_rank)
        .order_by("match_rank", Length("scheme_name"), Lower("scheme_name"), "scheme_code")
        .values(*PUBLIC_SCHEME_FIELDS)[: SCAN_LIMIT + 1]
    )
    overflow = len(rows) > SCAN_LIMIT
    ranked, more = rank_schemes(rows[:SCAN_LIMIT], query, limit=RESULT_LIMIT)
    return {
        "query": query,
        "results": [public_scheme_row(row) for row in ranked],
        "truncated": overflow or more,
    }
