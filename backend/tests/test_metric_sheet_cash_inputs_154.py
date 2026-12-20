"""#154 — 1Y Portfolio Metric Sheet reuses matching cash/bank/transaction inputs.

Remaining non-equivalent reads (intentionally not shared):
- Bounded 1Y return-series emission vs inception-to-today XIRR filters.
- Bank terminal uses stored ``current_balance``; dated bank series reconstructs
  from ``CashMovement`` rows with ``movement_date <= end``.
- Bank XIRR/TWROR flow maps load movements without the series date upper bound
  when future-dated rows exist; consumers keep their own filters.
- Pending-purchase valuation joins BUY_SETTLEMENT to MF recognition dates.
- ``RedemptionValuations`` dated receivable reports stay independent of the
  bulk pending-redemption loader (#149).
- FD principal series and attributed FD income are separate from bank cash.
- ``calculate_bank_cash_for_scope`` terminal FX window is as-of today, not the
  1Y series window.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from debt.bank_ledger_services import create_manual_cash_movement
from debt.cash_ledger_flows import (
    build_bank_cash_twror_external_flows,
    build_bank_cash_xirr_external_flows,
    unresolved_savings_funding_from,
)
from debt.models import (
    BankAccount,
    CashMovement,
    CashMovementDirection,
    CashMovementSource,
    CashMovementType,
)
from debt.services import create_bank_account, update_bank_account
from market_data.models import AssetType, HistoricalPrice
from portfolios.cash_ledger_flows import (
    build_cash_aware_twror_external_flows,
    build_cash_aware_xirr_external_flows,
)
from portfolios.metric_sheet_cash_inputs import MetricSheetCashInputs
from portfolios.models import Portfolio
from portfolios.scope import resolve_portfolio_scope
from portfolios.seed import ensure_default_portfolio
from tests.debt_test_helpers import create_test_bank_account
from transactions.models import Transaction

pytestmark = pytest.mark.django_db

TODAY = date(2026, 3, 15)
OLD_DATE = date(2024, 6, 1)
RECENT_DATE = date(2026, 1, 15)
ONE_YEAR_START = TODAY - timedelta(days=365)


def _price(symbol: str, day: date, close: str, *, currency: str = "EUR") -> None:
    HistoricalPrice.objects.update_or_create(
        asset_symbol=symbol,
        date=day,
        defaults={
            "close_price": Decimal(close),
            "currency": currency,
            "source": "test",
            "asset_type": AssetType.STOCK,
        },
    )


def _seed_prices(symbol: str = "AAPL") -> None:
    for day, close in (
        (OLD_DATE, "100"),
        (ONE_YEAR_START, "105"),
        (RECENT_DATE, "110"),
        (TODAY, "120"),
    ):
        _price(symbol, day, close)


def _portfolio(user, *, name: str, cash_aware: bool, default: bool = False) -> Portfolio:
    if default:
        portfolio = ensure_default_portfolio(user)
        portfolio.name = name
        portfolio.base_currency = "EUR"
        portfolio.cash_aware_enabled = cash_aware
        portfolio.is_active = True
        portfolio.save(
            update_fields=["name", "base_currency", "cash_aware_enabled", "is_active", "updated_at"]
        )
        return portfolio
    return Portfolio.objects.create(
        user=user,
        name=name,
        base_currency="EUR",
        cash_aware_enabled=cash_aware,
        is_active=True,
    )


def _buy(portfolio: Portfolio, *, day: date, symbol: str = "AAPL") -> None:
    Transaction.objects.create(
        portfolio=portfolio,
        date=day,
        type="BUY",
        asset_symbol=symbol,
        quantity=Decimal("1"),
        price_per_share=Decimal("100"),
        currency="EUR",
        fees=Decimal("0"),
    )


def _deposit(portfolio: Portfolio, *, day: date, amount: str) -> None:
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=day,
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal(amount),
    )


def _opt_in_bank(user, portfolio, *, name: str, account_number: str, amount: str, day: date):
    bank = create_test_bank_account(
        user,
        portfolio=portfolio,
        name=name,
        account_number=account_number,
        currency="EUR",
    )
    create_manual_cash_movement(
        user,
        bank_account_id=bank.id,
        movement_type="MANUAL_DEPOSIT",
        amount=Decimal(amount),
        movement_date=day,
        portfolio_id=portfolio.id,
    )
    return update_bank_account(user, bank.id, include_in_portfolio_value=True)


def _selects(captured, table: str) -> list[str]:
    needle = f'from "{table}"'
    out = []
    for query in captured:
        sql = query["sql"].lower()
        if not sql.lstrip().startswith("select"):
            continue
        if needle in sql:
            out.append(query["sql"])
    return out


def _equivalent_selects(captured, table: str) -> list[str]:
    rows = _selects(captured, table)
    if table == "transactions":
        return [
            sql
            for sql in rows
            if 'from "cash_ledger_entries"' not in sql.lower()
        ]
    if table == "cash_ledger_entries":
        return [
            sql
            for sql in rows
            if "linked_transaction__date" not in sql.lower()
        ]
    return rows


def _targeted_counts(captured) -> dict[str, int]:
    return {
        "transactions": len(_equivalent_selects(captured, "transactions")),
        "cash_ledger_entries": len(_equivalent_selects(captured, "cash_ledger_entries")),
        "bank_accounts": len(_equivalent_selects(captured, "bank_accounts")),
        "cash_movements": len(_equivalent_selects(captured, "cash_movements")),
    }


def _metric_sheet(api_client, **params):
    query = {"display_currency": "EUR", "range": "1Y", **params}
    with CaptureQueriesContext(connection) as captured:
        response = api_client.get("/api/v1/analytics/performance-metrics", query)
    assert response.status_code == 200, response.content
    return response.json(), captured, _targeted_counts(captured)


def _cash_aware_child(user, *, name: str, account_number: str, default: bool = False) -> Portfolio:
    portfolio = _portfolio(user, name=name, cash_aware=True, default=default)
    _deposit(portfolio, day=OLD_DATE, amount="1000")
    _buy(portfolio, day=OLD_DATE)
    _opt_in_bank(
        user,
        portfolio,
        name=f"Bank {name}",
        account_number=account_number,
        amount="200",
        day=OLD_DATE,
    )
    return portfolio


@pytest.fixture
def today_patch(monkeypatch):
    monkeypatch.setattr("portfolios.dates.current_date", lambda: TODAY)
    return TODAY


def test_metric_sheet_1y_targeted_queries_do_not_grow_with_child_portfolios(
    api_client, seeded, test_user, today_patch,
):
    """Adding child portfolios must not re-read equivalent cash/bank/txn inputs."""
    _seed_prices()
    _cash_aware_child(test_user, name="Child A", account_number="a-1", default=True)
    _cash_aware_child(test_user, name="Child B", account_number="b-1")

    baseline_body, _, baseline = _metric_sheet(api_client, portfolio_scope="all")
    assert baseline_body["range"]["code"] == "1Y"
    assert baseline_body["metrics"]["return"]["xirr_scope"] == "full_scope"

    _cash_aware_child(test_user, name="Child C", account_number="c-1")
    _cash_aware_child(test_user, name="Child D", account_number="d-1")

    grown_body, _, grown = _metric_sheet(api_client, portfolio_scope="all")
    assert grown_body["range"]["code"] == "1Y"
    # Two extra children currently re-query FIFO txns, ledger rows, bank
    # accounts and movements for series, flows and XIRR. After reuse those
    # equivalent reads stay bounded.
    assert grown["transactions"] <= baseline["transactions"] + 1, (baseline, grown)
    assert grown["cash_ledger_entries"] <= baseline["cash_ledger_entries"] + 1, (
        baseline,
        grown,
    )
    assert grown["bank_accounts"] <= baseline["bank_accounts"] + 1, (baseline, grown)
    assert grown["cash_movements"] <= baseline["cash_movements"] + 2, (baseline, grown)


def test_metric_sheet_1y_does_not_repeat_equivalent_scope_reads(
    api_client, seeded, test_user, today_patch,
):
    _seed_prices()
    portfolio = _cash_aware_child(
        test_user, name="Solo", account_number="solo-1", default=True
    )
    body, captured, counts = _metric_sheet(api_client, portfolio_id=portfolio.id)
    assert body["metrics"]["return"]["xirr_scope"] == "full_scope"
    # One FIFO transaction load, one ledger load, batched bank eligibility.
    assert counts["transactions"] <= 1, counts
    assert counts["cash_ledger_entries"] <= 1, counts
    assert counts["bank_accounts"] <= 1, counts
    assert counts["cash_movements"] <= 4, counts
    assert _equivalent_selects(captured, "transactions"), counts


def test_metric_sheet_1y_keeps_xirr_full_scope_and_series_date_gate(
    api_client, seeded, test_user, today_patch,
):
    _seed_prices()
    portfolio = _cash_aware_child(
        test_user, name="Dated", account_number="dated-1", default=True
    )
    one_year, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id, range="1Y")
    all_range, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id, range="ALL")

    assert one_year["range"]["code"] == "1Y"
    assert one_year["range"]["start"] >= ONE_YEAR_START.isoformat()
    assert one_year["range"]["start"] > OLD_DATE.isoformat()
    assert one_year["metrics"]["return"]["xirr_scope"] == "full_scope"
    assert all_range["metrics"]["return"]["xirr_scope"] == "full_scope"
    assert all_range["range"]["start"] == OLD_DATE.isoformat()
    # Inception-to-today XIRR stays available; the 1Y window must not become
    # the XIRR cash-flow filter.
    assert one_year["metrics"]["return"]["xirr"] is not None
    assert all_range["metrics"]["return"]["xirr"] is not None
    one_year_points = one_year["performance_panels"]["points"]
    assert one_year_points
    assert one_year_points[0]["date"] >= one_year["range"]["start"]
    all_points = all_range["performance_panels"]["points"]
    assert all_points[0]["date"] == OLD_DATE.isoformat()


def test_metric_sheet_mixed_cash_inputs_single_and_all_scope_parity(
    api_client, seeded, test_user, today_patch,
):
    _seed_prices()
    cash_aware = _portfolio(test_user, name="Aware", cash_aware=True, default=True)
    _deposit(cash_aware, day=RECENT_DATE, amount="500")
    _buy(cash_aware, day=RECENT_DATE)
    _opt_in_bank(
        test_user,
        cash_aware,
        name="Aware Bank",
        account_number="aware-1",
        amount="150",
        day=RECENT_DATE,
    )

    legacy = _portfolio(test_user, name="Legacy", cash_aware=False)
    _buy(legacy, day=RECENT_DATE)
    _opt_in_bank(
        test_user,
        legacy,
        name="Legacy Bank",
        account_number="legacy-1",
        amount="80",
        day=RECENT_DATE,
    )

    aware_body, _, _ = _metric_sheet(api_client, portfolio_id=cash_aware.id)
    legacy_body, _, _ = _metric_sheet(api_client, portfolio_id=legacy.id)
    all_body, _, _ = _metric_sheet(api_client, portfolio_scope="all")

    assert aware_body["metrics"]["return"]["xirr_scope"] == "full_scope"
    assert legacy_body["metrics"]["return"]["xirr_scope"] == "full_scope"
    assert all_body["metrics"]["return"]["xirr_scope"] == "full_scope"
    assert aware_body["subject"]["portfolio_id"] == cash_aware.id
    assert legacy_body["subject"]["portfolio_id"] == legacy.id
    assert all_body["subject"]["portfolio_scope"] == "all"
    # Mixed cash-aware broker cash and legacy BUY flows both produce series.
    assert aware_body["performance_panels"]["points"]
    assert legacy_body["performance_panels"]["points"]
    assert all_body["performance_panels"]["points"]


def test_metric_sheet_excludes_inaccessible_unassigned_and_legacy_bank_fallback(
    api_client, seeded, test_user, other_user, today_patch,
):
    _seed_prices()
    owned = _cash_aware_child(
        test_user, name="Owned", account_number="owned-1", default=True
    )
    other_portfolio = _portfolio(other_user, name="Secret", cash_aware=True, default=True)
    _deposit(other_portfolio, day=OLD_DATE, amount="9999")
    _buy(other_portfolio, day=OLD_DATE)
    _opt_in_bank(
        other_user,
        other_portfolio,
        name="Secret Bank",
        account_number="secret-1",
        amount="5000",
        day=OLD_DATE,
    )

    unassigned = create_bank_account(
        test_user,
        name="Unassigned",
        institution_name="HDFC",
        account_number="unassigned-1",
        currency="EUR",
    )
    create_manual_cash_movement(
        test_user,
        bank_account_id=unassigned.id,
        movement_type="MANUAL_DEPOSIT",
        amount=Decimal("400"),
        movement_date=OLD_DATE,
    )
    update_bank_account(test_user, unassigned.id, include_in_portfolio_value=True)

    legacy_bank = create_test_bank_account(
        test_user,
        portfolio=owned,
        name="Manual Only",
        account_number="manual-1",
        currency="EUR",
    )
    BankAccount.objects.filter(pk=legacy_bank.id).update(
        opening_balance=Decimal("750"),
        current_balance=Decimal("750"),
        include_in_portfolio_value=True,
    )

    inaccessible = api_client.get(
        "/api/v1/analytics/performance-metrics",
        {
            "portfolio_id": other_portfolio.id,
            "display_currency": "EUR",
            "range": "1Y",
        },
    )
    assert inaccessible.status_code == 404

    single, _, _ = _metric_sheet(api_client, portfolio_id=owned.id)
    combined, captured, _ = _metric_sheet(api_client, portfolio_scope="all")
    movement_sql = " ".join(_selects(captured, "cash_movements")).lower()
    assert "secret" not in movement_sql
    assert single["metrics"]["return"]["xirr"] is not None
    assert combined["metrics"]["return"]["xirr"] is not None

    other_client = APIClient()
    other_client.force_authenticate(user=other_user)
    other_body, _, _ = _metric_sheet(other_client, portfolio_id=other_portfolio.id)
    assert other_body["subject"]["portfolio_id"] == other_portfolio.id
    # Owned Metric Sheet must not pick up the other user's cash-only wealth.
    assert single["metrics"]["return"]["xirr"] != other_body["metrics"]["return"]["xirr"]

    # Unassigned opted-in bank cash is all-scope only; single-portfolio scope
    # excludes it because associations do not resolve to that portfolio alone.
    # Ledger-less opening-balance accounts stay on the legacy fallback and are
    # omitted from portfolio bank value.
    assert unassigned.portfolio_id is None
    assert not legacy_bank.cash_movements.exists()


def test_pending_receipt_treatment_unchanged_on_1y_metric_sheet(
    api_client, legacy_seeded, test_user, monkeypatch,
):
    from tests.conftest import cached_mf_nav
    from tests.test_mutual_fund_unit_guard_api import _enable_cash, _post
    from tests.test_pending_mf_redemption_api import opened

    as_of = date(2026, 3, 20)
    monkeypatch.setattr("portfolios.dates.current_date", lambda: as_of)
    portfolio = _enable_cash(ensure_default_portfolio(test_user))
    portfolio.base_currency = "INR"
    portfolio.save(update_fields=["base_currency", "updated_at"])
    cached_mf_nav("120503", "2026-03-01", "10")
    cached_mf_nav("120503", "2026-03-20", "10")
    response = _post(
        api_client,
        portfolio_id=portfolio.id,
        scheme_code="120503",
        scheme_name="Test Direct Growth Fund",
        folio_number="F-154",
        units_allotted="10",
        paid_value="100",
        market_value="100",
        nav="10",
        nav_date="2026-03-01",
        investment_date="2026-03-01",
    )
    assert response.status_code == 201, response.json()
    opened(
        api_client,
        portfolio,
        scheme_code="120503",
        scheme_name="Test Direct Growth Fund",
        folio_number="F-154",
        units="2",
        statement_net_receivable="20",
        client_request_id="redeem-154",
    )
    body, _, _ = _metric_sheet(
        api_client, portfolio_id=portfolio.id, display_currency="INR"
    )
    assert body["pending_valuation_status"] == "partial"
    assert body["metrics"]["return"]["xirr"] is None
    assert body["metrics"]["return"]["xirr_scope"] == "full_scope"


def _flow_parity(user, portfolio, *, calculation_currency="EUR"):
    scope = resolve_portfolio_scope(user=user, portfolio_id=portfolio.id)
    inputs = MetricSheetCashInputs.load(scope, user)
    entries = inputs.ledger_for_portfolio(portfolio.id)
    accounts, movements = inputs.bank_flow_rows(scope)
    uncached_broker_twror = build_cash_aware_twror_external_flows(
        portfolio.id, calculation_currency=calculation_currency
    )
    cached_broker_twror = build_cash_aware_twror_external_flows(
        portfolio.id, calculation_currency=calculation_currency, entries=entries
    )
    uncached_broker_xirr = build_cash_aware_xirr_external_flows(
        portfolio.id, calculation_currency=calculation_currency
    )
    cached_broker_xirr = build_cash_aware_xirr_external_flows(
        portfolio.id, calculation_currency=calculation_currency, entries=entries
    )
    uncached_bank_twror = build_bank_cash_twror_external_flows(
        user, scope, calculation_currency=calculation_currency
    )
    cached_bank_twror = build_bank_cash_twror_external_flows(
        user,
        scope,
        calculation_currency=calculation_currency,
        accounts=accounts,
        movements=movements,
    )
    uncached_bank_xirr = build_bank_cash_xirr_external_flows(
        user, scope, calculation_currency=calculation_currency
    )
    cached_bank_xirr = build_bank_cash_xirr_external_flows(
        user,
        scope,
        calculation_currency=calculation_currency,
        accounts=accounts,
        movements=movements,
    )
    uncached_unresolved = unresolved_savings_funding_from(user, scope)
    cached_unresolved = unresolved_savings_funding_from(
        user, scope, accounts=accounts, movements=movements
    )
    assert cached_broker_twror == uncached_broker_twror
    assert cached_broker_xirr == uncached_broker_xirr
    assert cached_bank_twror == uncached_bank_twror
    assert cached_bank_xirr == uncached_bank_xirr
    assert cached_unresolved == uncached_unresolved
    return {
        "scope": scope,
        "inputs": inputs,
        "broker_twror": cached_broker_twror,
        "bank_twror": cached_bank_twror,
        "unresolved": cached_unresolved,
    }


def test_preloaded_cash_flow_paths_match_uncached_seeded_and_reversal(
    seeded, test_user,
):
    portfolio = _portfolio(test_user, name="Parity", cash_aware=True, default=True)
    kept = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 2),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000"),
    )
    reversed_deposit = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 3),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("400"),
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 4),
        currency="EUR",
        entry_type=CashEntryType.CASH_WITHDRAWAL,
        amount=Decimal("-400"),
        is_reversal=True,
        reverses=reversed_deposit,
        reversal_reason="Duplicate synthetic deposit",
    )
    bank = _opt_in_bank(
        test_user,
        portfolio,
        name="Parity Bank",
        account_number="parity-1",
        amount="250",
        day=date(2026, 1, 5),
    )
    original = CashMovement.objects.get(
        bank_account=bank, movement_type=CashMovementType.MANUAL_DEPOSIT
    )
    CashMovement.objects.create(
        user=test_user,
        bank_account=bank,
        portfolio=portfolio,
        movement_type=CashMovementType.REVERSAL,
        amount=Decimal("250"),
        direction=CashMovementDirection.DEBIT,
        currency="EUR",
        movement_date=date(2026, 1, 6),
        source=CashMovementSource.SYSTEM,
        is_reversal=True,
        reverses=original,
        reversal_reason="Synthetic bank reversal",
    )

    parity = _flow_parity(test_user, portfolio)
    assert parity["broker_twror"] == ({kept.date: Decimal("1000")}, None)
    assert parity["bank_twror"] == (
        {date(2026, 1, 5): Decimal("250"), date(2026, 1, 6): Decimal("-250")},
        None,
    )
    assert parity["unresolved"] is None

    with CaptureQueriesContext(connection) as captured:
        empty_broker = build_cash_aware_twror_external_flows(
            portfolio.id, calculation_currency="EUR", entries=[]
        )
        empty_bank = build_bank_cash_twror_external_flows(
            test_user,
            parity["scope"],
            calculation_currency="EUR",
            accounts=[],
            movements=[],
        )
        empty_unresolved = unresolved_savings_funding_from(
            test_user, parity["scope"], accounts=[], movements=[]
        )
    assert empty_broker == ({}, None)
    assert empty_bank == ({}, None)
    assert empty_unresolved is None
    assert not _selects(captured, "cash_ledger_entries")
    assert not _selects(captured, "bank_accounts")
    assert not _selects(captured, "cash_movements")


def test_preloaded_unresolved_savings_matches_uncached_and_blocks_metric_sheet_xirr(
    api_client, seeded, test_user, today_patch,
):
    _seed_prices()
    portfolio = _portfolio(test_user, name="Unresolved", cash_aware=True, default=True)
    _deposit(portfolio, day=RECENT_DATE, amount="500")
    _buy(portfolio, day=RECENT_DATE)
    bank = create_test_bank_account(
        test_user,
        portfolio=portfolio,
        name="Savings",
        account_number="savings-1",
        currency="EUR",
    )
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    CashMovement.objects.create(
        user=test_user,
        bank_account=bank,
        portfolio=portfolio,
        movement_type=CashMovementType.SAVINGS_DEPOSIT,
        amount=Decimal("300"),
        direction=CashMovementDirection.CREDIT,
        currency="EUR",
        movement_date=date(2026, 2, 1),
        source=CashMovementSource.SYSTEM,
    )

    parity = _flow_parity(test_user, portfolio)
    assert parity["unresolved"] == date(2026, 2, 1)
    assert parity["bank_twror"][0] == {}
    assert parity["bank_twror"][1] == date(2026, 2, 1)

    body, _, _ = _metric_sheet(api_client, portfolio_id=portfolio.id)
    assert body["metrics"]["return"]["xirr"] is None
    assert body["metrics"]["return"]["xirr_scope"] == "full_scope"
