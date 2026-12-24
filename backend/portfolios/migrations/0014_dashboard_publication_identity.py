# Additive identity provenance for saved Dashboard publications and linked ranges.
# Legacy rows stay unproven and cannot authorize a changed-date patch.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("portfolios", "0013_dashboard_linked_ranges"),
    ]

    operations = [
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="owner_id",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="scope_kind",
            field=models.CharField(blank=True, default="", max_length=16),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="portfolio_id",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="membership_key",
            field=models.CharField(blank=True, default="", max_length=512),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="display_currency",
            field=models.CharField(blank=True, default="", max_length=3),
        ),
        migrations.AddField(
            model_name="dashboardvaluationpairpublication",
            name="identity_proven",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="dashboardlinkedrangeresult",
            name="owner_id",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dashboardlinkedrangeresult",
            name="scope_kind",
            field=models.CharField(blank=True, default="", max_length=16),
        ),
        migrations.AddField(
            model_name="dashboardlinkedrangeresult",
            name="portfolio_id",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dashboardlinkedrangeresult",
            name="membership_key",
            field=models.CharField(blank=True, default="", max_length=512),
        ),
        migrations.AddField(
            model_name="dashboardlinkedrangeresult",
            name="display_currency",
            field=models.CharField(blank=True, default="", max_length=3),
        ),
        migrations.AddField(
            model_name="dashboardlinkedrangeresult",
            name="identity_proven",
            field=models.BooleanField(default=False),
        ),
    ]
