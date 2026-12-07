import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import SavingsStatementImportModal from './SavingsStatementImportModal';

vi.mock('../api', () => ({
  fetchBankAccounts: vi.fn(),
  previewSavingsStatementImport: vi.fn(),
  applySavingsStatementImport: vi.fn(),
  listUnlinkedSavingsDeposits: vi.fn(),
  linkSavingsStatementBrokerTransfer: vi.fn(),
  TransactionApiError: class TransactionApiError extends Error {},
}));

import {
  applySavingsStatementImport,
  fetchBankAccounts,
  linkSavingsStatementBrokerTransfer,
  listUnlinkedSavingsDeposits,
  previewSavingsStatementImport,
} from '../api';

const accounts = [
  { id: 4, name: 'Tagesgeld', currency: 'EUR', is_active: true },
  { id: 5, name: 'Closed', currency: 'EUR', is_active: false },
];

describe('SavingsStatementImportModal', () => {
  beforeEach(() => {
    fetchBankAccounts.mockReset();
    previewSavingsStatementImport.mockReset();
    applySavingsStatementImport.mockReset();
    listUnlinkedSavingsDeposits.mockReset();
    linkSavingsStatementBrokerTransfer.mockReset();
    fetchBankAccounts.mockResolvedValue(accounts);
    listUnlinkedSavingsDeposits.mockResolvedValue({ rows: [] });
  });

  async function openReady() {
    render(<SavingsStatementImportModal open onClose={vi.fn()} onSuccess={vi.fn()} />);
    await screen.findByRole('option', { name: 'Tagesgeld (EUR)' });
    fireEvent.change(screen.getByLabelText('Savings account'), { target: { value: '4' } });
    const file = new File(['type,date,amount\n'], 'statement.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByLabelText('Statement file'), { target: { files: [file] } });
    return file;
  }

  it('reviews a file without applying and does not preselect a choice', async () => {
    previewSavingsStatementImport.mockResolvedValue({
      proposal_id: 9,
      revision: 1,
      currency: 'EUR',
      posted: false,
      can_apply: false,
      file_errors: [],
      rows: [
        {
          source_row: 2,
          statement_type: 'Deposit',
          date: '2026-01-15',
          amount: '10.0000',
          currency: 'EUR',
          outcome: 'ambiguous',
          reason: 'Choose an occurrence.',
          needs_occurrence_choice: true,
          needs_broker_choice: true,
          broker_candidates: [
            {
              kind: 'broker_savings_transfer',
              id: 3,
              date: '2026-01-10',
              amount: '10.0000',
              currency: 'EUR',
            },
          ],
        },
      ],
    });
    await openReady();
    fireEvent.click(screen.getByRole('button', { name: 'Review' }));
    expect(await screen.findByText('Choose an occurrence.')).toBeInTheDocument();
    expect(applySavingsStatementImport).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Occurrence for row 2')).toHaveValue('');
    expect(screen.getByLabelText('Broker transfer for row 2')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
  });

  it('sends the explicit occurrence and broker choice on the next review', async () => {
    previewSavingsStatementImport
      .mockResolvedValueOnce({
        proposal_id: 9,
        revision: 1,
        can_apply: false,
        file_errors: [],
        rows: [
          {
            source_row: 2,
            statement_type: 'Deposit',
            date: '2026-01-15',
            amount: '10.0000',
            currency: 'EUR',
            outcome: 'ambiguous',
            needs_occurrence_choice: true,
            needs_broker_choice: false,
            broker_candidates: [],
          },
        ],
      })
      .mockResolvedValueOnce({
        proposal_id: 10,
        revision: 1,
        can_apply: true,
        file_errors: [],
        rows: [
          {
            source_row: 2,
            statement_type: 'Deposit',
            date: '2026-01-15',
            amount: '10.0000',
            currency: 'EUR',
            outcome: 'new',
            needs_occurrence_choice: false,
            needs_broker_choice: false,
            broker_candidates: [],
          },
        ],
      });
    const file = await openReady();
    fireEvent.click(screen.getByRole('button', { name: 'Review' }));
    await screen.findByLabelText('Occurrence for row 2');
    fireEvent.change(screen.getByLabelText('Occurrence for row 2'), { target: { value: 'new' } });
    fireEvent.click(screen.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(previewSavingsStatementImport).toHaveBeenCalledTimes(2));
    expect(previewSavingsStatementImport).toHaveBeenLastCalledWith(file, 4, 'EUR', [
      { source_row: 2, occurrence: 'new' },
    ]);
    expect(applySavingsStatementImport).not.toHaveBeenCalled();
  });

  it('applies the reviewed proposal and reports a failure without posting locally', async () => {
    const onSuccess = vi.fn();
    previewSavingsStatementImport.mockResolvedValue({
      proposal_id: 11,
      revision: 2,
      can_apply: true,
      file_errors: [],
      rows: [
        {
          source_row: 2,
          statement_type: 'Interest',
          date: '2026-01-16',
          amount: '1.2500',
          currency: 'EUR',
          outcome: 'new',
          needs_occurrence_choice: false,
          needs_broker_choice: false,
          broker_candidates: [],
        },
      ],
    });
    applySavingsStatementImport.mockResolvedValueOnce({ posted: true, replayed: false });
    render(<SavingsStatementImportModal open onClose={vi.fn()} onSuccess={onSuccess} />);
    await screen.findByRole('option', { name: 'Tagesgeld (EUR)' });
    fireEvent.change(screen.getByLabelText('Savings account'), { target: { value: '4' } });
    fireEvent.change(screen.getByLabelText('Statement file'), {
      target: { files: [new File(['interest'], 'statement.csv', { type: 'text/csv' })] },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Review' }));
    await screen.findByText('Interest');
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    await waitFor(() =>
      expect(applySavingsStatementImport).toHaveBeenCalledWith({
        proposalId: 11,
        bankAccountId: 4,
        currency: 'EUR',
        revision: 2,
      })
    );
    await waitFor(() => expect(onSuccess).toHaveBeenCalled());
  });

  it('shows the apply failure and does not report success', async () => {
    const onSuccess = vi.fn();
    previewSavingsStatementImport.mockResolvedValue({
      proposal_id: 12,
      revision: 1,
      can_apply: true,
      file_errors: [],
      rows: [
        {
          source_row: 2,
          statement_type: 'Deposit',
          date: '2026-02-02',
          amount: '7.0000',
          currency: 'EUR',
          outcome: 'new',
          needs_occurrence_choice: false,
          needs_broker_choice: false,
          broker_candidates: [],
        },
      ],
    });
    applySavingsStatementImport.mockRejectedValueOnce(new Error('Preview is stale.'));
    render(<SavingsStatementImportModal open onClose={vi.fn()} onSuccess={onSuccess} />);
    await screen.findByRole('option', { name: 'Tagesgeld (EUR)' });
    fireEvent.change(screen.getByLabelText('Savings account'), { target: { value: '4' } });
    fireEvent.change(screen.getByLabelText('Statement file'), {
      target: { files: [new File(['deposit'], 'statement.csv', { type: 'text/csv' })] },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Apply' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Preview is stale.');
    expect(onSuccess).not.toHaveBeenCalled();
  });

  it('links one applied deposit to one chosen transfer and posts no import', async () => {
    const onSuccess = vi.fn();
    listUnlinkedSavingsDeposits.mockResolvedValue({
      rows: [
        {
          observation_id: 21,
          date: '2026-02-02',
          statement_type: 'Deposit',
          amount: '7.0000',
          currency: 'EUR',
          broker_candidates: [
            {
              kind: 'broker_ledger_entry',
              id: 44,
              date: '2026-02-03',
              amount: '7.0000',
              currency: 'EUR',
            },
          ],
        },
      ],
    });
    linkSavingsStatementBrokerTransfer.mockResolvedValue({
      posted: false,
      replayed: false,
      created_movement_ids: [],
    });
    render(<SavingsStatementImportModal open onClose={vi.fn()} onSuccess={onSuccess} />);
    await screen.findByRole('option', { name: 'Tagesgeld (EUR)' });
    fireEvent.change(screen.getByLabelText('Savings account'), { target: { value: '4' } });
    expect(screen.getByLabelText('Applied deposit')).toHaveValue('');
    expect(screen.getByLabelText('Outgoing transfer')).toHaveValue('');
    fireEvent.change(await screen.findByLabelText('Applied deposit'), { target: { value: '21' } });
    const option = await screen.findByRole('option', { name: '2026-02-03 7.0000 EUR' });
    fireEvent.change(screen.getByLabelText('Outgoing transfer'), { target: { value: option.value } });
    fireEvent.click(screen.getByRole('button', { name: 'Link transfer' }));
    await waitFor(() =>
      expect(linkSavingsStatementBrokerTransfer).toHaveBeenCalledWith({
        observationId: 21,
        brokerLedgerEntryId: 44,
      })
    );
    expect(previewSavingsStatementImport).not.toHaveBeenCalled();
    expect(applySavingsStatementImport).not.toHaveBeenCalled();
    await waitFor(() => expect(onSuccess).toHaveBeenCalled());

    linkSavingsStatementBrokerTransfer.mockRejectedValueOnce(new Error('Already linked.'));
    fireEvent.change(screen.getByLabelText('Applied deposit'), { target: { value: '21' } });
    const again = await screen.findByRole('option', { name: '2026-02-03 7.0000 EUR' });
    fireEvent.change(screen.getByLabelText('Outgoing transfer'), { target: { value: again.value } });
    fireEvent.click(screen.getByRole('button', { name: 'Link transfer' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Already linked.');
  });
});
