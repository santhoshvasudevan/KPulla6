from decimal import Decimal

from rest_framework import serializers

from transactions.models import (
    MutualFundNavSource,
    NavVerificationStatus,
    Transaction,
    TransactionType,
)
from transactions.mf_nav_review import classify_nav_review
from transactions.mf_nav_validation import cached_nav_for_date, verify_mutual_fund_nav_inputs
from transactions.mf_provisional import PROVISIONAL_FIELDS
from transactions.mutual_fund_services import validate_mutual_fund_transaction_payload
from transactions.services import validate_transaction_payload


def _float_or_none(value):
    return None if value is None else float(value)


class TransactionSerializer(serializers.ModelSerializer):
    portfolio_id = serializers.IntegerField(source="portfolio.id", read_only=True)
    portfolio_name = serializers.CharField(source="portfolio.name", read_only=True)

    class Meta:
        model = Transaction
        fields = (
            "id",
            "asset_symbol",
            "date",
            "type",
            "quantity",
            "price_per_share",
            "portfolio_id",
            "currency",
            "fees",
            "actual_cash_received",
            "dividend_gross",
            "dividend_tax_withheld",
            "trade_tax",
            "settlement_note",
            "split_from",
            "split_to",
            "portfolio_name",
        )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for key in (
            "quantity",
            "price_per_share",
            "fees",
            "actual_cash_received",
            "dividend_gross",
            "dividend_tax_withheld",
            "trade_tax",
            "split_from",
            "split_to",
        ):
            if data.get(key) is not None:
                data[key] = float(data[key])

        detail = getattr(instance, "mutual_fund_detail", None)
        if detail is not None:
            profile = getattr(detail.folio.asset, "mutual_fund_profile", None)
            data["asset_type"] = "MUTUAL_FUND"
            data["scheme_code"] = instance.asset_symbol
            data["scheme_name"] = profile.scheme_name if profile else detail.folio.asset.display_name
            data["folio_number"] = detail.folio.folio_number
            data["investment_date"] = detail.investment_date.isoformat()
            data["nav_date"] = detail.nav_date.isoformat()
            data["nav"] = float(detail.nav)
            data["units_allotted"] = float(detail.units_allotted)
            data["paid_value"] = float(detail.paid_value)
            data["market_value"] = float(detail.market_value)
            data["statement_nav"] = (
                float(detail.statement_nav) if detail.statement_nav is not None else None
            )
            data["amount_difference_class"] = detail.amount_difference_class or ""
            # Saved verification is a write-time snapshot; the cache can change later.
            cached_nav = cached_nav_for_date(
                scheme_code=instance.asset_symbol, nav_date=detail.nav_date
            )
            verification = verify_mutual_fund_nav_inputs(
                scheme_code=instance.asset_symbol,
                nav_date=detail.nav_date,
                entered_nav=detail.nav,
                units_allotted=detail.units_allotted,
                market_value=detail.market_value,
                cached_nav=cached_nav,
            )
            data["nav_verification_status"] = verification.status
            if verification.message:
                data["nav_verification_message"] = verification.message
            data["nav_source"] = detail.nav_source
            provisional = detail.nav_source == MutualFundNavSource.PROVISIONAL_USER
            data["nav_provisional"] = provisional
            if provisional:
                data["provisional_confirmed_at"] = (
                    detail.provisional_confirmed_at.isoformat()
                    if detail.provisional_confirmed_at
                    else None
                )
                data["provisional_failure_reason"] = detail.provisional_failure_reason or None
                data["provisional_superseded_by_cache"] = (
                    verification.status != NavVerificationStatus.NAV_MISSING
                )
            review = classify_nav_review(
                nav_source=detail.nav_source,
                recorded_nav=detail.nav,
                price_per_share=instance.price_per_share,
                cached_nav=cached_nav,
            )
            data["nav_review"] = (
                {
                    "review_class": review.review_class,
                    "reviewable": review.reviewable,
                    "cached_nav": _float_or_none(review.cached_nav),
                    "nav_difference": _float_or_none(review.nav_difference),
                }
                if review is not None
                else None
            )
        identity = getattr(instance, "stock_identity", None)
        if identity is not None:
            from transactions.stock_price_checks import public_check
            data["stock_price_check"] = public_check(identity)
            data["stock_session"] = identity.execution_session
            data["stock_identity"] = {"asset_id": identity.asset_id, "company_name": identity.company_name,
                "symbol": identity.symbol, "currency": identity.quote_currency, "listing": identity.listing,
                "source": identity.source, "review_required": identity.review_required,
                "review_reason": identity.review_reason}
        return data


class TransactionWriteSerializer(serializers.Serializer):
    stock_asset_id = serializers.IntegerField(required=False)
    stock_session = serializers.ChoiceField(choices=["REGULAR", "EXTENDED", "UNKNOWN"], required=False)
    stock_manual_identity = serializers.JSONField(required=False)

    asset_symbol = serializers.CharField(max_length=32)
    date = serializers.DateField()
    type = serializers.ChoiceField(choices=TransactionType.choices)
    quantity = serializers.DecimalField(
        max_digits=18,
        decimal_places=8,
        required=False,
        allow_null=True,
    )
    price_per_share = serializers.DecimalField(
        max_digits=18,
        decimal_places=6,
        required=False,
        allow_null=True,
    )
    portfolio_id = serializers.IntegerField(required=False, allow_null=True)
    currency = serializers.CharField(max_length=3, required=False, allow_null=True)
    fees = serializers.DecimalField(
        max_digits=18,
        decimal_places=4,
        required=False,
        allow_null=True,
    )
    split_from = serializers.DecimalField(
        max_digits=18,
        decimal_places=8,
        required=False,
        allow_null=True,
    )
    split_to = serializers.DecimalField(
        max_digits=18,
        decimal_places=8,
        required=False,
        allow_null=True,
    )
    actual_cash_received = serializers.DecimalField(
        max_digits=18,
        decimal_places=4,
        required=False,
        allow_null=True,
    )
    settlement_note = serializers.CharField(
        required=False,
        allow_null=True,
        allow_blank=True,
    )
    dividend_gross = serializers.DecimalField(
        max_digits=18,
        decimal_places=4,
        required=False,
        allow_null=True,
    )
    dividend_tax_withheld = serializers.DecimalField(
        max_digits=18,
        decimal_places=4,
        required=False,
        allow_null=True,
    )

    def validate(self, attrs):
        try:
            validated = validate_transaction_payload(
                txn_type=attrs["type"],
                asset_symbol=attrs.get("asset_symbol"),
                date=attrs.get("date"),
                quantity=attrs.get("quantity"),
                price_per_share=attrs.get("price_per_share"),
                fees=attrs.get("fees"),
                currency=attrs.get("currency"),
                split_from=attrs.get("split_from"),
                split_to=attrs.get("split_to"),
                actual_cash_received=attrs.get("actual_cash_received"),
                settlement_note=attrs.get("settlement_note"),
                dividend_gross=attrs.get("dividend_gross"),
                dividend_tax_withheld=attrs.get("dividend_tax_withheld"),
            )
        except Exception as exc:
            from transactions.services import (
                SECURITY_MIGRATION_PUBLIC_CODE,
                SecurityMigrationPostingError,
                TransactionValidationError,
            )

            if isinstance(exc, SecurityMigrationPostingError):
                raise serializers.ValidationError(
                    {"detail": str(exc), "code": SECURITY_MIGRATION_PUBLIC_CODE}
                )
            if isinstance(exc, TransactionValidationError):
                raise serializers.ValidationError(str(exc))
            raise
        attrs.update(validated)
        return attrs


class MutualFundTransactionWriteSerializer(serializers.Serializer):
    asset_type = serializers.ChoiceField(choices=[("MUTUAL_FUND", "Mutual fund")])
    scheme_code = serializers.CharField(max_length=32)
    scheme_name = serializers.CharField(max_length=512)
    folio_number = serializers.CharField(max_length=64)
    type = serializers.ChoiceField(choices=[TransactionType.BUY, TransactionType.SELL])
    investment_date = serializers.DateField()
    nav_date = serializers.DateField()
    nav = serializers.DecimalField(max_digits=18, decimal_places=6, required=False, allow_null=True)
    units_allotted = serializers.DecimalField(max_digits=18, decimal_places=8)
    paid_value = serializers.DecimalField(max_digits=18, decimal_places=4)
    market_value = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )
    provisional_nav = serializers.DecimalField(
        max_digits=18, decimal_places=6, required=False, allow_null=True
    )
    provisional_attempt_id = serializers.UUIDField(required=False, allow_null=True)
    confirm_provisional_nav = serializers.BooleanField(required=False, default=False)
    confirm_paid_value = serializers.BooleanField(required=False, default=False)
    portfolio_id = serializers.IntegerField(required=False, allow_null=True)
    currency = serializers.CharField(max_length=3, required=False, allow_null=True)
    fees = serializers.DecimalField(
        max_digits=18,
        decimal_places=4,
        required=False,
        allow_null=True,
    )
    actual_cash_received = serializers.DecimalField(
        max_digits=18,
        decimal_places=4,
        required=False,
        allow_null=True,
    )
    settlement_note = serializers.CharField(
        required=False,
        allow_null=True,
        allow_blank=True,
    )
    fund_house = serializers.CharField(max_length=255, required=False, allow_blank=True)
    scheme_type = serializers.CharField(max_length=128, required=False, allow_blank=True)
    scheme_category = serializers.CharField(max_length=255, required=False, allow_blank=True)
    isin_growth = serializers.CharField(max_length=12, required=False, allow_blank=True)
    isin_reinvestment = serializers.CharField(max_length=12, required=False, allow_blank=True)
    direct_or_regular = serializers.CharField(max_length=16, required=False, allow_blank=True)
    growth_or_idcw = serializers.CharField(max_length=16, required=False, allow_blank=True)
    statement_nav = serializers.DecimalField(
        max_digits=18, decimal_places=6, required=False, allow_null=True
    )
    amount_difference_class = serializers.CharField(
        max_length=16, required=False, allow_blank=True
    )

    def validate(self, attrs):
        from transactions.services import TransactionValidationError

        data = dict(attrs)
        if hasattr(self, "initial_data") and "portfolio_id" in self.initial_data:
            data["portfolio_id"] = self.initial_data.get("portfolio_id")

        try:
            validated = validate_mutual_fund_transaction_payload(
                data,
                user_id=getattr(self.context.get("user"), "id", None),
                allow_provisional=bool(self.context.get("allow_provisional")),
                existing=self.context.get("existing_detail"),
            )
        except TransactionValidationError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        provisional = (
            {name: data.get(name) for name in PROVISIONAL_FIELDS}
            if validated.provisional is not None
            else {}
        )
        return {
            **provisional,
            "portfolio_id": validated.portfolio_id,
            "scheme_code": validated.scheme_code,
            "scheme_name": validated.scheme_name,
            "folio_number": validated.folio_number,
            "type": validated.txn_type,
            "investment_date": validated.investment_date,
            "nav_date": validated.nav_date,
            "nav": validated.nav,
            "units_allotted": validated.units_allotted,
            "paid_value": validated.paid_value,
            "market_value": validated.market_value,
            "currency": validated.currency,
            "fees": validated.fees,
            "actual_cash_received": validated.actual_cash_received,
            "settlement_note": validated.settlement_note,
            "fund_house": validated.fund_house,
            "scheme_type": validated.scheme_type,
            "scheme_category": validated.scheme_category,
            "isin_growth": validated.isin_growth,
            "isin_reinvestment": validated.isin_reinvestment,
            "direct_or_regular": validated.direct_or_regular,
            "growth_or_idcw": validated.growth_or_idcw,
            "statement_nav": validated.statement_nav,
            "amount_difference_class": validated.amount_difference_class,
        }


class TransactionListSerializer(serializers.Serializer):
    items = TransactionSerializer(many=True)
    total = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    pages = serializers.IntegerField()


class CsvImportErrorSerializer(serializers.Serializer):
    row = serializers.IntegerField()
    field = serializers.CharField()
    message = serializers.CharField()
    code = serializers.CharField(required=False, allow_blank=True)
    requested = serializers.CharField(required=False, allow_blank=True)
    available = serializers.CharField(required=False, allow_blank=True)
    date = serializers.CharField(required=False, allow_blank=True)
    scope = serializers.DictField(required=False)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for key in ("code", "requested", "available", "date", "scope"):
            if data.get(key) in (None, ""):
                data.pop(key, None)
        return data


class CsvImportResponseSerializer(serializers.Serializer):
    success = serializers.BooleanField()
    imported_count = serializers.IntegerField()
    errors = CsvImportErrorSerializer(many=True)


class CsvCashShortfallSerializer(serializers.Serializer):
    portfolio_id = serializers.IntegerField()
    portfolio_name = serializers.CharField()
    date = serializers.DateField()
    currency = serializers.CharField()
    required = serializers.FloatField()
    available_before = serializers.FloatField()
    shortfall = serializers.FloatField()
    reason = serializers.CharField()


class CsvProposedDepositSerializer(serializers.Serializer):
    portfolio_id = serializers.IntegerField()
    portfolio_name = serializers.CharField(required=False, allow_blank=True)
    date = serializers.DateField()
    currency = serializers.CharField()
    amount = serializers.FloatField()
    source_of_funds = serializers.CharField()
    note = serializers.CharField()


class CsvCashPreviewSummarySerializer(serializers.Serializer):
    rows = serializers.IntegerField()
    cash_aware_rows = serializers.IntegerField()
    proposed_deposit_count = serializers.IntegerField()
    total_shortfall_by_currency = serializers.ListField(child=serializers.DictField())


class CsvCashPreviewResponseSerializer(serializers.Serializer):
    cash_aware = serializers.BooleanField()
    can_import_without_deposits = serializers.BooleanField()
    shortfalls = CsvCashShortfallSerializer(many=True)
    proposed_deposits = CsvProposedDepositSerializer(many=True)
    row_errors = CsvImportErrorSerializer(many=True)
    summary = CsvCashPreviewSummarySerializer()
