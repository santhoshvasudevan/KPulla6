# Generated for #169 optional Metric Sheet and Allocation History groups.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("portfolios", "0010_dashboard_pair_refresh"),
    ]

    operations = [
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="metric_sheet_payload",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="allocation_history_payload",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="metric_sheet_coverage",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="allocation_history_coverage",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
    ]
