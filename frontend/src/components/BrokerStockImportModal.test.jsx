import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import BrokerStockImportModal from './BrokerStockImportModal';

vi.mock('../api', () => ({
  previewBrokerStockImport: vi.fn(),
  applyBrokerStockImport: vi.fn(),
  listUnmatchedBrokerTransfers: vi.fn(),
  linkBrokerTransferComponents: vi.fn(),
}));

import {
  applyBrokerStockImport,
  linkBrokerTransferComponents,
  listUnmatchedBrokerTransfers,
  previewBrokerStockImport,
} from '../api';

const postedTransfers = [
  {
    id: 8,
    portfolio_id: 3,
    account: 'Scalablefolio',
    date: '2026-03-08',
    provider_reference: 'R-OUT',
    component_role: 'TRANSFER_OUT',
    amount: '-40.0000',
    currency: 'EUR',
  },
  {
    id: 11,
    portfolio_id: 4,
    account: 'Later Broker',
    date: '2026-04-02',
    provider_reference: 'R-IN',
    component_role: 'TRANSFER_IN',
    amount: '40.0000',
    currency: 'EUR',
  },
];

const previewBody = {
  proposal_id: 9,
  revision: 1,
  portfolio_id: 3,
  posted: false,
  can_apply: false,
  file_errors: [],
  rows: [
    {
      source_row: 2,
      provider_reference: 'R-BUY',
      isin: 'DE000TEST001',
      description: 'Example AG',
      mapping: { state: 'unresolved', asset_symbol: null, candidates: [] },
      outcome: 'rejected',
      reason: 'ISIN has no verified listing.',
      blocks_apply: true,
      expected_units: '10',
      expected_cash: '-100.50',
      currency: 'EUR',
    },
  ],
};

describe('BrokerStockImportModal', () => {
  beforeEach(() => {
    previewBrokerStockImport.mockReset();
    applyBrokerStockImport.mockReset();
    listUnmatchedBrokerTransfers.mockReset();
    linkBrokerTransferComponents.mockReset();
    listUnmatchedBrokerTransfers.mockResolvedValue({ rows: [] });
  });

  it('asks for one portfolio and does not preview', () => {
    render(
      <BrokerStockImportModal open portfolioId={null} portfolioName="" onClose={vi.fn()} />
    );
    expect(screen.getByRole('dialog')).toHaveTextContent('Select one portfolio');
    expect(screen.getByRole('dialog')).toHaveTextContent(/positive fee refund increases broker cash once/i);
    expect(screen.getByRole('dialog')).toHaveTextContent(/not a deposit/i);
    expect(screen.getByRole('dialog')).toHaveTextContent(/tax release/i);
    expect(previewBrokerStockImport).not.toHaveBeenCalled();
    expect(applyBrokerStockImport).not.toHaveBeenCalled();
    expect(listUnmatchedBrokerTransfers).not.toHaveBeenCalled();
    expect(linkBrokerTransferComponents).not.toHaveBeenCalled();
  });

  it('previews without applying, then sends the selected listing and applies once', async () => {
    previewBrokerStockImport
      .mockResolvedValueOnce(previewBody)
      .mockResolvedValueOnce({
        ...previewBody,
        can_apply: true,
        rows: [
          {
            ...previewBody.rows[0],
            outcome: 'new',
            blocks_apply: false,
            reason: '',
            mapping: { state: 'mapped', asset_symbol: 'SAP.DE', candidates: [] },
          },
        ],
      });
    applyBrokerStockImport.mockResolvedValue({
      proposal_id: 9,
      replayed: false,
      posted: true,
      created_transaction_ids: [4],
    });
    const onApplied = vi.fn();
    render(
      <BrokerStockImportModal
        open
        portfolioId={3}
        portfolioName="Scalablefolio"
        onClose={vi.fn()}
        onApplied={onApplied}
      />
    );

    const file = new File(['date;status\n'], 'trades.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByLabelText('Broker trade file'), { target: { files: [file] } });
    expect(await screen.findByText('rejected')).toBeInTheDocument();
    expect(screen.getByText('-100.50 EUR')).toBeInTheDocument();
    expect(applyBrokerStockImport).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();

    fireEvent.change(screen.getByLabelText('Listing symbol for DE000TEST001'), {
      target: { value: 'sap.de' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Update preview' }));
    await waitFor(() => expect(previewBrokerStockImport).toHaveBeenCalledTimes(2));
    expect(previewBrokerStockImport.mock.calls[1][2]).toEqual([
      { isin: 'DE000TEST001', asset_symbol: 'SAP.DE' },
    ]);
    expect(await screen.findByText('new')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    await waitFor(() => expect(applyBrokerStockImport).toHaveBeenCalledTimes(1));
    expect(applyBrokerStockImport).toHaveBeenCalledWith({
      proposalId: 9,
      portfolioId: 3,
      revision: 1,
    });
    expect(onApplied).toHaveBeenCalled();
  });

  it('keeps apply disabled when a dividend row blocks the file', async () => {
    previewBrokerStockImport.mockResolvedValue({
      ...previewBody,
      can_apply: false,
      rows: [
        {
          ...previewBody.rows[0],
          outcome: 'rejected',
          reason: 'Unsupported action.',
          mapping: { state: 'not_required', asset_symbol: null },
        },
      ],
    });
    render(
      <BrokerStockImportModal open portfolioId={3} portfolioName="Scalablefolio" onClose={vi.fn()} />
    );
    const file = new File(['x'], 'trades.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByLabelText('Broker trade file'), { target: { files: [file] } });
    expect(await screen.findByText('Unsupported action.')).toBeInTheDocument();
    expect(applyBrokerStockImport).not.toHaveBeenCalled();
  });

  it('shows an unmatched transfer as reviewable and does not apply it', async () => {
    previewBrokerStockImport.mockResolvedValue({
      proposal_id: 4,
      revision: 1,
      portfolio_id: 3,
      posted: false,
      can_apply: true,
      file_errors: [],
      rows: [
        {
          source_row: 2,
          provider_reference: 'R-OUT',
          isin: '',
          description: 'To savings',
          mapping: { state: 'not_required', asset_symbol: null },
          outcome: 'unmatched',
          reason: 'Unmatched transfer is kept for review. It is not an external deposit or withdrawal.',
          blocks_apply: false,
          expected_units: null,
          expected_cash: '-40.00',
          currency: 'EUR',
        },
      ],
    });
    render(
      <BrokerStockImportModal open portfolioId={3} portfolioName="Scalablefolio" onClose={vi.fn()} />
    );
    const file = new File(['x'], 'cash.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByLabelText('Broker trade file'), { target: { files: [file] } });
    expect(await screen.findByText('unmatched')).toBeInTheDocument();
    expect(screen.getByText(/Linking a counterpart does not add cash/)).toBeInTheDocument();
    expect(applyBrokerStockImport).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Apply' })).toBeEnabled();
    expect(screen.getByLabelText('Transfer out').options).toHaveLength(1);
    expect(linkBrokerTransferComponents).not.toHaveBeenCalled();
  });

  it('links an explicit out and in from a prior apply, then refreshes', async () => {
    listUnmatchedBrokerTransfers
      .mockResolvedValueOnce({ rows: postedTransfers })
      .mockResolvedValueOnce({ rows: [] });
    linkBrokerTransferComponents.mockResolvedValue({
      link_id: 5,
      replayed: false,
      posted: false,
      created_ledger_entry_ids: [],
    });
    render(
      <BrokerStockImportModal open portfolioId={3} portfolioName="Scalablefolio" onClose={vi.fn()} />
    );

    expect(await screen.findByRole('option', { name: /Later Broker 2026-04-02 R-IN 40.0000 EUR 11/ })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /Scalablefolio 2026-03-08 R-OUT -40.0000 EUR 8/ })).toBeInTheDocument();
    expect(screen.getByLabelText('Transfer out')).toHaveValue('');
    expect(screen.getByLabelText('Transfer in')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Link transfers' })).toBeDisabled();
    expect(linkBrokerTransferComponents).not.toHaveBeenCalled();
    expect(applyBrokerStockImport).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText('Transfer out'), { target: { value: '8' } });
    fireEvent.change(screen.getByLabelText('Transfer in'), { target: { value: '11' } });
    fireEvent.click(screen.getByRole('button', { name: 'Link transfers' }));

    await waitFor(() => expect(linkBrokerTransferComponents).toHaveBeenCalledTimes(1));
    expect(linkBrokerTransferComponents).toHaveBeenCalledWith({
      outgoingComponentId: 8,
      incomingComponentId: 11,
    });
    expect(await screen.findByRole('status')).toHaveTextContent('Transfer link recorded. No cash was added.');
    await waitFor(() => expect(listUnmatchedBrokerTransfers).toHaveBeenCalledTimes(2));
    expect(screen.getByLabelText('Transfer out').options).toHaveLength(1);
    expect(applyBrokerStockImport).not.toHaveBeenCalled();
  });

  it('reports a replay and a link failure without applying the preview', async () => {
    listUnmatchedBrokerTransfers.mockResolvedValue({ rows: postedTransfers });
    linkBrokerTransferComponents.mockResolvedValueOnce({
      link_id: 5,
      replayed: true,
      posted: false,
      created_ledger_entry_ids: [],
    });
    render(
      <BrokerStockImportModal open portfolioId={3} portfolioName="Scalablefolio" onClose={vi.fn()} />
    );
    expect(await screen.findByRole('option', { name: /R-OUT/ })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Transfer out'), { target: { value: '8' } });
    fireEvent.change(screen.getByLabelText('Transfer in'), { target: { value: '11' } });
    fireEvent.click(screen.getByRole('button', { name: 'Link transfers' }));
    expect(await screen.findByRole('status')).toHaveTextContent('already recorded');
    await waitFor(() => expect(listUnmatchedBrokerTransfers.mock.calls.length).toBeGreaterThan(1));

    linkBrokerTransferComponents.mockRejectedValueOnce(
      new Error('The two movements are not the same currency and amount. No cash was created.')
    );
    fireEvent.change(screen.getByLabelText('Transfer out'), { target: { value: '8' } });
    fireEvent.change(screen.getByLabelText('Transfer in'), { target: { value: '11' } });
    fireEvent.click(screen.getByRole('button', { name: 'Link transfers' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No cash was created.');
    expect(applyBrokerStockImport).not.toHaveBeenCalled();
  });

  it('shows a load failure and does not invent a link', async () => {
    listUnmatchedBrokerTransfers.mockRejectedValueOnce(new Error('Posted transfers could not be loaded'));
    render(
      <BrokerStockImportModal open portfolioId={3} portfolioName="Scalablefolio" onClose={vi.fn()} />
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('Posted transfers could not be loaded');
    expect(linkBrokerTransferComponents).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Link transfers' })).toBeDisabled();
  });

  it('leaves the migration receipt empty until the user chooses one', async () => {
    previewBrokerStockImport
      .mockResolvedValueOnce({
        ...previewBody,
        can_apply: false,
        rows: [
          {
            source_row: 2,
            source_action: 'migration_delivery',
            provider_reference: 'R-OUT',
            isin: 'DE000TEST001',
            description: 'Out',
            mapping: { state: 'mapped', asset_symbol: 'SAP.DE' },
            outcome: 'ambiguous',
            reason: 'Choose the matching delivery or receipt.',
            blocks_apply: true,
            needs_migration_choice: true,
            expected_units: '-10',
            expected_cash: '0',
            currency: 'EUR',
          },
          {
            source_row: 3,
            source_action: 'migration_receipt',
            provider_reference: 'R-IN',
            isin: 'DE000TEST002',
            description: 'In',
            mapping: { state: 'mapped', asset_symbol: 'NEW.DE' },
            outcome: 'ambiguous',
            reason: 'Choose the matching delivery or receipt.',
            blocks_apply: true,
            needs_migration_choice: true,
            expected_units: '10',
            expected_cash: '0',
            currency: 'EUR',
          },
        ],
      })
      .mockResolvedValueOnce({ ...previewBody, can_apply: true, rows: [] });
    render(
      <BrokerStockImportModal open portfolioId={3} portfolioName="Scalablefolio" onClose={vi.fn()} />
    );
    const file = new File(['x'], 'migration.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByLabelText('Broker trade file'), { target: { files: [file] } });
    const select = await screen.findByLabelText('Migration receipt for row 2');
    expect(select).toHaveValue('');
    expect(screen.getByRole('option', { name: 'Choose receipt' })).toBeInTheDocument();
    fireEvent.change(select, { target: { value: '3' } });
    await waitFor(() => expect(previewBrokerStockImport).toHaveBeenCalledTimes(2));
    expect(previewBrokerStockImport.mock.calls[1][3]).toEqual([
      { delivery_source_row: 2, receipt_source_row: 3 },
    ]);
    expect(applyBrokerStockImport).not.toHaveBeenCalled();
  });

  it('leaves the bond principal empty until the user chooses one', async () => {
    previewBrokerStockImport
      .mockResolvedValueOnce({
        ...previewBody,
        can_apply: false,
        rows: [
          {
            source_row: 4,
            source_action: 'retirement',
            provider_reference: 'R-RET',
            isin: 'DE000BOND0001',
            description: 'Bond',
            mapping: { state: 'mapped', asset_symbol: 'BOND.DE' },
            outcome: 'ambiguous',
            reason: 'Choose the matching retirement or principal payment.',
            blocks_apply: true,
            needs_redemption_choice: true,
            expected_units: '-10',
            expected_cash: null,
            currency: 'EUR',
          },
          {
            source_row: 5,
            source_action: 'principal_payment',
            provider_reference: 'R-PRIN',
            isin: 'DE000BOND0001',
            description: 'Bond',
            mapping: { state: 'mapped', asset_symbol: 'BOND.DE' },
            outcome: 'ambiguous',
            reason: 'Choose the matching retirement or principal payment.',
            blocks_apply: true,
            needs_redemption_choice: true,
            expected_units: null,
            expected_cash: '1000.00',
            currency: 'EUR',
          },
        ],
      })
      .mockResolvedValueOnce({ ...previewBody, can_apply: true, rows: [] });
    render(
      <BrokerStockImportModal open portfolioId={3} portfolioName="Scalablefolio" onClose={vi.fn()} />
    );
    const file = new File(['x'], 'bond.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByLabelText('Broker trade file'), { target: { files: [file] } });
    const select = await screen.findByLabelText('Principal payment for row 4');
    expect(select).toHaveValue('');
    expect(screen.getByRole('option', { name: 'Choose principal' })).toBeInTheDocument();
    fireEvent.change(select, { target: { value: '5' } });
    await waitFor(() => expect(previewBrokerStockImport).toHaveBeenCalledTimes(2));
    expect(previewBrokerStockImport.mock.calls[1][4]).toEqual([
      { retirement_source_row: 4, principal_source_row: 5 },
    ]);
    expect(applyBrokerStockImport).not.toHaveBeenCalled();
  });
});
