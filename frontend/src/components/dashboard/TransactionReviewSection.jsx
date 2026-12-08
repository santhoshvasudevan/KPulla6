import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { fetchTransactionReview } from '../../api';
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

export default function TransactionReviewSection({ onEdit, revision = 0 }) {
  const { apiQuery, settingsLoaded } = usePortfolio();
  const location = useLocation();
  const [loaded, setLoaded] = useState(null);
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
  }, [settingsLoaded, apiQuery, revision]);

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
            const itemKey = pending
              ? `pending-${item.pending_purchase_id}`
              : item.transaction_id;
            return (
            <li key={itemKey}>
              <p>
                {pending
                  ? `Pending purchase · ${pending.scheme_name} · folio ${pending.folio_number}`
                  : `Transaction ${item.transaction_id}`}
                {!pending && item.transaction?.scheme_name ? ` · ${item.transaction.scheme_name}` : ''}
                {!pending && item.transaction?.nav_date ? ` · ${item.transaction.nav_date}` : ''}
              </p>
              <ul>
                {item.reasons.map((reason) => (
                  <li key={reason.code}>{reason.label}</li>
                ))}
              </ul>
              {pending ? null : (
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
