from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("transactions", "0011_statement_correction"),
    ]

    operations = [
        migrations.AddField(
            model_name="mutualfundtransactiondetail",
            name="statement_nav",
            field=models.DecimalField(
                blank=True, decimal_places=6, max_digits=18, null=True
            ),
        ),
        migrations.AddField(
            model_name="mutualfundtransactiondetail",
            name="amount_difference_class",
            field=models.CharField(blank=True, default="", max_length=16),
        ),
    ]
