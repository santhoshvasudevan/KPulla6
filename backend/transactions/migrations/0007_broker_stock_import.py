import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("market_data", "0007_mutualfundnavfetchstate"),
        ("transactions", "0006_mutualfundtransactiondetail_nav_provenance"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="transaction",
            name="trade_tax",
            field=models.DecimalField(
                blank=True, decimal_places=4, max_digits=18, null=True
            ),
        ),
        migrations.CreateModel(
            name="SecurityListingMapping",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("isin", models.CharField(max_length=12)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "asset",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="security_listing_mappings",
                        to="market_data.asset",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="security_listing_mappings",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "security_listing_mappings",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user", "isin", "asset"),
                        name="uq_security_listing_user_isin_asset",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="BrokerTradeImportProposal",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("revision", models.PositiveIntegerField(default=1)),
                ("file_sha256", models.CharField(max_length=64)),
                ("history_digest", models.CharField(max_length=64)),
                ("plan_digest", models.CharField(max_length=64)),
                ("source_text", models.TextField()),
                ("selections_json", models.JSONField(blank=True, default=list)),
                ("plan_json", models.JSONField(blank=True, default=list)),
                (
                    "status",
                    models.CharField(
                        choices=[("OPEN", "Open"), ("APPLIED", "Applied")],
                        default="OPEN",
                        max_length=16,
                    ),
                ),
                ("result_json", models.JSONField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("applied_at", models.DateTimeField(blank=True, null=True)),
                (
                    "portfolio",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="broker_trade_import_proposals",
                        to="portfolios.portfolio",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="broker_trade_import_proposals",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "broker_trade_import_proposals",
            },
        ),
        migrations.CreateModel(
            name="BrokerImportComponent",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("provider_reference", models.CharField(max_length=128)),
                ("component_role", models.CharField(max_length=32)),
                ("content_digest", models.CharField(max_length=64)),
                ("source_row", models.PositiveIntegerField()),
                ("source_line", models.TextField()),
                ("normalized_json", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "portfolio",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="broker_import_components",
                        to="portfolios.portfolio",
                    ),
                ),
                (
                    "proposal",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="components",
                        to="transactions.brokertradeimportproposal",
                    ),
                ),
                (
                    "transaction",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="broker_import_components",
                        to="transactions.transaction",
                    ),
                ),
            ],
            options={
                "db_table": "broker_import_components",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("portfolio", "provider_reference", "component_role"),
                        name="uq_broker_import_component_identity",
                    )
                ],
            },
        ),
    ]
