import { render as rtlRender, screen, waitFor, fireEvent, act, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import Dashboard from './Dashboard';
import { PortfolioProvider, usePortfolio } from '../portfolioContext';
import * as api from '../api';
import {
  __setSavedDashboardPairEnabledForTests,
} from '../savedDashboardPairFlag';

vi.mock('../api', () => ({
  fetchDashboardSummary: vi.fn(),
  fetchDashboardValuationPair: vi.fn(),
  fetchPortfolioPerformance: vi.fn(),
  fetchAllocationHistory: vi.fn(),
  fetchNetContributions: vi.fn(),
  fetchReconciliationReport: vi.fn(),
  fetchTransactionReview: vi.fn(),
  fetchBenchmarkIndices: vi.fn(),
  getPortfolioMetricSheet: vi.fn(),
  fetchPortfolios: vi.fn(),
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
  invalidateDashboardSummaryCache: vi.fn(),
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

const summary = {
  total_invested: 1000,
  current_value: 1250,
  realized_pl: 0,
  unrealized_pl: 250,
  total_pl: 250,
  xirr: 0.1,
  display_currency: 'EUR',
  fx_status: 'ok',
};

const independentSummary = {
  ...summary,
  current_value: 900,
};

const inrIndependentSummary = {
  ...independentSummary,
  current_value: 800,
  display_currency: 'INR',
};

const performance = [
  { date: '2026-03-19', value: 1200, metric: 'value', currency: 'EUR' },
  { date: '2026-03-20', value: 1250, metric: 'value', currency: 'EUR' },
];

function pairHit(overrides = {}) {
  return {
    status: 'saved',
    freshness: 'saved_not_established_current',
    version: 1,
    payload_format: 1,
    valuation_date: '2026-03-20',
    range_start: '2026-01-15',
    range_end: '2026-03-20',
    metric: 'value',
    range: '1Y',
    benchmark: null,
    display_currency: 'EUR',
    portfolio_scope: 'all',
    portfolio_id: null,
    summary,
    performance,
    ...overrides,
  };
}

function ScopeSwitch() {
  const { selectPortfolio } = usePortfolio();
  return (
    <button type="button" onClick={() => selectPortfolio(2, 'Growth')}>
      Select Growth
    </button>
  );
}

function CurrencySwitch() {
  const { setDisplayCurrency } = usePortfolio();
  return (
    <>
      <button type="button" onClick={() => setDisplayCurrency('INR')}>Use INR</button>
      <button type="button" onClick={() => setDisplayCurrency('EUR')}>Use EUR</button>
    </>
  );
}

function renderDashboard({ withSwitch = false, withCurrency = false } = {}) {
  return rtlRender(
    <MemoryRouter>
      <PortfolioProvider>
        {withSwitch ? <ScopeSwitch /> : null}
        {withCurrency ? <CurrencySwitch /> : null}
        <Dashboard />
      </PortfolioProvider>
    </MemoryRouter>
  );
}

describe('Dashboard saved valuation pair', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    __setSavedDashboardPairEnabledForTests(false);
    api.getSettings.mockResolvedValue({
      display_currency: 'EUR',
      dashboard_default_scope: 'all',
      dashboard_default_portfolio_id: null,
    });
    api.updateSettings.mockResolvedValue({ display_currency: 'EUR' });
    api.fetchPortfolios.mockResolvedValue([
      { id: 1, name: 'Default', is_active: true, base_currency: 'EUR', is_default: true },
      { id: 2, name: 'Growth', is_active: true, base_currency: 'EUR', is_default: false },
    ]);
    api.fetchDashboardSummary.mockResolvedValue(independentSummary);
    api.fetchPortfolioPerformance.mockResolvedValue([
      { date: '2026-03-20', value: 900, metric: 'value', currency: 'EUR' },
    ]);
    api.fetchAllocationHistory.mockResolvedValue({ points: [], warnings: [] });
    api.fetchNetContributions.mockResolvedValue({ known_net_contributions: null });
    api.fetchReconciliationReport.mockResolvedValue({ status: 'needs_review', warnings: [] });
    api.fetchTransactionReview.mockResolvedValue({
      portfolio_scope: 'all',
      portfolio_id: null,
      count: 0,
      transactions: [],
    });
    api.fetchBenchmarkIndices.mockResolvedValue([]);
    api.getPortfolioMetricSheet.mockResolvedValue({ metrics: {}, warnings: [] });
    api.fetchDashboardValuationPair.mockResolvedValue({ status: 'unavailable' });
  });

  afterEach(() => {
    __setSavedDashboardPairEnabledForTests(null);
    vi.useRealTimers();
  });

  it('keeps independent reads when the client flag is off', async () => {
    renderDashboard();
    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalled();
      expect(api.fetchPortfolioPerformance).toHaveBeenCalled();
    });
    expect(api.fetchDashboardValuationPair).not.toHaveBeenCalled();
    expect(screen.queryByText('Saved result. Not established current.')).toBeNull();
  });

  it('renders a verified pair together and skips competing default reads', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    renderDashboard();
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?250/);
    });
    expect(api.fetchDashboardValuationPair).toHaveBeenCalledTimes(1);
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).not.toHaveBeenCalled();
    expect(api.fetchAllocationHistory).toHaveBeenCalled();
    expect(api.getPortfolioMetricSheet).toHaveBeenCalled();
    expect(api.fetchNetContributions).toHaveBeenCalled();
  });

  it('accepts empty arrays and warning-wrapped performance payloads', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      summary: { ...summary, current_value: 0, warnings: ['Missing FX'] },
      performance: { points: [], warnings: ['Missing price'] },
    }));
    renderDashboard();
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).not.toHaveBeenCalled();
  });

  it('falls back to independent reads on miss, partial, or error', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValueOnce({
      status: 'saved',
      freshness: 'saved_not_established_current',
      summary,
    });
    renderDashboard();
    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalledTimes(1);
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledTimes(1);
    });
    expect(screen.queryByText('Saved result. Not established current.')).toBeNull();
  });

  it('falls back independently once when pair identity or shape is malformed', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      display_currency: 'USD',
      version: 0,
    }));
    renderDashboard();
    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalledTimes(1);
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledTimes(1);
    });
    expect(screen.queryByText('Saved result. Not established current.')).toBeNull();
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/900/);
  });

  it('ignores a delayed pair after the header selection changes', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    let resolvePair;
    api.fetchDashboardValuationPair.mockReturnValue(
      new Promise((resolve) => {
        resolvePair = resolve;
      })
    );
    renderDashboard({ withSwitch: true });
    await waitFor(() => expect(api.fetchDashboardValuationPair).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: 'Select Growth' }));
    resolvePair(pairHit());
    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalledWith(
        { portfolio_id: 2, display_currency: 'EUR' },
        { includeTimeseries: false }
      );
    });
    expect(screen.queryByText('Saved result. Not established current.')).toBeNull();
    expect(screen.getByLabelText('Current portfolio value').textContent).not.toMatch(/1,?250/);
  });

  it('keeps a later pair hit when a delayed independent Summary or Value History returns', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    let resolveInrSummary;
    let resolveInrPerformance;
    api.fetchDashboardValuationPair.mockImplementation((query) => {
      if (query.display_currency === 'EUR' && query.portfolio_scope === 'all') {
        return Promise.resolve(pairHit());
      }
      return Promise.resolve({ status: 'unavailable' });
    });
    api.fetchDashboardSummary.mockImplementation((query) => {
      if (query.display_currency === 'INR') {
        return new Promise((resolve) => {
          resolveInrSummary = resolve;
        });
      }
      return Promise.resolve(independentSummary);
    });
    api.fetchPortfolioPerformance.mockImplementation((_metric, _bench, _range, query) => {
      if (query.display_currency === 'INR') {
        return new Promise((resolve) => {
          resolveInrPerformance = resolve;
        });
      }
      return Promise.resolve([
        { date: '2026-03-20', value: 900, metric: 'value', currency: 'EUR' },
      ]);
    });

    renderDashboard({ withCurrency: true });
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Use INR' }));
    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalledWith(
        { portfolio_scope: 'all', display_currency: 'INR' },
        { includeTimeseries: false }
      );
    });
    fireEvent.click(screen.getByRole('button', { name: 'Use EUR' }));
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?250/);
    });

    await act(async () => {
      resolveInrSummary(inrIndependentSummary);
      resolveInrPerformance([
        { date: '2026-03-20', value: 800, metric: 'value', currency: 'INR' },
      ]);
    });
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?250/);
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
  });

  it('ignores delayed independent reads after leaving 1Y and returning to a pair hit', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    let resolveThreeYear;
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    api.fetchPortfolioPerformance.mockImplementation((_metric, _bench, range) => {
      if (range === '3Y') {
        return new Promise((resolve) => {
          resolveThreeYear = resolve;
        });
      }
      return Promise.resolve([
        { date: '2026-03-20', value: 900, metric: 'value', currency: 'EUR' },
      ]);
    });

    renderDashboard();
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    const perfRange = screen.getByRole('group', { name: 'performance-time-range' });
    fireEvent.click(within(perfRange).getByRole('button', { name: '3Y' }));
    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
        'value',
        null,
        '3Y',
        { portfolio_scope: 'all', display_currency: 'EUR' }
      );
    });
    expect(screen.queryByText('Saved result. Not established current.')).toBeNull();
    fireEvent.click(within(perfRange).getByRole('button', { name: '1Y' }));
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    await act(async () => {
      resolveThreeYear([
        { date: '2026-03-20', value: 900, metric: 'value', currency: 'EUR' },
      ]);
    });
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?250/);
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
  });

  it('falls back independently when the pair read times out', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockImplementation((_query, { signal } = {}) => (
      new Promise((_resolve, reject) => {
        signal?.addEventListener('abort', () => {
          reject(Object.assign(new Error('aborted'), { name: 'AbortError' }));
        });
      })
    ));
    renderDashboard();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    await act(async () => {
      vi.advanceTimersByTime(8000);
    });
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(api.fetchDashboardSummary).toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).toHaveBeenCalled();
    expect(screen.queryByText('Saved result. Not established current.')).toBeNull();
  });

  it('keeps non-default metrics on independent reads', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    renderDashboard();
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Cumulative Return' }));
    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
        'cumulative_return',
        null,
        '1Y',
        { portfolio_scope: 'all', display_currency: 'EUR' }
      );
    });
    expect(screen.queryByText('Saved result. Not established current.')).toBeNull();
  });
});
