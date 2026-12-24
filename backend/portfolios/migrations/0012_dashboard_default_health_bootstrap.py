# Generated for #170 default saved health/net-contributions groups and bootstrap.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("portfolios", "0011_dashboard_pair_report_groups"),
    ]

    operations = [
        migrations.AddField(
            model_name="dashboardvaluationpairset",
            name="serving_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="net_contributions_payload",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="reconciliation_payload",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="transaction_review_payload",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="net_contributions_coverage",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="reconciliation_coverage",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="transaction_review_coverage",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.CreateModel(
            name="DashboardBootstrapCursor",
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
                (
                    "name",
                    models.CharField(default="saved_default", max_length=64, unique=True),
                ),
                ("last_user_id", models.PositiveIntegerField(default=0)),
                ("processed", models.PositiveIntegerField(default=0)),
                ("last_status", models.CharField(blank=True, default="", max_length=32)),
                ("last_error", models.TextField(blank=True, default="")),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "dashboard_bootstrap_cursors",
            },
        ),
    ]
