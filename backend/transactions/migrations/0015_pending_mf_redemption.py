import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("cash", "0009_pending_mf_redemption"),
        ("transactions", "0014_pending_mf_completion"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PendingMutualFundRedemption",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("execution_date", models.DateField()),
                ("units", models.DecimalField(decimal_places=8, max_digits=18)),
                ("currency", models.CharField(default="INR", max_length=3)),
                ("settlement", models.CharField(choices=[("AWAITING", "Awaiting payment"), ("RECEIVED", "Payment received")], max_length=16)),
                ("statement_net_receivable", models.DecimalField(blank=True, decimal_places=4, max_digits=18, null=True)),
                ("receipt_amount", models.DecimalField(blank=True, decimal_places=4, max_digits=18, null=True)),
                ("receipt_date", models.DateField(blank=True, null=True)),
                ("verified_nav", models.DecimalField(blank=True, decimal_places=6, max_digits=18, null=True)),
                ("client_request_id", models.CharField(blank=True, max_length=64, null=True)),
                ("receipt_request_id", models.CharField(blank=True, max_length=64, null=True)),
                ("verification_request_id", models.CharField(blank=True, max_length=64, null=True)),
                ("revision", models.PositiveIntegerField(default=1)),
                ("unit_order", models.PositiveBigIntegerField()),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("cash_entry", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="pending_mf_redemption", to="cash.cashledgerentry")),
                ("completed_transaction", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="pending_redemption_completion", to="transactions.transaction")),
                ("folio", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="pending_redemptions", to="transactions.folio")),
                ("portfolio", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="pending_mf_redemptions", to="portfolios.portfolio")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="pending_mf_redemptions", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "db_table": "pending_mutual_fund_redemptions",
            },
        ),
        migrations.CreateModel(
            name="PendingMutualFundRedemptionAudit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(max_length=32)),
                ("detail", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("redemption", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="audits", to="transactions.pendingmutualfundredemption")),
            ],
            options={
                "db_table": "pending_mutual_fund_redemption_audits",
            },
        ),
        migrations.AddIndex(
            model_name="pendingmutualfundredemption",
            index=models.Index(fields=["folio", "completed_transaction"], name="pending_mut_folio_i_idx"),
        ),
        migrations.AddIndex(
            model_name="pendingmutualfundredemptionaudit",
            index=models.Index(fields=["redemption", "created_at"], name="pending_mut_redempt_idx"),
        ),
        migrations.AddConstraint(
            model_name="pendingmutualfundredemption",
            constraint=models.UniqueConstraint(condition=models.Q(("client_request_id__isnull", False)), fields=("user", "client_request_id"), name="uq_pending_mf_redemption_user_request"),
        ),
        migrations.AddConstraint(
            model_name="pendingmutualfundredemption",
            constraint=models.UniqueConstraint(condition=models.Q(("receipt_request_id__isnull", False)), fields=("user", "receipt_request_id"), name="uq_pending_mf_redemption_user_receipt"),
        ),
        migrations.AddConstraint(
            model_name="pendingmutualfundredemption",
            constraint=models.UniqueConstraint(condition=models.Q(("verification_request_id__isnull", False)), fields=("user", "verification_request_id"), name="uq_pending_mf_redemption_user_verification"),
        ),
        migrations.AddConstraint(
            model_name="pendingmutualfundredemption",
            constraint=models.CheckConstraint(condition=models.Q(("units__gt", 0)), name="pending_mf_redemption_units_positive"),
        ),
        migrations.AddConstraint(
            model_name="pendingmutualfundredemption",
            constraint=models.CheckConstraint(condition=models.Q(("statement_net_receivable__isnull", True), ("statement_net_receivable__gt", 0), _connector="OR"), name="pending_mf_redemption_receivable_positive"),
        ),
        migrations.AddConstraint(
            model_name="pendingmutualfundredemption",
            constraint=models.CheckConstraint(condition=models.Q(("receipt_amount__isnull", True), ("receipt_amount__gt", 0), _connector="OR"), name="pending_mf_redemption_receipt_positive"),
        ),
    ]
