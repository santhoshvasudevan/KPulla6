import { useEffect, useState } from 'react';
import {
  applyBrokerStockImport,
  linkBrokerTransferComponents,
  listUnmatchedBrokerTransfers,
  previewBrokerStockImport,
} from '../api';
import { Button } from './ui';
import './TransactionModal.css';

function postedTransferLabel(row) {
  return [row.account, row.date, row.provider_reference, row.amount, row.currency, row.id]
    .filter((part) => part !== null && part !== undefined && part !== '')
    .join(' ');
}

function listingSelections(rows, symbols) {
  return rows
    .filter((row) => row.isin && symbols[row.isin])
    .map((row) => ({ isin: row.isin, asset_symbol: symbols[row.isin].trim().toUpperCase() }))
    .filter((row, index, all) => all.findIndex((item) => item.isin === row.isin) === index);
}

function migrationDecisions(pairs) {
  return Object.entries(pairs)
    .filter(([, receipt]) => receipt)
    .map(([delivery, receipt]) => ({
      delivery_source_row: Number(delivery),
      receipt_source_row: Number(receipt),
    }));
}

function redemptionDecisions(pairs) {
  return Object.entries(pairs)
    .filter(([, principal]) => principal)
    .map(([retirement, principal]) => ({
      retirement_source_row: Number(retirement),
      principal_source_row: Number(principal),
    }));
}

function isPrincipalAction(action) {
  return action === 'principal' || action === 'principal_payment';
}

function isRetirementAction(action) {
  return action === 'retirement' || action === 'redemption';
}

export default function BrokerStockImportModal({
  open,
  onClose,
  portfolioId,
  portfolioName,
  onApplied,
}) {
  const [file, setFile] = useState(null);
  const [preview, setPreview] = useState(null);
  const [symbols, setSymbols] = useState({});
  const [migrationPairs, setMigrationPairs] = useState({});
  const [redemptionPairs, setRedemptionPairs] = useState({});
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [transfers, setTransfers] = useState([]);
  const [outgoingId, setOutgoingId] = useState('');
  const [incomingId, setIncomingId] = useState('');
  const [linkError, setLinkError] = useState('');
  const [linkStatus, setLinkStatus] = useState('');
  const [listVersion, setListVersion] = useState(0);

  useEffect(() => {
    if (!open || !portfolioId) return undefined;
    let cancelled = false;
    setLinkError('');
    listUnmatchedBrokerTransfers(portfolioId)
      .then((body) => {
        if (cancelled) return;
        const rows = Array.isArray(body?.rows) ? body.rows : [];
        setTransfers(rows);
        setOutgoingId((current) =>
          rows.some((row) => row.component_role === 'TRANSFER_OUT' && String(row.id) === current)
            ? current
            : ''
        );
        setIncomingId((current) =>
          rows.some((row) => row.component_role === 'TRANSFER_IN' && String(row.id) === current)
            ? current
            : ''
        );
      })
      .catch((err) => {
        if (!cancelled) {
          setTransfers([]);
          setOutgoingId('');
          setIncomingId('');
          setLinkError(err.message || 'Posted transfers could not be loaded');
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open, portfolioId, listVersion]);

  if (!open) return null;

  const runPreview = async (nextFile, nextSymbols, nextPairs, nextRedemptions) => {
    setBusy(true);
    setError('');
    setResult(null);
    try {
      const body = await previewBrokerStockImport(
        nextFile,
        portfolioId,
        listingSelections(preview?.rows || [], nextSymbols),
        migrationDecisions(nextPairs),
        redemptionDecisions(nextRedemptions)
      );
      setPreview(body);
    } catch (err) {
      setPreview(null);
      setError(err.message || 'Preview failed');
    } finally {
      setBusy(false);
    }
  };

  const handleFile = async (event) => {
    const next = event.target.files?.[0];
    event.target.value = '';
    if (!next) return;
    setFile(next);
    setSymbols({});
    setMigrationPairs({});
    setRedemptionPairs({});
    setPreview(null);
    await runPreview(next, {}, {}, {});
  };

  const handleUpdate = async () => {
    if (!file) return;
    await runPreview(file, symbols, migrationPairs, redemptionPairs);
  };

  const handleLink = async () => {
    if (!outgoingId || !incomingId) return;
    setBusy(true);
    setLinkError('');
    try {
      const body = await linkBrokerTransferComponents({
        outgoingComponentId: Number(outgoingId),
        incomingComponentId: Number(incomingId),
      });
      setLinkStatus(
        body.replayed
          ? 'This transfer link was already recorded. No cash was added.'
          : 'Transfer link recorded. No cash was added.'
      );
      setOutgoingId('');
      setIncomingId('');
      setListVersion((version) => version + 1);
    } catch (err) {
      setLinkStatus('');
      setLinkError(err.message || 'Transfer link failed');
    } finally {
      setBusy(false);
    }
  };

  const handleApply = async () => {
    if (!preview?.can_apply) return;
    setBusy(true);
    setError('');
    try {
      const body = await applyBrokerStockImport({
        proposalId: preview.proposal_id,
        portfolioId,
        revision: preview.revision,
      });
      setResult(body);
      if (onApplied) onApplied(body);
    } catch (err) {
      const rows = err.data?.rows;
      const reasons = Array.isArray(rows)
        ? rows.map((row) => row.reason).filter(Boolean).join(' ')
        : '';
      setError([err.message, reasons].filter(Boolean).join(' '));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-overlay" role="presentation" onClick={onClose}>
      <div
        className="modal-content"
        role="dialog"
        aria-labelledby="broker-stock-import-title"
        onClick={(event) => event.stopPropagation()}
      >
        <h3 id="broker-stock-import-title">Import broker stock trades</h3>
        <p>
          Preview executed buys, sells, corporate actions, bond activity, and nontrade cash for{' '}
          {portfolioName || 'one portfolio'}. Nothing is posted until you apply a preview that
          the account can accept. A split, a zero-cost receipt, and a security migration post
          no cash. Choose a migration receipt yourself; equal quantities are not paired.
          A bond coupon posts the net cash once. Choose the principal payment for a bond
          retirement yourself; returned principal is not a dividend.           An unmatched transfer
          stays for review and is not treated as a deposit or withdrawal.
          A positive fee refund increases broker cash once. It is not a deposit,
          a tax release, or an unclassified amount.
        </p>
        {!portfolioId ? (
          <>
            <p>Select one portfolio. All Portfolios cannot receive this import.</p>
            <div className="modal-actions">
              <Button type="button" variant="secondary" onClick={onClose}>
                Close
              </Button>
            </div>
          </>
        ) : (
          <>
            <input
              aria-label="Broker trade file"
              type="file"
              accept=".csv,text/csv"
              onChange={handleFile}
              disabled={busy}
            />
            {error ? <p role="alert">{error}</p> : null}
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
                    <th>Reference</th>
                    <th>ISIN</th>
                    <th>Listing</th>
                    <th>Outcome</th>
                    <th>Units</th>
                    <th>Cash</th>
                    <th>Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.rows.map((row) => {
                    const needsSymbol =
                      row.mapping?.state === 'unresolved' || row.mapping?.state === 'ambiguous';
                    return (
                      <tr key={`${row.source_row}-${row.provider_reference}`}>
                        <td>{row.source_row}</td>
                        <td>
                          {row.provider_reference}
                          {row.source_action ? <div>{row.source_action}</div> : null}
                        </td>
                        <td>{row.isin}</td>
                        <td>
                          {row.mapping?.asset_symbol || '—'}
                          {row.source_action === 'migration_delivery' ? (
                            <select
                              aria-label={`Migration receipt for row ${row.source_row}`}
                              value={migrationPairs[row.source_row] || ''}
                              onChange={(event) => {
                                const nextPairs = {
                                  ...migrationPairs,
                                  [row.source_row]: event.target.value,
                                };
                                setMigrationPairs(nextPairs);
                                if (file) runPreview(file, symbols, nextPairs, redemptionPairs);
                              }}
                              disabled={busy}
                            >
                              <option value="">Choose receipt</option>
                              {(preview?.rows || [])
                                .filter((candidate) => candidate.source_action === 'migration_receipt')
                                .map((candidate) => (
                                  <option key={candidate.source_row} value={String(candidate.source_row)}>
                                    {`Row ${candidate.source_row} ${candidate.provider_reference}`}
                                  </option>
                                ))}
                            </select>
                          ) : null}
                          {isRetirementAction(row.source_action) ? (
                            <select
                              aria-label={`Principal payment for row ${row.source_row}`}
                              value={redemptionPairs[row.source_row] || ''}
                              onChange={(event) => {
                                const nextRedemptions = {
                                  ...redemptionPairs,
                                  [row.source_row]: event.target.value,
                                };
                                setRedemptionPairs(nextRedemptions);
                                if (file) runPreview(file, symbols, migrationPairs, nextRedemptions);
                              }}
                              disabled={busy}
                            >
                              <option value="">Choose principal</option>
                              {(preview?.rows || [])
                                .filter((candidate) => isPrincipalAction(candidate.source_action))
                                .map((candidate) => (
                                  <option key={candidate.source_row} value={String(candidate.source_row)}>
                                    {`Row ${candidate.source_row} ${candidate.provider_reference}`}
                                  </option>
                                ))}
                            </select>
                          ) : null}
                          {needsSymbol ? (
                            <input
                              aria-label={`Listing symbol for ${row.isin}`}
                              value={symbols[row.isin] || ''}
                              onChange={(event) =>
                                setSymbols((current) => ({
                                  ...current,
                                  [row.isin]: event.target.value,
                                }))
                              }
                            />
                          ) : null}
                        </td>
                        <td>{row.outcome}</td>
                        <td>{row.expected_units ?? '—'}</td>
                        <td>{row.expected_cash ?? '—'}{row.currency ? ` ${row.currency}` : ''}</td>
                        <td>{row.reason}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            ) : null}
            {preview?.rows?.some((row) => row.outcome === 'unmatched') ? (
              <p>Unmatched transfers stay for review. Linking a counterpart does not add cash.</p>
            ) : null}
            <h4>Link posted transfers</h4>
            <p>
              Choose one posted transfer out and one posted transfer in, including a movement
              from an earlier apply on an account you own. Nothing is selected for you.
              Linking the two posted movements does not add cash.
            </p>
            {linkError ? <p role="alert">{linkError}</p> : null}
            {linkStatus ? <p role="status">{linkStatus}</p> : null}
            <label>
              Transfer out
              <select
                aria-label="Transfer out"
                value={outgoingId}
                onChange={(event) => setOutgoingId(event.target.value)}
                disabled={busy}
              >
                <option value="">Select a posted transfer out</option>
                {transfers
                  .filter((row) => row.component_role === 'TRANSFER_OUT')
                  .map((row) => (
                    <option key={row.id} value={String(row.id)}>
                      {postedTransferLabel(row)}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Transfer in
              <select
                aria-label="Transfer in"
                value={incomingId}
                onChange={(event) => setIncomingId(event.target.value)}
                disabled={busy}
              >
                <option value="">Select a posted transfer in</option>
                {transfers
                  .filter((row) => row.component_role === 'TRANSFER_IN')
                  .map((row) => (
                    <option key={row.id} value={String(row.id)}>
                      {postedTransferLabel(row)}
                    </option>
                  ))}
              </select>
            </label>
            <div className="modal-actions">
              <Button
                type="button"
                onClick={handleLink}
                disabled={!outgoingId || !incomingId || busy}
              >
                Link transfers
              </Button>
            </div>
            {result ? (
              <p role="status">
                {result.replayed
                  ? 'This preview was already applied.'
                  : `Posted ${result.created_transaction_ids?.length || 0} trades and ${result.created_ledger_entry_ids?.length || 0} cash entries.`}
              </p>
            ) : null}
            <div className="modal-actions">
              <Button type="button" variant="secondary" onClick={handleUpdate} disabled={!file || busy}>
                Update preview
              </Button>
              <Button type="button" onClick={handleApply} disabled={!preview?.can_apply || busy}>
                Apply
              </Button>
              <Button type="button" variant="secondary" onClick={onClose}>
                Close
              </Button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
