import { useEffect, useMemo, useState } from 'react';
import {
  confirmReconciliationCoverage,
  createReconciliationCheckpoint,
  createReconciliationEvidence,
  supersedeReconciliationCheckpoint,
} from '../../api';
import { Button, WarningBanner } from '../ui';
import './DashboardReconciliationPanel.css';
import SavingsFundingReview from './SavingsFundingReview';

const CONFIRM_STATUSES = [
  { value: 'complete_from_inception', label: 'Complete from inception' },
  { value: 'reconciled_since_date', label: 'Reconciled since date' },
  { value: 'needs_review', label: 'Needs review' },
];

const EVIDENCE_CLASSES = [
  { value: 'OPENING_CAPITAL', label: 'Opening capital' },
  { value: 'TRANSFER_PAIR', label: 'Transfer pair' },
  { value: 'EXCLUDED_FUNDING', label: 'Excluded funding' },
  { value: 'PROVENANCE_NOTE', label: 'Provenance note' },
];

function emptyCheckpointForm(currency = 'EUR') {
  const today = new Date().toISOString().slice(0, 10);
  return {
    checkpoint_date: today,
    opening_date: today,
    account_kind: 'BROKER',
    bank_account_id: '',
    broker_portfolio_id: '',
    currency,
    opening_cash_native: '0',
    closing_cash_native: '0',
    evidence_reference: '',
    note: '',
    correction_reason: '',
  };
}

function describeCheckpoint(row) {
  const bank = row.account_kind === 'BANK' && row.bank_account_id
    ? ` · bank #${row.bank_account_id}`
    : '';
  const binding = row.aggregate_scope_checkpoint
    ? ' · scope total, not proof for an individual broker portfolio'
    : row.account_kind === 'BROKER' && row.portfolio_id
      ? ` · broker portfolio #${row.portfolio_id}`
      : '';
  return (
    `${row.account_kind}${bank}${binding} · ${row.currency} · ` +
    `${row.opening_date}→${row.checkpoint_date} · ` +
    `open ${row.opening_cash_native} · movements ${row.covered_period_movements_native} · ` +
    `expected ${row.expected_closing_native} · stated ${row.closing_cash_native} · ` +
    `unexplained ${row.unexplained_difference}`
  );
}

export default function DashboardReconciliationPanel({
  report,
  apiQuery,
  portfolios = [],
  onChanged,
}) {
  const [checkpointForm, setCheckpointForm] = useState(() =>
    emptyCheckpointForm(report?.net_contributions?.currency || 'EUR')
  );
  const [correctingId, setCorrectingId] = useState(null);
  const [evidenceForm, setEvidenceForm] = useState({
    classification: 'PROVENANCE_NOTE',
    source_identity: '',
    counterpart_identity: '',
    evidence_reference: '',
    note: '',
  });
  const [confirmStatus, setConfirmStatus] = useState('reconciled_since_date');
  const [evidenceSummary, setEvidenceSummary] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [requestScopeKey, setRequestScopeKey] = useState('');

  const scopeKey = useMemo(
    () => JSON.stringify(apiQuery || {}),
    [apiQuery]
  );

  useEffect(() => {
    // Drop in-flight UI state when portfolio scope changes.
    setCorrectingId(null);
    setError('');
    setSuccess('');
    setCheckpointForm(emptyCheckpointForm(report?.net_contributions?.currency || 'EUR'));
  }, [scopeKey, report?.net_contributions?.currency]);

  const statusLabel = useMemo(() => {
    if (!report?.status) return 'Unknown';
    return report.status.replaceAll('_', ' ');
  }, [report]);

  const activeCheckpoints = report?.checkpoints || [];
  const checkpointHistory = report?.checkpoint_history || [];

  if (!report) return null;

  async function runAction(action, { successMessage = 'Saved.' } = {}) {
    const startedScope = scopeKey;
    setRequestScopeKey(startedScope);
    setBusy(true);
    setError('');
    setSuccess('');
    try {
      await action();
      if (startedScope !== scopeKey) return;
      setSuccess(successMessage);
      if (onChanged) await onChanged();
    } catch (err) {
      if (startedScope !== scopeKey) return;
      setError(err.message || 'Request failed');
    } finally {
      if (startedScope === scopeKey) setBusy(false);
    }
  }

  function beginCorrection(row) {
    setCorrectingId(row.id);
    setError('');
    setSuccess('');
    setCheckpointForm({
      checkpoint_date: row.checkpoint_date,
      opening_date: row.opening_date,
      account_kind: row.account_kind || 'BROKER',
      bank_account_id: row.bank_account_id ? String(row.bank_account_id) : '',
      broker_portfolio_id: row.portfolio_id ? String(row.portfolio_id) : '',
      currency: row.currency || 'EUR',
      opening_cash_native: String(row.opening_cash_native ?? '0'),
      closing_cash_native: String(row.closing_cash_native ?? '0'),
      evidence_reference: row.evidence_reference || '',
      note: row.note || '',
      correction_reason: '',
    });
  }

  function cancelCorrection() {
    setCorrectingId(null);
    setCheckpointForm(emptyCheckpointForm(report?.net_contributions?.currency || 'EUR'));
  }

  const allScopeBroker = apiQuery?.portfolio_scope === 'all'
    && apiQuery?.portfolio_id == null
    && checkpointForm.account_kind === 'BROKER';
  const brokerChoices = (portfolios || []).filter((portfolio) => portfolio && portfolio.is_active !== false);

  function checkpointPayload() {
    return {
      checkpoint_date: checkpointForm.checkpoint_date,
      opening_date: checkpointForm.opening_date,
      account_kind: checkpointForm.account_kind,
      bank_account_id:
        checkpointForm.account_kind === 'BANK' && checkpointForm.bank_account_id
          ? Number(checkpointForm.bank_account_id)
          : null,
      ...(allScopeBroker && checkpointForm.broker_portfolio_id
        ? { portfolio_id: Number(checkpointForm.broker_portfolio_id) }
        : {}),
      currency: checkpointForm.currency,
      opening_cash_native: checkpointForm.opening_cash_native,
      closing_cash_native: checkpointForm.closing_cash_native,
      evidence_reference: checkpointForm.evidence_reference,
      note: checkpointForm.note,
    };
  }

  return (
    <section
      className="dashboard-reconciliation-panel"
      id="contribution-coverage-review"
      aria-labelledby="contribution-coverage-review-title"
      data-scope-key={scopeKey}
      data-request-scope-key={requestScopeKey}
    >
      <div className="dashboard-reconciliation-panel__header">
        <h2 id="contribution-coverage-review-title">Contribution coverage review</h2>
        <p>
          Status: <strong>{statusLabel}</strong>
          {report.coverage_since ? ` · since ${report.coverage_since}` : ''}
        </p>
        <p className="dashboard-reconciliation-panel__revision">
          Review revision: <code>{report.revision}</code>
        </p>
      </div>

      {report.warnings?.length ? (
        <div className="dashboard-reconciliation-panel__warnings">
          {report.warnings.map((warning) => (
            <WarningBanner key={warning} severity="warning" message={warning} />
          ))}
        </div>
      ) : null}

      {report.blockers?.length ? (
        <WarningBanner
          severity="warning"
          message={`Blockers: ${report.blockers.map((b) => b.replaceAll('_', ' ')).join(', ')}`}
        />
      ) : null}

      <SavingsFundingReview key={scopeKey} report={report.savings_funding_review} onChanged={onChanged} />

      {report.account_findings?.length ? (
        <div className="dashboard-reconciliation-panel__accounts">
          <h3>Account evidence</h3>
          <ul className="dashboard-reconciliation-panel__checkpoint-list">
            {report.account_findings.map((row) => (
              <li key={row.label}>
                <p>
                  {row.label}
                  {' · opening '}
                  {row.opening_status}
                  {' · closing '}
                  {row.closing_status}
                </p>
                {row.unexplained_difference != null ? (
                  <p>
                    Unexplained difference: {row.unexplained_difference} {row.currency}
                  </p>
                ) : null}
                {(row.required_evidence || []).map((line) => (
                  <p key={line}>{line}</p>
                ))}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {report.unresolved_adjustments?.length ? (
        <div className="dashboard-reconciliation-panel__adjustments">
          <h3>Unresolved adjustments</h3>
          <ul>
            {report.unresolved_adjustments.map((row) => (
              <li key={`${row.ledger}-${row.id}`}>
                {row.ledger} · {row.date} · {row.amount} {row.currency}
                {row.note ? ` · ${row.note}` : ''}
                {' '}({row.identity})
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="dashboard-reconciliation-panel__checkpoint">
        <h3>Active checkpoints</h3>
        {activeCheckpoints.length ? (
          <ul className="dashboard-reconciliation-panel__checkpoint-list">
            {activeCheckpoints.map((row) => (
              <li key={row.id}>
                <p>{describeCheckpoint(row)}</p>
                {row.evidence_reference ? <p>Evidence: {row.evidence_reference}</p> : null}
                <Button
                  type="button"
                  variant="secondary"
                  disabled={busy}
                  onClick={() => beginCorrection(row)}
                >
                  Correct checkpoint
                </Button>
              </li>
            ))}
          </ul>
        ) : (
          <WarningBanner severity="info" message="No active checkpoint recorded for this scope yet." />
        )}
      </div>

      {checkpointHistory.length ? (
        <div className="dashboard-reconciliation-panel__history">
          <h3>Superseded checkpoint history</h3>
          <ul>
            {checkpointHistory.map((row) => (
              <li key={row.id}>
                <p>
                  Superseded {row.superseded_at ? `on ${row.superseded_at.slice(0, 10)}` : ''}
                  {row.superseded_by_id ? ` · replaced by active correction` : ''}
                </p>
                <p>{describeCheckpoint(row)}</p>
                {row.correction_reason ? <p>Reason: {row.correction_reason}</p> : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="dashboard-reconciliation-panel__evidence">
        <h3>Evidence records</h3>
        {report.evidence?.length ? (
          <ul>
            {report.evidence.map((row) => (
              <li key={row.id}>
                {row.classification.replaceAll('_', ' ')} · {row.source_identity}
                {row.counterpart_identity ? ` ↔ ${row.counterpart_identity}` : ''}
                {row.evidence_reference ? ` · ${row.evidence_reference}` : ''}
              </li>
            ))}
          </ul>
        ) : (
          <p>No evidence records yet.</p>
        )}
      </div>

      <form
        className="dashboard-reconciliation-panel__form"
        onSubmit={(e) => {
          e.preventDefault();
          const payload = checkpointPayload();
          if (correctingId != null) {
            runAction(
              () =>
                supersedeReconciliationCheckpoint(
                  correctingId,
                  {
                    ...payload,
                    correction_reason: checkpointForm.correction_reason,
                  },
                  apiQuery
                ).then(() => {
                  setCorrectingId(null);
                }),
              { successMessage: 'Checkpoint corrected. Review refreshed.' }
            );
            return;
          }
          runAction(() => createReconciliationCheckpoint(payload, apiQuery));
        }}
      >
        <h3>{correctingId != null ? 'Correct checkpoint' : 'Add checkpoint'}</h3>
        {correctingId != null ? (
          <p>
            Replaces the selected active checkpoint. The original values remain in
            superseded history.
          </p>
        ) : null}
        <label>
          Opening date
          <input
            type="date"
            value={checkpointForm.opening_date}
            onChange={(e) => setCheckpointForm((p) => ({ ...p, opening_date: e.target.value }))}
            required
            readOnly={correctingId != null}
          />
        </label>
        <label>
          Closing date
          <input
            type="date"
            value={checkpointForm.checkpoint_date}
            onChange={(e) => setCheckpointForm((p) => ({ ...p, checkpoint_date: e.target.value }))}
            required
            readOnly={correctingId != null}
          />
        </label>
        <label>
          Account kind
          <select
            value={checkpointForm.account_kind}
            onChange={(e) => setCheckpointForm((p) => ({ ...p, account_kind: e.target.value }))}
            disabled={correctingId != null}
          >
            <option value="BROKER">Broker cash</option>
            <option value="BANK">Bank cash</option>
          </select>
        </label>
        {allScopeBroker ? (
          <label>
            Broker portfolio
            <select
              aria-label="Broker portfolio"
              value={checkpointForm.broker_portfolio_id}
              onChange={(e) => setCheckpointForm((p) => ({ ...p, broker_portfolio_id: e.target.value }))}
              required
              disabled={correctingId != null}
            >
              <option value="">Select the broker portfolio</option>
              {brokerChoices.map((portfolio) => (
                <option key={portfolio.id} value={String(portfolio.id)}>{portfolio.name}</option>
              ))}
            </select>
          </label>
        ) : null}
        {checkpointForm.account_kind === 'BANK' ? (
          <label>
            Bank account id
            <input
              value={checkpointForm.bank_account_id}
              onChange={(e) => setCheckpointForm((p) => ({ ...p, bank_account_id: e.target.value }))}
              required
              readOnly={correctingId != null}
            />
          </label>
        ) : null}
        <label>
          Currency
          <input
            value={checkpointForm.currency}
            onChange={(e) => setCheckpointForm((p) => ({ ...p, currency: e.target.value.toUpperCase() }))}
            maxLength={3}
            required
            readOnly={correctingId != null}
          />
        </label>
        <label>
          Opening cash (native)
          <input
            value={checkpointForm.opening_cash_native}
            onChange={(e) => setCheckpointForm((p) => ({ ...p, opening_cash_native: e.target.value }))}
            required
          />
        </label>
        <label>
          Closing cash (native)
          <input
            value={checkpointForm.closing_cash_native}
            onChange={(e) => setCheckpointForm((p) => ({ ...p, closing_cash_native: e.target.value }))}
            required
          />
        </label>
        <label>
          Evidence reference
          <input
            value={checkpointForm.evidence_reference}
            onChange={(e) => setCheckpointForm((p) => ({ ...p, evidence_reference: e.target.value }))}
          />
        </label>
        {correctingId != null ? (
          <label>
            Correction reason
            <textarea
              value={checkpointForm.correction_reason}
              onChange={(e) => setCheckpointForm((p) => ({ ...p, correction_reason: e.target.value }))}
              rows={3}
              required
            />
          </label>
        ) : null}
        <div className="dashboard-reconciliation-panel__actions">
          <Button type="submit" disabled={busy}>
            {correctingId != null ? 'Save correction' : 'Save checkpoint'}
          </Button>
          {correctingId != null ? (
            <Button type="button" variant="secondary" disabled={busy} onClick={cancelCorrection}>
              Cancel correction
            </Button>
          ) : null}
        </div>
      </form>

      <form
        className="dashboard-reconciliation-panel__form"
        onSubmit={(e) => {
          e.preventDefault();
          runAction(() => createReconciliationEvidence(evidenceForm, apiQuery));
        }}
      >
        <h3>Add evidence classification</h3>
        <label>
          Classification
          <select
            value={evidenceForm.classification}
            onChange={(e) => setEvidenceForm((p) => ({ ...p, classification: e.target.value }))}
          >
            {EVIDENCE_CLASSES.map((opt) => (
              <option key={opt.value} value={opt.value}>{opt.label}</option>
            ))}
          </select>
        </label>
        <label>
          Source identity
          <input
            list="evidence-source-candidates"
            value={evidenceForm.source_identity}
            onChange={(e) => setEvidenceForm((p) => ({ ...p, source_identity: e.target.value }))}
            required
          />
        </label>
        {evidenceForm.classification === 'TRANSFER_PAIR' ? (
          <label>
            Counterpart identity
            <input
              list="evidence-source-candidates"
              value={evidenceForm.counterpart_identity}
              onChange={(e) => setEvidenceForm((p) => ({ ...p, counterpart_identity: e.target.value }))}
              required
            />
          </label>
        ) : null}
        <datalist id="evidence-source-candidates">
          {(report.evidence_candidates || []).map((candidate) => (
            <option key={candidate.identity} value={candidate.identity}>
              {candidate.label}
            </option>
          ))}
        </datalist>
        <label>
          Evidence reference
          <input
            value={evidenceForm.evidence_reference}
            onChange={(e) => setEvidenceForm((p) => ({ ...p, evidence_reference: e.target.value }))}
          />
        </label>
        <Button type="submit" disabled={busy}>Save evidence</Button>
      </form>

      <form
        className="dashboard-reconciliation-panel__form"
        onSubmit={(e) => {
          e.preventDefault();
          runAction(() =>
            confirmReconciliationCoverage(
              {
                status: confirmStatus,
                reviewed_revision: report.revision,
                evidence_summary: evidenceSummary,
              },
              apiQuery
            )
          );
        }}
      >
        <h3>Confirm coverage</h3>
        <p>
          Confirms the exact revision above. Stale confirmations are rejected after source or
          evidence changes.
        </p>
        <label>
          Status
          <select value={confirmStatus} onChange={(e) => setConfirmStatus(e.target.value)}>
            {CONFIRM_STATUSES.map((opt) => (
              <option key={opt.value} value={opt.value}>{opt.label}</option>
            ))}
          </select>
        </label>
        <label>
          Evidence summary
          <textarea
            value={evidenceSummary}
            onChange={(e) => setEvidenceSummary(e.target.value)}
            rows={3}
          />
        </label>
        <Button type="submit" disabled={busy || !report.revision}>Confirm coverage</Button>
      </form>

      {error ? <WarningBanner severity="error" message={error} /> : null}
      {success ? <WarningBanner severity="info" message={success} /> : null}
    </section>
  );
}
