import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("cash", "0005_broker_savings_transfer"),
        ("debt", "0015_fd_pending_payout"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name="cashmovement",
            name="movement_type",
            field=models.CharField(
                choices=[
                    ("OPENING_BALANCE", "Opening balance"),
                    ("MANUAL_DEPOSIT", "Manual deposit"),
                    ("MANUAL_WITHDRAWAL", "Manual withdrawal"),
                    ("FD_OPENING", "Fixed deposit opening"),
                    ("FD_OPENING_REVERSAL", "Fixed deposit opening reversal"),
                    ("FD_INTEREST", "Fixed deposit interest"),
                    ("FD_INTEREST_REVERSAL", "Fixed deposit interest reversal"),
                    ("REVERSAL", "Reversal"),
                    ("FD_MATURITY_PRINCIPAL", "Fixed deposit maturity principal"),
                    ("FD_MATURITY_INTEREST", "Fixed deposit maturity interest"),
                    ("FD_CLOSURE_PRINCIPAL", "Fixed deposit closure principal"),
                    ("FD_CLOSURE_INTEREST", "Fixed deposit closure interest"),
                    ("TRANSFER_IN", "Transfer in"),
                    ("TRANSFER_OUT", "Transfer out"),
                    ("ADJUSTMENT", "Adjustment"),
                    ("SAVINGS_DEPOSIT", "Savings statement deposit"),
                    ("SAVINGS_WITHDRAWAL", "Savings statement withdrawal"),
                    ("SAVINGS_INTEREST", "Savings statement interest"),
                    ("SAVINGS_MOVEMENT", "Savings statement movement"),
                ],
                max_length=32,
            ),
        ),
        migrations.CreateModel(
            name="SavingsStatementProposal",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("currency", models.CharField(max_length=3)),
                ("revision", models.PositiveIntegerField(default=1)),
                ("file_sha256", models.CharField(max_length=64)),
                ("history_digest", models.CharField(max_length=64)),
                ("plan_digest", models.CharField(max_length=64)),
                ("source_text", models.TextField()),
                ("decisions_json", models.JSONField(blank=True, default=list)),
                ("plan_json", models.JSONField(blank=True, default=list)),
                ("status", models.CharField(choices=[("OPEN", "Open"), ("APPLIED", "Applied")], default="OPEN", max_length=16)),
                ("result_json", models.JSONField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("applied_at", models.DateTimeField(blank=True, null=True)),
                ("bank_account", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="savings_statement_proposals", to="debt.bankaccount")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="savings_statement_proposals", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "savings_statement_proposals"},
        ),
        migrations.CreateModel(
            name="SavingsStatementObservation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_row", models.PositiveIntegerField()),
                ("source_line", models.TextField()),
                ("statement_type", models.CharField(max_length=64)),
                ("normalized_type", models.CharField(max_length=32)),
                ("movement_date", models.DateField()),
                ("signed_amount", models.DecimalField(decimal_places=4, max_digits=18)),
                ("currency", models.CharField(max_length=3)),
                ("occurrence_index", models.PositiveIntegerField()),
                ("posted", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("bank_account", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="savings_statement_observations", to="debt.bankaccount")),
                ("movement", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="savings_statement_observations", to="debt.cashmovement")),
                ("proposal", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="observations", to="debt.savingsstatementproposal")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="savings_statement_observations", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "savings_statement_observations"},
        ),
        migrations.AddIndex(
            model_name="savingsstatementobservation",
            index=models.Index(fields=["bank_account", "movement_date", "normalized_type"], name="savings_obs_account_key_idx"),
        ),
        migrations.AddConstraint(
            model_name="savingsstatementobservation",
            constraint=models.UniqueConstraint(fields=["proposal", "source_row"], name="savings_obs_proposal_row_uniq"),
        ),
        migrations.CreateModel(
            name="SavingsStatementBrokerLink",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("broker_ledger_entry", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="savings_statement_links", to="cash.cashledgerentry")),
                ("broker_savings_transfer", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="savings_statement_links", to="cash.brokersavingstransfer")),
                ("observation", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="broker_link", to="debt.savingsstatementobservation")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="savings_statement_broker_links", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "savings_statement_broker_links"},
        ),
        migrations.AddConstraint(
            model_name="savingsstatementbrokerlink",
            constraint=models.CheckConstraint(
                condition=models.Q(broker_savings_transfer__isnull=False, broker_ledger_entry__isnull=True)
                | models.Q(broker_savings_transfer__isnull=True, broker_ledger_entry__isnull=False),
                name="savings_statement_link_one_target",
            ),
        ),
    ]
