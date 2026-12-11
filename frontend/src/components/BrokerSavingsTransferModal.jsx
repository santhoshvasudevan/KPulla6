import { useEffect, useRef, useState } from 'react';
import {
  CashApiError,
  createBrokerSavingsTransfer,
  fetchBankAccounts,
  fetchBrokerSavingsTransfers,
  listUnlinkedSavingsDeposits,
} from '../api';
import CashFutureImpactDisplay from './CashFutureImpactDisplay';
import CashShortfallDisplay from './CashShortfallDisplay';
import { Button, CurrencyValue } from './ui';
import './CashFutureImpactDisplay.css';
import '../pages/Cash.css';
import './TransactionModal.css';

function newRequestKey() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `broker-savings-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function eligibleSavings(accounts, portfolioId) {
  return (accounts || []).filter(
    (account) =>
      account.is_active &&
      account.include_in_portfolio_value &&
      String(account.portfolio_id) === String(portfolioId)
  );
}

export default function BrokerSavingsTransferModal({
  open,
  onClose,
  activePortfolios,
  requirePortfolioPick,
  defaultPortfolioId,
  onSuccess,
}) {
  const [portfolioId, setPortfolioId] = useState(defaultPortfolioId ? String(defaultPortfolioId) : '');
  const [accounts, setAccounts] = useState([]);
  const [transfers, setTransfers] = useState([]);
  const [bankAccountId, setBankAccountId] = useState('');
  const [date, setDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [amount, setAmount] = useState('');
  const [note, setNote] = useState('');
  const [deposits, setDeposits] = useState([]);
  const [existingDepositId, setExistingDepositId] = useState('');
  const [error, setError] = useState('');
  const [shortfall, setShortfall] = useState(null);
  const [futureImpact, setFutureImpact] = useState(null);
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const attemptRef = useRef({ signature: '', key: '' });

  useEffect(() => {
    if (!open) return undefined;
    setPortfolioId(defaultPortfolioId ? String(defaultPortfolioId) : '');
    setExistingDepositId('');
    setError('');
    setShortfall(null);
    setFutureImpact(null);
    setLoading(true);
    let cancelled = false;
    Promise.all([fetchBankAccounts(), fetchBrokerSavingsTransfers()])
      .then(([accountRows, transferPage]) => {
        if (cancelled) return;
        setAccounts(Array.isArray(accountRows) ? accountRows : []);
        setTransfers(Array.isArray(transferPage?.items) ? transferPage.items : []);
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
  }, [open, defaultPortfolioId]);

  useEffect(() => {
    if (!open || !bankAccountId) {
      setDeposits([]);
      setExistingDepositId('');
      return undefined;
    }
    let cancelled = false;
    listUnlinkedSavingsDeposits(bankAccountId)
      .then((page) => {
        if (cancelled) return;
        const rows = Array.isArray(page?.rows) ? page.rows.filter((row) => row.posted) : [];
        setDeposits(rows);
        setExistingDepositId((current) =>
          rows.some((row) => String(row.observation_id) === String(current)) ? current : ''
        );
      })
      .catch((err) => {
        if (cancelled) return;
        setDeposits([]);
        setExistingDepositId('');
        setError(err.message || 'Could not load savings deposits.');
      });
    return () => {
      cancelled = true;
    };
  }, [open, bankAccountId]);

  if (!open) return null;

  const selectedPortfolio =
    activePortfolios.find((portfolio) => String(portfolio.id) === String(portfolioId)) || null;
  const savingsAccounts = eligibleSavings(accounts, portfolioId);
  const selectedAccount =
    savingsAccounts.find((account) => String(account.id) === String(bankAccountId)) || null;
  const visibleTransfers = portfolioId
    ? transfers.filter((row) => String(row.portfolio_id) === String(portfolioId))
    : transfers;

  const requestKeyFor = (payload) => {
    const signature = JSON.stringify(payload);
    if (attemptRef.current.signature !== signature) {
      attemptRef.current = { signature, key: newRequestKey() };
    }
    return attemptRef.current.key;
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    setError('');
    setShortfall(null);
    setFutureImpact(null);
    if (!portfolioId) {
      setError('Select a portfolio.');
      return;
    }
    if (!selectedAccount) {
      setError('Select a linked savings account that is already included in portfolio value.');
      return;
    }
    const parsedAmount = Number(amount);
    if (!amount || Number.isNaN(parsedAmount) || parsedAmount <= 0) {
      setError('Enter an amount greater than zero.');
      return;
    }
    const economicPayload = {
      portfolio_id: Number(portfolioId),
      bank_account_id: selectedAccount.id,
      date,
      currency: selectedAccount.currency,
      amount: parsedAmount,
      note: note || '',
      direction: 'BROKER_TO_SAVINGS',
      savings_observation_id: existingDepositId ? Number(existingDepositId) : null,
    };
    const requestKey = requestKeyFor(economicPayload);
    const requestBody = {
      ...economicPayload,
      request_key: requestKey,
    };
    if (requestBody.savings_observation_id == null) {
      delete requestBody.savings_observation_id;
    }
    setSubmitting(true);
    try {
      const response = await createBrokerSavingsTransfer(requestBody);
      attemptRef.current = { signature: '', key: '' };
      const page = await fetchBrokerSavingsTransfers(
        portfolioId ? { portfolio_id: portfolioId } : {}
      );
      setTransfers(Array.isArray(page?.items) ? page.items : []);
      onSuccess(
        response?.replayed
          ? `Transfer ${response.identity} was already recorded.`
          : `Transfer ${response.identity} recorded.`
      );
      onClose();
    } catch (err) {
      if (err instanceof CashApiError && err.required != null) {
        setError('Insufficient broker cash for this transfer.');
        setShortfall({
          required: err.required,
          available: err.available,
          shortfall: err.shortfall,
          currency: err.currency,
        });
      } else if (err?.earliest_negative_date) {
        setError(err.detail || err.message);
        setFutureImpact({
          detail: err.detail || err.message,
          currency: err.currency,
          earliest_negative_date: err.earliest_negative_date,
          lowest_balance: err.lowest_balance,
          affected_entries: err.affected_entries,
        });
      } else {
        setError(err.message || 'Request failed.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="modal-overlay" role="presentation" onClick={onClose}>
      <div
        className="modal-content cash-entry-modal cash-transfer-modal"
        role="dialog"
        aria-labelledby="broker-savings-transfer-title"
        onClick={(event) => event.stopPropagation()}
      >
        <h3 id="broker-savings-transfer-title">Move broker cash to savings</h3>
        <p className="cash-transfer-modal__intro">
          Records one internal transfer. Broker cash and the linked savings account both use the
          date you enter, in that account&apos;s currency. That date must be today or earlier. This
          does not link an account, change inclusion, or convert currency. Savings cash still
          cannot buy securities.
        </p>
        <form onSubmit={handleSubmit}>
          {requirePortfolioPick ? (
            <div className="form-group">
              <label htmlFor="broker-savings-portfolio">Portfolio</label>
              <select
                id="broker-savings-portfolio"
                value={portfolioId}
                onChange={(event) => {
                  setPortfolioId(event.target.value);
                  setBankAccountId('');
                  setExistingDepositId('');
                }}
              >
                <option value="">Select portfolio…</option>
                {activePortfolios.map((portfolio) => (
                  <option key={portfolio.id} value={String(portfolio.id)}>
                    {portfolio.name}
                  </option>
                ))}
              </select>
            </div>
          ) : (
            <p>
              Portfolio: <strong>{selectedPortfolio?.name || 'Selected portfolio'}</strong>
            </p>
          )}
          <div className="form-group">
            <label htmlFor="broker-savings-account">Savings account</label>
            <select
              id="broker-savings-account"
              value={bankAccountId}
              onChange={(event) => {
                setBankAccountId(event.target.value);
                setExistingDepositId('');
              }}
              disabled={!portfolioId || loading}
            >
              <option value="">Select savings account…</option>
              {savingsAccounts.map((account) => (
                <option key={account.id} value={String(account.id)}>
                  {account.name} ({account.currency})
                </option>
              ))}
            </select>
          </div>
          {!loading && portfolioId && savingsAccounts.length === 0 ? (
            <p className="cash-transfer-modal__hint">
              No linked, active savings account is included in this portfolio&apos;s value. Link
              and include the account in Settings before moving cash. This form will not do that
              for you.
            </p>
          ) : null}
          <div className="form-group">
            <label htmlFor="broker-savings-date">Date</label>
            <input
              id="broker-savings-date"
              type="date"
              value={date}
              onChange={(event) => setDate(event.target.value)}
              required
            />
          </div>
          <div className="form-group">
            <label htmlFor="broker-savings-amount">Amount</label>
            <input
              id="broker-savings-amount"
              type="number"
              min="0"
              step="0.0001"
              value={amount}
              onChange={(event) => setAmount(event.target.value)}
              required
            />
            {selectedAccount ? (
              <p className="cash-transfer-modal__hint">Currency: {selectedAccount.currency}</p>
            ) : null}
          </div>
          {deposits.length > 0 ? (
            <div className="form-group">
              <label htmlFor="broker-savings-existing-deposit">Existing savings deposit</label>
              <select
                id="broker-savings-existing-deposit"
                value={existingDepositId}
                onChange={(event) => setExistingDepositId(event.target.value)}
              >
                <option value="">Record a new savings credit</option>
                {deposits.map((row) => (
                  <option key={row.observation_id} value={String(row.observation_id)}>
                    {row.date} {row.statement_type} {row.amount} {row.currency}
                  </option>
                ))}
              </select>
              <p className="cash-transfer-modal__hint">
                Choose a deposit only when that credit is already on this account. That choice
                does not post another savings credit. Leave it unset to record a new one.
              </p>
            </div>
          ) : null}
          <div className="form-group">
            <label htmlFor="broker-savings-note">Note</label>
            <input
              id="broker-savings-note"
              type="text"
              value={note}
              onChange={(event) => setNote(event.target.value)}
            />
          </div>
          {error ? <p role="alert">{error}</p> : null}
          <CashShortfallDisplay shortfall={shortfall} />
          <CashFutureImpactDisplay impact={futureImpact} />
          <div className="modal-actions">
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={submitting}>
              {submitting ? 'Saving…' : 'Record transfer'}
            </Button>
          </div>
        </form>
        <h4>Recorded transfers</h4>
        {visibleTransfers.length === 0 ? (
          <p>No broker-to-savings transfers recorded for this view.</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Date</th>
                <th>Amount</th>
                <th>Savings</th>
                <th>Identity</th>
              </tr>
            </thead>
            <tbody>
              {visibleTransfers.map((row) => (
                <tr key={row.identity}>
                  <td>{row.date}</td>
                  <td>
                    <CurrencyValue value={row.amount} currency={row.currency} />
                  </td>
                  <td>{row.bank_account_name}</td>
                  <td>{row.identity}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
