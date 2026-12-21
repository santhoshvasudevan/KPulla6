from decimal import Decimal

from rest_framework import serializers

from settings_app.models import DashboardDefaultScope
from settings_app.services import is_valid_display_currency, resolve_dashboard_default


class SettingsSerializer(serializers.Serializer):
    tax_rate_percentage = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        coerce_to_string=False,
    )
    display_currency = serializers.CharField(max_length=3)
    dashboard_default_scope = serializers.CharField(max_length=16)
    dashboard_default_portfolio_id = serializers.IntegerField(allow_null=True)

    def to_representation(self, instance):
        scope, portfolio_id = resolve_dashboard_default(instance)
        return {
            "tax_rate_percentage": float(instance.tax_rate_percentage),
            "display_currency": instance.display_currency,
            "dashboard_default_scope": scope,
            "dashboard_default_portfolio_id": portfolio_id,
        }


class SettingsUpdateSerializer(serializers.Serializer):
    tax_rate_percentage = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        coerce_to_string=False,
    )
    display_currency = serializers.CharField(max_length=3, required=False)
    dashboard_default_scope = serializers.ChoiceField(
        choices=DashboardDefaultScope.choices,
        required=False,
    )
    dashboard_default_portfolio_id = serializers.IntegerField(
        required=False,
        allow_null=True,
    )

    def validate_display_currency(self, value):
        normalized = (value or "").strip().upper()
        if not is_valid_display_currency(normalized):
            raise serializers.ValidationError(f"Unsupported currency: {normalized}")
        return normalized

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("At least one field must be provided.")
        scope = attrs.get("dashboard_default_scope")
        portfolio_id = attrs.get("dashboard_default_portfolio_id", serializers.empty)
        if portfolio_id is not serializers.empty and scope is None:
            raise serializers.ValidationError(
                "dashboard_default_scope is required when dashboard_default_portfolio_id is supplied."
            )
        if scope == DashboardDefaultScope.ALL and portfolio_id not in (
            serializers.empty,
            None,
        ):
            raise serializers.ValidationError(
                "dashboard_default_portfolio_id must be empty when dashboard_default_scope is all."
            )
        if scope == DashboardDefaultScope.PORTFOLIO and (
            portfolio_id is serializers.empty or portfolio_id is None
        ):
            raise serializers.ValidationError(
                "dashboard_default_portfolio_id is required when dashboard_default_scope is portfolio."
            )
        return attrs
