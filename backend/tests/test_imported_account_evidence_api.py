"""Imported account evidence for contribution coverage (#96).

Synthetic rows only. Evidence writes and transfer links must not change ledgers.
"""

from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry
from debt.bank_ledger_services import create_manual_cash_movement, seed_opening_balance
from debt.models import CashMovement
from debt.services import create_bank_account, update_bank_account
from portfolios.seed import ensure_default_portfolio
from transactions.models import (
    BrokerImportComponent,
    BrokerTradeImportProposal,
    StatementCorrectionEffect,
    StatementCorrectionProposal,
)


def _counts():
    return (CashLedgerEntry.objects.count(), CashMovement.objects.count())


def _report(client, portfolio_id):
    response = client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={portfolio_id}&display_currency=EUR"
    )
    assert response.status_code == 200, response.content
    return response.json()


def _checkpoint(client, portfolio_id, **overrides):
    payload = {
        "opening_date": "2026-01-01",
        "checkpoint_date": "2026-01-31",
        "account_kind": "BROKER",
        "currency": "EUR",
        "opening_cash_native": "0",
        "closing_cash_native": "0",
        "evidence_reference": "January statement balance",
    }
    payload.update(overrides)
    response = client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints?portfolio_id={portfolio_id}",
        payload,
        format="json",
    )
    assert response.status_code == 201, response.content
    return response.json()


def _opening(client, portfolio_id, identity):
    response = client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio_id}",
        {
            "classification": "OPENING_CAPITAL",
            "source_identity": identity,
            "evidence_reference": "Opening statement",
        },
        format="json",
    )
    assert response.status_code == 201, response.content


def _proposal(user, portfolio):
    return BrokerTradeImportProposal.objects.create(
        user=user,
        portfolio=portfolio,
        file_sha256="a" * 64,
        history_digest="b" * 64,
        plan_digest="c" * 64,
        source_text="synthetic",
        status=BrokerTradeImportProposal.Status.APPLIED,
    )


def _transfer_component(portfolio, proposal, *, role, amount, reference, source_row):
    entry = CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 2, 1),
        currency="EUR",
        entry_type=role,
        amount=amount,
    )
    return BrokerImportComponent.objects.create(
        portfolio=portfolio,
        proposal=proposal,
        provider_reference=reference,
        component_role=role,
        content_digest="d" * 64,
        source_row=source_row,
        source_line="synthetic",
        normalized_json={"role": role},
        ledger_entry=entry,
    )


@pytest.mark.django_db
def test_offsetting_account_differences_stay_separate(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 10),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100"),
    )
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 11),
        currency="USD",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("10"),
    )
    bank = create_bank_account(
        test_user,
        name="Savings",
        institution_name="Synthetic",
        account_number="offset",
        currency="EUR",
        portfolio_id=portfolio.id,
    )
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    create_manual_cash_movement(
        test_user,
        bank_account_id=bank.id,
        movement_type="MANUAL_DEPOSIT",
        amount=Decimal("100"),
        movement_date=date(2026, 1, 12),
        portfolio_id=portfolio.id,
    )
    _checkpoint(api_client, portfolio.id, closing_cash_native="150")
    _checkpoint(
        api_client,
        portfolio.id,
        account_kind="BANK",
        bank_account_id=bank.id,
        closing_cash_native="50",
        evidence_reference="January savings statement",
    )
    _checkpoint(
        api_client,
        portfolio.id,
        currency="USD",
        closing_cash_native="10",
        evidence_reference="January USD statement",
    )
    _opening(api_client, portfolio.id, "broker_opening:2026-01-01")
    _opening(api_client, portfolio.id, f"bank_opening:{bank.id}")
    report = _report(api_client, portfolio.id)
    by_label = {row["label"]: row for row in report["account_findings"]}
    broker = by_label[f"broker portfolio={portfolio.id} EUR"]
    savings = by_label[f"bank_account:{bank.id} EUR"]
    usd = by_label[f"broker portfolio={portfolio.id} USD"]
    assert broker["unexplained_difference"] == 50
    assert savings["unexplained_difference"] == -50
    assert usd["unexplained_difference"] == 0
    assert usd["closing_status"] == "independent"
    assert broker["unexplained_difference"] + savings["unexplained_difference"] == 0
    assert "unexplained_cash_difference" in report["blockers"]
    assert "net_unexplained" not in report
    assert len(report["checkpoints"]) >= 3
    confirm = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": report["revision"],
            "evidence_summary": "Offsetting accounts are not covered",
        },
        format="json",
    )
    assert confirm.status_code == 422, confirm.content


@pytest.mark.django_db
def test_source_derived_closing_is_not_independent(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 10),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("100"),
    )
    created = _checkpoint(
        api_client,
        portfolio.id,
        closing_cash_native="100",
        evidence_reference=f"source_sum:broker:{portfolio.id}:EUR",
    )
    _opening(api_client, portfolio.id, "broker_opening:2026-01-01")
    _opening(api_client, portfolio.id, f"source_sum:broker:{portfolio.id}:EUR")
    before = _counts()
    report = _report(api_client, portfolio.id)
    assert _counts() == before
    finding = next(row for row in report["account_findings"] if row["currency"] == "EUR" and row["account_kind"] == "BROKER")
    assert finding["closing_status"] == "source_derived"
    assert finding["opening_status"] == "supported"
    assert "source_derived_closing" in report["blockers"]
    assert any("not an independent" in line or "not an independent statement balance" in line or "source-derived" in line for line in finding["required_evidence"])
    for status in ("reconciled_since_date", "complete_from_inception"):
        denied = api_client.post(
            f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
            {
                "status": status,
                "reviewed_revision": report["revision"],
                "evidence_summary": "Reconstructed closing",
            },
            format="json",
        )
        assert denied.status_code == 422, denied.content
    corrected = api_client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{created['id']}/supersede?portfolio_id={portfolio.id}",
        {
            "opening_date": "2026-01-01",
            "checkpoint_date": "2026-01-31",
            "account_kind": "BROKER",
            "currency": "EUR",
            "opening_cash_native": "0",
            "closing_cash_native": "100",
            "evidence_reference": "January broker statement balance",
            "correction_reason": "Replace the reconstructed sum with the statement balance",
        },
        format="json",
    )
    assert corrected.status_code == 201, corrected.content
    after = _report(api_client, portfolio.id)
    assert "source_derived_closing" not in after["blockers"]
    assert after["checkpoint_history"]
    assert _counts() == before


@pytest.mark.django_db
def test_verified_transfer_link_posts_no_cash_and_rejects_amount_pairs(
    api_client, legacy_seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    proposal = _proposal(test_user, portfolio)
    outgoing = _transfer_component(
        portfolio,
        proposal,
        role="TRANSFER_OUT",
        amount=Decimal("-40"),
        reference="OUT-1",
        source_row=1,
    )
    incoming = _transfer_component(
        portfolio,
        proposal,
        role="TRANSFER_IN",
        amount=Decimal("40"),
        reference="IN-1",
        source_row=2,
    )
    _checkpoint(api_client, portfolio.id, closing_cash_native="0")
    _opening(api_client, portfolio.id, "broker_opening:2026-01-01")
    before = _counts()
    report = _report(api_client, portfolio.id)
    assert "unresolved_transfer" in report["blockers"]
    finding = report["account_findings"][0]
    assert any(item["state"] == "unmatched" for item in finding["unmatched_transfers"])
    amount_pair = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio.id}",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"broker_component:{outgoing.id}",
            "counterpart_identity": f"broker_component:{incoming.id}",
        },
        format="json",
    )
    assert amount_pair.status_code == 422, amount_pair.content
    assert _counts() == before
    digest_before = _report(api_client, portfolio.id)["revision"]
    outgoing.content_digest = "e" * 64
    outgoing.save(update_fields=["content_digest"])
    assert _report(api_client, portfolio.id)["revision"] != digest_before
    stale_revision = _report(api_client, portfolio.id)["revision"]
    linked = api_client.post(
        "/api/v1/transactions/broker-stock-import/transfer-links",
        {
            "outgoing_component_id": outgoing.id,
            "incoming_component_id": incoming.id,
        },
        format="json",
    )
    assert linked.status_code == 200, linked.content
    assert linked.json()["posted"] is False
    assert _counts() == before
    after_link = _report(api_client, portfolio.id)
    assert after_link["revision"] != stale_revision
    stale = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "needs_review",
            "reviewed_revision": stale_revision,
            "evidence_summary": "Link changed the revision",
        },
        format="json",
    )
    assert stale.status_code == 409, stale.content
    link_id = linked.json()["link_id"]
    evidenced = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio.id}",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"broker_transfer_link:{link_id}",
            "counterpart_identity": f"broker_transfer_link:{link_id}",
        },
        format="json",
    )
    assert evidenced.status_code == 201, evidenced.content
    assert _counts() == before
    ready = _report(api_client, portfolio.id)
    assert "unresolved_transfer" not in ready["blockers"]
    confirmed = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": ready["revision"],
            "evidence_summary": "Verified link",
        },
        format="json",
    )
    assert confirmed.status_code == 201, confirmed.content
    assert _report(api_client, portfolio.id)["status"] == "reconciled_since_date"
    proposal_row = StatementCorrectionProposal.objects.create(
        user=test_user,
        portfolio=portfolio,
        reason="Synthetic correction",
        history_digest="f" * 64,
        plan_digest="g" * 64,
        status=StatementCorrectionProposal.Status.APPLIED,
    )
    StatementCorrectionEffect.objects.create(
        proposal=proposal_row,
        row_number=1,
        effect="reversal",
        reason="Synthetic correction",
        source_kind="broker_component",
        source_id=outgoing.id,
        source_identity=f"broker_component:{outgoing.id}",
    )
    reopened = _report(api_client, portfolio.id)
    assert reopened["revision"] != ready["revision"]
    assert reopened["status"] == "needs_review"
    replay = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": ready["revision"],
            "evidence_summary": "Correction changed the revision",
        },
        format="json",
    )
    assert replay.status_code == 409, replay.content
    assert _counts() == before


@pytest.mark.django_db
def test_cross_owner_transfer_evidence_is_rejected(api_client, legacy_seeded, test_user, other_user):
    from portfolios.services import create_portfolio
    from transactions.models import BrokerTransferLink

    portfolio = ensure_default_portfolio(test_user)
    other = create_portfolio(other_user, name="Other book")
    proposal = _proposal(other_user, other)
    outgoing = _transfer_component(
        other, proposal, role="TRANSFER_OUT", amount=Decimal("-5"), reference="X-OUT", source_row=1
    )
    incoming = _transfer_component(
        other, proposal, role="TRANSFER_IN", amount=Decimal("5"), reference="X-IN", source_row=2
    )
    link = BrokerTransferLink.objects.create(
        user=other_user,
        outgoing_component=outgoing,
        incoming_component=incoming,
    )
    before = _counts()
    response = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio.id}",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"broker_transfer_link:{link.id}",
            "counterpart_identity": f"broker_transfer_link:{link.id}",
        },
        format="json",
    )
    assert response.status_code == 422, response.content
    assert _counts() == before


@pytest.mark.django_db
def test_inception_and_reconciled_since_stay_distinct(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user,
        name="Opened savings",
        institution_name="Synthetic",
        account_number="inception",
        currency="EUR",
        portfolio_id=portfolio.id,
        opening_balance=Decimal("80"),
        include_in_portfolio_value=True,
    )
    opening_row = seed_opening_balance(test_user, bank.id, movement_date=date(2026, 1, 10))
    opening_row.portfolio_id = portfolio.id
    opening_row.save(update_fields=["portfolio_id", "updated_at"])
    _checkpoint(
        api_client,
        portfolio.id,
        account_kind="BANK",
        bank_account_id=bank.id,
        closing_cash_native="80",
        evidence_reference="Savings statement opening carried forward",
    )
    _opening(api_client, portfolio.id, f"bank_opening:{bank.id}")
    before = _counts()
    report = _report(api_client, portfolio.id)
    assert "incomplete_inception_funding" in report["blockers"], report["blockers"]
    finding = report["account_findings"][0]
    assert finding["opening_status"] == "supported"
    assert finding["closing_status"] == "independent"
    since = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": report["revision"],
            "evidence_summary": "Supported from the statement date",
        },
        format="json",
    )
    assert since.status_code == 201, since.content
    assert _report(api_client, portfolio.id)["status"] == "reconciled_since_date"
    inception = api_client.post(
        f"/api/v1/portfolio/reconciliation/confirm?portfolio_id={portfolio.id}",
        {
            "status": "complete_from_inception",
            "reviewed_revision": report["revision"],
            "evidence_summary": "Opening balance is not inception",
        },
        format="json",
    )
    assert inception.status_code == 422, inception.content
    assert _report(api_client, portfolio.id)["status"] == "reconciled_since_date"
    assert _counts() == before


@pytest.mark.django_db
def test_inclusion_change_reopens_the_revision(api_client, legacy_seeded, test_user):
    portfolio = ensure_default_portfolio(test_user)
    bank = create_bank_account(
        test_user,
        name="Later included",
        institution_name="Synthetic",
        account_number="include",
        currency="EUR",
        portfolio_id=portfolio.id,
    )
    before = _report(api_client, portfolio.id)["revision"]
    update_bank_account(test_user, bank.id, include_in_portfolio_value=True)
    assert _report(api_client, portfolio.id)["revision"] != before
