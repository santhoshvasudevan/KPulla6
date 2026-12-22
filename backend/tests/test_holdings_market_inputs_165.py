"""#165 — Holdings batches cached price/NAV/FX inputs without changing the API."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from fx.models import FXRate
from fx.services import upsert_fx_rate
from market_data.models import AssetType, HistoricalPrice
from market_data.nav_lookup import latest_nav_for_asset
from market_data.nav_repository import last_mutual_fund_navs_on_or_before
from market_data.request_cache import latest_observation_cache
from portfolios.holdings_service import build_holdings
from portfolios.models import Portfolio
from portfolios.scope import resolve_portfolio_scope
from portfolios.seed import ensure_default_portfolio
from tests.conftest import cached_mf_nav, historical_mf_transaction
from transactions.models import Transaction

FIXED_TODAY = date(2026, 3, 20)
PRICE_DATE = date(2026, 3, 18)
SCHEME_A = "120503"
SCHEME_B = "120504"
SCHEME_MISS = "129999"


def _price_queries(captured) -> list[str]:
    return [q["sql"] for q in captured if "historical_prices" in q["sql"].lower()]


def _fx_queries(captured) -> list[str]:
    return [q["sql"] for q in captured if "fx_rates" in q["sql"].lower()]


def _limit1_price_queries(captured) -> int:
    count = 0
    for sql in _price_queries(captured):
        lowered = sql.lower()
        if "limit 1" in lowered:
            count += 1
    return count


def _holdings(api_client, **params):
    query = {"display_currency": "EUR", **params}
    with CaptureQueriesContext(connection) as captured:
        response = api_client.get("/api/v1/portfolio/holdings", query)
    return response, captured


def _buy(api_client, portfolio_id, symbol, *, currency="EUR", qty="10", price="100"):
    response = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio_id,
            "asset_symbol": symbol,
            "date": "2026-01-15",
            "type": "BUY",
            "quantity": qty,
            "price_per_share": price,
            "currency": currency,
            "fees": "0",
        },
        format="json",
    )
    assert response.status_code == 201, response.json()
    return response


def _stock_price(symbol, close, *, currency="USD", day=PRICE_DATE, asset_type=AssetType.STOCK):
    HistoricalPrice.objects.update_or_create(
        asset_symbol=symbol,
        date=day,
        defaults={
            "close_price": Decimal(close),
            "currency": currency,
            "source": "test",
            "asset_type": asset_type,
        },
    )


def _mf_buy(api_client, portfolio_id, *, scheme, folio, units="10"):
    cached_mf_nav(scheme, "2026-03-01", "10")
    if not HistoricalPrice.objects.filter(
        asset_symbol=scheme, date=FIXED_TODAY, asset_type=AssetType.MUTUAL_FUND
    ).exists():
        cached_mf_nav(scheme, FIXED_TODAY.isoformat(), "12")
    response = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio_id,
            "asset_type": "MUTUAL_FUND",
            "scheme_code": scheme,
            "scheme_name": f"Fund {scheme}",
            "folio_number": folio,
            "type": "BUY",
            "investment_date": "2026-03-01",
            "nav_date": "2026-03-01",
            "nav": "10",
            "units_allotted": units,
            "paid_value": str(Decimal(units) * 10),
            "market_value": str(Decimal(units) * 10),
            "fees": "0",
            "currency": "INR",
        },
        format="json",
    )
    assert response.status_code == 201, response.json()
    return response


def _seed_small(api_client, portfolio_id):
    _buy(api_client, portfolio_id, "AAA")
    _buy(api_client, portfolio_id, "BBB")
    _buy(api_client, portfolio_id, "MISS")
    _stock_price("AAA", "100")
    _stock_price("BBB", "50")
    upsert_fx_rate(
        from_currency="USD", to_currency="EUR", row_date=PRICE_DATE, rate=Decimal("0.90")
    )
    _mf_buy(api_client, portfolio_id, scheme=SCHEME_A, folio="F-1")
    _mf_buy(api_client, portfolio_id, scheme=SCHEME_A, folio="F-2", units="5")


def _expand(api_client, portfolio_id):
    for symbol, close in (("CCC", "20"), ("DDD", "30"), ("EEE", "40"), ("FFF", "60")):
        _buy(api_client, portfolio_id, symbol)
        _stock_price(symbol, close)
    _buy(api_client, portfolio_id, "GAP1")
    _buy(api_client, portfolio_id, "GAP2")
    for index in range(3, 6):
        _mf_buy(api_client, portfolio_id, scheme=SCHEME_A, folio=f"F-{index}", units="4")
    historical_mf_transaction(
        Portfolio.objects.get(pk=portfolio_id),
        {
            "scheme_code": SCHEME_MISS,
            "scheme_name": "Missing NAV Fund",
            "folio_number": "M-1",
            "type": "BUY",
            "investment_date": "2026-03-01",
            "nav_date": "2026-03-01",
            "nav": "10",
            "units_allotted": "8",
            "paid_value": "80",
            "market_value": "80",
        },
    )
    historical_mf_transaction(
        Portfolio.objects.get(pk=portfolio_id),
        {
            "scheme_code": SCHEME_MISS,
            "scheme_name": "Missing NAV Fund",
            "folio_number": "M-2",
            "type": "BUY",
            "investment_date": "2026-03-01",
            "nav_date": "2026-03-01",
            "nav": "10",
            "units_allotted": "3",
            "paid_value": "30",
            "market_value": "30",
        },
    )


class _FixedDate(date):
    @classmethod
    def today(cls):
        return FIXED_TODAY


@pytest.fixture
def today_patch(monkeypatch):
    monkeypatch.setattr("portfolios.dates.current_date", lambda: FIXED_TODAY)
    monkeypatch.setattr("portfolios.holdings_service.date", _FixedDate)
    return FIXED_TODAY


@pytest.mark.django_db
def test_holdings_market_queries_do_not_grow_per_position(
    api_client, legacy_seeded, test_user, today_patch
):
    portfolio = ensure_default_portfolio(test_user)
    _seed_small(api_client, portfolio.id)

    small, small_cap = _holdings(api_client, portfolio_scope="all")
    assert small.status_code == 200, small.content
    small_body = small.json()
    assert len(small_body["holdings"]) >= 5
    small_hp = len(_price_queries(small_cap))
    small_fx = len(_fx_queries(small_cap))
    small_limit1 = _limit1_price_queries(small_cap)
    assert small_hp >= 1
    assert small_fx >= 1

    _expand(api_client, portfolio.id)
    grown, grown_cap = _holdings(api_client, portfolio_scope="all")
    assert grown.status_code == 200, grown.content
    grown_body = grown.json()
    assert len(grown_body["holdings"]) >= len(small_body["holdings"]) + 10
    grown_hp = len(_price_queries(grown_cap))
    grown_fx = len(_fx_queries(grown_cap))
    grown_limit1 = _limit1_price_queries(grown_cap)

    # Distinct instruments and shared scheme/FX/misses must not add one cached
    # price/NAV/FX read per new holding. Bounded grouping may add a few queries.
    assert grown_hp <= small_hp + 4, (small_hp, grown_hp, _price_queries(grown_cap))
    assert grown_fx <= small_fx + 4, (small_fx, grown_fx, _fx_queries(grown_cap))
    assert grown_limit1 <= small_limit1 + 1, (small_limit1, grown_limit1)
    # A wrapper around per-position LIMIT 1 lookups would still grow with holdings.
    assert grown_limit1 <= 4, grown_limit1

    rows = {row.get("holding_key") or row["asset_symbol"]: row for row in grown_body["holdings"]}
    assert rows["AAA"]["latest_price"] == pytest.approx(90.0)
    assert rows[f"{SCHEME_A}:F-1"]["latest_nav"] == pytest.approx(12.0)
    assert rows[f"{SCHEME_A}:F-5"]["quantity"] == pytest.approx(4.0)
    assert rows["MISS"]["price_status"] == "price_missing"
    assert rows[f"{SCHEME_MISS}:M-1"]["nav_status"] == "nav_missing"
    assert rows[f"{SCHEME_MISS}:M-2"]["current_value"] is None


@pytest.mark.django_db
def test_holdings_known_price_and_fx_misses_are_not_requeried_per_holding(
    api_client, legacy_seeded, test_user, today_patch
):
    portfolio = ensure_default_portfolio(test_user)
    for symbol in ("M1", "M2", "M3", "M4"):
        _buy(api_client, portfolio.id, symbol)
    for symbol in ("U1", "U2", "U3"):
        _buy(api_client, portfolio.id, symbol)
        _stock_price(symbol, "25")
    # USD prices with no USD→EUR observation: conversion miss must stay a miss.

    response, captured = _holdings(api_client, portfolio_id=portfolio.id)
    assert response.status_code == 200, response.content
    rows = {row["asset_symbol"]: row for row in response.json()["holdings"]}
    for symbol in ("M1", "M2", "M3", "M4"):
        assert rows[symbol]["price_status"] == "price_missing"
        assert rows[symbol]["latest_price"] is None
    for symbol in ("U1", "U2", "U3"):
        assert rows[symbol]["price_status"] == "price_missing"
        assert rows[symbol]["latest_price"] is None

    assert _limit1_price_queries(captured) <= 2, _price_queries(captured)
    # One grouped FX window (plus at most a bounded extra) — not one fill walk per miss.
    assert len(_fx_queries(captured)) <= 4, _fx_queries(captured)


@pytest.mark.django_db
def test_holdings_preserves_fx_inverse_fill_direct_and_missing(
    api_client, legacy_seeded, test_user, today_patch
):
    portfolio = ensure_default_portfolio(test_user)
    inv_day = date(2026, 3, 12)
    fill_day = date(2026, 3, 10)
    both_day = date(2026, 3, 18)
    none_day = date(2026, 2, 20)
    _buy(api_client, portfolio.id, "INV")
    _buy(api_client, portfolio.id, "FILL")
    _buy(api_client, portfolio.id, "BOTH")
    _buy(api_client, portfolio.id, "NONE")
    _stock_price("INV", "100", day=inv_day)
    _stock_price("FILL", "100", day=fill_day)
    _stock_price("BOTH", "100", day=both_day)
    _stock_price("NONE", "100", day=none_day)

    upsert_fx_rate(
        from_currency="EUR",
        to_currency="USD",
        row_date=inv_day,
        rate=Decimal("1.25"),
    )
    upsert_fx_rate(
        from_currency="USD",
        to_currency="EUR",
        row_date=fill_day - timedelta(days=2),
        rate=Decimal("0.80"),
    )
    FXRate.objects.create(
        from_currency="USD",
        to_currency="EUR",
        date=both_day,
        rate=Decimal("0.91"),
        source="test-direct",
    )
    FXRate.objects.create(
        from_currency="EUR",
        to_currency="USD",
        date=both_day,
        rate=Decimal("1.20"),
        source="test-inverse",
    )

    response = api_client.get("/api/v1/portfolio/holdings", {"portfolio_id": portfolio.id})
    assert response.status_code == 200, response.content
    rows = {row["asset_symbol"]: row for row in response.json()["holdings"]}
    assert rows["INV"]["latest_price"] == pytest.approx(80.0)
    assert rows["FILL"]["latest_price"] == pytest.approx(80.0)
    assert rows["BOTH"]["latest_price"] == pytest.approx(91.0)
    assert rows["NONE"]["price_status"] == "price_missing"
    assert rows["NONE"]["latest_price"] is None


@pytest.mark.django_db
def test_holdings_unrestricted_nav_differs_from_xirr_as_of_today(
    api_client, legacy_seeded, test_user, today_patch
):
    portfolio = ensure_default_portfolio(test_user)
    _mf_buy(api_client, portfolio.id, scheme=SCHEME_A, folio="NOW")
    cached_mf_nav(SCHEME_A, FIXED_TODAY.isoformat(), "11")
    cached_mf_nav(SCHEME_A, (FIXED_TODAY + timedelta(days=5)).isoformat(), "99")

    response = api_client.get(
        "/api/v1/portfolio/holdings",
        {"portfolio_id": portfolio.id, "display_currency": "INR"},
    )
    assert response.status_code == 200, response.content
    row = next(
        item
        for item in response.json()["holdings"]
        if item.get("folio_number") == "NOW"
    )
    assert row["latest_nav"] == pytest.approx(99.0)
    assert row["current_value"] == pytest.approx(990.0)
    # Personal XIRR uses as-of today, so the future quote must not be the terminal NAV.
    assert row["xirr"] is not None
    as_of_response = api_client.get(
        "/api/v1/portfolio/holdings",
        {"portfolio_id": portfolio.id, "display_currency": "INR"},
    )
    # Recompute the expected as-of terminal by removing the future quote and
    # reading XIRR from the same public endpoint.
    HistoricalPrice.objects.filter(
        asset_symbol=SCHEME_A, date=FIXED_TODAY + timedelta(days=5)
    ).delete()
    without_future = api_client.get(
        "/api/v1/portfolio/holdings",
        {"portfolio_id": portfolio.id, "display_currency": "INR"},
    ).json()
    as_of_row = next(
        item for item in without_future["holdings"] if item.get("folio_number") == "NOW"
    )
    assert as_of_row["latest_nav"] == pytest.approx(11.0)
    assert row["xirr"] == pytest.approx(as_of_row["xirr"])
    assert as_of_response.status_code == 200


@pytest.mark.django_db
def test_holdings_scope_currency_auth_and_empty(
    api_client, anon_client, legacy_seeded, test_user, other_user, today_patch
):
    owned = ensure_default_portfolio(test_user)
    other = Portfolio.objects.create(
        user=test_user, name="INR Book", base_currency="INR", is_active=True
    )
    foreign = Portfolio.objects.create(
        user=other_user, name="Secret", base_currency="EUR", is_active=True
    )
    _buy(api_client, owned.id, "AAA")
    _stock_price("AAA", "10", currency="EUR")
    other_client = APIClient()
    other_client.force_authenticate(user=other_user)
    other_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": foreign.id,
            "asset_symbol": "ZZZ",
            "date": "2026-01-15",
            "type": "BUY",
            "quantity": "1",
            "price_per_share": "10",
            "currency": "EUR",
            "fees": "0",
        },
        format="json",
    )

    all_scope = api_client.get("/api/v1/portfolio/holdings", {"portfolio_scope": "all"})
    assert all_scope.status_code == 200
    symbols = {row["asset_symbol"] for row in all_scope.json()["holdings"]}
    assert "AAA" in symbols
    assert "ZZZ" not in symbols

    one = api_client.get("/api/v1/portfolio/holdings", {"portfolio_id": other.id})
    assert one.status_code == 200
    assert one.json()["holdings"] == []
    assert one.json()["display_currency"] == "EUR"

    usd = api_client.get(
        "/api/v1/portfolio/holdings",
        {"portfolio_id": owned.id, "display_currency": "USD"},
    )
    assert usd.status_code == 200
    assert usd.json()["display_currency"] == "USD"
    assert usd.json()["fx_status"] == "fx_unavailable"
    assert usd.json()["holdings"][0]["latest_price"] == pytest.approx(10.0)

    denied = api_client.get("/api/v1/portfolio/holdings", {"portfolio_id": foreign.id})
    assert denied.status_code == 404

    unauth = anon_client.get("/api/v1/portfolio/holdings")
    assert unauth.status_code in {401, 403}

    empty = api_client.get("/api/v1/portfolio/holdings", {"portfolio_id": other.id})
    assert empty.json()["allocation"] == [] or all(
        row.get("asset_type") in {"BANK_CASH", "FIXED_DEPOSIT"}
        or str(row.get("asset_symbol", "")).startswith("Cash")
        for row in empty.json()["allocation"]
    )


@pytest.mark.django_db
def test_holdings_latest_price_prefers_newer_observation(
    api_client, legacy_seeded, test_user, today_patch
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(api_client, portfolio.id, "TIE")
    HistoricalPrice.objects.create(
        asset_symbol="TIE",
        date=PRICE_DATE - timedelta(days=1),
        close_price=Decimal("10"),
        currency="EUR",
        source="test-old",
        asset_type=AssetType.STOCK,
    )
    HistoricalPrice.objects.create(
        asset_symbol="TIE",
        date=PRICE_DATE,
        close_price=Decimal("15"),
        currency="EUR",
        source="test-new",
        asset_type=AssetType.STOCK,
    )
    row = api_client.get(
        "/api/v1/portfolio/holdings", {"portfolio_id": portfolio.id}
    ).json()["holdings"][0]
    assert row["latest_price"] == pytest.approx(15.0)


@pytest.mark.django_db
def test_holdings_closed_and_open_rows_keep_identity(
    api_client, legacy_seeded, test_user, today_patch
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(api_client, portfolio.id, "OPEN")
    _buy(api_client, portfolio.id, "SHUT")
    sell = api_client.post(
        "/api/v1/transactions",
        {
            "portfolio_id": portfolio.id,
            "asset_symbol": "SHUT",
            "date": "2026-02-01",
            "type": "SELL",
            "quantity": "10",
            "price_per_share": "12",
            "currency": "EUR",
            "fees": "0",
        },
        format="json",
    )
    assert sell.status_code == 201, sell.json()
    _stock_price("OPEN", "11", currency="EUR")
    _stock_price("SHUT", "11", currency="EUR")
    rows = {
        row["asset_symbol"]: row
        for row in api_client.get(
            "/api/v1/portfolio/holdings", {"portfolio_id": portfolio.id}
        ).json()["holdings"]
    }
    assert rows["OPEN"]["holding_status"] == "ok"
    assert rows["SHUT"]["holding_status"] == "closed"
    assert rows["SHUT"]["quantity"] == 0.0
    assert Transaction.objects.filter(asset_symbol="SHUT").count() == 2


@pytest.mark.django_db
def test_default_build_holdings_keeps_per_position_price_queries(
    api_client, legacy_seeded, test_user, today_patch
):
    portfolio = ensure_default_portfolio(test_user)
    _seed_small(api_client, portfolio.id)
    scope = resolve_portfolio_scope(test_user, portfolio_scope="all")

    with CaptureQueriesContext(connection) as small_cap:
        small = build_holdings(scope=scope, display_currency="EUR", user=test_user)
    small_limit1 = _limit1_price_queries(small_cap)
    assert len(small.holdings) >= 5
    assert small_limit1 >= 5

    _expand(api_client, portfolio.id)
    with CaptureQueriesContext(connection) as grown_cap:
        grown = build_holdings(scope=scope, display_currency="EUR", user=test_user)
    grown_limit1 = _limit1_price_queries(grown_cap)
    assert len(grown.holdings) >= len(small.holdings) + 10
    assert grown_limit1 > small_limit1

    api_small, api_cap = _holdings(api_client, portfolio_scope="all")
    assert api_small.status_code == 200
    assert _limit1_price_queries(api_cap) == 0
    api_rows = {
        row.get("holding_key") or row["asset_symbol"]: row
        for row in api_small.json()["holdings"]
    }
    default_rows = {
        row.get("holding_key") or row["asset_symbol"]: row for row in grown.holdings
    }
    assert api_rows["AAA"]["latest_price"] == default_rows["AAA"]["latest_price"]
    assert api_rows[f"{SCHEME_A}:F-1"]["latest_nav"] == default_rows[f"{SCHEME_A}:F-1"]["latest_nav"]


@pytest.mark.django_db
def test_summary_and_asset_detail_keep_existing_lookup_path(
    api_client, legacy_seeded, test_user, today_patch
):
    portfolio = ensure_default_portfolio(test_user)
    _seed_small(api_client, portfolio.id)
    summary = api_client.get(
        "/api/v1/portfolio/summary",
        {"include_timeseries": "false", "portfolio_scope": "all", "display_currency": "EUR"},
    )
    assert summary.status_code == 200, summary.content
    body = summary.json()
    assert "allocation_buckets" in body
    assert body["allocation_buckets"]

    detail = api_client.get("/api/v1/portfolio/assets/AAA")
    assert detail.status_code == 200, detail.content
    assert detail.json()["current_price"] == pytest.approx(90.0)

    holdings = api_client.get(
        "/api/v1/portfolio/holdings",
        {"portfolio_scope": "all", "display_currency": "EUR"},
    )
    assert holdings.status_code == 200
    aaa = next(row for row in holdings.json()["holdings"] if row["asset_symbol"] == "AAA")
    assert aaa["latest_price"] == pytest.approx(90.0)


@pytest.mark.django_db
def test_asof_nav_default_does_not_reuse_request_cache(legacy_seeded, today_patch):
    cached_mf_nav(SCHEME_A, "2026-03-01", "10")
    cached_mf_nav(SCHEME_A, FIXED_TODAY.isoformat(), "12")
    with latest_observation_cache():
        last_mutual_fund_navs_on_or_before([SCHEME_A], FIXED_TODAY)
        with CaptureQueriesContext(connection) as captured:
            result = latest_nav_for_asset(SCHEME_A, as_of=FIXED_TODAY)
        assert result is not None
        assert result.nav == Decimal("12")
        assert any("historical_prices" in q["sql"].lower() for q in captured)


@pytest.mark.django_db
def test_asof_nav_opt_in_reuses_request_cache(legacy_seeded, today_patch):
    cached_mf_nav(SCHEME_A, "2026-03-01", "10")
    cached_mf_nav(SCHEME_A, FIXED_TODAY.isoformat(), "12")
    with latest_observation_cache():
        last_mutual_fund_navs_on_or_before([SCHEME_A], FIXED_TODAY)
        with CaptureQueriesContext(connection) as captured:
            result = latest_nav_for_asset(
                SCHEME_A, as_of=FIXED_TODAY, reuse_asof_cache=True
            )
        assert result is not None
        assert result.nav == Decimal("12")
        assert not any("historical_prices" in q["sql"].lower() for q in captured)


@pytest.mark.django_db
def test_holdings_request_does_not_leave_cross_request_price_cache(
    api_client, legacy_seeded, test_user, today_patch
):
    portfolio = ensure_default_portfolio(test_user)
    _buy(api_client, portfolio.id, "AAA")
    _stock_price("AAA", "100")
    upsert_fx_rate(
        from_currency="USD", to_currency="EUR", row_date=PRICE_DATE, rate=Decimal("0.90")
    )
    first = api_client.get(
        "/api/v1/portfolio/holdings", {"portfolio_id": portfolio.id}
    ).json()["holdings"][0]
    assert first["latest_price"] == pytest.approx(90.0)

    _stock_price("AAA", "200")
    second = api_client.get(
        "/api/v1/portfolio/holdings", {"portfolio_id": portfolio.id}
    ).json()["holdings"][0]
    assert second["latest_price"] == pytest.approx(180.0)
