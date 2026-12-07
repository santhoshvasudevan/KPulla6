import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import BrokerStockImportModal from './BrokerStockImportModal';

vi.mock('../api', () => ({
  previewBrokerStockImport: vi.fn(),
  applyBrokerStockImport: vi.fn(),
}));

import { applyBrokerStockImport, previewBrokerStockImport } from '../api';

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
  });

  it('asks for one portfolio and does not preview', () => {
    render(
      <BrokerStockImportModal open portfolioId={null} portfolioName="" onClose={vi.fn()} />
    );
    expect(screen.getByRole('dialog')).toHaveTextContent('Select one portfolio');
    expect(previewBrokerStockImport).not.toHaveBeenCalled();
    expect(applyBrokerStockImport).not.toHaveBeenCalled();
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
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
    expect(applyBrokerStockImport).not.toHaveBeenCalled();
  });
});
