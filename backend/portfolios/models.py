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


class DashboardValuationPairSet(models.Model):
    """One active saved Summary + default 1Y Value History identity per owner.

    Derived storage only. Source ledgers remain authoritative. Writer coverage
    is incomplete, so a stored row is current only when fingerprints match.
    """

    SCOPE_ALL = "all_active"
    SCOPE_SINGLE = "single"
    SCOPE_CHOICES = (
        (SCOPE_ALL, "All Portfolios"),
        (SCOPE_SINGLE, "Single Portfolio"),
    )

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="dashboard_valuation_pair_set",
    )
    scope_kind = models.CharField(max_length=16, choices=SCOPE_CHOICES)
    portfolio_id = models.PositiveIntegerField(null=True, blank=True)
    membership_key = models.CharField(max_length=512)
    display_currency = models.CharField(max_length=3)
    metric = models.CharField(max_length=32, default="value")
    range_code = models.CharField(max_length=8, default="1Y")
    benchmark = models.CharField(max_length=64, blank=True, default="")
    payload_format = models.PositiveSmallIntegerField(default=1)
    current_version = models.PositiveIntegerField(default=0)
    serving_enabled = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "dashboard_valuation_pair_sets"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(metric="value"),
                name="dashboard_pair_metric_value",
            ),
            models.CheckConstraint(
                condition=models.Q(range_code="1Y"),
                name="dashboard_pair_range_1y",
            ),
            models.CheckConstraint(
                condition=models.Q(benchmark=""),
                name="dashboard_pair_no_benchmark",
            ),
        ]


class DashboardValuationPairPublication(models.Model):
    """Immutable publication of both named results at one monotonic version."""

    pair_set = models.ForeignKey(
        DashboardValuationPairSet,
        on_delete=models.CASCADE,
        related_name="publications",
    )
    version = models.PositiveIntegerField()
    valuation_date = models.DateField()
    range_start = models.DateField()
    range_end = models.DateField()
    payload_format = models.PositiveSmallIntegerField(default=1)
    summary_payload = models.JSONField(null=True, blank=True)
    performance_payload = models.JSONField(null=True, blank=True)
    metric_sheet_payload = models.JSONField(null=True, blank=True)
    allocation_history_payload = models.JSONField(null=True, blank=True)
    metric_sheet_coverage = models.CharField(max_length=64, blank=True, default="")
    allocation_history_coverage = models.CharField(max_length=64, blank=True, default="")
    net_contributions_payload = models.JSONField(null=True, blank=True)
    reconciliation_payload = models.JSONField(null=True, blank=True)
    transaction_review_payload = models.JSONField(null=True, blank=True)
    net_contributions_coverage = models.CharField(max_length=64, blank=True, default="")
    reconciliation_coverage = models.CharField(max_length=64, blank=True, default="")
    transaction_review_coverage = models.CharField(max_length=64, blank=True, default="")
    covered_generation = models.PositiveIntegerField(default=0)
    covered_fingerprint = models.CharField(max_length=64, blank=True, default="")
    uncovered_digest = models.CharField(max_length=64, blank=True, default="")
    owner_id = models.PositiveIntegerField(null=True, blank=True)
    scope_kind = models.CharField(max_length=16, blank=True, default="")
    portfolio_id = models.PositiveIntegerField(null=True, blank=True)
    membership_key = models.CharField(max_length=512, blank=True, default="")
    display_currency = models.CharField(max_length=3, blank=True, default="")
    identity_proven = models.BooleanField(default=False)
    published_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "dashboard_valuation_pair_publications"
        constraints = [
            models.UniqueConstraint(
                fields=["pair_set", "version"],
                name="uniq_dashboard_pair_set_version",
            ),
        ]
        indexes = [
            models.Index(fields=["pair_set", "version"]),
        ]


class DashboardLinkedRangeResult(models.Model):
    """Prepared Value History and Metric Sheet for one non-default linked range.

    Bound to an immutable publication version. Default 1Y stays on the
    publication itself. A missing range does not invalidate the default pair.
    """

    LINKED_RANGE_CODES = ("7D", "30D", "YTD", "3Y", "5Y", "ALL")

    publication = models.ForeignKey(
        DashboardValuationPairPublication,
        on_delete=models.CASCADE,
        related_name="linked_ranges",
    )
    range_code = models.CharField(max_length=8)
    valuation_date = models.DateField()
    range_start = models.DateField()
    range_end = models.DateField()
    payload_format = models.PositiveSmallIntegerField(default=1)
    performance_payload = models.JSONField(null=True, blank=True)
    metric_sheet_payload = models.JSONField(null=True, blank=True)
    performance_coverage = models.CharField(max_length=64, blank=True, default="")
    metric_sheet_coverage = models.CharField(max_length=64, blank=True, default="")
    covered_generation = models.PositiveIntegerField(default=0)
    covered_fingerprint = models.CharField(max_length=64, blank=True, default="")
    uncovered_digest = models.CharField(max_length=64, blank=True, default="")
    owner_id = models.PositiveIntegerField(null=True, blank=True)
    scope_kind = models.CharField(max_length=16, blank=True, default="")
    portfolio_id = models.PositiveIntegerField(null=True, blank=True)
    membership_key = models.CharField(max_length=512, blank=True, default="")
    display_currency = models.CharField(max_length=3, blank=True, default="")
    identity_proven = models.BooleanField(default=False)

    class Meta:
        db_table = "dashboard_linked_range_results"
        constraints = [
            models.UniqueConstraint(
                fields=["publication", "range_code"],
                name="uniq_dashboard_linked_range",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    range_code__in=["7D", "30D", "YTD", "3Y", "5Y", "ALL"]
                ),
                name="dashboard_linked_range_code",
            ),
        ]
        indexes = [
            models.Index(
                fields=["publication", "range_code"],
                name="dashboard_linked_range_idx",
            ),
        ]


class DashboardSourceRevision(models.Model):
    """Owner-scoped covered-writer generation for the saved valuation pair."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="dashboard_source_revision",
    )
    covered_generation = models.PositiveIntegerField(default=0)
    published_generation = models.PositiveIntegerField(default=0)
    covered_fingerprint = models.CharField(max_length=64, blank=True, default="")
    uncovered_digest = models.CharField(max_length=64, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "dashboard_source_revisions"


class DashboardBootstrapCursor(models.Model):
    """Resumable derive-only bootstrap cursor. Never a source-ledger write."""

    name = models.CharField(max_length=64, unique=True, default="saved_default")
    last_user_id = models.PositiveIntegerField(default=0)
    processed = models.PositiveIntegerField(default=0)
    last_status = models.CharField(max_length=32, blank=True, default="")
    last_error = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "dashboard_bootstrap_cursors"


class DashboardRefreshWork(models.Model):
    """At most one durable refresh target per saved pair set."""

    STATUS_PENDING = "pending"
    STATUS_CLAIMED = "claimed"
    STATUS_FAILED = "failed"
    STATUS_IDLE = "idle"
    STATUS_CHOICES = (
        (STATUS_PENDING, "Pending"),
        (STATUS_CLAIMED, "Claimed"),
        (STATUS_FAILED, "Failed"),
        (STATUS_IDLE, "Idle"),
    )

    pair_set = models.OneToOneField(
        DashboardValuationPairSet,
        on_delete=models.CASCADE,
        related_name="refresh_work",
    )
    generation = models.PositiveIntegerField(default=0)
    earliest_dirty_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_IDLE)
    lease_token = models.CharField(max_length=36, blank=True, default="")
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    retry_count = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "dashboard_refresh_work"
        indexes = [
            models.Index(
                fields=["status", "lease_expires_at"],
                name="dashboard_r_status_lease_idx",
            ),
        ]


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
