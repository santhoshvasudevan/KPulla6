from datetime import date
from decimal import Decimal

import pytest

from cash.models import CashEntryType, CashLedgerEntry, CashTransferGroup
from portfolios.models import ContributionEvidenceRecord, Portfolio
from portfolios.seed import ensure_default_portfolio


def _make_transfer(user, *, source=None, target=None, source_currency="EUR", target_currency="EUR",
                   source_amount="100", target_amount="100", rate="1"):
    source = source or ensure_default_portfolio(user)
    target = target or Portfolio.objects.create(
        user=user, name="Target", base_currency="EUR", is_active=True
    )
    group = CashTransferGroup.objects.create(
        date=date(2026, 3, 1),
        source_portfolio=source,
        target_portfolio=target,
        source_currency=source_currency,
        target_currency=target_currency,
        source_amount=Decimal(source_amount),
        target_amount=Decimal(target_amount),
        user_rate=Decimal(rate),
    )
    out_entry = CashLedgerEntry.objects.create(
        portfolio=source,
        date=date(2026, 3, 1),
        currency=source_currency,
        entry_type=CashEntryType.TRANSFER_OUT,
        amount=-Decimal(source_amount),
        transfer_group=group,
    )
    in_entry = CashLedgerEntry.objects.create(
        portfolio=target,
        date=date(2026, 3, 1),
        currency=target_currency,
        entry_type=CashEntryType.TRANSFER_IN,
        amount=Decimal(target_amount),
        transfer_group=group,
    )
    return source, target, group, out_entry, in_entry


@pytest.mark.django_db
def test_nonexistent_transfer_source_is_rejected_without_creating_evidence(
    api_client, legacy_seeded, test_user
):
    portfolio = ensure_default_portfolio(test_user)
    before = ContributionEvidenceRecord.objects.count()
    res = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio.id}",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": "not-a-real-ledger-row",
            "counterpart_identity": "broker_ledger:1",
            "evidence_reference": "bad",
        },
        format="json",
    )
    assert res.status_code == 422
    assert "source_identity" in res.json()["detail"].lower() or "must look like" in res.json()["detail"].lower()
    assert ContributionEvidenceRecord.objects.count() == before


@pytest.mark.django_db
def test_missing_counterpart_rejected(api_client, legacy_seeded, test_user):
    portfolio, _, group, _, _ = _make_transfer(test_user)
    before = ContributionEvidenceRecord.objects.count()
    res = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio.id}",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"transfer_group:{group.id}",
            "counterpart_identity": "",
        },
        format="json",
    )
    assert res.status_code == 422
    assert "counterpart" in res.json()["detail"].lower()
    assert ContributionEvidenceRecord.objects.count() == before


@pytest.mark.django_db
def test_wrong_owner_transfer_evidence_rejected(api_client, legacy_seeded, test_user, other_user):
    _, _, group, _, _ = _make_transfer(other_user)
    portfolio = ensure_default_portfolio(test_user)
    before = ContributionEvidenceRecord.objects.filter(user=test_user).count()
    res = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={portfolio.id}",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"transfer_group:{group.id}",
            "counterpart_identity": f"transfer_group:{group.id}",
        },
        format="json",
    )
    assert res.status_code == 422
    assert "another owner" in res.json()["detail"].lower() or "not found" in res.json()["detail"].lower()
    assert ContributionEvidenceRecord.objects.filter(user=test_user).count() == before


@pytest.mark.django_db
def test_duplicate_and_inconsistent_transfer_evidence_rejected(api_client, legacy_seeded, test_user):
    source, target, group, out_entry, in_entry = _make_transfer(test_user)
    ok = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={source.id}",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"transfer_group:{group.id}",
            "counterpart_identity": f"transfer_group:{group.id}",
            "evidence_reference": "pair-1",
        },
        format="json",
    )
    assert ok.status_code == 201
    dup = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={source.id}",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"broker_ledger:{out_entry.id}",
            "counterpart_identity": f"broker_ledger:{in_entry.id}",
        },
        format="json",
    )
    assert dup.status_code == 422
    assert "duplicate" in dup.json()["detail"].lower()

    # Unrelated deposit cannot pair with a transfer leg.
    deposit = CashLedgerEntry.objects.create(
        portfolio=source,
        date=date(2026, 3, 2),
        currency="EUR",
        entry_type=CashEntryType.CASH_DEPOSIT,
        amount=Decimal("50"),
    )
    inconsistent = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_scope=all",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"broker_ledger:{out_entry.id}",
            "counterpart_identity": f"broker_ledger:{deposit.id}",
        },
        format="json",
    )
    assert inconsistent.status_code == 422


@pytest.mark.django_db
def test_valid_same_and_cross_currency_transfer_evidence(api_client, legacy_seeded, test_user):
    source, target, group, out_entry, in_entry = _make_transfer(test_user)
    same = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={source.id}",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"broker_ledger:{out_entry.id}",
            "counterpart_identity": f"broker_ledger:{in_entry.id}",
        },
        format="json",
    )
    assert same.status_code == 201

    # Cross-currency recorded amounts differ by design and remain valid.
    x_source, x_target, x_group, x_out, x_in = _make_transfer(
        test_user,
        source=target,
        target=Portfolio.objects.create(user=test_user, name="USD Target", base_currency="USD", is_active=True),
        source_currency="EUR",
        target_currency="USD",
        source_amount="100",
        target_amount="110",
        rate="1.1",
    )
    cross = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_scope=all",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"transfer_group:{x_group.id}",
            "counterpart_identity": f"transfer_group:{x_group.id}",
        },
        format="json",
    )
    assert cross.status_code == 201
    report = api_client.get(
        "/api/v1/portfolio/reconciliation-report?portfolio_scope=all&display_currency=EUR"
    ).json()
    assert any(c["identity"] == f"transfer_group:{x_group.id}" for c in report["evidence_candidates"])
    ids = {row["id"] for row in report["evidence"] if row["classification"] == "TRANSFER_PAIR"}
    assert same.json()["id"] in ids or cross.json()["id"] in ids


@pytest.mark.django_db
def test_provenance_note_does_not_resolve_transfer_blocker(api_client, legacy_seeded, test_user):
    source, _, group, _, _ = _make_transfer(test_user)
    note = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_id={source.id}",
        {
            "classification": "PROVENANCE_NOTE",
            "source_identity": "owner note",
            "note": "looks fine",
        },
        format="json",
    )
    assert note.status_code == 201
    report = api_client.get(
        f"/api/v1/portfolio/reconciliation-report?portfolio_id={source.id}&display_currency=EUR"
    ).json()
    assert "unresolved_transfer" in report["blockers"]


@pytest.mark.django_db
def test_evidence_create_does_not_mutate_financial_rows(api_client, legacy_seeded, test_user):
    source, target, group, out_entry, in_entry = _make_transfer(test_user)
    before_amounts = list(
        CashLedgerEntry.objects.filter(id__in=[out_entry.id, in_entry.id]).order_by("id").values_list("amount", flat=True)
    )
    before_group = (group.source_amount, group.target_amount, group.source_currency, group.target_currency)
    res = api_client.post(
        f"/api/v1/portfolio/reconciliation/evidence?portfolio_scope=all",
        {
            "classification": "TRANSFER_PAIR",
            "source_identity": f"transfer_group:{group.id}",
            "counterpart_identity": f"broker_ledger:{in_entry.id}",
        },
        format="json",
    )
    assert res.status_code == 201
    after_amounts = list(
        CashLedgerEntry.objects.filter(id__in=[out_entry.id, in_entry.id]).order_by("id").values_list("amount", flat=True)
    )
    group.refresh_from_db()
    assert after_amounts == before_amounts
    assert (group.source_amount, group.target_amount, group.source_currency, group.target_currency) == before_group
