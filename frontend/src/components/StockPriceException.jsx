import { useState } from 'react';
import { acceptStockPriceException } from '../api';

export default function StockPriceException({ transaction, onCompleted }) {
  const [reason, setReason] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const check = transaction.stock_price_check;
  if (!['unavailable', 'price_mismatch'].includes(check?.status)) return null;
  const accept = async () => {
    setBusy(true); setError('');
    try {
      await acceptStockPriceException(transaction.id, {revision: check.revision, reason: reason.trim()});
      onCompleted?.();
    } catch (err) { setError(err.message || 'Review failed. Refresh and retry.'); }
    finally { setBusy(false); }
  };
  return <div>
    <label>Statement-price review reason<input value={reason} onChange={e => setReason(e.target.value)} /></label>
    <button type="button" disabled={busy || !reason.trim()} onClick={accept}>Accept statement price as reviewed exception</button>
    {error ? <p role="alert">{error}</p> : null}
  </div>;
}
