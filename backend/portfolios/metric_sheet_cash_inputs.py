"""Request-scoped cash, bank, ledger and transaction inputs for Portfolio Metric Sheet.

Load once per Metric Sheet request and partition by portfolio/account. Consumers
keep their own date, eligibility and ordering filters. Shared helpers outside
this path continue to query independently. Cash-flow classification, FX and
provenance stay in the existing cash-flow modules.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from cash.models import CashLedgerEntry
from debt.models import BankAccount, CashMovement, FixedDeposit
from portfolios.models import Portfolio
from portfolios.scope import ResolvedPortfolioScope
from transactions.models import Transaction as TransactionModel


@dataclass
class MetricSheetCashInputs:
    """Authorized-scope FIFO transactions, cash ledger rows, and bank inputs."""

    scope: ResolvedPortfolioScope
    user_id: int | None
    portfolios_by_id: dict[int, Portfolio] = field(default_factory=dict)
    transactions: list[TransactionModel] = field(default_factory=list)
    transactions_by_portfolio: dict[int, list[TransactionModel]] = field(
        default_factory=dict
    )
    ledger_entries: list[CashLedgerEntry] = field(default_factory=list)
    ledger_by_portfolio: dict[int, list[CashLedgerEntry]] = field(default_factory=dict)
    bank_accounts: list[BankAccount] = field(default_factory=list)
    ledger_backed_account_ids: frozenset[int] = field(default_factory=frozenset)
    associated_portfolios: dict[int, frozenset[int]] = field(default_factory=dict)
    movements: list[CashMovement] = field(default_factory=list)
    movements_by_account: dict[int, list[CashMovement]] = field(default_factory=dict)

    @classmethod
    def load(cls, scope: ResolvedPortfolioScope, user=None) -> "MetricSheetCashInputs":
        portfolio_ids = [pid for pid in scope.portfolio_ids if pid is not None]
        portfolios_by_id = {
            portfolio.id: portfolio
            for portfolio in Portfolio.objects.filter(pk__in=portfolio_ids).only(
                "id", "cash_aware_enabled", "base_currency", "name", "user_id"
            )
        }
        from portfolios.summary_service import fifo_eligible_queryset

        transactions = list(fifo_eligible_queryset(portfolio_ids)) if portfolio_ids else []
        transactions_by_portfolio: dict[int, list[TransactionModel]] = defaultdict(list)
        for txn in transactions:
            transactions_by_portfolio[txn.portfolio_id].append(txn)

        ledger_entries = (
            list(
                CashLedgerEntry.objects.filter(portfolio_id__in=portfolio_ids)
                .select_related("portfolio")
                .order_by("portfolio_id", "date", "id")
            )
            if portfolio_ids
            else []
        )
        ledger_by_portfolio: dict[int, list[CashLedgerEntry]] = defaultdict(list)
        for entry in ledger_entries:
            ledger_by_portfolio[entry.portfolio_id].append(entry)

        user_id = getattr(user, "id", None)
        bank_accounts: list[BankAccount] = []
        ledger_backed: set[int] = set()
        associated: dict[int, set[int]] = defaultdict(set)
        movements: list[CashMovement] = []
        movements_by_account: dict[int, list[CashMovement]] = defaultdict(list)
        if user is not None:
            bank_accounts = list(
                BankAccount.objects.filter(
                    user=user, is_active=True, include_in_portfolio_value=True
                ).order_by("name", "id")
            )
            account_ids = [account.id for account in bank_accounts]
            if account_ids:
                ledger_backed = set(
                    CashMovement.objects.filter(bank_account_id__in=account_ids)
                    .values_list("bank_account_id", flat=True)
                    .distinct()
                )
                for account_id, portfolio_id in FixedDeposit.objects.filter(
                    bank_account_id__in=account_ids
                ).values_list("bank_account_id", "portfolio_id"):
                    if portfolio_id is not None:
                        associated[account_id].add(portfolio_id)
                for account_id, portfolio_id in CashMovement.objects.filter(
                    bank_account_id__in=account_ids, portfolio_id__isnull=False
                ).values_list("bank_account_id", "portfolio_id"):
                    if portfolio_id is not None:
                        associated[account_id].add(portfolio_id)
                inputs_stub = cls(
                    scope=scope,
                    user_id=user_id,
                    bank_accounts=bank_accounts,
                    ledger_backed_account_ids=frozenset(ledger_backed),
                    associated_portfolios={
                        account_id: frozenset(ids)
                        for account_id, ids in associated.items()
                    },
                )
                movement_account_ids = [
                    account.id
                    for account in inputs_stub.included_bank_accounts(scope)
                ]
                if movement_account_ids:
                    movements = list(
                        CashMovement.objects.filter(
                            bank_account_id__in=movement_account_ids
                        )
                        .select_related("reverses")
                        .order_by("bank_account_id", "movement_date", "id")
                    )
                    for row in movements:
                        movements_by_account[row.bank_account_id].append(row)
                    if movements:
                        from debt.savings_funding import load_funding_evidence

                        load_funding_evidence(movements)

        return cls(
            scope=scope,
            user_id=user_id,
            portfolios_by_id=portfolios_by_id,
            transactions=transactions,
            transactions_by_portfolio=dict(transactions_by_portfolio),
            ledger_entries=ledger_entries,
            ledger_by_portfolio=dict(ledger_by_portfolio),
            bank_accounts=bank_accounts,
            ledger_backed_account_ids=frozenset(ledger_backed),
            associated_portfolios={
                account_id: frozenset(portfolio_ids)
                for account_id, portfolio_ids in associated.items()
            },
            movements=movements,
            movements_by_account=dict(movements_by_account),
        )

    def cash_aware_portfolio_ids(self) -> list[int]:
        return [
            pid
            for pid in self.scope.portfolio_ids
            if (portfolio := self.portfolios_by_id.get(pid)) is not None
            and portfolio.cash_aware_enabled
        ]

    def transactions_for_scope(
        self, scope: ResolvedPortfolioScope
    ) -> list[TransactionModel]:
        if list(scope.portfolio_ids) == list(self.scope.portfolio_ids):
            return list(self.transactions)
        rows: list[TransactionModel] = []
        for pid in scope.portfolio_ids:
            rows.extend(self.transactions_by_portfolio.get(pid, ()))
        rows.sort(key=lambda txn: (txn.date, txn.id))
        return rows

    def ledger_for_portfolio(self, portfolio_id: int) -> list[CashLedgerEntry]:
        return sorted(
            self.ledger_by_portfolio.get(portfolio_id, ()),
            key=lambda entry: (entry.date, entry.id),
        )

    def account_has_ledger(self, account: BankAccount | int) -> bool:
        account_id = account.id if isinstance(account, BankAccount) else account
        return account_id in self.ledger_backed_account_ids

    def account_includable(
        self, account: BankAccount, scope: ResolvedPortfolioScope
    ) -> bool:
        if not account.include_in_portfolio_value or not account.is_active:
            return False
        if not self.account_has_ledger(account):
            return False
        if scope.kind == "all_active":
            return True
        associated = self.associated_portfolios.get(account.id, frozenset())
        if not associated:
            return False
        return associated == {scope.portfolio_ids[0]}

    def included_bank_accounts(
        self, scope: ResolvedPortfolioScope
    ) -> list[BankAccount]:
        return [
            account
            for account in self.bank_accounts
            if self.account_includable(account, scope)
        ]

    def movements_for_accounts(
        self,
        account_ids: list[int],
        *,
        end_date: date | None = None,
        order: str = "account",
    ) -> list[CashMovement]:
        allowed = set(account_ids)
        rows = [
            row
            for row in self.movements
            if row.bank_account_id in allowed
            and (end_date is None or row.movement_date <= end_date)
        ]
        if order == "flow":
            rows.sort(key=lambda row: (row.movement_date, row.id))
        else:
            rows.sort(key=lambda row: (row.bank_account_id, row.movement_date, row.id))
        return rows

    def first_included_movement_date(
        self, scope: ResolvedPortfolioScope
    ) -> date | None:
        account_ids = [account.id for account in self.included_bank_accounts(scope)]
        dates = [
            row.movement_date
            for row in self.movements_for_accounts(account_ids)
        ]
        return min(dates) if dates else None

    def bank_flow_rows(
        self, scope: ResolvedPortfolioScope
    ) -> tuple[list[BankAccount], list[CashMovement]]:
        accounts = self.included_bank_accounts(scope)
        movements = self.movements_for_accounts(
            [account.id for account in accounts], order="flow"
        )
        return accounts, movements
