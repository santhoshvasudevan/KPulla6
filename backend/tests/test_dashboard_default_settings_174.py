import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from rest_framework.test import APIClient

from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from settings_app.models import AppSettings
from settings_app.seed import ensure_app_settings


def _settings_payload(**overrides):
    payload = {
        "tax_rate_percentage": 0.0,
        "display_currency": "EUR",
        "dashboard_default_scope": "all",
        "dashboard_default_portfolio_id": None,
    }
    payload.update(overrides)
    return payload


@pytest.mark.django_db
def test_get_settings_defaults_dashboard_preference_to_all_portfolios(api_client, seeded):
    response = api_client.get("/api/v1/settings")
    assert response.status_code == 200
    assert response.json() == _settings_payload()


@pytest.mark.django_db
def test_put_saves_owned_active_portfolio_as_dashboard_default(api_client, seeded, test_user):
    owned = Portfolio.objects.create(
        user=test_user, name="Growth", base_currency="USD", is_active=True
    )
    response = api_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": owned.id,
        },
        format="json",
    )
    assert response.status_code == 200
    assert response.json()["dashboard_default_scope"] == "portfolio"
    assert response.json()["dashboard_default_portfolio_id"] == owned.id
    settings = AppSettings.objects.get(user=test_user)
    assert settings.dashboard_default_scope == "portfolio"
    assert settings.dashboard_default_portfolio_id == owned.id


@pytest.mark.django_db
def test_put_saves_explicit_all_portfolios_dashboard_default(api_client, seeded, test_user):
    owned = ensure_default_portfolio(test_user)
    api_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": owned.id,
        },
        format="json",
    )
    response = api_client.put(
        "/api/v1/settings",
        {"dashboard_default_scope": "all"},
        format="json",
    )
    assert response.status_code == 200
    assert response.json()["dashboard_default_scope"] == "all"
    assert response.json()["dashboard_default_portfolio_id"] is None
    settings = AppSettings.objects.get(user=test_user)
    assert settings.dashboard_default_scope == "all"
    assert settings.dashboard_default_portfolio_id is None


@pytest.mark.django_db
def test_put_omitted_dashboard_fields_preserve_saved_default(api_client, seeded, test_user):
    owned = Portfolio.objects.create(
        user=test_user, name="Income", base_currency="EUR", is_active=True
    )
    api_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": owned.id,
        },
        format="json",
    )
    response = api_client.put(
        "/api/v1/settings",
        {"display_currency": "USD", "tax_rate_percentage": 12.5},
        format="json",
    )
    assert response.status_code == 200
    data = response.json()
    assert data["display_currency"] == "USD"
    assert data["tax_rate_percentage"] == 12.5
    assert data["dashboard_default_scope"] == "portfolio"
    assert data["dashboard_default_portfolio_id"] == owned.id


@pytest.mark.django_db
def test_put_rejects_other_owner_portfolio_without_changing_preference(
    api_client, seeded, test_user, other_user
):
    owned = Portfolio.objects.create(
        user=test_user, name="Mine", base_currency="EUR", is_active=True
    )
    foreign = Portfolio.objects.create(
        user=other_user, name="Secret Other Book", base_currency="INR", is_active=True
    )
    api_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": owned.id,
        },
        format="json",
    )
    response = api_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": foreign.id,
        },
        format="json",
    )
    assert response.status_code == 404
    body = response.json()
    assert "Secret Other Book" not in str(body)
    assert str(foreign.id) not in str(body.get("detail", ""))
    settings = AppSettings.objects.get(user=test_user)
    assert settings.dashboard_default_portfolio_id == owned.id


@pytest.mark.django_db
def test_put_rejects_missing_and_inactive_portfolios_without_changing_preference(
    api_client, seeded, test_user
):
    owned = Portfolio.objects.create(
        user=test_user, name="Keep", base_currency="EUR", is_active=True
    )
    inactive = Portfolio.objects.create(
        user=test_user, name="Closed", base_currency="EUR", is_active=False
    )
    api_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": owned.id,
        },
        format="json",
    )

    missing = api_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": 999999,
        },
        format="json",
    )
    assert missing.status_code == 404
    inactive_response = api_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": inactive.id,
        },
        format="json",
    )
    assert inactive_response.status_code == 404
    settings = AppSettings.objects.get(user=test_user)
    assert settings.dashboard_default_portfolio_id == owned.id


@pytest.mark.django_db
def test_get_falls_back_to_all_when_saved_portfolio_becomes_inactive(
    api_client, seeded, test_user
):
    owned = Portfolio.objects.create(
        user=test_user, name="Later Closed", base_currency="EUR", is_active=True
    )
    api_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": owned.id,
        },
        format="json",
    )
    owned.is_active = False
    owned.save(update_fields=["is_active"])

    response = api_client.get("/api/v1/settings")
    assert response.status_code == 200
    data = response.json()
    assert data["dashboard_default_scope"] == "all"
    assert data["dashboard_default_portfolio_id"] is None
    assert owned.id not in data.values()
    stored = AppSettings.objects.get(user=test_user)
    assert stored.dashboard_default_portfolio_id == owned.id


@pytest.mark.django_db
def test_settings_are_isolated_per_authenticated_user(seeded, test_user, other_user):
    owned = Portfolio.objects.create(
        user=test_user, name="Owner Book", base_currency="EUR", is_active=True
    )
    ensure_default_portfolio(other_user)
    ensure_app_settings(other_user)

    owner_client = APIClient()
    owner_client.force_authenticate(user=test_user)
    owner_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": owned.id,
        },
        format="json",
    )

    other_client = APIClient()
    other_client.force_authenticate(user=other_user)
    other_get = other_client.get("/api/v1/settings")
    assert other_get.status_code == 200
    assert other_get.json()["dashboard_default_scope"] == "all"
    assert other_get.json()["dashboard_default_portfolio_id"] is None

    owner_get = owner_client.get("/api/v1/settings")
    assert owner_get.json()["dashboard_default_portfolio_id"] == owned.id


@pytest.mark.django_db(transaction=True)
def test_dashboard_default_migration_preserves_existing_settings_rows():
    assert connection.vendor == "sqlite"
    db_name = str(connection.settings_dict["NAME"])
    assert db_name == ":memory:" or "memory" in db_name

    executor = MigrationExecutor(connection)
    executor.migrate([("settings_app", "0003_reset_settings_id_sequence")])
    old_apps = executor.loader.project_state(
        [("settings_app", "0003_reset_settings_id_sequence")]
    ).apps
    User = old_apps.get_model("auth", "User")
    OldSettings = old_apps.get_model("settings_app", "AppSettings")
    user = User.objects.create(username="mig174", email="mig174@example.com")
    OldSettings.objects.create(
        user=user,
        tax_rate_percentage="11.00",
        display_currency="INR",
    )

    executor.loader.build_graph()
    executor.migrate([("settings_app", "0004_appsettings_dashboard_default")])
    new_apps = executor.loader.project_state(
        [("settings_app", "0004_appsettings_dashboard_default")]
    ).apps
    NewSettings = new_apps.get_model("settings_app", "AppSettings")
    row = NewSettings.objects.get(user_id=user.id)
    assert str(row.tax_rate_percentage) == "11.00"
    assert row.display_currency == "INR"
    assert row.dashboard_default_scope == "all"
    assert row.dashboard_default_portfolio_id is None

    executor.loader.build_graph()
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db
def test_put_requires_explicit_scope_when_portfolio_id_is_supplied(
    api_client, seeded, test_user
):
    owned = Portfolio.objects.create(
        user=test_user, name="Growth", base_currency="USD", is_active=True
    )
    response = api_client.put(
        "/api/v1/settings",
        {"dashboard_default_portfolio_id": owned.id},
        format="json",
    )
    assert response.status_code == 400
    settings = AppSettings.objects.get(user=test_user)
    assert settings.dashboard_default_scope == "all"
    assert settings.dashboard_default_portfolio_id is None


@pytest.mark.django_db
def test_put_rejects_malformed_dashboard_default_combinations_without_partial_write(
    api_client, seeded, test_user
):
    owned = Portfolio.objects.create(
        user=test_user, name="Keep", base_currency="EUR", is_active=True
    )
    api_client.put(
        "/api/v1/settings",
        {
            "tax_rate_percentage": 8.0,
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": owned.id,
        },
        format="json",
    )
    missing_id = api_client.put(
        "/api/v1/settings",
        {"tax_rate_percentage": 22.0, "dashboard_default_scope": "portfolio"},
        format="json",
    )
    assert missing_id.status_code == 400
    all_with_id = api_client.put(
        "/api/v1/settings",
        {
            "tax_rate_percentage": 22.0,
            "dashboard_default_scope": "all",
            "dashboard_default_portfolio_id": owned.id,
        },
        format="json",
    )
    assert all_with_id.status_code == 400
    settings = AppSettings.objects.get(user=test_user)
    assert float(settings.tax_rate_percentage) == 8.0
    assert settings.dashboard_default_portfolio_id == owned.id


@pytest.mark.django_db
def test_partial_update_from_stale_snapshot_preserves_omitted_dashboard_default(
    api_client, seeded, test_user, monkeypatch
):
    first = Portfolio.objects.create(
        user=test_user, name="First", base_currency="EUR", is_active=True
    )
    second = Portfolio.objects.create(
        user=test_user, name="Second", base_currency="USD", is_active=True
    )
    api_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": first.id,
        },
        format="json",
    )
    stale = AppSettings.objects.get(user=test_user)
    api_client.put(
        "/api/v1/settings",
        {
            "dashboard_default_scope": "portfolio",
            "dashboard_default_portfolio_id": second.id,
        },
        format="json",
    )
    monkeypatch.setattr("settings_app.services.get_settings", lambda user: stale)

    response = api_client.put(
        "/api/v1/settings",
        {"display_currency": "USD", "tax_rate_percentage": 12.5},
        format="json",
    )
    assert response.status_code == 200
    data = response.json()
    assert data["display_currency"] == "USD"
    assert data["tax_rate_percentage"] == 12.5
    assert data["dashboard_default_scope"] == "portfolio"
    assert data["dashboard_default_portfolio_id"] == second.id
    stored = AppSettings.objects.get(user=test_user)
    assert stored.display_currency == "USD"
    assert stored.dashboard_default_scope == "portfolio"
    assert stored.dashboard_default_portfolio_id == second.id
