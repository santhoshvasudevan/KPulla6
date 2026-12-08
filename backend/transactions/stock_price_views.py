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
