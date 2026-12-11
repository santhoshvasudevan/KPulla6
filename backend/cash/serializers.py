from decimal import Decimal

from rest_framework import serializers

from cash.ledger_details import build_ledger_entry_details
from cash.models import CashLedgerEntry


class CashDepositWriteSerializer(serializers.Serializer):
    portfolio_id = serializers.IntegerField()
    date = serializers.DateField()
    currency = serializers.CharField(max_length=3)
    amount = serializers.DecimalField(max_digits=18, decimal_places=4)
    source_of_funds = serializers.CharField(
        required=False, allow_blank=True, default=""
    )
    note = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_amount(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("amount must be positive")
        return value


class CashManualLedgerUpdateSerializer(serializers.Serializer):
    """PUT /cash/ledger/{id} — manual deposit/withdrawal only; portfolio unchanged."""

    date = serializers.DateField()
    currency = serializers.CharField(max_length=3)
    amount = serializers.DecimalField(max_digits=18, decimal_places=4)
    source_of_funds = serializers.CharField(
        required=False, allow_blank=True, default=""
    )
    note = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_amount(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("amount must be positive")
        return value


class CashBulkEntriesRequestSerializer(serializers.Serializer):
    portfolio_id = serializers.IntegerField()
    entry_type = serializers.CharField()
    currency = serializers.CharField(max_length=3)
    amount = serializers.DecimalField(max_digits=18, decimal_places=4)
    start_date = serializers.DateField()
    end_date = serializers.DateField(required=False, allow_null=True)
    frequency = serializers.CharField()
    source_of_funds = serializers.CharField(
        required=False, allow_blank=True, default=""
    )
    note = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_amount(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("amount must be positive")
        return value


class CashBulkEntriesApplyRequestSerializer(CashBulkEntriesRequestSerializer):
    confirmed = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if attrs.get("confirmed") is not True:
            raise serializers.ValidationError(
                "Bulk cash apply requires explicit confirmation."
            )
        return attrs


class CashWithdrawalWriteSerializer(serializers.Serializer):
    portfolio_id = serializers.IntegerField()
    date = serializers.DateField()
    currency = serializers.CharField(max_length=3)
    amount = serializers.DecimalField(max_digits=18, decimal_places=4)
    source_of_funds = serializers.CharField(
        required=False, allow_blank=True, default=""
    )
    note = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_amount(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("amount must be positive")
        return value


class CashTransferWriteSerializer(serializers.Serializer):
    source_portfolio_id = serializers.IntegerField()
    target_portfolio_id = serializers.IntegerField()
    date = serializers.DateField()
    note = serializers.CharField(required=False, allow_blank=True, default="")
    # Legacy same-currency (Cash-8A)
    currency = serializers.CharField(max_length=3, required=False, allow_null=True)
    amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )
    # Explicit cross-currency (Cash-8B)
    source_currency = serializers.CharField(
        max_length=3, required=False, allow_null=True
    )
    source_amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )
    target_currency = serializers.CharField(
        max_length=3, required=False, allow_null=True
    )
    target_amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )

    def validate_amount(self, value: Decimal | None) -> Decimal | None:
        if value is not None and value <= 0:
            raise serializers.ValidationError("amount must be positive")
        return value

    def validate_source_amount(self, value: Decimal | None) -> Decimal | None:
        if value is not None and value <= 0:
            raise serializers.ValidationError("source_amount must be positive")
        return value

    def validate_target_amount(self, value: Decimal | None) -> Decimal | None:
        if value is not None and value <= 0:
            raise serializers.ValidationError("target_amount must be positive")
        return value

    def validate(self, attrs):
        from cash.services import CashValidationError, parse_transfer_amounts

        try:
            src_ccy, src_amt, tgt_ccy, tgt_amt = parse_transfer_amounts(
                currency=attrs.get("currency"),
                amount=attrs.get("amount"),
                source_currency=attrs.get("source_currency"),
                source_amount=attrs.get("source_amount"),
                target_currency=attrs.get("target_currency"),
                target_amount=attrs.get("target_amount"),
            )
        except CashValidationError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        attrs["source_currency"] = src_ccy
        attrs["source_amount"] = src_amt
        attrs["target_currency"] = tgt_ccy
        attrs["target_amount"] = tgt_amt
        return attrs


class BrokerSavingsTransferWriteSerializer(serializers.Serializer):
    portfolio_id = serializers.IntegerField()
    bank_account_id = serializers.IntegerField()
    date = serializers.DateField()
    currency = serializers.CharField(max_length=3)
    amount = serializers.DecimalField(max_digits=18, decimal_places=4)
    note = serializers.CharField(required=False, allow_blank=True, default="")
    request_key = serializers.CharField()
    direction = serializers.CharField(required=False, default="BROKER_TO_SAVINGS")
    savings_observation_id = serializers.IntegerField(required=False, allow_null=True)

    def validate_amount(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("amount must be positive")
        return value

    def validate_request_key(self, value: str) -> str:
        key = (value or "").strip()
        if not key:
            raise serializers.ValidationError("request_key is required")
        if len(key) > 64:
            raise serializers.ValidationError("request_key must be at most 64 characters")
        return key


def _decimal_to_float(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value)


class CashLedgerReversalWriteSerializer(serializers.Serializer):
    reversal_date = serializers.DateField(required=False, allow_null=True)
    reason = serializers.CharField()

    def validate_reason(self, value: str) -> str:
        if not (value or "").strip():
            raise serializers.ValidationError("reason is required for audit.")
        return value.strip()


class CashLedgerEntrySerializer(serializers.ModelSerializer):
    portfolio_id = serializers.IntegerField(source="portfolio.id", read_only=True)
    portfolio_name = serializers.CharField(source="portfolio.name", read_only=True)
    details = serializers.SerializerMethodField()
    is_reversed = serializers.SerializerMethodField()
    reversed_by_id = serializers.SerializerMethodField()
    is_reversible = serializers.SerializerMethodField()
    review_warning = serializers.SerializerMethodField()

    class Meta:
        model = CashLedgerEntry
        fields = (
            "id",
            "portfolio_id",
            "portfolio_name",
            "date",
            "currency",
            "entry_type",
            "amount",
            "source_of_funds",
            "linked_transaction_id",
            "transfer_group_id",
            "note",
            "details",
            "is_reversal",
            "reverses_id",
            "reversal_reason",
            "is_reversed",
            "reversed_by_id",
            "is_reversible",
            "review_warning",
            "created_at",
            "updated_at",
        )

    def get_details(self, obj: CashLedgerEntry) -> str:
        return build_ledger_entry_details(obj)

    def get_is_reversed(self, obj: CashLedgerEntry) -> bool:
        from cash.services import ledger_entry_has_been_reversed

        return ledger_entry_has_been_reversed(obj)

    def get_reversed_by_id(self, obj: CashLedgerEntry):
        if obj.is_reversal:
            return None
        row = obj.reversal_rows.filter(is_reversal=True).order_by("id").first()
        return row.id if row else None

    def get_is_reversible(self, obj: CashLedgerEntry) -> bool:
        from cash.reversal_services import is_reversible_manual_entry

        return is_reversible_manual_entry(obj)

    def get_review_warning(self, obj: CashLedgerEntry):
        if obj.entry_type != "CASH_WITHDRAWAL":
            return None
        from cash.models import CashEntryType
        from cash.services import ledger_entry_has_been_reversed
        from finance.funding_warnings import excess_withdrawal_warning, known_funding_totals

        if obj.is_reversal or ledger_entry_has_been_reversed(obj):
            return None

        rows = list(
            CashLedgerEntry.objects.filter(
                portfolio_id=obj.portfolio_id,
                currency=obj.currency,
                date__lte=obj.date,
                entry_type__in=[
                    CashEntryType.CASH_DEPOSIT,
                    CashEntryType.CASH_WITHDRAWAL,
                    CashEntryType.TRANSFER_IN,
                    CashEntryType.TRANSFER_OUT,
                ],
                is_reversal=False,
            ).order_by("date", "id")
        )
        reversed_ids = set(
            CashLedgerEntry.objects.filter(
                is_reversal=True,
                reverses_id__in=[row.id for row in rows],
            ).values_list("reverses_id", flat=True)
        )
        effective = [row for row in rows if row.id not in reversed_ids]
        from cash.broker_savings import broker_savings_broker_entry_ids

        internal_ids = broker_savings_broker_entry_ids([row.id for row in effective])
        effective = [row for row in effective if row.id not in internal_ids]
        # Individual-portfolio scope: inbound inter-portfolio transfers are external.
        # Broker-to-savings legs are internal and are omitted above.
        deposits, withdrawals = known_funding_totals(
            ((row.entry_type, row.amount) for row in effective),
            deposit_types={CashEntryType.CASH_DEPOSIT, CashEntryType.TRANSFER_IN},
            withdrawal_types={CashEntryType.CASH_WITHDRAWAL, CashEntryType.TRANSFER_OUT},
        )
        return excess_withdrawal_warning(deposits=deposits, withdrawals=withdrawals)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["date"] = instance.date.isoformat()
        data["amount"] = _decimal_to_float(instance.amount)
        data["created_at"] = instance.created_at.isoformat()
        data["updated_at"] = instance.updated_at.isoformat()
        if not data.get("source_of_funds"):
            data["source_of_funds"] = None
        if not data.get("note"):
            data["note"] = None
        if not data.get("reversal_reason"):
            data["reversal_reason"] = None
        return data
