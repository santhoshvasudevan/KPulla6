from django.conf import settings
from django.db import models


class AssetType(models.TextChoices):
    STOCK = "STOCK", "Stock"
    INDEX = "INDEX", "Index"
    ETF = "ETF", "ETF"
    FX = "FX", "FX"
    MUTUAL_FUND = "MUTUAL_FUND", "Mutual fund"
    BOND = "BOND", "Bond"


class PrimaryAssetClass(models.TextChoices):
    EQUITY = "EQUITY", "Equity"
    DEBT = "DEBT", "Debt"
    HYBRID = "HYBRID", "Hybrid"
    LIQUID = "LIQUID", "Liquid"
    COMMODITY = "COMMODITY", "Commodity"
    OTHER = "OTHER", "Other"
    UNKNOWN = "UNKNOWN", "Unknown"


class Asset(models.Model):
    asset_type = models.CharField(max_length=16, choices=AssetType.choices)
    symbol = models.CharField(max_length=32)
    display_name = models.CharField(max_length=255, blank=True, default="")
    currency = models.CharField(max_length=3, default="INR")
    provider = models.CharField(max_length=64, blank=True, default="")
    provider_symbol = models.CharField(max_length=64, blank=True, default="")
    aliases = models.JSONField(default=list, blank=True)
    listing = models.CharField(max_length=128, blank=True, default="")
    primary_asset_class = models.CharField(
        max_length=16,
        choices=PrimaryAssetClass.choices,
        null=True,
        blank=True,
    )
    region = models.CharField(max_length=8, blank=True, default="")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "assets"
        indexes = [
            models.Index(fields=["asset_type", "symbol"]),
            models.Index(fields=["is_active"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["asset_type", "symbol"],
                name="uq_assets_type_symbol",
            ),
        ]

    def __str__(self):
        return f"{self.asset_type}:{self.symbol}"


class MutualFundProfile(models.Model):
    asset = models.OneToOneField(
        Asset,
        on_delete=models.CASCADE,
        related_name="mutual_fund_profile",
    )
    scheme_code = models.CharField(max_length=32, unique=True)
    scheme_name = models.CharField(max_length=512)
    fund_house = models.CharField(max_length=255, blank=True, default="")
    scheme_type = models.CharField(max_length=128, blank=True, default="")
    scheme_category = models.CharField(max_length=255, blank=True, default="")
    scheme_category_from_provider = models.BooleanField(default=False)
    scheme_type_from_provider = models.BooleanField(default=False)
    isin_growth = models.CharField(max_length=12, blank=True, default="")
    isin_reinvestment = models.CharField(max_length=12, blank=True, default="")
    direct_or_regular = models.CharField(max_length=16, blank=True, default="")
    growth_or_idcw = models.CharField(max_length=16, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "mutual_fund_profiles"
        indexes = [
            models.Index(fields=["scheme_name"]),
            models.Index(fields=["fund_house"]),
        ]

    def __str__(self):
        return f"{self.scheme_code} ({self.scheme_name})"


class HistoricalPrice(models.Model):
    asset_symbol = models.CharField(max_length=32)
    date = models.DateField()
    close_price = models.DecimalField(max_digits=18, decimal_places=6)
    currency = models.CharField(max_length=3)
    source = models.CharField(max_length=64, default="yfinance")
    asset_type = models.CharField(
        max_length=16,
        choices=AssetType.choices,
        default=AssetType.STOCK,
    )
    asset = models.ForeignKey(
        Asset,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="historical_prices",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "historical_prices"
        indexes = [
            models.Index(fields=["asset_symbol", "date"]),
            models.Index(fields=["asset_type", "asset_symbol"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["asset_symbol", "date"],
                name="uq_historical_prices_asset_date",
            ),
        ]

    def __str__(self):
        return f"{self.asset_symbol} {self.date} ({self.close_price})"


class MutualFundNavFetchState(models.Model):
    """In-flight claim, cooldown, and last unsuccessful-attempt evidence for one scheme/date fetch."""

    scheme_code = models.CharField(max_length=32)
    nav_date = models.DateField()
    in_flight_until = models.DateTimeField(null=True, blank=True)
    in_flight_token = models.UUIDField(null=True, blank=True)
    cooldown_until = models.DateTimeField(null=True, blank=True)
    last_outcome = models.CharField(max_length=32, blank=True, default="")
    last_failure_category = models.CharField(max_length=32, blank=True, default="")
    last_attempt_id = models.UUIDField(null=True, blank=True)
    last_attempt_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "mutual_fund_nav_fetch_states"
        constraints = [
            models.UniqueConstraint(
                fields=["scheme_code", "nav_date"],
                name="uq_mf_nav_fetch_state_scheme_date",
            ),
        ]

    def __str__(self):
        return f"{self.scheme_code} {self.nav_date} ({self.last_outcome or 'new'})"


class BenchmarkIndexConfig(models.Model):
    symbol = models.CharField(max_length=32, unique=True)
    display_name = models.CharField(max_length=255)
    enabled = models.BooleanField(default=True)
    currency = models.CharField(max_length=3, null=True, blank=True)
    source = models.CharField(max_length=64, default="yfinance")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "benchmark_index_config"
        indexes = [
            models.Index(fields=["enabled"]),
        ]

    def __str__(self):
        return f"{self.symbol} ({self.display_name})"


class PersonalFundCategory(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    profile = models.ForeignKey(MutualFundProfile, on_delete=models.CASCADE)
    classification = models.CharField(max_length=6, blank=True, default="")
    category = models.CharField(max_length=100)
    subcategory = models.CharField(max_length=100, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "profile"], name="unique_personal_fund_category"),
        ]


class StockPriceReference(models.Model):
    """OHLC evidence separate from split-adjusted valuation HistoricalPrice."""
    asset = models.ForeignKey(Asset, on_delete=models.PROTECT, related_name="ohlc_references")
    trading_date = models.DateField()
    listing = models.CharField(max_length=128)
    quote_currency = models.CharField(max_length=3)
    provider_symbol = models.CharField(max_length=64)
    session = models.CharField(max_length=16)
    adjustment_basis = models.CharField(max_length=32)
    open_price = models.DecimalField(max_digits=18, decimal_places=6)
    high_price = models.DecimalField(max_digits=18, decimal_places=6)
    low_price = models.DecimalField(max_digits=18, decimal_places=6)
    close_price = models.DecimalField(max_digits=18, decimal_places=6)
    source = models.CharField(max_length=64)
    fetched_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "stock_price_references"
        indexes = [models.Index(fields=["asset", "trading_date"])]


class StockReferenceFetchState(models.Model):
    """Lease for one explicitly requested instrument/date reference fetch."""
    asset = models.ForeignKey(Asset, on_delete=models.PROTECT)
    trading_date = models.DateField()
    token = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True)
    cooldown_until = models.DateTimeField(null=True)
    outcome = models.CharField(max_length=32, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['asset', 'trading_date'], name='unique_stock_reference_fetch')]
