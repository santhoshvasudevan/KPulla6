import { useState } from 'react';
import { applyBrokerStockImport, previewBrokerStockImport } from '../api';
import { Button } from './ui';
import './TransactionModal.css';

function listingSelections(rows, symbols) {
  return rows
    .filter((row) => row.isin && symbols[row.isin])
    .map((row) => ({ isin: row.isin, asset_symbol: symbols[row.isin].trim().toUpperCase() }))
    .filter((row, index, all) => all.findIndex((item) => item.isin === row.isin) === index);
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
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);

  if (!open) return null;

  const runPreview = async (nextFile, nextSymbols) => {
    setBusy(true);
    setError('');
    setResult(null);
    try {
      const body = await previewBrokerStockImport(
        nextFile,
        portfolioId,
        listingSelections(preview?.rows || [], nextSymbols)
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
    setPreview(null);
    await runPreview(next, {});
  };

  const handleUpdate = async () => {
    if (!file) return;
    await runPreview(file, symbols);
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
          Preview an executed BUY or SELL file for {portfolioName || 'one portfolio'}. Nothing is
          posted until you apply a preview that the account can accept.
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
                        <td>{row.provider_reference}</td>
                        <td>{row.isin}</td>
                        <td>
                          {row.mapping?.asset_symbol || '—'}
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
            {result ? (
              <p role="status">
                {result.replayed
                  ? 'This preview was already applied.'
                  : `Posted ${result.created_transaction_ids?.length || 0} trades.`}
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
