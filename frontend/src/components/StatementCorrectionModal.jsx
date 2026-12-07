import { useEffect, useState } from 'react';
import {
  applyStatementCorrection,
  fetchStatementCorrectionCandidates,
  previewStatementCorrection,
} from '../api';
import { Button } from './ui';
import './TransactionModal.css';

const EMPTY_ROW = {
  action: 'replace_estimated_funding',
  estimated_account: 'broker',
  estimated_id: '',
  transaction_id: '',
  source_id: '',
};

function rowPayload(row) {
  if (row.action === 'correct_investment') {
    return {
      action: row.action,
      transaction_id: Number(row.transaction_id),
      source_kind: 'broker_component',
      source_id: Number(row.source_id),
    };
  }
  if (row.action === 'post_retained_source') {
    return {
      action: row.action,
      source_kind: 'broker_component',
      source_id: Number(row.source_id),
    };
  }
  return {
    action: 'replace_estimated_funding',
    estimated_account: row.estimated_account,
    estimated_id: Number(row.estimated_id),
    source_kind: row.estimated_account === 'savings' ? 'savings_observation' : 'broker_component',
    source_id: Number(row.source_id),
  };
}

function rowReady(row) {
  if (row.action === 'correct_investment') return Boolean(row.transaction_id && row.source_id);
  if (row.action === 'post_retained_source') return Boolean(row.source_id);
  return Boolean(row.estimated_id && row.source_id);
}

function effectLabel(row) {
  if (row.effect === 'supersession' && row.mechanism === 'reversal') {
    return 'Supersession by reversal';
  }
  if (row.effect === 'edit') return 'Edit';
  if (row.effect === 'addition') return 'Addition';
  if (row.effect === 'reversal') return 'Reversal';
  return row.effect || row.outcome || 'Row';
}

function optionLabel(item) {
  if (item.reuse_proposal_id) {
    return `${item.label} · already used by correction ${item.reuse_proposal_id}`;
  }
  return item.label;
}

function RecordSelect({ id, label, emptyLabel, options, value, onChange }) {
  return (
    <label htmlFor={id}>
      {label}
      <select id={id} value={value} onChange={onChange}>
        <option value="">{emptyLabel}</option>
        {options.map((item) => (
          <option key={`${item.role}-${item.account || ''}-${item.id}`} value={String(item.id)} disabled={Boolean(item.reuse_proposal_id)}>
            {optionLabel(item)}
          </option>
        ))}
      </select>
    </label>
  );
}

export default function StatementCorrectionModal({
  open,
  onClose,
  portfolioId,
  portfolioName,
  onApplied,
}) {
  const [reason, setReason] = useState('');
  const [rows, setRows] = useState([{ ...EMPTY_ROW }]);
  const [candidates, setCandidates] = useState(null);
  const [candidateError, setCandidateError] = useState('');
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);

  useEffect(() => {
    if (!open || !portfolioId) {
      setCandidates(null);
      setCandidateError('');
      return undefined;
    }
    let cancelled = false;
    setCandidates(null);
    setCandidateError('');
    fetchStatementCorrectionCandidates(portfolioId)
      .then((body) => {
        if (!cancelled) setCandidates(body);
      })
      .catch((err) => {
        if (!cancelled) setCandidateError(err.message || 'Statement records could not be loaded');
      });
    return () => {
      cancelled = true;
    };
  }, [open, portfolioId]);

  if (!open) return null;

  const updateRow = (index, patch) => {
    setRows((current) => current.map((row, rowIndex) => (rowIndex === index ? { ...row, ...patch } : row)));
    setPreview(null);
    setResult(null);
  };

  const estimates = candidates?.estimates || [];
  const postedSources = candidates?.posted_sources || [];
  const retainedSources = candidates?.retained_sources || [];
  const investments = candidates?.investments || [];
  const investmentSources = candidates?.investment_sources || [];
  const ready = Boolean(reason.trim() && candidates && rows.every(rowReady));

  const handlePreview = async () => {
    if (!ready) return;
    setBusy(true);
    setError('');
    setResult(null);
    try {
      const body = await previewStatementCorrection({
        portfolioId,
        reason,
        rows: rows.map(rowPayload),
      });
      setPreview(body);
    } catch (err) {
      setPreview(null);
      setError(err.message || 'Statement correction preview failed');
    } finally {
      setBusy(false);
    }
  };

  const handleApply = async () => {
    if (!preview?.can_apply) return;
    setBusy(true);
    setError('');
    try {
      const body = await applyStatementCorrection({
        proposalId: preview.proposal_id,
        portfolioId,
        revision: preview.revision,
      });
      setResult(body);
      if (onApplied) onApplied(body);
    } catch (err) {
      setError(err.message || 'Statement correction failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-overlay" role="presentation" onClick={onClose}>
      <div
        className="modal-content"
        role="dialog"
        aria-labelledby="statement-correction-title"
        onClick={(event) => event.stopPropagation()}
      >
        <h3 id="statement-correction-title">Correct statement history</h3>
        <p>
          Review one correction for {portfolioName || 'one portfolio'}. Choose each estimated
          deposit, posted source, or trade from this portfolio. Dates and amounts come from
          that record. Estimated funding is reversed on its own date and is not kept beside
          the source. Original rows stay available with the reason and the time of the
          correction. Nothing is posted until you apply this preview.
        </p>
        {!portfolioId ? (
          <>
            <p>Select one portfolio. All Portfolios cannot receive this correction.</p>
            <div className="modal-actions">
              <Button type="button" variant="secondary" onClick={onClose}>
                Close
              </Button>
            </div>
          </>
        ) : (
          <>
            <label htmlFor="statement-correction-reason">
              Reason
              <textarea
                id="statement-correction-reason"
                value={reason}
                onChange={(event) => {
                  setReason(event.target.value);
                  setPreview(null);
                  setResult(null);
                }}
              />
            </label>
            {candidateError ? <p role="alert">{candidateError}</p> : null}
            {!candidates && !candidateError ? <p>Loading records from this portfolio.</p> : null}
            {rows.map((row, index) => {
              const accountEstimates = estimates.filter((item) => item.account === row.estimated_account);
              const accountSources = postedSources.filter((item) => item.account === row.estimated_account);
              return (
                <fieldset key={index}>
                  <legend>Row {index + 1}</legend>
                  <label htmlFor={`statement-correction-action-${index}`}>
                    Correction
                    <select
                      id={`statement-correction-action-${index}`}
                      value={row.action}
                      onChange={(event) => updateRow(index, {
                        action: event.target.value,
                        estimated_id: '',
                        transaction_id: '',
                        source_id: '',
                      })}
                    >
                      <option value="replace_estimated_funding">Replace estimated funding</option>
                      <option value="correct_investment">Correct investment</option>
                      <option value="post_retained_source">Post retained source</option>
                    </select>
                  </label>
                  {row.action === 'replace_estimated_funding' ? (
                    <label htmlFor={`statement-correction-account-${index}`}>
                      Estimated account
                      <select
                        id={`statement-correction-account-${index}`}
                        value={row.estimated_account}
                        onChange={(event) => updateRow(index, {
                          estimated_account: event.target.value,
                          estimated_id: '',
                          source_id: '',
                        })}
                      >
                        <option value="broker">Broker</option>
                        <option value="savings">Savings</option>
                      </select>
                    </label>
                  ) : null}
                  {row.action === 'replace_estimated_funding' ? (
                    <RecordSelect
                      id={`statement-correction-estimated-${index}`}
                      label="Estimated record"
                      emptyLabel="Choose an estimated deposit"
                      options={accountEstimates}
                      value={row.estimated_id}
                      onChange={(event) => updateRow(index, { estimated_id: event.target.value })}
                    />
                  ) : null}
                  {row.action === 'correct_investment' ? (
                    <RecordSelect
                      id={`statement-correction-trade-${index}`}
                      label="Trade"
                      emptyLabel="Choose a trade"
                      options={investments}
                      value={row.transaction_id}
                      onChange={(event) => updateRow(index, { transaction_id: event.target.value })}
                    />
                  ) : null}
                  {row.action === 'correct_investment' ? (
                    <RecordSelect
                      id={`statement-correction-source-${index}`}
                      label="Source record"
                      emptyLabel="Choose an investment source"
                      options={investmentSources}
                      value={row.source_id}
                      onChange={(event) => updateRow(index, { source_id: event.target.value })}
                    />
                  ) : null}
                  {row.action === 'replace_estimated_funding' ? (
                    <RecordSelect
                      id={`statement-correction-source-${index}`}
                      label="Source record"
                      emptyLabel="Choose a posted source"
                      options={accountSources}
                      value={row.source_id}
                      onChange={(event) => updateRow(index, { source_id: event.target.value })}
                    />
                  ) : null}
                  {row.action === 'post_retained_source' ? (
                    <RecordSelect
                      id={`statement-correction-source-${index}`}
                      label="Source record"
                      emptyLabel="Choose a retained source"
                      options={retainedSources}
                      value={row.source_id}
                      onChange={(event) => updateRow(index, { source_id: event.target.value })}
                    />
                  ) : null}
                </fieldset>
              );
            })}
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                setRows((current) => [...current, { ...EMPTY_ROW }]);
                setPreview(null);
              }}
            >
              Add correction row
            </Button>
            <div className="modal-actions">
              <Button type="button" variant="secondary" onClick={handlePreview} disabled={busy || !ready}>
                Preview correction
              </Button>
              <Button type="button" onClick={handleApply} disabled={busy || !preview?.can_apply}>
                Apply correction
              </Button>
              <Button type="button" variant="secondary" onClick={onClose}>
                Close
              </Button>
            </div>
            {error ? <p role="alert">{error}</p> : null}
            {preview?.file_errors?.length ? (
              <ul>
                {preview.file_errors.map((item) => (
                  <li key={item.message}>{item.message}</li>
                ))}
              </ul>
            ) : null}
            {preview?.rows?.length ? (
              <table>
                <caption>Correction report</caption>
                <thead>
                  <tr>
                    <th>Effect</th>
                    <th>Source</th>
                    <th>Reason</th>
                    <th>Before</th>
                    <th>After</th>
                    <th>Cash and quantity</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.rows.map((row) => (
                    <tr key={row.row}>
                      <td>{effectLabel(row)}</td>
                      <td>{row.source?.identity || row.source?.provider_reference || ''}</td>
                      <td>{row.reason}</td>
                      <td>{row.before?.estimated?.date || row.before?.date || ''}</td>
                      <td>{row.after?.reversal_date || row.after?.date || ''}</td>
                      <td>
                        {(row.cash_effects || []).map((effect) => (
                          <span key={`${effect.date}-${effect.amount}`}>{effect.label} </span>
                        ))}
                        {(row.quantity_effects || []).map((effect) => (
                          <span key={`${effect.date}-${effect.after_quantity}`}>
                            {effect.symbol} {effect.date} {effect.before_quantity} to {effect.after_quantity}{' '}
                          </span>
                        ))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
            {result ? (
              <p>{result.replayed ? 'This correction was already applied.' : 'Correction applied.'}</p>
            ) : null}
          </>
        )}
      </div>
    </div>
  );
}
