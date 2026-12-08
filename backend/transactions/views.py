from django.db import IntegrityError
from datetime import date, datetime

from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from cash.services import (
    CashValidationError,
    FutureCashImpactError,
    InsufficientCashError,
    TRANSACTION_FUTURE_CASH_IMPACT_DETAIL,
    future_cash_impact_payload,
)
from portfolios.scope import PortfolioScopeError
from portfolios.services import PortfolioNotFoundError
from transactions.statement_correction import (
    StatementCorrectionError,
    apply_statement_correction,
    get_statement_correction,
    list_statement_correction_candidates,
    preview_statement_correction,
)
from transactions.broker_stock_import import (
    BrokerImportError,
    apply_broker_stock_import,
    link_broker_transfer_components,
    list_unmatched_broker_transfers,
    preview_broker_stock_import,
)
from transactions.models import MutualFundTransactionDetail
from transactions.transaction_review import list_transaction_reviews
from transactions.pending_mf_purchase import (
    PendingPurchaseError,
    pending_purchase_payload,
    record_pending_mf_purchase,
)
from transactions.pending_mf_completion import (
    _completion_payload,
    confirm_pending_mf_completion,
    preview_pending_mf_completion,
)
from transactions.pending_mf_redemption import (
    PendingRedemptionError,
    correct_redemption,
    confirm_redemption_receipt,
    confirm_redemption_verification,
    preview_redemption_receipt,
    preview_redemption_verification,
    record_pending_mf_redemption,
    redemption_payload,
)
from transactions.mutual_fund_services import (
    create_mutual_fund_transaction,
    update_mutual_fund_transaction,
)
from transactions.csv_cash_preview import CsvImportCashPreviewRequired, preview_to_response_dict
from transactions.serializers import (
    CsvCashPreviewResponseSerializer,
    CsvImportResponseSerializer,
    MutualFundTransactionWriteSerializer,
    TransactionListSerializer,
    TransactionSerializer,
    TransactionWriteSerializer,
)
from transactions.mf_unit_guard import InsufficientUnitsError
from transactions.services import (
    PAIRED_SECURITY_MIGRATION_TYPES,
    SECURITY_MIGRATION_PUBLIC_CODE,
    SECURITY_MIGRATION_PUBLIC_DETAIL,
    AppliedBrokerImportError,
    CsvImportAborted,
    SecurityMigrationPostingError,
    TransactionNotFoundError,
    TransactionValidationError,
    create_transaction,
    delete_transaction,
    get_transaction,
    get_transaction_filter_options,
    import_transactions_from_csv,
    list_transactions,
    preview_csv_cash_for_import,
    update_transaction,
)


def _parse_date_param(value: str | None) -> date | None:
    if value is None or value == "":
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValueError(f"Invalid date '{value}'. Use YYYY-MM-DD.")


def _insufficient_units_response(exc: InsufficientUnitsError) -> Response:
    return Response(
        {
            "detail": str(exc),
            "code": exc.code,
            "requested": exc.requested,
            "available": exc.available,
            "date": exc.date.isoformat(),
            "scope": exc.scope,
        },
        status=status.HTTP_400_BAD_REQUEST,
    )


def _insufficient_cash_response(exc: InsufficientCashError) -> Response:
    return Response(
        {
            "detail": str(exc),
            "required": float(exc.required),
            "available": float(exc.available),
            "shortfall": float(exc.shortfall),
            "currency": exc.currency,
        },
        status=status.HTTP_400_BAD_REQUEST,
    )


def _future_cash_impact_response(exc: FutureCashImpactError) -> Response:
    return Response(
        future_cash_impact_payload(
            exc.impact,
            detail=TRANSACTION_FUTURE_CASH_IMPACT_DETAIL,
        ),
        status=status.HTTP_409_CONFLICT,
    )


def _security_migration_error_response(exc: SecurityMigrationPostingError) -> Response:
    body = {"detail": str(exc), "code": exc.code}
    if exc.errors:
        body["errors"] = exc.errors
    return Response(body, status=status.HTTP_400_BAD_REQUEST)


def _public_security_migration_type(value) -> bool:
    return isinstance(value, str) and value.strip().upper() in PAIRED_SECURITY_MIGRATION_TYPES


def _public_security_migration_response(payload) -> Response | None:
    raw = payload.get("type") if hasattr(payload, "get") else None
    if not _public_security_migration_type(raw):
        return None
    return _security_migration_error_response(SecurityMigrationPostingError())


def _stable_security_migration_response(errors) -> Response | None:
    if not isinstance(errors, dict):
        return None
    code = errors.get("code")
    detail = errors.get("detail")
    if isinstance(code, (list, tuple)):
        code = code[0] if code else None
    if isinstance(detail, (list, tuple)):
        detail = detail[0] if detail else None
    if str(code) == SECURITY_MIGRATION_PUBLIC_CODE:
        return Response(
            {
                "detail": str(detail or SECURITY_MIGRATION_PUBLIC_DETAIL),
                "code": SECURITY_MIGRATION_PUBLIC_CODE,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    messages = errors.get("non_field_errors") or []
    text = " ".join(str(item) for item in messages)
    if "verified native broker security migration" not in text:
        return None
    return _security_migration_error_response(SecurityMigrationPostingError())


def _transaction_write_error_response(exc: Exception) -> Response | None:
    if isinstance(exc, SecurityMigrationPostingError):
        return _security_migration_error_response(exc)
    if isinstance(exc, PortfolioNotFoundError):
        return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
    if isinstance(exc, InsufficientUnitsError):
        return _insufficient_units_response(exc)
    if isinstance(exc, InsufficientCashError):
        return _insufficient_cash_response(exc)
    if isinstance(exc, FutureCashImpactError):
        return _future_cash_impact_response(exc)
    if isinstance(exc, AppliedBrokerImportError):
        return Response(
            {"detail": str(exc), "code": exc.code},
            status=status.HTTP_409_CONFLICT,
        )
    if isinstance(exc, TransactionValidationError):
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    if isinstance(exc, CashValidationError):
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return None


def _parse_symbols_param(request) -> list[str] | None:
    raw = request.query_params.get("symbols")
    if not raw:
        return None
    parts = [p.strip() for p in raw.split(",")]
    cleaned = [p for p in parts if p]
    return cleaned or None


class TransactionListCreateView(APIView):
    def get(self, request):
        try:
            page = int(request.query_params.get("page", 1))
            page_size = int(request.query_params.get("page_size", 20))
        except (TypeError, ValueError):
            return Response(
                {"detail": "page and page_size must be integers"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        portfolio_id = request.query_params.get("portfolio_id")
        try:
            parsed_portfolio_id = int(portfolio_id) if portfolio_id is not None else None
        except (TypeError, ValueError):
            return Response(
                {"detail": "portfolio_id must be an integer"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            date_after = _parse_date_param(request.query_params.get("date_after"))
            date_before = _parse_date_param(request.query_params.get("date_before"))
            date_from = _parse_date_param(request.query_params.get("date_from")) or date_after
            date_to = _parse_date_param(request.query_params.get("date_to")) or date_before
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if date_from is not None and date_to is not None and date_from > date_to:
            return Response(
                {"detail": "date_from must not be after date_to"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            result = list_transactions(
                request.user,
                page=page,
                page_size=page_size,
                asset_symbol=request.query_params.get("asset_symbol"),
                symbols=_parse_symbols_param(request),
                date_from=date_from,
                date_to=date_to,
                portfolio_scope=request.query_params.get("portfolio_scope"),
                portfolio_id=parsed_portfolio_id,
            )
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except TransactionValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        payload = TransactionListSerializer(
            {
                "items": result.items,
                "total": result.total,
                "page": result.page,
                "page_size": result.page_size,
                "pages": result.pages,
            }
        ).data
        return Response(payload)

    def post(self, request):
        reserved = _public_security_migration_response(request.data)
        if reserved is not None:
            return reserved
        if request.data.get("asset_type") == "MUTUAL_FUND":
            return self._post_mutual_fund(request)
        return self._post_stock(request)

    def _post_stock(self, request):
        serializer = TransactionWriteSerializer(data=request.data)
        if not serializer.is_valid():
            reserved = _stable_security_migration_response(serializer.errors)
            if reserved is not None:
                return reserved
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data.copy()
        portfolio_id = data.pop("portfolio_id", None)
        try:
            transaction = create_transaction(
                request.user,
                validated_data={**data, "portfolio_id": portfolio_id},
            )
        except Exception as exc:
            err = _transaction_write_error_response(exc)
            if err is not None:
                return err
            raise

        return Response(
            TransactionSerializer(transaction).data,
            status=status.HTTP_201_CREATED,
        )

    def _post_mutual_fund(self, request):
        serializer = MutualFundTransactionWriteSerializer(
            data=request.data,
            context={"user": request.user, "allow_provisional": True},
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            transaction = create_mutual_fund_transaction(
                request.user,
                validated_data=serializer.validated_data,
                allow_provisional=True,
            )
        except Exception as exc:
            err = _transaction_write_error_response(exc)
            if err is not None:
                return err
            return Response(
                {"detail": str(exc) or "Failed to save mutual fund transaction"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            TransactionSerializer(transaction).data,
            status=status.HTTP_201_CREATED,
        )


def _redemption_error(exc: PendingRedemptionError) -> Response:
    body = {"detail": exc.detail}
    if exc.code:
        body["code"] = exc.code
    return Response(body, status=exc.status_code)


def _review_item_payload(row) -> dict:
    if row.pending_purchase is not None:
        pending = pending_purchase_payload(row.pending_purchase, replayed=False)
        return {
            "transaction_id": None,
            "pending_purchase_id": pending["id"],
            "pending_redemption_id": None,
            "portfolio_id": pending["portfolio_id"],
            "reasons": list(row.reasons),
            "transaction": None,
            "pending_purchase": pending,
            "pending_redemption": None,
        }
    if row.pending_redemption is not None:
        redemption = redemption_payload(row.pending_redemption, replayed=False)
        return {
            "transaction_id": None,
            "pending_purchase_id": None,
            "pending_redemption_id": redemption["id"],
            "portfolio_id": redemption["portfolio_id"],
            "reasons": list(row.reasons),
            "transaction": None,
            "pending_purchase": None,
            "pending_redemption": redemption,
        }
    return {
        "transaction_id": row.transaction.id,
        "pending_purchase_id": None,
        "pending_redemption_id": None,
        "portfolio_id": row.transaction.portfolio_id,
        "reasons": list(row.reasons),
        "transaction": TransactionSerializer(row.transaction).data,
        "pending_purchase": None,
        "pending_redemption": None,
    }


class PendingMutualFundPurchaseView(APIView):
    """Record one paid mutual-fund purchase whose NAV or units are still unknown."""

    def post(self, request):
        try:
            row, replayed = record_pending_mf_purchase(request.user, request.data)
        except PendingPurchaseError as exc:
            body = {"detail": exc.detail}
            if exc.code:
                body["code"] = exc.code
            return Response(body, status=exc.status_code)
        except Exception as exc:
            err = _transaction_write_error_response(exc)
            if err is not None:
                return err
            raise
        status_code = status.HTTP_200_OK if replayed else status.HTTP_201_CREATED
        return Response(pending_purchase_payload(row, replayed=replayed), status=status_code)


class PendingMutualFundCompletionPreviewView(APIView):
    """Read-only figures for completing one pending purchase. Nothing is saved."""

    def post(self, request, purchase_id):
        try:
            payload = preview_pending_mf_completion(request.user, purchase_id, request.data)
        except PendingPurchaseError as exc:
            body = {"detail": exc.detail}
            if exc.code:
                body["code"] = exc.code
            return Response(body, status=exc.status_code)
        return Response(payload)


class PendingMutualFundCompletionView(APIView):
    """Confirm statement units and reuse the original payment."""

    def post(self, request, purchase_id):
        try:
            row, replayed = confirm_pending_mf_completion(request.user, purchase_id, request.data)
        except PendingPurchaseError as exc:
            body = {"detail": exc.detail}
            if exc.code:
                body["code"] = exc.code
            return Response(body, status=exc.status_code)
        except Exception as exc:
            err = _transaction_write_error_response(exc)
            if err is not None:
                return err
            raise
        status_code = status.HTTP_200_OK if replayed else status.HTTP_201_CREATED
        return Response(_completion_payload(row, replayed=replayed), status=status_code)


class PendingMutualFundRedemptionView(APIView):
    """Record executed units when the NAV is still unknown."""

    def post(self, request):
        try:
            row, replayed = record_pending_mf_redemption(request.user, request.data)
        except IntegrityError:
            return Response({"detail": "A request identity conflicts with an existing redemption transition.", "code": "identity_conflict"}, status=409)
        except PendingRedemptionError as exc:
            return _redemption_error(exc)
        except Exception as exc:
            err = _transaction_write_error_response(exc)
            if err is not None:
                return err
            raise
        status_code = status.HTTP_200_OK if replayed else status.HTTP_201_CREATED
        return Response(redemption_payload(row, replayed=replayed), status=status_code)


class PendingMutualFundRedemptionReceiptPreviewView(APIView):
    def post(self, request, redemption_id):
        try:
            payload = preview_redemption_receipt(request.user, redemption_id, request.data)
        except IntegrityError:
            return Response({"detail": "A request identity conflicts with an existing redemption transition.", "code": "identity_conflict"}, status=409)
        except PendingRedemptionError as exc:
            return _redemption_error(exc)
        return Response(payload)


class PendingMutualFundRedemptionReceiptView(APIView):
    def post(self, request, redemption_id):
        try:
            row, replayed = confirm_redemption_receipt(request.user, redemption_id, request.data)
        except IntegrityError:
            return Response({"detail": "A request identity conflicts with an existing redemption transition.", "code": "identity_conflict"}, status=409)
        except PendingRedemptionError as exc:
            return _redemption_error(exc)
        except Exception as exc:
            err = _transaction_write_error_response(exc)
            if err is not None:
                return err
            raise
        status_code = status.HTTP_200_OK if replayed else status.HTTP_201_CREATED
        return Response(redemption_payload(row, replayed=replayed), status=status_code)


class PendingMutualFundRedemptionVerificationPreviewView(APIView):
    def post(self, request, redemption_id):
        try:
            payload = preview_redemption_verification(request.user, redemption_id, request.data)
        except IntegrityError:
            return Response({"detail": "A request identity conflicts with an existing redemption transition.", "code": "identity_conflict"}, status=409)
        except PendingRedemptionError as exc:
            return _redemption_error(exc)
        return Response(payload)


class PendingMutualFundRedemptionVerificationView(APIView):
    def post(self, request, redemption_id):
        try:
            row, replayed = confirm_redemption_verification(request.user, redemption_id, request.data)
        except IntegrityError:
            return Response({"detail": "A request identity conflicts with an existing redemption transition.", "code": "identity_conflict"}, status=409)
        except PendingRedemptionError as exc:
            return _redemption_error(exc)
        except Exception as exc:
            err = _transaction_write_error_response(exc)
            if err is not None:
                return err
            raise
        status_code = status.HTTP_200_OK if replayed else status.HTTP_201_CREATED
        return Response(redemption_payload(row, replayed=replayed), status=status_code)


class PendingMutualFundRedemptionCorrectionView(APIView):
    def post(self, request, redemption_id):
        try:
            row = correct_redemption(request.user, redemption_id, request.data)
        except IntegrityError:
            return Response({"detail": "A request identity conflicts with an existing redemption transition.", "code": "identity_conflict"}, status=409)
        except PendingRedemptionError as exc:
            return _redemption_error(exc)
        except Exception as exc:
            err = _transaction_write_error_response(exc)
            if err is not None:
                return err
            raise
        return Response(redemption_payload(row, replayed=False))


class TransactionReviewView(APIView):
    """Scoped queue of transactions that still have a required review reason."""

    def get(self, request):
        portfolio_id = request.query_params.get("portfolio_id")
        try:
            parsed_portfolio_id = int(portfolio_id) if portfolio_id is not None else None
        except (TypeError, ValueError):
            return Response(
                {"detail": "portfolio_id must be an integer"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            result = list_transaction_reviews(
                request.user,
                portfolio_scope=request.query_params.get("portfolio_scope"),
                portfolio_id=parsed_portfolio_id,
            )
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except PortfolioScopeError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        return Response(
            {
                "portfolio_scope": result.portfolio_scope,
                "portfolio_id": result.portfolio_id,
                "count": result.count,
                "transactions": [
                    _review_item_payload(row) for row in result.rows
                ],
            }
        )


class TransactionFilterOptionsView(APIView):
    def get(self, request):
        portfolio_id = request.query_params.get("portfolio_id")
        try:
            parsed_portfolio_id = int(portfolio_id) if portfolio_id is not None else None
        except (TypeError, ValueError):
            return Response(
                {"detail": "portfolio_id must be an integer"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            options = get_transaction_filter_options(
                request.user,
                portfolio_scope=request.query_params.get("portfolio_scope"),
                portfolio_id=parsed_portfolio_id,
            )
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except TransactionValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        return Response(
            {
                "portfolios": options.portfolios,
                "symbols": options.symbols,
                "types": options.types,
                "date_min": options.date_min,
                "date_max": options.date_max,
            }
        )


class TransactionDetailView(APIView):
    def put(self, request, transaction_id: int):
        reserved = _public_security_migration_response(request.data)
        if reserved is not None:
            return reserved
        try:
            existing = get_transaction(request.user, transaction_id)
        except TransactionNotFoundError:
            return Response(
                {"detail": "Transaction not found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        is_mutual_fund = request.data.get("asset_type") == "MUTUAL_FUND"
        if not is_mutual_fund:
            try:
                existing.mutual_fund_detail
                is_mutual_fund = True
            except MutualFundTransactionDetail.DoesNotExist:
                pass
        if is_mutual_fund:
            return self._put_mutual_fund(request, transaction_id, existing)

        serializer = TransactionWriteSerializer(data=request.data)
        if not serializer.is_valid():
            reserved = _stable_security_migration_response(serializer.errors)
            if reserved is not None:
                return reserved
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data.copy()
        update_portfolio = "portfolio_id" in request.data

        try:
            transaction = update_transaction(
                request.user,
                transaction_id,
                validated_data=data,
                update_portfolio=update_portfolio,
            )
        except TransactionNotFoundError:
            return Response(
                {"detail": "Transaction not found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        except Exception as exc:
            err = _transaction_write_error_response(exc)
            if err is not None:
                return err
            raise

        return Response(TransactionSerializer(transaction).data)

    def _put_mutual_fund(self, request, transaction_id: int, existing):
        payload = request.data.copy()
        if "asset_type" not in payload:
            payload["asset_type"] = "MUTUAL_FUND"
        serializer = MutualFundTransactionWriteSerializer(
            data=payload,
            context={
                "user": request.user,
                "allow_provisional": True,
                "existing_detail": getattr(existing, "mutual_fund_detail", None),
            },
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        update_portfolio = "portfolio_id" in request.data
        try:
            transaction = update_mutual_fund_transaction(
                request.user,
                transaction_id,
                validated_data=serializer.validated_data,
                update_portfolio=update_portfolio,
                allow_provisional=True,
            )
        except TransactionNotFoundError:
            return Response(
                {"detail": "Transaction not found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        except Exception as exc:
            err = _transaction_write_error_response(exc)
            if err is not None:
                return err
            return Response(
                {"detail": str(exc) or "Failed to update mutual fund transaction"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(TransactionSerializer(transaction).data)

    def delete(self, request, transaction_id: int):
        try:
            delete_transaction(request.user, transaction_id)
        except TransactionNotFoundError:
            return Response(
                {"detail": "Transaction not found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        except Exception as exc:
            err = _transaction_write_error_response(exc)
            if err is not None:
                return err
            raise
        return Response(status=status.HTTP_204_NO_CONTENT)


def _read_csv_upload(request) -> tuple[str | None, Response | None]:
    upload = request.FILES.get("file")
    if upload is None:
        payload = {
            "success": False,
            "imported_count": 0,
            "errors": [{"row": 1, "field": "file", "message": "File is required"}],
        }
        return None, Response(
            CsvImportResponseSerializer(payload).data,
            status=status.HTTP_200_OK,
        )

    raw = upload.read()
    try:
        return raw.decode("utf-8-sig"), None
    except UnicodeDecodeError:
        payload = {
            "success": False,
            "imported_count": 0,
            "errors": [
                {"row": 1, "field": "file", "message": "File must be UTF-8 text"}
            ],
        }
        return None, Response(
            CsvImportResponseSerializer(payload).data,
            status=status.HTTP_200_OK,
        )


def _parse_portfolio_id_param(request) -> tuple[int | None, Response | None]:
    portfolio_id_param = request.query_params.get("portfolio_id")
    if portfolio_id_param is None:
        return None, None
    try:
        return int(portfolio_id_param), None
    except (TypeError, ValueError):
        return None, Response(
            {"detail": "portfolio_id must be an integer"},
            status=status.HTTP_400_BAD_REQUEST,
        )


class TransactionCsvImportCashPreviewView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        text, err_response = _read_csv_upload(request)
        if err_response is not None:
            return err_response

        portfolio_id, bad = _parse_portfolio_id_param(request)
        if bad is not None:
            return bad

        try:
            preview = preview_csv_cash_for_import(
                request.user,
                csv_text=text,
                portfolio_id=portfolio_id,
            )
        except SecurityMigrationPostingError as exc:
            return _security_migration_error_response(exc)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        if preview.row_errors:
            return Response(
                CsvImportResponseSerializer(
                    {
                        "success": False,
                        "imported_count": 0,
                        "errors": preview.row_errors,
                    }
                ).data,
                status=status.HTTP_200_OK,
            )

        return Response(
            CsvCashPreviewResponseSerializer(preview_to_response_dict(preview)).data,
            status=status.HTTP_200_OK,
        )


class TransactionCsvImportView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        text, err_response = _read_csv_upload(request)
        if err_response is not None:
            return err_response

        portfolio_id, bad = _parse_portfolio_id_param(request)
        if bad is not None:
            return bad

        create_cash_deposits = (
            request.query_params.get("create_cash_deposits", "").lower() == "true"
        )
        cash_preview_confirmed = (
            request.query_params.get("cash_preview_confirmed", "").lower() == "true"
        )

        try:
            result = import_transactions_from_csv(
                request.user,
                csv_text=text,
                portfolio_id=portfolio_id,
                create_cash_deposits=create_cash_deposits,
                cash_preview_confirmed=cash_preview_confirmed,
            )
        except SecurityMigrationPostingError as exc:
            return _security_migration_error_response(exc)
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except CsvImportCashPreviewRequired as exc:
            return Response(
                preview_to_response_dict(exc.preview),
                status=status.HTTP_409_CONFLICT,
            )
        except CsvImportAborted as exc:
            return Response(
                CsvImportResponseSerializer(
                    {"success": False, "imported_count": 0, "errors": exc.errors}
                ).data,
                status=status.HTTP_200_OK,
            )

        return Response(
            CsvImportResponseSerializer(
                {
                    "success": result.success,
                    "imported_count": result.imported_count,
                    "errors": result.errors,
                }
            ).data,
            status=status.HTTP_200_OK,
        )


def _broker_error(exc: BrokerImportError) -> Response:
    body = {"detail": str(exc), "code": exc.code, **exc.payload}
    return Response(body, status=exc.status)


def _read_broker_csv(request) -> tuple[str | None, Response | None]:
    upload = request.FILES.get("file")
    if upload is None:
        return None, _broker_error(
            BrokerImportError("A CSV file is required.", code="file", status=400)
        )
    raw = upload.read()
    try:
        return raw.decode("utf-8-sig"), None
    except UnicodeDecodeError:
        return None, _broker_error(
            BrokerImportError("File must be UTF-8 text.", code="file", status=400)
        )


def _broker_portfolio_id(request) -> tuple[int | None, Response | None]:
    raw = request.data.get("portfolio_id", request.query_params.get("portfolio_id"))
    if raw in (None, ""):
        return None, _broker_error(
            BrokerImportError(
                "portfolio_id is required. All Portfolios cannot receive this import.",
                code="portfolio",
                status=400,
            )
        )
    try:
        return int(raw), None
    except (TypeError, ValueError):
        return None, _broker_error(
            BrokerImportError("portfolio_id must be an integer.", code="portfolio", status=400)
        )


class BrokerStockImportPreviewView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        text, err_response = _read_broker_csv(request)
        if err_response is not None:
            return err_response
        portfolio_id, bad = _broker_portfolio_id(request)
        if bad is not None:
            return bad
        try:
            payload = preview_broker_stock_import(
                request.user,
                csv_text=text,
                portfolio_id=portfolio_id,
                listing_selections=request.data.get("listing_selections"),
                migration_decisions=request.data.get("migration_decisions"),
                redemption_decisions=request.data.get("redemption_decisions"),
            )
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc), "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        except BrokerImportError as exc:
            return _broker_error(exc)
        return Response(payload, status=status.HTTP_200_OK)


class BrokerStockImportApplyView(APIView):
    def post(self, request):
        proposal_id = request.data.get("proposal_id")
        portfolio_id = request.data.get("portfolio_id")
        revision = request.data.get("revision")
        try:
            proposal_id = int(proposal_id)
            portfolio_id = int(portfolio_id)
            revision = int(revision)
        except (TypeError, ValueError):
            return _broker_error(
                BrokerImportError(
                    "proposal_id, portfolio_id, and revision are required integers.",
                    code="apply",
                    status=400,
                )
            )
        try:
            payload = apply_broker_stock_import(
                request.user,
                proposal_id=proposal_id,
                portfolio_id=portfolio_id,
                revision=revision,
            )
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc), "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        except BrokerImportError as exc:
            return _broker_error(exc)
        except InsufficientCashError as exc:
            return Response(
                {
                    "detail": str(exc),
                    "code": "insufficient_cash",
                    "required": str(exc.required),
                    "available": str(exc.available),
                    "shortfall": str(exc.shortfall),
                    "currency": exc.currency,
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response(payload, status=status.HTTP_200_OK)


class BrokerTransferComponentListView(APIView):
    def get(self, request):
        portfolio_id, bad = _broker_portfolio_id(request)
        if bad is not None:
            return bad
        try:
            payload = list_unmatched_broker_transfers(
                request.user,
                portfolio_id=portfolio_id,
            )
        except PortfolioNotFoundError as exc:
            return Response(
                {"detail": str(exc), "code": "not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(payload, status=status.HTTP_200_OK)


class BrokerTransferLinkView(APIView):
    def post(self, request):
        try:
            outgoing_id = int(request.data.get("outgoing_component_id"))
            incoming_id = int(request.data.get("incoming_component_id"))
        except (TypeError, ValueError):
            return _broker_error(
                BrokerImportError(
                    "outgoing_component_id and incoming_component_id are required integers.",
                    code="transfer_link",
                    status=400,
                )
            )
        try:
            payload = link_broker_transfer_components(
                request.user,
                outgoing_component_id=outgoing_id,
                incoming_component_id=incoming_id,
            )
        except BrokerImportError as exc:
            return _broker_error(exc)
        return Response(payload, status=status.HTTP_200_OK)


def _correction_error(exc: StatementCorrectionError) -> Response:
    body = {"detail": str(exc), "code": exc.code, **exc.payload}
    return Response(body, status=exc.status)


class StatementCorrectionCandidatesView(APIView):
    def get(self, request):
        try:
            payload = list_statement_correction_candidates(
                request.user,
                portfolio_id=request.query_params.get("portfolio_id"),
            )
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc), "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        except StatementCorrectionError as exc:
            return _correction_error(exc)
        return Response(payload, status=status.HTTP_200_OK)


class StatementCorrectionPreviewView(APIView):
    def post(self, request):
        try:
            payload = preview_statement_correction(
                request.user,
                portfolio_id=request.data.get("portfolio_id"),
                reason=request.data.get("reason"),
                rows=request.data.get("rows"),
            )
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc), "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        except StatementCorrectionError as exc:
            return _correction_error(exc)
        return Response(payload, status=status.HTTP_200_OK)


class StatementCorrectionApplyView(APIView):
    def post(self, request):
        try:
            payload = apply_statement_correction(
                request.user,
                proposal_id=request.data.get("proposal_id"),
                portfolio_id=request.data.get("portfolio_id"),
                revision=request.data.get("revision"),
            )
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc), "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        except StatementCorrectionError as exc:
            return _correction_error(exc)
        return Response(payload, status=status.HTTP_200_OK)


class StatementCorrectionDetailView(APIView):
    def get(self, request, proposal_id: int):
        try:
            payload = get_statement_correction(request.user, proposal_id)
        except StatementCorrectionError as exc:
            return _correction_error(exc)
        return Response(payload, status=status.HTTP_200_OK)


class MutualFundFolioSuggestionView(APIView):
    """List the signed-in user's folio numbers for one scheme. Never calls a provider."""

    def get(self, request):
        from transactions.folio_suggestions import (
            FolioQueryError,
            FolioScopeError,
            suggest_owned_folios,
            validated_folio_request,
        )

        try:
            scheme_code, portfolio_id, query = validated_folio_request(request.query_params)
        except FolioScopeError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except FolioQueryError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        try:
            payload = suggest_owned_folios(
                request.user,
                scheme_code=scheme_code,
                portfolio_id=portfolio_id,
                query=query,
            )
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(payload)
