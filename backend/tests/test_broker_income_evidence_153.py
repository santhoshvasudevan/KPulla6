"""#153 — Summary broker-income evidence stays narrow and semantically identical."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from cash.models import CashEntryType, CashLedgerEntry
from fx.services import upsert_fx_rate
from portfolios.models import Portfolio
from portfolios.seed import ensure_default_portfolio
from transactions.models import (
    BrokerImportComponent,
    BrokerTradeImportProposal,
    Transaction,
    TransactionType,
)

DAY = date(2026, 6, 15)
NATIVE_HEADER = (
    "date;status;reference;description;instrument type;action;isin;"
    "quantity;price;amount;fee;tax;currency\n"
)
UNUSED_PROPOSAL_COLUMNS = (
    "plan_json",
    "selections_json",
    "migration_json",
    "redemption_json",
    "result_json",
    "file_sha256",
    "history_digest",
    "plan_digest",
)


def _summary(api_client, **params):
    query = {"include_timeseries": "false", "display_currency": "EUR", **params}
    response = api_client.get("/api/v1/portfolio/summary", query)
    assert response.status_code == 200, response.content
    return response.json()


def _line(body, key):
    rows = {row["key"]: row for row in body["realized_breakdown"]["lines"]}
    return rows[key]


def _portfolio(user, *, name="Main"):
    portfolio = ensure_default_portfolio(user)
    portfolio.name = name
    portfolio.cash_aware_enabled = True
    portfolio.base_currency = "EUR"
    portfolio.save(update_fields=["name", "cash_aware_enabled", "base_currency", "updated_at"])
    return portfolio


def _other_portfolio(user, name):
    return Portfolio.objects.create(
        user=user,
        name=name,
        base_currency="EUR",
        is_active=True,
        cash_aware_enabled=True,
    )


def _ledger(portfolio, entry_type, amount, *, currency="EUR", day=DAY, linked=None):
    return CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=day,
        currency=currency,
        entry_type=entry_type,
        amount=Decimal(amount),
        linked_transaction=linked,
    )


def _source_line(*, reference, tax_cell, amount="10,00"):
    return ";".join(
        [
            "2026-06-15",
            "executed",
            reference,
            "Example",
            "cash",
            "dividend",
            "",
            "",
            "",
            amount,
            "0,00",
            tax_cell,
            "EUR",
        ]
    )


def _proposal(user, portfolio, *, source_text, digest_seed="a"):
    digest = (digest_seed * 64)[:64]
    return BrokerTradeImportProposal.objects.create(
        user=user,
        portfolio=portfolio,
        file_sha256=digest,
        history_digest=digest,
        plan_digest=digest,
        source_text=source_text,
        plan_json=[{"unused": "PLAN_BLOB_SHOULD_NOT_TRAVEL"}],
        selections_json=[{"unused": "SELECTIONS_BLOB"}],
        migration_json=[{"unused": "MIGRATION_BLOB"}],
        redemption_json=[{"unused": "REDEMPTION_BLOB"}],
        result_json={"unused": "RESULT_BLOB"},
        status=BrokerTradeImportProposal.Status.APPLIED,
    )


def _attach_component(
    proposal,
    entry,
    *,
    role,
    reference,
    source_line,
    tax,
    source_row=1,
):
    normalized = {
        "role": role,
        "posted": format(entry.amount, "f"),
        "amount": format(entry.amount, "f"),
    }
    if tax is not None:
        normalized["tax"] = tax
    return BrokerImportComponent.objects.create(
        portfolio=entry.portfolio,
        proposal=proposal,
        provider_reference=reference,
        component_role=role,
        content_digest=reference.ljust(64, "0")[:64],
        source_row=source_row,
        source_line=source_line,
        normalized_json=normalized,
        ledger_entry=entry,
    )


def _imported_income(
    user,
    portfolio,
    *,
    entry_type,
    role,
    amount,
    tax,
    tax_cell,
    reference,
    source_text=None,
    header=NATIVE_HEADER,
    currency="EUR",
    day=DAY,
    digest_seed="a",
    proposal=None,
):
    entry = _ledger(portfolio, entry_type, amount, currency=currency, day=day)
    line = _source_line(reference=reference, tax_cell=tax_cell)
    if proposal is None:
        proposal = _proposal(
            user,
            portfolio,
            source_text=source_text if source_text is not None else header + line + "\n",
            digest_seed=digest_seed,
        )
    _attach_component(
        proposal,
        entry,
        role=role,
        reference=reference,
        source_line=line,
        tax=tax,
    )
    return entry, proposal


def _sql(query) -> str:
    return query["sql"].lower()


def _proposal_queries(captured):
    return [query for query in captured if "broker_trade_import_proposals" in _sql(query)]


def _component_queries(captured):
    return [query for query in captured if "broker_import_components" in _sql(query)]


@pytest.mark.django_db
def test_summary_does_not_join_full_import_proposals_for_broker_income(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user)
    padding = ("pad;" * 80) + "\n"
    first, proposal_a = _imported_income(
        test_user,
        portfolio,
        entry_type=CashEntryType.DIVIDEND_CASH,
        role="DIVIDEND",
        amount="10",
        tax="0",
        tax_cell="",
        reference="DIV-A1",
        source_text="\ufeff\n" + NATIVE_HEADER + padding + _source_line(reference="DIV-A1", tax_cell="") + "\n",
        digest_seed="a",
    )
    _imported_income(
        test_user,
        portfolio,
        entry_type=CashEntryType.COUPON,
        role="COUPON",
        amount="8",
        tax="0",
        tax_cell="0,00",
        reference="CPN-A2",
        proposal=proposal_a,
    )
    _imported_income(
        test_user,
        portfolio,
        entry_type=CashEntryType.INTEREST,
        role="INTEREST",
        amount="5",
        tax="0",
        tax_cell="",
        reference="INT-B1",
        source_text=NATIVE_HEADER + padding + _source_line(reference="INT-B1", tax_cell="") + "\n",
        digest_seed="b",
    )
    _imported_income(
        test_user,
        portfolio,
        entry_type=CashEntryType.INTEREST,
        role="INTEREST",
        amount="4",
        tax="1.0000",
        tax_cell="1,00",
        reference="INT-B2",
        digest_seed="c",
    )
    assert first.amount == Decimal("10")

    with CaptureQueriesContext(connection) as captured:
        body = _summary(api_client, portfolio_id=portfolio.id)

    assert _line(body, "dividends")["withholding"] is None
    assert _line(body, "coupons")["withholding"] == pytest.approx(0)
    assert _line(body, "broker_cash_interest")["net"] == pytest.approx(9)
    assert body["realized_pl"] == pytest.approx(27)

    joined = [
        query
        for query in captured.captured_queries
        if "broker_import_components" in _sql(query)
        and "broker_trade_import_proposals" in _sql(query)
    ]
    assert joined == []
    for query in _component_queries(captured.captured_queries):
        sql = _sql(query)
        assert "source_text" not in sql
        for column in UNUSED_PROPOSAL_COLUMNS:
            assert column not in sql

    proposal_queries = _proposal_queries(captured.captured_queries)
    assert len(proposal_queries) <= 1
    for query in proposal_queries:
        sql = _sql(query)
        assert "source_text" in sql
        for column in UNUSED_PROPOSAL_COLUMNS:
            assert column not in sql
        assert " where " in sql
        assert " in (" in sql or " in(" in sql


@pytest.mark.django_db
def test_shared_proposal_header_is_loaded_once_without_per_row_fallback(
    api_client, seeded, test_user
):
    portfolio = _portfolio(test_user)
    proposal = _proposal(
        test_user,
        portfolio,
        source_text=NATIVE_HEADER,
        digest_seed="d",
    )
    for index in range(4):
        reference = f"DIV-SHARE-{index}"
        line = _source_line(reference=reference, tax_cell="")
        proposal.source_text += line + "\n"
        entry = _ledger(portfolio, CashEntryType.DIVIDEND_CASH, "10")
        _attach_component(
            proposal,
            entry,
            role="DIVIDEND",
            reference=reference,
            source_line=line,
            tax="0",
            source_row=index + 1,
        )
    proposal.save(update_fields=["source_text"])

    with CaptureQueriesContext(connection) as captured:
        body = _summary(api_client, portfolio_id=portfolio.id)

    dividends = _line(body, "dividends")
    assert dividends["net"] == pytest.approx(40)
    assert dividends["withholding"] is None
    assert dividends["detail_status"] == "net_only"

    component_queries = _component_queries(captured.captured_queries)
    proposal_queries = _proposal_queries(captured.captured_queries)
    assert len(component_queries) == 2  # income prefetch + charges prefetch
    assert len(proposal_queries) == 1
    header_sql = _sql(proposal_queries[0])
    assert "broker_import_components" not in header_sql
    assert "source_text" in header_sql
    for column in UNUSED_PROPOSAL_COLUMNS:
        assert column not in header_sql


@pytest.mark.django_db
def test_nonzero_tax_skips_proposal_header_read(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    _imported_income(
        test_user,
        portfolio,
        entry_type=CashEntryType.INTEREST,
        role="INTEREST",
        amount="5",
        tax="1.2500",
        tax_cell="1,25",
        reference="INT-NZ",
        digest_seed="e",
    )
    with CaptureQueriesContext(connection) as captured:
        body = _summary(api_client, portfolio_id=portfolio.id)
    interest = _line(body, "broker_cash_interest")
    assert interest["net"] == pytest.approx(5)
    assert interest["gross"] == pytest.approx(6.25)
    assert interest["withholding"] == pytest.approx(1.25)
    assert _proposal_queries(captured.captured_queries) == []


@pytest.mark.django_db
def test_blank_tax_explicit_zero_and_all_portfolios_match_single_scope(
    api_client, seeded, test_user
):
    blank_portfolio = _portfolio(test_user, name="Blank tax")
    zero_portfolio = _other_portfolio(test_user, "Explicit zero")
    _imported_income(
        test_user,
        blank_portfolio,
        entry_type=CashEntryType.DIVIDEND_CASH,
        role="DIVIDEND",
        amount="10",
        tax="0",
        tax_cell="",
        reference="DIV-BLANK",
        digest_seed="f",
    )
    _imported_income(
        test_user,
        zero_portfolio,
        entry_type=CashEntryType.DIVIDEND_CASH,
        role="DIVIDEND",
        amount="10",
        tax="0",
        tax_cell="0,00",
        reference="DIV-ZERO",
        digest_seed="g",
    )

    blank = _summary(api_client, portfolio_id=blank_portfolio.id)
    zero = _summary(api_client, portfolio_id=zero_portfolio.id)
    combined = _summary(api_client, portfolio_scope="all")

    assert _line(blank, "dividends")["withholding"] is None
    assert _line(blank, "dividends")["detail_status"] == "net_only"
    assert blank["realized_pl"] == pytest.approx(10)
    assert _line(zero, "dividends")["withholding"] == pytest.approx(0)
    assert _line(zero, "dividends")["detail_status"] == "gross_and_withholding"
    assert zero["realized_pl"] == pytest.approx(10)
    assert combined["realized_pl"] == pytest.approx(blank["realized_pl"] + zero["realized_pl"])
    assert _line(combined, "dividends")["net"] == pytest.approx(20)
    assert _line(combined, "dividends")["withholding"] is None
    assert blank.get("warnings", []) == []
    assert zero.get("warnings", []) == []
    assert combined.get("warnings", []) == []
    assert blank["realized_breakdown"]["warnings"] == []
    assert zero["realized_breakdown"]["warnings"] == []
    assert combined["realized_breakdown"]["warnings"] == []


@pytest.mark.django_db
def test_unreadable_or_missing_evidence_keeps_stored_zero(api_client, seeded, test_user):
    cases = [
        (
            "DIV-BOM",
            "\ufeff\n\n" + NATIVE_HEADER,
            "",
            None,
        ),
        (
            "DIV-ODD",
            " Date ; Status ; Reference ; Description ; Instrument Type ; Action ; "
            "ISIN ; Quantity ; Price ; Amount ; Fee ; Tax ; Currency \n",
            "0,00",
            0,
        ),
        ("DIV-DUP", NATIVE_HEADER.replace("tax;", "tax;tax;"), "0,00", 0),
        ("DIV-NOHDR", "date;amount;currency\n", "0,00", 0),
        ("DIV-MISMATCH", NATIVE_HEADER, "0,00", 0),
        ("DIV-EMPTYLINE", NATIVE_HEADER, "0,00", 0),
        ("DIV-SYNTH", "synthetic", "0,00", 0),
    ]
    for index, (reference, header, tax_cell, expected) in enumerate(cases):
        portfolio = (
            _portfolio(test_user, name=reference)
            if index == 0
            else _other_portfolio(test_user, reference)
        )
        line = _source_line(reference=reference, tax_cell=tax_cell)
        if reference == "DIV-MISMATCH":
            line = "2026-06-15;executed;" + reference
        if reference == "DIV-EMPTYLINE":
            line = ""
        source = header if reference == "DIV-SYNTH" else header + (line + "\n" if line else "")
        entry = _ledger(portfolio, CashEntryType.DIVIDEND_CASH, "10")
        proposal = _proposal(
            test_user,
            portfolio,
            source_text=source,
            digest_seed=chr(ord("h") + index),
        )
        _attach_component(
            proposal,
            entry,
            role="DIVIDEND",
            reference=reference,
            source_line=line,
            tax="0",
        )
        body = _summary(api_client, portfolio_id=portfolio.id)
        dividends = _line(body, "dividends")
        assert dividends["net"] == pytest.approx(10)
        assert body["realized_pl"] == pytest.approx(10)
        if expected is None:
            assert dividends["withholding"] is None
            assert dividends["detail_status"] == "net_only"
        else:
            assert dividends["withholding"] == pytest.approx(expected)
            assert dividends["detail_status"] == "gross_and_withholding"


@pytest.mark.django_db
def test_component_order_uses_first_tax_bearing_component(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    entry = _ledger(portfolio, CashEntryType.INTEREST, "5")
    proposal = _proposal(test_user, portfolio, source_text="synthetic", digest_seed="q")
    _attach_component(
        proposal,
        entry,
        role="INTEREST",
        reference="INT-FIRST",
        source_line="",
        tax="1.0000",
    )
    _attach_component(
        proposal,
        entry,
        role="FEE",
        reference="INT-SECOND",
        source_line="",
        tax="9.0000",
    )
    body = _summary(api_client, portfolio_id=portfolio.id)
    interest = _line(body, "broker_cash_interest")
    assert interest["net"] == pytest.approx(5)
    assert interest["withholding"] == pytest.approx(1)
    assert interest["gross"] == pytest.approx(6)


@pytest.mark.django_db
def test_reversal_linked_dividend_and_event_date_fx(api_client, seeded, test_user):
    portfolio = _portfolio(test_user)
    other = _other_portfolio(test_user, "FX child")

    kept, _ = _imported_income(
        test_user,
        portfolio,
        entry_type=CashEntryType.INTEREST,
        role="INTEREST",
        amount="6",
        tax="0",
        tax_cell="",
        reference="INT-KEEP",
        digest_seed="r",
    )
    voided, _ = _imported_income(
        test_user,
        portfolio,
        entry_type=CashEntryType.INTEREST,
        role="INTEREST",
        amount="7",
        tax="0",
        tax_cell="0,00",
        reference="INT-VOID",
        digest_seed="s",
        day=date(2026, 6, 11),
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=DAY,
        currency="EUR",
        entry_type=CashEntryType.ADJUSTMENT,
        amount=Decimal("-7"),
        is_reversal=True,
        reverses=voided,
        reversal_reason="void imported interest",
    )
    reversal_row = CashLedgerEntry.objects.get(reverses=voided)
    assert reversal_row.is_reversal is True
    assert kept.id != voided.id

    dividend = Transaction.objects.create(
        portfolio=portfolio,
        asset_symbol="AAPL",
        date=DAY,
        type=TransactionType.DIVIDEND,
        quantity=Decimal("0"),
        price_per_share=Decimal("0"),
        currency="EUR",
        fees=Decimal("0"),
        dividend_gross=Decimal("25"),
        dividend_tax_withheld=Decimal("5"),
    )
    linked = _ledger(portfolio, CashEntryType.DIVIDEND_CASH, "20", linked=dividend)
    proposal = _proposal(test_user, portfolio, source_text=NATIVE_HEADER, digest_seed="t")
    _attach_component(
        proposal,
        linked,
        role="DIVIDEND",
        reference="DIV-LINKED",
        source_line=_source_line(reference="DIV-LINKED", tax_cell=""),
        tax="0",
    )

    upsert_fx_rate(
        from_currency="USD",
        to_currency="EUR",
        row_date=DAY,
        rate=Decimal("0.90"),
    )
    _imported_income(
        test_user,
        other,
        entry_type=CashEntryType.INTEREST,
        role="INTEREST",
        amount="10",
        tax="2",
        tax_cell="2,00",
        reference="INT-USD",
        currency="USD",
        digest_seed="u",
    )

    body = _summary(api_client, portfolio_id=portfolio.id)
    assert _line(body, "broker_cash_interest")["net"] == pytest.approx(6)
    assert _line(body, "broker_cash_interest")["withholding"] is None
    assert _line(body, "dividends")["net"] == pytest.approx(20)
    assert _line(body, "dividends")["gross"] == pytest.approx(25)
    assert _line(body, "dividends")["withholding"] == pytest.approx(5)
    assert body["realized_pl"] == pytest.approx(26)

    fx_body = _summary(api_client, portfolio_id=other.id)
    interest = _line(fx_body, "broker_cash_interest")
    assert interest["net"] == pytest.approx(9)
    assert interest["gross"] == pytest.approx(10.8)
    assert interest["withholding"] == pytest.approx(1.8)
    assert fx_body["realized_pl"] == pytest.approx(9)
    assert fx_body["realized_breakdown"]["fx_status"] == "ok"
    assert fx_body["realized_breakdown"]["warnings"] == []
    assert not any(
        "Unconverted income" in warning for warning in fx_body.get("warnings", [])
    )

    combined = _summary(api_client, portfolio_scope="all")
    assert combined["realized_pl"] == pytest.approx(body["realized_pl"] + fx_body["realized_pl"])
    assert _line(combined, "dividends")["net"] == pytest.approx(20)
    assert _line(combined, "broker_cash_interest")["net"] == pytest.approx(15)
    assert combined["realized_breakdown"]["warnings"] == []
    assert body.get("warnings", []) == []
    assert body["realized_breakdown"]["warnings"] == []
