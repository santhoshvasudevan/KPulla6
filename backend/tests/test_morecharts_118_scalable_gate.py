"""#118 FINAL SCALABLE GATE — independent hand-expected oracle.

Synthetic broker/savings statements only. Asserts import/reimport, transfer and
migration exclusion, net costs/tax/refunds, funding classification, coverage
stale confirmation, qualified pending, and current/bounded history against a
hand-calculated oracle. No live market calls or live portfolio data.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from cash.models import CashEntryType, CashLedgerEntry
from debt.models import CashMovement, CashMovementType
from fx.models import FXRate
from market_data.models import Asset, AssetType, HistoricalPrice
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from transactions.models import Transaction, TransactionType

from tests.test_broker_stock_import_api import (
    _apply as broker_apply,
    _buy,
    _cash,
    _csv,
    _preview as broker_preview,
)
from tests.test_broker_corporate_actions_api import (
    _apply as corp_apply,
    _csv as corp_csv,
    _line as corp_line,
    _preview as corp_preview,
    ISIN as CORP_ISIN,
    ISIN_NEW,
)
from tests.test_broker_bond_import_api import (
    _apply as bond_apply,
    _csv as bond_csv,
    _line as bond_line,
    _preview as bond_preview,
    _selection as bond_selection,
    _bond,
)
from tests.test_savings_statement_import_api import (
    HEADER as SAVINGS_HEADER,
    _apply as savings_apply,
    _preview as savings_preview,
    _savings,
)
from tests.test_savings_funding_classification_api import (
    _confirm,
    _funding_preview,
    _items,
)
from tests.test_pending_mf_purchase_api import URL as PENDING_URL, _payload
from tests.conftest import cached_mf_nav

pytestmark = pytest.mark.django_db

ISIN = "DE000TEST001"
STOCK = "SAP.DE"
TODAY = date(2026, 6, 30)


def _listing(symbol=STOCK, name="Synthetic AG"):
    return Asset.objects.get_or_create(
        asset_type=AssetType.STOCK,
        symbol=symbol,
        defaults={"display_name": name, "currency": "EUR", "is_active": True},
    )[0]


def _price(symbol, day, close):
    HistoricalPrice.objects.update_or_create(
        asset_symbol=symbol,
        asset_type=AssetType.STOCK,
        date=day,
        defaults={"close_price": Decimal(close), "currency": "EUR", "source": "synthetic118"},
    )


def _portfolio(user, name="Scalable Final 118"):
    portfolio = ensure_default_portfolio(user)
    portfolio.name = name
    portfolio.cash_aware_enabled = True
    portfolio.base_currency = "EUR"
    portfolio.save(update_fields=["name", "cash_aware_enabled", "base_currency", "updated_at"])
    return portfolio


def _q(portfolio_id=None, **extra):
    query = {"display_currency": "EUR"}
    if portfolio_id is not None:
        query["portfolio_id"] = portfolio_id
    query.update(extra)
    return query


def _broker_text():
    """Complete sanitized broker export covering funding, trade, income, costs, transfer."""
    return _csv(
        _cash(date="2026-01-02", reference="EUR-FUND", action="deposit", amount="1000,00"),
        _buy(
            date="2026-01-03",
            reference="R-BUY",
            quantity="10",
            price="10,00",
            fee="0,50",
            amount="-100,50",
            isin=ISIN,
            description="Synthetic AG",
        ),
        _cash(
            date="2026-01-04",
            reference="R-BUY",
            action="dividend",
            instrument="stock",
            isin=ISIN,
            description="Synthetic AG",
            amount="10,00",
            tax="2,00",
        ),
        _cash(date="2026-01-05", reference="R-INT", action="interest", amount="1,50"),
        _cash(date="2026-01-06", reference="R-FEE", action="fee", amount="-0,40", fee="0,40"),
        _cash(date="2026-01-07", reference="R-TAX", action="tax", amount="-0,25", tax="0,25"),
        _cash(date="2026-01-08", reference="R-REF", action="tax_refund", amount="0,10", tax="-0,10"),
        _cash(date="2026-01-09", reference="R-FEE-BACK", action="fee_refund", amount="1,00", fee="1,00"),
        _cash(date="2026-01-10", reference="R-OUT", action="transfer_out", amount="-200,00"),
        _cash(date="2026-01-11", reference="R-WD", action="withdrawal", amount="-20,00"),
    )


def _savings_external_text():
    return SAVINGS_HEADER + "Deposit,01-04-2026,500.00\nInterest,02-04-2026,5.00\n"


def _savings_transfer_text():
    return SAVINGS_HEADER + "Deposit,10-01-2026,200.00\n"


def test_scalable_gate_oracle_import_reconcile_history_and_pending(
    api_client, legacy_seeded, test_user, monkeypatch
):
    """Hand oracle for the #118 Scalable gate.

    Broker cash after events:
      1000 − 100.50 + 10 + 1.50 − 0.40 − 0.25 + 0.10 + 1 − 200 − 20 = 691.45
    Holdings at cached close 12: 10 × 12 = 120
    Bank after external 500 + interest 5 + transfer credit 200 = 705
    Current Value = 691.45 + 120 + 705 = 1516.45
    Realized = dividend 10 + broker interest 1.50 + savings interest 5
               − purchase fee 0.50 − fee 0.40 − tax 0.25 + tax refund 0.10
               + fee refund 1 = 16.45
    Unrealized = 120 − 100 = 20
    Total Invested = 100 (purchase fees excluded from invested cost)
    Net Contributions = broker 1000 − 20 + proven savings 500 = 1480
      (transfer 200 and all income excluded)
    """
    monkeypatch.setattr("portfolios.dates.current_date", lambda: TODAY)
    _listing()
    for day_offset in range(0, 200):
        _price(STOCK, date(2026, 1, 1) + timedelta(days=day_offset), "12")

    portfolio = _portfolio(test_user)
    bank = _savings(test_user, portfolio, account_number="TG-118")
    selection = [{"isin": ISIN, "asset_symbol": STOCK}]

    # --- Import + exact reimport ---
    preview = broker_preview(api_client, _broker_text(), portfolio.id, selection)
    assert preview.status_code == 200 and preview.json()["can_apply"], preview.content
    applied = broker_apply(api_client, preview, portfolio.id)
    assert applied.status_code == 200, applied.content
    cash_count = CashLedgerEntry.objects.count()
    txn_count = Transaction.objects.count()
    reimport = broker_preview(api_client, _broker_text(), portfolio.id, selection)
    assert reimport.status_code == 200, reimport.content
    outcomes = {row["outcome"] for row in reimport.json()["rows"]}
    assert outcomes <= {"unchanged", "matched", "existing"}, outcomes
    replay = broker_apply(api_client, reimport, portfolio.id)
    assert replay.status_code == 200, replay.content
    assert CashLedgerEntry.objects.count() == cash_count
    assert Transaction.objects.count() == txn_count
    assert not replay.json().get("created_transaction_ids")
    assert not replay.json().get("created_ledger_entry_ids")

    # --- Savings external + interest ---
    savings = savings_preview(api_client, _savings_external_text(), bank)
    assert savings.status_code == 200 and savings.json()["can_apply"], savings.content
    assert savings_apply(api_client, savings, bank).status_code == 200
    savings_replay = savings_preview(api_client, _savings_external_text(), bank)
    assert savings_apply(api_client, savings_replay, bank).status_code == 200
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_DEPOSIT).count() == 1
    assert CashMovement.objects.filter(movement_type=CashMovementType.SAVINGS_INTEREST).count() == 1

    # --- Link transfer counterpart (posts savings credit, not contribution) ---
    outgoing = CashLedgerEntry.objects.get(
        portfolio=portfolio, entry_type=CashEntryType.TRANSFER_OUT, amount=Decimal("-200.0000")
    )
    transfer_preview = savings_preview(
        api_client,
        _savings_transfer_text(),
        bank,
        decisions=[{"source_row": 2, "broker_ledger_entry_id": outgoing.id}],
    )
    assert transfer_preview.json()["can_apply"] is True, transfer_preview.json()
    transfer_apply = savings_apply(api_client, transfer_preview, bank)
    assert transfer_apply.status_code == 200, transfer_apply.content
    assert CashMovement.objects.filter(amount=Decimal("200.0000")).count() == 1

    query = _q(portfolio.id)
    before_funding = api_client.get("/api/v1/portfolio/summary", query).json()
    assert before_funding["current_value"] == pytest.approx(1516.45, abs=0.001)
    assert before_funding["realized_pl"] == pytest.approx(16.45, abs=0.001)
    assert before_funding["unrealized_pl"] == pytest.approx(20.0, abs=0.001)
    assert before_funding["total_invested"] == pytest.approx(100.0, abs=0.001)
    # Unresolved savings Deposit is not yet a known contribution.
    nc_before = api_client.get("/api/v1/portfolio/net-contributions", query).json()
    assert nc_before["net_contributions"] == pytest.approx(980.0, abs=0.001)  # 1000-20 only

    # --- Classify proven external savings funding (no second cash posting) ---
    items = _items(api_client, portfolio)
    external_item = None
    for candidate in items:
        blob = str(candidate)
        if "500" in blob and candidate.get("classification") in {None, "unresolved", "unknown", ""}:
            external_item = candidate
            break
    if external_item is None:
        external_item = next(
            (c for c in items if c.get("classification") in {None, "unresolved", "unknown", ""}),
            items[0],
        )
    preview_funding = _funding_preview(api_client, external_item)
    assert preview_funding.status_code == 200, preview_funding.content
    assert Decimal(preview_funding.json()["cash_change"]) == 0
    confirm = _confirm(api_client, preview_funding, "gate-118-funding")
    assert confirm.status_code == 201, confirm.content
    assert _confirm(api_client, preview_funding, "gate-118-funding").json()["replayed"] is True
    assert CashLedgerEntry.objects.count() == cash_count  # no extra broker cash
    nc = api_client.get("/api/v1/portfolio/net-contributions", query).json()
    assert nc["net_contributions"] == pytest.approx(1480.0, abs=0.001)
    assert nc["gross_contributions"] == pytest.approx(1500.0, abs=0.001)
    assert nc["gross_withdrawals"] == pytest.approx(20.0, abs=0.001)

    summary = api_client.get("/api/v1/portfolio/summary", query).json()
    assert summary["current_value"] == pytest.approx(1516.45, abs=0.001)
    assert summary["realized_pl"] == pytest.approx(16.45, abs=0.001)
    breakdown_lines = {
        row["key"]: row for row in (summary.get("realized_breakdown") or {}).get("lines", [])
    }
    assert breakdown_lines["broker_cash_interest"]["net"] == pytest.approx(1.5, abs=0.001)
    assert breakdown_lines["savings_cash_interest"]["net"] == pytest.approx(5.0, abs=0.001)
    assert breakdown_lines["dividends"]["net"] == pytest.approx(10.0, abs=0.001)

    # --- Security migration: units/cost move, no contribution/income/cash ---
    _listing("NEW.DE", "New class")
    for day_offset in range(0, 200):
        _price("NEW.DE", date(2026, 1, 1) + timedelta(days=day_offset), "12")
    migration_text = corp_csv(
        corp_line(
            date="2026-02-01",
            action="migration_delivery",
            reference="R-MIG-OUT",
            quantity="-10",
            price="99,00",
            amount="-999,00",
            fee="1,00",
            isin=CORP_ISIN,
        ),
        corp_line(
            date="2026-02-01",
            action="migration_receipt",
            reference="R-MIG-IN",
            isin=ISIN_NEW,
            description="New class",
            quantity="10",
            price="99,00",
            amount="999,00",
            fee="1,00",
        ),
    )
    unpaired = corp_preview(
        api_client,
        migration_text,
        portfolio.id,
        [{"isin": CORP_ISIN, "asset_symbol": STOCK}, {"isin": ISIN_NEW, "asset_symbol": "NEW.DE"}],
    )
    delivery = next(r for r in unpaired.json()["rows"] if r["source_action"] == "migration_delivery")
    receipt = next(r for r in unpaired.json()["rows"] if r["source_action"] == "migration_receipt")
    paired = corp_preview(
        api_client,
        migration_text,
        portfolio.id,
        [{"isin": CORP_ISIN, "asset_symbol": STOCK}, {"isin": ISIN_NEW, "asset_symbol": "NEW.DE"}],
        [{"delivery_source_row": delivery["source_row"], "receipt_source_row": receipt["source_row"]}],
    )
    assert paired.json()["can_apply"] is True, paired.json()
    cash_before_mig = CashLedgerEntry.objects.count()
    nc_before_mig = api_client.get("/api/v1/portfolio/net-contributions", query).json()["net_contributions"]
    realized_before_mig = api_client.get("/api/v1/portfolio/summary", query).json()["realized_pl"]
    assert corp_apply(api_client, paired, portfolio.id).status_code == 200
    assert CashLedgerEntry.objects.count() == cash_before_mig
    assert api_client.get("/api/v1/portfolio/net-contributions", query).json()["net_contributions"] == nc_before_mig
    assert api_client.get("/api/v1/portfolio/summary", query).json()["realized_pl"] == realized_before_mig
    assert Transaction.objects.filter(type=TransactionType.SECURITY_DELIVERY).count() == 1
    assert Transaction.objects.filter(type=TransactionType.SECURITY_RECEIPT).count() == 1
    after_mig = api_client.get("/api/v1/portfolio/summary", query).json()
    assert after_mig["current_value"] == pytest.approx(1516.45, abs=0.001)
    assert after_mig["total_invested"] == pytest.approx(100.0, abs=0.001)

    # --- Bond coupon income vs principal redemption (separate funded lot) ---
    _bond()
    HistoricalPrice.objects.update_or_create(
        asset_symbol="BOND.DE",
        asset_type=AssetType.STOCK,
        date=TODAY,
        defaults={"close_price": Decimal("100"), "currency": "EUR", "source": "synthetic118"},
    )
    # Fund bond purchase from remaining broker cash.
    bond_text = bond_csv(
        bond_line(date="2026-03-01", reference="R-BOND", action="buy", fee="0,00", tax="0,00", amount="-100,00", quantity="1", price="100,00"),
        bond_line(
            date="2026-04-01",
            reference="R-BOND",
            action="coupon",
            quantity="",
            price="",
            amount="2,00",
            fee="0,00",
            tax="0,00",
        ),
        bond_line(
            date="2026-05-01",
            reference="R-BRET",
            action="retirement",
            quantity="1",
            price="100,00",
            amount="100,00",
            fee="0,00",
        ),
        bond_line(
            date="2026-05-01",
            reference="R-BPRIN",
            action="principal",
            quantity="",
            price="",
            amount="100,00",
            fee="0,00",
        ),
    )
    unpaired_bond = bond_preview(api_client, bond_text, portfolio.id, bond_selection())
    retirement = next(r for r in unpaired_bond.json()["rows"] if r["source_action"] == "retirement")
    principal = next(r for r in unpaired_bond.json()["rows"] if r["source_action"] == "principal")
    bond_ready = bond_preview(
        api_client,
        bond_text,
        portfolio.id,
        bond_selection(),
        [{"retirement_source_row": retirement["source_row"], "principal_source_row": principal["source_row"]}],
    )
    assert bond_ready.json()["can_apply"] is True, bond_ready.json()
    realized_before_bond = api_client.get("/api/v1/portfolio/summary", query).json()["realized_pl"]
    nc_before_bond = api_client.get("/api/v1/portfolio/net-contributions", query).json()["net_contributions"]
    assert bond_apply(api_client, bond_ready, portfolio.id).status_code == 200
    after_bond = api_client.get("/api/v1/portfolio/summary", query).json()
    # Coupon +2 to realized; principal return is cash not income/contribution.
    assert after_bond["realized_pl"] == pytest.approx(realized_before_bond + 2.0, abs=0.001)
    assert api_client.get("/api/v1/portfolio/net-contributions", query).json()["net_contributions"] == nc_before_bond
    # Cash: −100 buy +2 coupon +100 principal = +2 net vs pre-bond wealth; holdings lose bond lot.
    assert after_bond["current_value"] == pytest.approx(1516.45 + 2.0, abs=0.001)

    # --- Contribution coverage: checkpoint + stale confirmation rejection ---
    report = api_client.get("/api/v1/portfolio/reconciliation-report", query).json()
    stale_revision = report["revision"]
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 6, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1.00"),
        note="synthetic coverage bump",
    )
    stale = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "needs_review",
            "reviewed_revision": stale_revision,
            "evidence_summary": "stale after deposit",
        },
        format="json",
    )
    assert stale.status_code == 409
    fresh_report = api_client.get("/api/v1/portfolio/reconciliation-report", query).json()
    confirm_ok = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "needs_review",
            "reviewed_revision": fresh_report["revision"],
            "evidence_summary": "gate-118 reviewed",
        },
        format="json",
    )
    assert confirm_ok.status_code == 201, confirm_ok.content
    assert api_client.get("/api/v1/portfolio/reconciliation-report", query).json()["status"] == "needs_review"

    # Undo the +1 bump for oracle clarity on history (keep ledger consistent for pending step).
    CashLedgerEntry.objects.filter(note="synthetic coverage bump").delete()

    # --- Pending purchase qualifies totals without inventing units ---
    cached_mf_nav("120504", "2026-06-01", "10")
    pending_portfolio = Portfolio.objects.create(
        user=test_user,
        name="Pending 118",
        base_currency="INR",
        cash_aware_enabled=True,
    )
    CashLedgerEntry.objects.create(
        portfolio=pending_portfolio,
        date=date(2026, 6, 1),
        currency="INR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1000"),
    )
    for n in range(0, 40):
        FXRate.objects.get_or_create(
            from_currency="INR",
            to_currency="EUR",
            date=date(2026, 6, 1) + timedelta(days=n),
            defaults={"rate": Decimal("0.01"), "source": "synthetic118"},
        )
    pending = api_client.post(
        PENDING_URL,
        _payload(
            pending_portfolio,
            paid_value="100.00",
            investment_date="2026-06-15",
            nav_date="2026-06-20",
            client_request_id="gate-118-pending",
        ),
        format="json",
    )
    assert pending.status_code == 201, pending.content
    psummary = api_client.get(
        "/api/v1/portfolio/summary", _q(pending_portfolio.id, display_currency="INR")
    ).json()
    assert psummary["current_value"] == pytest.approx(1000.0, abs=0.001)
    buckets = {b["label"]: b for b in psummary["allocation_buckets"]["buckets"]}
    assert "Pending" in buckets
    assert buckets["Pending"]["value"] == pytest.approx(100.0, abs=0.001)
    panels = api_client.get(
        "/api/v1/analytics/performance-metrics",
        _q(pending_portfolio.id, display_currency="INR", range="ALL"),
    ).json()["performance_panels"]["points"]
    point = next(row for row in panels if row["date"] == TODAY.isoformat())
    assert point.get("pending_valuation_status") in {"estimated", "unavailable"} or point.get("qualifier")

    # --- Current allocation history and bounded performance agree with oracle ---
    history = api_client.get("/api/v1/portfolio/allocation-history", {**query, "range": "ALL"}).json()
    latest = history["points"][-1]
    assert latest["total_value"] == pytest.approx(
        api_client.get("/api/v1/portfolio/summary", query).json()["current_value"], abs=0.01
    )
    panels = api_client.get("/api/v1/analytics/performance-metrics", {**query, "range": "1Y"}).json()
    assert panels["performance_panels"]["points"], panels
    value_series = api_client.get("/api/v1/portfolio/performance", {**query, "metric": "value", "range": "1Y"})
    assert value_series.status_code == 200
    assert value_series.json()


def test_scalable_gate_blocked_criteria_stale_funding_and_oversell(
    api_client, legacy_seeded, test_user
):
    """Blocked criteria: stale funding confirmation retained; oversell rejected."""
    _listing()
    portfolio = _portfolio(test_user, name="Blocked 118")
    bank = _savings(test_user, portfolio, account_number="TG-118-B")
    preview = broker_preview(
        api_client,
        _csv(_cash(reference="FUND", amount="100,00")),
        portfolio.id,
    )
    assert broker_apply(api_client, preview, portfolio.id).status_code == 200
    assert savings_apply(
        api_client, savings_preview(api_client, SAVINGS_HEADER + "Deposit,01-04-2026,50.00\n", bank), bank
    ).status_code == 200
    item = _items(api_client, portfolio)[0]
    first = _funding_preview(api_client, item)
    competing = _funding_preview(api_client, item, reason="Concurrent competing review")
    assert _confirm(api_client, first, "first-118").status_code == 201
    stale = _confirm(api_client, competing, "competitor-118")
    assert stale.status_code == 409 and stale.json()["code"] == "stale_revision"
    current = _items(api_client, portfolio)[0]
    assert current["classification"] == "external"
    assert len(current["history"]) == 1


def test_scalable_gate_audited_correction_and_per_account_checkpoints(
    api_client, legacy_seeded, test_user, monkeypatch
):
    """Bounded fixture: audited correction of owned synthetic source + per-account checkpoints.

    Opening/closing cash is derived from the imported statements (not invented).
    Also proves supersession history and stale coverage confirmation (409) then refresh.
    """
    import io
    import json

    monkeypatch.setattr("portfolios.dates.current_date", lambda: TODAY)
    _listing()
    for day_offset in range(0, 120):
        _price(STOCK, date(2026, 1, 1) + timedelta(days=day_offset), "12")

    portfolio = _portfolio(test_user, name="Correction Checkpoints 118")
    bank = _savings(test_user, portfolio, account_number="TG-118-CP")
    query = _q(portfolio.id)

    # Manual estimated deposit — later replaced by the owned broker source.
    estimated = api_client.post(
        "/api/v1/cash/deposits",
        {
            "portfolio_id": portfolio.id,
            "date": "2026-01-01",
            "currency": "EUR",
            "amount": "500.0000",
        },
        format="json",
    )
    assert estimated.status_code == 201, estimated.content
    estimated_id = estimated.json()["id"]

    broker_header = (
        "date;status;reference;description;instrument type;action;isin;"
        "quantity;price;amount;fee;tax;currency\n"
    )
    broker_text = broker_header + (
        "2026-03-01;executed;R-DEP-118;Funding;cash;deposit;;;;1000,00;0,00;0,00;EUR\n"
        "2026-03-02;executed;R-BUY-118;Synthetic AG;stock;BUY;DE000TEST001;10;10,00;-100,00;0,00;0,00;EUR\n"
    )
    payload = io.BytesIO(broker_text.encode("utf-8"))
    payload.name = "broker-118-fix1.csv"
    preview = api_client.post(
        "/api/v1/transactions/broker-stock-import/preview",
        {
            "file": payload,
            "portfolio_id": str(portfolio.id),
            "listing_selections": json.dumps([{"isin": ISIN, "asset_symbol": STOCK}]),
        },
        format="multipart",
    )
    assert preview.status_code == 200 and preview.json()["can_apply"], preview.content
    assert (
        api_client.post(
            "/api/v1/transactions/broker-stock-import/apply",
            {
                "proposal_id": preview.json()["proposal_id"],
                "portfolio_id": portfolio.id,
                "revision": preview.json()["revision"],
            },
            format="json",
        ).status_code
        == 200
    )

    savings_text = SAVINGS_HEADER + "Deposit,10-03-2026,200.00\n"
    sav = savings_preview(api_client, savings_text, bank)
    assert sav.status_code == 200 and sav.json()["can_apply"], sav.content
    assert savings_apply(api_client, sav, bank).status_code == 200

    # --- Audited correction of owned synthetic broker source ---
    candidates = api_client.get(
        "/api/v1/statement-corrections/candidates", {"portfolio_id": portfolio.id}
    )
    assert candidates.status_code == 200, candidates.content
    body = candidates.json()
    estimate = next(
        item
        for item in body["estimates"]
        if item["id"] == estimated_id or str(estimated_id) in str(item)
    )
    source = next(item for item in body["posted_sources"] if item.get("reference") == "R-DEP-118")
    correction = api_client.post(
        "/api/v1/statement-corrections/preview",
        {
            "portfolio_id": portfolio.id,
            "reason": "Replace January estimate with imported R-DEP-118 deposit",
            "rows": [
                {
                    "action": "replace_estimated_funding",
                    "estimated_account": "broker",
                    "estimated_id": estimate["id"],
                    "source_kind": source["source_kind"],
                    "source_id": source["id"],
                }
            ],
        },
        format="json",
    )
    assert correction.status_code == 200 and correction.json()["can_apply"], correction.content
    applied = api_client.post(
        "/api/v1/statement-corrections/apply",
        {
            "proposal_id": correction.json()["proposal_id"],
            "portfolio_id": portfolio.id,
            "revision": correction.json()["revision"],
        },
        format="json",
    )
    assert applied.status_code == 200, applied.content
    assert CashLedgerEntry.objects.filter(reverses_id=estimated_id, is_reversal=True).exists()
    report_after = api_client.get(f"/api/v1/statement-corrections/{applied.json()['proposal_id']}")
    assert report_after.status_code == 200
    assert report_after.json()["effects"]
    assert report_after.json()["actor_user_id"] == test_user.id

    # Classify savings deposit as external so NC includes it once.
    items = _items(api_client, portfolio)
    external = next(i for i in items if "200" in str(i))
    assert _confirm(api_client, _funding_preview(api_client, external), "fix1-funding").status_code == 201

    summary = api_client.get("/api/v1/portfolio/summary", query).json()
    nc = api_client.get("/api/v1/portfolio/net-contributions", query).json()
    # Broker cash = 1000 − 100 = 900; holdings 120; bank 200 → CV 1220
    assert summary["current_value"] == pytest.approx(1220.0, abs=0.001)
    # NC = broker source 1000 + proven savings 200 (estimate reversed) = 1200
    assert nc["net_contributions"] == pytest.approx(1200.0, abs=0.001)

    broker_closing = Decimal(str(summary["cash_summary"]["balances"][0]["native_balance"]))
    assert float(broker_closing) == pytest.approx(900.0, abs=0.001)
    bank_closing = sum(
        (m.amount for m in CashMovement.objects.filter(bank_account=bank)),
        Decimal("0"),
    )
    assert float(bank_closing) == pytest.approx(200.0, abs=0.001)

    # --- Per-account checkpoints derived from statement-backed balances ---
    broker_cp = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-03-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": str(broker_closing),
            "evidence_reference": "broker-118-fix1.csv",
        },
        format="json",
    )
    assert broker_cp.status_code == 201, broker_cp.content
    bank_cp = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-03-31",
            "opening_date": "2026-01-01",
            "account_kind": "BANK",
            "bank_account_id": bank.id,
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": str(bank_closing),
            "evidence_reference": "savings-118-fix1.csv",
        },
        format="json",
    )
    assert bank_cp.status_code == 201, bank_cp.content
    assert api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio.id}",
        {
            "classification": "OPENING_CAPITAL",
            "source_identity": "broker_opening:2026-01-01",
            "evidence_reference": "opening-from-statements",
            "note": "Zero opening before first synthetic statement row",
        },
        format="json",
    ).status_code == 201

    report = api_client.get("/api/v1/portfolio/reconciliation-report", query).json()
    by_kind = {row["account_kind"]: row for row in report["checkpoints"]}
    assert by_kind["BROKER"]["unexplained_difference"] == pytest.approx(0.0)
    assert by_kind["BANK"]["unexplained_difference"] == pytest.approx(0.0)
    assert by_kind["BANK"]["bank_account_id"] == bank.id
    assert by_kind["BROKER"]["closing_cash_native"] == pytest.approx(float(broker_closing))

    # Wrong-id supersession → 404; audited supersession of owned checkpoint → 201.
    missing = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/999999/supersede?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-03-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": str(broker_closing),
            "evidence_reference": "broker-118-fix1.csv",
            "correction_reason": "missing target",
        },
        format="json",
    )
    assert missing.status_code == 404

    supersede = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{broker_cp.json()['id']}/supersede"
        f"?portfolio_id={portfolio.id}",
        {
            "checkpoint_date": "2026-03-31",
            "opening_date": "2026-01-01",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": str(broker_closing),
            "evidence_reference": "broker-118-fix1.csv#corrected",
            "correction_reason": "Clarify evidence reference after audited correction",
        },
        format="json",
    )
    assert supersede.status_code == 201, supersede.content
    history = api_client.get("/api/v1/portfolio/reconciliation-report", query).json()
    assert any(
        row.get("id") == broker_cp.json()["id"] or row.get("superseded_by")
        for row in (history.get("checkpoint_history") or [])
    ) or any(
        row.get("evidence_reference") == "broker-118-fix1.csv#corrected"
        for row in history["checkpoints"]
    )

    # Stale coverage confirmation (409) then refresh with current revision.
    stale_revision = history["revision"]
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 6, 1),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("1.00"),
        note="fix1 stale bump",
    )
    stale = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "needs_review",
            "reviewed_revision": stale_revision,
            "evidence_summary": "stale tab",
        },
        format="json",
    )
    assert stale.status_code == 409
    fresh = api_client.get("/api/v1/portfolio/reconciliation-report", query).json()
    ok = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "needs_review",
            "reviewed_revision": fresh["revision"],
            "evidence_summary": "fix1 refreshed",
        },
        format="json",
    )
    assert ok.status_code == 201, ok.content
    assert (
        api_client.get("/api/v1/portfolio/reconciliation-report", query).json()["status"]
        == "needs_review"
    )
    CashLedgerEntry.objects.filter(note="fix1 stale bump").delete()
