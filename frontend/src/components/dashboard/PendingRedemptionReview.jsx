import { useEffect, useRef, useState } from 'react';
import {
  previewPendingMfRedemptionVerification, verifyPendingMfRedemption,
  previewPendingMfRedemptionReceipt, receivePendingMfRedemption, correctPendingMfRedemption,
} from '../../api';
import { Button } from '../ui';

export default function PendingRedemptionReview({ pending, onCompleted }) {
  const [amount, setAmount] = useState('');
  const [correctUnits, setCorrectUnits] = useState(pending.units);
  const [correctDate, setCorrectDate] = useState(pending.execution_date);
  const [reason, setReason] = useState('');
  const [date, setDate] = useState('');
  const [amountClass, setAmountClass] = useState('');
  const [fees, setFees] = useState('');
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const generation = useRef(0);
  const request = useRef(crypto.randomUUID());
  useEffect(() => () => { generation.current++; }, []);
  const body = () => ({receipt_amount: amount, receipt_date: date,
    ...(amountClass ? {amount_difference_class: amountClass} : {}),
    ...(amountClass === 'charges' ? {fees} : {})});
  const changed = (update) => { update(); generation.current++; setPreview(null); setBusy(false); };
  const run = async (kind, confirm = false) => {
    const gen = ++generation.current;
    setBusy(true); setError('');
    try {
      const data = body();
      const fn = kind === 'receipt'
        ? (confirm ? receivePendingMfRedemption : previewPendingMfRedemptionReceipt)
        : (confirm ? verifyPendingMfRedemption : previewPendingMfRedemptionVerification);
      if (confirm) Object.assign(data, {revision: preview.data.revision, client_request_id: request.current});
      const result = await fn(pending.id, data);
      if (gen !== generation.current) return;
      if (confirm) onCompleted?.();
      else setPreview({kind, data: result});
    } catch (err) {
      if (gen === generation.current) { setError(err.message || 'Review failed'); setPreview(null); }
    } finally { if (gen === generation.current) setBusy(false); }
  };
  const ready = preview?.kind === 'receipt' ? preview.data.ready
    : pending.receipt_amount != null ? preview?.data.sale_ready : preview?.data.nav_ready;
  const correct = async () => {
    setBusy(true); setError('');
    try {
      await correctPendingMfRedemption(pending.id, {units: correctUnits, execution_date: correctDate, revision: pending.revision, reason});
      onCompleted?.();
    } catch (err) { setError(err.message || 'Correction failed'); }
    finally { setBusy(false); }
  };
  const details = preview?.data.sale_preview || preview?.data;
  return <div>
    <p>Executed {pending.execution_date} · {pending.units} units · folio {pending.folio_number}.
      Units have already left this holding.</p>
    <p>{pending.settlement === 'RECEIVED'
      ? `Received ${pending.receipt_amount} on ${pending.receipt_date}. Cash will not be posted again.`
      : `Awaiting payment. Statement net receivable: ${pending.statement_net_receivable ?? 'Unavailable'}. Not cash.`}</p>
    {pending.settlement === 'AWAITING' && pending.receivable_basis ? <p>
      Receivable value {pending.receivable_value ?? 'Unavailable'} · {pending.receivable_basis}
      {pending.receivable_as_of ? ` · as of ${pending.receivable_as_of}` : ''}
      {pending.receivable_estimated ? ' · Estimated' : ''}. This value is not cash or a verified transaction NAV.
    </p> : null}
    {pending.settlement === 'AWAITING' ? <>
      <label>Actual receipt amount<input aria-label="Actual redemption receipt" value={amount} onChange={e => changed(() => setAmount(e.target.value))} /></label>
      <label>Receipt date<input type="date" aria-label="Redemption receipt date" value={date} onChange={e => changed(() => setDate(e.target.value))} /></label>
      <Button type="button" disabled={busy || !amount || !date} onClick={() => run('receipt')}>Preview receipt</Button>
    </> : null}
    {!pending.verified_nav ? <Button type="button" disabled={busy} onClick={() => run('verification')}>Preview NAV verification</Button> : <p>Verified NAV {pending.verified_nav}</p>}
    {preview ? <div>
      <p>Cached NAV {preview.data.nav ?? pending.verified_nav ?? 'Unavailable'} · Transaction value {details?.market_value ?? 'Unavailable'} · Difference {details?.difference ?? 'Unavailable'}</p>
      {details?.classification_required ? <>
        <label>Difference classification<select aria-label="Redemption difference classification" value={amountClass} onChange={e => changed(() => setAmountClass(e.target.value))}>
          <option value="">Choose classification</option>
          {(details.classes || []).map(c => <option key={c} value={c} disabled={c === 'charges' && details.charge_amount == null}>{c}</option>)}
        </select></label>
      </> : null}
      {ready ? <Button type="button" disabled={busy} onClick={() => run(preview.kind, true)}>Confirm {preview.kind === 'receipt' ? 'receipt' : 'NAV verification'}</Button> : <p>Provide the missing details and preview again.</p>}
    </div> : null}
    {amountClass === 'charges' ? <label>Confirmed charges<input aria-label="Redemption confirmed charges" value={fees} onChange={e => changed(() => setFees(e.target.value))} /></label> : null}
    {error ? <p role="alert">{error}</p> : null}
    {!pending.verified_nav ? <details><summary>Correct source details</summary>
      <p>Correct units or execution date from source evidence. Recorded receipt cash is preserved.</p>
      <label>Corrected units<input aria-label="Corrected redemption units" value={correctUnits} onChange={e => setCorrectUnits(e.target.value)} /></label>
      <label>Corrected execution date<input type="date" aria-label="Corrected redemption date" value={correctDate} onChange={e => setCorrectDate(e.target.value)} /></label>
      <label>Correction reason<input aria-label="Redemption correction reason" value={reason} onChange={e => setReason(e.target.value)} /></label>
      <Button type="button" disabled={busy || !reason.trim()} onClick={correct}>Confirm source correction</Button>
    </details> : null}
    <details><summary>Redemption audit history</summary><ul>{(pending.audit_history || []).map(a => <li key={a.id}>{a.action} · {a.created_at} · {a.detail?.reason || ''}</li>)}</ul></details>
  </div>;
}
