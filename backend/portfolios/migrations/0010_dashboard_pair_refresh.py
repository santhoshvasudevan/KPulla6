# Generated for #168 saved pair refresh.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("portfolios", "0009_dashboard_valuation_pair"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="covered_generation",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="covered_fingerprint",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="uncovered_digest",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.CreateModel(
            name="DashboardSourceRevision",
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
                ("covered_generation", models.PositiveIntegerField(default=0)),
                ("published_generation", models.PositiveIntegerField(default=0)),
                (
                    "covered_fingerprint",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "uncovered_digest",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "user",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="dashboard_source_revision",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "dashboard_source_revisions",
            },
        ),
        migrations.CreateModel(
            name="DashboardRefreshWork",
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
                ("generation", models.PositiveIntegerField(default=0)),
                ("earliest_dirty_date", models.DateField(blank=True, null=True)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("claimed", "Claimed"),
                            ("failed", "Failed"),
                            ("idle", "Idle"),
                        ],
                        default="idle",
                        max_length=16,
                    ),
                ),
                ("lease_token", models.CharField(blank=True, default="", max_length=36)),
                ("lease_expires_at", models.DateTimeField(blank=True, null=True)),
                ("retry_count", models.PositiveSmallIntegerField(default=0)),
                ("last_error", models.TextField(blank=True, default="")),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "pair_set",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="refresh_work",
                        to="portfolios.dashboardvaluationpairset",
                    ),
                ),
            ],
            options={
                "db_table": "dashboard_refresh_work",
            },
        ),
        migrations.AddIndex(
            model_name="dashboardrefreshwork",
            index=models.Index(
                fields=["status", "lease_expires_at"],
                name="dashboard_r_status_lease_idx",
            ),
        ),
    ]
