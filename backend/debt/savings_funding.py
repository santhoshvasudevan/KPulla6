"""Audited provenance of existing savings cash; never posts or rewrites cash."""
from hashlib import sha256
import json
from django.core import signing
from django.db import transaction
from debt.models import (BankAccount, CashMovement, CashMovementType, SavingsFundingDecision, SavingsStatementBrokerLink)

TYPES = {CashMovementType.SAVINGS_DEPOSIT, CashMovementType.SAVINGS_WITHDRAWAL}
SALT = 'savings-funding-review-v1'

class FundingReviewError(Exception):
    def __init__(self, detail, code='invalid', status=409):
        self.detail, self.code, self.status = detail, code, status
        super().__init__(detail)

def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()

def _model_values(instance):
    return {f.attname: getattr(instance, f.attname) for f in instance._meta.concrete_fields}


def load_funding_evidence(movements):
    """One read-local snapshot; query cost is independent of row/history count."""
    from cash.models import BrokerSavingsTransfer
    from debt.models import SavingsStatementObservation
    rows = {m.id: m for m in movements}
    for m in list(rows.values()):
        if m.is_reversal and m.reverses_id:
            rows.setdefault(m.reverses_id, m.reverses)
    ids = list(rows)
    if not ids:
        return movements
    observations = {pk: [] for pk in ids}
    decisions = {pk: [] for pk in ids}
    reversals = {pk: [] for pk in ids}
    for o in SavingsStatementObservation.objects.filter(movement_id__in=ids).order_by('id'):
        observations[o.movement_id].append(_model_values(o))
    for d in SavingsFundingDecision.objects.filter(movement_id__in=ids).order_by('-id'):
        decisions[d.movement_id].append(d)
    for r in CashMovement.objects.filter(reverses_id__in=ids).order_by('id').values('id', 'reverses_id', 'updated_at'):
        reversals[r.pop('reverses_id')].append(r)
    internal = set(BrokerSavingsTransfer.objects.filter(bank_movement_id__in=ids).values_list('bank_movement_id', flat=True))
    internal.update(SavingsStatementBrokerLink.objects.filter(observation__movement_id__in=ids).values_list('observation__movement_id', flat=True))
    for pk, m in rows.items():
        m._funding_evidence = dict(observations=observations[pk], decisions=decisions[pk],
            reversals=reversals[pk], internal=pk in internal,
            source_revision=_digest([_model_values(m), observations[pk]]))
    for m in movements:
        if m.is_reversal and m.reverses_id:
            m.reverses._funding_evidence = rows[m.reverses_id]._funding_evidence
    return movements


def _evidence(m):
    if not hasattr(m, '_funding_evidence'):
        load_funding_evidence([m])
    return m._funding_evidence


def source_revision(m):
    """Bind original posting/source. A later reversal offsets its dated flow."""
    return _evidence(m)['source_revision']


def is_internal(m):
    return _evidence(m)['internal']


def latest_decision(m):
    decisions = _evidence(m)['decisions']
    return decisions[0] if decisions else None


def effective_external(m):
    if m.is_reversal:
        return bool(m.reverses_id and effective_external(m.reverses))
    if m.movement_type not in TYPES:
        return False
    d = latest_decision(m)
    return bool(d and d.classification == 'external' and d.source_revision == source_revision(m) and not is_internal(m))

def assert_not_external(m):
    if effective_external(m):
        raise FundingReviewError('Revoke the external funding classification before linking an internal transfer.', 'external_funding_conflict')

def _owned(user, movement_id):
    m = CashMovement.objects.select_related('bank_account').filter(pk=movement_id, user=user, bank_account__user=user).first()
    if m is None:
        raise FundingReviewError('Savings movement not found.', 'not_found', 404)
    if m.movement_type not in TYPES or m.is_reversal or not m.savings_statement_observations.filter(user=user, posted=True).exists():
        raise FundingReviewError('Only existing imported savings deposits and withdrawals can be reviewed.')
    return m

def review_revision(m):
    a = m.bank_account
    return _digest([source_revision(m), [d.id for d in reversed(_evidence(m)['decisions'])], _evidence(m)['reversals'],
                    is_internal(m), a.portfolio_id, a.currency, a.is_active, a.include_in_portfolio_value, a.updated_at])

def _available(m):
    return not _evidence(m)['reversals'] and m.bank_account.is_active and not is_internal(m)

def review_item(m):
    internal, reversed_ = is_internal(m), bool(_evidence(m)['reversals'])
    external = effective_external(m)
    state = 'internal' if internal else 'reversed' if reversed_ and external else 'external' if external else 'unresolved'
    return {'movement_id': m.id, 'bank_account_id': m.bank_account_id, 'account_name': m.bank_account.name,
            'date': str(m.movement_date), 'amount': format(m.amount, '.4f'), 'direction': m.direction,
            'currency': m.currency, 'classification': state, 'revision': review_revision(m),
            'permitted_actions': ['external', 'unresolved'] if _available(m) else [],
            'source_observations': [{key: o[key] for key in ('id', 'source_row', 'source_line', 'statement_type')} for o in _evidence(m)['observations']],
            'history': [{'id': d.id, 'classification': d.classification, 'reason': d.reason,
                         'evidence_reference': d.evidence_reference, 'actor_id': d.user_id,
                         'created_at': d.created_at.isoformat(), 'source_current': d.source_revision == source_revision(m)}
                        for d in _evidence(m)['decisions']]}

def list_review(user, scope):
    rows = CashMovement.objects.filter(user=user, bank_account__user=user, movement_type__in=TYPES,
                                      is_reversal=False, savings_statement_observations__posted=True)
    from debt.cash_ledger_flows import _eligible_accounts
    account_ids = [a.id for a in _eligible_accounts(user, scope)]
    rows = rows.filter(bank_account_id__in=account_ids)
    movements = list(rows.select_related('bank_account').distinct().order_by('movement_date', 'id'))
    load_funding_evidence(movements)
    items = [review_item(m) for m in movements]
    return {'items': items, 'unresolved_count': sum(i['classification'] == 'unresolved' for i in items)}

def preview(user, *, movement_id, classification, reason, evidence_reference, revision):
    m = _owned(user, movement_id)
    if revision != review_revision(m):
        raise FundingReviewError('The movement changed. Refresh and preview again.', 'stale_revision')
    if not _available(m):
        raise FundingReviewError('Reversed or internally linked cash cannot be classified as external.', 'transfer_or_reversal_conflict')
    from debt.bank_ledger_services import compute_bank_account_balance
    from finance.bank_cash import signed_movement_amount
    native = signed_movement_amount(m.amount, m.direction)
    before = native if effective_external(m) else native * 0
    after = native if classification == 'external' else native * 0
    payload = dict(user_id=user.id, movement_id=m.id, classification=classification, reason=reason,
                   evidence_reference=evidence_reference, revision=revision)
    balance = format(compute_bank_account_balance(m.bank_account), '.4f')
    return {'confirmation': {'token': signing.dumps(payload, salt=SALT)}, 'cash_change': '0.0000', 'currency': m.currency,
            'balance_before': balance, 'balance_after': balance, 'external_flow_before': format(before, '.4f'),
            'external_flow_after': format(after, '.4f'), 'contribution_change': format(after-before, '.4f'),
            'flow_date': str(m.movement_date),
            'return_impact': 'Dated XIRR and TWROR external flows use this native amount and cached historical FX.',
            'coverage_impact': 'Contribution coverage requires a separate current revision review.'}

def confirm(user, *, token, client_request_id):
    try:
        payload = signing.loads(token, salt=SALT)
    except signing.BadSignature as exc:
        raise FundingReviewError('Invalid confirmation token.', 'invalid_token', 400) from exc
    if payload.get('user_id') != user.id:
        raise FundingReviewError('Savings movement not found.', 'not_found', 404)
    m = _owned(user, payload['movement_id'])
    with transaction.atomic():
        from portfolios.review_locks import acquire_contribution_review_locks
        a = BankAccount.objects.select_for_update().get(pk=m.bank_account_id, user=user)
        from debt.bank_account_portfolio import bank_account_associated_portfolio_ids
        portfolio_ids = bank_account_associated_portfolio_ids(a.id) | {a.portfolio_id, m.portfolio_id}
        acquire_contribution_review_locks(user=user, portfolio_ids=[p for p in portfolio_ids if p], include_bank_accounts=False)
        existing = SavingsFundingDecision.objects.filter(user=user, client_request_id=client_request_id).first()
        if existing:
            if existing.request_digest != _digest(payload):
                raise FundingReviewError('This request key was used for another review.', 'request_conflict')
            return {'decision_id': existing.id, 'movement_id': existing.movement_id, 'replayed': True, 'cash_change': '0.0000'}
        m = _owned(user, m.id)
        if review_revision(m) != payload['revision']:
            raise FundingReviewError('The movement changed. Refresh and preview again.', 'stale_revision')
        if not _available(m):
            raise FundingReviewError('Reversed or internally linked cash cannot be classified as external.', 'transfer_or_reversal_conflict')
        d = SavingsFundingDecision.objects.create(user=user, movement=m, classification=payload['classification'],
            reason=payload['reason'], evidence_reference=payload['evidence_reference'], source_revision=source_revision(m),
            client_request_id=client_request_id, request_digest=_digest(payload))
        return {'decision_id': d.id, 'movement_id': m.id, 'replayed': False, 'cash_change': '0.0000'}
