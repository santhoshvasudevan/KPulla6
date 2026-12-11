import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import StatementCorrectionModal from './StatementCorrectionModal';

vi.mock('../api', () => ({
  fetchStatementCorrectionCandidates: vi.fn(),
  previewStatementCorrection: vi.fn(),
  applyStatementCorrection: vi.fn(),
}));

import {
  applyStatementCorrection,
  fetchStatementCorrectionCandidates,
  previewStatementCorrection,
} from '../api';

const candidates = {
  portfolio_id: 7,
  estimates: [
    {
      role: 'estimate',
      account: 'broker',
      id: 4,
      label: '2024-01-01 · broker · 1000.0000 EUR · id 4',
    },
  ],
  posted_sources: [
    {
      role: 'posted_source',
      account: 'broker',
      id: 12,
      label: '2024-03-01 · broker · 1000.0000 EUR · ref R-DEP · id 12',
      reuse_proposal_id: null,
    },
    {
      role: 'posted_source',
      account: 'broker',
      id: 99,
      label: '2024-03-01 · broker · 1000.0000 EUR · ref R-USED · id 99',
      reuse_proposal_id: 8,
    },
  ],
  retained_sources: [
    {
      role: 'retained_source',
      id: 15,
      label: '2024-03-15 · broker · 50.0000 EUR · ref R-KEEP · id 15',
    },
  ],
  investments: [
    {
      role: 'investment',
      id: 9,
      label: '2024-01-02 · BUY SAP.DE · 10.00000000 · id 9',
    },
  ],
  investment_sources: [
    {
      role: 'investment_source',
      id: 14,
      label: '2024-03-02 · BUY SAP.DE · 8.00000000 · ref R-BUY · id 14',
    },
  ],
};

const previewBody = {
  proposal_id: 41,
  revision: 3,
  portfolio_id: 7,
  posted: false,
  can_apply: true,
  file_errors: [],
  rows: [
    {
      row: 1,
      effect: 'supersession',
      mechanism: 'reversal',
      reason: 'Replace the January estimate',
      source: { identity: 'broker component 12 reference R-DEP row 2 role CASH_DEPOSIT' },
      before: { estimated: { date: '2024-01-01' } },
      after: { reversal_date: '2024-01-01', estimated_effective: false },
      cash_effects: [
        {
          date: '2024-01-01',
          amount: '-1000.0000',
          label: 'Estimated deposit stops being effective on its own date',
        },
      ],
      quantity_effects: [],
    },
    {
      row: 2,
      effect: 'edit',
      mechanism: 'settlement_sync',
      reason: 'Replace the January estimate',
      source: { identity: 'broker component 14 reference R-BUY' },
      before: { date: '2024-01-02' },
      after: { date: '2024-03-02' },
      cash_effects: [],
      quantity_effects: [
        { symbol: 'SAP.DE', date: '2024-03-02', before_quantity: '0', after_quantity: '8.00000000' },
      ],
    },
    {
      row: 3,
      effect: 'addition',
      mechanism: 'source_post',
      reason: 'Replace the January estimate',
      source: { identity: 'broker component 15 reference R-KEEP' },
      before: { posted: false },
      after: { date: '2024-03-15' },
      cash_effects: [{ date: '2024-03-15', amount: '50.0000', label: 'Retained source deposit becomes effective' }],
      quantity_effects: [],
    },
  ],
};

function choose(label, option) {
  fireEvent.change(screen.getByLabelText(label), { target: { value: option } });
}

describe('StatementCorrectionModal', () => {
  beforeEach(() => {
    fetchStatementCorrectionCandidates.mockReset();
    previewStatementCorrection.mockReset();
    applyStatementCorrection.mockReset();
    fetchStatementCorrectionCandidates.mockResolvedValue(candidates);
  });

  it('starts empty, then previews the records the user chooses and applies that revision', async () => {
    previewStatementCorrection.mockResolvedValue(previewBody);
    applyStatementCorrection.mockResolvedValue({ replayed: false, posted: true });
    render(
      <StatementCorrectionModal open portfolioId={7} portfolioName="Scalablefolio" onClose={vi.fn()} />
    );

    expect(await screen.findByRole('option', { name: 'Choose an estimated deposit' })).toBeInTheDocument();
    expect(screen.getByLabelText('Estimated record')).toHaveValue('');
    expect(screen.getByLabelText('Source record')).toHaveValue('');
    expect(screen.queryByRole('spinbutton')).not.toBeInTheDocument();
    expect(screen.getByRole('option', { name: /already used by correction 8/ })).toBeDisabled();
    expect(fetchStatementCorrectionCandidates).toHaveBeenCalledWith(7);

    fireEvent.change(screen.getByLabelText('Reason'), {
      target: { value: 'Replace the January estimate' },
    });
    choose('Estimated record', '4');
    choose('Source record', '12');
    fireEvent.click(screen.getByRole('button', { name: 'Add correction row' }));
    fireEvent.change(screen.getAllByLabelText('Correction')[1], {
      target: { value: 'correct_investment' },
    });
    choose('Trade', '9');
    fireEvent.change(screen.getAllByLabelText('Source record')[1], { target: { value: '14' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add correction row' }));
    fireEvent.change(screen.getAllByLabelText('Correction')[2], {
      target: { value: 'post_retained_source' },
    });
    fireEvent.change(screen.getAllByLabelText('Source record')[2], { target: { value: '15' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview correction' }));

    await waitFor(() => {
      expect(previewStatementCorrection).toHaveBeenCalledWith({
        portfolioId: 7,
        reason: 'Replace the January estimate',
        rows: [
          {
            action: 'replace_estimated_funding',
            estimated_account: 'broker',
            estimated_id: 4,
            source_kind: 'broker_component',
            source_id: 12,
          },
          {
            action: 'correct_investment',
            transaction_id: 9,
            source_kind: 'broker_component',
            source_id: 14,
          },
          {
            action: 'post_retained_source',
            source_kind: 'broker_component',
            source_id: 15,
          },
        ],
      });
    });
    expect(screen.getByRole('table', { name: 'Correction report' })).toHaveTextContent(
      'Supersession by reversal'
    );
    expect(screen.getByRole('table', { name: 'Correction report' })).toHaveTextContent('Edit');
    expect(screen.getByRole('table', { name: 'Correction report' })).toHaveTextContent('Addition');
    expect(screen.getByRole('table', { name: 'Correction report' })).toHaveTextContent('R-DEP');
    expect(screen.getByRole('table', { name: 'Correction report' })).toHaveTextContent('2024-01-01');
    expect(screen.getByRole('table', { name: 'Correction report' })).toHaveTextContent(
      'Estimated deposit stops being effective on its own date'
    );

    fireEvent.click(screen.getByRole('button', { name: 'Apply correction' }));
    await waitFor(() => {
      expect(applyStatementCorrection).toHaveBeenCalledWith({
        proposalId: 41,
        portfolioId: 7,
        revision: 3,
      });
    });
    expect(screen.getByText('Correction applied.')).toBeInTheDocument();
  });

  it('shows a row reason and does not apply a blocked preview', async () => {
    previewStatementCorrection.mockResolvedValue({
      proposal_id: 42,
      revision: 1,
      can_apply: false,
      file_errors: [],
      rows: [
        {
          row: 1,
          effect: 'rejected',
          reason: 'Protected settlement and transfer rows are not edited directly.',
          source: {},
          before: {},
          after: {},
          cash_effects: [],
          quantity_effects: [],
        },
      ],
    });
    render(
      <StatementCorrectionModal open portfolioId={7} portfolioName="Scalablefolio" onClose={vi.fn()} />
    );
    expect(await screen.findByLabelText('Estimated record')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'Try a settlement' } });
    choose('Estimated record', '4');
    choose('Source record', '12');
    fireEvent.click(screen.getByRole('button', { name: 'Preview correction' }));
    expect(await screen.findByText(/Protected settlement/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Apply correction' })).toBeDisabled();
    expect(applyStatementCorrection).not.toHaveBeenCalled();
  });

  it('asks for one portfolio and does not load records', () => {
    render(<StatementCorrectionModal open portfolioId={null} portfolioName="" onClose={vi.fn()} />);
    expect(screen.getByRole('dialog')).toHaveTextContent('Select one portfolio');
    expect(previewStatementCorrection).not.toHaveBeenCalled();
    expect(fetchStatementCorrectionCandidates).not.toHaveBeenCalled();
  });
});
