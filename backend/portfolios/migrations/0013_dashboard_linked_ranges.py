# Generated for #171 saved linked Value History and Metric Sheet ranges.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("portfolios", "0012_dashboard_default_health_bootstrap"),
    ]

    operations = [
        migrations.CreateModel(
            name="DashboardLinkedRangeResult",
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
                ("range_code", models.CharField(max_length=8)),
                ("valuation_date", models.DateField()),
                ("range_start", models.DateField()),
                ("range_end", models.DateField()),
                ("payload_format", models.PositiveSmallIntegerField(default=1)),
                ("performance_payload", models.JSONField(blank=True, null=True)),
                ("metric_sheet_payload", models.JSONField(blank=True, null=True)),
                (
                    "performance_coverage",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "metric_sheet_coverage",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                ("covered_generation", models.PositiveIntegerField(default=0)),
                (
                    "covered_fingerprint",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "uncovered_digest",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "publication",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="linked_ranges",
                        to="portfolios.dashboardvaluationpairpublication",
                    ),
                ),
            ],
            options={
                "db_table": "dashboard_linked_range_results",
            },
        ),
        migrations.AddConstraint(
            model_name="dashboardlinkedrangeresult",
            constraint=models.UniqueConstraint(
                fields=("publication", "range_code"),
                name="uniq_dashboard_linked_range",
            ),
        ),
        migrations.AddConstraint(
            model_name="dashboardlinkedrangeresult",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    range_code__in=["7D", "30D", "YTD", "3Y", "5Y", "ALL"]
                ),
                name="dashboard_linked_range_code",
            ),
        ),
        migrations.AddIndex(
            model_name="dashboardlinkedrangeresult",
            index=models.Index(
                fields=["publication", "range_code"],
                name="dashboard_linked_range_idx",
            ),
        ),
    ]
