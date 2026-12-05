from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.contrib.auth.models import AbstractBaseUser
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction as db_transaction
from django.db.models import QuerySet

from cash.constants import SUPPORTED_CASH_CURRENCIES
from debt.bank_account_portfolio import resolve_portfolio_for_bank_account
from debt.models import BankAccount, FixedDeposit, FixedDepositStatus
from portfolios.models import Portfolio
from portfolios.services import PortfolioNotFoundError, get_portfolio, list_active_portfolios


class BankAccountNotFoundError(Exception):
    pass


class BankAccountValidationError(Exception):
    pass


class FixedDepositNotFoundError(Exception):
    pass


class FixedDepositValidationError(Exception):
    pass


_NOT_PROVIDED = object()


def _validate_currency(currency: str) -> str:
    code = (currency or "").strip().upper()
    if code not in SUPPORTED_CASH_CURRENCIES:
        raise BankAccountValidationError(f"Unsupported currency: {currency}")
    return code


def list_active_bank_accounts(user: AbstractBaseUser) -> list[BankAccount]:
    return list(
        BankAccount.objects.filter(user=user, is_active=True)
        .select_related("portfolio")
        .order_by("name", "id")
    )


def get_bank_account(user: AbstractBaseUser, account_id: int) -> BankAccount:
    account = (
        BankAccount.objects.filter(user=user, pk=account_id)
        .select_related("portfolio")
        .first()
    )
    if not account:
        raise BankAccountNotFoundError(f"Bank account not found: {account_id}")
    return account


@db_transaction.atomic
def create_bank_account(
    user: AbstractBaseUser,
    *,
    name: str,
    institution_name: str,
    account_number: str,
    currency: str,
    opening_balance: Decimal | None = None,
    current_balance: Decimal | None = None,
    include_in_portfolio_value: bool = False,
    comment: str = "",
    portfolio_id: int | None = None,
) -> BankAccount:
    nm = (name or "").strip()
    if not nm:
        raise BankAccountValidationError("name must not be empty")
    inst = (institution_name or "").strip()
    if not inst:
        raise BankAccountValidationError("institution_name must not be empty")
    acct = (account_number or "").strip()
    if not acct:
        raise BankAccountValidationError("account_number must not be empty")

    resolve_portfolio_for_bank_account(user, portfolio_id)
    from portfolios.review_locks import acquire_contribution_review_locks

    acquire_contribution_review_locks(
        user=user, portfolio_ids=[portfolio_id] if portfolio_id is not None else []
    )

    account = BankAccount(
        user=user,
        portfolio_id=portfolio_id,
        name=nm,
        institution_name=inst,
        account_number=acct,
        currency=_validate_currency(currency),
        opening_balance=opening_balance if opening_balance is not None else Decimal("0"),
        current_balance=current_balance if current_balance is not None else Decimal("0"),
        include_in_portfolio_value=bool(include_in_portfolio_value),
        comment=(comment or "").strip(),
        is_active=True,
    )
    account.save()
    return account


@db_transaction.atomic
def update_bank_account(
    user: AbstractBaseUser,
    account_id: int,
    *,
    name: str | None = None,
    institution_name: str | None = None,
    account_number: str | None = None,
    currency: str | None = None,
    opening_balance: Decimal | None = None,
    current_balance: Decimal | None = None,
    include_in_portfolio_value: bool | None = None,
    comment: str | None = None,
    portfolio_id: int | None | object = _NOT_PROVIDED,
) -> BankAccount:
    from debt.bank_ledger_services import lock_bank_account_for_update
    from portfolios.review_locks import acquire_contribution_review_locks

    account = lock_bank_account_for_update(user, account_id)
    if not account.is_active:
        raise BankAccountNotFoundError(f"Bank account not found: {account_id}")

    review_pids = []
    if portfolio_id is not _NOT_PROVIDED and portfolio_id is not None:
        review_pids.append(int(portfolio_id))  # type: ignore[arg-type]
    if account.portfolio_id is not None:
        review_pids.append(account.portfolio_id)
    acquire_contribution_review_locks(
        user=user,
        portfolio_ids=review_pids,
        include_bank_accounts=False,
    )

    if portfolio_id is not _NOT_PROVIDED:
        resolve_portfolio_for_bank_account(user, portfolio_id)  # type: ignore[arg-type]
        account.portfolio_id = portfolio_id  # type: ignore[assignment]

    if name is not None:
        nm = (name or "").strip()
        if not nm:
            raise BankAccountValidationError("name must not be empty")
        account.name = nm
    if institution_name is not None:
        inst = (institution_name or "").strip()
        if not inst:
            raise BankAccountValidationError("institution_name must not be empty")
        account.institution_name = inst
    if account_number is not None:
        acct = (account_number or "").strip()
        if not acct:
            raise BankAccountValidationError("account_number must not be empty")
        account.account_number = acct
    if currency is not None:
        account.currency = _validate_currency(currency)
    if opening_balance is not None:
        account.opening_balance = opening_balance
    if current_balance is not None:
        from debt.bank_ledger_services import bank_account_has_ledger

        if bank_account_has_ledger(account):
            raise BankAccountValidationError(
                "current_balance cannot be edited manually once a cash ledger exists. "
                "Use cash movements or ADJUSTMENT entries instead."
            )
        account.current_balance = current_balance
    if include_in_portfolio_value is not None:
        account.include_in_portfolio_value = bool(include_in_portfolio_value)
    if comment is not None:
        account.comment = (comment or "").strip()

    account.save()
    return account


@db_transaction.atomic
def deactivate_bank_account(user: AbstractBaseUser, account_id: int) -> BankAccount:
    from debt.bank_ledger_services import lock_bank_account_for_update
    from portfolios.review_locks import acquire_contribution_review_locks

    account = lock_bank_account_for_update(user, account_id)
    acquire_contribution_review_locks(
        user=user,
        portfolio_ids=[account.portfolio_id] if account.portfolio_id is not None else [],
        include_bank_accounts=False,
    )
    if not account.is_active:
        raise BankAccountNotFoundError(f"Bank account not found: {account_id}")
    account.is_active = False
    account.save()
    return account


def _fixed_deposits_queryset(
    user: AbstractBaseUser,
    *,
    portfolio_ids: list[int] | None = None,
    active_only: bool = True,
    lifecycle_view: str | None = None,
) -> QuerySet[FixedDeposit]:
    from django.db.models import Exists, OuterRef, Subquery

    from finance.fixed_deposits import (
        LIFECYCLE_CURRENT_STATUSES,
        LIFECYCLE_HISTORY_STATUSES,
        LIFECYCLE_VIEW_CURRENT,
        LIFECYCLE_VIEW_HISTORY,
        VALID_LIFECYCLE_VIEWS,
    )

    qs = FixedDeposit.objects.filter(user=user).select_related(
        "portfolio", "bank_account", "renewal_of", "pending_payout"
    )
    if active_only:
        qs = qs.filter(is_active=True)
    if portfolio_ids is not None:
        qs = qs.filter(portfolio_id__in=portfolio_ids)

    if lifecycle_view is not None:
        if lifecycle_view not in VALID_LIFECYCLE_VIEWS:
            raise FixedDepositValidationError(
                f"Invalid lifecycle_view: {lifecycle_view}. "
                f"Use '{LIFECYCLE_VIEW_CURRENT}' or '{LIFECYCLE_VIEW_HISTORY}'."
            )
        if lifecycle_view == LIFECYCLE_VIEW_CURRENT:
            qs = qs.filter(status__in=LIFECYCLE_CURRENT_STATUSES)
        else:
            qs = qs.filter(status__in=LIFECYCLE_HISTORY_STATUSES)

    successor = FixedDeposit.objects.filter(renewal_of_id=OuterRef("pk")).order_by("id")
    qs = qs.annotate(
        _has_renewal=Exists(successor),
        _next_term_id=Subquery(successor.values("id")[:1]),
    )
    return qs.order_by("-investment_date", "-id")


def list_fixed_deposits(
    user: AbstractBaseUser,
    *,
    portfolio_ids: list[int] | None = None,
    lifecycle_view: str | None = None,
) -> list[FixedDeposit]:
    return list(
        _fixed_deposits_queryset(
            user,
            portfolio_ids=portfolio_ids,
            lifecycle_view=lifecycle_view,
        )
    )


def get_fixed_deposit(user: AbstractBaseUser, fd_id: int) -> FixedDeposit:
    from django.db.models import Exists, OuterRef, Subquery

    successor = FixedDeposit.objects.filter(renewal_of_id=OuterRef("pk")).order_by("id")
    fd = (
        FixedDeposit.objects.filter(user=user, pk=fd_id)
        .select_related("portfolio", "bank_account", "renewal_of", "pending_payout")
        .annotate(
            _has_renewal=Exists(successor),
            _next_term_id=Subquery(successor.values("id")[:1]),
        )
        .first()
    )
    if not fd:
        raise FixedDepositNotFoundError(f"Fixed deposit not found: {fd_id}")
    return fd


def _resolve_bank_account_for_fd(
    user: AbstractBaseUser, bank_account_id: int
) -> BankAccount:
    account = get_bank_account(user, bank_account_id)
    if not account.is_active:
        raise FixedDepositValidationError("Bank account must be active.")
    return account


def _resolve_portfolio_for_fd(user: AbstractBaseUser, portfolio_id: int) -> Portfolio:
    try:
        portfolio = get_portfolio(user, portfolio_id)
    except PortfolioNotFoundError as exc:
        raise FixedDepositValidationError(str(exc)) from exc
    if not portfolio.is_active:
        raise FixedDepositValidationError(f"Portfolio is inactive: {portfolio_id}")
    return portfolio


def create_fixed_deposit(
    user: AbstractBaseUser,
    *,
    portfolio_id: int | None = None,
    bank_account_id: int,
    institution_name: str,
    deposit_account_number: str,
    principal_amount: Decimal,
    currency: str,
    interest_rate_percent: Decimal,
    interest_payout_frequency: str,
    investment_date,
    maturity_date,
    nominee_name: str = "",
    comment: str = "",
    status: str = FixedDepositStatus.ACTIVE,
    renewal_of_id: int | None = None,
    skip_opening_debit: bool = False,
    expected_maturity_value: Decimal | None = None,
    maturity_value_note: str = "",
) -> FixedDeposit:
    from debt.bank_ledger_services import (
        InsufficientBankBalanceError,
        bank_account_has_ledger,
        compute_bank_account_balance,
        compute_bank_funding_balance,
        create_fd_opening_cash_movement,
        latest_ledger_movement_date,
        opening_balance_is_seeded,
        suggested_seed_date_for_fd,
        validate_no_overdraft,
    )

    if portfolio_id is None:
        raise FixedDepositValidationError(
            "Select the portfolio that should own this Fixed Deposit."
        )

    bank_account = _resolve_bank_account_for_fd(user, bank_account_id)
    portfolio = _resolve_portfolio_for_fd(user, portfolio_id)

    renewal_of = None
    if renewal_of_id is not None:
        renewal_of = get_fixed_deposit(user, renewal_of_id)

    fd_currency = _validate_currency(currency)
    if fd_currency != bank_account.currency:
        raise FixedDepositValidationError(
            f"Fixed deposit currency must match linked bank account "
            f"currency ({bank_account.currency})."
        )

    if not skip_opening_debit:
        try:
            validate_no_overdraft(
                bank_account,
                additional_signed=-principal_amount,
                as_of_date=investment_date,
                for_funding=True,
            )
        except InsufficientBankBalanceError as exc:
            current_balance = compute_bank_account_balance(bank_account)
            funding_available = compute_bank_funding_balance(
                bank_account, as_of_date=investment_date
            )
            latest_ledger_date = latest_ledger_movement_date(bank_account)
            has_ledger = bank_account_has_ledger(bank_account)
            unseeded_opening = (
                bank_account.opening_balance > 0
                and not opening_balance_is_seeded(bank_account)
            )
            if unseeded_opening and not has_ledger:
                hint = (
                    "Opening balance has not been seeded into the cash ledger yet. "
                    "Use Settings → Bank Accounts → Seed opening balance first."
                )
            elif unseeded_opening:
                hint = (
                    "Reference opening balance is not ledger cash until seeded. "
                    "Seed opening balance dated on or before the FD investment date."
                )
            elif current_balance > funding_available:
                hint = (
                    "Current ledger balance is higher because cash movements exist after "
                    "the FD investment date. Record or seed bank cash on or before the "
                    "investment date."
                )
            else:
                hint = (
                    "For backdated FDs, record or seed bank cash on or before the "
                    "investment date."
                )
            raise InsufficientBankBalanceError(
                str(exc),
                required=exc.required,
                available=exc.available,
                shortfall=exc.shortfall,
                currency=exc.currency,
                hint=hint,
                current_balance=current_balance,
                available_as_of_date=exc.available,
                investment_date=investment_date,
                latest_ledger_balance_date=latest_ledger_date,
                bank_account_id=bank_account.id,
                suggested_seed_date=suggested_seed_date_for_fd(investment_date),
                suggested_seed_amount=exc.shortfall,
            ) from exc

    fd = FixedDeposit(
        user=user,
        portfolio=portfolio,
        bank_account=bank_account,
        institution_name=(institution_name or "").strip(),
        deposit_account_number=(deposit_account_number or "").strip(),
        principal_amount=principal_amount,
        currency=fd_currency,
        interest_rate_percent=interest_rate_percent,
        interest_payout_frequency=interest_payout_frequency,
        investment_date=investment_date,
        maturity_date=maturity_date,
        nominee_name=(nominee_name or "").strip(),
        comment=(comment or "").strip(),
        status=status,
        renewal_of=renewal_of,
        is_active=True,
    )
    from debt.fd_maturity_services import apply_maturity_values_on_create

    apply_maturity_values_on_create(
        fd,
        expected_maturity_value=expected_maturity_value,
        maturity_value_note=maturity_value_note,
    )
    with db_transaction.atomic():
        try:
            fd.save()
        except DjangoValidationError as exc:
            raise FixedDepositValidationError(
                exc.messages[0] if exc.messages else str(exc)
            ) from exc
        if not skip_opening_debit:
            create_fd_opening_cash_movement(user, fd)
    return fd


def update_fixed_deposit(
    user: AbstractBaseUser,
    fd_id: int,
    **fields,
) -> FixedDeposit:
    from debt.bank_ledger_services import (
        CashMovementValidationError,
        IMMUTABLE_FD_FIELDS_AFTER_OPENING,
        InsufficientBankBalanceError,
        fixed_deposit_has_opening_cash_movement,
        sync_fd_opening_movement_investment_date,
    )

    fd = get_fixed_deposit(user, fd_id)
    if not fd.is_active:
        raise FixedDepositNotFoundError(f"Fixed deposit not found: {fd_id}")

    original_investment_date = fd.investment_date
    has_opening = fixed_deposit_has_opening_cash_movement(fd.id)
    if has_opening:
        blocked = {
            key
            for key in IMMUTABLE_FD_FIELDS_AFTER_OPENING
            if key in fields and fields[key] is not None
        }
        if "bank_account_id" in blocked and fields["bank_account_id"] == fd.bank_account_id:
            blocked.discard("bank_account_id")
        if "portfolio_id" in blocked and fields["portfolio_id"] == fd.portfolio_id:
            blocked.discard("portfolio_id")
        if "principal_amount" in blocked and fields["principal_amount"] == fd.principal_amount:
            blocked.discard("principal_amount")
        if "currency" in blocked and fields["currency"] == fd.currency:
            blocked.discard("currency")
        if blocked:
            label = ", ".join(sorted(blocked))
            raise FixedDepositValidationError(
                f"Cannot change {label} after the opening cash movement has been recorded."
            )

    if "bank_account_id" in fields and fields["bank_account_id"] is not None:
        fd.bank_account = _resolve_bank_account_for_fd(user, fields["bank_account_id"])
    if "portfolio_id" in fields and fields["portfolio_id"] is not None:
        fd.portfolio = _resolve_portfolio_for_fd(user, fields["portfolio_id"])
    if "institution_name" in fields and fields["institution_name"] is not None:
        fd.institution_name = (fields["institution_name"] or "").strip()
    if "deposit_account_number" in fields and fields["deposit_account_number"] is not None:
        fd.deposit_account_number = (fields["deposit_account_number"] or "").strip()
    if "principal_amount" in fields and fields["principal_amount"] is not None:
        fd.principal_amount = fields["principal_amount"]
    if "currency" in fields and fields["currency"] is not None:
        fd.currency = _validate_currency(fields["currency"])
    if "interest_rate_percent" in fields and fields["interest_rate_percent"] is not None:
        fd.interest_rate_percent = fields["interest_rate_percent"]
    if "interest_payout_frequency" in fields and fields["interest_payout_frequency"] is not None:
        fd.interest_payout_frequency = fields["interest_payout_frequency"]
    new_investment_date = None
    if "investment_date" in fields and fields["investment_date"] is not None:
        new_investment_date = fields["investment_date"]
        fd.investment_date = new_investment_date
    if "maturity_date" in fields and fields["maturity_date"] is not None:
        fd.maturity_date = fields["maturity_date"]
    if "nominee_name" in fields and fields["nominee_name"] is not None:
        fd.nominee_name = (fields["nominee_name"] or "").strip()
    if "comment" in fields and fields["comment"] is not None:
        fd.comment = (fields["comment"] or "").strip()
    if "status" in fields and fields["status"] is not None:
        fd.status = fields["status"]
    if "renewal_of_id" in fields:
        renewal_of_id = fields["renewal_of_id"]
        if renewal_of_id is None:
            fd.renewal_of = None
        else:
            fd.renewal_of = get_fixed_deposit(user, renewal_of_id)

    maturity_fields = {
        "expected_maturity_value",
        "use_auto_maturity_estimate",
        "maturity_value_note",
    }
    if maturity_fields.intersection(fields):
        from debt.fd_maturity_services import apply_maturity_values_on_update

        apply_maturity_values_on_update(
            fd,
            expected_maturity_value=fields.get("expected_maturity_value"),
            use_auto_maturity_estimate=bool(fields.get("use_auto_maturity_estimate")),
            maturity_value_note=fields.get("maturity_value_note"),
        )
    elif any(
        key in fields
        for key in (
            "principal_amount",
            "interest_rate_percent",
            "interest_payout_frequency",
            "investment_date",
            "maturity_date",
        )
    ):
        from debt.fd_maturity_services import apply_maturity_values_on_update

        apply_maturity_values_on_update(fd)

    investment_date_changed = (
        new_investment_date is not None and new_investment_date != original_investment_date
    )

    try:
        with db_transaction.atomic():
            if investment_date_changed and has_opening:
                try:
                    sync_fd_opening_movement_investment_date(
                        fd,
                        new_investment_date,
                        previous_investment_date=original_investment_date,
                    )
                except InsufficientBankBalanceError as exc:
                    from debt.bank_ledger_services import compute_bank_account_balance

                    current_balance = compute_bank_account_balance(fd.bank_account)
                    raise InsufficientBankBalanceError(
                        str(exc),
                        required=exc.required,
                        available=exc.available,
                        shortfall=exc.shortfall,
                        currency=exc.currency,
                        hint=exc.hint,
                        current_balance=current_balance,
                        available_as_of_date=exc.available,
                        investment_date=new_investment_date,
                        bank_account_id=fd.bank_account_id,
                        suggested_seed_date=exc.suggested_seed_date,
                        suggested_seed_amount=exc.suggested_seed_amount,
                    ) from exc
                except CashMovementValidationError as exc:
                    raise FixedDepositValidationError(str(exc)) from exc
            fd.save()
    except DjangoValidationError as exc:
        raise FixedDepositValidationError(exc.messages[0] if exc.messages else str(exc)) from exc
    return fd


def deactivate_fixed_deposit(user: AbstractBaseUser, fd_id: int) -> FixedDeposit:
    from debt.bank_ledger_services import fixed_deposit_has_unreversed_opening_cash_movement

    fd = get_fixed_deposit(user, fd_id)
    if not fd.is_active:
        raise FixedDepositNotFoundError(f"Fixed deposit not found: {fd_id}")
    if fixed_deposit_has_unreversed_opening_cash_movement(fd.id):
        raise FixedDepositValidationError(
            "This FD has bank ledger movements. Use Cancel FD to reverse the opening debit."
        )
    fd.is_active = False
    fd.save()
    return fd


def list_active_bank_accounts_for_user(user: AbstractBaseUser) -> list[BankAccount]:
    """Alias used by serializers/views."""
    return list_active_bank_accounts(user)


def list_active_portfolios_for_user(user: AbstractBaseUser) -> list[Portfolio]:
    return list_active_portfolios(user)
