import os
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from market_data.models import Asset, AssetType, HistoricalPrice
from market_data.seed import ensure_benchmark_indices
from portfolios.models import Portfolio
from portfolios.seed import assert_no_virtual_portfolio_rows, ensure_default_portfolio
from settings_app.seed import ensure_app_settings
from transactions.models import Transaction, TransactionType

STAGING_USERNAME = "staging"
STAGING_EMAIL = "staging@example.invalid"
STAGING_PORTFOLIO_NAME = "Staging Review"
STAGING_DB_NAME = "kpulla6_staging"
STAGING_DB_USER = "kpulla6_staging"
STAGING_DB_HOSTS = {"127.0.0.1", "localhost"}
STAGING_DB_PORT = "55486"
STAGING_MARKER = "kpulla6:#186:staging"


def assert_staging_write_target(conn) -> None:
    if os.environ.get("KPULLA6_STAGING", "").strip() != "1":
        raise CommandError("seed_staging_data is available only in Staging mode.")

    vendor = getattr(conn, "vendor", "")
    if vendor == "sqlite":
        if os.environ.get("DJANGO_TEST_USE_SQLITE", "").strip() != "1":
            raise CommandError("seed_staging_data refused: SQLite is allowed only for deliberate tests.")
        return

    if vendor != "postgresql":
        raise CommandError("seed_staging_data refused: database is not the Staging target.")

    settings = getattr(conn, "settings_dict", {}) or {}
    host = str(settings.get("HOST") or "").strip()
    port = str(settings.get("PORT") or "").strip()
    name = str(settings.get("NAME") or "").strip()
    user = str(settings.get("USER") or "").strip()
    if (
        name != STAGING_DB_NAME
        or user != STAGING_DB_USER
        or host not in STAGING_DB_HOSTS
        or port != STAGING_DB_PORT
    ):
        raise CommandError("seed_staging_data refused: database is not the Staging target.")

    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT current_database(), current_user, "
                "COALESCE(shobj_description(oid, 'pg_database'), '') "
                "FROM pg_database WHERE datname = current_database()"
            )
            row = cursor.fetchone()
    except Exception:
        raise CommandError("seed_staging_data refused: staging database identity is unverified.") from None

    if not row or row[0] != STAGING_DB_NAME or row[1] != STAGING_DB_USER or row[2] != STAGING_MARKER:
        raise CommandError("seed_staging_data refused: staging database marker is unverified.")


class Command(BaseCommand):
    help = "Seed a synthetic Staging review account and portfolio. Staging only."

    def handle(self, *args, **options):
        assert_staging_write_target(connection)

        password = os.environ.get("KPULLA6_STAGING_LOGIN_PASSWORD", "")
        User = get_user_model()
        with transaction.atomic():
            user = User.objects.filter(username=STAGING_USERNAME).first()
            if user is None:
                if not password:
                    raise CommandError("Staging login password is required.")
                user = User.objects.create_user(
                    username=STAGING_USERNAME,
                    email=STAGING_EMAIL,
                    password=password,
                )
            elif user.email != STAGING_EMAIL:
                user.email = STAGING_EMAIL
                user.save(update_fields=["email"])

            ensure_default_portfolio(user)
            ensure_app_settings(user)
            ensure_benchmark_indices()
            assert_no_virtual_portfolio_rows()

            portfolio, _ = Portfolio.objects.get_or_create(
                user=user,
                name=STAGING_PORTFOLIO_NAME,
                defaults={
                    "base_currency": "EUR",
                    "is_default": False,
                    "is_active": True,
                    "cash_aware_enabled": False,
                },
            )

            asset, _ = Asset.objects.get_or_create(
                asset_type=AssetType.STOCK,
                symbol="AAPL",
                defaults={
                    "display_name": "Apple Inc.",
                    "currency": "EUR",
                    "primary_asset_class": "EQUITY",
                },
            )
            HistoricalPrice.objects.get_or_create(
                asset_symbol="AAPL",
                asset_type=AssetType.STOCK,
                date=date(2026, 12, 24),
                defaults={
                    "close_price": Decimal("110.00"),
                    "currency": "EUR",
                    "source": "staging-synthetic",
                    "asset": asset,
                },
            )
            if not Transaction.objects.filter(
                portfolio=portfolio,
                asset_symbol="AAPL",
                type=TransactionType.BUY,
            ).exists():
                Transaction.objects.create(
                    portfolio=portfolio,
                    asset_symbol="AAPL",
                    date=date(2026, 12, 1),
                    type=TransactionType.BUY,
                    quantity=Decimal("2"),
                    price_per_share=Decimal("100.00"),
                    currency="EUR",
                    fees=Decimal("0"),
                )

        self.stdout.write(
            self.style.SUCCESS(
                "Staging seed complete: user=staging, portfolio=Staging Review, holding=AAPL"
            )
        )
