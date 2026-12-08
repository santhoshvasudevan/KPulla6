import StockPriceException from '../StockPriceException';
import StockPriceCheck from '../StockPriceCheck';
import PendingRedemptionReview from './PendingRedemptionReview';
import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import {
  completePendingMfPurchase,
  fetchTransactionReview,
  previewPendingMfCompletion,
} from '../../api';
import { usePortfolio } from '../../portfolioContext';
import { Button } from '../ui';

export const TRANSACTION_REVIEW_ID = 'transaction-review';
export const TRANSACTION_REVIEW_HASH = `#${TRANSACTION_REVIEW_ID}`;
export const TRANSACTION_REVIEW_PATH = `/transactions${TRANSACTION_REVIEW_HASH}`;

function scopeKeyFor(query) {
  return JSON.stringify(query || null);
}

function responseMatchesQuery(data, query) {
  if (!data || !query) return false;
  if (query.portfolio_id != null) {
    return data.portfolio_scope === 'single' && data.portfolio_id === query.portfolio_id;
  }
  return data.portfolio_scope === 'all' && data.portfolio_id == null;
}

const DIFFERENCE_LABEL = {
  exact: 'matches the transaction value',
  payment_above_value: 'payment is above the transaction value',
  payment_below_value: 'payment is below the transaction value',
};

const CLASS_LABEL = {
  charges: 'Charges',
  tax: 'Tax',
  rounding: 'Rounding',
  unresolved: 'Unresolved',
};

function completionBody({ navDate, units, statementNav, amountClass, fees }) {
  const body = {
    nav_date: navDate,
    units_allotted: units,
  };
  if (statementNav.trim()) body.statement_nav = statementNav.trim();
  if (amountClass) body.amount_difference_class = amountClass;
  if (amountClass === 'charges') body.fees = fees;
  return body;
}

function PendingCompletionForm({ pending, scopeKey, onCompleted }) {
  const [navDate, setNavDate] = useState(pending.nav_date || '');
  const [units, setUnits] = useState('');
  const [statementNav, setStatementNav] = useState('');
  const [amountClass, setAmountClass] = useState('');
  const [fees, setFees] = useState('');
  const [preview, setPreview] = useState(null);
  const [confirmable, setConfirmable] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const requestId = useRef('');
  if (!requestId.current) requestId.current = crypto.randomUUID();

  useEffect(() => {
    setPreview(null);
    setConfirmable(false);
  }, [scopeKey]);

  const reviewed = { navDate, units, statementNav, amountClass, fees };

  const previewCompletion = async () => {
    setError('');
    setBusy(true);
    try {
      const result = await previewPendingMfCompletion(pending.id, completionBody(reviewed));
      setPreview(result);
      setConfirmable(true);
    } catch (err) {
      setPreview(null);
      setConfirmable(false);
      setError(err.message || 'Preview failed');
    } finally {
      setBusy(false);
    }
  };

  const confirmCompletion = async () => {
    if (!confirmable || !preview?.ready) return;
    setError('');
    setBusy(true);
    try {
      await completePendingMfPurchase(pending.id, {
        ...completionBody(reviewed),
        revision: preview.revision,
        client_request_id: requestId.current,
      });
      onCompleted?.();
    } catch (err) {
      setError(err.message || 'Completion failed');
    } finally {
      setBusy(false);
    }
  };

  const changeEvidence = (update) => {
    update();
    setPreview(null);
    setConfirmable(false);
    setAmountClass('');
    setFees('');
  };

  return (
    <div>
      <p>
        Payment {pending.paid_value} on {pending.investment_date}. This payment stays as recorded
        and is not divided by the NAV.
      </p>
      <label>
        NAV date
        <input
          type="date"
          aria-label={`NAV date for ${pending.scheme_name}`}
          value={navDate}
          onChange={(event) => changeEvidence(() => setNavDate(event.target.value))}
        />
      </label>
      <label>
        Statement units
        <input
          aria-label={`Statement units for ${pending.scheme_name}`}
          value={units}
          onChange={(event) => changeEvidence(() => setUnits(event.target.value))}
        />
      </label>
      <label>
        Statement NAV
        <input
          aria-label={`Statement NAV for ${pending.scheme_name}`}
          value={statementNav}
          onChange={(event) => changeEvidence(() => setStatementNav(event.target.value))}
        />
      </label>
      <Button
        type="button"
        variant="secondary"
        disabled={busy || !units || !navDate}
        onClick={previewCompletion}
      >
        Preview completion
      </Button>
      {preview ? (
        <div>
          <p>
            Cached NAV {preview.nav == null ? 'Unavailable' : preview.nav}
            {' · '}
            Transaction value {preview.market_value == null ? 'Unavailable' : preview.market_value}
            {' · '}
            Payment {preview.paid_value}
            {' · '}
            Difference {preview.difference == null ? 'Unavailable' : preview.difference}
            {preview.direction ? ` · ${DIFFERENCE_LABEL[preview.direction] || preview.direction}` : ''}
          </p>
          {preview.future_nav ? <p>A future NAV date cannot complete this purchase.</p> : null}
          {preview.statement_conflict ? (
            <p>The statement NAV is kept for review. The cached NAV stays on the transaction.</p>
          ) : null}
          {preview.classification_required ? (
            <fieldset>
              <legend>Classify this difference</legend>
              {(preview.classes || []).map((value) => (
                <label key={value}>
                  <input
                    type="radio"
                    name={`amount-class-${pending.id}`}
                    value={value}
                    checked={amountClass === value}
                    disabled={value === 'charges' && preview.charge_amount == null}
                    onChange={() => {
                      setAmountClass(value);
                      if (value !== 'charges') setFees('');
                      setConfirmable(false);
                    }}
                  />
                  {CLASS_LABEL[value] || value}
                </label>
              ))}
              {preview.charge_amount == null ? <p>A negative difference is not stored as a fee.</p> : null}
            </fieldset>
          ) : null}
          {amountClass === 'charges' ? (
            <label>
              Fees
              <input
                aria-label={`Fees for ${pending.scheme_name}`}
                value={fees}
                onChange={(event) => {
                  setFees(event.target.value);
                  setConfirmable(false);
                }}
              />
              {preview.charge_amount != null ? <span> Charge {preview.charge_amount}</span> : null}
            </label>
          ) : null}
          {confirmable && preview.amount_difference_class ? (
            <p>
              Reviewed class {preview.amount_difference_class}
              {preview.fees != null ? ` · Reviewed fees ${preview.fees}` : ''}
            </p>
          ) : null}
        </div>
      ) : null}
      {error ? <p role="alert">{error}</p> : null}
      <Button
        type="button"
        variant="primary"
        disabled={busy || !confirmable || !preview?.ready}
        onClick={confirmCompletion}
      >
        Confirm completion
      </Button>
    </div>
  );
}

export default function TransactionReviewSection({ onEdit, onCompleted, revision = 0 }) {
  const { apiQuery, settingsLoaded } = usePortfolio();
  const location = useLocation();
  const [loaded, setLoaded] = useState(null);
  const [completedTick, setCompletedTick] = useState(0);
  const requestIdRef = useRef(0);
  const scopeKey = scopeKeyFor(settingsLoaded ? apiQuery : null);
  const current = loaded?.scopeKey === scopeKey ? loaded : null;

  useEffect(() => {
    if (!settingsLoaded || !apiQuery) return undefined;
    const requestId = ++requestIdRef.current;
    const requestScopeKey = scopeKeyFor(apiQuery);
    const query = apiQuery;
    let cancelled = false;
    fetchTransactionReview(query)
      .then((data) => {
        if (cancelled || requestId !== requestIdRef.current) return;
        if (!responseMatchesQuery(data, query)) return;
        setLoaded({ scopeKey: requestScopeKey, status: 'ready', review: data });
      })
      .catch(() => {
        if (cancelled || requestId !== requestIdRef.current) return;
        setLoaded({ scopeKey: requestScopeKey, status: 'error', review: null });
      });
    return () => {
      cancelled = true;
    };
  }, [settingsLoaded, apiQuery, revision, completedTick]);

  useEffect(() => {
    if (location.hash !== TRANSACTION_REVIEW_HASH || current?.status !== 'ready') return;
    const target = document.getElementById(TRANSACTION_REVIEW_ID);
    if (typeof target?.scrollIntoView === 'function') {
      target.scrollIntoView({ block: 'start' });
    }
  }, [location.hash, current]);

  const review = current?.status === 'ready' ? current.review : null;
  let body;
  if (!current || current.status === 'loading') {
    body = <p role="status">Loading transaction review…</p>;
  } else if (current.status === 'error') {
    body = <p role="status">Transaction review could not be loaded.</p>;
  } else if (!review?.count) {
    body = <p role="status">No transactions require review.</p>;
  } else {
    body = (
      <>
        <p role="status">
          {review.count === 1
            ? '1 transaction requires review.'
            : `${review.count} transactions require review.`}
        </p>
        <ul aria-label="Transactions requiring review">
          {review.transactions.map((item) => {
            const pending = item.pending_purchase;
            const redemption = item.pending_redemption;
            const itemKey = pending
              ? `pending-${item.pending_purchase_id}`
              : redemption ? `redemption-${redemption.id}` : item.transaction_id;
            return (
            <li key={itemKey}>
              <p>
                {pending
                  ? `Pending purchase · ${pending.scheme_name} · folio ${pending.folio_number}`
                  : redemption ? `Pending redemption · ${redemption.scheme_name}` : `Transaction ${item.transaction_id}`}
                {!pending && item.transaction?.scheme_name ? ` · ${item.transaction.scheme_name}` : ''}
                {!pending && item.transaction?.nav_date ? ` · ${item.transaction.nav_date}` : ''}
              </p>
              {item.transaction?.stock_identity ? <p>
                {item.transaction.stock_identity.company_name} · {item.transaction.stock_identity.symbol}
                {' · '}{item.transaction.stock_identity.currency} · {item.transaction.stock_identity.listing || 'Listing not recorded'}
                {item.transaction.stock_identity.review_reason ? ` · ${item.transaction.stock_identity.review_reason}` : ''}
              </p> : null}
              <ul>
                {item.reasons.map((reason) => (
                  <li key={reason.code}>{reason.label}</li>
                ))}
              </ul>
              {item.transaction?.stock_price_check ? <StockPriceCheck check={item.transaction.stock_price_check} /> : null}
              {item.transaction?.stock_price_check ? <StockPriceException key={`${item.transaction_id}-${item.transaction.stock_price_check.revision}-${scopeKey}`} transaction={item.transaction} onCompleted={() => {setCompletedTick(value => value + 1); onCompleted?.();}} /> : null}
              {pending ? (
                <PendingCompletionForm
                  key={`${item.pending_purchase_id}-${scopeKey}`}
                  pending={pending}
                  scopeKey={scopeKey}
                  onCompleted={() => {
                    setCompletedTick((value) => value + 1);
                    onCompleted?.();
                  }}
                />
              ) : redemption ? (
                <PendingRedemptionReview key={`redemption-${redemption.id}-${redemption.revision}-${scopeKey}`} pending={redemption} onCompleted={() => {
                  setCompletedTick(value => value + 1);
                  onCompleted?.();
                }} />
              ) : (
                <Button type="button" variant="secondary" onClick={() => onEdit?.(item.transaction)}>
                  Review
                </Button>
              )}
            </li>
            );
          })}
        </ul>
      </>
    );
  }

  return (
    <section id={TRANSACTION_REVIEW_ID} aria-labelledby="transaction-review-title">
      <h2 id="transaction-review-title">Transactions requiring review</h2>
      <p>This list is separate from contribution coverage.</p>
      {body}
    </section>
  );
}
