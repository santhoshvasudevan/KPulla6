from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from market_data.models import Asset, AssetType
from transactions.stock_price_checks import cached_check

class StockPricePreviewView(APIView):
    def post(self,request):
        class Input(serializers.Serializer):
            stock_asset_id=serializers.IntegerField(required=False,allow_null=True)
            date=serializers.DateField()
            price_per_share=serializers.DecimalField(max_digits=18,decimal_places=6,min_value=0)
            currency=serializers.CharField(max_length=3)
            stock_session=serializers.ChoiceField(choices=['REGULAR','EXTENDED','UNKNOWN'],default='UNKNOWN')
        s=Input(data=request.data);s.is_valid(raise_exception=True);d=s.validated_data
        asset=None
        if d.get('stock_asset_id') is not None:
            asset=Asset.objects.filter(pk=d['stock_asset_id'],is_active=True,asset_type__in=[AssetType.STOCK,AssetType.ETF]).first()
            if asset is None:return Response({'detail':'Selected stock listing is not available.'},status=400)
        return Response(cached_check(asset=asset,price=d['price_per_share'],currency=d['currency'].upper(),day=d['date'],session=d['stock_session']))


class StockPriceExceptionView(APIView):
    """Accept one owned statement price against a pinned comparison snapshot."""
    def post(self, request, transaction_id):
        from django.db import transaction
        from django.shortcuts import get_object_or_404
        from django.utils import timezone
        from transactions.models import StockTransactionIdentity
        from transactions.stock_price_checks import public_check, snapshot_revision

        class Input(serializers.Serializer):
            revision = serializers.CharField(max_length=64)
            reason = serializers.CharField(max_length=512, trim_whitespace=True)

        s = Input(data=request.data)
        s.is_valid(raise_exception=True)
        with transaction.atomic():
            # Lock the economic record before its identity, matching ordinary writes.
            from transactions.models import Transaction
            get_object_or_404(Transaction.objects.select_for_update(), pk=transaction_id, portfolio__user=request.user)
            identity = get_object_or_404(
                StockTransactionIdentity.objects.select_for_update().select_related('transaction'),
                transaction_id=transaction_id, transaction__portfolio__user=request.user,
            )
            if s.validated_data['revision'] != snapshot_revision(identity):
                return Response({'detail': 'The transaction changed. Refresh before reviewing.'}, status=409)
            if identity.price_check.get('status') not in {'price_mismatch', 'unavailable'}:
                return Response({'detail': 'This price has no unresolved comparison.'}, status=409)
            comparison = identity.price_check
            from transactions.models import StockPriceExceptionAudit
            StockPriceExceptionAudit.objects.create(identity=identity, actor=request.user,
                reason=s.validated_data['reason'], revision=s.validated_data['revision'], comparison=comparison)
            identity.price_check = {
                **comparison, 'status': 'reviewed_exception', 'comparison': comparison,
                'review': {'reason': s.validated_data['reason'], 'actor_id': request.user.pk,
                           'reviewed_at': timezone.now().isoformat()},
            }
            identity.price_check_revision += 1
            identity.save(update_fields=['price_check', 'price_check_revision'])
            return Response(public_check(identity))


class StockPriceFetchView(APIView):
    def post(self, request):
        from django.utils import timezone
        from market_data.services.stock_reference_fetch import fetch_missing_reference
        class Input(serializers.Serializer):
            stock_asset_id = serializers.IntegerField()
            date = serializers.DateField()
        s = Input(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        if d['date'] > timezone.localdate():
            return Response({'detail': 'Cannot fetch a future trading date.'}, status=400)
        from django.shortcuts import get_object_or_404
        asset = get_object_or_404(Asset, pk=d['stock_asset_id'], is_active=True,
                                 asset_type__in=[AssetType.STOCK, AssetType.ETF])
        return Response(fetch_missing_reference(asset, d['date']))
