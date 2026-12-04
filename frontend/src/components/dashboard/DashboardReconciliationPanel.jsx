import { useMemo, useState } from 'react';
import {
  confirmReconciliationCoverage,
  createReconciliationCheckpoint,
  createReconciliationEvidence,
} from '../../api';
import { Button, WarningBanner } from '../ui';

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

export default function DashboardReconciliationPanel({
  report,
  apiQuery,
  onChanged,
}) {
  const [checkpointForm, setCheckpointForm] = useState({
    checkpoint_date: new Date().toISOString().slice(0, 10),
    opening_date: new Date().toISOString().slice(0, 10),
    account_kind: 'BROKER',
    bank_account_id: '',
    currency: report?.net_contributions?.currency || 'EUR',
    opening_cash_native: '0',
    closing_cash_native: '0',
    evidence_reference: '',
    note: '',
  });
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

  const statusLabel = useMemo(() => {
    if (!report?.status) return 'Unknown';
    return report.status.replaceAll('_', ' ');
  }, [report]);

  if (!report) return null;

  async function runAction(action) {
    setBusy(true);
    setError('');
    setSuccess('');
    try {
      await action();
      setSuccess('Saved.');
      if (onChanged) await onChanged();
    } catch (err) {
      setError(err.message || 'Request failed');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      className="dashboard-reconciliation-panel"
      id="dashboard-reconciliation"
      aria-labelledby="dashboard-reconciliation-title"
    >
      <div className="dashboard-reconciliation-panel__header">
        <h2 id="dashboard-reconciliation-title">Contribution coverage review</h2>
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

      {report.checkpoint ? (
        <div className="dashboard-reconciliation-panel__checkpoint">
          <h3>Latest checkpoint</h3>
          <p>
            {report.checkpoint.account_kind} · {report.checkpoint.currency} ·
            opening {report.checkpoint.opening_date} balance {report.checkpoint.opening_cash_native} ·
            movements {report.checkpoint.covered_period_movements_native} ·
            expected close {report.checkpoint.expected_closing_native} ·
            stated close {report.checkpoint.closing_cash_native} ·
            unexplained {report.checkpoint.unexplained_difference}
          </p>
          {report.checkpoint.evidence_reference ? (
            <p>Evidence: {report.checkpoint.evidence_reference}</p>
          ) : null}
        </div>
      ) : (
        <WarningBanner severity="info" message="No checkpoint recorded for this scope yet." />
      )}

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
          runAction(() => createReconciliationCheckpoint({
            ...checkpointForm,
            bank_account_id: checkpointForm.account_kind === 'BANK' && checkpointForm.bank_account_id
              ? Number(checkpointForm.bank_account_id)
              : null,
          }, apiQuery));
        }}
      >
        <h3>Add checkpoint</h3>
        <label>
          Opening date
          <input
            type="date"
            value={checkpointForm.opening_date}
            onChange={(e) => setCheckpointForm((p) => ({ ...p, opening_date: e.target.value }))}
            required
          />
        </label>
        <label>
          Closing date
          <input
            type="date"
            value={checkpointForm.checkpoint_date}
            onChange={(e) => setCheckpointForm((p) => ({ ...p, checkpoint_date: e.target.value }))}
            required
          />
        </label>
        <label>
          Account kind
          <select
            value={checkpointForm.account_kind}
            onChange={(e) => setCheckpointForm((p) => ({ ...p, account_kind: e.target.value }))}
          >
            <option value="BROKER">Broker cash</option>
            <option value="BANK">Bank cash</option>
          </select>
        </label>
        {checkpointForm.account_kind === 'BANK' ? (
          <label>
            Bank account id
            <input
              value={checkpointForm.bank_account_id}
              onChange={(e) => setCheckpointForm((p) => ({ ...p, bank_account_id: e.target.value }))}
              required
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
        <Button type="submit" disabled={busy}>Save checkpoint</Button>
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
