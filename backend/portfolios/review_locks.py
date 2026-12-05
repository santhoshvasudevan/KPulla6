"""Shared contribution-review locks for confirmation and source writers.

Lock order (deadlock-safe with Bank Cash writers):
  1. BankAccount (user, id ascending) — confirmation / non-bank writers only
  2. Portfolio (id ascending)
  3. ContributionReviewGuard (all-scope then singles by portfolio_id)

First aggregate-guard creation additionally locks the owner before inserting the
nullable-scope row; existing guards are reused without that bootstrap lock.
Membership/account creators participate in this order before inserting new rows.

Bank Cash writers already lock their BankAccount first; they must call with
``include_bank_accounts=False`` so they do not re-enter the bank lock set out of order.
"""

from __future__ import annotations

from collections.abc import Iterable

from django.contrib.auth import get_user_model
from django.db.models import Q

from debt.models import BankAccount
from portfolios.models import ContributionReviewGuard, Portfolio
from portfolios.scope import ResolvedPortfolioScope


def _portfolio_ids(portfolio_ids: Iterable[int] | None) -> list[int]:
    return sorted({int(pid) for pid in (portfolio_ids or []) if pid is not None})


def ensure_review_guards(*, user, portfolio_ids: Iterable[int] | None = None) -> None:
    pids = _portfolio_ids(portfolio_ids)
    all_guards = ContributionReviewGuard.objects.filter(
        user=user, scope_kind="all", portfolio__isnull=True
    )
    if not all_guards.exists():
        # NULL portfolio values are not unique on PostgreSQL. Serialize first
        # creation on the existing owner row, then check again. Existing guard
        # rows (including legacy duplicates) are retained and locked together.
        get_user_model().objects.select_for_update().get(pk=user.pk)
        if not all_guards.exists():
            ContributionReviewGuard.objects.create(user=user, scope_kind="all", portfolio=None)
    for pid in pids:
        ContributionReviewGuard.objects.get_or_create(
            user=user,
            scope_kind="single",
            portfolio_id=pid,
        )


def acquire_contribution_review_locks(
    *,
    user,
    portfolio_ids: Iterable[int] | None = None,
    include_bank_accounts: bool = True,
) -> list[ContributionReviewGuard]:
    """Acquire shared locks. Caller must already be inside ``transaction.atomic()``."""
    pids = _portfolio_ids(portfolio_ids)
    if include_bank_accounts:
        list(BankAccount.objects.select_for_update().filter(user=user).order_by("id"))
    if pids:
        list(
            Portfolio.objects.select_for_update()
            .filter(user=user, id__in=pids)
            .order_by("id")
        )
    ensure_review_guards(user=user, portfolio_ids=pids)
    return list(
        ContributionReviewGuard.objects.select_for_update()
        .filter(user=user)
        .filter(
            Q(scope_kind="all", portfolio__isnull=True)
            | Q(scope_kind="single", portfolio_id__in=pids)
        )
        .order_by("scope_kind", "portfolio_id", "id")
    )


def acquire_locks_for_scope(*, user, scope: ResolvedPortfolioScope) -> list[ContributionReviewGuard]:
    return acquire_contribution_review_locks(user=user, portfolio_ids=scope.portfolio_ids)
