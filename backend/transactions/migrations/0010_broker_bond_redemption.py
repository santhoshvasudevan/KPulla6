# Explicit bond retirement and principal pair. Preview stores the decision only.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("portfolios", "0008_contribution_review_guard"),
        ("transactions", "0009_broker_corporate_actions"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="brokertradeimportproposal",
            name="redemption_json",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.CreateModel(
            name="BrokerBondRedemption",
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
                ("quantity", models.DecimalField(decimal_places=8, max_digits=18)),
                (
                    "principal_amount",
                    models.DecimalField(decimal_places=4, max_digits=18),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "portfolio",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="broker_bond_redemptions",
                        to="portfolios.portfolio",
                    ),
                ),
                (
                    "principal_component",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="principal_bond_redemption",
                        to="transactions.brokerimportcomponent",
                    ),
                ),
                (
                    "retirement_component",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="retirement_bond_redemption",
                        to="transactions.brokerimportcomponent",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="broker_bond_redemptions",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "broker_bond_redemptions",
            },
        ),
    ]
