import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import Layout from '../components/Layout';
import Dashboard from './Dashboard';
import Assets from './Assets';
import Settings from './Settings';
import { PortfolioProvider } from '../portfolioContext';
import { AuthProvider } from '../authContext';
import { ThemeProvider } from '../themeContext';
import * as api from '../api';

vi.mock('../api', () => ({
  fetchPortfolios: vi.fn(),
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
  invalidateDashboardSummaryCache: vi.fn(),
  fetchDashboardSummary: vi.fn(),
  fetchDashboardValuationPair: vi.fn(),
  fetchDashboardLinkedRange: vi.fn(),
  checkDashboardValuationPair: vi.fn(),
  fetchPortfolioPerformance: vi.fn(),
  fetchAllocationHistory: vi.fn(),
  fetchNetContributions: vi.fn(),
  fetchReconciliationReport: vi.fn(),
  fetchTransactionReview: vi.fn(),
  fetchBenchmarkIndices: vi.fn(),
  getPortfolioMetricSheet: vi.fn(),
  fetchHoldings: vi.fn(),
  fundCategoryRequest: vi.fn(),
  ensureCsrfCookie: vi.fn(),
  fetchCurrentUser: vi.fn().mockResolvedValue({ id: 1, username: 'demo', email: 'demo@example.com' }),
  logout: vi.fn(),
  createPortfolio: vi.fn(),
  updatePortfolio: vi.fn(),
  deletePortfolio: vi.fn(),
  fetchBankAccounts: vi.fn().mockResolvedValue([]),
}));

vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }) => <div>{children}</div>,
  LineChart: ({ children }) => <div>{children}</div>,
  BarChart: ({ children }) => <div>{children}</div>,
  AreaChart: ({ children }) => <div>{children}</div>,
  Line: () => null,
  Bar: () => null,
  Area: () => null,
  Cell: () => null,
  XAxis: () => null,
  YAxis: () => null,
  CartesianGrid: () => null,
  Tooltip: () => null,
  Legend: () => null,
  PieChart: ({ children }) => <div>{children}</div>,
  Pie: () => null,
}));

const growth = {
  id: 7,
  name: 'Growth',
  is_active: true,
  base_currency: 'USD',
  is_default: false,
};

function mockDashboardReads() {
  api.fetchDashboardSummary.mockResolvedValue({
    total_invested: 0,
    current_value: 0,
    realized_pl: 0,
    unrealized_pl: 0,
    total_pl: 0,
    xirr: null,
    display_currency: 'INR',
    fx_status: 'ok',
  });
  api.fetchPortfolioPerformance.mockResolvedValue([]);
  api.fetchAllocationHistory.mockResolvedValue({ points: [], warnings: [] });
  api.fetchNetContributions.mockResolvedValue({ known_net_contributions: null });
  api.fetchReconciliationReport.mockResolvedValue({ status: 'needs_review', warnings: [] });
  api.fetchTransactionReview.mockResolvedValue({
    portfolio_scope: 'single',
    portfolio_id: 7,
    count: 0,
    transactions: [],
  });
  api.fetchBenchmarkIndices.mockResolvedValue([]);
  api.getPortfolioMetricSheet.mockResolvedValue({ metrics: {}, warnings: [] });
}

function renderApp(path) {
  return render(
    <ThemeProvider>
      <AuthProvider>
        <MemoryRouter initialEntries={[path]}>
          <PortfolioProvider>
            <Routes>
              <Route element={<Layout />}>
                <Route path="/dashboard" element={<Dashboard />} />
                <Route path="/assets" element={<Assets />} />
                <Route path="/settings" element={<Settings />} />
              </Route>
            </Routes>
          </PortfolioProvider>
        </MemoryRouter>
      </AuthProvider>
    </ThemeProvider>
  );
}

describe('Dashboard default portfolio bootstrap', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockDashboardReads();
    api.fetchHoldings.mockResolvedValue({ holdings: [], fx_status: 'ok' });
    api.fundCategoryRequest.mockResolvedValue({ categories: [] });
  });

  it('uses the saved Dashboard portfolio and currency on the first scoped requests', async () => {
    let resolveSettings;
    let resolvePortfolios;
    api.getSettings.mockReturnValue(
      new Promise((resolve) => {
        resolveSettings = () =>
          resolve({
            display_currency: 'INR',
            tax_rate_percentage: 0,
            dashboard_default_scope: 'portfolio',
            dashboard_default_portfolio_id: 7,
          });
      })
    );
    api.fetchPortfolios.mockReturnValue(
      new Promise((resolve) => {
        resolvePortfolios = () => resolve([growth]);
      })
    );

    renderApp('/dashboard');

    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    resolveSettings();
    await waitFor(() => {
      expect(api.getSettings).toHaveBeenCalled();
    });
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();

    resolvePortfolios();

    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalled();
    });
    expect(api.fetchDashboardSummary.mock.calls[0][0]).toEqual({
      portfolio_id: 7,
      display_currency: 'INR',
    });
    expect(api.fetchDashboardSummary).not.toHaveBeenCalledWith(
      expect.objectContaining({ portfolio_scope: 'all' }),
      expect.anything()
    );
    expect(api.updateSettings).not.toHaveBeenCalled();
    expect(screen.getByLabelText('portfolio-view')).toHaveValue('portfolio:7');
  });

  it('applies the saved default when portfolios arrive before settings', async () => {
    let resolveSettings;
    api.fetchPortfolios.mockResolvedValue([growth]);
    api.getSettings.mockReturnValue(
      new Promise((resolve) => {
        resolveSettings = () =>
          resolve({
            display_currency: 'INR',
            dashboard_default_scope: 'portfolio',
            dashboard_default_portfolio_id: 7,
          });
      })
    );

    renderApp('/dashboard');
    await waitFor(() => {
      expect(api.fetchPortfolios).toHaveBeenCalled();
    });
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    resolveSettings();

    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalledWith(
        { portfolio_id: 7, display_currency: 'INR' },
        expect.anything()
      );
    });
    expect(api.updateSettings).not.toHaveBeenCalled();
  });

  it('falls back to All Portfolios when the saved id is not an owned active choice', async () => {
    api.fetchPortfolios.mockResolvedValue([growth]);
    api.getSettings.mockResolvedValue({
      display_currency: 'EUR',
      dashboard_default_scope: 'portfolio',
      dashboard_default_portfolio_id: 99,
    });

    renderApp('/dashboard');

    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalled();
    });
    expect(api.fetchDashboardSummary.mock.calls[0][0]).toEqual({
      portfolio_scope: 'all',
      display_currency: 'EUR',
    });
    expect(api.fetchDashboardSummary).not.toHaveBeenCalledWith(
      expect.objectContaining({ portfolio_id: 99 }),
      expect.anything()
    );
    expect(screen.getByLabelText('portfolio-view')).toHaveValue('all');
  });

  it('does not apply the Dashboard default on a fresh Assets visit', async () => {
    api.fetchPortfolios.mockResolvedValue([growth]);
    api.getSettings.mockResolvedValue({
      display_currency: 'INR',
      dashboard_default_scope: 'portfolio',
      dashboard_default_portfolio_id: 7,
    });

    renderApp('/assets');

    await waitFor(() => {
      expect(api.fetchHoldings).toHaveBeenCalled();
    });
    expect(api.fetchHoldings.mock.calls[0][0]).toEqual({
      portfolio_scope: 'all',
      display_currency: 'INR',
    });
    expect(screen.getByLabelText('portfolio-view')).toHaveValue('all');
  });

  it('lets Settings save an explicit Dashboard default without treating header browsing as a save', async () => {
    api.fetchPortfolios.mockResolvedValue([growth]);
    api.getSettings.mockResolvedValue({
      tax_rate_percentage: 10,
      display_currency: 'EUR',
      dashboard_default_scope: 'all',
      dashboard_default_portfolio_id: null,
    });
    api.updateSettings.mockResolvedValue({
      tax_rate_percentage: 10,
      display_currency: 'EUR',
      dashboard_default_scope: 'portfolio',
      dashboard_default_portfolio_id: 7,
    });

    renderApp('/settings');
    const select = await screen.findByLabelText(/dashboard default portfolio/i);
    fireEvent.change(select, { target: { value: 'portfolio:7' } });
    fireEvent.click(screen.getByRole('button', { name: /save settings/i }));

    await waitFor(() => {
      expect(api.updateSettings).toHaveBeenCalledWith(
        expect.objectContaining({
          dashboard_default_scope: 'portfolio',
          dashboard_default_portfolio_id: 7,
        })
      );
    });
  });

  it('uses a newly saved Dashboard default after Settings navigation without a guessed first request', async () => {
    api.fetchPortfolios.mockResolvedValue([growth]);
    api.getSettings.mockResolvedValue({
      tax_rate_percentage: 10,
      display_currency: 'INR',
      dashboard_default_scope: 'all',
      dashboard_default_portfolio_id: null,
    });
    api.updateSettings.mockResolvedValue({
      tax_rate_percentage: 10,
      display_currency: 'INR',
      dashboard_default_scope: 'portfolio',
      dashboard_default_portfolio_id: 7,
    });

    renderApp('/settings');
    const select = await screen.findByLabelText(/dashboard default portfolio/i);
    fireEvent.change(select, { target: { value: 'portfolio:7' } });
    fireEvent.click(screen.getByRole('button', { name: /save settings/i }));

    await waitFor(() => {
      expect(screen.getByText(/settings saved/i)).toBeInTheDocument();
    });
    expect(api.updateSettings).toHaveBeenCalledTimes(1);

    api.fetchDashboardSummary.mockClear();
    fireEvent.click(screen.getByRole('link', { name: /^dashboard$/i }));

    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalled();
    });
    expect(api.fetchDashboardSummary.mock.calls[0][0]).toEqual({
      portfolio_id: 7,
      display_currency: 'INR',
    });
    expect(api.fetchDashboardSummary).not.toHaveBeenCalledWith(
      expect.objectContaining({ portfolio_scope: 'all' }),
      expect.anything()
    );
    expect(screen.getByLabelText('portfolio-view')).toHaveValue('portfolio:7');
  });

  it('does not let a stale initial settings GET override a successful Settings save', async () => {
    let resolveProviderSettings;
    let settingsReads = 0;
    api.fetchPortfolios.mockResolvedValue([growth]);
    api.getSettings.mockImplementation(() => {
      settingsReads += 1;
      if (settingsReads === 1) {
        return Promise.resolve({
          tax_rate_percentage: 10,
          display_currency: 'INR',
          dashboard_default_scope: 'all',
          dashboard_default_portfolio_id: null,
        });
      }
      return new Promise((resolve) => {
        resolveProviderSettings = () =>
          resolve({
            tax_rate_percentage: 10,
            display_currency: 'EUR',
            dashboard_default_scope: 'all',
            dashboard_default_portfolio_id: null,
          });
      });
    });
    api.updateSettings.mockResolvedValue({
      tax_rate_percentage: 10,
      display_currency: 'INR',
      dashboard_default_scope: 'portfolio',
      dashboard_default_portfolio_id: 7,
    });

    renderApp('/settings');
    const select = await screen.findByLabelText(/dashboard default portfolio/i);
    fireEvent.change(select, { target: { value: 'portfolio:7' } });
    fireEvent.click(screen.getByRole('button', { name: /save settings/i }));
    await waitFor(() => {
      expect(screen.getByText(/settings saved/i)).toBeInTheDocument();
    });

    resolveProviderSettings();
    api.fetchDashboardSummary.mockClear();
    fireEvent.click(screen.getByRole('link', { name: /^dashboard$/i }));

    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalled();
    });
    expect(api.fetchDashboardSummary.mock.calls[0][0]).toEqual({
      portfolio_id: 7,
      display_currency: 'INR',
    });
  });

  it('preserves header browsing when Settings saves tax without changing the Dashboard default', async () => {
    api.fetchPortfolios.mockResolvedValue([
      growth,
      { id: 8, name: 'Income', is_active: true, base_currency: 'INR', is_default: false },
    ]);
    api.getSettings.mockResolvedValue({
      tax_rate_percentage: 10,
      display_currency: 'INR',
      dashboard_default_scope: 'portfolio',
      dashboard_default_portfolio_id: 7,
    });
    api.updateSettings.mockImplementation(async (payload) => ({
      tax_rate_percentage: payload.tax_rate_percentage ?? 10,
      display_currency: payload.display_currency ?? 'INR',
      dashboard_default_scope: 'portfolio',
      dashboard_default_portfolio_id: 7,
    }));

    renderApp('/dashboard');
    await waitFor(() => {
      expect(screen.getByLabelText('portfolio-view')).toHaveValue('portfolio:7');
    });
    fireEvent.change(screen.getByLabelText('portfolio-view'), {
      target: { value: 'portfolio:8' },
    });
    await waitFor(() => {
      expect(screen.getByLabelText('portfolio-view')).toHaveValue('portfolio:8');
    });

    fireEvent.click(screen.getByRole('link', { name: /^settings$/i }));
    const tax = await screen.findByLabelText(/tax rate/i);
    fireEvent.change(tax, { target: { value: '18' } });
    fireEvent.click(screen.getByRole('button', { name: /save settings/i }));
    await waitFor(() => {
      expect(screen.getByText(/settings saved/i)).toBeInTheDocument();
    });
    expect(api.updateSettings).toHaveBeenCalledTimes(1);
    expect(api.updateSettings.mock.calls[0][0]).not.toHaveProperty('dashboard_default_scope');
    expect(api.updateSettings.mock.calls[0][0]).not.toHaveProperty(
      'dashboard_default_portfolio_id'
    );

    fireEvent.click(screen.getByRole('link', { name: /^dashboard$/i }));
    await waitFor(() => {
      expect(screen.getByLabelText('portfolio-view')).toHaveValue('portfolio:8');
    });
    expect(api.updateSettings).toHaveBeenCalledTimes(1);
  });

  it('keeps Assets All/EUR reads when GET settings fails', async () => {
    api.fetchPortfolios.mockResolvedValue([growth]);
    api.getSettings.mockRejectedValue(new Error('Failed to load settings'));

    renderApp('/assets');

    await waitFor(() => {
      expect(api.fetchHoldings).toHaveBeenCalled();
    });
    expect(api.fetchHoldings.mock.calls[0][0]).toEqual({
      portfolio_scope: 'all',
      display_currency: 'EUR',
    });
    expect(screen.getByLabelText('portfolio-view')).toHaveValue('all');
  });

  it('shows an explicit Dashboard error and issues no scoped reads when GET settings fails', async () => {
    api.fetchPortfolios.mockResolvedValue([growth]);
    api.getSettings.mockRejectedValue(new Error('Failed to load settings'));

    renderApp('/dashboard');

    await waitFor(() => {
      expect(screen.getByText(/error loading settings/i)).toBeInTheDocument();
    });
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).not.toHaveBeenCalled();
  });

  it('shows an explicit Dashboard error when Portfolio list transport fails for a saved single scope', async () => {
    api.fetchPortfolios.mockRejectedValue(new Error('Failed to load portfolios'));
    api.getSettings.mockResolvedValue({
      display_currency: 'INR',
      dashboard_default_scope: 'portfolio',
      dashboard_default_portfolio_id: 7,
    });

    renderApp('/dashboard');

    await waitFor(() => {
      expect(screen.getByText(/failed to load portfolios/i)).toBeInTheDocument();
    });
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    expect(api.fetchDashboardSummary).not.toHaveBeenCalledWith(
      expect.objectContaining({ portfolio_scope: 'all' }),
      expect.anything()
    );
  });
});
