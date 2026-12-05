from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from portfolios.constants import (
    DEFAULT_BASE_CURRENCY,
    VIRTUAL_ALL_PORTFOLIOS_NAME,
)


class Portfolio(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="portfolios",
    )
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, null=True)
    base_currency = models.CharField(max_length=3, default=DEFAULT_BASE_CURRENCY)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    cash_aware_enabled = models.BooleanField(
        default=False,
        help_text=(
            "When true, cash-aware BUY/SELL settlements apply. "
            "DB default false preserves existing rows; new portfolios are "
            "created with true via application services unless explicitly false."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "portfolios"
        indexes = [
            models.Index(fields=["is_active"]),
            models.Index(fields=["name"]),
            models.Index(fields=["is_default"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "is_default"],
                condition=models.Q(is_default=True),
                name="uniq_portfolios_default_per_user",
            ),
        ]

    def clean(self):
        super().clean()
        if self.name == VIRTUAL_ALL_PORTFOLIOS_NAME:
            raise ValidationError(
                {"name": f'"{VIRTUAL_ALL_PORTFOLIOS_NAME}" is virtual and must not be stored.'}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class ContributionCoverageCheckpoint(models.Model):
    ACCOUNT_KIND_CHOICES = (
        ("BROKER", "Broker cash"),
        ("BANK", "Bank cash"),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="contribution_checkpoints",
    )
    portfolio = models.ForeignKey(
        Portfolio,
        on_delete=models.CASCADE,
        related_name="contribution_checkpoints",
        null=True,
        blank=True,
    )
    scope_kind = models.CharField(max_length=16, default="all")
    account_kind = models.CharField(max_length=16, choices=ACCOUNT_KIND_CHOICES, default="BROKER")
    bank_account = models.ForeignKey(
        "debt.BankAccount",
        on_delete=models.CASCADE,
        related_name="contribution_checkpoints",
        null=True,
        blank=True,
    )
    currency = models.CharField(max_length=3)
    opening_date = models.DateField(null=True, blank=True)
    checkpoint_date = models.DateField()
    opening_cash_native = models.DecimalField(max_digits=18, decimal_places=4)
    closing_cash_native = models.DecimalField(max_digits=18, decimal_places=4)
    evidence_reference = models.CharField(max_length=255, blank=True, default="")
    note = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_contribution_checkpoints",
    )
    supersedes = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="successor_checkpoints",
    )
    superseded_by = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="superseded_predecessor",
    )
    superseded_at = models.DateTimeField(null=True, blank=True)
    superseded_by_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="superseded_contribution_checkpoints",
    )
    correction_reason = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "contribution_coverage_checkpoints"
        indexes = [
            models.Index(fields=["user", "scope_kind", "checkpoint_date"]),
            models.Index(fields=["user", "scope_kind", "superseded_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["supersedes"],
                condition=models.Q(supersedes__isnull=False),
                name="uniq_active_checkpoint_supersedes_target",
            ),
        ]


class ContributionEvidenceRecord(models.Model):
    CLASSIFICATION_CHOICES = (
        ("TRANSFER_PAIR", "Transfer pair"),
        ("OPENING_CAPITAL", "Opening capital"),
        ("EXCLUDED_FUNDING", "Excluded funding"),
        ("PROVENANCE_NOTE", "Provenance note"),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="contribution_evidence_records",
    )
    portfolio = models.ForeignKey(
        Portfolio,
        on_delete=models.CASCADE,
        related_name="contribution_evidence_records",
        null=True,
        blank=True,
    )
    scope_kind = models.CharField(max_length=16, default="all")
    classification = models.CharField(max_length=32, choices=CLASSIFICATION_CHOICES)
    source_identity = models.CharField(max_length=128)
    counterpart_identity = models.CharField(max_length=128, blank=True, default="")
    evidence_reference = models.CharField(max_length=255, blank=True, default="")
    note = models.TextField(blank=True, default="")
    is_valid = models.BooleanField(default=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="reviewed_contribution_evidence_records",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "contribution_evidence_records"
        indexes = [models.Index(fields=["user", "scope_kind", "classification"])]


class ContributionReviewGuard(models.Model):
    """Stable per-scope lock row shared by confirmation and source writers.

    Writers and confirmation acquire these rows (with BankAccount → Portfolio →
    Guard lock order) so source commits cannot slip between revision check and
    confirmation write. Empty confirmation tables alone are not a lock.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="contribution_review_guards",
    )
    portfolio = models.ForeignKey(
        Portfolio,
        on_delete=models.CASCADE,
        related_name="contribution_review_guards",
        null=True,
        blank=True,
    )
    scope_kind = models.CharField(max_length=16, default="all")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "contribution_review_guards"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "scope_kind", "portfolio"],
                name="uniq_contribution_review_guard_scope",
            ),
        ]
        indexes = [models.Index(fields=["user", "scope_kind"])]


class ContributionCoverageConfirmation(models.Model):
    STATUS_CHOICES = (
        ("complete_from_inception", "Complete from inception"),
        ("reconciled_since_date", "Reconciled since date"),
        ("needs_review", "Needs review"),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="contribution_coverage_confirmations",
    )
    portfolio = models.ForeignKey(
        Portfolio,
        on_delete=models.CASCADE,
        related_name="contribution_coverage_confirmations",
        null=True,
        blank=True,
    )
    scope_kind = models.CharField(max_length=16, default="all")
    status = models.CharField(max_length=32, choices=STATUS_CHOICES)
    reviewed_revision = models.CharField(max_length=64)
    evidence_summary = models.TextField(blank=True, default="")
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="confirmed_contribution_coverage",
    )
    invalidated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "contribution_coverage_confirmations"
        indexes = [models.Index(fields=["user", "scope_kind", "created_at"])]
