"""Owned mutual-fund folio suggestions. No market-data provider calls and no writes."""

from __future__ import annotations

import re

from django.db.models import Case, IntegerField, Value, When
from django.db.models.functions import StrIndex

from market_data.models import AssetType
from market_data.nav_lookup import normalize_scheme_code
from portfolios.models import Portfolio
from portfolios.services import PortfolioNotFoundError
from transactions.models import Folio

MAX_SCHEME_CODE_LENGTH = 32
MAX_FOLIO_QUERY_LENGTH = 64
MAX_PORTFOLIO_ID = 2**63 - 1
RESULT_LIMIT = 20

_PORTFOLIO_ID = re.compile(r"[1-9][0-9]*")

PUBLIC_FOLIO_FIELDS = (
    "folio_number",
    "portfolio_id",
    "portfolio_name",
    "same_portfolio",
)


class FolioQueryError(ValueError):
    """The folio suggestion request is outside the accepted bounds."""


class FolioScopeError(FolioQueryError):
    """The request asks for a scope this list cannot use."""


def validated_folio_request(params) -> tuple[str, int, str]:
    if "portfolio_scope" in params:
        raise FolioScopeError("Select one portfolio.")
    scheme_raw = params.get("scheme_code", "")
    if not isinstance(scheme_raw, str):
        raise FolioQueryError("scheme_code is required")
    scheme_code = normalize_scheme_code(scheme_raw)
    if not scheme_code:
        raise FolioQueryError("scheme_code is required")
    if len(scheme_code) > MAX_SCHEME_CODE_LENGTH:
        raise FolioQueryError("scheme_code is too long")

    portfolio_raw = params.get("portfolio_id", "")
    if not isinstance(portfolio_raw, str):
        raise FolioQueryError("portfolio_id must be a whole number")
    portfolio_text = portfolio_raw.strip()
    if (
        not _PORTFOLIO_ID.fullmatch(portfolio_text)
        or len(portfolio_text) > len(str(MAX_PORTFOLIO_ID))
    ):
        raise FolioQueryError("portfolio_id must be a whole number")
    portfolio_id = int(portfolio_text)
    if portfolio_id > MAX_PORTFOLIO_ID:
        raise FolioQueryError("portfolio_id must be a whole number")

    query_raw = params.get("q", "")
    if query_raw is None:
        query_raw = ""
    if not isinstance(query_raw, str):
        raise FolioQueryError("Folio search is limited to 64 characters.")
    query = query_raw.strip()
    if len(query) > MAX_FOLIO_QUERY_LENGTH:
        raise FolioQueryError("Folio search is limited to 64 characters.")
    return scheme_code, portfolio_id, query


def suggest_owned_folios(user, *, scheme_code: str, portfolio_id: int, query: str = "") -> dict:
    """List the user's active folio numbers for one scheme. `query` is an exact prefix."""
    portfolio = Portfolio.objects.filter(user=user, pk=portfolio_id).first()
    if portfolio is None:
        raise PortfolioNotFoundError(f"Portfolio not found: {portfolio_id}")
    if not portfolio.is_active:
        raise PortfolioNotFoundError(f"Portfolio is inactive: {portfolio_id}")

    ranked = (
        Folio.objects.filter(
            portfolio__user=user,
            portfolio__is_active=True,
            is_active=True,
            asset__asset_type=AssetType.MUTUAL_FUND,
            asset__symbol=scheme_code,
        )
        .annotate(
            portfolio_rank=Case(
                When(portfolio_id=portfolio.id, then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            )
        )
        .select_related("portfolio")
    )
    if query:
        # Literal, case-sensitive prefix. LIKE would ignore case on SQLite.
        ranked = ranked.annotate(
            prefix_at=StrIndex("folio_number", Value(query))
        ).filter(prefix_at=1)
    rows = list(
        ranked.order_by(
            "portfolio_rank",
            "folio_number",
            "portfolio__name",
            "portfolio_id",
        )[: RESULT_LIMIT + 1]
    )
    chosen = rows[:RESULT_LIMIT]
    return {
        "scheme_code": scheme_code,
        "portfolio_id": portfolio.id,
        "query": query,
        "results": [
            {
                "folio_number": folio.folio_number,
                "portfolio_id": folio.portfolio_id,
                "portfolio_name": folio.portfolio.name,
                "same_portfolio": folio.portfolio_id == portfolio.id,
            }
            for folio in chosen
        ],
        "truncated": len(rows) > RESULT_LIMIT,
    }
