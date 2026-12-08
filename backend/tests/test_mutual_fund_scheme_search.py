"""Stored mutual-fund scheme search (#103). No provider and no live database."""

import pytest

from market_data.scheme_search import (
    SchemeQueryError,
    rank_schemes,
    scheme_rank_key,
    validated_scheme_query,
)

URL = "/api/v1/mutual-funds/schemes"
PUBLIC_FIELDS = {
    "scheme_code",
    "scheme_name",
    "fund_house",
    "scheme_type",
    "scheme_category",
    "direct_or_regular",
    "growth_or_idcw",
}


def store_scheme(**kwargs):
    from market_data.models import Asset, AssetType, MutualFundProfile

    code = kwargs["scheme_code"]
    asset = Asset.objects.create(
        asset_type=AssetType.MUTUAL_FUND,
        symbol=code,
        display_name=kwargs.get("scheme_name", code),
        currency="INR",
        is_active=kwargs.get("is_active", True),
    )
    return MutualFundProfile.objects.create(
        asset=asset,
        scheme_code=code,
        scheme_name=kwargs.get("scheme_name", code),
        fund_house=kwargs.get("fund_house", ""),
        scheme_type=kwargs.get("scheme_type", ""),
        scheme_category=kwargs.get("scheme_category", ""),
        direct_or_regular=kwargs.get("direct_or_regular", ""),
        growth_or_idcw=kwargs.get("growth_or_idcw", ""),
    )


def test_rank_prefers_exact_name_then_code_then_narrower_name_matches():
    rows = [
        {"scheme_code": "400", "scheme_name": "Myalpha Plan"},
        {"scheme_code": "300", "scheme_name": "Global Alpha Fund"},
        {"scheme_code": "100", "scheme_name": "Alpha Fund"},
        {"scheme_code": "alpha9", "scheme_name": "Unrelated Income Fund"},
        {"scheme_code": "alpha", "scheme_name": "Something Else"},
        {"scheme_code": "200", "scheme_name": "Alpha"},
        {"scheme_code": "999", "scheme_name": "Beta Fund"},
    ]
    ranked, truncated = rank_schemes(rows, "alpha")
    assert truncated is False
    assert [row["scheme_code"] for row in ranked] == [
        "200",
        "alpha",
        "100",
        "300",
        "400",
        "alpha9",
    ]


def test_rank_breaks_equal_matches_by_shorter_name_then_code():
    rows = [
        {"scheme_code": "20", "scheme_name": "Alpha Growth Plan"},
        {"scheme_code": "10", "scheme_name": "Alpha Fund"},
        {"scheme_code": "11", "scheme_name": "Alpha Fund"},
    ]
    ranked, _truncated = rank_schemes(rows, "alp")
    assert [row["scheme_code"] for row in ranked] == ["10", "11", "20"]


def test_rank_ignores_a_name_that_does_not_contain_the_query():
    assert scheme_rank_key("alpha", "Beta Fund", "999") is None


def test_query_bounds():
    assert validated_scheme_query("  AlP   Fund  ") == "alp fund"
    with pytest.raises(SchemeQueryError):
        validated_scheme_query("  ab  ")
    with pytest.raises(SchemeQueryError):
        validated_scheme_query("a" * 129)
    with pytest.raises(SchemeQueryError):
        validated_scheme_query(None)


@pytest.mark.django_db
def test_scheme_search_requires_authentication(anon_client):
    response = anon_client.get(URL, {"q": "alpha"})
    assert response.status_code in (401, 403)


@pytest.mark.django_db
def test_scheme_search_rejects_short_and_long_queries(api_client):
    short = api_client.get(URL, {"q": "  ab  "})
    missing = api_client.get(URL)
    long = api_client.get(URL, {"q": "a" * 129})
    assert short.status_code == 400
    assert missing.status_code == 400
    assert long.status_code == 400
    assert "3 characters" in short.data["detail"]


@pytest.mark.django_db
def test_scheme_search_ranks_stored_names_and_distinguishes_plan_and_option(api_client):
    store_scheme(
        scheme_code="100002",
        scheme_name="HDFC Equity Fund",
        fund_house="HDFC Mutual Fund",
        scheme_type="Open Ended",
        scheme_category="Equity Scheme",
        direct_or_regular="Regular",
        growth_or_idcw="Growth",
    )
    store_scheme(
        scheme_code="100001",
        scheme_name="HDFC Equity Fund",
        fund_house="HDFC Mutual Fund",
        direct_or_regular="Direct",
        growth_or_idcw="IDCW",
    )
    store_scheme(scheme_code="100003", scheme_name="Other Flexi Cap Fund")

    response = api_client.get(URL, {"q": "  HDFC   equity "})
    assert response.status_code == 200
    assert response.data["query"] == "hdfc equity"
    assert response.data["truncated"] is False
    assert [row["scheme_code"] for row in response.data["results"]] == ["100001", "100002"]
    direct, regular = response.data["results"]
    assert set(direct) == PUBLIC_FIELDS
    assert direct["direct_or_regular"] == "Direct"
    assert direct["growth_or_idcw"] == "IDCW"
    assert regular["direct_or_regular"] == "Regular"
    assert regular["growth_or_idcw"] == "Growth"
    assert "folio" not in response.content.decode().lower()


@pytest.mark.django_db
def test_scheme_search_orders_exact_prefix_word_and_substring(api_client):
    store_scheme(scheme_code="200", scheme_name="Alpha")
    store_scheme(scheme_code="100", scheme_name="Alpha Fund")
    store_scheme(scheme_code="300", scheme_name="Global Alpha Fund")
    store_scheme(scheme_code="400", scheme_name="Myalpha Plan")
    store_scheme(scheme_code="alpha", scheme_name="Something Else")

    response = api_client.get(URL, {"q": "alpha"})
    assert response.status_code == 200
    assert [row["scheme_code"] for row in response.data["results"]] == [
        "200",
        "alpha",
        "100",
        "300",
        "400",
    ]


@pytest.mark.django_db
def test_scheme_search_hides_inactive_schemes_and_other_users_folios(api_client, other_user):
    from portfolios.models import Portfolio
    from transactions.models import Folio

    hidden = store_scheme(
        scheme_code="555001",
        scheme_name="Alpha Hidden Fund",
        is_active=False,
    )
    visible = store_scheme(scheme_code="555002", scheme_name="Alpha Visible Fund")
    portfolio = Portfolio.objects.create(
        user=other_user,
        name="Other portfolio",
        base_currency="INR",
    )
    Folio.objects.create(
        portfolio=portfolio,
        asset=visible.asset,
        folio_number="SECRET-FOLIO-99",
    )
    Folio.objects.create(
        portfolio=portfolio,
        asset=hidden.asset,
        folio_number="SECRET-FOLIO-HIDDEN",
    )

    response = api_client.get(URL, {"q": "alpha"})
    assert response.status_code == 200
    body = response.content.decode()
    assert [row["scheme_code"] for row in response.data["results"]] == ["555002"]
    assert "SECRET-FOLIO-99" not in body
    assert "SECRET-FOLIO-HIDDEN" not in body
    assert "555001" not in body
    assert other_user.username not in body


@pytest.mark.django_db
def test_scheme_search_caps_the_response_and_reports_truncation(api_client):
    for number in range(1, 22):
        store_scheme(
            scheme_code=f"{number:06d}",
            scheme_name=f"Alpha Scheme {number:02d}",
        )

    response = api_client.get(URL, {"q": "alp"})
    assert response.status_code == 200
    assert response.data["truncated"] is True
    assert len(response.data["results"]) == 20
    assert response.data["results"][0]["scheme_name"] == "Alpha Scheme 01"
    assert response.data["results"][-1]["scheme_name"] == "Alpha Scheme 20"


@pytest.mark.django_db
def test_scheme_search_does_not_call_the_nav_provider(api_client, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("NAV provider was called")

    monkeypatch.setattr(
        "market_data.providers.mutual_fund_nav_provider.AmfiNavProvider.get_latest_nav",
        boom,
    )
    monkeypatch.setattr(
        "market_data.providers.mutual_fund_nav_provider.http_get_json",
        boom,
    )
    store_scheme(scheme_code="120503", scheme_name="Alpha Fund")

    response = api_client.get(URL, {"q": "alpha"})
    assert response.status_code == 200
    assert response.data["results"][0]["scheme_code"] == "120503"


@pytest.mark.django_db
def test_scheme_search_with_no_stored_match_is_empty(api_client):
    response = api_client.get(URL, {"q": "zzz"})
    assert response.status_code == 200
    assert response.data == {"query": "zzz", "results": [], "truncated": False}
