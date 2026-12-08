from django.conf import settings
from django.db import models

from portfolios.constants import DEFAULT_BASE_CURRENCY


class TransactionType(models.TextChoices):
    BUY = "BUY", "Buy"
    SELL = "SELL", "Sell"
    DIVIDEND = "DIVIDEND", "Dividend"
    STOCK_SPLIT = "STOCK_SPLIT", "Stock split"
    SECURITY_DELIVERY = "SECURITY_DELIVERY", "Security delivery"
    SECURITY_RECEIPT = "SECURITY_RECEIPT", "Security receipt"


class NavVerificationStatus(models.TextChoices):
    NOT_VERIFIED = "NOT_VERIFIED", "Not verified"
    VERIFIED = "VERIFIED", "Verified"
    NAV_MISSING = "NAV_MISSING", "NAV missing"
    NAV_MISMATCH = "NAV_MISMATCH", "NAV mismatch"
    VALUE_MISMATCH = "VALUE_MISMATCH", "Value mismatch"
    WARNING_ACCEPTED = "WARNING_ACCEPTED", "Warning accepted"
    # MF-3 legacy values (still valid on existing rows)
    OK = "OK", "OK"
    WARNING = "WARNING", "Warning"
    UNCHECKED = "UNCHECKED", "Unchecked"


class MutualFundNavSource(models.TextChoices):
    PROVIDER_CACHE = "PROVIDER_CACHE", "Provider cache"
    PROVISIONAL_USER = "PROVISIONAL_USER", "Provisional (user-confirmed)"
    UNKNOWN = "UNKNOWN", "Unknown"


class Transaction(models.Model):
    portfolio = models.ForeignKey(
        "portfolios.Portfolio",
        on_delete=models.PROTECT,
        related_name="transactions",
    )
    asset_symbol = models.CharField(max_length=32, db_index=True)
    date = models.DateField(db_index=True)
    type = models.CharField(max_length=32, choices=TransactionType.choices)
    quantity = models.DecimalField(max_digits=18, decimal_places=8)
    price_per_share = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    currency = models.CharField(max_length=3, default=DEFAULT_BASE_CURRENCY)
    fees = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    actual_cash_received = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True
    )
    dividend_gross = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True
    )
    dividend_tax_withheld = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True
    )
    # Signed broker-trade tax. Null on ordinary rows. Positive is a tax cost;
    # negative is a refund. It is not added to fees.
    trade_tax = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True
    )
    settlement_note = models.TextField(blank=True, null=True)
    split_from = models.DecimalField(max_digits=18, decimal_places=8, null=True, blank=True)
    split_to = models.DecimalField(max_digits=18, decimal_places=8, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "transactions"
        indexes = [
            models.Index(fields=["portfolio", "date"]),
            models.Index(fields=["asset_symbol", "date"]),
            models.Index(fields=["portfolio", "asset_symbol"]),
        ]

    def __str__(self):
        return f"{self.type} {self.asset_symbol} @ {self.date}"


class Folio(models.Model):
    portfolio = models.ForeignKey(
        "portfolios.Portfolio",
        on_delete=models.PROTECT,
        related_name="folios",
    )
    asset = models.ForeignKey(
        "market_data.Asset",
        on_delete=models.PROTECT,
        related_name="folios",
    )
    folio_number = models.CharField(max_length=64)
    folio_alias = models.CharField(max_length=128, blank=True, default="")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "folios"
        indexes = [
            models.Index(fields=["portfolio", "asset"]),
            models.Index(fields=["is_active"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["portfolio", "asset", "folio_number"],
                name="uq_folio_portfolio_asset_number",
            ),
        ]

    def __str__(self):
        return f"{self.folio_number} ({self.portfolio_id}/{self.asset_id})"


class MutualFundTransactionDetail(models.Model):
    transaction = models.OneToOneField(
        Transaction,
        on_delete=models.CASCADE,
        related_name="mutual_fund_detail",
    )
    folio = models.ForeignKey(
        Folio,
        on_delete=models.PROTECT,
        related_name="mutual_fund_transactions",
    )
    investment_date = models.DateField()
    nav_date = models.DateField()
    nav = models.DecimalField(max_digits=18, decimal_places=6)
    units_allotted = models.DecimalField(max_digits=18, decimal_places=8)
    paid_value = models.DecimalField(max_digits=18, decimal_places=4)
    market_value = models.DecimalField(max_digits=18, decimal_places=4)
    statement_nav = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True
    )
    amount_difference_class = models.CharField(max_length=16, blank=True, default="")
    nav_verification_status = models.CharField(
        max_length=16,
        choices=NavVerificationStatus.choices,
        default=NavVerificationStatus.NOT_VERIFIED,
    )
    nav_verification_message = models.TextField(blank=True, default="")
    nav_source = models.CharField(
        max_length=24,
        choices=MutualFundNavSource.choices,
        default=MutualFundNavSource.UNKNOWN,
    )
    provisional_confirmed_at = models.DateTimeField(null=True, blank=True)
    provisional_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    provisional_failure_reason = models.CharField(max_length=32, blank=True, default="")
    provisional_attempt_id = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "mutual_fund_transaction_details"
        indexes = [
            models.Index(fields=["nav_date"]),
            models.Index(fields=["investment_date"]),
        ]

    def __str__(self):
        return f"MF detail txn={self.transaction_id} folio={self.folio_id}"


class PendingMutualFundPurchase(models.Model):
    """A paid purchase whose NAV or units are still unknown.

    It is not a completed holding. Completion is a later step and must reuse
    this row rather than invent units or post the payment again.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="pending_mf_purchases",
    )
    portfolio = models.ForeignKey(
        "portfolios.Portfolio",
        on_delete=models.PROTECT,
        related_name="pending_mf_purchases",
    )
    folio = models.ForeignKey(
        Folio,
        on_delete=models.PROTECT,
        related_name="pending_purchases",
    )
    investment_date = models.DateField()
    nav_date = models.DateField(null=True, blank=True)
    paid_value = models.DecimalField(max_digits=18, decimal_places=4)
    currency = models.CharField(max_length=3, default="INR")
    client_request_id = models.CharField(max_length=64, null=True, blank=True)
    cash_entry = models.OneToOneField(
        "cash.CashLedgerEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pending_mf_purchase",
    )
    completed_transaction = models.OneToOneField(
        Transaction,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pending_purchase_completion",
    )
    completion_request_id = models.CharField(max_length=64, null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "pending_mutual_fund_purchases"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "client_request_id"],
                condition=models.Q(client_request_id__isnull=False),
                name="uq_pending_mf_purchase_user_request",
            ),
            models.UniqueConstraint(
                fields=["user", "completion_request_id"],
                condition=models.Q(completion_request_id__isnull=False),
                name="uq_pending_mf_completion_user_request",
            ),
            models.CheckConstraint(
                condition=models.Q(paid_value__gt=0),
                name="pending_mf_purchase_paid_positive",
            ),
        ]

    def __str__(self):
        return f"Pending MF purchase {self.folio_id} {self.paid_value}"


class PendingMutualFundRedemption(models.Model):
    """Executed mutual-fund units whose NAV or proceeds are still open.

    Units leave the folio once, here. A priced sale replaces this unit effect.
    A statement receivable is not cash. A receipt posts cash once.
    """

    class Settlement(models.TextChoices):
        AWAITING = "AWAITING", "Awaiting payment"
        RECEIVED = "RECEIVED", "Payment received"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="pending_mf_redemptions",
    )
    portfolio = models.ForeignKey(
        "portfolios.Portfolio",
        on_delete=models.PROTECT,
        related_name="pending_mf_redemptions",
    )
    folio = models.ForeignKey(
        Folio,
        on_delete=models.PROTECT,
        related_name="pending_redemptions",
    )
    execution_date = models.DateField()
    units = models.DecimalField(max_digits=18, decimal_places=8)
    currency = models.CharField(max_length=3, default="INR")
    settlement = models.CharField(max_length=16, choices=Settlement.choices)
    statement_net_receivable = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True
    )
    receipt_amount = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True
    )
    receipt_date = models.DateField(null=True, blank=True)
    verified_nav = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True
    )
    cash_entry = models.OneToOneField(
        "cash.CashLedgerEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pending_mf_redemption",
    )
    client_request_id = models.CharField(max_length=64, null=True, blank=True)
    receipt_request_id = models.CharField(max_length=64, null=True, blank=True)
    verification_request_id = models.CharField(max_length=64, null=True, blank=True)
    revision = models.PositiveIntegerField(default=1)
    unit_order = models.PositiveBigIntegerField()
    completed_transaction = models.OneToOneField(
        Transaction,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pending_redemption_completion",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "pending_mutual_fund_redemptions"
        indexes = [
            models.Index(fields=["folio", "completed_transaction"], name="pending_mut_folio_i_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "client_request_id"],
                condition=models.Q(client_request_id__isnull=False),
                name="uq_pending_mf_redemption_user_request",
            ),
            models.UniqueConstraint(
                fields=["user", "receipt_request_id"],
                condition=models.Q(receipt_request_id__isnull=False),
                name="uq_pending_mf_redemption_user_receipt",
            ),
            models.UniqueConstraint(
                fields=["user", "verification_request_id"],
                condition=models.Q(verification_request_id__isnull=False),
                name="uq_pending_mf_redemption_user_verification",
            ),
            models.CheckConstraint(
                condition=models.Q(units__gt=0),
                name="pending_mf_redemption_units_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(statement_net_receivable__isnull=True)
                | models.Q(statement_net_receivable__gt=0),
                name="pending_mf_redemption_receivable_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(receipt_amount__isnull=True) | models.Q(receipt_amount__gt=0),
                name="pending_mf_redemption_receipt_positive",
            ),
        ]

    def __str__(self):
        return f"Pending MF redemption {self.folio_id} {self.units}"


class PendingMutualFundRedemptionAudit(models.Model):
    """Append-only trail for an executed redemption. Rows are not edited."""

    redemption = models.ForeignKey(
        PendingMutualFundRedemption,
        on_delete=models.PROTECT,
        related_name="audits",
    )
    action = models.CharField(max_length=32)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "pending_mutual_fund_redemption_audits"
        indexes = [
            models.Index(fields=["redemption", "created_at"], name="pending_mut_redempt_idx"),
        ]

    def __str__(self):
        return f"{self.action} redemption={self.redemption_id}"


class SecurityListingMapping(models.Model):
    """User-verified ISIN to one listing. A name is not a mapping."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="security_listing_mappings",
    )
    isin = models.CharField(max_length=12)
    asset = models.ForeignKey(
        "market_data.Asset",
        on_delete=models.PROTECT,
        related_name="security_listing_mappings",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "security_listing_mappings"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "isin", "asset"],
                name="uq_security_listing_user_isin_asset",
            ),
        ]

    def __str__(self):
        return f"{self.isin} → {self.asset_id}"


class BrokerTradeImportProposal(models.Model):
    """Review record for one native broker stock file. Not a financial posting."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        APPLIED = "APPLIED", "Applied"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="broker_trade_import_proposals",
    )
    portfolio = models.ForeignKey(
        "portfolios.Portfolio",
        on_delete=models.PROTECT,
        related_name="broker_trade_import_proposals",
    )
    revision = models.PositiveIntegerField(default=1)
    file_sha256 = models.CharField(max_length=64)
    history_digest = models.CharField(max_length=64)
    plan_digest = models.CharField(max_length=64)
    source_text = models.TextField()
    selections_json = models.JSONField(default=list, blank=True)
    migration_json = models.JSONField(default=list, blank=True)
    redemption_json = models.JSONField(default=list, blank=True)
    plan_json = models.JSONField(default=list, blank=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.OPEN
    )
    result_json = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "broker_trade_import_proposals"

    def __str__(self):
        return f"Broker trade import {self.pk} {self.status}"


class BrokerImportComponent(models.Model):
    """Provider identity scoped by portfolio, reference, and component role."""

    portfolio = models.ForeignKey(
        "portfolios.Portfolio",
        on_delete=models.PROTECT,
        related_name="broker_import_components",
    )
    proposal = models.ForeignKey(
        BrokerTradeImportProposal,
        on_delete=models.PROTECT,
        related_name="components",
    )
    provider_reference = models.CharField(max_length=128)
    component_role = models.CharField(max_length=32)
    content_digest = models.CharField(max_length=64)
    source_row = models.PositiveIntegerField()
    source_line = models.TextField()
    normalized_json = models.JSONField()
    transaction = models.ForeignKey(
        Transaction,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="broker_import_components",
    )
    ledger_entry = models.ForeignKey(
        "cash.CashLedgerEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="broker_import_components",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "broker_import_components"
        constraints = [
            models.UniqueConstraint(
                fields=["portfolio", "provider_reference", "component_role"],
                name="uq_broker_import_component_identity",
            ),
        ]

    def __str__(self):
        return f"{self.provider_reference} {self.component_role}"


class BrokerSecurityMigration(models.Model):
    """One explicit delivery and receipt inside the same owned portfolio.

    The reported notional is not cash. ``carried_cost`` is the FIFO cost moved
    off the delivered listing.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="broker_security_migrations",
    )
    portfolio = models.ForeignKey(
        "portfolios.Portfolio",
        on_delete=models.PROTECT,
        related_name="broker_security_migrations",
    )
    delivery_component = models.OneToOneField(
        BrokerImportComponent,
        on_delete=models.PROTECT,
        related_name="delivery_security_migration",
    )
    receipt_component = models.OneToOneField(
        BrokerImportComponent,
        on_delete=models.PROTECT,
        related_name="receipt_security_migration",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=8)
    carried_cost = models.DecimalField(max_digits=18, decimal_places=8)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "broker_security_migrations"

    def __str__(self):
        return f"Broker security migration {self.pk}"


class BrokerBondRedemption(models.Model):
    """One explicit unit retirement and one principal cash receipt.

    Both rows share one sale. Principal is not a dividend and is not posted again.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="broker_bond_redemptions",
    )
    portfolio = models.ForeignKey(
        "portfolios.Portfolio",
        on_delete=models.PROTECT,
        related_name="broker_bond_redemptions",
    )
    retirement_component = models.OneToOneField(
        BrokerImportComponent,
        on_delete=models.PROTECT,
        related_name="retirement_bond_redemption",
    )
    principal_component = models.OneToOneField(
        BrokerImportComponent,
        on_delete=models.PROTECT,
        related_name="principal_bond_redemption",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=8)
    principal_amount = models.DecimalField(max_digits=18, decimal_places=4)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "broker_bond_redemptions"

    def __str__(self):
        return f"Broker bond redemption {self.pk}"


class BrokerTransferLink(models.Model):
    """Explicit pair of imported transfer movements. Linking adds no cash."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="broker_transfer_links",
    )
    outgoing_component = models.OneToOneField(
        BrokerImportComponent,
        on_delete=models.PROTECT,
        related_name="outgoing_transfer_link",
    )
    incoming_component = models.OneToOneField(
        BrokerImportComponent,
        on_delete=models.PROTECT,
        related_name="incoming_transfer_link",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "broker_transfer_links"

    def __str__(self):
        return f"Broker transfer link {self.pk}"


class StatementCorrectionProposal(models.Model):
    """Reviewed historical correction. Preview stores no financial posting."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        APPLIED = "APPLIED", "Applied"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="statement_correction_proposals",
    )
    portfolio = models.ForeignKey(
        "portfolios.Portfolio",
        on_delete=models.PROTECT,
        related_name="statement_correction_proposals",
    )
    reason = models.TextField()
    revision = models.PositiveIntegerField(default=1)
    history_digest = models.CharField(max_length=64)
    plan_digest = models.CharField(max_length=64)
    request_json = models.JSONField(default=dict)
    report_json = models.JSONField(default=dict)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    result_json = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "statement_correction_proposals"

    def __str__(self):
        return f"Statement correction {self.pk} {self.status}"


class StatementCorrectionEffect(models.Model):
    """One applied addition, edit, reversal, or supersession and its source."""

    proposal = models.ForeignKey(
        StatementCorrectionProposal,
        on_delete=models.PROTECT,
        related_name="effects",
    )
    row_number = models.PositiveIntegerField()
    effect = models.CharField(max_length=32)
    mechanism = models.CharField(max_length=32, blank=True, default="")
    reason = models.TextField()
    source_kind = models.CharField(max_length=32)
    source_id = models.PositiveIntegerField()
    source_identity = models.CharField(max_length=255)
    before_json = models.JSONField(default=dict, blank=True)
    after_json = models.JSONField(default=dict, blank=True)
    cash_effects = models.JSONField(default=list, blank=True)
    quantity_effects = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "statement_correction_effects"
        ordering = ["row_number", "id"]

    def __str__(self):
        return f"Statement correction effect {self.proposal_id}:{self.row_number}"


class StockTransactionIdentity(models.Model):
    """Catalog identity or an explicit private statement identity for one trade."""
    transaction = models.OneToOneField(Transaction, on_delete=models.CASCADE, related_name="stock_identity")
    asset = models.ForeignKey("market_data.Asset", null=True, blank=True, on_delete=models.PROTECT)
    company_name = models.CharField(max_length=255)
    symbol = models.CharField(max_length=32)
    quote_currency = models.CharField(max_length=3)
    listing = models.CharField(max_length=128, blank=True, default="")
    source = models.CharField(max_length=16)
    provider_symbol = models.CharField(max_length=64, blank=True, default="")
    execution_session = models.CharField(max_length=16, default="UNKNOWN")
    price_check = models.JSONField(default=dict, blank=True)
    price_check_revision = models.PositiveIntegerField(default=1)
    review_required = models.BooleanField(default=False)
    review_reason = models.CharField(max_length=512, blank=True, default="")

    class Meta:
        db_table = "stock_transaction_identities"


class StockPriceExceptionAudit(models.Model):
    """Retained acceptance evidence even after a later transaction correction."""
    identity = models.ForeignKey(StockTransactionIdentity, null=True, on_delete=models.SET_NULL, related_name='price_exceptions')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reason = models.CharField(max_length=512)
    revision = models.CharField(max_length=64)
    comparison = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
