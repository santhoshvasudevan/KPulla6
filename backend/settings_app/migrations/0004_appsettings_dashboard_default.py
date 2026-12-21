import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("portfolios", "0008_contribution_review_guard"),
        ("settings_app", "0003_reset_settings_id_sequence"),
    ]

    operations = [
        migrations.AddField(
            model_name="appsettings",
            name="dashboard_default_scope",
            field=models.CharField(
                choices=[("all", "All Portfolios"), ("portfolio", "Portfolio")],
                default="all",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="appsettings",
            name="dashboard_default_portfolio",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="dashboard_default_for_settings",
                to="portfolios.portfolio",
            ),
        ),
    ]
