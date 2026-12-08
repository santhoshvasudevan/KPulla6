"""All Portfolios broker checkpoints name one portfolio (#96 fix).

A stored scope total stays inspectable and does not prove each broker portfolio.
Synthetic rows only. Checkpoint writes must not change ledgers.
"""

from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model

from cash.models import CashEntryType, CashLedgerEntry
from portfolios.models import ContributionCoverageCheckpoint, Portfolio
from portfolios.seed import ensure_default_portfolio


def _deposit(portfolio, amount):
    return CashLedgerEntry.objects.create(
        portfolio=portfolio,
        date=date(2026, 1, 15),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal(amount),
    )


def _report(client, query):
    response = client.get(f"/api/v1/portfolio/reconciliation-report?{query}&display_currency=EUR")
    assert response.status_code == 200, response.content
    return response.json()


def _checkpoint(client, query, *, portfolio_id=None, closing="0", reference="January statement"):
    payload = {
        "opening_date": "2026-01-01",
        "checkpoint_date": "2026-01-31",
        "account_kind": "BROKER",
        "currency": "EUR",
        "opening_cash_native": "0",
        "closing_cash_native": closing,
        "evidence_reference": reference,
    }
    if portfolio_id is not None:
        payload["portfolio_id"] = portfolio_id
    return client.post(f"/api/v1/portfolio/reconciliation/checkpoints?{query}", payload, format="json")


def _supersede(client, checkpoint_id, *, portfolio_id, closing, reason):
    return client.post(
        f"/api/v1/portfolio/reconciliation/checkpoints/{checkpoint_id}/supersede?portfolio_scope=all",
        {
            "opening_date": "2026-01-01",
            "checkpoint_date": "2026-01-31",
            "account_kind": "BROKER",
            "currency": "EUR",
            "portfolio_id": portfolio_id,
            "opening_cash_native": "0",
            "closing_cash_native": closing,
            "evidence_reference": "January statement",
            "correction_reason": reason,
        },
        format="json",
    )


def _opening(client, query):
    response = client.post(
        f"/api/v1/portfolio/reconciliation/evidence?{query}",
        {
            "classification": "OPENING_CAPITAL",
            "source_identity": "broker_opening:2026-01-01",
            "evidence_reference": "Opening statement",
        },
        format="json",
    )
    assert response.status_code == 201, response.content


def _confirm(client, query, revision):
    return client.post(
        f"/api/v1/portfolio/reconciliation/confirm?{query}&display_currency=EUR",
        {
            "status": "reconciled_since_date",
            "reviewed_revision": revision,
            "evidence_summary": "Named broker statements",
        },
        format="json",
    )


def _broker_finding(report, portfolio_id):
    rows = [
        row
        for row in report["account_findings"]
        if row["account_kind"] == "BROKER" and row["portfolio_id"] == portfolio_id
    ]
    assert len(rows) == 1, report["account_findings"]
    return rows[0]


def _named_checkpoint(report, portfolio_id):
    rows = [
        row
        for row in report["checkpoints"]
        if row.get("portfolio_id") == portfolio_id and not row.get("aggregate_scope_checkpoint")
    ]
    assert len(rows) == 1, report["checkpoints"]
    return rows[0]


@pytest.mark.django_db
def test_aggregate_broker_total_cannot_hide_offsetting_portfolios(api_client, test_user):
    alpha = ensure_default_portfolio(test_user)
    alpha.name = "Alpha"
    alpha.base_currency = "EUR"
    alpha.save(update_fields=["name", "base_currency", "updated_at"])
    beta = Portfolio.objects.create(
        user=test_user, name="Beta", base_currency="EUR", is_active=True
    )
    _deposit(alpha, "100")
    _deposit(beta, "100")
    ledger_after_deposits = CashLedgerEntry.objects.count()
    ContributionCoverageCheckpoint.objects.create(
        user=test_user,
        portfolio=None,
        scope_kind="all",
        account_kind="BROKER",
        currency="EUR",
        opening_date=date(2026, 1, 1),
        checkpoint_date=date(2026, 1, 31),
        opening_cash_native=Decimal("0"),
        closing_cash_native=Decimal("200"),
        evidence_reference="Combined statement",
        created_by=test_user,
    )

    hidden = _report(api_client, "portfolio_scope=all")
    aggregate = next(row for row in hidden["checkpoints"] if row.get("aggregate_scope_checkpoint"))
    assert aggregate["unexplained_difference"] == 0
    assert aggregate["matched"] is True
    alpha_gap = _broker_finding(hidden, alpha.id)
    beta_gap = _broker_finding(hidden, beta.id)
    assert alpha_gap["closing_status"] == "missing_checkpoint"
    assert beta_gap["closing_status"] == "missing_checkpoint"
    assert "not proof" in " ".join(alpha_gap["required_evidence"])
    assert "not proof" in " ".join(beta_gap["required_evidence"])
    assert "missing_component_checkpoint" in hidden["blockers"]
    refused = _confirm(api_client, "portfolio_scope=all", hidden["revision"])
    assert refused.status_code == 422, refused.content

    unnamed = _checkpoint(api_client, "portfolio_scope=all", closing="200")
    assert unnamed.status_code == 422, unnamed.content
    assert "portfolio_id is required" in unnamed.json()["detail"]

    other = get_user_model().objects.create_user(username="other-broker", password="synthetic")
    foreign = Portfolio.objects.create(user=other, name="Foreign", base_currency="EUR", is_active=True)
    assert _checkpoint(api_client, "portfolio_scope=all", portfolio_id=foreign.id, closing="100").status_code == 422
    inactive = Portfolio.objects.create(
        user=test_user, name="Closed", base_currency="EUR", is_active=False
    )
    assert _checkpoint(api_client, "portfolio_scope=all", portfolio_id=inactive.id, closing="100").status_code == 422

    assert _checkpoint(api_client, "portfolio_scope=all", portfolio_id=alpha.id, closing="150").status_code == 201
    assert _checkpoint(api_client, "portfolio_scope=all", portfolio_id=beta.id, closing="50").status_code == 201
    offset = _report(api_client, "portfolio_scope=all")
    assert _broker_finding(offset, alpha.id)["unexplained_difference"] == 50
    assert _broker_finding(offset, beta.id)["unexplained_difference"] == -50
    assert _broker_finding(offset, alpha.id)["closing_status"] == "unexplained"
    assert _broker_finding(offset, beta.id)["closing_status"] == "unexplained"
    assert next(row for row in offset["checkpoints"] if row.get("aggregate_scope_checkpoint"))["unexplained_difference"] == 0
    assert _confirm(api_client, "portfolio_scope=all", offset["revision"]).status_code == 422

    alpha_named = _named_checkpoint(offset, alpha.id)
    retarget = _supersede(
        api_client, alpha_named["id"], portfolio_id=beta.id, closing="100", reason="Point Alpha at Beta"
    )
    assert retarget.status_code == 422, retarget.content
    assert "broker portfolio" in retarget.json()["detail"]
    assert _named_checkpoint(_report(api_client, "portfolio_scope=all"), alpha.id)["id"] == alpha_named["id"]

    assert _supersede(
        api_client, alpha_named["id"], portfolio_id=alpha.id, closing="100", reason="Use Alpha's statement"
    ).status_code == 201
    corrected = _report(api_client, "portfolio_scope=all")
    assert _supersede(
        api_client,
        _named_checkpoint(corrected, beta.id)["id"],
        portfolio_id=beta.id,
        closing="100",
        reason="Use Beta's statement",
    ).status_code == 201
    _opening(api_client, "portfolio_scope=all")
    ready = _report(api_client, "portfolio_scope=all")
    assert _broker_finding(ready, alpha.id)["closing_status"] == "independent"
    assert _broker_finding(ready, beta.id)["closing_status"] == "independent"
    assert _broker_finding(ready, alpha.id)["unexplained_difference"] == 0
    assert _broker_finding(ready, beta.id)["unexplained_difference"] == 0
    assert any(row.get("aggregate_scope_checkpoint") for row in ready["checkpoints"])
    confirmed = _confirm(api_client, "portfolio_scope=all", ready["revision"])
    assert confirmed.status_code == 201, confirmed.content
    assert _report(api_client, "portfolio_scope=all")["status"] == "reconciled_since_date"

    for portfolio in (alpha, beta):
        query = f"portfolio_id={portfolio.id}"
        assert _checkpoint(api_client, query, closing="100").status_code == 201
        _opening(api_client, query)
        single = _report(api_client, query)
        assert _confirm(api_client, query, single["revision"]).status_code == 201, single["blockers"]

    alpha_revision = _report(api_client, f"portfolio_id={alpha.id}")["revision"]
    beta_before = _report(api_client, f"portfolio_id={beta.id}")
    all_before = _report(api_client, "portfolio_scope=all")
    active_alpha = _named_checkpoint(all_before, alpha.id)
    assert _supersede(
        api_client,
        active_alpha["id"],
        portfolio_id=alpha.id,
        closing="100",
        reason="Restate Alpha after confirmation",
    ).status_code == 201
    assert _report(api_client, "portfolio_scope=all")["status"] == "needs_review"
    assert _report(api_client, "portfolio_scope=all")["revision"] != all_before["revision"]
    alpha_after = _report(api_client, f"portfolio_id={alpha.id}")
    assert alpha_after["status"] == "needs_review"
    assert alpha_after["revision"] != alpha_revision
    beta_after = _report(api_client, f"portfolio_id={beta.id}")
    assert beta_after["status"] == "reconciled_since_date"
    assert beta_after["revision"] == beta_before["revision"]
    assert CashLedgerEntry.objects.count() == ledger_after_deposits


@pytest.mark.django_db
def test_single_portfolio_broker_checkpoint_stays_bound_to_that_portfolio(api_client, test_user):
    portfolio = ensure_default_portfolio(test_user)
    portfolio.base_currency = "EUR"
    portfolio.save(update_fields=["base_currency", "updated_at"])
    _deposit(portfolio, "40")
    created = _checkpoint(api_client, f"portfolio_id={portfolio.id}", closing="40")
    assert created.status_code == 201, created.content
    report = _report(api_client, f"portfolio_id={portfolio.id}")
    finding = _broker_finding(report, portfolio.id)
    assert finding["closing_status"] == "independent"
    assert finding["unexplained_difference"] == 0
    assert report["checkpoints"][0]["portfolio_id"] == portfolio.id
    assert report["checkpoints"][0]["aggregate_scope_checkpoint"] is False
