from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from portfolios.holdings_service import HoldingsValidationError, validate_display_currency
from portfolios.models import ContributionEvidenceRecord
from portfolios.reconciliation_service import (
    CheckpointSupersessionError,
    EvidenceValidationError,
    build_reconciliation_report,
    create_checkpoint,
    create_coverage_confirmation,
    create_evidence,
    supersede_checkpoint,
)
from portfolios.scope import PortfolioScopeError, resolve_portfolio_scope
from portfolios.services import PortfolioNotFoundError


class _CheckpointWriteSerializer(serializers.Serializer):
    checkpoint_date = serializers.DateField()
    opening_date = serializers.DateField()
    currency = serializers.CharField(max_length=3)
    opening_cash_native = serializers.DecimalField(max_digits=18, decimal_places=4)
    closing_cash_native = serializers.DecimalField(max_digits=18, decimal_places=4)
    account_kind = serializers.ChoiceField(choices=["BROKER", "BANK"], default="BROKER")
    bank_account_id = serializers.IntegerField(required=False, allow_null=True)
    portfolio_id = serializers.IntegerField(required=False, allow_null=True)
    evidence_reference = serializers.CharField(required=False, allow_blank=True, default="")
    note = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs):
        if attrs["opening_date"] > attrs["checkpoint_date"]:
            raise serializers.ValidationError("opening_date must be on or before checkpoint_date")
        if attrs.get("account_kind") == "BANK" and not attrs.get("bank_account_id"):
            raise serializers.ValidationError({"bank_account_id": "Required for BANK checkpoints."})
        return attrs


class _CheckpointSupersedeSerializer(_CheckpointWriteSerializer):
    correction_reason = serializers.CharField(max_length=2000)


class _EvidenceWriteSerializer(serializers.Serializer):
    classification = serializers.ChoiceField(choices=[c[0] for c in ContributionEvidenceRecord.CLASSIFICATION_CHOICES])
    source_identity = serializers.CharField(max_length=128)
    counterpart_identity = serializers.CharField(required=False, allow_blank=True, default="")
    evidence_reference = serializers.CharField(required=False, allow_blank=True, default="")
    note = serializers.CharField(required=False, allow_blank=True, default="")


class _ConfirmationWriteSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["complete_from_inception", "reconciled_since_date", "needs_review"])
    reviewed_revision = serializers.CharField(max_length=64)
    evidence_summary = serializers.CharField(required=False, allow_blank=True, default="")


def _resolve_scope(request):
    portfolio_id_param = request.query_params.get("portfolio_id")
    portfolio_id = None
    if portfolio_id_param is not None:
        portfolio_id = int(portfolio_id_param)
    return resolve_portfolio_scope(
        request.user,
        portfolio_scope=request.query_params.get("portfolio_scope"),
        portfolio_id=portfolio_id,
    )


class PortfolioReconciliationReportView(APIView):
    def get(self, request):
        display_currency = request.query_params.get("display_currency")
        if display_currency is None:
            from settings_app.services import get_settings
            display_currency = get_settings(request.user).display_currency
        try:
            display_currency = validate_display_currency(display_currency)
            scope = _resolve_scope(request)
        except (PortfolioScopeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except HoldingsValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        report = build_reconciliation_report(
            user=request.user,
            scope=scope,
            display_currency=display_currency,
        )
        payload = {
            "revision": report.revision,
            "status": report.status,
            "coverage_since": report.coverage_since,
            "net_contributions": report.net_contributions,
            "warnings": report.warnings,
            "checkpoint": report.checkpoint,
            "checkpoints": report.checkpoints,
            "checkpoint_history": report.checkpoint_history,
            "evidence": report.evidence,
            "blockers": report.blockers,
            "evidence_candidates": report.evidence_candidates,
            "unresolved_adjustments": report.unresolved_adjustments,
            "account_findings": report.account_findings,
            "savings_funding_review": report.savings_funding_review,
        }
        return Response(payload)


class PortfolioReconciliationCheckpointView(APIView):
    def post(self, request):
        serializer = _CheckpointWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            scope = _resolve_scope(request)
            obj = create_checkpoint(user=request.user, scope=scope, validated=serializer.validated_data)
        except (PortfolioScopeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response({"id": obj.id}, status=status.HTTP_201_CREATED)


class PortfolioReconciliationCheckpointSupersedeView(APIView):
    def post(self, request, checkpoint_id: int):
        serializer = _CheckpointSupersedeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            scope = _resolve_scope(request)
            obj = supersede_checkpoint(
                user=request.user,
                scope=scope,
                checkpoint_id=checkpoint_id,
                validated=serializer.validated_data,
            )
        except CheckpointSupersessionError as exc:
            code = str(exc)
            if code == "checkpoint_already_superseded":
                return Response(
                    {
                        "detail": (
                            "This checkpoint was already superseded; "
                            "refresh and correct the active checkpoint."
                        )
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            if "not found" in code.lower():
                return Response({"detail": code}, status=status.HTTP_404_NOT_FOUND)
            return Response({"detail": code}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except (PortfolioScopeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response({"id": obj.id, "supersedes_id": checkpoint_id}, status=status.HTTP_201_CREATED)


class PortfolioReconciliationEvidenceView(APIView):
    def post(self, request):
        serializer = _EvidenceWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            scope = _resolve_scope(request)
            obj = create_evidence(
                user=request.user,
                scope=scope,
                **serializer.validated_data,
            )
        except EvidenceValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except (PortfolioScopeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response({"id": obj.id}, status=status.HTTP_201_CREATED)


class PortfolioReconciliationConfirmView(APIView):
    def post(self, request):
        serializer = _ConfirmationWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            scope = _resolve_scope(request)
        except (PortfolioScopeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        display_currency = request.query_params.get("display_currency")
        if display_currency is None:
            from settings_app.services import get_settings
            display_currency = get_settings(request.user).display_currency
        try:
            display_currency = validate_display_currency(display_currency)
            obj = create_coverage_confirmation(
                user=request.user,
                scope=scope,
                status=serializer.validated_data["status"],
                reviewed_revision=serializer.validated_data["reviewed_revision"],
                evidence_summary=serializer.validated_data.get("evidence_summary", ""),
                display_currency=display_currency,
            )
        except ValueError as exc:
            code = str(exc)
            if code == "stale_review_revision":
                return Response(
                    {"detail": "Stale review revision; refresh report before confirming."},
                    status=status.HTTP_409_CONFLICT,
                )
            if code.startswith("confirmation_blocked:"):
                return Response(
                    {
                        "detail": "Confirmation blocked by unresolved review issues.",
                        "blockers": code.split(":", 1)[1].split(",") if ":" in code else [],
                    },
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            if code.startswith("complete_from_inception"):
                return Response(
                    {"detail": code.replace("_", " ")},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            raise
        return Response({"id": obj.id}, status=status.HTTP_201_CREATED)
