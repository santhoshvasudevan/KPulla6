# A service-fee refund increases broker cash. It is not a tax release or a deposit.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("cash", "0006_cashledgerentry_coupon"),
    ]

    operations = [
        migrations.AlterField(
            model_name="cashledgerentry",
            name="entry_type",
            field=models.CharField(
                choices=[
                    ("CASH_DEPOSIT", "Cash deposit"),
                    ("CASH_WITHDRAWAL", "Cash withdrawal"),
                    ("BUY_SETTLEMENT", "Buy settlement"),
                    ("SELL_SETTLEMENT", "Sell settlement"),
                    ("TAX_WITHHELD", "Tax withheld"),
                    ("TAX_RELEASED", "Tax released"),
                    ("DIVIDEND_CASH", "Dividend (cash)"),
                    ("INTEREST", "Interest"),
                    ("COUPON", "Bond coupon"),
                    ("FEE", "Fee"),
                    ("FEE_REFUND", "Fee refund"),
                    ("TAX", "Tax"),
                    ("ADJUSTMENT", "Adjustment"),
                    ("TRANSFER_OUT", "Transfer out"),
                    ("TRANSFER_IN", "Transfer in"),
                    ("FX_CONVERSION_OUT", "FX conversion out"),
                    ("FX_CONVERSION_IN", "FX conversion in"),
                ],
                max_length=32,
            ),
        ),
    ]
