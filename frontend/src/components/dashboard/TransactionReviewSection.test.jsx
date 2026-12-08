import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { usePortfolio, PortfolioProvider } from '../../portfolioContext';
import * as api from '../../api';
import TransactionReviewSection from './TransactionReviewSection';

vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    fetchTransactionReview: vi.fn(),
    confirmReconciliationCoverage: vi.fn(),
  };
});

function ScopeSwitch() {
  const { selectPortfolio, selectAllPortfolios } = usePortfolio();
  return (
    <>
      <button type="button" onClick={() => selectAllPortfolios()}>All portfolios</button>
      <button
        type="button"
        onClick={() => selectPortfolio(2, 'Retirement', {
          portfolio: { id: 2, name: 'Retirement', base_currency: 'EUR', is_active: true },
        })}
      >
        Retirement
      </button>
    </>
  );
}

function renderSection(onEdit = vi.fn()) {
  return render(
    <MemoryRouter initialEntries={['/transactions#transaction-review']}>
      <PortfolioProvider
        disableFetch
        initialPortfolios={[
          { id: 1, name: 'Taxable', is_default: true, is_active: true, base_currency: 'EUR' },
          { id: 2, name: 'Retirement', is_default: false, is_active: true, base_currency: 'EUR' },
        ]}
      >
        <ScopeSwitch />
        <TransactionReviewSection onEdit={onEdit} />
      </PortfolioProvider>
    </MemoryRouter>
  );
}

const retirementReview = {
  portfolio_scope: 'single',
  portfolio_id: 2,
  count: 1,
  transactions: [{
    transaction_id: 9,
    portfolio_id: 2,
    reasons: [
      { code: 'nav_missing', label: 'The cached NAV for this date is missing', required: true },
      { code: 'amount_unresolved', label: 'The payment difference is unresolved', required: true },
    ],
    transaction: { id: 9, scheme_name: 'Other Fund', nav_date: '2026-04-01' },
  }],
};

describe('TransactionReviewSection', () => {
  it('shows an empty queue and a failure without inventing a count', async () => {
    api.fetchTransactionReview.mockResolvedValueOnce({
      portfolio_scope: 'all', portfolio_id: null, count: 0, transactions: [],
    });
    const { unmount } = renderSection();
    expect(await screen.findByText('No transactions require review.')).toBeInTheDocument();
    expect(screen.getByText('This list is separate from contribution coverage.')).toBeInTheDocument();
    unmount();

    api.fetchTransactionReview.mockRejectedValueOnce(new Error('offline'));
    renderSection();
    expect(await screen.findByText('Transaction review could not be loaded.')).toBeInTheDocument();
    expect(screen.queryByText(/requires review\./)).not.toBeInTheDocument();
  });

  it('ignores a stale scope and keeps every required reason on the open transaction', async () => {
    let resolveAll;
    api.fetchTransactionReview.mockImplementation((query) => {
      if (query?.portfolio_id == null) {
        return new Promise((resolve) => {
          resolveAll = resolve;
        });
      }
      return Promise.resolve(retirementReview);
    });
    const onEdit = vi.fn();
    renderSection(onEdit);
    expect(screen.getByText('Loading transaction review…')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retirement' }));
    expect(await screen.findByText('The cached NAV for this date is missing')).toBeInTheDocument();
    expect(screen.getByText('The payment difference is unresolved')).toBeInTheDocument();
    expect(screen.getByText('1 transaction requires review.')).toBeInTheDocument();
    resolveAll({
      portfolio_scope: 'all',
      portfolio_id: null,
      count: 4,
      transactions: [{
        transaction_id: 1,
        reasons: [{ code: 'nav_legacy', label: 'Stale all-portfolios reason', required: true }],
        transaction: { id: 1, scheme_name: 'Old', nav_date: '2026-01-01' },
      }],
    });
    await waitFor(() => {
      expect(screen.queryByText('Stale all-portfolios reason')).not.toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Review' }));
    expect(onEdit).toHaveBeenCalledWith(expect.objectContaining({ id: 9, scheme_name: 'Other Fund' }));
    expect(api.confirmReconciliationCoverage).not.toHaveBeenCalled();
  });

  it('shows pending purchase reasons without opening the completed editor', async () => {
    api.fetchTransactionReview.mockResolvedValueOnce({
      portfolio_scope: 'all',
      portfolio_id: null,
      count: 1,
      transactions: [{
        transaction_id: null,
        pending_purchase_id: 4,
        portfolio_id: 1,
        reasons: [
          { code: 'pending_units_missing', label: 'Units allotted are not known yet.', required: true },
          { code: 'pending_nav_missing', label: 'The allotment NAV is not known yet.', required: true },
        ],
        transaction: null,
        pending_purchase: {
          id: 4,
          scheme_name: 'Pending Fund',
          folio_number: '007',
        },
      }],
    });
    const onEdit = vi.fn();
    renderSection(onEdit);
    expect(await screen.findByText('Units allotted are not known yet.')).toBeInTheDocument();
    expect(screen.getByText('The allotment NAV is not known yet.')).toBeInTheDocument();
    expect(screen.getByText('Pending purchase · Pending Fund · folio 007')).toBeInTheDocument();
    expect(screen.getByText('1 transaction requires review.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Review' })).not.toBeInTheDocument();
    expect(onEdit).not.toHaveBeenCalled();
  });
});
