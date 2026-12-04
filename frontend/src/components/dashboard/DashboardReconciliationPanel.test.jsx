import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import DashboardReconciliationPanel from './DashboardReconciliationPanel';

const createReconciliationCheckpoint = vi.fn();
const createReconciliationEvidence = vi.fn();
const confirmReconciliationCoverage = vi.fn();

vi.mock('../../api', () => ({
  createReconciliationCheckpoint: (...args) => createReconciliationCheckpoint(...args),
  createReconciliationEvidence: (...args) => createReconciliationEvidence(...args),
  confirmReconciliationCoverage: (...args) => confirmReconciliationCoverage(...args),
}));

const baseReport = {
  revision: 'abc123',
  status: 'needs_review',
  coverage_since: '2026-01-01',
  warnings: ['Opening capital evidence is required before coverage can be confirmed.'],
  blockers: ['missing_opening_evidence', 'unexplained_cash_difference'],
  net_contributions: { currency: 'EUR' },
  checkpoint: {
    account_kind: 'BROKER',
    currency: 'EUR',
    opening_date: '2026-01-01',
    opening_cash_native: 99999,
    covered_period_movements_native: 3000,
    expected_closing_native: 102999,
    closing_cash_native: 3000,
    unexplained_difference: -99999,
    evidence_reference: null,
  },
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
    expect(
      screen.getByText(/opening 2026-01-01 balance 99999/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/unexplained -99999/i)).toBeInTheDocument();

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
    expect(createReconciliationEvidence).toHaveBeenCalled();
  });
});
