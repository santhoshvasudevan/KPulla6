import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("cash", "0005_broker_savings_transfer"),
        ("debt", "0016_savings_statement_import"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="savingsstatementbrokerlink",
            name="savings_statement_link_one_target",
        ),
        migrations.AlterField(
            model_name="savingsstatementbrokerlink",
            name="broker_ledger_entry",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="savings_statement_links",
                to="cash.cashledgerentry",
            ),
        ),
        migrations.AddConstraint(
            model_name="savingsstatementbrokerlink",
            constraint=models.UniqueConstraint(
                fields=["broker_ledger_entry"],
                name="savings_statement_link_entry_uniq",
            ),
        ),
        migrations.AddConstraint(
            model_name="savingsstatementbrokerlink",
            constraint=models.UniqueConstraint(
                condition=models.Q(broker_savings_transfer__isnull=False),
                fields=["broker_savings_transfer"],
                name="savings_statement_link_transfer_uniq",
            ),
        ),
    ]
