import { render as rtlRender, screen, waitFor, fireEvent, within, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import Transactions from './Transactions';
import * as api from '../api';
import { TransactionApiError } from '../api';
import { PortfolioProvider, usePortfolio } from '../portfolioContext';
import * as csvGuidance from '../utils/csvImportGuidance';

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    fetchTransactions: vi.fn(),
    fetchTransactionFilterOptions: vi.fn(),
    createTransaction: vi.fn(),
    searchStocks: vi.fn(),
    previewStockPrice: vi.fn(),
    updateTransaction: vi.fn(),
    deleteTransaction: vi.fn(),
    importTransactionsCsv: vi.fn(),
    previewCsvImportCash: vi.fn(),
    createCashDeposit: vi.fn(),
    createCashWithdrawal: vi.fn(),
    fetchPortfolios: vi.fn(),
    fetchReconciliationReport: vi.fn(),
    fetchTransactionReview: vi.fn(),
    previewPendingMfCompletion: vi.fn(),
    completePendingMfPurchase: vi.fn(),
    createPendingMfPurchase: vi.fn(),
    searchMutualFundSchemes: vi.fn(),
    getCachedMutualFundNav: vi.fn(),
    listOwnedMutualFundFolios: vi.fn(),
    getSettings: vi.fn(),
    updateSettings: vi.fn(),
    invalidateDashboardSummaryCache: vi.fn(),
  };
});

beforeEach(() => {
  api.previewStockPrice.mockResolvedValue({status:'unavailable',reason:'missing_reference',recorded_price:'10'});
  api.searchStocks.mockImplementation(async query => ({results:[{asset_id:77,symbol:query,company_name:query,currency:'EUR',listing:'Test listing'}]}));
});

const NO_FILTERS = { symbols: [], date_from: null, date_to: null };

function render(ui, options = {}) {
  const { routerEntries = ['/transactions'], ...rest } = options;
  return rtlRender(
    <MemoryRouter initialEntries={routerEntries}>{ui}</MemoryRouter>,
    rest
  );
}

const mockTxn = {
  id: 1,
  asset_symbol: 'AAPL',
  date: '2026-05-01',
  type: 'BUY',
  quantity: 10,
  price_per_share: 150.0,
  fees: 2.5,
  currency: 'EUR',
  portfolio_id: 1,
  portfolio_name: 'Default Portfolio',
};

const mockTransactions = {
  items: [mockTxn],
  total: 1,
  page: 1,
  page_size: 50,
  pages: 1,
};

function makePagedResponse({ page = 1, pageSize = 50, total = 75, pages = 2 } = {}) {
  const items = Array.from({ length: Math.min(pageSize, total - (page - 1) * pageSize) }, (_, i) => ({
    ...mockTxn,
    id: (page - 1) * pageSize + i + 1,
    asset_symbol: page === 1 && i === 0 ? 'AAPL' : `SYM-${(page - 1) * pageSize + i + 1}`,
  }));
  return { items, total, page, page_size: pageSize, pages };
}

function mockPagedTransactions() {
  api.fetchTransactions.mockImplementation((page) =>
    Promise.resolve(makePagedResponse({ page }))
  );
}

describe('Transactions Page', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.confirm = vi.fn(() => true);
    api.fetchTransactionFilterOptions.mockResolvedValue({ portfolios: [], symbols: [] });
    api.fetchTransactionReview.mockResolvedValue({
      portfolio_scope: 'all',
      portfolio_id: null,
      count: 0,
      transactions: [],
    });
    api.fetchReconciliationReport.mockResolvedValue({
      revision: 'abc',
      status: 'needs_review',
      coverage_since: null,
      warnings: [],
      checkpoints: [],
      checkpoint_history: [],
      evidence: [],
      net_contributions: { currency: 'EUR' },
    });
  });

  it('shows page header with title and subtitle', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    expect(await screen.findByRole('heading', { name: /^transactions$/i })).toBeInTheDocument();
    expect(screen.getByText(/source-of-truth activity ledger/i)).toBeInTheDocument();
  });

  it('shows transaction review separately from contribution coverage', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'EUR' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    api.fetchTransactionReview.mockResolvedValue({
      portfolio_scope: 'all',
      portfolio_id: null,
      count: 1,
      transactions: [{
        transaction_id: 41,
        portfolio_id: 1,
        reasons: [
          { code: 'nav_cached_discrepancy', label: 'The cached NAV differs from the recorded NAV', required: true },
          { code: 'statement_nav_conflict', label: 'The statement NAV differs from the authoritative NAV', required: true },
        ],
        transaction: { id: 41, scheme_name: 'Test Fund', nav_date: '2026-03-15' },
      }],
    });
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>,
      { routerEntries: ['/transactions#transaction-review'] }
    );
    expect(await screen.findByText('The cached NAV differs from the recorded NAV')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Transactions requiring review' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Contribution coverage review' })).toBeInTheDocument();
    expect(screen.getByText('The statement NAV differs from the authoritative NAV')).toBeInTheDocument();
    expect(screen.getByText('1 transaction requires review.')).toBeInTheDocument();
    expect(document.getElementById('transaction-review')).toBeInTheDocument();
    expect(document.getElementById('contribution-coverage-review')).toBeInTheDocument();
  });

  it('shows the contribution coverage review section from the scoped report', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'EUR' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>,
      { routerEntries: ['/transactions#contribution-coverage-review'] }
    );
    expect(await screen.findByRole('heading', { name: 'Contribution coverage review' })).toBeInTheDocument();
    expect(document.getElementById('contribution-coverage-review')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /confirm coverage/i })).toBeInTheDocument();
    await waitFor(() => {
      expect(api.fetchReconciliationReport).toHaveBeenCalledWith(
        expect.objectContaining({ portfolio_scope: 'all' })
      );
    });
  });

  it('issues exactly one same-key reconciliation and transaction-review GET on default navigation after ledger settles', async () => {
    const expectedScope = { portfolio_scope: 'all', display_currency: 'EUR' };
    const ledger = deferred();
    const reconciliation = deferred();
    const review = deferred();

    api.fetchTransactionFilterOptions.mockResolvedValue({ portfolios: [], symbols: [] });
    api.fetchTransactions.mockImplementation(() => ledger.promise);
    api.fetchReconciliationReport.mockImplementation((params) => {
      expect(params).toEqual(expect.objectContaining(expectedScope));
      return reconciliation.promise;
    });
    api.fetchTransactionReview.mockImplementation((params) => {
      expect(params).toEqual(expect.objectContaining(expectedScope));
      return review.promise;
    });

    render(
      <PortfolioProvider disableFetch initialDisplayCurrency="EUR" initialPortfolios={[]}>
        <Transactions />
      </PortfolioProvider>,
      { routerEntries: ['/transactions'] }
    );

    await waitFor(() => {
      expect(api.fetchReconciliationReport).toHaveBeenCalledTimes(1);
      expect(api.fetchTransactionReview).toHaveBeenCalledTimes(1);
    });
    expect(api.fetchReconciliationReport).toHaveBeenCalledWith(
      expect.objectContaining(expectedScope)
    );
    expect(api.fetchTransactionReview).toHaveBeenCalledWith(
      expect.objectContaining(expectedScope)
    );
    expect(screen.getByText(/Loading transactions/i)).toBeInTheDocument();

    // Reviews may finish while the ledger is still pending; they must stay mounted.
    await act(async () => {
      reconciliation.resolve({
        revision: 'abc',
        status: 'needs_review',
        coverage_since: null,
        warnings: [],
        checkpoints: [],
        checkpoint_history: [],
        evidence: [],
        net_contributions: { currency: 'EUR' },
      });
      review.resolve({
        portfolio_scope: 'all',
        portfolio_id: null,
        count: 0,
        transactions: [],
      });
    });
    expect(await screen.findByRole('heading', { name: 'Contribution coverage review' })).toBeInTheDocument();
    expect(await screen.findByText('No transactions require review.')).toBeInTheDocument();
    expect(screen.getByText(/Loading transactions/i)).toBeInTheDocument();
    expect(api.fetchReconciliationReport).toHaveBeenCalledTimes(1);
    expect(api.fetchTransactionReview).toHaveBeenCalledTimes(1);

    await act(async () => {
      ledger.resolve(mockTransactions);
    });
    expect(await screen.findByText('AAPL')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Transactions requiring review' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Contribution coverage review' })).toBeInTheDocument();
    expect(screen.getByText('No transactions require review.')).toBeInTheDocument();
    // Same-key review GETs must not repeat when the ledger settles (was 2 vs 1 pre-fix).
    expect(api.fetchReconciliationReport).toHaveBeenCalledTimes(1);
    expect(api.fetchTransactionReview).toHaveBeenCalledTimes(1);
  });

  it('refetches reconciliation and transaction review once when portfolio scope actually changes', async () => {
    const portfolios = [
      { id: 1, name: 'P1', is_default: true, is_active: true, base_currency: 'EUR' },
      { id: 2, name: 'P2', is_default: false, is_active: true, base_currency: 'EUR' },
    ];
    api.fetchTransactionFilterOptions.mockResolvedValue({ portfolios, symbols: [] });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    api.fetchReconciliationReport.mockImplementation((params) =>
      Promise.resolve({
        revision: 'abc',
        status: 'needs_review',
        coverage_since: null,
        warnings: [],
        checkpoints: [],
        checkpoint_history: [],
        evidence: [],
        net_contributions: { currency: 'EUR' },
      })
    );
    api.fetchTransactionReview.mockImplementation((params) =>
      Promise.resolve({
        portfolio_scope: params?.portfolio_id != null ? 'single' : 'all',
        portfolio_id: params?.portfolio_id ?? null,
        count: 0,
        transactions: [],
      })
    );

    function ScopeSwitcher() {
      const { selectPortfolio } = usePortfolio();
      return (
        <button type="button" onClick={() => selectPortfolio(2, 'P2')}>
          Switch to P2
        </button>
      );
    }

    render(
      <PortfolioProvider disableFetch initialDisplayCurrency="EUR" initialPortfolios={portfolios}>
        <ScopeSwitcher />
        <Transactions />
      </PortfolioProvider>,
      { routerEntries: ['/transactions'] }
    );

    await waitFor(() => {
      expect(api.fetchReconciliationReport).toHaveBeenCalledTimes(1);
      expect(api.fetchTransactionReview).toHaveBeenCalledTimes(1);
    });
    expect(api.fetchReconciliationReport).toHaveBeenCalledWith(
      expect.objectContaining({ portfolio_scope: 'all', display_currency: 'EUR' })
    );

    fireEvent.click(screen.getByRole('button', { name: 'Switch to P2' }));

    await waitFor(() => {
      expect(api.fetchReconciliationReport).toHaveBeenCalledTimes(2);
      expect(api.fetchTransactionReview).toHaveBeenCalledTimes(2);
    });
    expect(api.fetchReconciliationReport).toHaveBeenLastCalledWith(
      expect.objectContaining({ portfolio_id: 2, display_currency: 'EUR' })
    );
    expect(api.fetchTransactionReview).toHaveBeenLastCalledWith(
      expect.objectContaining({ portfolio_id: 2, display_currency: 'EUR' })
    );
  });

  it('renders transaction rows after data loads', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
      expect(screen.getByText(/€150\.00/)).toBeInTheDocument();
    });
    expect(screen.getAllByText('Default Portfolio').length).toBeGreaterThan(0);
    // Called at least once initially, and again after settings load updates display currency.
    await waitFor(() => {
      expect(api.fetchTransactions).toHaveBeenCalledWith(
        1,
        50,
        { portfolio_scope: 'all', display_currency: 'USD' },
        NO_FILTERS
      );
    });
  });

  it('shows cash-aware off status when a legacy portfolio is selected', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'EUR' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider
        initialPortfolios={[
          {
            id: 5,
            name: 'Default Portfolio',
            base_currency: 'USD',
            is_default: true,
            is_active: true,
            cash_aware_enabled: false,
          },
        ]}
        initialSelection={{ mode: 'portfolio', id: 5, name: 'Default Portfolio' }}
        disableFetch
      >
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(
        screen.getByText(/cash-aware mode is off/i)
      ).toBeInTheDocument();
    });
  });

  it('shows per-portfolio note in All Portfolios scope', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'EUR' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider disableFetch initialSelection={{ mode: 'all' }}>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(
        screen.getByText(/configured per portfolio/i)
      ).toBeInTheDocument();
    });
    expect(screen.queryByRole('button', { name: /enable cash-aware mode/i })).not.toBeInTheDocument();
  });

  it('opens add transaction modal on button click', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });

    const addButton = screen.getByText(/Add Transaction/i);
    fireEvent.click(addButton);

    expect(screen.getByText('Add Transaction', { selector: 'h3' })).toBeInTheDocument();
  });

  it('opens edit modal and pre-fills data', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });

    const editButton = screen.getByTitle('Edit');
    fireEvent.click(editButton);

    expect(screen.getByText('Edit Transaction', { selector: 'h3' })).toBeInTheDocument();
    expect(screen.getByDisplayValue('AAPL')).toBeInTheDocument();
    expect(screen.getByDisplayValue('10')).toBeInTheDocument();
  });

  it('shows stock and mutual fund CSV import guidance', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    expect(screen.getByText('Supported CSV formats')).toBeInTheDocument();
    expect(screen.getByText('Stock CSV')).toBeInTheDocument();
    expect(screen.getByText('Mutual fund CSV')).toBeInTheDocument();
    expect(screen.getByText(/ASSET SYMBOL/)).toBeInTheDocument();
    expect(screen.getAllByText(/Scheme Code/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Do not mix stock and mutual fund rows/i)).toBeInTheDocument();
    expect(screen.getByText(/MF dates must be MM\/DD\/YY/i)).toBeInTheDocument();
    expect(screen.getByText(/MF Currency defaults to INR/i)).toBeInTheDocument();
    expect(screen.getByText(/SWAP rows import as splits/i)).toBeInTheDocument();
    expect(screen.getByText(/not generic CSV actions/i)).toBeInTheDocument();
  });

  it('shows a reserved security-migration CSV rejection and does not import', async () => {
    const file = new File(['csv'], 'migration.csv', { type: 'text/csv' });
    const message =
      'SECURITY_DELIVERY and SECURITY_RECEIPT are posted only by a verified native broker security migration. Pair the delivery and receipt in that import.';
    const err = new Error(message);
    err.code = 'security_migration_import_only';
    err.errors = [{ row: 2, field: 'Action', message }];
    api.previewCsvImportCash.mockRejectedValueOnce(err);
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    const input = document.querySelector('.transactions-page__file-input');
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() => {
      expect(screen.getByText(/Row 2 — Action/)).toBeInTheDocument();
    });
    expect(screen.getAllByText(/verified native broker security migration/).length).toBeGreaterThan(0);
    expect(api.importTransactionsCsv).not.toHaveBeenCalled();
  });

  it('download sample MF CSV button triggers client-side download', async () => {
    const downloadSpy = vi.spyOn(csvGuidance, 'downloadSampleMutualFundCsv').mockImplementation(() => {});
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Download sample MF CSV' }));
    expect(downloadSpy).toHaveBeenCalledTimes(1);
    downloadSpy.mockRestore();
  });

  it('Import from CSV button still opens file picker flow', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    const input = document.querySelector('input[type="file"]');
    const clickSpy = vi.spyOn(input, 'click');
    fireEvent.click(screen.getByRole('button', { name: 'Import from CSV' }));
    expect(clickSpy).toHaveBeenCalled();
    clickSpy.mockRestore();
  });

  it('Import broker trades opens a preview that is separate from generic CSV import', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Import broker trades' }));
    const dialog = screen.getByRole('dialog', { name: 'Import broker stock trades' });
    expect(dialog).toHaveTextContent('Select one portfolio');
    expect(api.importTransactionsCsv).not.toHaveBeenCalled();
  });

  it('renders pagination when total exceeds page_size', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    mockPagedTransactions();
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    expect(screen.getByLabelText('Transactions pagination')).toBeInTheDocument();
    expect(screen.getByText(/Page 1 of 2/)).toBeInTheDocument();
    expect(screen.getByText(/Showing 1–50 of 75/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Previous page' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Next page' })).toBeEnabled();
  });

  it('Next page button fetches page 2', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    mockPagedTransactions();
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => {
      expect(api.fetchTransactions).toHaveBeenLastCalledWith(
        2,
        50,
        {
          portfolio_scope: 'all',
          display_currency: 'USD',
        },
        NO_FILTERS
      );
    });
  });

  it('Previous page button fetches page 1 after navigating forward', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    mockPagedTransactions();
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => {
      expect(api.fetchTransactions).toHaveBeenLastCalledWith(2, 50, expect.any(Object), expect.any(Object));
    });
    fireEvent.click(screen.getByRole('button', { name: 'Previous page' }));
    await waitFor(() => {
      expect(api.fetchTransactions).toHaveBeenLastCalledWith(1, 50, expect.any(Object), expect.any(Object));
    });
  });

  it('resets to page 1 when portfolio scope changes', async () => {
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    mockPagedTransactions();

    function ScopeSwitcher() {
      const { selectPortfolio } = usePortfolio();
      return (
        <button type="button" onClick={() => selectPortfolio(2, 'P2')}>
          Switch to P2
        </button>
      );
    }

    render(
      <PortfolioProvider
        initialPortfolios={[
          { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
          { id: 2, name: 'P2', is_default: false, is_active: true, base_currency: 'EUR' },
        ]}
        disableFetch
      >
        <ScopeSwitcher />
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await waitFor(() => {
      expect(api.fetchTransactions).toHaveBeenLastCalledWith(
        2,
        50,
        expect.objectContaining({ portfolio_scope: 'all' }),
        expect.any(Object)
      );
    });

    fireEvent.click(screen.getByRole('button', { name: 'Switch to P2' }));
    await waitFor(() => {
      expect(api.fetchTransactions).toHaveBeenLastCalledWith(
        1,
        50,
        expect.objectContaining({ portfolio_id: 2 }),
        expect.any(Object)
      );
    });
  });

  it('CSV import success shows count and refetches', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    api.previewCsvImportCash.mockResolvedValueOnce({
      cash_aware: false,
      can_import_without_deposits: true,
      shortfalls: [],
      proposed_deposits: [],
      row_errors: [],
      summary: {},
    });
    api.importTransactionsCsv.mockResolvedValue({ success: true, imported_count: 3, errors: [] });
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    const file = new File(['a'], 't.csv', { type: 'text/csv' });
    const input = document.querySelector('input[type="file"]');
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() => {
      expect(api.importTransactionsCsv).toHaveBeenCalledWith(file, null);
      expect(screen.getByText('Imported 3 transactions')).toBeInTheDocument();
    });
    expect(api.fetchTransactions.mock.calls.length).toBeGreaterThan(1);
    const lastFetch = api.fetchTransactions.mock.calls[api.fetchTransactions.mock.calls.length - 1];
    expect(lastFetch[0]).toBe(1);
    expect(lastFetch[1]).toBe(50);
  });

  it('CSV import shows validation errors', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    api.previewCsvImportCash.mockResolvedValueOnce({
      cash_aware: false,
      can_import_without_deposits: true,
      row_errors: [{ row: 2, field: 'Qty', message: 'Quantity must be positive' }],
      shortfalls: [],
      proposed_deposits: [],
      summary: {},
    });
    api.importTransactionsCsv.mockResolvedValue({
      success: false,
      imported_count: 0,
      errors: [{ row: 2, field: 'Qty', message: 'Quantity must be positive' }],
    });
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    const file = new File(['a'], 't.csv', { type: 'text/csv' });
    fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [file] } });
    await waitFor(() => {
      expect(screen.getByText(/Row 2/)).toBeInTheDocument();
      expect(screen.getByText(/Quantity must be positive/)).toBeInTheDocument();
    });
    expect(api.importTransactionsCsv).not.toHaveBeenCalled();
  });

  it('CSV import uses selected real portfolio id when filtered', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([
      { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
      { id: 2, name: 'P2', is_default: false, is_active: true, base_currency: 'EUR' },
    ]);
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    api.previewCsvImportCash.mockResolvedValueOnce({
      cash_aware: false,
      can_import_without_deposits: true,
      shortfalls: [],
      proposed_deposits: [],
      row_errors: [],
      summary: {},
    });
    api.importTransactionsCsv.mockResolvedValue({ success: true, imported_count: 1, errors: [] });
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });

    render(
      <PortfolioProvider
        initialPortfolios={[
          { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
          { id: 2, name: 'P2', is_default: false, is_active: true, base_currency: 'EUR' },
        ]}
        initialSelection={{ mode: 'portfolio', id: 2, name: 'P2' }}
        disableFetch
      >
        <Transactions />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(api.fetchTransactions).toHaveBeenCalledWith(
        1,
        50,
        { portfolio_id: 2, display_currency: 'EUR' },
        NO_FILTERS
      );
    });

    const file = new File(['a'], 't.csv', { type: 'text/csv' });
    fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [file] } });
    await waitFor(() => {
      expect(api.importTransactionsCsv).toHaveBeenCalledWith(file, 2);
    });
  });

  it('shows future-impact panel when delete is blocked by linked settlement', async () => {
    const futureImpactError = new TransactionApiError(
      'This transaction change would make future cash balance negative.',
      {
        status: 409,
        currency: 'EUR',
        earliest_negative_date: '2026-06-10',
        lowest_balance: -500,
        affected_entries: [
          {
            id: 99,
            date: '2026-06-10',
            entry_type: 'BUY_SETTLEMENT',
            amount: -1500,
            linked_transaction_id: 2,
            asset_symbol: 'AAPL',
          },
        ],
      }
    );
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    api.deleteTransaction.mockRejectedValueOnce(futureImpactError);
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
    fireEvent.click(screen.getByTitle('Delete'));
    await waitFor(() => {
      expect(
        screen.getByText(/linked cash settlement funded later transactions/i)
      ).toBeInTheDocument();
      expect(screen.getByText(/Earliest negative balance on/)).toBeInTheDocument();
      expect(screen.getByText(/Affected ledger entries/)).toBeInTheDocument();
    });
  });

  it('shows readable warning when delete fails with generic error', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    api.deleteTransaction.mockRejectedValueOnce(new Error('Server unavailable'));
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
    fireEvent.click(screen.getByTitle('Delete'));
    await waitFor(() => {
      expect(screen.getByText('Server unavailable')).toBeInTheDocument();
    });
  });

  it('calls delete API and reloads data on delete button click', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    api.fetchTransactions.mockResolvedValueOnce({ items: [], total: 0 });
    api.deleteTransaction.mockResolvedValueOnce({});
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTitle('Delete'));
    expect(window.confirm).toHaveBeenCalled();
    await waitFor(() => {
      expect(api.deleteTransaction).toHaveBeenCalledWith(1);
      expect(api.fetchTransactions).toHaveBeenCalledTimes(2);
    });
  });

  it('shows bulk toolbar when rows are selected', async () => {
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue({
      items: [
        { id: 1, asset_symbol: 'AAPL', date: '2026-05-01', type: 'BUY', quantity: 10, price_per_share: 150, fees: 2.5, currency: 'EUR', portfolio_id: 1, portfolio_name: 'Default Portfolio' },
        { id: 2, asset_symbol: 'MSFT', date: '2026-05-02', type: 'BUY', quantity: 5, price_per_share: 300, fees: 0, currency: 'EUR', portfolio_id: 1, portfolio_name: 'Default Portfolio' },
      ],
      total: 2,
    });
    render(
      <PortfolioProvider
        initialPortfolios={[
          { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
          { id: 2, name: 'P2', is_default: false, is_active: true, base_currency: 'EUR' },
        ]}
        disableFetch
      >
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    expect(screen.queryByLabelText('Bulk actions')).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Select transaction 1'));
    expect(screen.getByLabelText('Bulk actions')).toBeInTheDocument();
    expect(screen.getByText('1 selected')).toBeInTheDocument();
  });

  it('assigns selected transactions with full payload and new portfolio_id', async () => {
    const txn1 = { id: 1, asset_symbol: 'AAPL', date: '2026-05-01', type: 'BUY', quantity: 10, price_per_share: 150, fees: 2.5, currency: 'EUR', portfolio_id: 1, portfolio_name: 'Default Portfolio' };
    const txn2 = { id: 2, asset_symbol: 'MSFT', date: '2026-05-02', type: 'BUY', quantity: 5, price_per_share: 300, fees: 0, currency: 'EUR', portfolio_id: 1, portfolio_name: 'Default Portfolio' };
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue({ items: [txn1, txn2], total: 2 });
    api.updateTransaction.mockResolvedValue({});
    render(
      <PortfolioProvider
        initialPortfolios={[
          { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
          { id: 2, name: 'P2', is_default: false, is_active: true, base_currency: 'EUR' },
        ]}
        disableFetch
      >
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByLabelText('Select transaction 1'));
    fireEvent.click(screen.getByLabelText('Select transaction 2'));
    fireEvent.change(screen.getByLabelText('assign to portfolio'), { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    await waitFor(() => {
      expect(api.updateTransaction).toHaveBeenCalledTimes(2);
      expect(api.updateTransaction).toHaveBeenCalledWith(1, expect.objectContaining({
        asset_symbol: 'AAPL',
        portfolio_id: 2,
        quantity: 10,
        price_per_share: 150,
      }));
      expect(api.updateTransaction).toHaveBeenCalledWith(2, expect.objectContaining({
        asset_symbol: 'MSFT',
        portfolio_id: 2,
      }));
    });
    await waitFor(() => {
      expect(screen.getByText(/assigned 2 transactions successfully/i)).toBeInTheDocument();
    });
    expect(screen.queryByText('2 selected')).not.toBeInTheDocument();
  });

  it('preserves STOCK_SPLIT fields on bulk reassignment', async () => {
    const splitTxn = {
      id: 10,
      asset_symbol: 'GOOG',
      date: '2022-07-15',
      type: 'STOCK_SPLIT',
      quantity: 0,
      price_per_share: 0,
      currency: 'EUR',
      fees: 0,
      split_from: 1,
      split_to: 20,
      portfolio_id: 1,
      portfolio_name: 'Default Portfolio',
    };
    api.getSettings.mockResolvedValueOnce({ display_currency: 'EUR' });
    api.fetchTransactions.mockResolvedValue({ items: [splitTxn], total: 1 });
    api.updateTransaction.mockResolvedValue({});
    render(
      <PortfolioProvider
        initialPortfolios={[
          { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
          { id: 2, name: 'P2', is_default: false, is_active: true, base_currency: 'EUR' },
        ]}
        disableFetch
      >
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('GOOG')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByLabelText('Select transaction 10'));
    fireEvent.change(screen.getByLabelText('assign to portfolio'), { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    await waitFor(() => {
      expect(api.updateTransaction).toHaveBeenCalledWith(10, expect.objectContaining({
        type: 'STOCK_SPLIT',
        split_from: 1,
        split_to: 20,
        portfolio_id: 2,
      }));
    });
  });

  it('shows partial failure warning when bulk assign fails for some rows', async () => {
    const txn1 = { id: 1, asset_symbol: 'AAPL', date: '2026-05-01', type: 'BUY', quantity: 10, price_per_share: 150, fees: 2.5, currency: 'EUR', portfolio_id: 1, portfolio_name: 'Default Portfolio' };
    const txn2 = { id: 2, asset_symbol: 'MSFT', date: '2026-05-02', type: 'BUY', quantity: 5, price_per_share: 300, fees: 0, currency: 'EUR', portfolio_id: 1, portfolio_name: 'Default Portfolio' };
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue({ items: [txn1, txn2], total: 2 });
    api.updateTransaction
      .mockResolvedValueOnce({})
      .mockRejectedValueOnce(new Error('Validation failed'));
    render(
      <PortfolioProvider
        initialPortfolios={[
          { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
          { id: 2, name: 'P2', is_default: false, is_active: true, base_currency: 'EUR' },
        ]}
        disableFetch
      >
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByLabelText('Select all transactions on this page'));
    fireEvent.change(screen.getByLabelText('assign to portfolio'), { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    await waitFor(() => {
      expect(screen.getByText(/1 succeeded, 1 failed/i)).toBeInTheDocument();
      expect(screen.getByText(/validation failed/i)).toBeInTheDocument();
    });
  });

  it('renders mutual fund rows with scheme, folio, and NAV status', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'USD' });
    api.fetchTransactions.mockResolvedValue({
      items: [
        { id: 1, asset_symbol: 'AAPL', date: '2026-05-01', type: 'BUY', quantity: 10, price_per_share: 150, fees: 2.5, currency: 'EUR', portfolio_id: 1, portfolio_name: 'Default Portfolio' },
        {
          id: 2,
          asset_type: 'MUTUAL_FUND',
          asset_symbol: '120503',
          scheme_code: '120503',
          scheme_name: 'Test Direct Growth Fund',
          folio_number: 'FOLIO-12345',
          date: '2026-03-15',
          nav_date: '2026-03-15',
          type: 'BUY',
          units_allotted: 100,
          nav: 42.5,
          quantity: 100,
          price_per_share: 42.5,
          paid_value: 4255,
          market_value: 4250,
          fees: 5,
          currency: 'INR',
          portfolio_id: 1,
          portfolio_name: 'Default Portfolio',
          nav_verification_status: 'VERIFIED',
        },
      ],
      total: 2,
      page: 1,
      page_size: 50,
      pages: 1,
    });
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('AAPL')).toBeInTheDocument();
      expect(screen.getByText(/Test Direct Growth Fund/)).toBeInTheDocument();
      expect(screen.getByText(/Folio FOLIO-12345/)).toBeInTheDocument();
      expect(screen.getByText('NAV verified')).toBeInTheDocument();
    });
  });

  it('shows read-only NAV review states without changing recorded values', async () => {
    api.fetchPortfolios.mockResolvedValueOnce([]);
    api.getSettings.mockResolvedValueOnce({ display_currency: 'INR' });
    const mf = (id, extra) => ({
      id, asset_type: 'MUTUAL_FUND', asset_symbol: '120503', scheme_code: '120503',
      scheme_name: `Fund ${id}`, folio_number: `F${id}`, date: '2026-03-12', nav_date: '2026-03-12',
      type: 'BUY', units_allotted: 100, nav: 42.5, quantity: 100, price_per_share: 42.5,
      paid_value: 4250, market_value: 4250, fees: 0, currency: 'INR', portfolio_id: 1,
      portfolio_name: 'Default Portfolio', ...extra,
    });
    api.fetchTransactions.mockResolvedValue({
      items: [
        mf(1, { nav_source: 'PROVISIONAL_USER', nav_provisional: true, nav_verification_status: 'NAV_MISSING',
          nav_review: { review_class: 'provisional', reviewable: false, cached_nav: null, nav_difference: null } }),
        mf(2, { nav_source: 'PROVISIONAL_USER', nav_provisional: true, nav_verification_status: 'NAV_MISMATCH',
          provisional_superseded_by_cache: true,
          nav_review: { review_class: 'cached_discrepancy', reviewable: true, cached_nav: 43, nav_difference: 0.5 } }),
        mf(3, { nav_source: 'UNKNOWN', nav_verification_status: 'NAV_MISSING',
          nav_review: { review_class: 'legacy', reviewable: false, cached_nav: null, nav_difference: null } }),
        mf(4, { nav_source: 'PROVIDER_CACHE', nav_verification_status: 'NAV_MISSING',
          nav_review: { review_class: 'missing', reviewable: false, cached_nav: null, nav_difference: null } }),
        mf(5, { nav_source: 'PROVIDER_CACHE', nav_verification_status: 'VERIFIED', nav_review: null }),
      ],
      total: 5, page: 1, page_size: 50, pages: 1,
    });
    render(
      <PortfolioProvider>
        <Transactions />
      </PortfolioProvider>
    );
    expect(await screen.findByText('Provisional NAV — awaiting provider')).toBeInTheDocument();
    expect(screen.getByText('Provider NAV now available — review')).toBeInTheDocument();
    expect(screen.getByText('Legacy NAV — no provider NAV')).toBeInTheDocument();
    expect(screen.getByText('Provider NAV no longer cached')).toBeInTheDocument();
    const verifiedRow = screen.getByText('Fund 5 (120503)').closest('tr');
    expect(within(verifiedRow).getByText('NAV verified')).toBeInTheDocument();
    expect(within(verifiedRow).queryByText(/review|awaiting|legacy/i)).toBeNull();
    const supersededRow = screen.getByText('Fund 2 (120503)').closest('tr');
    expect(within(supersededRow).getAllByText(/42\.50/).length).toBeGreaterThan(0);
    expect(api.updateTransaction).not.toHaveBeenCalled();
  });

  describe('Column filters', () => {
    function renderWithFilters() {
      return render(
        <PortfolioProvider
          initialPortfolios={[
            { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
            { id: 2, name: 'P2', is_default: false, is_active: true, base_currency: 'EUR' },
          ]}
          initialDisplayCurrency="EUR"
          disableFetch
        >
          <Transactions />
        </PortfolioProvider>
      );
    }

    beforeEach(() => {
      api.fetchTransactions.mockResolvedValue(mockTransactions);
      api.fetchTransactionFilterOptions.mockResolvedValue({
        portfolios: [
          { id: 1, name: 'Default Portfolio' },
          { id: 2, name: 'P2' },
        ],
        symbols: ['AAPL', 'MSFT', '120503'],
      });
    });

    it('renders filter controls and activity ledger section', async () => {
      renderWithFilters();
      await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
      expect(screen.getByLabelText('Filter by portfolio')).toBeInTheDocument();
      expect(screen.getByLabelText('Filter by symbol')).toBeInTheDocument();
      expect(screen.getByLabelText('Date filter mode')).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: 'Activity ledger' })).toBeInTheDocument();
    });

    it('selecting a portfolio filter calls API with portfolio_id and resets to page 1', async () => {
      renderWithFilters();
      await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
      fireEvent.change(screen.getByLabelText('Filter by portfolio'), { target: { value: '2' } });
      await waitFor(() => {
        expect(api.fetchTransactions).toHaveBeenLastCalledWith(
          1,
          50,
          expect.objectContaining({ portfolio_id: 2 }),
          NO_FILTERS
        );
      });
    });

    it('selecting a symbol filter calls API with symbols', async () => {
      renderWithFilters();
      await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
      fireEvent.click(screen.getByLabelText('Filter by symbol'));
      fireEvent.click(screen.getByRole('checkbox', { name: 'MSFT' }));
      await waitFor(() => {
        expect(api.fetchTransactions).toHaveBeenLastCalledWith(
          1,
          50,
          expect.any(Object),
          expect.objectContaining({ symbols: ['MSFT'] })
        );
      });
    });

    it('searching narrows the symbol option list', async () => {
      renderWithFilters();
      await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
      fireEvent.click(screen.getByLabelText('Filter by symbol'));
      fireEvent.change(screen.getByLabelText('Search symbols'), { target: { value: 'ms' } });
      expect(screen.getByRole('checkbox', { name: 'MSFT' })).toBeInTheDocument();
      expect(screen.queryByRole('checkbox', { name: 'AAPL' })).not.toBeInTheDocument();
    });

    it('earlier than date sends date_to', async () => {
      renderWithFilters();
      await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
      fireEvent.change(screen.getByLabelText('Date filter mode'), { target: { value: 'before' } });
      fireEvent.change(screen.getByLabelText('Date value'), { target: { value: '2026-03-01' } });
      await waitFor(() => {
        expect(api.fetchTransactions).toHaveBeenLastCalledWith(
          1,
          50,
          expect.any(Object),
          expect.objectContaining({ date_from: null, date_to: '2026-03-01' })
        );
      });
    });

    it('later than date sends date_from', async () => {
      renderWithFilters();
      await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
      fireEvent.change(screen.getByLabelText('Date filter mode'), { target: { value: 'after' } });
      fireEvent.change(screen.getByLabelText('Date value'), { target: { value: '2026-03-01' } });
      await waitFor(() => {
        expect(api.fetchTransactions).toHaveBeenLastCalledWith(
          1,
          50,
          expect.any(Object),
          expect.objectContaining({ date_from: '2026-03-01', date_to: null })
        );
      });
    });

    it('between dates sends date_from and date_to', async () => {
      renderWithFilters();
      await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
      fireEvent.change(screen.getByLabelText('Date filter mode'), { target: { value: 'between' } });
      fireEvent.change(screen.getByLabelText('Date from'), { target: { value: '2026-01-01' } });
      fireEvent.change(screen.getByLabelText('Date to'), { target: { value: '2026-06-01' } });
      await waitFor(() => {
        expect(api.fetchTransactions).toHaveBeenLastCalledWith(
          1,
          50,
          expect.any(Object),
          expect.objectContaining({ date_from: '2026-01-01', date_to: '2026-06-01' })
        );
      });
    });

    it('does not call API when between range is invalid (from > to)', async () => {
      renderWithFilters();
      await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
      fireEvent.change(screen.getByLabelText('Date filter mode'), { target: { value: 'between' } });
      fireEvent.change(screen.getByLabelText('Date from'), { target: { value: '2026-06-01' } });
      fireEvent.change(screen.getByLabelText('Date to'), { target: { value: '2026-01-01' } });
      await waitFor(() => {
        expect(screen.getByRole('alert')).toBeInTheDocument();
      });
      const invalidCall = api.fetchTransactions.mock.calls.some(
        (c) => c[3]?.date_from === '2026-06-01' && c[3]?.date_to === '2026-01-01'
      );
      expect(invalidCall).toBe(false);
    });

    it('pagination preserves active filters', async () => {
      api.fetchTransactions.mockImplementation((page) =>
        Promise.resolve(makePagedResponse({ page }))
      );
      renderWithFilters();
      await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
      fireEvent.click(screen.getByLabelText('Filter by symbol'));
      fireEvent.click(screen.getByRole('checkbox', { name: 'AAPL' }));
      await waitFor(() => {
        expect(api.fetchTransactions).toHaveBeenLastCalledWith(
          1,
          50,
          expect.any(Object),
          expect.objectContaining({ symbols: ['AAPL'] })
        );
      });
      fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
      await waitFor(() => {
        expect(api.fetchTransactions).toHaveBeenLastCalledWith(
          2,
          50,
          expect.any(Object),
          expect.objectContaining({ symbols: ['AAPL'] })
        );
      });
    });

    it('Clear filters resets all filters and refetches', async () => {
      renderWithFilters();
      await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
      fireEvent.change(screen.getByLabelText('Filter by portfolio'), { target: { value: '2' } });
      await waitFor(() => {
        expect(screen.getByRole('button', { name: 'Clear filters' })).toBeInTheDocument();
      });
      fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
      await waitFor(() => {
        expect(api.fetchTransactions).toHaveBeenLastCalledWith(
          1,
          50,
          expect.objectContaining({ portfolio_scope: 'all' }),
          NO_FILTERS
        );
      });
      expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();
    });

    it('shows active filter chips', async () => {
      renderWithFilters();
      await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
      fireEvent.click(screen.getByLabelText('Filter by symbol'));
      fireEvent.click(screen.getByRole('checkbox', { name: 'MSFT' }));
      await waitFor(() => {
        expect(screen.getByLabelText('Active filters')).toBeInTheDocument();
        expect(screen.getByLabelText('Remove symbol MSFT')).toBeInTheDocument();
      });
    });
  });
});

describe('Transactions cash entry from Add Transaction modal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.fetchTransactionFilterOptions.mockResolvedValue({ portfolios: [], symbols: [] });
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    api.getSettings.mockResolvedValue({ display_currency: 'EUR' });
    api.fetchPortfolios.mockResolvedValue([]);
  });

  it('shows cash preview modal when preview reports shortfalls', async () => {
    const file = new File(['csv'], 'rows.csv', { type: 'text/csv' });
    api.previewCsvImportCash.mockResolvedValueOnce({
      cash_aware: true,
      can_import_without_deposits: false,
      shortfalls: [
        {
          portfolio_id: 1,
          portfolio_name: 'Default Portfolio',
          date: '2026-06-04',
          currency: 'EUR',
          required: 1005,
          available_before: 0,
          shortfall: 1005,
          reason: 'BUY AAPL',
        },
      ],
      proposed_deposits: [
        {
          portfolio_id: 1,
          portfolio_name: 'Default Portfolio',
          date: '2026-06-04',
          currency: 'EUR',
          amount: 1005,
        },
      ],
      row_errors: [],
      summary: {
        rows: 1,
        cash_aware_rows: 1,
        proposed_deposit_count: 1,
        total_shortfall_by_currency: [{ currency: 'EUR', amount: 1005 }],
      },
    });

    render(
        <PortfolioProvider
          initialPortfolios={[
            { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR', cash_aware_enabled: true },
          ]}
          initialSelection={{ mode: 'portfolio', id: 1, name: 'Default Portfolio' }}
          disableFetch
        >
          <Transactions />
        </PortfolioProvider>
    );

    await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
    const input = document.querySelector('.transactions-page__file-input');
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => {
      expect(screen.getByText('This import requires additional cash')).toBeInTheDocument();
      expect(screen.getByText(/Add required cash deposits and import all rows/)).toBeInTheDocument();
      expect(api.importTransactionsCsv).not.toHaveBeenCalled();
    });
  });

  it('confirmed CSV import sends cash confirmation flags', async () => {
    const file = new File(['csv'], 'rows.csv', { type: 'text/csv' });
    api.previewCsvImportCash.mockResolvedValueOnce({
      cash_aware: true,
      can_import_without_deposits: false,
      proposed_deposits: [{ portfolio_id: 1, date: '2026-06-04', currency: 'EUR', amount: 1005 }],
      shortfalls: [],
      row_errors: [],
      summary: { rows: 1, cash_aware_rows: 1, proposed_deposit_count: 1, total_shortfall_by_currency: [] },
    });
    api.importTransactionsCsv.mockResolvedValueOnce({ success: true, imported_count: 1, errors: [] });

    render(
        <PortfolioProvider
          initialPortfolios={[
            { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
          ]}
          initialSelection={{ mode: 'portfolio', id: 1, name: 'Default Portfolio' }}
          disableFetch
        >
          <Transactions />
        </PortfolioProvider>
    );

    await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
    fireEvent.change(document.querySelector('.transactions-page__file-input'), {
      target: { files: [file] },
    });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Add required cash deposits and import all rows/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: /Add required cash deposits and import all rows/i }));

    await waitFor(() => {
      expect(api.importTransactionsCsv).toHaveBeenCalledWith(file, 1, {
        createCashDeposits: true,
        cashPreviewConfirmed: true,
      });
      expect(screen.getByText(/Imported 1 transactions/)).toBeInTheDocument();
    });
  });

  it('legacy cash preview allows direct import without modal', async () => {
    const file = new File(['csv'], 'rows.csv', { type: 'text/csv' });
    api.previewCsvImportCash.mockResolvedValueOnce({
      cash_aware: false,
      can_import_without_deposits: true,
      shortfalls: [],
      proposed_deposits: [],
      row_errors: [],
      summary: { rows: 1, cash_aware_rows: 0, proposed_deposit_count: 0, total_shortfall_by_currency: [] },
    });
    api.importTransactionsCsv.mockResolvedValueOnce({ success: true, imported_count: 1, errors: [] });

    render(
        <PortfolioProvider
          initialPortfolios={[
            { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR', cash_aware_enabled: false },
          ]}
          initialSelection={{ mode: 'portfolio', id: 1, name: 'Default Portfolio' }}
          disableFetch
        >
          <Transactions />
        </PortfolioProvider>
    );

    await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
    fireEvent.change(document.querySelector('.transactions-page__file-input'), {
      target: { files: [file] },
    });

    await waitFor(() => {
      expect(api.importTransactionsCsv).toHaveBeenCalledWith(file, 1);
      expect(screen.queryByText('This import requires additional cash')).not.toBeInTheDocument();
    });
  });

  it('records cash deposit without refetching asset transactions', async () => {
    api.createCashDeposit.mockResolvedValueOnce({});
    const fetchCountBefore = 0;

    render(
        <PortfolioProvider
          initialPortfolios={[
            { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
          ]}
          initialSelection={{ mode: 'portfolio', id: 1, name: 'Default Portfolio' }}
          disableFetch
        >
          <Transactions />
        </PortfolioProvider>
    );

    await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
    const callsAfterLoad = api.fetchTransactions.mock.calls.length;

    fireEvent.click(screen.getByRole('button', { name: 'Add Transaction' }));
    fireEvent.change(screen.getByLabelText('record type'), { target: { value: 'CASH' } });
    fireEvent.change(document.getElementById('txn-modal-cash-amount'), { target: { value: '500' } });
    fireEvent.click(screen.getByRole('button', { name: 'Record deposit' }));

    await waitFor(() => {
      expect(api.createCashDeposit).toHaveBeenCalled();
      expect(screen.getByText(/Deposit recorded/)).toBeInTheDocument();
      expect(screen.getByRole('link', { name: /View cash ledger on Cash page/i })).toHaveAttribute(
        'href',
        '/cash'
      );
    });
    expect(api.fetchTransactions.mock.calls.length).toBe(callsAfterLoad);
    expect(fetchCountBefore).toBe(0);
  });

  it('shows success banner after add-and-continue purchase', async () => {
    const purchaseShortfallError = new TransactionApiError(
      'Insufficient cash balance for purchase.',
      { required: 1005, available: 500, shortfall: 505, currency: 'EUR' }
    );
    api.createTransaction
      .mockRejectedValueOnce(purchaseShortfallError)
      .mockResolvedValueOnce({ id: 10 });
    api.createCashDeposit.mockResolvedValueOnce({});

    render(
        <PortfolioProvider
          initialPortfolios={[
            { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
          ]}
          initialSelection={{ mode: 'portfolio', id: 1, name: 'Default Portfolio' }}
          disableFetch
        >
          <Transactions />
        </PortfolioProvider>
    );

    await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
    const callsAfterLoad = api.fetchTransactions.mock.calls.length;

    fireEvent.click(screen.getByRole('button', { name: 'Add Transaction' }));
    const symbolInput = document.querySelector('.modal-content input[name="asset_symbol"]');
    fireEvent.change(symbolInput, { target: { value: 'MSFT' } });
    fireEvent.click(await screen.findByRole('option', {name: /MSFT.*Test listing/}));
    fireEvent.change(document.querySelector('.modal-content input[name="quantity"]'), {
      target: { value: '5' },
    });
    fireEvent.change(document.querySelector('.modal-content input[name="price_per_share"]'), {
      target: { value: '100' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Add missing cash and continue' })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Add missing cash and continue' }));

    await waitFor(() => {
      expect(screen.getByText('Cash deposit added and purchase recorded.')).toBeInTheDocument();
      expect(api.fetchTransactions.mock.calls.length).toBeGreaterThan(callsAfterLoad);
    });
  });

  it('normal asset save still refreshes transactions without cash banner message', async () => {
    api.createTransaction.mockResolvedValueOnce({ id: 11 });

    render(
        <PortfolioProvider
          initialPortfolios={[
            { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
          ]}
          initialSelection={{ mode: 'portfolio', id: 1, name: 'Default Portfolio' }}
          disableFetch
        >
          <Transactions />
        </PortfolioProvider>
    );

    await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
    const callsAfterLoad = api.fetchTransactions.mock.calls.length;

    fireEvent.click(screen.getByRole('button', { name: 'Add Transaction' }));
    fireEvent.change(document.querySelector('.modal-content input[name="asset_symbol"]'), {
      target: { value: 'TSLA' },
    });
    fireEvent.click(await screen.findByRole('option', {name: /TSLA.*Test listing/}));
    fireEvent.change(document.querySelector('.modal-content input[name="quantity"]'), {
      target: { value: '1' },
    });
    fireEvent.change(document.querySelector('.modal-content input[name="price_per_share"]'), {
      target: { value: '10' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      expect(api.fetchTransactions.mock.calls.length).toBeGreaterThan(callsAfterLoad);
    });
    expect(screen.queryByText('Cash deposit added and purchase recorded.')).not.toBeInTheDocument();
  });

  it('closes a saved pending purchase and retries a failed one without a second request id', async () => {
    api.fetchTransactions.mockResolvedValue(mockTransactions);
    api.getCachedMutualFundNav.mockResolvedValue({ status: 'missing', nav: null });
    api.listOwnedMutualFundFolios.mockResolvedValue({ folios: [] });
    api.searchMutualFundSchemes.mockResolvedValue({
      query: 'tes',
      results: [{
        scheme_code: '120503',
        scheme_name: 'Test Fund',
        fund_house: 'Test AMC',
      }],
      truncated: false,
    });
    api.createPendingMfPurchase
      .mockRejectedValueOnce(new Error('Insufficient cash balance for purchase.'))
      .mockResolvedValueOnce({ id: 4, replayed: true });

    render(
      <PortfolioProvider
        initialPortfolios={[
          { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
        ]}
        initialSelection={{ mode: 'portfolio', id: 1, name: 'Default Portfolio' }}
        disableFetch
      >
        <Transactions />
      </PortfolioProvider>
    );
    await waitFor(() => expect(screen.getByText('AAPL')).toBeInTheDocument());
    const callsAfterLoad = api.fetchTransactions.mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: 'Add Transaction' }));
    fireEvent.change(screen.getByLabelText('record type'), { target: { value: 'MUTUAL_FUND' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Scheme name' }), { target: { value: 'tes' } });
    fireEvent.click(await screen.findByRole('option', { name: /120503/ }));
    fireEvent.change(document.querySelector('.modal-content input[name="folio_number"]'), {
      target: { value: '007' },
    });
    fireEvent.change(document.querySelector('.modal-content input[name="investment_date"]'), {
      target: { value: '2026-03-01' },
    });
    fireEvent.change(document.querySelector('.modal-content input[name="paid_value"]'), {
      target: { value: '1000' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save pending purchase' }));
    expect(await screen.findByText('Insufficient cash balance for purchase.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save pending purchase' })).toBeInTheDocument();
    expect(api.fetchTransactions.mock.calls.length).toBe(callsAfterLoad);

    fireEvent.click(screen.getByRole('button', { name: 'Save pending purchase' }));
    expect(await screen.findByText('Pending purchase recorded.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save pending purchase' })).not.toBeInTheDocument();
    expect(api.createPendingMfPurchase).toHaveBeenCalledTimes(2);
    expect(api.createPendingMfPurchase.mock.calls[0][0].client_request_id)
      .toBe(api.createPendingMfPurchase.mock.calls[1][0].client_request_id);
    expect(api.fetchTransactions.mock.calls.length).toBeGreaterThan(callsAfterLoad);
  });

  it('reloads the filtered ledger after review completion without another post', async () => {
    const held = {
      id: 1,
      asset_type: 'MUTUAL_FUND',
      asset_symbol: '120503',
      scheme_code: '120503',
      scheme_name: 'Held Fund',
      folio_number: '001',
      date: '2026-01-01',
      type: 'BUY',
      units_allotted: 10,
      nav: 40,
      paid_value: 400,
      fees: 0,
      currency: 'INR',
      portfolio_id: 1,
      portfolio_name: 'Default Portfolio',
    };
    const created = {
      ...held,
      id: 9,
      scheme_name: 'Pending Fund',
      folio_number: '007',
      date: '2026-03-10',
      units_allotted: 25,
      paid_value: 1000,
    };
    let completed = false;
    api.fetchTransactionFilterOptions.mockResolvedValue({
      portfolios: [{ id: 1, name: 'Default Portfolio' }],
      symbols: ['120503', 'AAPL'],
    });
    api.fetchTransactions.mockImplementation((_page, _size, _scope, filters) => {
      const symbols = filters?.symbols ?? [];
      const visible = symbols.length === 0 || symbols.includes('120503');
      const items = !visible ? [] : (completed ? [held, created] : [held]);
      return Promise.resolve({
        items,
        total: items.length,
        page: 1,
        page_size: 50,
        pages: 1,
      });
    });
    api.fetchTransactionReview.mockImplementation(() => Promise.resolve(completed ? {
      portfolio_scope: 'all',
      portfolio_id: null,
      count: 0,
      transactions: [],
    } : {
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
    }));
    api.previewPendingMfCompletion.mockResolvedValue({
      nav: '40.000000',
      market_value: '1000.0000',
      paid_value: '1000.0000',
      difference: '0.0000',
      direction: 'exact',
      ready: true,
      revision: 'rev-1',
      writes: false,
    });
    api.completePendingMfPurchase.mockImplementation(async () => {
      completed = true;
      return { transaction_id: 9, replayed: false };
    });

    render(
      <PortfolioProvider
        initialPortfolios={[
          { id: 1, name: 'Default Portfolio', is_default: true, is_active: true, base_currency: 'EUR' },
        ]}
        disableFetch
      >
        <Transactions />
      </PortfolioProvider>
    );
    expect(await screen.findByText('Held Fund (120503)')).toBeInTheDocument();
    expect(await screen.findByText('Units allotted are not known yet.')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Filter by symbol'));
    fireEvent.click(screen.getByRole('checkbox', { name: '120503' }));
    await waitFor(() => {
      expect(api.fetchTransactions).toHaveBeenLastCalledWith(
        1,
        50,
        expect.any(Object),
        expect.objectContaining({ symbols: ['120503'] })
      );
    });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select transaction 1' }));
    expect(screen.getByText('1 selected')).toBeInTheDocument();
    const postsBefore = api.completePendingMfPurchase.mock.calls.length;
    const fetchesBefore = api.fetchTransactions.mock.calls.length;

    fireEvent.change(screen.getByLabelText('Statement units for Pending Fund'), { target: { value: '25' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview completion' }));
    expect(await screen.findByText(/Difference 0.0000/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm completion' }));

    expect(await screen.findByText('Pending Fund (120503)')).toBeInTheDocument();
    expect(screen.getByText('Held Fund (120503)')).toBeInTheDocument();
    expect(await screen.findByText('No transactions require review.')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Select transaction 1' })).toBeChecked();
    expect(screen.getByText('1 selected')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Clear filters' })).toBeInTheDocument();
    expect(api.completePendingMfPurchase).toHaveBeenCalledTimes(postsBefore + 1);
    expect(api.fetchTransactions).toHaveBeenLastCalledWith(
      1,
      50,
      expect.any(Object),
      expect.objectContaining({ symbols: ['120503'] })
    );
    expect(api.fetchTransactions.mock.calls.length).toBeGreaterThan(fetchesBefore);
  });
});
