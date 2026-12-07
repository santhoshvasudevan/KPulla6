import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import BrokerSavingsTransferModal from './BrokerSavingsTransferModal';
import { CashApiError } from '../api';

vi.mock('../api', () => ({
  CashApiError: class CashApiError extends Error {
    constructor(message, extra = {}) {
      super(message);
      this.name = 'CashApiError';
      Object.assign(this, extra);
    }
  },
  fetchBankAccounts: vi.fn(),
  fetchBrokerSavingsTransfers: vi.fn(),
  createBrokerSavingsTransfer: vi.fn(),
  listUnlinkedSavingsDeposits: vi.fn(),
}));

import {
  createBrokerSavingsTransfer,
  fetchBankAccounts,
  fetchBrokerSavingsTransfers,
  listUnlinkedSavingsDeposits,
} from '../api';

const portfolios = [
  { id: 1, name: 'Scalablefolio', is_active: true },
  { id: 2, name: 'Other', is_active: true },
];

const accounts = [
  {
    id: 10,
    name: 'Tagesgeld',
    currency: 'EUR',
    is_active: true,
    include_in_portfolio_value: true,
    portfolio_id: 1,
  },
  {
    id: 11,
    name: 'Unlinked',
    currency: 'EUR',
    is_active: true,
    include_in_portfolio_value: true,
    portfolio_id: null,
  },
  {
    id: 12,
    name: 'Excluded',
    currency: 'EUR',
    is_active: true,
    include_in_portfolio_value: false,
    portfolio_id: 1,
  },
];

function renderModal(props = {}) {
  return render(
    <BrokerSavingsTransferModal
      open
      onClose={vi.fn()}
      onSuccess={vi.fn()}
      activePortfolios={portfolios}
      requirePortfolioPick={false}
      defaultPortfolioId={1}
      {...props}
    />
  );
}

describe('BrokerSavingsTransferModal', () => {
  beforeEach(() => {
    fetchBankAccounts.mockResolvedValue(accounts);
    fetchBrokerSavingsTransfers.mockResolvedValue({
      items: [
        {
          identity: 'broker_savings_transfer:4',
          portfolio_id: 1,
          date: '2026-06-01',
          amount: 25,
          currency: 'EUR',
          bank_account_name: 'Tagesgeld',
        },
      ],
      total: 1,
    });
    createBrokerSavingsTransfer.mockReset();
    listUnlinkedSavingsDeposits.mockReset();
    listUnlinkedSavingsDeposits.mockResolvedValue({ rows: [] });
  });

  it('offers only linked included savings and lists recorded transfers', async () => {
    renderModal();
    expect(await screen.findByRole('dialog', { name: /move broker cash to savings/i })).toBeInTheDocument();
    const options = screen.getByLabelText(/savings account/i).querySelectorAll('option');
    const labels = Array.from(options).map((option) => option.textContent);
    expect(labels.some((label) => label.includes('Tagesgeld'))).toBe(true);
    expect(labels.some((label) => label.includes('Unlinked'))).toBe(false);
    expect(labels.some((label) => label.includes('Excluded'))).toBe(false);
    expect(screen.getByText('broker_savings_transfer:4')).toBeInTheDocument();
    expect(screen.getByText('Tagesgeld')).toBeInTheDocument();
  });

  it('records one request and retries the same key until the payload changes', async () => {
    const onSuccess = vi.fn();
    createBrokerSavingsTransfer.mockRejectedValueOnce(new CashApiError('Temporary failure'));
    createBrokerSavingsTransfer.mockResolvedValueOnce({
      identity: 'broker_savings_transfer:9',
      replayed: false,
    });
    renderModal({ onSuccess });
    await screen.findByLabelText(/savings account/i);
    fireEvent.change(screen.getByLabelText(/savings account/i), { target: { value: '10' } });
    fireEvent.change(screen.getByLabelText(/^date$/i), { target: { value: '2026-06-15' } });
    fireEvent.change(screen.getByLabelText(/^amount$/i), { target: { value: '40' } });
    fireEvent.click(screen.getByRole('button', { name: /record transfer/i }));
    await waitFor(() => expect(createBrokerSavingsTransfer).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: /record transfer/i }));
    await waitFor(() => expect(createBrokerSavingsTransfer).toHaveBeenCalledTimes(2));
    const first = createBrokerSavingsTransfer.mock.calls[0][0];
    const second = createBrokerSavingsTransfer.mock.calls[1][0];
    expect(first).toMatchObject({
      portfolio_id: 1,
      bank_account_id: 10,
      date: '2026-06-15',
      currency: 'EUR',
      amount: 40,
      direction: 'BROKER_TO_SAVINGS',
    });
    expect(second.request_key).toBe(first.request_key);
    await waitFor(() =>
      expect(onSuccess).toHaveBeenCalledWith('Transfer broker_savings_transfer:9 recorded.')
    );

    createBrokerSavingsTransfer.mockResolvedValueOnce({
      identity: 'broker_savings_transfer:10',
      replayed: false,
    });
    fireEvent.change(screen.getByLabelText(/^amount$/i), { target: { value: '12' } });
    fireEvent.click(screen.getByRole('button', { name: /record transfer/i }));
    await waitFor(() => expect(createBrokerSavingsTransfer).toHaveBeenCalledTimes(3));
    expect(createBrokerSavingsTransfer.mock.calls[2][0].request_key).not.toBe(first.request_key);
    expect(createBrokerSavingsTransfer.mock.calls[2][0].amount).toBe(12);
  });

  it('does not submit all-portfolios scope without a real portfolio', async () => {
    renderModal({ requirePortfolioPick: true, defaultPortfolioId: null });
    await screen.findByLabelText(/portfolio/i);
    fireEvent.change(screen.getByLabelText(/^amount$/i), { target: { value: '40' } });
    fireEvent.click(screen.getByRole('button', { name: /record transfer/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/select a portfolio/i);
    expect(createBrokerSavingsTransfer).not.toHaveBeenCalled();
  });

  it('shows backend shortfall without calculating it', async () => {
    createBrokerSavingsTransfer.mockRejectedValueOnce(
      new CashApiError('Insufficient broker cash for this transfer.', {
        required: 40,
        available: 10,
        shortfall: 30,
        currency: 'EUR',
      })
    );
    renderModal();
    await screen.findByLabelText(/savings account/i);
    fireEvent.change(screen.getByLabelText(/savings account/i), { target: { value: '10' } });
    fireEvent.change(screen.getByLabelText(/^amount$/i), { target: { value: '40' } });
    fireEvent.click(screen.getByRole('button', { name: /record transfer/i }));
    expect(await screen.findByText(/shortfall/i)).toBeInTheDocument();
    expect(screen.getByText(/insufficient broker cash/i)).toBeInTheDocument();
  });

  it('shows the API error when the transfer date is after today', async () => {
    createBrokerSavingsTransfer.mockRejectedValueOnce(
      new CashApiError(
        'Transfer date cannot be after today. A future date would credit savings in Current Value before the matching broker debit counts. Use today or an earlier date.'
      )
    );
    renderModal();
    await screen.findByLabelText(/savings account/i);
    fireEvent.change(screen.getByLabelText(/savings account/i), { target: { value: '10' } });
    fireEvent.change(screen.getByLabelText(/^date$/i), { target: { value: '2099-01-01' } });
    fireEvent.change(screen.getByLabelText(/^amount$/i), { target: { value: '40' } });
    fireEvent.click(screen.getByRole('button', { name: /record transfer/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/cannot be after today/i);
    expect(createBrokerSavingsTransfer).toHaveBeenCalledTimes(1);
  });

  it('sends an explicitly chosen posted deposit and does not select one by itself', async () => {
    listUnlinkedSavingsDeposits.mockResolvedValue({
      rows: [
        {
          observation_id: 21,
          date: '2026-06-10',
          amount: '40.0000',
          currency: 'EUR',
          statement_type: 'Deposit',
          posted: true,
        },
        {
          observation_id: 22,
          date: '2026-06-11',
          amount: '5.0000',
          currency: 'EUR',
          statement_type: 'Deposit',
          posted: false,
        },
      ],
    });
    createBrokerSavingsTransfer.mockResolvedValue({
      identity: 'broker_savings_transfer:11',
      replayed: false,
      savings_credit: 'existing_statement_deposit',
    });
    renderModal();
    await screen.findByLabelText(/savings account/i);
    fireEvent.change(screen.getByLabelText(/savings account/i), { target: { value: '10' } });
    fireEvent.change(screen.getByLabelText(/^amount$/i), { target: { value: '40' } });
    const choice = await screen.findByLabelText(/existing savings deposit/i);
    expect(choice).toHaveValue('');
    expect(screen.getByRole('option', { name: /record a new savings credit/i })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /2026-06-11/i })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /record transfer/i }));
    await waitFor(() => expect(createBrokerSavingsTransfer).toHaveBeenCalledTimes(1));
    expect(createBrokerSavingsTransfer.mock.calls[0][0].savings_observation_id).toBeUndefined();

    fireEvent.change(choice, { target: { value: '21' } });
    fireEvent.click(screen.getByRole('button', { name: /record transfer/i }));
    await waitFor(() => expect(createBrokerSavingsTransfer).toHaveBeenCalledTimes(2));
    expect(createBrokerSavingsTransfer.mock.calls[1][0].savings_observation_id).toBe(21);
    expect(createBrokerSavingsTransfer.mock.calls[1][0].request_key).not.toBe(
      createBrokerSavingsTransfer.mock.calls[0][0].request_key
    );
  });
});
