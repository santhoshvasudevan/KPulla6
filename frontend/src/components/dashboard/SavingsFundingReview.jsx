import { useEffect, useRef, useState } from 'react';
import { Button, WarningBanner } from '../ui';
import './SavingsFundingReview.css';
import { previewSavingsFunding, confirmSavingsFunding } from '../../api';

export default function SavingsFundingReview({ report, onChanged }) {
  const [selectedId, setSelectedId] = useState(null);
  const [form, setForm] = useState({ classification: 'external', reason: '', evidence_reference: '' });
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const mounted = useRef(true);
  const editorRef = useRef(null);
  function focusEditor() {
    editorRef.current?.scrollIntoView?.({ block: 'start' });
    editorRef.current?.focus({ preventScroll: true });
  }
  useEffect(() => {
    if (selectedId != null) focusEditor();
  }, [selectedId]);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const item = report?.items?.find((row) => row.movement_id === selectedId);
  const currentPreview = preview?.revision === item?.revision ? preview : null;

  function select(row) {
    if (selectedId === row.movement_id) focusEditor();
    setSelectedId(row.movement_id);
    setForm({ classification: 'external', reason: '', evidence_reference: '' });
    setPreview(null);
    setError('');
    setSuccess('');
  }

  function change(field, value) {
    setForm((previous) => ({ ...previous, [field]: value }));
    setPreview(null);
  }

  async function review(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    setPreview(null);
    try {
      const data = await previewSavingsFunding({ movement_id: item.movement_id, revision: item.revision, ...form });
      if (mounted.current) setPreview({ data, revision: item.revision,
        clientRequestId: crypto.randomUUID(), reviewedForm: { ...form } });
    } catch (err) {
      if (mounted.current) setError(err.message || 'Preview failed');
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  async function confirm() {
    setBusy(true);
    setError('');
    let saved = false;
    try {
      await confirmSavingsFunding({ ...currentPreview.data.confirmation, client_request_id: currentPreview.clientRequestId });
      saved = true;
      if (!mounted.current) return;
      setSuccess('Funding classification saved. Coverage still requires a separate review.');
      setPreview(null);
      setSelectedId(null);
      await onChanged?.();
    } catch (err) {
      if (mounted.current) setError(saved ? `Saved, but refreshing the review failed: ${err.message}` : err.message || 'Confirmation failed');
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  if (!report?.items?.length) return null;
  return (
    <section className="savings-funding-review" aria-label="Imported savings funding">
      <h3>Imported savings funding</h3>
      <p>{report.unresolved_count} unresolved. A Deposit label does not prove external funding. Review existing cash; do not add another deposit.</p>
      <p>Funding numbers identify existing savings cash records. Review whether money came from outside the portfolio or was transferred between its accounts. This does not create another cash transaction.</p>
      {success && <WarningBanner severity="info" message={success} />}
      {error && !item && <WarningBanner severity="error" message={error} />}
      <Button type="button" disabled={busy} onClick={async () => {
        setBusy(true);
        setError('');
        setPreview(null);
        try { await onChanged?.(); } catch (err) { if (mounted.current) setError(err.message); }
        finally { if (mounted.current) setBusy(false); }
      }}>Refresh funding review</Button>
      <ul className="dashboard-reconciliation-panel__checkpoint-list">
        {report.items.map((row) => (
          <li key={row.movement_id}>
            <p>{row.account_name} · {row.date} · {row.direction} {row.currency} {row.amount} · {row.classification}</p>
            <details><summary>Source and classification history</summary>
              {row.source_observations?.map((source) => <p key={source.id}>Statement row {source.source_row}: {source.source_line}</p>)}
              {row.history?.length ? row.history.map((entry) => (
                <p key={entry.id}>{entry.classification} · {entry.reason} · {entry.evidence_reference} · reviewed by #{entry.actor_id} at {entry.created_at}{entry.source_current ? '' : ' · source changed'}</p>
              )) : <p>No classification evidence recorded.</p>}
            </details>
            {row.permitted_actions?.length > 0 && (
              <Button type="button" disabled={busy} aria-expanded={selectedId === row.movement_id} aria-controls="savings-funding-editor" onClick={() => select(row)}>Review funding #{row.movement_id}</Button>
            )}
          </li>
        ))}
      </ul>
      {item && item.permitted_actions?.length > 0 && (
        <form id="savings-funding-editor" ref={editorRef} tabIndex={-1} aria-label={`Review funding #${item.movement_id}`} className="dashboard-reconciliation-panel__form" onSubmit={review}>
          <h4>Review {item.account_name} · {item.date} · {item.currency} {item.amount}</h4>
          <p>Current classification: {item.classification}. External funding counts toward net contributions; an internal transfer does not. Saving a change requires a preview and confirmation.</p>
          {error && <WarningBanner severity="error" message={error} />}
          <Button type="button" disabled={busy} onClick={() => { setSelectedId(null); setPreview(null); setError(''); }}>Close funding review</Button>
          <label>Funding classification
            <select value={form.classification} disabled={busy} onChange={(event) => change('classification', event.target.value)}>
              <option value="external">Proven external funding or withdrawal</option>
              <option value="unresolved">Revoke classification / leave unresolved</option>
            </select>
          </label>
          <label>Reason for funding classification
            <textarea required maxLength={4000} value={form.reason} disabled={busy} onChange={(event) => change('reason', event.target.value)} />
          </label>
          <label>Funding evidence reference
            <input required maxLength={1000} value={form.evidence_reference} disabled={busy} onChange={(event) => change('evidence_reference', event.target.value)} />
          </label>
          <Button type="submit" disabled={busy}>Preview funding classification</Button>
          {currentPreview && (
            <div aria-label="Funding classification preview">
              <p>{currentPreview.reviewedForm.classification} · {currentPreview.reviewedForm.reason} · {currentPreview.reviewedForm.evidence_reference}</p>
              <p>Cash balance: {currentPreview.data.currency} {currentPreview.data.balance_before} → {currentPreview.data.balance_after}</p>
              <p>Cash change: {currentPreview.data.cash_change}</p>
              <p>External flow on {currentPreview.data.flow_date}: {currentPreview.data.external_flow_before} → {currentPreview.data.external_flow_after}</p>
              <p>Native contribution change: {currentPreview.data.currency} {currentPreview.data.contribution_change}</p>
              <p>{currentPreview.data.return_impact}</p>
              <p>{currentPreview.data.coverage_impact}</p>
              <Button type="button" disabled={busy} onClick={confirm}>Confirm funding classification</Button>
            </div>
          )}
        </form>
      )}
    </section>
  );
}
