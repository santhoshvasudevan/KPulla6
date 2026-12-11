"""Owned mutual-fund folio suggestions (#104). No provider and no live database."""

import pytest

from tests.conftest import cached_mf_nav

URL = "/api/v1/mutual-funds/folios"
PUBLIC_FIELDS = {"folio_number", "portfolio_id", "portfolio_name", "same_portfolio"}


def _payload(**overrides):
    base = {
        "asset_type": "MUTUAL_FUND",
        "scheme_code": "120503",
        "scheme_name": "Test Direct Growth Fund",
        "folio_number": "00123",
        "type": "BUY",
        "investment_date": "2026-03-10",
        "nav_date": "2026-03-15",
        "nav": "42.500000",
        "units_allotted": "100.00000000",
        "paid_value": "4250.00",
        "market_value": "4250.00",
        "fund_house": "Test AMC",
    }
    base.update(overrides)
    return base


def _buy(client, **overrides):
    payload = _payload(**overrides)
    cached_mf_nav(payload["scheme_code"], payload["nav_date"], payload["nav"])
    return client.post("/api/v1/transactions", payload, format="json")


def _numbers(response):
    return [row["folio_number"] for row in response.data["results"]]


@pytest.mark.django_db
def test_folio_suggestions_require_authentication(anon_client):
    response = anon_client.get(URL, {"scheme_code": "120503", "portfolio_id": "1"})
    assert response.status_code in (401, 403)


@pytest.mark.django_db
def test_folio_suggestions_reject_unbounded_or_unscoped_requests(api_client, legacy_seeded, test_user):
    from portfolios.seed import ensure_default_portfolio

    portfolio = ensure_default_portfolio(test_user)
    missing_scheme = api_client.get(URL, {"portfolio_id": portfolio.id})
    blank_scheme = api_client.get(URL, {"scheme_code": "  ", "portfolio_id": portfolio.id})
    long_scheme = api_client.get(URL, {"scheme_code": "1" * 33, "portfolio_id": portfolio.id})
    missing_portfolio = api_client.get(URL, {"scheme_code": "120503"})
    bad_portfolio = api_client.get(URL, {"scheme_code": "120503", "portfolio_id": "01"})
    long_query = api_client.get(
        URL, {"scheme_code": "120503", "portfolio_id": portfolio.id, "q": "1" * 65}
    )
    huge_portfolio = api_client.get(
        URL, {"scheme_code": "120503", "portfolio_id": "9" * 40}
    )
    above_bigint = api_client.get(
        URL, {"scheme_code": "120503", "portfolio_id": str(2**63)}
    )
    widest_id = api_client.get(
        URL, {"scheme_code": "120503", "portfolio_id": str(2**63 - 1)}
    )
    scoped = api_client.get(
        URL,
        {"scheme_code": "120503", "portfolio_id": portfolio.id, "portfolio_scope": "all"},
    )

    assert missing_scheme.status_code == 400
    assert blank_scheme.status_code == 400
    assert long_scheme.status_code == 400
    assert missing_portfolio.status_code == 400
    assert bad_portfolio.status_code == 400
    assert long_query.status_code == 400
    assert huge_portfolio.status_code == 400
    assert above_bigint.status_code == 400
    assert widest_id.status_code == 404
    assert scoped.status_code == 422
    assert scoped.data["detail"] == "Select one portfolio."


@pytest.mark.django_db
def test_folio_suggestions_rank_the_selected_portfolio_and_keep_leading_zeros(
    api_client, legacy_seeded, test_user
):
    from portfolios.models import Portfolio
    from portfolios.seed import ensure_default_portfolio

    home = ensure_default_portfolio(test_user)
    home.name = "Taxable"
    home.save(update_fields=["name", "updated_at"])
    retirement = Portfolio.objects.create(
        user=test_user, name="Retirement", base_currency="INR", cash_aware_enabled=False
    )
    assert _buy(api_client, portfolio_id=home.id, folio_number="00999").status_code == 201
    assert _buy(api_client, portfolio_id=home.id, folio_number="00100").status_code == 201
    assert _buy(
        api_client, portfolio_id=retirement.id, folio_number="00050"
    ).status_code == 201
    assert _buy(
        api_client, portfolio_id=retirement.id, folio_number="00100"
    ).status_code == 201

    response = api_client.get(URL, {"scheme_code": " 120503 ", "portfolio_id": home.id})
    assert response.status_code == 200
    assert response.data["scheme_code"] == "120503"
    assert response.data["portfolio_id"] == home.id
    assert response.data["query"] == ""
    assert response.data["truncated"] is False
    assert [
        (row["folio_number"], row["portfolio_name"], row["same_portfolio"])
        for row in response.data["results"]
    ] == [
        ("00100", "Taxable", True),
        ("00999", "Taxable", True),
        ("00050", "Retirement", False),
        ("00100", "Retirement", False),
    ]
    for row in response.data["results"]:
        assert set(row) == PUBLIC_FIELDS
    body = response.content.decode()
    assert "folio_alias" not in body
    assert "units" not in body
    assert "paid_value" not in body


@pytest.mark.django_db
def test_folio_suggestions_hide_other_users_other_schemes_and_inactive_rows(
    api_client, legacy_seeded, test_user, other_user
):
    from market_data.models import Asset, AssetType
    from portfolios.models import Portfolio
    from portfolios.seed import ensure_default_portfolio
    from transactions.models import Folio

    home = ensure_default_portfolio(test_user)
    assert _buy(api_client, portfolio_id=home.id, folio_number="00123").status_code == 201
    assert _buy(
        api_client,
        portfolio_id=home.id,
        scheme_code="120504",
        scheme_name="Other Scheme",
        folio_number="SECRET-SCHEME",
    ).status_code == 201

    asset = Asset.objects.get(asset_type=AssetType.MUTUAL_FUND, symbol="120503")
    inactive_portfolio = Portfolio.objects.create(
        user=test_user,
        name="Closed",
        base_currency="INR",
        is_active=False,
        cash_aware_enabled=False,
    )
    Folio.objects.create(
        portfolio=inactive_portfolio,
        asset=asset,
        folio_number="SECRET-INACTIVE-PORTFOLIO",
        folio_alias="PRIVATE-ALIAS",
    )
    own_inactive = Folio.objects.create(
        portfolio=home,
        asset=asset,
        folio_number="SECRET-INACTIVE-FOLIO",
        folio_alias="PRIVATE-ALIAS",
        is_active=False,
    )
    assert own_inactive.folio_alias == "PRIVATE-ALIAS"

    stranger = Portfolio.objects.create(
        user=other_user, name="Stranger", base_currency="INR", cash_aware_enabled=False
    )
    Folio.objects.create(
        portfolio=stranger,
        asset=asset,
        folio_number="SECRET-OTHER-USER",
        folio_alias="PRIVATE-ALIAS",
    )

    response = api_client.get(URL, {"scheme_code": "120503", "portfolio_id": home.id})
    assert response.status_code == 200
    assert _numbers(response) == ["00123"]
    body = response.content.decode()
    assert "SECRET-SCHEME" not in body
    assert "SECRET-INACTIVE-PORTFOLIO" not in body
    assert "SECRET-INACTIVE-FOLIO" not in body
    assert "SECRET-OTHER-USER" not in body
    assert "PRIVATE-ALIAS" not in body
    assert other_user.username not in body

    denied = api_client.get(URL, {"scheme_code": "120503", "portfolio_id": stranger.id})
    assert denied.status_code == 404
    denied_body = denied.content.decode()
    assert "SECRET-OTHER-USER" not in denied_body
    assert "PRIVATE-ALIAS" not in denied_body
    assert other_user.username not in denied_body

    inactive = api_client.get(
        URL, {"scheme_code": "120503", "portfolio_id": inactive_portfolio.id}
    )
    assert inactive.status_code == 404
    assert "SECRET-INACTIVE-PORTFOLIO" not in inactive.content.decode()


@pytest.mark.django_db
def test_folio_prefix_is_case_sensitive_and_the_list_is_capped(
    api_client, legacy_seeded, test_user
):
    from market_data.models import Asset, AssetType
    from portfolios.seed import ensure_default_portfolio
    from transactions.models import Folio, Transaction

    home = ensure_default_portfolio(test_user)
    asset = Asset.objects.create(
        asset_type=AssetType.MUTUAL_FUND,
        symbol="120503",
        display_name="Test Fund",
        currency="INR",
    )
    Folio.objects.create(portfolio=home, asset=asset, folio_number="AbC")
    for number in range(1, 22):
        Folio.objects.create(portfolio=home, asset=asset, folio_number=f"{number:04d}")

    before_tx = Transaction.objects.count()
    before_folios = Folio.objects.count()
    prefixed = api_client.get(
        URL, {"scheme_code": "120503", "portfolio_id": home.id, "q": "Ab"}
    )
    wrong_case = api_client.get(
        URL, {"scheme_code": "120503", "portfolio_id": home.id, "q": "ab"}
    )
    capped = api_client.get(
        URL, {"scheme_code": "120503", "portfolio_id": home.id, "q": "00"}
    )
    unknown = api_client.get(
        URL, {"scheme_code": "999999", "portfolio_id": home.id}
    )

    assert prefixed.status_code == 200
    assert _numbers(prefixed) == ["AbC"]
    assert wrong_case.status_code == 200
    assert wrong_case.data["results"] == []
    assert capped.status_code == 200
    assert capped.data["truncated"] is True
    assert len(capped.data["results"]) == 20
    assert capped.data["results"][0]["folio_number"] == "0001"
    assert capped.data["results"][-1]["folio_number"] == "0020"
    assert unknown.status_code == 200
    assert unknown.data["results"] == []
    assert Transaction.objects.count() == before_tx
    assert Folio.objects.count() == before_folios


@pytest.mark.django_db
def test_prefix_and_selected_portfolio_survive_more_than_five_hundred_folios(
    api_client, legacy_seeded, test_user
):
    """Prefix and same-portfolio rank run before the 20-row cap."""
    from market_data.models import Asset, AssetType
    from portfolios.models import Portfolio
    from portfolios.seed import ensure_default_portfolio
    from transactions.models import Folio, Transaction

    home = ensure_default_portfolio(test_user)
    home.name = "Taxable"
    home.save(update_fields=["name", "updated_at"])
    elsewhere = Portfolio.objects.create(
        user=test_user, name="Elsewhere", base_currency="INR", cash_aware_enabled=False
    )
    zeta = Portfolio.objects.create(
        user=test_user, name="Zeta", base_currency="INR", cash_aware_enabled=False
    )
    alpha = Portfolio.objects.create(
        user=test_user, name="Alpha", base_currency="INR", cash_aware_enabled=False
    )
    alpha_later = Portfolio.objects.create(
        user=test_user, name="Alpha", base_currency="INR", cash_aware_enabled=False
    )
    assert alpha.id > zeta.id
    assert alpha_later.id > alpha.id
    asset = Asset.objects.create(
        asset_type=AssetType.MUTUAL_FUND,
        symbol="120503",
        display_name="Test Fund",
        currency="INR",
    )
    early_numbers = [f"{index:04d}" for index in range(501)]
    assert early_numbers[499] < "HOME-ONLY" < "ZZ-EXACT"
    Folio.objects.bulk_create(
        [
            Folio(portfolio=elsewhere, asset=asset, folio_number=number, folio_alias="PRIVATE")
            for number in early_numbers
        ]
    )
    Folio.objects.create(
        portfolio=home, asset=asset, folio_number="HOME-ONLY", folio_alias="PRIVATE"
    )
    Folio.objects.create(
        portfolio=elsewhere, asset=asset, folio_number="ZZ-EXACT", folio_alias="PRIVATE"
    )
    Folio.objects.create(portfolio=zeta, asset=asset, folio_number="TIE-1")
    Folio.objects.create(portfolio=alpha_later, asset=asset, folio_number="TIE-1")
    Folio.objects.create(portfolio=alpha, asset=asset, folio_number="TIE-1")

    before_tx = Transaction.objects.count()
    before_folios = Folio.objects.count()
    listed = api_client.get(URL, {"scheme_code": "120503", "portfolio_id": home.id})
    exact = api_client.get(
        URL, {"scheme_code": "120503", "portfolio_id": home.id, "q": "ZZ-EXACT"}
    )
    ties = api_client.get(
        URL, {"scheme_code": "120503", "portfolio_id": home.id, "q": "TIE-1"}
    )

    assert listed.status_code == 200
    assert listed.data["truncated"] is True
    assert len(listed.data["results"]) == 20
    assert listed.data["results"][0] == {
        "folio_number": "HOME-ONLY",
        "portfolio_id": home.id,
        "portfolio_name": "Taxable",
        "same_portfolio": True,
    }
    assert [row["folio_number"] for row in listed.data["results"][1:5]] == [
        "0000",
        "0001",
        "0002",
        "0003",
    ]
    assert sum(row["same_portfolio"] for row in listed.data["results"]) == 1
    assert exact.status_code == 200
    assert exact.data["truncated"] is False
    assert exact.data["query"] == "ZZ-EXACT"
    assert exact.data["results"] == [
        {
            "folio_number": "ZZ-EXACT",
            "portfolio_id": elsewhere.id,
            "portfolio_name": "Elsewhere",
            "same_portfolio": False,
        }
    ]
    assert [
        (row["folio_number"], row["portfolio_id"], row["portfolio_name"], row["same_portfolio"])
        for row in ties.data["results"]
    ] == [
        ("TIE-1", alpha.id, "Alpha", False),
        ("TIE-1", alpha_later.id, "Alpha", False),
        ("TIE-1", zeta.id, "Zeta", False),
    ]
    assert ties.data["truncated"] is False
    for response in (listed, exact, ties):
        for row in response.data["results"]:
            assert set(row) == PUBLIC_FIELDS
        body = response.content.decode()
        assert "PRIVATE" not in body
        assert "units" not in body
    assert Transaction.objects.count() == before_tx
    assert Folio.objects.count() == before_folios


@pytest.mark.django_db
def test_reused_folio_number_keeps_each_portfolio_holding(api_client, legacy_seeded, test_user):
    from portfolios.models import Portfolio
    from portfolios.seed import ensure_default_portfolio
    from transactions.models import Folio

    home = ensure_default_portfolio(test_user)
    retirement = Portfolio.objects.create(
        user=test_user, name="Retirement", base_currency="INR", cash_aware_enabled=False
    )
    first = _buy(
        api_client,
        portfolio_id=home.id,
        folio_number="00123",
        units_allotted="100.00000000",
    )
    assert first.status_code == 201
    second = _buy(
        api_client,
        portfolio_id=retirement.id,
        folio_number="00123",
        units_allotted="10.00000000",
        paid_value="425.00",
        market_value="425.00",
    )
    assert second.status_code == 201
    fresh = _buy(
        api_client,
        portfolio_id=retirement.id,
        folio_number="00900",
        units_allotted="3.00000000",
        paid_value="127.50",
        market_value="127.50",
    )
    assert fresh.status_code == 201

    assert first.json()["portfolio_id"] == home.id
    assert first.json()["folio_number"] == "00123"
    assert first.json()["units_allotted"] == 100.0
    assert second.json()["id"] != first.json()["id"]
    assert second.json()["portfolio_id"] == retirement.id
    assert second.json()["folio_number"] == "00123"
    assert second.json()["units_allotted"] == 10.0

    def listed(portfolio_id):
        body = api_client.get(
            "/api/v1/transactions", {"portfolio_id": portfolio_id, "page_size": 50}
        ).json()
        return {
            (row["folio_number"], row["units_allotted"])
            for row in body["items"]
            if row.get("asset_type") == "MUTUAL_FUND"
        }

    assert listed(home.id) == {("00123", 100.0)}
    assert listed(retirement.id) == {("00123", 10.0), ("00900", 3.0)}

    home_folio = Folio.objects.get(portfolio=home, folio_number="00123")
    retirement_folio = Folio.objects.get(portfolio=retirement, folio_number="00123")
    assert home_folio.id != retirement_folio.id
    assert home_folio.mutual_fund_transactions.count() == 1
    assert retirement_folio.mutual_fund_transactions.count() == 1
    assert Folio.objects.get(portfolio=retirement, folio_number="00900").mutual_fund_transactions.count() == 1

    home_units = {
        row["folio_number"]: row["units"]
        for row in api_client.get("/api/v1/portfolio/holdings", {"portfolio_id": home.id}).json()["holdings"]
        if row.get("asset_type") == "MUTUAL_FUND"
    }
    retirement_units = {
        row["folio_number"]: row["units"]
        for row in api_client.get(
            "/api/v1/portfolio/holdings", {"portfolio_id": retirement.id}
        ).json()["holdings"]
        if row.get("asset_type") == "MUTUAL_FUND"
    }
    assert home_units == {"00123": 100.0}
    assert retirement_units == {"00123": 10.0, "00900": 3.0}

    suggestions = api_client.get(URL, {"scheme_code": "120503", "portfolio_id": retirement.id})
    assert [
        (row["folio_number"], row["same_portfolio"]) for row in suggestions.data["results"]
    ] == [("00123", True), ("00900", True), ("00123", False)]


@pytest.mark.django_db
def test_folio_suggestions_do_not_call_the_nav_provider(api_client, legacy_seeded, test_user, monkeypatch):
    from portfolios.seed import ensure_default_portfolio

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
    home = ensure_default_portfolio(test_user)
    assert _buy(api_client, portfolio_id=home.id, folio_number="00123").status_code == 201

    response = api_client.get(URL, {"scheme_code": "120503", "portfolio_id": home.id})
    assert response.status_code == 200
    assert _numbers(response) == ["00123"]
