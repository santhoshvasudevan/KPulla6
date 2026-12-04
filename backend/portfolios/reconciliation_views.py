from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from portfolios.holdings_service import HoldingsValidationError, validate_display_currency
from portfolios.models import ContributionCoverageCheckpoint, ContributionEvidenceRecord
from portfolios.reconciliation_service import (
    build_reconciliation_report,
    create_coverage_confirmation,
)
from portfolios.scope import PortfolioScopeError, resolve_portfolio_scope
from portfolios.services import PortfolioNotFoundError


class _CheckpointWriteSerializer(serializers.Serializer):
    checkpoint_date = serializers.DateField()
    currency = serializers.CharField(max_length=3)
    opening_cash_native = serializers.DecimalField(max_digits=18, decimal_places=4)
    closing_cash_native = serializers.DecimalField(max_digits=18, decimal_places=4)
    evidence_reference = serializers.CharField(required=False, allow_blank=True, default="")
    note = serializers.CharField(required=False, allow_blank=True, default="")


class _EvidenceWriteSerializer(serializers.Serializer):
    classification = serializers.ChoiceField(choices=[c[0] for c in ContributionEvidenceRecord.CLASSIFICATION_CHOICES])
    source_identity = serializers.CharField(max_length=128)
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
            "evidence": report.evidence,
            "blockers": report.blockers,
        }
        return Response(payload)


class PortfolioReconciliationCheckpointView(APIView):
    def post(self, request):
        serializer = _CheckpointWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            scope = _resolve_scope(request)
        except (PortfolioScopeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        obj = ContributionCoverageCheckpoint.objects.create(
            user=request.user,
            portfolio_id=scope.portfolio_ids[0] if scope.kind == "single" else None,
            scope_kind="single" if scope.kind == "single" else "all",
            created_by=request.user,
            **serializer.validated_data,
        )
        return Response({"id": obj.id}, status=status.HTTP_201_CREATED)


class PortfolioReconciliationEvidenceView(APIView):
    def post(self, request):
        serializer = _EvidenceWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            scope = _resolve_scope(request)
        except (PortfolioScopeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        obj = ContributionEvidenceRecord.objects.create(
            user=request.user,
            portfolio_id=scope.portfolio_ids[0] if scope.kind == "single" else None,
            scope_kind="single" if scope.kind == "single" else "all",
            reviewed_by=request.user,
            **serializer.validated_data,
        )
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
            if code.startswith("complete_from_inception"):
                return Response(
                    {"detail": code.replace("_", " ")},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            raise
        return Response({"id": obj.id}, status=status.HTTP_201_CREATED)


