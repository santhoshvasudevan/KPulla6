from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated
from debt import savings_funding
from portfolios.scope import resolve_portfolio_scope, PortfolioScopeError
from portfolios.services import PortfolioNotFoundError

class ReviewQuery(serializers.Serializer):
    portfolio_id = serializers.IntegerField(min_value=1, required=False)
    portfolio_scope = serializers.ChoiceField(choices=['all'], required=False)

class ReviewPreview(serializers.Serializer):
    movement_id = serializers.IntegerField(min_value=1)
    classification = serializers.ChoiceField(choices=['external','unresolved'])
    reason = serializers.CharField(max_length=4000, allow_blank=False)
    evidence_reference = serializers.CharField(max_length=1000, allow_blank=False)
    revision = serializers.CharField(max_length=64)

class ReviewConfirm(serializers.Serializer):
    token = serializers.CharField(max_length=16000)
    client_request_id = serializers.CharField(max_length=128)

def error(exc):
    return Response({'detail': exc.detail, 'code': exc.code}, status=exc.status)

class SavingsFundingReviewView(APIView):
    permission_classes = [IsAuthenticated]
    def get(self, request):
        query = ReviewQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            scope = resolve_portfolio_scope(request.user, **query.validated_data)
            return Response(savings_funding.list_review(request.user, scope))
        except PortfolioNotFoundError as exc:
            return Response({'detail': str(exc)}, status=404)
        except PortfolioScopeError as exc:
            return Response({'detail': str(exc)}, status=422)

class SavingsFundingPreviewView(APIView):
    permission_classes = [IsAuthenticated]
    def post(self, request):
        data = ReviewPreview(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            return Response(savings_funding.preview(request.user, **data.validated_data))
        except savings_funding.FundingReviewError as exc:
            return error(exc)

class SavingsFundingConfirmView(APIView):
    permission_classes = [IsAuthenticated]
    def post(self, request):
        data = ReviewConfirm(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            result = savings_funding.confirm(request.user, **data.validated_data)
            return Response(result, status=200 if result['replayed'] else 201)
        except savings_funding.FundingReviewError as exc:
            return error(exc)
