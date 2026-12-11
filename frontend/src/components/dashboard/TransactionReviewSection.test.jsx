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
    previewPendingMfCompletion: vi.fn(),
    completePendingMfPurchase: vi.fn(),
    previewPendingMfRedemptionReceipt: vi.fn(),
    receivePendingMfRedemption: vi.fn(),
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

  it('previews statement units and confirms without calculating them from the payment', async () => {
    api.fetchTransactionReview.mockResolvedValue({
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
          nav_date: '2026-03-10',
          paid_value: '1000.0000',
        },
      }],
    });
    api.previewPendingMfCompletion.mockResolvedValueOnce({
      nav: '40.000000',
      market_value: '1000.0000',
      paid_value: '1000.0000',
      units_allotted: '25.00000000',
      revision: 'rev-1',
      ready: true,
      writes: false,
    });
    api.completePendingMfPurchase.mockResolvedValueOnce({ transaction_id: 9, replayed: false });
    renderSection();
    expect(await screen.findByText(/is not divided by the NAV/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Statement units for Pending Fund'), { target: { value: '25' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview completion' }));
    expect(await screen.findByText(/Transaction value 1000.0000/)).toBeInTheDocument();
    expect(api.previewPendingMfCompletion).toHaveBeenCalledWith(4, {
      nav_date: '2026-03-10',
      units_allotted: '25',
    });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm completion' }));
    await waitFor(() => {
      expect(api.completePendingMfPurchase).toHaveBeenCalledWith(4, expect.objectContaining({
        units_allotted: '25',
        revision: 'rev-1',
        nav_date: '2026-03-10',
      }));
    });
  });

  it('collects a blank NAV date and a charge, and drops an old preview after an edit', async () => {
    api.fetchTransactionReview.mockResolvedValue({
      portfolio_scope: 'all',
      portfolio_id: null,
      count: 1,
      transactions: [{
        transaction_id: null,
        pending_purchase_id: 4,
        portfolio_id: 1,
        reasons: [
          { code: 'pending_units_missing', label: 'Units allotted are not known yet.', required: true },
        ],
        transaction: null,
        pending_purchase: {
          id: 4,
          scheme_name: 'Pending Fund',
          folio_number: '007',
          nav_date: null,
          investment_date: '2026-03-01',
          paid_value: '1000.0000',
        },
      }],
    });
    api.previewPendingMfCompletion
      .mockResolvedValueOnce({
        nav: '40.000000',
        market_value: '800.0000',
        paid_value: '1000.0000',
        difference: '200.0000',
        direction: 'payment_above_value',
        charge_amount: '200.0000',
        classification_required: true,
        classes: ['charges', 'tax', 'rounding', 'unresolved'],
        ready: false,
        revision: 'needs-class',
      })
      .mockResolvedValueOnce({
        nav: '40.000000',
        market_value: '800.0000',
        paid_value: '1000.0000',
        difference: '200.0000',
        direction: 'payment_above_value',
        charge_amount: '200.0000',
        classification_required: true,
        classes: ['charges', 'tax', 'rounding', 'unresolved'],
        amount_difference_class: 'charges',
        fees: '200.0000',
        ready: true,
        revision: 'charged',
      });
    renderSection();
    expect(await screen.findByText(/Payment 1000.0000 on 2026-03-01/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Preview completion' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('NAV date for Pending Fund'), { target: { value: '2026-03-10' } });
    fireEvent.change(screen.getByLabelText('Statement units for Pending Fund'), { target: { value: '20' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview completion' }));
    expect(await screen.findByText(/Difference 200.0000/)).toBeInTheDocument();
    expect(screen.getByText(/payment is above the transaction value/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Confirm completion' })).toBeDisabled();
    expect(api.previewPendingMfCompletion).toHaveBeenCalledWith(4, {
      nav_date: '2026-03-10',
      units_allotted: '20',
    });
    fireEvent.click(screen.getByRole('radio', { name: 'Charges' }));
    fireEvent.change(screen.getByLabelText('Fees for Pending Fund'), { target: { value: '200' } });
    expect(screen.getByRole('button', { name: 'Confirm completion' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Preview completion' }));
    expect(await screen.findByText(/Reviewed fees 200.0000/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm completion' }));
    await waitFor(() => {
      expect(api.completePendingMfPurchase).toHaveBeenCalledWith(4, expect.objectContaining({
        nav_date: '2026-03-10',
        units_allotted: '20',
        amount_difference_class: 'charges',
        fees: '200',
        revision: 'charged',
      }));
    });
  });

  it('does not keep an old preview confirmable after the units change', async () => {
    api.completePendingMfPurchase.mockClear();
    api.fetchTransactionReview.mockResolvedValue({
      portfolio_scope: 'all',
      portfolio_id: null,
      count: 1,
      transactions: [{
        transaction_id: null,
        pending_purchase_id: 4,
        portfolio_id: 1,
        reasons: [
          { code: 'pending_units_missing', label: 'Units allotted are not known yet.', required: true },
        ],
        transaction: null,
        pending_purchase: {
          id: 4,
          scheme_name: 'Pending Fund',
          folio_number: '007',
          nav_date: '2026-03-10',
          investment_date: '2026-03-01',
          paid_value: '1000.0000',
        },
      }],
    });
    api.previewPendingMfCompletion.mockResolvedValueOnce({
      nav: '40.000000',
      market_value: '1000.0000',
      paid_value: '1000.0000',
      difference: '0.0000',
      direction: 'exact',
      ready: true,
      revision: 'rev-old',
    });
    renderSection();
    fireEvent.change(await screen.findByLabelText('Statement units for Pending Fund'), { target: { value: '25' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview completion' }));
    expect(await screen.findByText(/Difference 0.0000/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Confirm completion' })).toBeEnabled();
    fireEvent.change(screen.getByLabelText('Statement units for Pending Fund'), { target: { value: '24' } });
    expect(screen.getByRole('button', { name: 'Confirm completion' })).toBeDisabled();
    expect(api.completePendingMfPurchase).not.toHaveBeenCalled();
  });
});

it('drops receipt confirmation when the server returns the received revision', async () => {
  const pending = {id: 5,portfolio_id: 1,scheme_name:'Pending Fund',folio_number:'007',units:'4',execution_date:'2026-03-15',settlement:'AWAITING',revision:1};
  const queue = p => ({portfolio_scope:'all',portfolio_id:null,count:1,transactions:[{pending_redemption_id:5,pending_redemption:p,reasons:[{code:'pending_nav',label:'NAV missing'}]}]});
  api.fetchTransactionReview.mockResolvedValueOnce(queue(pending));
  api.previewPendingMfRedemptionReceipt.mockResolvedValue({ready:true,revision:1});
  api.receivePendingMfRedemption.mockResolvedValue({});
  renderSection();
  fireEvent.change(await screen.findByLabelText('Actual redemption receipt'),{target:{value:'44'}});
  fireEvent.change(screen.getByLabelText('Redemption receipt date'),{target:{value:'2026-03-18'}});
  fireEvent.click(screen.getByRole('button',{name:'Preview receipt'}));
  api.fetchTransactionReview.mockResolvedValue(queue({...pending,revision:2,settlement:'RECEIVED',receipt_amount:'44',receipt_date:'2026-03-18'}));
  fireEvent.click(await screen.findByRole('button',{name:'Confirm receipt'}));
  await screen.findByText(/Received 44 on/);
  expect(screen.queryByRole('button',{name:'Confirm receipt'})).not.toBeInTheDocument();
});
