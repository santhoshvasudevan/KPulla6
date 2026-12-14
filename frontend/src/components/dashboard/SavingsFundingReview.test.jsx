import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import * as api from '../../api';
import SavingsFundingReview from './SavingsFundingReview';

vi.mock('../../api', () => ({ previewSavingsFunding: vi.fn(), confirmSavingsFunding: vi.fn() }));
const item = {
  movement_id: 7, bank_account_id: 2, account_name: 'Synthetic savings', date: '2026-04-01',
  amount: '500.0000', currency: 'EUR', direction: 'CREDIT', classification: 'unresolved',
  revision: 'source-rev', permitted_actions: ['external', 'unresolved'],
  source_observations: [{ id: 8, source_row: 2, source_line: 'Deposit,01-04-2026,500.00' }], history: [],
};
const report = { items: [item], unresolved_count: 1 };
const preview = {
  confirmation: { token: 'signed-preview' }, cash_change: '0.0000', currency: 'EUR',
  balance_before: '505.0000', balance_after: '505.0000', external_flow_before: '0.0000',
  external_flow_after: '500.0000', contribution_change: '500.0000', flow_date: '2026-04-01',
  return_impact: 'Dated XIRR and TWROR external flows.', coverage_impact: 'Separate coverage review required.',
};

function start() {
  fireEvent.click(screen.getByRole('button', { name: /Review funding/ }));
  fireEvent.change(screen.getByLabelText('Reason for funding classification'), { target: { value: 'Verified external transfer' } });
  fireEvent.change(screen.getByLabelText('Funding evidence reference'), { target: { value: 'Synthetic outside bank statement' } });
}

describe('Savings funding review', () => {
  it('previews unchanged cash and confirms the signed review before refreshing', async () => {
    api.previewSavingsFunding.mockResolvedValue(preview);
    api.confirmSavingsFunding.mockResolvedValue({ decision_id: 9 });
    const onChanged = vi.fn().mockResolvedValue();
    render(<SavingsFundingReview report={report} onChanged={onChanged} />);
    expect(screen.getByText(/1 unresolved/)).toBeInTheDocument();
    start();
    expect(screen.queryByRole('button', { name: 'Confirm funding classification' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Preview funding classification' }));
    await screen.findByText(/Cash balance: EUR 505.0000 → 505.0000/);
    expect(api.previewSavingsFunding).toHaveBeenLastCalledWith({ movement_id: 7, classification: 'external',
      reason: 'Verified external transfer', evidence_reference: 'Synthetic outside bank statement', revision: 'source-rev' });
    expect(screen.getByText(/External flow on 2026-04-01: 0.0000 → 500.0000/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm funding classification' }));
    await waitFor(() => expect(onChanged).toHaveBeenCalledOnce());
    expect(api.confirmSavingsFunding).toHaveBeenLastCalledWith({ token: 'signed-preview', client_request_id: expect.any(String) });
  });

  it('retains failed confirmation evidence and retries with the same request identity', async () => {
    api.previewSavingsFunding.mockResolvedValue(preview);
    api.confirmSavingsFunding.mockRejectedValueOnce(new Error('Connection lost')).mockResolvedValueOnce({ decision_id: 9 });
    render(<SavingsFundingReview report={report} onChanged={vi.fn()} />);
    start();
    fireEvent.click(screen.getByRole('button', { name: 'Preview funding classification' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm funding classification' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Connection lost');
    expect(screen.getByLabelText('Funding evidence reference')).toHaveValue('Synthetic outside bank statement');
    const first = api.confirmSavingsFunding.mock.calls.at(-1)[0];
    fireEvent.click(screen.getByRole('button', { name: 'Confirm funding classification' }));
    await waitFor(() => expect(api.confirmSavingsFunding.mock.calls.at(-1)[0]).toEqual(first));
  });

  it('drops a preview when evidence changes or the source revision changes and shows audit history', async () => {
    api.previewSavingsFunding.mockResolvedValue(preview);
    const { rerender } = render(<SavingsFundingReview report={report} onChanged={vi.fn()} />);
    start();
    fireEvent.click(screen.getByRole('button', { name: 'Preview funding classification' }));
    await screen.findByRole('button', { name: 'Confirm funding classification' });
    fireEvent.change(screen.getByLabelText('Reason for funding classification'), { target: { value: 'Corrected evidence' } });
    expect(screen.queryByRole('button', { name: 'Confirm funding classification' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Preview funding classification' }));
    await screen.findByRole('button', { name: 'Confirm funding classification' });
    rerender(<SavingsFundingReview report={{ items: [{ ...item, revision: 'new-revision', history: [{
      id: 9, classification: 'unresolved', evidence_reference: 'Earlier reference', reason: 'Earlier correction',
      actor_id: 4, created_at: '2026-12-08T11:00:00Z', source_current: true,
    }] }], unresolved_count: 1 }} onChanged={vi.fn()} />);
    expect(screen.queryByRole('button', { name: 'Confirm funding classification' })).not.toBeInTheDocument();
    expect(screen.getByText(/Earlier reference/)).toBeInTheDocument();
  });
});

it('opens a visible, focused editor for the selected funding record without defaulting to revocation', async () => {
  const scroll = vi.fn();
  const previous = HTMLElement.prototype.scrollIntoView;
  HTMLElement.prototype.scrollIntoView = scroll;
  try {
    render(<SavingsFundingReview report={{ items: [{ ...item, classification: 'external' }], unresolved_count: 0 }} />);
    fireEvent.click(screen.getByRole('button', { name: 'Review funding #7' }));
    const editor = screen.getByRole('form', { name: 'Review funding #7' });
    await waitFor(() => expect(editor).toHaveFocus());
    expect(scroll).toHaveBeenCalled();
    expect(screen.getByLabelText('Funding classification')).toHaveValue('external');
    expect(screen.getByText(/does not create another cash transaction/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Close funding review' }));
    expect(screen.queryByRole('form', { name: 'Review funding #7' })).not.toBeInTheDocument();
  } finally {
    HTMLElement.prototype.scrollIntoView = previous;
  }
});
