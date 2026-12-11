from __future__ import annotations

from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework import serializers

from market_data.nav_refresh import market_data_sync_response_payload, run_mutual_fund_nav_refresh
from market_data.price_lookup import normalize_asset_symbol
from market_data.services.benchmark_sync import list_enabled_benchmark_indices
from market_data.services.market_data_sync import sync_all_market_data
from market_data.services.price_sync import sync_stock_prices


class NavLookupView(APIView):
    """Read an exact-date INR NAV from cache; never contact a provider."""

    def get(self, request: Request) -> Response:
        from transactions.mf_nav_validation import cached_nav_for_date
        from market_data.nav_lookup import normalize_scheme_code

        class Query(serializers.Serializer):
            scheme_code = serializers.CharField(max_length=32)
            nav_date = serializers.DateField()

        query = Query(data=request.query_params)
        query.is_valid(raise_exception=True)
        scheme = normalize_scheme_code(query.validated_data["scheme_code"])
        if not scheme:
            return Response({"detail": "scheme_code is required"}, status=400)
        day = query.validated_data["nav_date"]
        nav = cached_nav_for_date(scheme_code=scheme, nav_date=day)
        return Response({"scheme_code": scheme, "nav_date": day.isoformat(),
                         "nav": str(nav) if nav is not None else None,
                         "status": "available" if nav is not None else "missing"})


class MutualFundSchemeSearchView(APIView):
    """Search stored scheme names. Never calls a market-data provider."""

    def get(self, request: Request) -> Response:
        from market_data.scheme_search import (
            SchemeQueryError,
            search_stored_schemes,
            validated_scheme_query,
        )

        try:
            query = validated_scheme_query(request.query_params.get("q", ""))
        except SchemeQueryError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(search_stored_schemes(query))


class NavFetchMissingView(APIView):
    """Explicit exact-date MFAPI fetch after a confirmed NAV cache miss; never writes transactions."""

    def post(self, request: Request) -> Response:
        from market_data.services.missing_nav_fetch import (
            MissingNavFetchConflict,
            MissingNavFetchRequestError,
            fetch_missing_mutual_fund_nav,
        )

        class Body(serializers.Serializer):
            scheme_code = serializers.CharField(max_length=32)
            nav_date = serializers.DateField()

        body = Body(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            result = fetch_missing_mutual_fund_nav(
                scheme_code=body.validated_data["scheme_code"],
                nav_date=body.validated_data["nav_date"],
                user_id=request.user.id,
            )
        except MissingNavFetchRequestError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except MissingNavFetchConflict as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(result.as_payload())


class NavProvisionalPreviewView(APIView):
    """
    Backend Market Value for an eligible provisional BUY/SELL NAV, plus SELL proceeds and
    tax gap when paid value and fees are given; read-only, never contacts a provider.
    """

    def post(self, request: Request) -> Response:
        from finance.mutual_fund_valuation import (
            PROVISIONAL_USER,
            calculate_mutual_fund_market_value,
        )
        from market_data.nav_lookup import normalize_scheme_code
        from transactions.cash_settlement import mf_sell_settlement_preview
        from transactions.mf_provisional import ProvisionalNavError, resolve_provisional_authority
        from transactions.services import TransactionNotFoundError, get_transaction

        class Body(serializers.Serializer):
            scheme_code = serializers.CharField(max_length=32)
            nav_date = serializers.DateField()
            provisional_nav = serializers.DecimalField(max_digits=18, decimal_places=6)
            units_allotted = serializers.DecimalField(max_digits=18, decimal_places=8)
            type = serializers.ChoiceField(choices=["BUY", "SELL"], required=False, default="BUY")
            paid_value = serializers.DecimalField(
                max_digits=18, decimal_places=4, required=False, allow_null=True, min_value=0
            )
            fees = serializers.DecimalField(
                max_digits=18, decimal_places=4, required=False, allow_null=True, min_value=0
            )
            actual_cash_received = serializers.DecimalField(
                max_digits=18, decimal_places=4, required=False, allow_null=True, min_value=0
            )
            attempt_id = serializers.UUIDField(required=False, allow_null=True)
            transaction_id = serializers.IntegerField(required=False, allow_null=True)

        body = Body(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        scheme = normalize_scheme_code(data["scheme_code"])
        units = data["units_allotted"]
        if not scheme:
            return Response({"detail": "scheme_code is required"}, status=status.HTTP_400_BAD_REQUEST)
        if units <= 0:
            return Response({"detail": "units_allotted must be greater than 0"},
                            status=status.HTTP_400_BAD_REQUEST)
        existing = None
        if data.get("transaction_id") is not None:
            try:
                txn = get_transaction(request.user, data["transaction_id"])
            except TransactionNotFoundError:
                return Response({"detail": "Transaction not found"}, status=status.HTTP_404_NOT_FOUND)
            existing = getattr(txn, "mutual_fund_detail", None)
        try:
            authority = resolve_provisional_authority(
                {"provisional_nav": data["provisional_nav"],
                 "provisional_attempt_id": data.get("attempt_id")},
                user_id=request.user.id,
                scheme_code=scheme,
                nav_date=data["nav_date"],
                txn_type=data["type"],
                existing=existing,
                require_confirmations=False,
            )
        except ProvisionalNavError as exc:
            code = status.HTTP_409_CONFLICT if exc.code == "cache_available" else status.HTTP_400_BAD_REQUEST
            return Response({"detail": str(exc), "code": exc.code}, status=code)
        market_value = calculate_mutual_fund_market_value(authority.nav, units)
        payload = {
            "scheme_code": scheme,
            "nav_date": data["nav_date"].isoformat(),
            "nav": str(authority.nav),
            "units_allotted": str(units),
            "market_value": str(market_value),
            "nav_source": PROVISIONAL_USER,
            "status": "provisional",
        }
        if data["type"] == "SELL" and data.get("paid_value") is not None and data.get("fees") is not None:
            actual = data.get("actual_cash_received") or None
            sell = mf_sell_settlement_preview(
                paid_value=data["paid_value"],
                units_allotted=units,
                nav=authority.nav,
                fees=data["fees"],
                actual_cash_received=actual,
            )
            payload["type"] = "SELL"
            payload["calculated_proceeds"] = str(sell["calculated_proceeds"]) if sell else None
            payload["tax_withheld"] = str(sell["tax_withheld"]) if sell else None
            payload["tax_released"] = str(sell["tax_released"]) if sell else None
        return Response(payload)


class NavAmountPreviewView(APIView):
    """Cached NAV × units and the payment gap. Never calls a provider or writes."""

    def post(self, request: Request) -> Response:
        from transactions.mf_amount_preview import preview_mutual_fund_amount
        from market_data.nav_lookup import normalize_scheme_code

        class Body(serializers.Serializer):
            scheme_code = serializers.CharField(max_length=32)
            nav_date = serializers.DateField()
            investment_date = serializers.DateField()
            units_allotted = serializers.DecimalField(max_digits=18, decimal_places=8)
            paid_value = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)
            type = serializers.ChoiceField(choices=["BUY", "SELL"])
            statement_nav = serializers.DecimalField(
                max_digits=18, decimal_places=6, required=False, allow_null=True
            )

        body = Body(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        scheme = normalize_scheme_code(data["scheme_code"])
        if not scheme:
            return Response({"detail": "scheme_code is required"}, status=status.HTTP_400_BAD_REQUEST)
        if data["units_allotted"] <= 0:
            return Response(
                {"detail": "units_allotted must be greater than 0"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            preview_mutual_fund_amount(
                scheme_code=scheme,
                nav_date=data["nav_date"],
                investment_date=data["investment_date"],
                units=data["units_allotted"],
                paid_value=data["paid_value"],
                txn_type=data["type"],
                statement_nav=data.get("statement_nav"),
            )
        )


class PricesRefreshView(APIView):
    """
    Manual historical price refresh (synchronous).
    May call external market-data APIs; not used during holdings/dashboard reads.
    """

    def post(self, request: Request) -> Response:
        body = request.data if isinstance(request.data, dict) else {}
        raw_symbols = body.get("symbols")
        only_symbols = None
        if raw_symbols:
            only_symbols = {
                normalize_asset_symbol(s) for s in raw_symbols if s
            }
        sync_stock_prices(only_symbols=only_symbols)
        return Response(
            {"message": "Price sync scheduled"},
            status=status.HTTP_202_ACCEPTED,
        )


class NavRefreshView(APIView):
    """
    Manual mutual fund NAV refresh (synchronous).
    May call external NAV provider; not used during holdings/dashboard reads.
    """

    def post(self, request: Request) -> Response:
        body = request.data if isinstance(request.data, dict) else {}
        raw_codes = body.get("scheme_codes")
        scheme_codes = None
        if raw_codes:
            scheme_codes = [str(c) for c in raw_codes if c]
        payload = run_mutual_fund_nav_refresh(scheme_codes=scheme_codes)
        return Response(payload, status=status.HTTP_202_ACCEPTED)


class BenchmarkIndicesView(APIView):
    def get(self, request: Request) -> Response:
        return Response({"indices": list_enabled_benchmark_indices()})


class PortfolioForceSyncView(APIView):
    """
    Full market-data sync: stock prices + benchmark indices + FX + mutual fund NAVs.
    Runs synchronously in the request thread (no Celery/RQ).
    """

    def post(self, request: Request) -> Response:
        result = sync_all_market_data()
        return Response(
            market_data_sync_response_payload(result),
            status=status.HTTP_202_ACCEPTED,
        )


class StockSearchView(APIView):
    def get(self, request):
        from market_data.stock_search import search_stocks
        try:
            return Response(search_stocks(request.user, request.query_params.get("q")))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
