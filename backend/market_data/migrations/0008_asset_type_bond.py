# Bond listings are an explicit asset type. Classification still requires Debt.

from django.db import migrations, models


_ASSET_TYPES = [
    ("STOCK", "Stock"),
    ("INDEX", "Index"),
    ("ETF", "ETF"),
    ("FX", "FX"),
    ("MUTUAL_FUND", "Mutual fund"),
    ("BOND", "Bond"),
]


class Migration(migrations.Migration):

    dependencies = [
        ("market_data", "0007_mutualfundnavfetchstate"),
    ]

    operations = [
        migrations.AlterField(
            model_name="asset",
            name="asset_type",
            field=models.CharField(choices=_ASSET_TYPES, max_length=16),
        ),
        migrations.AlterField(
            model_name="historicalprice",
            name="asset_type",
            field=models.CharField(
                choices=_ASSET_TYPES, default="STOCK", max_length=16
            ),
        ),
    ]
