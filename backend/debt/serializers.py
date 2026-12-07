from decimal import Decimal

from rest_framework import serializers

from debt.models import (
    BankAccount,
    CashMovement,
    CashMovementType,
    FixedDeposit,
    FixedDepositStatus,
    FixedDepositInterestPayment,
    FixedDepositPendingPayout,
    FixedDepositSettlement,
    FixedDepositSettlementType,
    FixedDepositStatus,
    InterestPayoutFrequency,
    MANUAL_API_CASH_MOVEMENT_TYPES,
)
from debt.bank_account_portfolio import (
    bank_account_portfolio_assignment_status,
    fixed_deposit_portfolio_mismatch_warning,
)
from debt.bank_ledger_services import (
    bank_account_ledger_metadata,
    fixed_deposit_has_opening_cash_movement,
    get_fd_opening_cash_movement_id,
    movement_has_been_reversed,
)
from finance.fixed_deposits import COMPOUNDED_MATURITY


def _optional_float(value):
    return float(value) if value is not None else None


def _optional_iso(value):
    return value.isoformat() if value is not None else None


def pending_payout_summary(pending: FixedDepositPendingPayout) -> dict:
    """Compact pending/confirmed final payout block (#45); suggestions are estimates only."""
    return {
        "id": pending.id,
        "fixed_deposit_id": pending.fixed_deposit_id,
        "origin": pending.origin,
        "status": pending.status,
        "currency": pending.currency,
        "expected_payout_date": _optional_iso(pending.expected_payout_date),
        "suggested_gross_interest": _optional_float(pending.suggested_gross_interest),
        "suggested_tax_withheld": _optional_float(pending.suggested_tax_withheld),
        "suggested_net_interest": _optional_float(pending.suggested_net_interest),
        "payment_date": _optional_iso(pending.payment_date),
        "gross_interest": _optional_float(pending.gross_interest),
        "tax_withheld": _optional_float(pending.tax_withheld),
        "net_interest": _optional_float(pending.net_interest),
        "cash_movement_id": pending.cash_movement_id,
        "discrepancy_status": pending.discrepancy_status,
        "discrepancy_amount": _optional_float(pending.discrepancy_amount),
        "resolution_comment": pending.resolution_comment or None,
        "resolved_at": _optional_iso(pending.resolved_at),
        "confirmed_at": _optional_iso(pending.confirmed_at),
    }


def fixed_deposit_pending_payout_or_none(fd: FixedDeposit) -> FixedDepositPendingPayout | None:
    try:
        return fd.pending_payout
    except FixedDepositPendingPayout.DoesNotExist:
        return None


class BankAccountSerializer(serializers.ModelSerializer):
    portfolio_id = serializers.IntegerField(
        source="portfolio.id", read_only=True, allow_null=True
    )
    portfolio_name = serializers.CharField(
        source="portfolio.name", read_only=True, allow_null=True
    )
    portfolio_assignment_status = serializers.SerializerMethodField()
    active_fixed_deposit_count = serializers.SerializerMethodField()

    class Meta:
        model = BankAccount
        fields = (
            "id",
            "name",
            "institution_name",
            "account_number",
            "currency",
            "opening_balance",
            "current_balance",
            "include_in_portfolio_value",
            "portfolio_id",
            "portfolio_name",
            "portfolio_assignment_status",
            "active_fixed_deposit_count",
            "is_active",
            "comment",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "is_active", "created_at", "updated_at")

    def get_portfolio_assignment_status(self, obj: BankAccount) -> str:
        return bank_account_portfolio_assignment_status(obj)

    def get_active_fixed_deposit_count(self, obj: BankAccount) -> int:
        if hasattr(obj, "_active_fixed_deposit_count"):
            return int(obj._active_fixed_deposit_count)
        return FixedDeposit.objects.filter(
            bank_account_id=obj.id,
            is_active=True,
            status=FixedDepositStatus.ACTIVE,
        ).count()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["opening_balance"] = float(instance.opening_balance)
        data["current_balance"] = float(instance.current_balance)
        data["created_at"] = instance.created_at.isoformat()
        data["updated_at"] = instance.updated_at.isoformat()
        if not data.get("comment"):
            data["comment"] = None
        if data.get("portfolio_id") is None:
            data["portfolio_name"] = None
        data.update(bank_account_ledger_metadata(instance))
        return data


class BankAccountCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    institution_name = serializers.CharField(max_length=255)
    account_number = serializers.CharField(max_length=128)
    currency = serializers.CharField(max_length=3)
    opening_balance = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, default=Decimal("0")
    )
    current_balance = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, default=Decimal("0")
    )
    include_in_portfolio_value = serializers.BooleanField(required=False, default=False)
    portfolio_id = serializers.IntegerField(required=False, allow_null=True)
    comment = serializers.CharField(required=False, allow_blank=True, default="")


class BankAccountUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False)
    institution_name = serializers.CharField(max_length=255, required=False)
    account_number = serializers.CharField(max_length=128, required=False)
    currency = serializers.CharField(max_length=3, required=False)
    opening_balance = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False
    )
    current_balance = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False
    )
    include_in_portfolio_value = serializers.BooleanField(required=False)
    portfolio_id = serializers.IntegerField(required=False, allow_null=True)
    comment = serializers.CharField(required=False, allow_blank=True)


class BankAccountSeedBalanceSerializer(serializers.Serializer):
    date = serializers.DateField()
    amount = serializers.DecimalField(max_digits=18, decimal_places=4)
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    note = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_amount(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("amount must be greater than zero.")
        return value


class FixedDepositSerializer(serializers.ModelSerializer):
    portfolio_id = serializers.IntegerField(source="portfolio.id", read_only=True)
    portfolio_name = serializers.CharField(source="portfolio.name", read_only=True)
    bank_account_id = serializers.IntegerField(source="bank_account.id", read_only=True)
    bank_account_name = serializers.CharField(source="bank_account.name", read_only=True)
    renewal_of_id = serializers.IntegerField(
        source="renewal_of.id", read_only=True, allow_null=True
    )
    has_opening_cash_movement = serializers.SerializerMethodField()
    opening_cash_movement_id = serializers.SerializerMethodField()
    has_renewal = serializers.SerializerMethodField()
    next_term_id = serializers.SerializerMethodField()
    lifecycle_view = serializers.SerializerMethodField()
    is_renewed = serializers.SerializerMethodField()
    portfolio_mismatch_warning = serializers.SerializerMethodField()
    estimated_interest = serializers.SerializerMethodField()
    expected_interest = serializers.SerializerMethodField()
    maturity_estimate_method_label = serializers.SerializerMethodField()
    maturity_value_warning = serializers.SerializerMethodField()
    estimate_type = serializers.SerializerMethodField()
    estimated_total_interest = serializers.SerializerMethodField()
    estimated_periodic_interest = serializers.SerializerMethodField()
    estimate_message = serializers.SerializerMethodField()
    pending_payout = serializers.SerializerMethodField()

    class Meta:
        model = FixedDeposit
        fields = (
            "id",
            "portfolio_id",
            "portfolio_name",
            "bank_account_id",
            "bank_account_name",
            "institution_name",
            "deposit_account_number",
            "principal_amount",
            "currency",
            "interest_rate_percent",
            "interest_payout_frequency",
            "investment_date",
            "maturity_date",
            "estimated_maturity_value",
            "expected_maturity_value",
            "maturity_value_source",
            "maturity_estimate_method",
            "maturity_estimate_method_label",
            "estimate_type",
            "estimated_total_interest",
            "estimated_periodic_interest",
            "estimate_message",
            "maturity_value_note",
            "estimated_interest",
            "expected_interest",
            "maturity_value_warning",
            "nominee_name",
            "comment",
            "status",
            "renewal_of_id",
            "has_renewal",
            "next_term_id",
            "lifecycle_view",
            "is_renewed",
            "has_opening_cash_movement",
            "opening_cash_movement_id",
            "portfolio_mismatch_warning",
            "pending_payout",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "is_active", "created_at", "updated_at")

    def get_pending_payout(self, obj: FixedDeposit) -> dict | None:
        pending = fixed_deposit_pending_payout_or_none(obj)
        return pending_payout_summary(pending) if pending is not None else None

    def get_has_opening_cash_movement(self, obj: FixedDeposit) -> bool:
        return fixed_deposit_has_opening_cash_movement(obj.id)

    def get_opening_cash_movement_id(self, obj: FixedDeposit):
        return get_fd_opening_cash_movement_id(obj.id)

    def get_has_renewal(self, obj: FixedDeposit) -> bool:
        if hasattr(obj, "_has_renewal"):
            return bool(obj._has_renewal)
        return obj.renewals.exists()

    def get_next_term_id(self, obj: FixedDeposit) -> int | None:
        if hasattr(obj, "_next_term_id"):
            return obj._next_term_id
        successor = obj.renewals.order_by("id").first()
        return successor.id if successor else None

    def get_lifecycle_view(self, obj: FixedDeposit) -> str | None:
        from finance.fixed_deposits import fixed_deposit_lifecycle_view

        return fixed_deposit_lifecycle_view(obj.status)

    def get_is_renewed(self, obj: FixedDeposit) -> bool:
        """True when this term has a successor (renewed predecessor in History)."""
        return self.get_has_renewal(obj)

    def get_portfolio_mismatch_warning(self, obj: FixedDeposit) -> str | None:
        return fixed_deposit_portfolio_mismatch_warning(obj)

    def _maturity_display(self, obj: FixedDeposit) -> dict:
        cache = getattr(self, "_maturity_display_cache", None)
        if cache is None:
            cache = {}
            self._maturity_display_cache = cache
        key = obj.pk
        if key not in cache:
            from debt.fd_maturity_services import resolve_maturity_display

            cache[key] = resolve_maturity_display(obj)
        return cache[key]

    def get_estimated_interest(self, obj: FixedDeposit):
        interest = self._maturity_display(obj)["estimated_interest"]
        return float(interest) if interest is not None else None

    def get_expected_interest(self, obj: FixedDeposit):
        interest = self._maturity_display(obj)["expected_interest"]
        return float(interest) if interest is not None else None

    def get_maturity_estimate_method_label(self, obj: FixedDeposit) -> str | None:
        return self._maturity_display(obj)["maturity_estimate_method_label"]

    def get_estimate_type(self, obj: FixedDeposit) -> str | None:
        return self._maturity_display(obj)["estimate_type"]

    def get_estimated_total_interest(self, obj: FixedDeposit):
        interest = self._maturity_display(obj)["estimated_total_interest"]
        return float(interest) if interest is not None else None

    def get_estimated_periodic_interest(self, obj: FixedDeposit):
        interest = self._maturity_display(obj)["estimated_periodic_interest"]
        return float(interest) if interest is not None else None

    def get_estimate_message(self, obj: FixedDeposit) -> str | None:
        return self._maturity_display(obj)["estimate_message"]

    def get_maturity_value_warning(self, obj: FixedDeposit) -> str | None:
        display = self._maturity_display(obj)
        if display["estimate_type"] != COMPOUNDED_MATURITY:
            return None
        display = self._maturity_display(obj)
        expected = display["expected_maturity_value"]
        if expected is not None and expected < obj.principal_amount:
            return (
                "Expected maturity value is below principal. This may reflect "
                "premature closure or penalty assumptions."
            )
        return None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["principal_amount"] = float(instance.principal_amount)
        data["interest_rate_percent"] = float(instance.interest_rate_percent)
        data["investment_date"] = instance.investment_date.isoformat()
        data["maturity_date"] = instance.maturity_date.isoformat()
        display = self._maturity_display(instance)
        if display["estimated_maturity_value"] is not None:
            data["estimated_maturity_value"] = float(display["estimated_maturity_value"])
        else:
            data["estimated_maturity_value"] = None
        if display["expected_maturity_value"] is not None:
            data["expected_maturity_value"] = float(display["expected_maturity_value"])
        else:
            data["expected_maturity_value"] = None
        data["maturity_value_source"] = display["maturity_value_source"]
        data["maturity_estimate_method"] = display["maturity_estimate_method"] or None
        data["maturity_estimate_method_label"] = display["maturity_estimate_method_label"]
        data["estimate_type"] = display["estimate_type"]
        if display["estimated_total_interest"] is not None:
            data["estimated_total_interest"] = float(display["estimated_total_interest"])
        else:
            data["estimated_total_interest"] = None
        if display["estimated_periodic_interest"] is not None:
            data["estimated_periodic_interest"] = float(display["estimated_periodic_interest"])
        else:
            data["estimated_periodic_interest"] = None
        data["estimate_message"] = display["estimate_message"]
        if not data.get("maturity_value_note"):
            data["maturity_value_note"] = None
        data["created_at"] = instance.created_at.isoformat()
        data["updated_at"] = instance.updated_at.isoformat()
        if not data.get("nominee_name"):
            data["nominee_name"] = None
        if not data.get("comment"):
            data["comment"] = None
        if not data.get("portfolio_mismatch_warning"):
            data["portfolio_mismatch_warning"] = None
        return data


class CashMovementSerializer(serializers.ModelSerializer):
    bank_account_id = serializers.IntegerField(source="bank_account.id", read_only=True)
    bank_account_name = serializers.CharField(source="bank_account.name", read_only=True)
    portfolio_id = serializers.IntegerField(
        source="portfolio.id", read_only=True, allow_null=True
    )
    signed_amount = serializers.SerializerMethodField()
    is_reversed = serializers.SerializerMethodField()
    reversed_by_id = serializers.SerializerMethodField()
    review_warning = serializers.SerializerMethodField()

    class Meta:
        model = CashMovement
        fields = (
            "id",
            "bank_account_id",
            "bank_account_name",
            "portfolio_id",
            "movement_type",
            "amount",
            "direction",
            "signed_amount",
            "currency",
            "movement_date",
            "linked_fixed_deposit_id",
            "description",
            "source",
            "is_reversal",
            "reverses_id",
            "reversal_reason",
            "is_reversed",
            "reversed_by_id",
            "review_warning",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_signed_amount(self, obj: CashMovement) -> float:
        from finance.bank_cash import signed_movement_amount

        return float(signed_movement_amount(obj.amount, obj.direction))

    def get_is_reversed(self, obj: CashMovement) -> bool:
        if hasattr(obj, "_is_reversed"):
            return bool(obj._is_reversed)
        return movement_has_been_reversed(obj)

    def get_reversed_by_id(self, obj: CashMovement):
        if obj.is_reversal:
            return None
        reversal = obj.reversal_rows.filter(is_reversal=True).order_by("id").first()
        return reversal.id if reversal else None

    def get_review_warning(self, obj: CashMovement):
        if obj.movement_type != "MANUAL_WITHDRAWAL" or obj.portfolio_id is None:
            return None
        if obj.is_reversal or movement_has_been_reversed(obj):
            # Reversed withdrawals are not active funding events.
            return None
        from debt.models import CashMovementType
        from finance.funding_warnings import excess_withdrawal_warning, known_funding_totals

        rows = list(
            CashMovement.objects.filter(
                portfolio_id=obj.portfolio_id,
                currency=obj.currency,
                movement_date__lte=obj.movement_date,
                movement_type__in=[
                    CashMovementType.MANUAL_DEPOSIT,
                    CashMovementType.MANUAL_WITHDRAWAL,
                ],
                is_reversal=False,
            ).order_by("movement_date", "id")
        )
        reversed_ids = set(
            CashMovement.objects.filter(
                is_reversal=True,
                reverses_id__in=[row.id for row in rows],
            ).values_list("reverses_id", flat=True)
        )
        # Exclude originals already reversed as of this entry (any dated reversal).
        effective = [row for row in rows if row.id not in reversed_ids]
        deposits, withdrawals = known_funding_totals(
            ((row.movement_type, row.amount) for row in effective),
            deposit_types={CashMovementType.MANUAL_DEPOSIT},
            withdrawal_types={CashMovementType.MANUAL_WITHDRAWAL},
        )
        from cash.broker_savings import broker_savings_funding_for_bank_warning

        deposits += broker_savings_funding_for_bank_warning(
            portfolio_id=obj.portfolio_id,
            bank_account_id=obj.bank_account_id,
            currency=obj.currency,
            on_or_before=obj.movement_date,
        )
        return excess_withdrawal_warning(deposits=deposits, withdrawals=withdrawals)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["amount"] = float(instance.amount)
        data["movement_date"] = instance.movement_date.isoformat()
        data["created_at"] = instance.created_at.isoformat()
        data["updated_at"] = instance.updated_at.isoformat()
        if not data.get("description"):
            data["description"] = None
        if not data.get("reversal_reason"):
            data["reversal_reason"] = None
        return data


class ReversalWriteSerializer(serializers.Serializer):
    reversal_date = serializers.DateField(required=False, allow_null=True)
    reason = serializers.CharField()

    def validate_reason(self, value: str) -> str:
        if not (value or "").strip():
            raise serializers.ValidationError("reason is required for audit.")
        return value.strip()


class CashMovementCreateSerializer(serializers.Serializer):
    bank_account_id = serializers.IntegerField()
    movement_type = serializers.ChoiceField(choices=CashMovementType.choices)
    amount = serializers.DecimalField(max_digits=18, decimal_places=4)
    movement_date = serializers.DateField()
    direction = serializers.ChoiceField(
        choices=[("CREDIT", "Credit"), ("DEBIT", "Debit")],
        required=False,
        allow_null=True,
    )
    portfolio_id = serializers.IntegerField(required=False, allow_null=True)
    description = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_movement_type(self, value: str) -> str:
        if value not in MANUAL_API_CASH_MOVEMENT_TYPES:
            raise serializers.ValidationError(
                "Only MANUAL_DEPOSIT, MANUAL_WITHDRAWAL, and ADJUSTMENT are allowed."
            )
        return value

    def validate_amount(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("amount must be greater than zero.")
        return value


class FixedDepositMaturityEstimateQuerySerializer(serializers.Serializer):
    principal_amount = serializers.DecimalField(max_digits=18, decimal_places=4)
    interest_rate_percent = serializers.DecimalField(max_digits=8, decimal_places=4)
    interest_payout_frequency = serializers.ChoiceField(
        choices=InterestPayoutFrequency.choices
    )
    investment_date = serializers.DateField()
    maturity_date = serializers.DateField()

    def validate_principal_amount(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("principal_amount must be greater than zero")
        return value

    def validate_interest_rate_percent(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError("interest_rate_percent must be zero or positive")
        return value


class FixedDepositWriteSerializer(serializers.Serializer):
    portfolio_id = serializers.IntegerField(required=False, allow_null=True)
    bank_account_id = serializers.IntegerField()
    institution_name = serializers.CharField(max_length=255)
    deposit_account_number = serializers.CharField(max_length=128)
    principal_amount = serializers.DecimalField(max_digits=18, decimal_places=4)
    currency = serializers.CharField(max_length=3)
    interest_rate_percent = serializers.DecimalField(max_digits=8, decimal_places=4)
    interest_payout_frequency = serializers.ChoiceField(
        choices=InterestPayoutFrequency.choices
    )
    investment_date = serializers.DateField()
    maturity_date = serializers.DateField()
    nominee_name = serializers.CharField(
        required=False, allow_blank=True, default=""
    )
    comment = serializers.CharField(required=False, allow_blank=True, default="")
    status = serializers.ChoiceField(
        choices=FixedDepositStatus.choices,
        required=False,
        default=FixedDepositStatus.ACTIVE,
    )
    renewal_of_id = serializers.IntegerField(required=False, allow_null=True)
    expected_maturity_value = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )
    maturity_value_note = serializers.CharField(
        required=False, allow_blank=True, default=""
    )

    def validate_principal_amount(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("principal_amount must be greater than zero")
        return value

    def validate_interest_rate_percent(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError("interest_rate_percent must be zero or positive")
        return value

    def validate(self, attrs):
        if attrs.get("portfolio_id") is None:
            raise serializers.ValidationError(
                {
                    "portfolio_id": (
                        "Select the portfolio that should own this Fixed Deposit."
                    )
                }
            )
        inv = attrs.get("investment_date")
        mat = attrs.get("maturity_date")
        if inv and mat and mat <= inv:
            raise serializers.ValidationError(
                {"maturity_date": "Maturity date must be after investment date."}
            )
        expected = attrs.get("expected_maturity_value")
        if expected is not None and expected <= 0:
            raise serializers.ValidationError(
                {"expected_maturity_value": "expected_maturity_value must be positive."}
            )
        return attrs


class FixedDepositUpdateSerializer(serializers.Serializer):
    portfolio_id = serializers.IntegerField(required=False)
    bank_account_id = serializers.IntegerField(required=False)
    institution_name = serializers.CharField(max_length=255, required=False)
    deposit_account_number = serializers.CharField(max_length=128, required=False)
    principal_amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False
    )
    currency = serializers.CharField(max_length=3, required=False)
    interest_rate_percent = serializers.DecimalField(
        max_digits=8, decimal_places=4, required=False
    )
    interest_payout_frequency = serializers.ChoiceField(
        choices=InterestPayoutFrequency.choices, required=False
    )
    investment_date = serializers.DateField(required=False)
    maturity_date = serializers.DateField(required=False)
    nominee_name = serializers.CharField(required=False, allow_blank=True)
    comment = serializers.CharField(required=False, allow_blank=True)
    status = serializers.ChoiceField(
        choices=FixedDepositStatus.choices, required=False
    )
    renewal_of_id = serializers.IntegerField(required=False, allow_null=True)
    expected_maturity_value = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )
    use_auto_maturity_estimate = serializers.BooleanField(required=False, default=False)
    maturity_value_note = serializers.CharField(required=False, allow_blank=True)

    def validate_principal_amount(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("principal_amount must be greater than zero")
        return value

    def validate_interest_rate_percent(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError("interest_rate_percent must be zero or positive")
        return value


class FixedDepositInterestPaymentSerializer(serializers.ModelSerializer):
    fixed_deposit_id = serializers.IntegerField(source="fixed_deposit.id", read_only=True)
    bank_account_id = serializers.IntegerField(source="bank_account.id", read_only=True)
    bank_account_name = serializers.CharField(source="bank_account.name", read_only=True)
    cash_movement_id = serializers.IntegerField(source="cash_movement.id", read_only=True)

    class Meta:
        model = FixedDepositInterestPayment
        fields = (
            "id",
            "fixed_deposit_id",
            "bank_account_id",
            "bank_account_name",
            "payment_date",
            "gross_interest",
            "tax_withheld",
            "net_interest",
            "currency",
            "cash_movement_id",
            "comment",
            "client_request_id",
            "is_reversed",
            "reversed_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["gross_interest"] = float(instance.gross_interest)
        data["tax_withheld"] = float(instance.tax_withheld)
        data["net_interest"] = float(instance.net_interest)
        data["payment_date"] = instance.payment_date.isoformat()
        data["created_at"] = instance.created_at.isoformat()
        data["updated_at"] = instance.updated_at.isoformat()
        data["reversed_at"] = (
            instance.reversed_at.isoformat() if instance.reversed_at else None
        )
        if not data.get("comment"):
            data["comment"] = None
        if not data.get("client_request_id"):
            data["client_request_id"] = None
        return data


class FixedDepositInterestPaymentWriteSerializer(serializers.Serializer):
    payment_date = serializers.DateField()
    gross_interest = serializers.DecimalField(max_digits=18, decimal_places=4)
    tax_withheld = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, default=Decimal("0")
    )
    comment = serializers.CharField(required=False, allow_blank=True, default="")
    client_request_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=64, default=None
    )

    def validate_gross_interest(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("gross_interest must be greater than zero.")
        return value

    def validate_tax_withheld(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError("tax_withheld must be zero or positive.")
        return value

    def validate_client_request_id(self, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    def validate(self, attrs):
        gross = attrs.get("gross_interest")
        tax = attrs.get("tax_withheld", Decimal("0"))
        if gross is not None and tax is not None and tax > gross:
            raise serializers.ValidationError(
                {"tax_withheld": "tax_withheld cannot exceed gross_interest."}
            )
        return attrs


class FixedDepositInterestPaymentUpdateSerializer(serializers.Serializer):
    payment_date = serializers.DateField(required=False)
    gross_interest = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False
    )
    tax_withheld = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False
    )
    comment = serializers.CharField(required=False, allow_blank=True)

    def validate_gross_interest(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("gross_interest must be greater than zero.")
        return value

    def validate_tax_withheld(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError("tax_withheld must be zero or positive.")
        return value

    def validate(self, attrs):
        gross = attrs.get("gross_interest")
        tax = attrs.get("tax_withheld")
        if gross is not None and tax is not None and tax > gross:
            raise serializers.ValidationError(
                {"tax_withheld": "tax_withheld cannot exceed gross_interest."}
            )
        return attrs


class FixedDepositDetailQuerySerializer(serializers.Serializer):
    financial_year = serializers.CharField(required=False, allow_blank=True)
    fy_start = serializers.DateField(required=False)
    fy_end = serializers.DateField(required=False)

    def validate(self, attrs):
        fy = (attrs.get("financial_year") or "").strip()
        fy_start = attrs.get("fy_start")
        fy_end = attrs.get("fy_end")
        if fy and (fy_start or fy_end):
            raise serializers.ValidationError(
                "Use either financial_year or fy_start/fy_end, not both."
            )
        if (fy_start and not fy_end) or (fy_end and not fy_start):
            raise serializers.ValidationError(
                "fy_start and fy_end must be supplied together."
            )
        if fy:
            attrs["financial_year"] = fy
        return attrs


class FixedDepositSettlementSerializer(serializers.ModelSerializer):
    fixed_deposit_id = serializers.IntegerField(source="fixed_deposit.id", read_only=True)
    fixed_deposit_status = serializers.CharField(source="fixed_deposit.status", read_only=True)
    bank_account_id = serializers.IntegerField(source="bank_account.id", read_only=True)
    bank_account_name = serializers.CharField(source="bank_account.name", read_only=True)
    principal_cash_movement_id = serializers.SerializerMethodField()
    interest_cash_movement_id = serializers.SerializerMethodField()

    class Meta:
        model = FixedDepositSettlement
        fields = (
            "id",
            "fixed_deposit_id",
            "fixed_deposit_status",
            "bank_account_id",
            "bank_account_name",
            "settlement_type",
            "settlement_date",
            "principal_returned",
            "gross_interest",
            "tax_withheld",
            "net_interest",
            "total_net_proceeds",
            "currency",
            "principal_cash_movement_id",
            "interest_cash_movement_id",
            "comment",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_principal_cash_movement_id(self, obj: FixedDepositSettlement):
        return obj.principal_cash_movement_id

    def get_interest_cash_movement_id(self, obj: FixedDepositSettlement):
        return obj.interest_cash_movement_id

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["principal_returned"] = float(instance.principal_returned)
        data["gross_interest"] = float(instance.gross_interest)
        data["tax_withheld"] = float(instance.tax_withheld)
        data["net_interest"] = float(instance.net_interest)
        data["total_net_proceeds"] = float(instance.total_net_proceeds)
        data["settlement_date"] = instance.settlement_date.isoformat()
        data["created_at"] = instance.created_at.isoformat()
        data["updated_at"] = instance.updated_at.isoformat()
        if not data.get("comment"):
            data["comment"] = None
        return data


class FixedDepositSettlementWriteSerializer(serializers.Serializer):
    settlement_type = serializers.ChoiceField(choices=FixedDepositSettlementType.choices)
    settlement_date = serializers.DateField()
    principal_returned = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )
    gross_interest = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, default=Decimal("0")
    )
    tax_withheld = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, default=Decimal("0")
    )
    comment = serializers.CharField(required=False, allow_blank=True, default="")
    final_interest_pending = serializers.BooleanField(required=False, default=False)
    pending_expected_date = serializers.DateField(required=False, allow_null=True, default=None)

    def validate_principal_returned(self, value: Decimal | None) -> Decimal | None:
        if value is not None and value < 0:
            raise serializers.ValidationError("principal_returned must be zero or positive.")
        return value

    def validate_gross_interest(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError("gross_interest must be zero or positive.")
        return value

    def validate_tax_withheld(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError("tax_withheld must be zero or positive.")
        return value

    def validate(self, attrs):
        gross = attrs.get("gross_interest", Decimal("0"))
        tax = attrs.get("tax_withheld", Decimal("0"))
        principal = attrs.get("principal_returned")
        if tax > gross:
            raise serializers.ValidationError(
                {"tax_withheld": "tax_withheld cannot exceed gross_interest."}
            )
        _validate_pending_flags(attrs)
        if attrs.get("final_interest_pending"):
            return attrs
        net = gross - tax
        resolved_principal = principal if principal is not None else Decimal("0")
        if resolved_principal + net <= 0 and principal is not None:
            raise serializers.ValidationError(
                "At least one of principal_returned or net_interest must be greater than zero."
            )
        return attrs


def _validate_pending_flags(attrs: dict) -> None:
    if attrs.get("pending_expected_date") and not attrs.get("final_interest_pending"):
        raise serializers.ValidationError(
            {"pending_expected_date": "pending_expected_date requires final_interest_pending."}
        )


class FixedDepositCancelWriteSerializer(serializers.Serializer):
    cancellation_date = serializers.DateField(required=False, allow_null=True)


class FixedDepositRenewalWriteSerializer(serializers.Serializer):
    renewal_date = serializers.DateField()
    new_institution_name = serializers.CharField(required=False, allow_blank=True)
    new_deposit_account_number = serializers.CharField()
    new_principal_amount = serializers.DecimalField(max_digits=18, decimal_places=4)
    new_interest_rate_percent = serializers.DecimalField(max_digits=8, decimal_places=4)
    new_interest_payout_frequency = serializers.ChoiceField(
        choices=InterestPayoutFrequency.choices
    )
    new_investment_date = serializers.DateField(required=False, allow_null=True)
    new_maturity_date = serializers.DateField()
    nominee_name = serializers.CharField(required=False, allow_blank=True)
    comment = serializers.CharField(required=False, allow_blank=True, default="")
    gross_interest = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, default=Decimal("0")
    )
    tax_withheld = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, default=Decimal("0")
    )
    cash_payout_amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, default=Decimal("0")
    )
    direct_reinvest_amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )
    final_interest_pending = serializers.BooleanField(required=False, default=False)
    pending_expected_date = serializers.DateField(required=False, allow_null=True, default=None)

    def validate_new_principal_amount(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("new_principal_amount must be greater than zero.")
        return value

    def validate_new_interest_rate_percent(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError(
                "new_interest_rate_percent must be zero or positive."
            )
        return value

    def validate_gross_interest(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError("gross_interest must be zero or positive.")
        return value

    def validate_tax_withheld(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError("tax_withheld must be zero or positive.")
        return value

    def validate_cash_payout_amount(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError("cash_payout_amount must be zero or positive.")
        return value

    def validate_direct_reinvest_amount(self, value: Decimal | None) -> Decimal | None:
        if value is not None and value <= 0:
            raise serializers.ValidationError(
                "direct_reinvest_amount must be greater than zero."
            )
        return value

    def validate(self, attrs):
        gross = attrs.get("gross_interest", Decimal("0"))
        tax = attrs.get("tax_withheld", Decimal("0"))
        if tax > gross:
            raise serializers.ValidationError(
                {"tax_withheld": "tax_withheld cannot exceed gross_interest."}
            )
        _validate_pending_flags(attrs)
        new_principal = attrs["new_principal_amount"]
        direct = attrs.get("direct_reinvest_amount")
        if direct is not None and direct != new_principal:
            raise serializers.ValidationError(
                {
                    "direct_reinvest_amount": (
                        "direct_reinvest_amount must match new_principal_amount "
                        "for direct rollover renewals."
                    )
                }
            )
        investment_date = attrs.get("new_investment_date") or attrs["renewal_date"]
        attrs["new_investment_date"] = investment_date
        if attrs["new_maturity_date"] <= investment_date:
            raise serializers.ValidationError(
                {"new_maturity_date": "new_maturity_date must be after new_investment_date."}
            )
        return attrs


def fixed_deposit_pending_payout_payload(pending: FixedDepositPendingPayout) -> dict:
    """Pending payout with originating term context for scoped lists (#45)."""
    fd = pending.fixed_deposit
    body = pending_payout_summary(pending)
    body.update(
        {
            "portfolio_id": fd.portfolio_id,
            "portfolio_name": fd.portfolio.name,
            "bank_account_id": pending.bank_account_id,
            "bank_account_name": pending.bank_account.name,
            "institution_name": fd.institution_name,
            "deposit_account_number": fd.deposit_account_number,
            "fixed_deposit_status": fd.status,
            "maturity_date": fd.maturity_date.isoformat(),
            "principal_amount": float(fd.principal_amount),
            "client_request_id": pending.client_request_id or None,
            "comment": pending.comment or None,
            "created_at": pending.created_at.isoformat(),
            "updated_at": pending.updated_at.isoformat(),
        }
    )
    return body


class FixedDepositPendingPayoutConfirmSerializer(serializers.Serializer):
    payment_date = serializers.DateField()
    gross_interest = serializers.DecimalField(max_digits=18, decimal_places=4)
    tax_withheld = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, default=Decimal("0")
    )
    comment = serializers.CharField(required=False, allow_blank=True, default="")
    client_request_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=64, default=None
    )

    def validate_gross_interest(self, value: Decimal) -> Decimal:
        if value <= 0:
            raise serializers.ValidationError("gross_interest must be greater than zero.")
        return value

    def validate_tax_withheld(self, value: Decimal) -> Decimal:
        if value < 0:
            raise serializers.ValidationError("tax_withheld must be zero or positive.")
        return value

    def validate_client_request_id(self, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    def validate(self, attrs):
        if attrs.get("tax_withheld", Decimal("0")) > attrs["gross_interest"]:
            raise serializers.ValidationError(
                {"tax_withheld": "tax_withheld cannot exceed gross_interest."}
            )
        return attrs


class FixedDepositPendingPayoutResolveSerializer(serializers.Serializer):
    comment = serializers.CharField(max_length=1000, trim_whitespace=True)
