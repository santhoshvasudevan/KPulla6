"""Covered-writer revision, durable refresh work, and bounded pair rebuild (#168).

Only ``transactions.services.create_transaction`` is a covered writer in this
slice. Untracked source changes fail closed to independent reads. Reads never
enqueue work.

This is a guarded synthetic slice. Digests hash disposable-fixture tables, not
an unbounded production catalog. A covered insert may add a symbol whose cached
prices were already present; uncovered signatures therefore do not depend on
the current transaction-symbol set.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from cash.models import CashEntryType, CashLedgerEntry
from debt.models import (
    BankAccount,
    CashMovement,
    FixedDeposit,
    FixedDepositInterestPayment,
    FixedDepositPendingPayout,
    FixedDepositSettlement,
)
from fx.models import FXRate
from market_data.models import Asset, HistoricalPrice
from portfolios.models import (
    DashboardRefreshWork,
    DashboardSourceRevision,
    DashboardValuationPairPublication,
    DashboardValuationPairSet,
    Portfolio,
)
from portfolios.report_payloads import (
    build_summary_payload,
    build_value_performance_payload,
)
from portfolios.saved_dashboard_pair import (
    PAIR_RANGE,
    PAYLOAD_FORMAT,
    RETAINED_VERSIONS,
    PairIdentity,
    SavedDashboardPairError,
    json_ready,
    membership_key,
    publication_identity_fields,
    require_saved_pair_runtime_before_write,
    resolve_saved_pair_identity,
    saved_pair_runtime_allowed,
    _scope_for_identity,
)
from settings_app.models import AppSettings
from transactions.models import (
    PendingMutualFundPurchase,
    PendingMutualFundRedemption,
    StockTransactionIdentity,
    Transaction,
)

COVERED_WRITER = "transactions.services.create_transaction"
LEASE_SECONDS = 30
MAX_RETRIES = 5
SETTLEMENT_TYPES = (CashEntryType.BUY_SETTLEMENT, CashEntryType.SELL_SETTLEMENT)
FRESHNESS_SAVED = "saved_not_established_current"
FRESHNESS_CURRENT = "current"
FRESHNESS_UPDATING = "updating"
FRESHNESS_FAILED = "update_failed"
CHECK_AFTER_SAVED_MS = 1000
CHECK_AFTER_UPDATING_MS = 400
CLAIM_BOUND = 8


def _digest(payload) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _owner_portfolio_ids(user) -> list[int]:
    return list(
        Portfolio.objects.filter(user=user).order_by("id").values_list("id", flat=True)
    )


def covered_fingerprint(user, *, exclude_transaction_id=None) -> str:
    portfolio_ids = _owner_portfolio_ids(user)
    trades_qs = Transaction.objects.filter(portfolio_id__in=portfolio_ids)
    identities_qs = StockTransactionIdentity.objects.filter(
        transaction__portfolio_id__in=portfolio_ids
    )
    settlements_qs = CashLedgerEntry.objects.filter(
        portfolio_id__in=portfolio_ids,
        entry_type__in=SETTLEMENT_TYPES,
        linked_transaction_id__isnull=False,
    )
    if exclude_transaction_id is not None:
        trades_qs = trades_qs.exclude(pk=exclude_transaction_id)
        identities_qs = identities_qs.exclude(transaction_id=exclude_transaction_id)
        settlements_qs = settlements_qs.exclude(
            linked_transaction_id=exclude_transaction_id
        )
    trades = list(
        trades_qs.order_by("id").values_list(
            "id",
            "portfolio_id",
            "asset_symbol",
            "date",
            "type",
            "quantity",
            "price_per_share",
            "currency",
            "fees",
            "actual_cash_received",
        )
    )
    identities = list(
        identities_qs.order_by("id").values_list(
            "id", "transaction_id", "symbol", "price_check_revision"
        )
    )
    settlements = list(
        settlements_qs.order_by("id").values_list(
            "id",
            "portfolio_id",
            "date",
            "entry_type",
            "amount",
            "currency",
            "linked_transaction_id",
        )
    )
    return _digest({"trades": trades, "identities": identities, "settlements": settlements})


def uncovered_digest(user) -> str:
    portfolios = list(
        Portfolio.objects.filter(user=user)
        .order_by("id")
        .values_list(
            "id",
            "is_active",
            "cash_aware_enabled",
            "base_currency",
            "is_default",
        )
    )
    settings_row = (
        AppSettings.objects.filter(user=user)
        .values_list(
            "display_currency",
            "dashboard_default_scope",
            "dashboard_default_portfolio_id",
        )
        .first()
    )
    last_sync = list(
        AppSettings.objects.order_by("id").values_list("id", "last_sync_timestamp")[:1]
    )
    portfolio_ids = [row[0] for row in portfolios]
    # Disposable synthetic slice: hash fixture market tables in full so a covered
    # insert of a new symbol does not change which cached rows are captured.
    prices = list(
        HistoricalPrice.objects.order_by("asset_symbol", "date", "id").values_list(
            "asset_symbol",
            "date",
            "close_price",
            "currency",
            "asset_type",
            "updated_at",
        )
    )
    fx_rows = list(
        FXRate.objects.order_by("from_currency", "to_currency", "date", "id").values_list(
            "from_currency",
            "to_currency",
            "date",
            "rate",
            "updated_at",
        )
    )
    cash_rows = list(
        CashLedgerEntry.objects.filter(portfolio_id__in=portfolio_ids)
        .exclude(
            entry_type__in=SETTLEMENT_TYPES,
            linked_transaction_id__isnull=False,
        )
        .order_by("id")
        .values_list(
            "id",
            "portfolio_id",
            "date",
            "entry_type",
            "amount",
            "currency",
            "linked_transaction_id",
        )
    )
    banks = list(
        BankAccount.objects.filter(user=user)
        .order_by("id")
        .values_list(
            "id",
            "is_active",
            "include_in_portfolio_value",
            "portfolio_id",
            "currency",
            "opening_balance",
            "current_balance",
        )
    )
    movements = list(
        CashMovement.objects.filter(bank_account__user=user)
        .order_by("id")
        .values_list("id", "bank_account_id", "movement_date", "amount", "movement_type")
    )
    deposits = list(
        FixedDeposit.objects.filter(user=user)
        .order_by("id")
        .values_list(
            "id",
            "portfolio_id",
            "bank_account_id",
            "is_active",
            "status",
            "principal_amount",
            "currency",
            "interest_rate_percent",
            "interest_payout_frequency",
            "investment_date",
            "maturity_date",
            "estimated_maturity_value",
            "expected_maturity_value",
            "updated_at",
        )
    )
    fd_interest = list(
        FixedDepositInterestPayment.objects.filter(user=user)
        .order_by("id")
        .values_list(
            "id",
            "fixed_deposit_id",
            "payment_date",
            "gross_interest",
            "tax_withheld",
            "net_interest",
            "is_reversed",
        )
    )
    fd_settlements = list(
        FixedDepositSettlement.objects.filter(user=user)
        .order_by("id")
        .values_list(
            "id",
            "fixed_deposit_id",
            "settlement_type",
            "settlement_date",
            "principal_returned",
            "net_interest",
            "total_net_proceeds",
        )
    )
    fd_pending = list(
        FixedDepositPendingPayout.objects.filter(user=user)
        .order_by("id")
        .values_list(
            "id",
            "fixed_deposit_id",
            "status",
            "expected_payout_date",
            "suggested_net_interest",
        )
    )
    pending_buys = list(
        PendingMutualFundPurchase.objects.filter(portfolio_id__in=portfolio_ids)
        .order_by("id")
        .values_list(
            "id",
            "portfolio_id",
            "folio_id",
            "investment_date",
            "nav_date",
            "paid_value",
            "currency",
            "completed_transaction_id",
        )
    )
    pending_sells = list(
        PendingMutualFundRedemption.objects.filter(portfolio_id__in=portfolio_ids)
        .order_by("id")
        .values_list(
            "id",
            "portfolio_id",
            "folio_id",
            "execution_date",
            "units",
            "currency",
            "receipt_date",
            "settlement",
            "statement_net_receivable",
            "receipt_amount",
            "verified_nav",
            "completed_transaction_id",
        )
    )
    assets = list(
        Asset.objects.order_by("id").values_list(
            "id", "symbol", "asset_type", "primary_asset_class", "currency", "is_active"
        )
    )
    return _digest(
        {
            "portfolios": portfolios,
            "settings": settings_row,
            "last_sync": last_sync,
            "prices": prices,
            "fx": fx_rows,
            "cash": cash_rows,
            "banks": banks,
            "movements": movements,
            "deposits": deposits,
            "fd_interest": fd_interest,
            "fd_settlements": fd_settlements,
            "fd_pending": fd_pending,
            "pending_buys": pending_buys,
            "pending_sells": pending_sells,
            "assets": assets,
        }
    )


def ensure_revision(user) -> DashboardSourceRevision:
    revision, _created = DashboardSourceRevision.objects.get_or_create(user=user)
    return revision


def capture_publication_inputs(user) -> dict:
    revision = ensure_revision(user)
    return {
        "covered_generation": revision.covered_generation,
        "covered_fingerprint": covered_fingerprint(user),
        "uncovered_digest": uncovered_digest(user),
    }


@dataclass(frozen=True)
class CoveredWriterBaseline:
    gap: bool
    trusted_fingerprint: str
    trusted_uncovered: str


@dataclass(frozen=True)
class SavedLookupUncovered:
    """Request-local uncovered digest. Never reuse across owners or requests."""

    user_id: int
    digest: str


def shared_uncovered_still_matches(user, shared: SavedLookupUncovered | None) -> bool:
    """Recheck the request-local digest without poisoning a surrounding transaction."""
    if shared is None or shared.user_id != user.id:
        return False
    try:
        with transaction.atomic():
            return uncovered_digest(user) == shared.digest
    except Exception:
        return False


def _lock_refresh_rows(user):
    pair_set = DashboardValuationPairSet.objects.filter(user=user).first()
    if pair_set is None:
        return None, None, None
    locked_set = (
        DashboardValuationPairSet.objects.select_for_update()
        .filter(pk=pair_set.pk)
        .first()
    )
    if locked_set is None:
        return None, None, None
    revision = (
        DashboardSourceRevision.objects.select_for_update().filter(user=user).first()
    )
    if revision is None:
        revision = DashboardSourceRevision.objects.create(user=user)
        revision = DashboardSourceRevision.objects.select_for_update().get(pk=revision.pk)
    work = (
        DashboardRefreshWork.objects.select_for_update()
        .filter(pair_set=locked_set)
        .first()
    )
    return locked_set, revision, work


def begin_covered_transaction_commit(user) -> CoveredWriterBaseline | None:
    """Lock pair set → revision → work and capture the pre-write fingerprint."""
    if not saved_pair_runtime_allowed():
        return None
    locked_set, revision, _work = _lock_refresh_rows(user)
    if locked_set is None or revision is None:
        return None
    current_fingerprint = covered_fingerprint(user)
    current_uncovered = uncovered_digest(user)
    gap = (
        not revision.covered_fingerprint
        or current_fingerprint != revision.covered_fingerprint
        or (
            bool(revision.uncovered_digest)
            and current_uncovered != revision.uncovered_digest
        )
    )
    return CoveredWriterBaseline(
        gap=gap,
        trusted_fingerprint=revision.covered_fingerprint,
        trusted_uncovered=revision.uncovered_digest,
    )


def note_covered_transaction_commit(user, txn, baseline: CoveredWriterBaseline | None = None) -> None:
    """Advance covered generation and coalesce work in the source transaction."""
    if not saved_pair_runtime_allowed():
        return
    if baseline is None:
        baseline = begin_covered_transaction_commit(user)
        if baseline is None:
            return
    dirty_date = txn.date
    with transaction.atomic():
        locked_set, revision, work = _lock_refresh_rows(user)
        if locked_set is None or revision is None:
            return
        without_new = covered_fingerprint(user, exclude_transaction_id=txn.id)
        if (
            baseline.gap
            or without_new != baseline.trusted_fingerprint
            or covered_fingerprint(user) == baseline.trusted_fingerprint
        ):
            return
        revision.covered_generation += 1
        revision.covered_fingerprint = covered_fingerprint(user)
        revision.save(
            update_fields=["covered_generation", "covered_fingerprint", "updated_at"]
        )
        if work is None:
            DashboardRefreshWork.objects.create(
                pair_set=locked_set,
                generation=revision.covered_generation,
                earliest_dirty_date=dirty_date,
                status=DashboardRefreshWork.STATUS_PENDING,
            )
            return
        work.generation = revision.covered_generation
        work.retry_count = 0
        work.last_error = ""
        if work.earliest_dirty_date is None or dirty_date < work.earliest_dirty_date:
            work.earliest_dirty_date = dirty_date
        if work.status != DashboardRefreshWork.STATUS_CLAIMED:
            work.status = DashboardRefreshWork.STATUS_PENDING
            work.lease_token = ""
            work.lease_expires_at = None
        work.save(
            update_fields=[
                "generation",
                "earliest_dirty_date",
                "status",
                "lease_token",
                "lease_expires_at",
                "retry_count",
                "last_error",
                "updated_at",
            ]
        )


def _refresh_work_failed(work) -> bool:
    return work is not None and work.status == DashboardRefreshWork.STATUS_FAILED


def _default_refresh_work_failed(pair_set_id: int) -> bool:
    """Read only refresh-work status for a matched default publication."""
    status = (
        DashboardRefreshWork.objects.filter(pair_set_id=pair_set_id)
        .values_list("status", flat=True)
        .first()
    )
    return status == DashboardRefreshWork.STATUS_FAILED


def pair_refresh_lookup(
    user, publication, *, defer_unused_work_read: bool = False
) -> tuple[dict | None, SavedLookupUncovered | None]:
    """Freshness extras plus the uncovered digest already proven for this lookup."""
    if publication is None or not publication.covered_fingerprint:
        return None, None
    current_uncovered = uncovered_digest(user)
    shared = SavedLookupUncovered(user_id=user.id, digest=current_uncovered)
    if current_uncovered != publication.uncovered_digest:
        return None, shared
    current_covered = covered_fingerprint(user)
    revision = DashboardSourceRevision.objects.filter(user=user).first()
    generation = revision.covered_generation if revision is not None else 0
    trusted = revision.covered_fingerprint if revision is not None else ""
    work = None
    if not defer_unused_work_read:
        pair_set = publication.pair_set
        try:
            work = pair_set.refresh_work
        except DashboardRefreshWork.DoesNotExist:
            work = None
    if (
        current_covered == publication.covered_fingerprint
        and generation == publication.covered_generation
        and (not trusted or current_covered == trusted)
    ):
        return {
            "freshness": FRESHNESS_CURRENT,
            "refresh_status": "current",
            "next_check_ms": CHECK_AFTER_SAVED_MS,
            "covered_generation": generation,
        }, shared
    if current_covered != trusted:
        return None, shared
    if generation > publication.covered_generation:
        failed = (
            _default_refresh_work_failed(publication.pair_set_id)
            if defer_unused_work_read
            else _refresh_work_failed(work)
        )
        if failed:
            return {
                "freshness": FRESHNESS_FAILED,
                "refresh_status": "failed",
                "next_check_ms": CHECK_AFTER_SAVED_MS,
                "covered_generation": generation,
            }, shared
        return {
            "freshness": FRESHNESS_UPDATING,
            "refresh_status": "updating",
            "next_check_ms": CHECK_AFTER_UPDATING_MS,
            "covered_generation": generation,
        }, shared
    return None, shared


def pair_refresh_state(user, publication) -> dict | None:
    """Return freshness extras, or None when the saved pair must fall back."""
    state, _shared = pair_refresh_lookup(user, publication)
    return state


def _same_refresh_selection(bound: PairIdentity, current: PairIdentity) -> bool:
    return (
        bound.user_id == current.user_id
        and bound.scope_kind == current.scope_kind
        and bound.portfolio_id == current.portfolio_id
        and bound.membership_key == current.membership_key
        and bound.display_currency == current.display_currency
        and bound.metric == current.metric
        and bound.range_code == current.range_code
        and bound.benchmark == current.benchmark
        and bound.valuation_date == current.valuation_date
        and bound.payload_format == current.payload_format
    )


def bound_pair_identity(user, pair_set, publication) -> PairIdentity:
    return PairIdentity(
        user_id=user.id,
        scope_kind=pair_set.scope_kind,
        portfolio_id=pair_set.portfolio_id,
        membership_key=pair_set.membership_key,
        display_currency=pair_set.display_currency,
        metric=pair_set.metric,
        range_code=pair_set.range_code,
        benchmark=pair_set.benchmark,
        valuation_date=publication.valuation_date,
        range_start=publication.range_start,
        range_end=publication.range_end,
        payload_format=publication.payload_format,
    )


def _reload_active_owner(user_id: int):
    return get_user_model().objects.filter(pk=user_id, is_active=True).first()


def _claimable_work():
    now = timezone.now()
    qs = DashboardRefreshWork.objects.select_for_update(
        skip_locked=connection.vendor == "postgresql"
    ).filter(
        Q(status=DashboardRefreshWork.STATUS_PENDING)
        | Q(
            status=DashboardRefreshWork.STATUS_CLAIMED,
            lease_expires_at__isnull=False,
            lease_expires_at__lte=now,
        )
    )
    return qs.order_by("id")[:CLAIM_BOUND].first()


def claim_refresh_work() -> DashboardRefreshWork | None:
    require_saved_pair_runtime_before_write()
    with transaction.atomic():
        work = _claimable_work()
        if work is None:
            return None
        work.status = DashboardRefreshWork.STATUS_CLAIMED
        work.lease_token = str(uuid.uuid4())
        work.lease_expires_at = timezone.now() + timedelta(seconds=LEASE_SECONDS)
        work.save(
            update_fields=["status", "lease_token", "lease_expires_at", "updated_at"]
        )
        return work


def _mark_retry_or_fail(work_id: int, token: str, error: str, captured_generation: int) -> None:
    with transaction.atomic():
        work = (
            DashboardRefreshWork.objects.select_for_update()
            .filter(pk=work_id, lease_token=token)
            .first()
        )
        if work is None:
            return
        if work.generation != captured_generation:
            work.status = DashboardRefreshWork.STATUS_PENDING
            work.lease_token = ""
            work.lease_expires_at = None
            work.save(
                update_fields=["status", "lease_token", "lease_expires_at", "updated_at"]
            )
            return
        work.retry_count += 1
        work.last_error = error[:2000]
        work.lease_token = ""
        work.lease_expires_at = None
        if work.retry_count >= MAX_RETRIES:
            work.status = DashboardRefreshWork.STATUS_FAILED
        else:
            work.status = DashboardRefreshWork.STATUS_PENDING
        work.save(
            update_fields=[
                "retry_count",
                "last_error",
                "lease_token",
                "lease_expires_at",
                "status",
                "updated_at",
            ]
        )


def _abandon_claimed_work(work_id: int, token: str, captured_generation: int, reason: str) -> dict:
    with transaction.atomic():
        work = (
            DashboardRefreshWork.objects.select_for_update()
            .filter(pk=work_id, lease_token=token)
            .first()
        )
        if work is None:
            return {"published": False, "reason": "lease_lost"}
        if work.generation != captured_generation:
            work.status = DashboardRefreshWork.STATUS_PENDING
            work.lease_token = ""
            work.lease_expires_at = None
            work.save(
                update_fields=["status", "lease_token", "lease_expires_at", "updated_at"]
            )
            return {"published": False, "reason": "superseded"}
        work.status = DashboardRefreshWork.STATUS_IDLE
        work.lease_token = ""
        work.lease_expires_at = None
        work.earliest_dirty_date = None
        work.last_error = reason[:2000]
        work.save(
            update_fields=[
                "status",
                "lease_token",
                "lease_expires_at",
                "earliest_dirty_date",
                "last_error",
                "updated_at",
            ]
        )
        return {"published": False, "reason": reason}


def process_claimed_work(work: DashboardRefreshWork) -> dict:
    require_saved_pair_runtime_before_write()
    token = work.lease_token
    pair_set = work.pair_set
    captured_generation = work.generation
    try:
        pair_set.refresh_from_db()
        if not pair_set.serving_enabled:
            return _abandon_claimed_work(
                work.pk, token, captured_generation, "serving_disabled"
            )
        user = _reload_active_owner(pair_set.user_id)
        if user is None:
            return _abandon_claimed_work(
                work.pk, token, captured_generation, "owner_ineligible"
            )
        publication = DashboardValuationPairPublication.objects.filter(
            pair_set=pair_set, version=pair_set.current_version
        ).first()
        if publication is None:
            return _abandon_claimed_work(
                work.pk, token, captured_generation, "publication_missing"
            )
        bound = bound_pair_identity(user, pair_set, publication)
        current = resolve_saved_pair_identity(user)
        if current is None or not _same_refresh_selection(bound, current):
            return _abandon_claimed_work(
                work.pk, token, captured_generation, "obsolete_identity"
            )
        identity = current
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            scope = _scope_for_identity(user, identity)
            if scope is None:
                raise SavedDashboardPairError("saved default scope is no longer eligible")
            inputs = capture_publication_inputs(user)
            if inputs["uncovered_digest"] != publication.uncovered_digest:
                raise SavedDashboardPairError("uncovered inputs changed during build")
            summary_payload = json_ready(
                build_summary_payload(
                    user=user,
                    scope=scope,
                    display_currency=identity.display_currency,
                    include_timeseries=False,
                )
            )
            performance_payload = json_ready(
                build_value_performance_payload(
                    user=user,
                    scope=scope,
                    display_currency=identity.display_currency,
                    range_code=PAIR_RANGE,
                )
            )
            from portfolios.saved_dashboard_groups import build_optional_groups

            groups = build_optional_groups(
                user=user,
                scope=scope,
                display_currency=identity.display_currency,
            )
        published = _publish_refresh(
            user=user,
            identity=identity,
            inputs=inputs,
            summary_payload=summary_payload,
            performance_payload=performance_payload,
            groups=groups,
            work_id=work.pk,
            token=token,
            captured_generation=captured_generation,
        )
        if published.get("published"):
            from portfolios.saved_dashboard_linked_ranges import try_publish_linked_ranges

            try_publish_linked_ranges(user, expected_version=published.get("version"))
        return published
    except Exception as exc:
        _mark_retry_or_fail(work.pk, token, str(exc), captured_generation)
        raise


def _publish_refresh(
    *,
    user,
    identity,
    inputs,
    summary_payload,
    performance_payload,
    groups,
    work_id,
    token,
    captured_generation,
) -> dict:
    with transaction.atomic():
        locked_set = (
            DashboardValuationPairSet.objects.select_for_update()
            .filter(user=user)
            .first()
        )
        if locked_set is None:
            raise SavedDashboardPairError("pair set missing")
        revision = (
            DashboardSourceRevision.objects.select_for_update()
            .filter(user=user)
            .first()
        )
        work = (
            DashboardRefreshWork.objects.select_for_update()
            .filter(pk=work_id)
            .first()
        )
        if not locked_set.serving_enabled:
            if work is not None and work.lease_token == token:
                work.status = DashboardRefreshWork.STATUS_IDLE
                work.lease_token = ""
                work.lease_expires_at = None
                work.earliest_dirty_date = None
                work.last_error = "serving_disabled"
                work.save(
                    update_fields=[
                        "status",
                        "lease_token",
                        "lease_expires_at",
                        "earliest_dirty_date",
                        "last_error",
                        "updated_at",
                    ]
                )
            return {"published": False, "reason": "serving_disabled"}
        now = timezone.now()
        if work is None or work.lease_token != token:
            return {"published": False, "reason": "lease_lost"}
        if work.lease_expires_at is None or work.lease_expires_at <= now:
            return {"published": False, "reason": "lease_expired"}
        active = _reload_active_owner(user.id)
        if active is None:
            raise SavedDashboardPairError("owner is no longer eligible")
        refreshed = resolve_saved_pair_identity(active)
        if refreshed != identity:
            raise SavedDashboardPairError("identity changed before publication")
        current_scope = _scope_for_identity(active, identity)
        if (
            current_scope is None
            or membership_key(current_scope.portfolio_ids) != identity.membership_key
        ):
            raise SavedDashboardPairError("membership or access changed during build")
        latest_inputs = capture_publication_inputs(active)
        if latest_inputs["uncovered_digest"] != inputs["uncovered_digest"]:
            raise SavedDashboardPairError("uncovered inputs changed during build")
        if (
            latest_inputs["covered_fingerprint"] != inputs["covered_fingerprint"]
            or revision is None
            or revision.covered_fingerprint != inputs["covered_fingerprint"]
        ):
            raise SavedDashboardPairError("covered inputs changed during build")
        if (
            revision.covered_generation != captured_generation
            or work.generation != captured_generation
            or latest_inputs["covered_generation"] != captured_generation
        ):
            work.status = DashboardRefreshWork.STATUS_PENDING
            work.lease_token = ""
            work.lease_expires_at = None
            work.save(
                update_fields=["status", "lease_token", "lease_expires_at", "updated_at"]
            )
            return {"published": False, "reason": "superseded"}
        from portfolios.saved_dashboard_groups import discard_obsolete_groups

        groups = discard_obsolete_groups(active, groups)
        next_version = locked_set.current_version + 1
        DashboardValuationPairPublication.objects.create(
            pair_set=locked_set,
            version=next_version,
            valuation_date=identity.valuation_date,
            range_start=identity.range_start,
            range_end=identity.range_end,
            payload_format=PAYLOAD_FORMAT,
            summary_payload=summary_payload,
            performance_payload=performance_payload,
            metric_sheet_payload=groups["metric_sheet_payload"],
            allocation_history_payload=groups["allocation_history_payload"],
            metric_sheet_coverage=groups["metric_sheet_coverage"],
            allocation_history_coverage=groups["allocation_history_coverage"],
            net_contributions_payload=groups["net_contributions_payload"],
            reconciliation_payload=groups["reconciliation_payload"],
            transaction_review_payload=groups["transaction_review_payload"],
            net_contributions_coverage=groups["net_contributions_coverage"],
            reconciliation_coverage=groups["reconciliation_coverage"],
            transaction_review_coverage=groups["transaction_review_coverage"],
            covered_generation=captured_generation,
            covered_fingerprint=latest_inputs["covered_fingerprint"],
            uncovered_digest=latest_inputs["uncovered_digest"],
            **publication_identity_fields(active, identity),
        )
        locked_set.scope_kind = identity.scope_kind
        locked_set.portfolio_id = identity.portfolio_id
        locked_set.membership_key = identity.membership_key
        locked_set.display_currency = identity.display_currency
        locked_set.metric = identity.metric
        locked_set.range_code = identity.range_code
        locked_set.benchmark = identity.benchmark
        locked_set.payload_format = identity.payload_format
        locked_set.current_version = next_version
        locked_set.save(
            update_fields=[
                "scope_kind",
                "portfolio_id",
                "membership_key",
                "display_currency",
                "metric",
                "range_code",
                "benchmark",
                "payload_format",
                "current_version",
                "updated_at",
            ]
        )
        locked_set.publications.filter(
            version__lte=next_version - RETAINED_VERSIONS
        ).delete()
        revision.published_generation = captured_generation
        revision.covered_fingerprint = latest_inputs["covered_fingerprint"]
        revision.uncovered_digest = latest_inputs["uncovered_digest"]
        revision.save(
            update_fields=[
                "published_generation",
                "covered_fingerprint",
                "uncovered_digest",
                "updated_at",
            ]
        )
        work.status = DashboardRefreshWork.STATUS_IDLE
        work.lease_token = ""
        work.lease_expires_at = None
        work.retry_count = 0
        work.last_error = ""
        work.earliest_dirty_date = None
        work.save(
            update_fields=[
                "status",
                "lease_token",
                "lease_expires_at",
                "retry_count",
                "last_error",
                "earliest_dirty_date",
                "updated_at",
            ]
        )
        return {
            "published": True,
            "version": next_version,
            "valuation_date": identity.valuation_date.isoformat(),
        }


def process_one_refresh() -> dict | None:
    work = claim_refresh_work()
    if work is None:
        return None
    return process_claimed_work(work)


def retry_failed_refresh(user) -> bool:
    require_saved_pair_runtime_before_write()
    identity = resolve_saved_pair_identity(user)
    if identity is None:
        return False
    with transaction.atomic():
        pair_set = (
            DashboardValuationPairSet.objects.select_for_update()
            .filter(user=user)
            .first()
        )
        if pair_set is None:
            return False
        DashboardSourceRevision.objects.select_for_update().filter(user=user).first()
        work = (
            DashboardRefreshWork.objects.select_for_update()
            .filter(pair_set=pair_set)
            .first()
        )
        if work is None or work.status != DashboardRefreshWork.STATUS_FAILED:
            return False
        work.status = DashboardRefreshWork.STATUS_PENDING
        work.retry_count = 0
        work.lease_token = ""
        work.lease_expires_at = None
        work.save(
            update_fields=[
                "status",
                "retry_count",
                "lease_token",
                "lease_expires_at",
                "updated_at",
            ]
        )
        return True
