from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from debt.serializers import (
    BankAccountCreateSerializer,
    BankAccountSeedBalanceSerializer,
    BankAccountSerializer,
    BankAccountUpdateSerializer,
    CashMovementCreateSerializer,
    CashMovementSerializer,
    ReversalWriteSerializer,
    FixedDepositInterestPaymentSerializer,
    FixedDepositInterestPaymentUpdateSerializer,
    FixedDepositInterestPaymentWriteSerializer,
    FixedDepositDetailQuerySerializer,
    FixedDepositSerializer,
    FixedDepositSettlementSerializer,
    FixedDepositRenewalWriteSerializer,
    FixedDepositSettlementWriteSerializer,
    FixedDepositCancelWriteSerializer,
    FixedDepositMaturityEstimateQuerySerializer,
    FixedDepositPendingPayoutConfirmSerializer,
    FixedDepositPendingPayoutResolveSerializer,
    FixedDepositUpdateSerializer,
    FixedDepositWriteSerializer,
    fixed_deposit_pending_payout_payload,
    pending_payout_summary,
)
from datetime import date

from debt.bank_ledger_services import (
    CashMovementNotFoundError,
    CashMovementValidationError,
    DuplicateHistoricalSeedError,
    FutureBankCashImpactError,
    InsufficientBankBalanceError,
    OpeningBalanceAlreadySeededError,
    bank_account_has_ledger,
    compute_bank_account_balance,
    compute_bank_funding_balance,
    create_manual_cash_movement,
    future_bank_cash_impact_payload,
    get_cash_movement,
    latest_ledger_movement_date,
    list_cash_movements,
    opening_balance_is_seeded,
    seed_historical_bank_balance,
    seed_opening_balance,
)

from debt.cancellation_services import (
    FixedDepositCancellationError,
    cancel_fixed_deposit,
)
from debt.services import (
    BankAccountNotFoundError,
    BankAccountValidationError,
    FixedDepositNotFoundError,
    FixedDepositValidationError,
    create_bank_account,
    create_fixed_deposit,
    deactivate_bank_account,
    deactivate_fixed_deposit,
    list_active_bank_accounts,
    list_fixed_deposits,
    get_bank_account,
    get_fixed_deposit,
    update_bank_account,
    update_fixed_deposit,
)
from debt.fd_detail_services import FdDetailValidationError, build_fixed_deposit_detail
from debt.interest_payment_services import (
    InterestPaymentNotFoundError,
    InterestPaymentValidationError,
    create_fixed_deposit_interest_payment,
    get_fixed_deposit_interest_payment,
    list_fixed_deposit_interest_payments,
    update_fixed_deposit_interest_payment,
)
from debt.reversal_services import (
    InterestPaymentReversalError,
    ReversalValidationError,
    reverse_cash_movement,
    reverse_fixed_deposit_interest_payment,
)
from debt.pending_payout_services import (
    PendingPayoutConflictError,
    PendingPayoutNotFoundError,
    PendingPayoutValidationError,
    confirm_fixed_deposit_pending_payout,
    get_fixed_deposit_pending_payout,
    list_fixed_deposit_pending_payouts,
    resolve_pending_payout_discrepancy,
)
from debt.renewal_services import RenewalValidationError, renew_fixed_deposit
from debt.settlement_services import (
    SettlementNotFoundError,
    SettlementValidationError,
    create_fixed_deposit_settlement,
    get_fixed_deposit_settlement,
    list_fixed_deposit_settlements,
    mark_fixed_deposit_matured,
)
from portfolios.scope import PortfolioScopeError, resolve_portfolio_scope
from portfolios.services import PortfolioNotFoundError


def _parse_portfolio_id(request) -> int | None:
    raw = request.query_params.get("portfolio_id")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ValueError("portfolio_id must be an integer")


class BankAccountListCreateView(APIView):
    def get(self, request):
        accounts = list_active_bank_accounts(request.user)
        return Response(BankAccountSerializer(accounts, many=True).data)

    def post(self, request):
        serializer = BankAccountCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            account = create_bank_account(request.user, **serializer.validated_data)
        except BankAccountValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            BankAccountSerializer(account).data,
            status=status.HTTP_201_CREATED,
        )


class BankAccountDetailView(APIView):
    def get(self, request, account_id: int):
        try:
            account = get_bank_account(request.user, account_id)
        except BankAccountNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(BankAccountSerializer(account).data)

    def put(self, request, account_id: int):
        serializer = BankAccountUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        payload = dict(serializer.validated_data)
        if "portfolio_id" in request.data:
            payload["portfolio_id"] = serializer.validated_data.get("portfolio_id")
        try:
            account = update_bank_account(
                request.user, account_id, **payload
            )
        except BankAccountNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except BankAccountValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(BankAccountSerializer(account).data)

    def delete(self, request, account_id: int):
        try:
            account = deactivate_bank_account(request.user, account_id)
        except BankAccountNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(BankAccountSerializer(account).data)


class FixedDepositMaturityEstimateView(APIView):
    def get(self, request):
        serializer = FixedDepositMaturityEstimateQuerySerializer(
            data=request.query_params
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        from debt.fd_maturity_services import preview_maturity_estimate

        return Response(preview_maturity_estimate(**serializer.validated_data))


class FixedDepositListCreateView(APIView):
    def get(self, request):
        try:
            portfolio_id = _parse_portfolio_id(request)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            scope = resolve_portfolio_scope(
                request.user,
                portfolio_scope=request.query_params.get("portfolio_scope"),
                portfolio_id=portfolio_id,
            )
        except PortfolioScopeError as exc:
            return Response(
                {"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY
            )
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        lifecycle_view = request.query_params.get("lifecycle_view")
        if lifecycle_view is not None:
            lifecycle_view = str(lifecycle_view).strip().lower() or None
        try:
            fds = list_fixed_deposits(
                request.user,
                portfolio_ids=scope.portfolio_ids,
                lifecycle_view=lifecycle_view,
            )
        except FixedDepositValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(FixedDepositSerializer(fds, many=True).data)

    def post(self, request):
        serializer = FixedDepositWriteSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            fd = create_fixed_deposit(request.user, **serializer.validated_data)
        except InsufficientBankBalanceError as exc:
            return _insufficient_bank_balance_response(exc)
        except FixedDepositValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except (BankAccountNotFoundError, FixedDepositNotFoundError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            FixedDepositSerializer(fd).data,
            status=status.HTTP_201_CREATED,
        )


class FixedDepositDetailView(APIView):
    def get(self, request, fd_id: int):
        try:
            fd = get_fixed_deposit(request.user, fd_id)
        except FixedDepositNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(FixedDepositSerializer(fd).data)

    def put(self, request, fd_id: int):
        serializer = FixedDepositUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            fd = update_fixed_deposit(
                request.user, fd_id, **serializer.validated_data
            )
        except InsufficientBankBalanceError as exc:
            return _insufficient_bank_balance_response(exc)
        except FixedDepositNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except FixedDepositValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except (BankAccountNotFoundError,) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(FixedDepositSerializer(fd).data)

    def delete(self, request, fd_id: int):
        try:
            fd = deactivate_fixed_deposit(request.user, fd_id)
        except FixedDepositNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except FixedDepositValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(FixedDepositSerializer(fd).data)


class FixedDepositDetailCalcView(APIView):
    def get(self, request, fd_id: int):
        serializer = FixedDepositDetailQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            fd = get_fixed_deposit(request.user, fd_id)
            body = build_fixed_deposit_detail(
                request.user,
                fd_id,
                financial_year=serializer.validated_data.get("financial_year"),
                fy_start=serializer.validated_data.get("fy_start"),
                fy_end=serializer.validated_data.get("fy_end"),
            )
        except FixedDepositNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except FdDetailValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        body["fixed_deposit"] = FixedDepositSerializer(fd).data
        return Response(body)


class FixedDepositInterestPaymentListCreateView(APIView):
    def get(self, request, fd_id: int):
        try:
            payments = list_fixed_deposit_interest_payments(request.user, fd_id)
        except FixedDepositNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(FixedDepositInterestPaymentSerializer(payments, many=True).data)

    def post(self, request, fd_id: int):
        serializer = FixedDepositInterestPaymentWriteSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = create_fixed_deposit_interest_payment(
                request.user,
                fd_id,
                **serializer.validated_data,
            )
        except FixedDepositNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except InterestPaymentValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        body = FixedDepositInterestPaymentSerializer(result.payment).data
        if result.warning:
            body["warning"] = result.warning
        return Response(
            body,
            status=status.HTTP_201_CREATED if result.created else status.HTTP_200_OK,
        )


class FixedDepositInterestPaymentDetailView(APIView):
    def get(self, request, payment_id: int):
        try:
            payment = get_fixed_deposit_interest_payment(request.user, payment_id)
        except InterestPaymentNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(FixedDepositInterestPaymentSerializer(payment).data)

    def put(self, request, payment_id: int):
        serializer = FixedDepositInterestPaymentUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        if not serializer.validated_data:
            return Response(
                {"detail": "At least one field is required to update an interest payment."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            payment = update_fixed_deposit_interest_payment(
                request.user,
                payment_id,
                **serializer.validated_data,
            )
        except InterestPaymentNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except FutureBankCashImpactError as exc:
            return Response(
                future_bank_cash_impact_payload(exc.impact),
                status=status.HTTP_409_CONFLICT,
            )
        except InterestPaymentValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(FixedDepositInterestPaymentSerializer(payment).data)

    def patch(self, request, payment_id: int):
        return self.put(request, payment_id)

    def delete(self, request, payment_id: int):
        return Response(
            {
                "detail": (
                    "Fixed deposit interest payments cannot be deleted. "
                    "Record a reversal instead."
                )
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )


class FixedDepositInterestPaymentReverseView(APIView):
    def post(self, request, payment_id: int):
        serializer = ReversalWriteSerializer(data=request.data or {})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = reverse_fixed_deposit_interest_payment(
                request.user,
                payment_id,
                reversal_date=serializer.validated_data.get("reversal_date"),
                reason=serializer.validated_data["reason"],
            )
        except InterestPaymentNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except InsufficientBankBalanceError as exc:
            return _insufficient_bank_balance_response(exc)
        except InterestPaymentReversalError as exc:
            status_code = (
                status.HTTP_409_CONFLICT
                if "deferred" in str(exc).lower()
                else status.HTTP_400_BAD_REQUEST
            )
            return Response({"detail": str(exc)}, status=status_code)
        account = get_bank_account(request.user, result.payment.bank_account_id)
        return Response(
            {
                "original": FixedDepositInterestPaymentSerializer(result.payment).data,
                "reversal_cash_movement_id": result.reversal_cash_movement.id,
                "reversed_by": result.reversal_cash_movement.id,
                "bank_account": BankAccountSerializer(account).data,
                "message": result.message,
            },
            status=status.HTTP_201_CREATED,
        )


class FixedDepositCancelView(APIView):
    def post(self, request, fd_id: int):
        serializer = FixedDepositCancelWriteSerializer(data=request.data or {})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            fd = cancel_fixed_deposit(
                request.user,
                fd_id,
                cancellation_date=serializer.validated_data.get("cancellation_date"),
            )
        except FixedDepositNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except FixedDepositCancellationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(FixedDepositSerializer(fd).data)


class FixedDepositMarkMaturedView(APIView):
    def post(self, request, fd_id: int):
        try:
            fd = mark_fixed_deposit_matured(request.user, fd_id)
        except FixedDepositNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except SettlementValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(FixedDepositSerializer(fd).data)


class FixedDepositSettlementListView(APIView):
    def get(self, request, fd_id: int):
        try:
            settlements = list_fixed_deposit_settlements(request.user, fd_id)
        except FixedDepositNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(FixedDepositSettlementSerializer(settlements, many=True).data)


class FixedDepositSettleView(APIView):
    def post(self, request, fd_id: int):
        serializer = FixedDepositSettlementWriteSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = create_fixed_deposit_settlement(
                request.user,
                fd_id,
                **serializer.validated_data,
            )
        except FixedDepositNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except SettlementValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        body = FixedDepositSettlementSerializer(result.settlement).data
        body["fixed_deposit_status"] = result.fixed_deposit.status
        body["final_interest_pending"] = result.pending_payout is not None
        body["pending_payout"] = (
            pending_payout_summary(result.pending_payout) if result.pending_payout else None
        )
        return Response(body, status=status.HTTP_201_CREATED)


class FixedDepositRenewView(APIView):
    def post(self, request, fd_id: int):
        serializer = FixedDepositRenewalWriteSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = renew_fixed_deposit(request.user, fd_id, **serializer.validated_data)
        except FixedDepositNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except RenewalValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        allocation = result.allocation
        return Response(
            {
                "renewal_id": result.renewal_group.id,
                "old_fixed_deposit": {
                    "id": result.old_fixed_deposit.id,
                    "status": result.old_fixed_deposit.status,
                },
                "new_fixed_deposit": {
                    "id": result.new_fixed_deposit.id,
                    "status": result.new_fixed_deposit.status,
                },
                "settlement_id": result.settlement.id,
                "direct_reinvest_amount": float(result.renewal_group.direct_reinvest_amount),
                "cash_payout_amount": float(result.renewal_group.cash_payout_amount),
                "gross_interest": float(result.renewal_group.gross_interest),
                "tax_withheld": float(result.renewal_group.tax_withheld),
                "net_interest": float(result.renewal_group.net_interest),
                "interest_cash_amount": float(allocation.interest_cash_amount),
                "reinvested_interest_amount": float(allocation.reinvested_interest_amount),
                "principal_cash_amount": float(allocation.principal_cash_amount),
                "cash_movement_ids": result.cash_movement_ids,
                "currency": result.renewal_group.currency,
                "final_interest_pending": result.pending_payout is not None,
                "pending_payout": (
                    pending_payout_summary(result.pending_payout)
                    if result.pending_payout
                    else None
                ),
            },
            status=status.HTTP_201_CREATED,
        )


class FixedDepositPendingPayoutListView(APIView):
    def get(self, request):
        try:
            portfolio_id = _parse_portfolio_id(request)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        try:
            scope = resolve_portfolio_scope(
                request.user,
                portfolio_scope=request.query_params.get("portfolio_scope"),
                portfolio_id=portfolio_id,
            )
        except PortfolioScopeError as exc:
            return Response(
                {"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY
            )
        except PortfolioNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        status_filter = (request.query_params.get("status") or "pending").strip().lower()
        discrepancy_filter = (
            request.query_params.get("discrepancy_status") or ""
        ).strip().lower() or None
        try:
            items = list_fixed_deposit_pending_payouts(
                request.user,
                portfolio_ids=scope.portfolio_ids,
                status=status_filter,
                discrepancy_status=discrepancy_filter,
            )
        except PendingPayoutValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response([fixed_deposit_pending_payout_payload(p) for p in items])


class FixedDepositPendingPayoutDetailView(APIView):
    def get(self, request, pending_id: int):
        try:
            pending = get_fixed_deposit_pending_payout(request.user, pending_id)
        except PendingPayoutNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(fixed_deposit_pending_payout_payload(pending))


class FixedDepositPendingPayoutConfirmView(APIView):
    def post(self, request, pending_id: int):
        serializer = FixedDepositPendingPayoutConfirmSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = confirm_fixed_deposit_pending_payout(
                request.user,
                pending_id,
                **serializer.validated_data,
            )
        except PendingPayoutNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except PendingPayoutConflictError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except PendingPayoutValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            fixed_deposit_pending_payout_payload(result.pending_payout),
            status=status.HTTP_201_CREATED if result.created else status.HTTP_200_OK,
        )


class FixedDepositPendingPayoutResolveDiscrepancyView(APIView):
    def post(self, request, pending_id: int):
        serializer = FixedDepositPendingPayoutResolveSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            pending = resolve_pending_payout_discrepancy(
                request.user,
                pending_id,
                serializer.validated_data["comment"],
            )
        except PendingPayoutNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except PendingPayoutConflictError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except PendingPayoutValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(fixed_deposit_pending_payout_payload(pending))


class FixedDepositSettlementDetailView(APIView):
    def get(self, request, settlement_id: int):
        try:
            settlement = get_fixed_deposit_settlement(request.user, settlement_id)
        except SettlementNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(FixedDepositSettlementSerializer(settlement).data)

    def put(self, request, settlement_id: int):
        return Response(
            {
                "detail": (
                    "Fixed deposit settlements are immutable. "
                    "Use ADJUSTMENT entries to correct."
                )
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def patch(self, request, settlement_id: int):
        return self.put(request, settlement_id)

    def delete(self, request, settlement_id: int):
        return Response(
            {
                "detail": (
                    "Fixed deposit settlements cannot be deleted. "
                    "Use ADJUSTMENT entries to correct."
                )
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )


def _insufficient_bank_balance_response(exc: InsufficientBankBalanceError) -> Response:
    body = {
        "detail": str(exc),
        "required": float(exc.required),
        "available": float(exc.available),
        "available_as_of_date": float(exc.available_as_of_date),
        "shortfall": float(exc.shortfall),
        "currency": exc.currency,
    }
    if exc.current_balance is not None:
        body["current_balance"] = float(exc.current_balance)
    if exc.investment_date is not None:
        body["investment_date"] = exc.investment_date.isoformat()
    if exc.latest_ledger_balance_date is not None:
        body["latest_ledger_balance_date"] = exc.latest_ledger_balance_date.isoformat()
    if exc.bank_account_id is not None:
        body["bank_account_id"] = exc.bank_account_id
    if exc.suggested_seed_date is not None:
        body["suggested_seed_date"] = exc.suggested_seed_date.isoformat()
    if exc.suggested_seed_amount is not None:
        body["suggested_seed_amount"] = float(exc.suggested_seed_amount)
    if exc.hint:
        body["hint"] = exc.hint
    return Response(body, status=status.HTTP_400_BAD_REQUEST)


def _cash_movement_error_response(exc: Exception) -> Response | None:
    if isinstance(exc, (CashMovementNotFoundError, BankAccountNotFoundError)):
        return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
    if isinstance(exc, OpeningBalanceAlreadySeededError):
        return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
    if isinstance(exc, InsufficientBankBalanceError):
        return _insufficient_bank_balance_response(exc)
    if isinstance(exc, (CashMovementValidationError, BankAccountValidationError)):
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return None


class BankAccountBalanceView(APIView):
    def get(self, request, account_id: int):
        try:
            account = get_bank_account(request.user, account_id)
        except BankAccountNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        as_of_raw = request.query_params.get("as_of")
        as_of_date = None
        if as_of_raw:
            try:
                as_of_date = date.fromisoformat(as_of_raw)
            except ValueError:
                return Response(
                    {"detail": "as_of must be an ISO date (YYYY-MM-DD)."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        current_balance = compute_bank_account_balance(account)
        latest_date = latest_ledger_movement_date(account)
        body = {
            "bank_account_id": account.id,
            "currency": account.currency,
            "current_balance": float(current_balance),
            "opening_balance": float(account.opening_balance),
            "opening_balance_seeded": opening_balance_is_seeded(account),
            "has_ledger_entries": bank_account_has_ledger(account),
            "balance_source": "ledger" if bank_account_has_ledger(account) else "manual",
            "latest_ledger_balance_date": (
                latest_date.isoformat() if latest_date is not None else None
            ),
        }
        if as_of_date is not None:
            body["as_of_date"] = as_of_date.isoformat()
            body["balance_as_of_date"] = float(
                compute_bank_funding_balance(account, as_of_date=as_of_date)
            )
        return Response(body)


class BankAccountSeedOpeningBalanceView(APIView):
    def post(self, request, account_id: int):
        try:
            movement = seed_opening_balance(request.user, account_id)
        except Exception as exc:
            response = _cash_movement_error_response(exc)
            if response is not None:
                return response
            raise
        account = get_bank_account(request.user, account_id)
        return Response(
            {
                "bank_account": BankAccountSerializer(account).data,
                "cash_movement": CashMovementSerializer(movement).data,
            },
            status=status.HTTP_201_CREATED,
        )


class BankAccountSeedBalanceView(APIView):
    def post(self, request, account_id: int):
        serializer = BankAccountSeedBalanceSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = seed_historical_bank_balance(
                request.user,
                account_id,
                movement_date=serializer.validated_data["date"],
                amount=serializer.validated_data["amount"],
                reason=serializer.validated_data.get("reason") or "",
                note=serializer.validated_data.get("note") or "",
            )
        except BankAccountNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except DuplicateHistoricalSeedError as exc:
            return Response(
                {
                    "detail": str(exc),
                    "existing_cash_movement_id": exc.existing_movement.id,
                    "existing_cash_movement_date": exc.existing_movement.movement_date.isoformat(),
                    "existing_cash_movement_amount": float(exc.existing_movement.amount),
                },
                status=status.HTTP_409_CONFLICT,
            )
        except Exception as exc:
            response = _cash_movement_error_response(exc)
            if response is not None:
                return response
            raise
        return Response(
            {
                "cash_movement": CashMovementSerializer(result.movement).data,
                "balance_as_of_date": float(result.balance_as_of_date),
                "as_of_date": result.as_of_date.isoformat(),
                "currency": result.currency,
            },
            status=status.HTTP_201_CREATED,
        )


class CashMovementListCreateView(APIView):
    def get(self, request):
        bank_account_id = request.query_params.get("bank_account_id")
        parsed_bank_id = None
        if bank_account_id is not None:
            try:
                parsed_bank_id = int(bank_account_id)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "bank_account_id must be an integer"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            page = int(request.query_params.get("page", 1))
            page_size = int(request.query_params.get("page_size", 20))
        except (TypeError, ValueError):
            return Response(
                {"detail": "page and page_size must be integers"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = list_cash_movements(
            request.user,
            bank_account_id=parsed_bank_id,
            page=page,
            page_size=page_size,
        )
        return Response(
            {
                "items": CashMovementSerializer(result.items, many=True).data,
                "total": result.total,
                "page": result.page,
                "page_size": result.page_size,
                "pages": result.pages,
            }
        )

    def post(self, request):
        serializer = CashMovementCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        data = serializer.validated_data
        try:
            movement = create_manual_cash_movement(
                request.user,
                bank_account_id=data["bank_account_id"],
                movement_type=data["movement_type"],
                amount=data["amount"],
                movement_date=data["movement_date"],
                direction=data.get("direction"),
                portfolio_id=data.get("portfolio_id"),
                description=data.get("description", ""),
            )
        except Exception as exc:
            response = _cash_movement_error_response(exc)
            if response is not None:
                return response
            raise
        return Response(
            CashMovementSerializer(movement).data,
            status=status.HTTP_201_CREATED,
        )


class CashMovementDetailView(APIView):
    def get(self, request, movement_id: int):
        try:
            movement = get_cash_movement(request.user, movement_id)
        except CashMovementNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(CashMovementSerializer(movement).data)

    def put(self, request, movement_id: int):
        return Response(
            {"detail": "Cash movements are immutable. Use ADJUSTMENT entries to correct."},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def patch(self, request, movement_id: int):
        return self.put(request, movement_id)

    def delete(self, request, movement_id: int):
        return Response(
            {"detail": "Cash movements cannot be deleted. Use ADJUSTMENT entries to correct."},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )


class CashMovementReverseView(APIView):
    def post(self, request, movement_id: int):
        serializer = ReversalWriteSerializer(data=request.data or {})
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = reverse_cash_movement(
                request.user,
                movement_id,
                reversal_date=serializer.validated_data.get("reversal_date"),
                reason=serializer.validated_data["reason"],
            )
        except CashMovementNotFoundError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except InsufficientBankBalanceError as exc:
            return _insufficient_bank_balance_response(exc)
        except ReversalValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        account = get_bank_account(request.user, result.original.bank_account_id)
        return Response(
            {
                "original": CashMovementSerializer(result.original).data,
                "reversal_cash_movement_id": result.reversal.id,
                "reversal": CashMovementSerializer(result.reversal).data,
                "reversed_by": result.reversal.id,
                "bank_account": BankAccountSerializer(account).data,
                "message": result.message,
            },
            status=status.HTTP_201_CREATED,
        )


def _savings_statement_error(exc) -> Response:
    body = {"detail": str(exc), "code": exc.code, **exc.payload}
    return Response(body, status=exc.status)


def _read_savings_csv(request):
    from debt.savings_statement_import import SavingsStatementError

    upload = request.FILES.get("file")
    if upload is None:
        return None, _savings_statement_error(
            SavingsStatementError("A CSV file is required.", code="file", status=400)
        )
    raw = upload.read()
    try:
        return raw.decode("utf-8-sig"), None
    except UnicodeDecodeError:
        return None, _savings_statement_error(
            SavingsStatementError("File must be UTF-8 text.", code="file", status=400)
        )


class SavingsStatementImportPreviewView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        from debt.savings_statement_import import SavingsStatementError, preview_savings_statement

        text, err_response = _read_savings_csv(request)
        if err_response is not None:
            return err_response
        raw_account = request.data.get("bank_account_id")
        try:
            bank_account_id = int(raw_account)
        except (TypeError, ValueError):
            return _savings_statement_error(
                SavingsStatementError(
                    "bank_account_id is required. A file name is not an account.",
                    code="account",
                    status=400,
                )
            )
        try:
            payload = preview_savings_statement(
                request.user,
                csv_text=text,
                bank_account_id=bank_account_id,
                currency=request.data.get("currency"),
                decisions=request.data.get("decisions"),
            )
        except SavingsStatementError as exc:
            return _savings_statement_error(exc)
        return Response(payload, status=status.HTTP_200_OK)


class SavingsStatementImportApplyView(APIView):
    def post(self, request):
        from debt.savings_statement_import import SavingsStatementError, apply_savings_statement

        try:
            payload = apply_savings_statement(
                request.user,
                proposal_id=request.data.get("proposal_id"),
                bank_account_id=request.data.get("bank_account_id"),
                currency=request.data.get("currency"),
                revision=request.data.get("revision"),
            )
        except SavingsStatementError as exc:
            return _savings_statement_error(exc)
        return Response(payload, status=status.HTTP_200_OK)


class SavingsStatementObservationListView(APIView):
    def get(self, request):
        from debt.savings_statement_import import (
            SavingsStatementError,
            list_unlinked_savings_deposits,
        )

        raw_account = request.query_params.get("bank_account_id")
        try:
            bank_account_id = int(raw_account)
        except (TypeError, ValueError):
            return _savings_statement_error(
                SavingsStatementError(
                    "bank_account_id is required. A file name is not an account.",
                    code="account",
                    status=400,
                )
            )
        try:
            payload = list_unlinked_savings_deposits(
                request.user,
                bank_account_id=bank_account_id,
            )
        except SavingsStatementError as exc:
            return _savings_statement_error(exc)
        return Response(payload, status=status.HTTP_200_OK)


class SavingsStatementBrokerLinkView(APIView):
    def post(self, request):
        from debt.savings_statement_import import (
            SavingsStatementError,
            link_savings_statement_broker_transfer,
        )

        raw_observation = request.data.get("observation_id")
        raw_transfer = request.data.get("broker_savings_transfer_id")
        raw_entry = request.data.get("broker_ledger_entry_id")
        try:
            observation_id = int(raw_observation)
        except (TypeError, ValueError):
            return _savings_statement_error(
                SavingsStatementError(
                    "observation_id is required.",
                    code="broker_link",
                    status=400,
                )
            )

        def _optional(value):
            if value in (None, ""):
                return None
            return int(value)

        try:
            transfer_id = _optional(raw_transfer)
            entry_id = _optional(raw_entry)
        except (TypeError, ValueError):
            return _savings_statement_error(
                SavingsStatementError(
                    "Choose one outgoing broker transfer.",
                    code="broker_link",
                    status=400,
                )
            )
        try:
            payload = link_savings_statement_broker_transfer(
                request.user,
                observation_id=observation_id,
                broker_savings_transfer_id=transfer_id,
                broker_ledger_entry_id=entry_id,
            )
        except SavingsStatementError as exc:
            return _savings_statement_error(exc)
        return Response(payload, status=status.HTTP_200_OK)
