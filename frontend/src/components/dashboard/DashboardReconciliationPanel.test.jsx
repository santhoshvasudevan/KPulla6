import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import DashboardReconciliationPanel from './DashboardReconciliationPanel';

const createReconciliationCheckpoint = vi.fn();
const createReconciliationEvidence = vi.fn();
const confirmReconciliationCoverage = vi.fn();
const supersedeReconciliationCheckpoint = vi.fn();

vi.mock('../../api', () => ({
  createReconciliationCheckpoint: (...args) => createReconciliationCheckpoint(...args),
  createReconciliationEvidence: (...args) => createReconciliationEvidence(...args),
  confirmReconciliationCoverage: (...args) => confirmReconciliationCoverage(...args),
  supersedeReconciliationCheckpoint: (...args) => supersedeReconciliationCheckpoint(...args),
}));

const baseReport = {
  revision: 'abc123',
  status: 'needs_review',
  coverage_since: '2026-01-01',
  warnings: ['Opening capital evidence is required before coverage can be confirmed.'],
  blockers: ['missing_opening_evidence', 'unexplained_cash_difference'],
  net_contributions: { currency: 'EUR' },
  checkpoint: {
    id: 11,
    account_kind: 'BROKER',
    currency: 'EUR',
    opening_date: '2026-01-01',
    checkpoint_date: '2026-01-31',
    opening_cash_native: 99999,
    covered_period_movements_native: 3000,
    expected_closing_native: 102999,
    closing_cash_native: 3000,
    unexplained_difference: -99999,
    evidence_reference: null,
  },
  checkpoints: [
    {
      id: 11,
      account_kind: 'BROKER',
      currency: 'EUR',
      opening_date: '2026-01-01',
      checkpoint_date: '2026-01-31',
      opening_cash_native: 99999,
      covered_period_movements_native: 3000,
      expected_closing_native: 102999,
      closing_cash_native: 3000,
      unexplained_difference: -99999,
      evidence_reference: null,
      is_active: true,
    },
  ],
  checkpoint_history: [
    {
      id: 7,
      account_kind: 'BROKER',
      currency: 'EUR',
      opening_date: '2026-01-01',
      checkpoint_date: '2026-01-31',
      opening_cash_native: 88888,
      covered_period_movements_native: 3000,
      expected_closing_native: 91888,
      closing_cash_native: 3000,
      unexplained_difference: -88888,
      superseded_at: '2026-01-20T12:00:00+00:00',
      superseded_by_id: 11,
      correction_reason: 'Earlier mistyped opening',
      is_active: false,
    },
  ],
  evidence: [],
  evidence_candidates: [
    {
      identity: 'transfer_group:9',
      label: 'Transfer A→B on 2026-03-01 (100 EUR → 100 EUR)',
    },
  ],
};

describe('DashboardReconciliationPanel', () => {
  beforeEach(() => {
    createReconciliationCheckpoint.mockReset();
    createReconciliationEvidence.mockReset();
    confirmReconciliationCoverage.mockReset();
    supersedeReconciliationCheckpoint.mockReset();
  });

  it('lists unresolved adjustments with source identity until classified', () => {
    render(
      <DashboardReconciliationPanel
        report={{
          ...baseReport,
          blockers: ['unresolved_adjustment', 'missing_checkpoint'],
          unresolved_adjustments: [
            {
              ledger: 'broker',
              id: 44,
              date: '2026-02-01',
              amount: 50,
              currency: 'EUR',
              note: 'Unknown funding provenance',
              identity: 'broker_ledger:44',
            },
          ],
        }}
        apiQuery={{ portfolioId: 1 }}
        onChanged={vi.fn()}
      />
    );

    expect(screen.getByRole('heading', { name: /Unresolved adjustments/i })).toBeInTheDocument();
    expect(screen.getByText(/broker_ledger:44/i)).toBeInTheDocument();
    expect(screen.getByText(/Unknown funding provenance/i)).toBeInTheDocument();
    expect(screen.getByText(/Blockers:.*unresolved adjustment/i)).toBeInTheDocument();
  });

  it('shows checkpoint math and rejects nonexistent transfer evidence without clearing inputs', async () => {
    createReconciliationEvidence.mockRejectedValue(
      new Error('source_identity must look like broker_ledger:<id>, bank_movement:<id>, or transfer_group:<id>')
    );

    render(
      <DashboardReconciliationPanel
        report={baseReport}
        apiQuery={{ portfolioId: 1 }}
        onChanged={vi.fn()}
      />
    );

    expect(screen.getByText('needs review')).toBeInTheDocument();
    expect(screen.getByText(/open 99999/i)).toBeInTheDocument();
    expect(screen.getByText(/unexplained -99999/i)).toBeInTheDocument();
    expect(screen.getByText(/Superseded checkpoint history/i)).toBeInTheDocument();
    expect(screen.getByText(/Earlier mistyped opening/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Classification/i), {
      target: { value: 'TRANSFER_PAIR' },
    });
    const sourceInput = screen.getByLabelText(/Source identity/i);
    fireEvent.change(sourceInput, { target: { value: 'not-a-real-ledger-row' } });
    const counterpartInput = screen.getByLabelText(/Counterpart identity/i);
    fireEvent.change(counterpartInput, { target: { value: 'transfer_group:9' } });
    fireEvent.click(screen.getByRole('button', { name: /Save evidence/i }));

    await waitFor(() => {
      expect(screen.getByText(/must look like broker_ledger/i)).toBeInTheDocument();
    });
    expect(sourceInput).toHaveValue('not-a-real-ledger-row');
    expect(counterpartInput).toHaveValue('transfer_group:9');
  });

  it('prefills correction form, keeps values after failure, and refreshes after success', async () => {
    const onChanged = vi.fn().mockResolvedValue(undefined);
    supersedeReconciliationCheckpoint
      .mockRejectedValueOnce(new Error('correction_reason is required'))
      .mockResolvedValueOnce({ id: 12, supersedes_id: 11 });

    render(
      <DashboardReconciliationPanel
        report={baseReport}
        apiQuery={{ portfolioId: 1 }}
        onChanged={onChanged}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: /Correct checkpoint/i }));
    expect(screen.getByRole('heading', { name: /Correct checkpoint/i })).toBeInTheDocument();
    const opening = screen.getByLabelText(/Opening cash \(native\)/i);
    expect(opening).toHaveValue('99999');
    fireEvent.change(opening, { target: { value: '0' } });
    fireEvent.change(screen.getByLabelText(/Closing cash \(native\)/i), {
      target: { value: '3000' },
    });
    const reason = screen.getByLabelText(/Correction reason/i);
    fireEvent.change(reason, { target: { value: 'Opening mistyped' } });
    fireEvent.click(screen.getByRole('button', { name: /Save correction/i }));

    await waitFor(() => {
      expect(screen.getByText(/correction_reason is required/i)).toBeInTheDocument();
    });
    expect(opening).toHaveValue('0');
    expect(reason).toHaveValue('Opening mistyped');

    fireEvent.click(screen.getByRole('button', { name: /Save correction/i }));
    await waitFor(() => {
      expect(supersedeReconciliationCheckpoint).toHaveBeenCalledWith(
        11,
        expect.objectContaining({
          opening_cash_native: '0',
          closing_cash_native: '3000',
          correction_reason: 'Opening mistyped',
        }),
        { portfolioId: 1 }
      );
      expect(onChanged).toHaveBeenCalled();
      expect(screen.getByText(/Checkpoint corrected/i)).toBeInTheDocument();
    });
  });
});
