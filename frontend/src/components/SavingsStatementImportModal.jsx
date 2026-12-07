import { useEffect, useState } from 'react';
import {
  TransactionApiError,
  applySavingsStatementImport,
  fetchBankAccounts,
  linkSavingsStatementBrokerTransfer,
  listUnlinkedSavingsDeposits,
  previewSavingsStatementImport,
} from '../api';
import { Button } from './ui';
import './TransactionModal.css';

function decisionFor(row, choices) {
  const choice = choices[row.source_row] || {};
  const decision = { source_row: row.source_row };
  if (choice.occurrence) decision.occurrence = choice.occurrence;
  if (choice.broker === 'unlinked') decision.unlinked = true;
  else if (choice.broker && choice.broker.startsWith('transfer:')) {
    decision.broker_savings_transfer_id = Number(choice.broker.slice('transfer:'.length));
  } else if (choice.broker && choice.broker.startsWith('entry:')) {
    decision.broker_ledger_entry_id = Number(choice.broker.slice('entry:'.length));
  }
  return Object.keys(decision).length > 1 ? decision : null;
}

export default function SavingsStatementImportModal({ open, onClose, onSuccess }) {
  const [accounts, setAccounts] = useState([]);
  const [accountId, setAccountId] = useState('');
  const [file, setFile] = useState(null);
  const [preview, setPreview] = useState(null);
  const [choices, setChoices] = useState({});
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState('');
  const [linkError, setLinkError] = useState('');
  const [linkRows, setLinkRows] = useState([]);
  const [linkObservationId, setLinkObservationId] = useState('');
  const [linkChoice, setLinkChoice] = useState('');
  const [linkVersion, setLinkVersion] = useState(0);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return undefined;
    setAccountId('');
    setFile(null);
    setPreview(null);
    setChoices({});
    setDirty(false);
    setError('');
    setLinkError('');
    setLinkObservationId('');
    setLinkChoice('');
    setLoading(true);
    let cancelled = false;
    fetchBankAccounts()
      .then((rows) => {
        if (cancelled) return;
        setAccounts((Array.isArray(rows) ? rows : []).filter((account) => account.is_active));
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err.message || 'Could not load savings accounts.');
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!open || !accountId) {
      setLinkRows([]);
      return undefined;
    }
    let cancelled = false;
    listUnlinkedSavingsDeposits(accountId)
      .then((body) => {
        if (!cancelled) setLinkRows(Array.isArray(body?.rows) ? body.rows : []);
      })
      .catch((err) => {
        if (!cancelled) {
          setLinkRows([]);
          setLinkError(err.message || 'Applied deposits could not be loaded.');
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open, accountId, linkVersion]);

  if (!open) return null;

  const account = accounts.find((item) => String(item.id) === String(accountId)) || null;

  const runPreview = async () => {
    if (!account || !file) return;
    setBusy(true);
    setError('');
    const decisions = (preview?.rows || [])
      .map((row) => decisionFor(row, choices))
      .filter(Boolean);
    try {
      const body = await previewSavingsStatementImport(file, account.id, account.currency, decisions);
      setPreview(body);
      setDirty(false);
    } catch (err) {
      setPreview(null);
      setError(err instanceof TransactionApiError ? err.message : err.message || 'Preview failed.');
    } finally {
      setBusy(false);
    }
  };

  const runApply = async () => {
    if (!account || !preview?.can_apply || dirty) return;
    setBusy(true);
    setError('');
    try {
      const result = await applySavingsStatementImport({
        proposalId: preview.proposal_id,
        bankAccountId: account.id,
        currency: account.currency,
        revision: preview.revision,
      });
      const message = result.replayed
        ? 'This statement was already applied. No additional cash was posted.'
        : result.posted
          ? 'Savings statement applied.'
          : 'Savings statement reviewed. No additional cash was posted.';
      onSuccess?.(message);
      onClose?.();
    } catch (err) {
      setError(err.message || 'Import failed.');
    } finally {
      setBusy(false);
    }
  };

  const selectedLink = linkRows.find((row) => String(row.observation_id) === linkObservationId) || null;

  const runLink = async () => {
    if (!selectedLink || !linkChoice) return;
    setBusy(true);
    setLinkError('');
    const payload = { observationId: selectedLink.observation_id };
    if (linkChoice.startsWith('transfer:')) {
      payload.brokerSavingsTransferId = Number(linkChoice.slice('transfer:'.length));
    } else if (linkChoice.startsWith('entry:')) {
      payload.brokerLedgerEntryId = Number(linkChoice.slice('entry:'.length));
    }
    try {
      const result = await linkSavingsStatementBrokerTransfer(payload);
      onSuccess?.(
        result.replayed
          ? 'This deposit was already linked. No cash was posted.'
          : 'Savings deposit linked. No cash was posted.'
      );
      setLinkObservationId('');
      setLinkChoice('');
      setLinkVersion((current) => current + 1);
    } catch (err) {
      setLinkError(err.message || 'Link failed.');
    } finally {
      setBusy(false);
    }
  };

  const setChoice = (sourceRow, field, value) => {
    setChoices((current) => ({
      ...current,
      [sourceRow]: { ...(current[sourceRow] || {}), [field]: value },
    }));
    setDirty(true);
  };

  return (
    <div className="modal-overlay" role="presentation" onClick={onClose}>
      <div
        className="modal-content cash-entry-modal"
        role="dialog"
        aria-labelledby="savings-statement-title"
        onClick={(event) => event.stopPropagation()}
      >
        <h3 id="savings-statement-title">Import savings statement</h3>
        <p className="cash-transfer-modal__intro">
          Review a statement with type, date, and amount. Dates stay day-month-year. The account
          and its currency are the binding. A Deposit label is not treated as new outside money,
          and nothing is matched until you choose it.
        </p>
        {loading ? <p>Loading savings accounts…</p> : null}
        <div className="form-group">
          <label htmlFor="savings-statement-account">Savings account</label>
          <select
            id="savings-statement-account"
            value={accountId}
            onChange={(event) => {
              setAccountId(event.target.value);
              setPreview(null);
              setChoices({});
              setDirty(false);
              setLinkObservationId('');
              setLinkChoice('');
              setLinkError('');
            }}
          >
            <option value="">Select savings account…</option>
            {accounts.map((item) => (
              <option key={item.id} value={String(item.id)}>
                {item.name} ({item.currency})
              </option>
            ))}
          </select>
        </div>
        <p>
          Currency binding: <strong>{account ? account.currency : 'Choose an account'}</strong>
        </p>
        <div className="form-group">
          <label htmlFor="savings-statement-file">Statement file</label>
          <input
            id="savings-statement-file"
            type="file"
            accept=".csv,text/csv"
            onChange={(event) => {
              setFile(event.target.files?.[0] || null);
              setPreview(null);
              setChoices({});
              setDirty(false);
            }}
          />
        </div>
        {error ? (
          <p role="alert">{error}</p>
        ) : null}
        {preview?.file_errors?.length ? (
          <ul>
            {preview.file_errors.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        ) : null}
        {preview?.rows?.length ? (
          <table>
            <thead>
              <tr>
                <th>Row</th>
                <th>Type</th>
                <th>Date</th>
                <th>Amount</th>
                <th>Review</th>
              </tr>
            </thead>
            <tbody>
              {preview.rows.map((row) => (
                <tr key={row.source_row}>
                  <td>{row.source_row}</td>
                  <td>{row.statement_type}</td>
                  <td>{row.date}</td>
                  <td>
                    {row.amount} {row.currency}
                  </td>
                  <td>
                    <div>{row.outcome}</div>
                    {row.reason ? <div>{row.reason}</div> : null}
                    {row.needs_occurrence_choice ? (
                      <label>
                        Already recorded?
                        <select
                          aria-label={`Occurrence for row ${row.source_row}`}
                          value={choices[row.source_row]?.occurrence || ''}
                          onChange={(event) => setChoice(row.source_row, 'occurrence', event.target.value)}
                        >
                          <option value="">Choose…</option>
                          <option value="existing">Already recorded</option>
                          <option value="new">Additional occurrence</option>
                        </select>
                      </label>
                    ) : null}
                    {row.needs_broker_choice ? (
                      <label>
                        Broker transfer
                        <select
                          aria-label={`Broker transfer for row ${row.source_row}`}
                          value={choices[row.source_row]?.broker || ''}
                          onChange={(event) => setChoice(row.source_row, 'broker', event.target.value)}
                        >
                          <option value="">Choose…</option>
                          <option value="unlinked">Not this transfer</option>
                          {(row.broker_candidates || []).map((candidate) => (
                            <option
                              key={`${candidate.kind}-${candidate.id}`}
                              value={
                                candidate.kind === 'broker_savings_transfer'
                                  ? `transfer:${candidate.id}`
                                  : `entry:${candidate.id}`
                              }
                            >
                              {candidate.date} {candidate.amount} {candidate.currency}
                            </option>
                          ))}
                        </select>
                      </label>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
        <h4>Link an applied deposit</h4>
        <p>
          If the broker transfer arrives after the statement, choose the deposit and one outgoing
          transfer. Nothing is selected automatically, and linking posts no cash.
        </p>
        {linkError ? <p role="alert">{linkError}</p> : null}
        <div className="form-group">
          <label htmlFor="savings-statement-observation">Applied deposit</label>
          <select
            id="savings-statement-observation"
            value={linkObservationId}
            onChange={(event) => {
              setLinkObservationId(event.target.value);
              setLinkChoice('');
            }}
          >
            <option value="">Choose a deposit…</option>
            {linkRows.map((row) => (
              <option key={row.observation_id} value={String(row.observation_id)}>
                {row.date} {row.statement_type} {row.amount} {row.currency}
              </option>
            ))}
          </select>
        </div>
        <div className="form-group">
          <label htmlFor="savings-statement-link-target">Outgoing transfer</label>
          <select
            id="savings-statement-link-target"
            value={linkChoice}
            onChange={(event) => setLinkChoice(event.target.value)}
          >
            <option value="">Choose a transfer…</option>
            {(selectedLink?.broker_candidates || []).map((candidate) => (
              <option
                key={`${candidate.kind}-${candidate.id}`}
                value={
                  candidate.kind === 'broker_savings_transfer'
                    ? `transfer:${candidate.id}`
                    : `entry:${candidate.id}`
                }
              >
                {candidate.date} {candidate.amount} {candidate.currency}
              </option>
            ))}
          </select>
        </div>
        <div className="form-actions">
          <Button
            type="button"
            variant="secondary"
            disabled={!selectedLink || !linkChoice || busy}
            onClick={runLink}
          >
            Link transfer
          </Button>
        </div>
        <div className="form-actions">
          <Button type="button" variant="secondary" onClick={onClose}>
            Close
          </Button>
          <Button
            type="button"
            variant="secondary"
            disabled={!account || !file || busy}
            onClick={runPreview}
          >
            Review
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={!preview?.can_apply || dirty || busy}
            onClick={runApply}
          >
            Apply
          </Button>
        </div>
      </div>
    </div>
  );
}
