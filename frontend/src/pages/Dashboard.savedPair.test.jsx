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
  fetchDashboardLinkedRange: vi.fn(),
  checkDashboardValuationPair: vi.fn(),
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

function setDocumentHidden(hidden) {
  Object.defineProperty(document, 'hidden', {
    configurable: true,
    get: () => hidden,
  });
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => (hidden ? 'hidden' : 'visible'),
  });
}

async function flushPair() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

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
  const { selectPortfolio, selectAllPortfolios } = usePortfolio();
  return (
    <>
      <button type="button" onClick={() => selectPortfolio(2, 'Growth')}>
        Select Growth
      </button>
      <button type="button" onClick={() => selectAllPortfolios()}>
        Select All
      </button>
    </>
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
    api.fetchDashboardLinkedRange.mockResolvedValue({ status: 'unavailable' });
    api.checkDashboardValuationPair.mockImplementation(async () => {
      const last = api.fetchDashboardValuationPair.mock.results.at(-1);
      if (last?.value) return last.value;
      return { status: 'unavailable' };
    });
  });

  afterEach(() => {
    __setSavedDashboardPairEnabledForTests(null);
    vi.useRealTimers();
    setDocumentHidden(false);
  });

  it('keeps independent reads when the client flag is off', async () => {
    renderDashboard();
    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalled();
      expect(api.fetchPortfolioPerformance).toHaveBeenCalled();
    });
    expect(api.fetchDashboardValuationPair).not.toHaveBeenCalled();
    expect(screen.queryByText('Saved result. Not established current.')).toBeNull();
    await waitFor(() => {
      expect(screen.getByLabelText('Current portfolio value')).toHaveAttribute(
        'data-dashboard-provenance',
        'independent'
      );
    });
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
    api.fetchDashboardLinkedRange.mockResolvedValue({ status: 'unavailable' });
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
      expect(api.fetchDashboardLinkedRange).toHaveBeenCalledWith(
        { portfolio_scope: 'all', display_currency: 'EUR' },
        '3Y',
        expect.objectContaining({ signal: expect.any(AbortSignal) })
      );
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
        'value',
        null,
        '3Y',
        { portfolio_scope: 'all', display_currency: 'EUR' }
      );
    });
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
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

  it('uses a matching saved linked range and ignores a superseded in-flight range', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    let resolveThreeYear;
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    api.fetchDashboardLinkedRange.mockImplementation((_query, range) => {
      if (range === '3Y') {
        return new Promise((resolve) => {
          resolveThreeYear = resolve;
        });
      }
      if (range === '5Y') {
        return Promise.resolve({
          status: 'saved',
          freshness: 'saved_not_established_current',
          version: 1,
          payload_format: 1,
          valuation_date: '2026-03-20',
          range_start: '2021-03-20',
          range_end: '2026-03-20',
          metric: 'value',
          range: '5Y',
          benchmark: null,
          display_currency: 'EUR',
          portfolio_scope: 'all',
          portfolio_id: null,
          performance: [
            { date: '2026-03-20', value: 1500, metric: 'value', currency: 'EUR' },
          ],
          metric_sheet: {
            status: 'saved',
            freshness: 'saved_not_established_current',
            version: 1,
            range: '5Y',
            benchmark: null,
            display_currency: 'EUR',
            payload: {
              metrics: { return: { twror: 0.2 } },
              range: { code: '5Y', start: '2021-03-20', end: '2026-03-20' },
              warnings: [],
            },
          },
        });
      }
      return Promise.resolve({ status: 'unavailable' });
    });

    renderDashboard();
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    const perfRange = screen.getByRole('group', { name: 'performance-time-range' });
    fireEvent.click(within(perfRange).getByRole('button', { name: '3Y' }));
    await waitFor(() => {
      expect(api.fetchDashboardLinkedRange).toHaveBeenCalledWith(
        { portfolio_scope: 'all', display_currency: 'EUR' },
        '3Y',
        expect.objectContaining({ signal: expect.any(AbortSignal) })
      );
    });
    fireEvent.click(within(perfRange).getByRole('button', { name: '5Y' }));
    await waitFor(() => {
      expect(document.getElementById('dashboard-performance')).toHaveAttribute(
        'data-dashboard-provenance',
        'saved'
      );
      expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?500/);
    });
    await act(async () => {
      resolveThreeYear({
        status: 'saved',
        freshness: 'saved_not_established_current',
        version: 1,
        payload_format: 1,
        valuation_date: '2026-03-20',
        range_start: '2023-03-20',
        range_end: '2026-03-20',
        metric: 'value',
        range: '3Y',
        benchmark: null,
        display_currency: 'EUR',
        portfolio_scope: 'all',
        portfolio_id: null,
        performance: [
          { date: '2026-03-20', value: 1111, metric: 'value', currency: 'EUR' },
        ],
        metric_sheet: { status: 'unavailable' },
      });
    });
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-provenance',
      'saved'
    );
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?500/);
    expect(screen.getByLabelText('Chart latest value').textContent).not.toMatch(/1,?111/);
    expect(api.fetchPortfolioPerformance).not.toHaveBeenCalled();
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    fireEvent.click(within(perfRange).getByRole('button', { name: '1Y' }));
    await waitFor(() => {
      expect(document.getElementById('dashboard-performance')).toHaveAttribute(
        'data-dashboard-provenance',
        'saved'
      );
      expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?250/);
    });
  });

  it('ignores a late older linked check and keeps the current independent non-default path', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    const linkedFiveYear = {
      status: 'saved',
      freshness: 'current',
      version: 2,
      payload_format: 1,
      valuation_date: '2026-03-20',
      range_start: '2021-03-20',
      range_end: '2026-03-20',
      metric: 'value',
      range: '5Y',
      benchmark: null,
      display_currency: 'EUR',
      portfolio_scope: 'all',
      portfolio_id: null,
      performance: [
        { date: '2026-03-20', value: 1500, metric: 'value', currency: 'EUR' },
      ],
      metric_sheet: {
        status: 'saved',
        freshness: 'current',
        version: 2,
        range: '5Y',
        benchmark: null,
        display_currency: 'EUR',
        payload: {
          metrics: { return: { twror: 0.2 } },
          range: { code: '5Y', start: '2021-03-20', end: '2026-03-20' },
          warnings: [],
        },
      },
    };
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({ version: 2, freshness: 'current' }));
    api.fetchDashboardLinkedRange.mockImplementation((_query, range) => {
      if (range === '3Y') return Promise.resolve({ status: 'unavailable' });
      if (range === '5Y') return Promise.resolve(linkedFiveYear);
      return Promise.resolve({ status: 'unavailable' });
    });
    api.fetchPortfolioPerformance.mockResolvedValue([
      { date: '2026-03-20', value: 900, metric: 'value', currency: 'EUR' },
    ]);
    api.getPortfolioMetricSheet.mockResolvedValue({
      metrics: { return: { twror: 0.11 } },
      range: { code: '3Y', start: '2023-03-20', end: '2026-03-20' },
      warnings: [],
    });
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({
      version: 1,
      freshness: 'current',
      linked_range: {
        ...linkedFiveYear,
        version: 1,
        range: '3Y',
        performance: [
          { date: '2026-03-20', value: 1111, metric: 'value', currency: 'EUR' },
        ],
      },
    }));

    renderDashboard();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText('Saved result. Current.')).toBeTruthy();
    const perfRange = screen.getByRole('group', { name: 'performance-time-range' });
    fireEvent.click(within(perfRange).getByRole('button', { name: '3Y' }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/900/);
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-provenance',
      'independent'
    );
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair).toHaveBeenCalled();
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/900/);
    expect(screen.getByLabelText('Chart latest value').textContent).not.toMatch(/1,?111/);
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-provenance',
      'independent'
    );
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-freshness',
      'current'
    );
  });

  it('does not let a linked-unavailable check suppress a current independent non-default range', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({ freshness: 'current' }));
    api.fetchDashboardLinkedRange.mockResolvedValue({ status: 'unavailable' });
    api.fetchPortfolioPerformance.mockResolvedValue([
      { date: '2026-03-20', value: 900, metric: 'value', currency: 'EUR' },
    ]);
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'current',
      linked_range: { status: 'unavailable' },
    }));

    renderDashboard();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    const perfRange = screen.getByRole('group', { name: 'performance-time-range' });
    fireEvent.click(within(perfRange).getByRole('button', { name: '3Y' }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    const independentCalls = api.fetchPortfolioPerformance.mock.calls.length;
    expect(independentCalls).toBeGreaterThan(0);
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-provenance',
      'independent'
    );
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/900/);
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-provenance',
      'independent'
    );
    expect(api.fetchPortfolioPerformance.mock.calls.length).toBe(independentCalls);
  });

  it('does not label a pending held linked range as current', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    const linkedThreeYear = {
      status: 'saved',
      freshness: 'current',
      version: 1,
      payload_format: 1,
      valuation_date: '2026-03-20',
      range_start: '2023-03-20',
      range_end: '2026-03-20',
      metric: 'value',
      range: '3Y',
      benchmark: null,
      display_currency: 'EUR',
      portfolio_scope: 'all',
      portfolio_id: null,
      performance: [
        { date: '2026-03-20', value: 1400, metric: 'value', currency: 'EUR' },
      ],
      metric_sheet: {
        status: 'saved',
        freshness: 'current',
        version: 1,
        range: '3Y',
        benchmark: null,
        display_currency: 'EUR',
        payload: {
          metrics: { return: { twror: 0.31 } },
          range: { code: '3Y', start: '2023-03-20', end: '2026-03-20' },
          warnings: [],
        },
      },
    };
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({ freshness: 'current' }));
    api.fetchDashboardLinkedRange.mockResolvedValue(linkedThreeYear);
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'updating',
      linked_range: { ...linkedThreeYear, freshness: 'updating' },
    }));

    renderDashboard();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    const perfRange = screen.getByRole('group', { name: 'performance-time-range' });
    fireEvent.click(within(perfRange).getByRole('button', { name: '3Y' }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?400/);
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText('Updating saved result.')).toBeTruthy();
    expect(screen.queryByText('Saved result. Current.')).toBeNull();
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-provenance',
      'saved'
    );
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-freshness',
      'updating'
    );
  });

  it('keeps a saved linked Metric Sheet ready across pair checks and restores 1Y without a duplicate read', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    const savedMetric = (range, twror) => ({
      status: 'saved',
      freshness: 'current',
      version: 1,
      range,
      benchmark: null,
      display_currency: 'EUR',
      payload: {
        metrics: { returns: { twror } },
        range: { code: range, start: '2023-03-20', end: '2026-03-20' },
        warnings: [],
      },
    });
    const linkedThreeYear = {
      status: 'saved',
      freshness: 'current',
      version: 1,
      payload_format: 1,
      valuation_date: '2026-03-20',
      range_start: '2023-03-20',
      range_end: '2026-03-20',
      metric: 'value',
      range: '3Y',
      benchmark: null,
      display_currency: 'EUR',
      portfolio_scope: 'all',
      portfolio_id: null,
      performance: [
        { date: '2026-03-20', value: 1400, metric: 'value', currency: 'EUR' },
      ],
      metric_sheet: savedMetric('3Y', 0.31),
    };
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'current',
      metric_sheet: savedMetric('1Y', 0.12),
    }));
    api.fetchDashboardLinkedRange.mockResolvedValue(linkedThreeYear);
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'current',
      metric_sheet: savedMetric('1Y', 0.12),
      linked_range: linkedThreeYear,
    }));

    renderDashboard();
    expect(await screen.findByText('Saved result. Current.')).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByTestId('dashboard-metric-sheet-anchor')).toHaveAttribute(
        'data-dashboard-provenance',
        'saved'
      );
    });
    const metricCallsBeforeRange = api.getPortfolioMetricSheet.mock.calls.length;
    const perfRange = screen.getByRole('group', { name: 'performance-time-range' });
    fireEvent.click(within(perfRange).getByRole('button', { name: '3Y' }));
    await waitFor(() => {
      expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?400/);
      expect(screen.getByTestId('dashboard-metric-sheet-anchor')).toHaveAttribute(
        'data-dashboard-ready',
        'true'
      );
      expect(screen.getByTestId('dashboard-metric-sheet-anchor')).toHaveAttribute(
        'data-dashboard-provenance',
        'saved'
      );
    });
    await waitFor(() => {
      expect(api.checkDashboardValuationPair).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect(screen.getByTestId('dashboard-metric-sheet-anchor')).toHaveAttribute(
        'data-dashboard-ready',
        'true'
      );
      expect(screen.getByTestId('dashboard-metric-sheet-anchor')).toHaveAttribute(
        'data-dashboard-provenance',
        'saved'
      );
      expect(screen.getByText(/Quantitative Statistics · 3Y/)).toBeTruthy();
    });
    expect(api.getPortfolioMetricSheet.mock.calls.length).toBe(metricCallsBeforeRange);

    fireEvent.click(within(perfRange).getByRole('button', { name: '1Y' }));
    await waitFor(() => {
      expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?250/);
      expect(screen.getByTestId('dashboard-metric-sheet-anchor')).toHaveAttribute(
        'data-dashboard-provenance',
        'saved'
      );
      expect(screen.getByText(/Quantitative Statistics · 1Y/)).toBeTruthy();
    });
    expect(api.getPortfolioMetricSheet.mock.calls.length).toBe(metricCallsBeforeRange);
    expect(api.fetchPortfolioPerformance).not.toHaveBeenCalled();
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

  it('keeps the prior pair visible with an Updating cue, then replaces both results', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    api.checkDashboardValuationPair
      .mockResolvedValueOnce(pairHit({ freshness: 'updating', version: 1 }))
      .mockResolvedValue(pairHit({
        freshness: 'saved_not_established_current',
        version: 2,
        summary: { ...summary, current_value: 1500 },
        performance: [
          { date: '2026-03-19', value: 1400, metric: 'value', currency: 'EUR' },
          { date: '2026-03-20', value: 1500, metric: 'value', currency: 'EUR' },
        ],
      }));
    renderDashboard();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    expect(screen.getByText('Updating saved result.')).toBeTruthy();
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?250/);
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?500/);
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).not.toHaveBeenCalled();
  });

  it('falls back independently after an uncovered miss or update wait limit', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({ freshness: 'updating' }));
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({ freshness: 'updating' }));
    renderDashboard();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText('Updating saved result.')).toBeTruthy();
    await act(async () => {
      vi.advanceTimersByTime(8000);
    });
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(api.fetchDashboardSummary).toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).toHaveBeenCalled();
    expect(screen.queryByText('Updating saved result.')).toBeNull();
  });

  it('ignores a late check after the selection changes', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    let resolveCheck;
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    api.checkDashboardValuationPair.mockReturnValue(
      new Promise((resolve) => {
        resolveCheck = resolve;
      })
    );
    renderDashboard({ withSwitch: true });
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    await waitFor(() => expect(api.checkDashboardValuationPair).toHaveBeenCalled());
    fireEvent.click(screen.getByRole('button', { name: 'Select Growth' }));
    await act(async () => {
      resolveCheck(pairHit({
        version: 2,
        summary: { ...summary, current_value: 1500 },
      }));
    });
    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalledWith(
        { portfolio_id: 2, display_currency: 'EUR' },
        { includeTimeseries: false }
      );
    });
    expect(screen.queryByText('Saved result. Not established current.')).toBeNull();
    expect(screen.getByLabelText('Current portfolio value').textContent).not.toMatch(/1,?500/);
    const checkSignal = api.checkDashboardValuationPair.mock.calls[0][2]?.signal;
    expect(checkSignal).toBeInstanceOf(AbortSignal);
    expect(checkSignal.aborted).toBe(true);
  });

  it('keeps a stable saved pair labeled saved after the observation window and stops checking', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    api.checkDashboardValuationPair.mockResolvedValue(pairHit());
    renderDashboard();
    await flushPair();
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    await act(async () => {
      vi.advanceTimersByTime(8000);
      await Promise.resolve();
    });
    await flushPair();
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?250/);
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).not.toHaveBeenCalled();
    const checksAtExpiry = api.checkDashboardValuationPair.mock.calls.length;
    await act(async () => {
      vi.advanceTimersByTime(4000);
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair.mock.calls.length).toBe(checksAtExpiry);
  });

  it('aborts a stalled check at the observation window and keeps a known saved pair', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    api.checkDashboardValuationPair.mockImplementation((_query, _version, { signal } = {}) => (
      new Promise((_resolve, reject) => {
        signal?.addEventListener('abort', () => {
          reject(Object.assign(new Error('aborted'), { name: 'AbortError' }));
        });
      })
    ));
    renderDashboard();
    await flushPair();
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair).toHaveBeenCalledTimes(1);
    const checkSignal = api.checkDashboardValuationPair.mock.calls[0][2]?.signal;
    expect(checkSignal.aborted).toBe(false);
    await act(async () => {
      vi.advanceTimersByTime(7600);
      await Promise.resolve();
    });
    await flushPair();
    expect(checkSignal.aborted).toBe(true);
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).not.toHaveBeenCalled();
  });

  it('falls back independently when the observation window ends on updating or unknown', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({ freshness: 'updating' }));
    api.checkDashboardValuationPair.mockImplementation((_query, _version, { signal } = {}) => (
      new Promise((_resolve, reject) => {
        signal?.addEventListener('abort', () => {
          reject(Object.assign(new Error('aborted'), { name: 'AbortError' }));
        });
      })
    ));
    renderDashboard();
    await flushPair();
    expect(screen.getByText('Updating saved result.')).toBeTruthy();
    await act(async () => {
      vi.advanceTimersByTime(8000);
      await Promise.resolve();
    });
    await flushPair();
    expect(api.fetchDashboardSummary).toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).toHaveBeenCalled();
    expect(screen.queryByText('Updating saved result.')).toBeNull();
  });

  it('pauses checks while hidden without resetting the observation window', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    api.checkDashboardValuationPair.mockResolvedValue(pairHit());
    renderDashboard();
    await flushPair();
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    act(() => {
      setDocumentHidden(true);
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await act(async () => {
      vi.advanceTimersByTime(2000);
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair).not.toHaveBeenCalled();
    act(() => {
      setDocumentHidden(false);
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair).toHaveBeenCalledTimes(1);
    act(() => {
      setDocumentHidden(true);
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await act(async () => {
      vi.advanceTimersByTime(5600);
      await Promise.resolve();
    });
    await flushPair();
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    const checksAfterHiddenExpiry = api.checkDashboardValuationPair.mock.calls.length;
    act(() => {
      setDocumentHidden(false);
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await act(async () => {
      vi.advanceTimersByTime(2000);
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair.mock.calls.length).toBe(checksAfterHiddenExpiry);
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
  });

  it('starts a new observation window after the selection changes', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    api.checkDashboardValuationPair.mockResolvedValue(pairHit());
    renderDashboard({ withSwitch: true });
    await flushPair();
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    await act(async () => {
      vi.advanceTimersByTime(2000);
      await Promise.resolve();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Select Growth' }));
    await flushPair();
    expect(api.fetchDashboardSummary).toHaveBeenCalledWith(
      { portfolio_id: 2, display_currency: 'EUR' },
      { includeTimeseries: false }
    );
    expect(screen.queryByText('Saved result. Not established current.')).toBeNull();
    const checksAfterLeave = api.checkDashboardValuationPair.mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: 'Select All' }));
    await flushPair();
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    expect(api.fetchDashboardValuationPair.mock.calls.length).toBeGreaterThan(1);
    await act(async () => {
      vi.advanceTimersByTime(7000);
      await Promise.resolve();
    });
    await flushPair();
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    expect(api.checkDashboardValuationPair.mock.calls.length).toBeGreaterThan(checksAfterLeave);
    await act(async () => {
      vi.advanceTimersByTime(1000);
      await Promise.resolve();
    });
    await flushPair();
    const checksAtNewExpiry = api.checkDashboardValuationPair.mock.calls.length;
    await act(async () => {
      vi.advanceTimersByTime(2000);
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair.mock.calls.length).toBe(checksAtNewExpiry);
  });

  it('ignores a decreasing pair version and applies a later higher version atomically', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    api.checkDashboardValuationPair
      .mockResolvedValueOnce(pairHit({
        version: 2,
        summary: { ...summary, current_value: 1500 },
        performance: [
          { date: '2026-03-19', value: 1400, metric: 'value', currency: 'EUR' },
          { date: '2026-03-20', value: 1500, metric: 'value', currency: 'EUR' },
        ],
      }))
      .mockResolvedValueOnce(pairHit({
        version: 1,
        summary: { ...summary, current_value: 1250 },
      }))
      .mockResolvedValue(pairHit({
        version: 3,
        summary: { ...summary, current_value: 1750 },
        performance: [
          { date: '2026-03-19', value: 1600, metric: 'value', currency: 'EUR' },
          { date: '2026-03-20', value: 1750, metric: 'value', currency: 'EUR' },
        ],
      }));
    renderDashboard();
    await flushPair();
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?250/);
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?500/);
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?500/);
    expect(screen.getByLabelText('Current portfolio value').textContent).not.toMatch(/1,?250/);
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?750/);
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).not.toHaveBeenCalled();
  });

  it('uses clamped server advice and the default cadence before advice', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({ next_check_ms: 50 }));
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({ next_check_ms: 1000 }));
    renderDashboard();
    await flushPair();
    await act(async () => {
      vi.advanceTimersByTime(399);
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(1);
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair).toHaveBeenCalledTimes(1);
    await act(async () => {
      vi.advanceTimersByTime(999);
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair).toHaveBeenCalledTimes(1);
    await act(async () => {
      vi.advanceTimersByTime(1);
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair).toHaveBeenCalledTimes(2);
  });

  it('uses saved default groups and skips competing Metric Sheet and ALL Allocation reads', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      metric_sheet: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: '1Y',
        benchmark: null,
        display_currency: 'EUR',
        payload: {
          metrics: { returns: { twror: 0.12 } },
          range: { code: '1Y', start: '2026-01-15', end: '2026-03-20' },
          warnings: [],
        },
      },
      allocation_history: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: 'ALL',
        display_currency: 'EUR',
        payload: {
          currency: 'EUR',
          range: 'ALL',
          as_of: '2026-03-20',
          points: [],
          warnings: ['Allocation history uses dated holdings with current classification and inclusion policy.'],
        },
      },
    }));
    renderDashboard();
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?250/);
    });
    expect(api.getPortfolioMetricSheet).not.toHaveBeenCalled();
    expect(api.fetchAllocationHistory).not.toHaveBeenCalled();
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).not.toHaveBeenCalled();
  });

  it('falls back independently for a missing group without hiding the other hit', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      metric_sheet: { status: 'unavailable' },
      allocation_history: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: 'ALL',
        display_currency: 'EUR',
        payload: {
          currency: 'EUR',
          range: 'ALL',
          as_of: '2026-03-20',
          points: [],
          warnings: [],
        },
      },
    }));
    renderDashboard();
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    await waitFor(() => {
      expect(api.getPortfolioMetricSheet).toHaveBeenCalled();
    });
    expect(api.fetchAllocationHistory).not.toHaveBeenCalled();
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
  });

  it('keeps non-default Allocation History on the independent path', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      metric_sheet: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: '1Y',
        benchmark: null,
        display_currency: 'EUR',
        payload: {
          metrics: { returns: { twror: 0.12 } },
          range: { code: '1Y', start: '2026-01-15', end: '2026-03-20' },
        },
      },
      allocation_history: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: 'ALL',
        display_currency: 'EUR',
        payload: {
          currency: 'EUR',
          range: 'ALL',
          as_of: '2026-03-20',
          points: [],
        },
      },
    }));
    renderDashboard();
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    const allocationRange = await screen.findByRole('group', { name: 'Allocation History range' });
    fireEvent.click(within(allocationRange).getByRole('button', { name: '1Y' }));
    await waitFor(() => {
      expect(api.fetchAllocationHistory).toHaveBeenCalledWith('1Y', expect.any(Object));
    });
    expect(api.getPortfolioMetricSheet).not.toHaveBeenCalled();
  });

  it('ignores a delayed saved group after the header selection changes', async () => {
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
    resolvePair(pairHit({
      metric_sheet: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: '1Y',
        benchmark: null,
        display_currency: 'EUR',
        payload: {
          metrics: { returns: { twror: 0.99 } },
          range: { code: '1Y', start: '2026-01-15', end: '2026-03-20' },
        },
      },
      allocation_history: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: 'ALL',
        display_currency: 'EUR',
        payload: { currency: 'EUR', range: 'ALL', as_of: '2026-03-20', points: [] },
      },
    }));
    await waitFor(() => {
      expect(api.getPortfolioMetricSheet).toHaveBeenCalled();
      expect(api.fetchAllocationHistory).toHaveBeenCalled();
    });
    expect(screen.queryByText('Saved result. Not established current.')).toBeNull();
  });

  it('replaces saved groups with a newer check version and ignores a lower one', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    const firstGroups = {
      metric_sheet: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: '1Y',
        benchmark: null,
        display_currency: 'EUR',
        payload: {
          metrics: { returns: { twror: 0.1 } },
          range: { code: '1Y', start: '2026-01-15', end: '2026-03-20' },
        },
      },
      allocation_history: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: 'ALL',
        display_currency: 'EUR',
        payload: { currency: 'EUR', range: 'ALL', as_of: '2026-03-20', points: [] },
      },
    };
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      version: 2,
      next_check_ms: 400,
      ...firstGroups,
    }));
    api.checkDashboardValuationPair
      .mockResolvedValueOnce(pairHit({
        version: 1,
        summary: { ...summary, current_value: 900 },
        metric_sheet: {
          status: 'saved',
          freshness: 'saved_not_established_current',
          range: '1Y',
          benchmark: null,
          display_currency: 'EUR',
          payload: {
            metrics: { returns: { twror: 0.01 } },
            range: { code: '1Y', start: '2026-01-15', end: '2026-03-20' },
          },
        },
      }))
      .mockResolvedValueOnce(pairHit({
        version: 3,
        summary: { ...summary, current_value: 1750 },
        freshness: 'saved_not_established_current',
        ...firstGroups,
        metric_sheet: {
          status: 'saved',
          freshness: 'saved_not_established_current',
          range: '1Y',
          benchmark: null,
          display_currency: 'EUR',
          payload: {
            metrics: { returns: { twror: 0.2 } },
            range: { code: '1Y', start: '2026-01-15', end: '2026-03-20' },
          },
        },
      }));
    renderDashboard();
    await flushPair();
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?250/);
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?250/);
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?750/);
    expect(api.getPortfolioMetricSheet).not.toHaveBeenCalled();
    expect(api.fetchAllocationHistory).not.toHaveBeenCalled();
  });

  it('keeps a pending independent group when the other held group falls back', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    let resolveMetric;
    api.getPortfolioMetricSheet.mockReturnValue(
      new Promise((resolve) => {
        resolveMetric = resolve;
      })
    );
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      next_check_ms: 400,
      metric_sheet: { status: 'unavailable' },
      allocation_history: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: 'ALL',
        display_currency: 'EUR',
        payload: {
          currency: 'EUR',
          range: 'ALL',
          as_of: '2026-03-20',
          points: [],
        },
      },
    }));
    api.checkDashboardValuationPair.mockResolvedValue({ status: 'unavailable' });
    renderDashboard();
    await flushPair();
    expect(screen.getByText('Saved result. Not established current.')).toBeTruthy();
    expect(api.getPortfolioMetricSheet).toHaveBeenCalledTimes(1);
    expect(api.fetchAllocationHistory).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    await flushPair();
    expect(api.fetchDashboardSummary).toHaveBeenCalled();
    expect(api.fetchAllocationHistory).toHaveBeenCalledWith('ALL', expect.any(Object));
    await act(async () => {
      resolveMetric({
        metrics: { returns: { twror: 0.33 } },
        range: { code: '1Y', start: '2026-01-15', end: '2026-03-20' },
        warnings: [],
      });
      await Promise.resolve();
    });
    await flushPair();
    expect(api.getPortfolioMetricSheet).toHaveBeenCalledTimes(1);
    expect(
      screen.getByText('Quantitative Statistics · 1Y (2026-01-15 – 2026-03-20)')
    ).toBeTruthy();
  });

  it('falls back independently when a saved group freshness is unknown', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      metric_sheet: {
        status: 'saved',
        freshness: 'established_current',
        range: '1Y',
        benchmark: null,
        display_currency: 'EUR',
        payload: {
          metrics: { returns: { twror: 0.12 } },
          range: { code: '1Y', start: '2026-01-15', end: '2026-03-20' },
        },
      },
      allocation_history: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: 'ALL',
        display_currency: 'EUR',
        payload: {
          currency: 'EUR',
          range: 'ALL',
          as_of: '2026-03-20',
          points: [],
        },
      },
    }));
    renderDashboard();
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    await waitFor(() => {
      expect(api.getPortfolioMetricSheet).toHaveBeenCalled();
    });
    expect(api.fetchAllocationHistory).not.toHaveBeenCalled();
  });

  it('does not settle an older saved group from a lower check version', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      version: 2,
      next_check_ms: 400,
      metric_sheet: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: '1Y',
        benchmark: null,
        display_currency: 'EUR',
        payload: {
          metrics: { returns: { twror: 0.2 } },
          range: { code: '1Y', start: '2026-01-15', end: '2026-03-20' },
        },
      },
      allocation_history: {
        status: 'saved',
        freshness: 'saved_not_established_current',
        range: 'ALL',
        display_currency: 'EUR',
        payload: { currency: 'EUR', range: 'ALL', as_of: '2026-03-20', points: [] },
      },
    }));
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({
      version: 1,
      metric_sheet: { status: 'unavailable' },
      allocation_history: { status: 'unavailable' },
    }));
    renderDashboard();
    await flushPair();
    expect(
      screen.getByText('Quantitative Statistics · 1Y (2026-01-15 – 2026-03-20)')
    ).toBeTruthy();
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    await flushPair();
    expect(api.getPortfolioMetricSheet).not.toHaveBeenCalled();
    expect(api.fetchAllocationHistory).not.toHaveBeenCalled();
    expect(
      screen.getByText('Quantitative Statistics · 1Y (2026-01-15 – 2026-03-20)')
    ).toBeTruthy();
  });

  it('uses saved net contributions and separate health inputs without competing reads', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'current',
      net_contributions: {
        status: 'saved',
        freshness: 'current',
        version: 1,
        display_currency: 'EUR',
        payload: {
          currency: 'EUR',
          net_contributions: 250,
          coverage_status: 'needs_review',
          warnings: [],
        },
      },
      reconciliation: {
        status: 'saved',
        freshness: 'current',
        version: 1,
        display_currency: 'EUR',
        payload: { status: 'needs_review', revision: 'abc', warnings: [] },
      },
      transaction_review: {
        status: 'saved',
        freshness: 'current',
        version: 1,
        payload: {
          portfolio_scope: 'all',
          portfolio_id: null,
          count: 2,
          transactions: [],
        },
      },
    }));
    renderDashboard();
    expect(await screen.findByText('Saved result. Current.')).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByText('Contribution coverage — Needs review')).toBeTruthy();
      expect(screen.getByText('2 transactions require review')).toBeTruthy();
    });
    expect(api.fetchNetContributions).not.toHaveBeenCalled();
    expect(api.fetchReconciliationReport).not.toHaveBeenCalled();
    expect(api.fetchTransactionReview).not.toHaveBeenCalled();
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Current portfolio value')).toHaveAttribute(
      'data-dashboard-provenance',
      'saved'
    );
    expect(screen.getByTestId('dashboard-kpi-strip')).toHaveAttribute(
      'data-dashboard-provenance',
      'saved'
    );
    expect(document.getElementById('dashboard-health')).toHaveAttribute(
      'data-health-review',
      'ready'
    );
  });

  it('reports independent provenance and ignores a mismatched saved group version', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'current',
      net_contributions: {
        status: 'saved',
        freshness: 'current',
        version: 9,
        display_currency: 'EUR',
        payload: {
          currency: 'EUR',
          net_contributions: 250,
          coverage_status: 'complete',
          warnings: [],
        },
      },
    }));
    renderDashboard();
    expect(await screen.findByText('Saved result. Current.')).toBeTruthy();
    await waitFor(() => {
      expect(api.fetchNetContributions).toHaveBeenCalled();
    });
    expect(screen.getByLabelText('Current portfolio value')).toHaveAttribute(
      'data-dashboard-provenance',
      'saved'
    );
    expect(screen.getByTestId('dashboard-kpi-strip')).toHaveAttribute(
      'data-dashboard-provenance',
      'independent'
    );
  });

  it('masks obsolete saved provenance after the selection changes', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({ freshness: 'current' }));
    renderDashboard({ withSwitch: true });
    expect(await screen.findByText('Saved result. Current.')).toBeTruthy();
    expect(screen.getByLabelText('Current portfolio value')).toHaveAttribute(
      'data-dashboard-provenance',
      'saved'
    );
    fireEvent.click(screen.getByRole('button', { name: 'Select Growth' }));
    await waitFor(() => {
      expect(screen.queryByText('Saved result. Current.')).toBeNull();
      expect(screen.getByLabelText('Current portfolio value')).toHaveAttribute(
        'data-dashboard-provenance',
        'independent'
      );
    });
  });

  it('falls back independently for a missing health group without hiding the other', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'current',
      net_contributions: { status: 'unavailable' },
      reconciliation: {
        status: 'saved',
        freshness: 'current',
        display_currency: 'EUR',
        payload: { status: 'needs_review', revision: 'abc', warnings: [] },
      },
      transaction_review: { status: 'unavailable' },
    }));
    renderDashboard();
    expect(await screen.findByText('Saved result. Current.')).toBeTruthy();
    await waitFor(() => {
      expect(api.fetchNetContributions).toHaveBeenCalled();
      expect(api.fetchTransactionReview).toHaveBeenCalled();
    });
    expect(api.fetchReconciliationReport).not.toHaveBeenCalled();
  });

  it('does not treat a saved-not-current label as current', async () => {
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    renderDashboard();
    expect(await screen.findByText('Saved result. Not established current.')).toBeTruthy();
    expect(screen.queryByText('Saved result. Current.')).toBeNull();
  });

  it('applies a version-matched patch to Summary and Value History together', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'current',
      version: 2,
      delivery: 'patch',
      summary: { ...summary, current_value: 1500 },
      performance: undefined,
      performance_patch: {
        kind: 'daily-dated',
        payload_format: 1,
        shape: 'list',
        base_version: 1,
        version: 2,
        range: '1Y',
        dates: ['2026-03-19', '2026-03-20'],
        operations: [
          {
            op: 'replace',
            date: '2026-03-20',
            point: { date: '2026-03-20', value: 1500, metric: 'value', currency: 'EUR' },
          },
        ],
      },
    }));
    renderDashboard();
    await flushPair();
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?250/);
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(api.checkDashboardValuationPair).toHaveBeenCalledWith(
      expect.anything(),
      1,
      expect.objectContaining({ acceptPatch: true })
    );
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?500/);
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?500/);
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-delivery',
      'patch'
    );
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-animation',
      'off'
    );
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-changed-cue',
      'on'
    );
    expect(api.fetchDashboardValuationPair).toHaveBeenCalledTimes(1);
  });

  it('does not cue a patched chart when the user prefers reduced motion', async () => {
    const original = window.matchMedia;
    window.matchMedia = () => ({ matches: true });
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit());
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'current',
      version: 2,
      delivery: 'patch',
      summary: { ...summary, current_value: 1500 },
      performance: undefined,
      performance_patch: {
        kind: 'daily-dated',
        payload_format: 1,
        shape: 'list',
        base_version: 1,
        version: 2,
        range: '1Y',
        dates: ['2026-03-19', '2026-03-20'],
        operations: [
          {
            op: 'replace',
            date: '2026-03-20',
            point: { date: '2026-03-20', value: 1500, metric: 'value', currency: 'EUR' },
          },
        ],
      },
    }));
    renderDashboard();
    await flushPair();
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?500/);
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-animation',
      'off'
    );
    expect(document.getElementById('dashboard-performance')).toHaveAttribute(
      'data-dashboard-changed-cue',
      'off'
    );
    window.matchMedia = original;
  });

  it('ignores a delayed patch after the selected range changes', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({ freshness: 'current' }));
    let resolveCheck;
    api.checkDashboardValuationPair.mockImplementation(() => new Promise((resolve) => {
      resolveCheck = resolve;
    }));
    api.fetchDashboardLinkedRange.mockResolvedValue({
      status: 'saved',
      freshness: 'current',
      version: 1,
      payload_format: 1,
      valuation_date: '2026-03-20',
      range_start: '2025-03-20',
      range_end: '2026-03-20',
      metric: 'value',
      range: '3Y',
      benchmark: null,
      display_currency: 'EUR',
      portfolio_scope: 'all',
      portfolio_id: null,
      performance: [
        { date: '2026-03-19', value: 1200, metric: 'value', currency: 'EUR' },
        { date: '2026-03-20', value: 1400, metric: 'value', currency: 'EUR' },
      ],
    });
    renderDashboard();
    await flushPair();
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
    });
    fireEvent.click(within(screen.getByRole('group', { name: 'performance-time-range' })).getByRole('button', { name: '3Y' }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?400/);
    await act(async () => {
      resolveCheck(pairHit({
        freshness: 'current',
        version: 2,
        delivery: 'patch',
        summary: { ...summary, current_value: 1900 },
        performance: undefined,
        performance_patch: {
          kind: 'daily-dated',
          payload_format: 1,
          shape: 'list',
          base_version: 1,
          version: 2,
          range: '1Y',
          dates: ['2026-03-19', '2026-03-20'],
          operations: [
            {
              op: 'replace',
              date: '2026-03-20',
              point: { date: '2026-03-20', value: 1900, metric: 'value', currency: 'EUR' },
            },
          ],
        },
      }));
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?400/);
    expect(screen.getByLabelText('Current portfolio value').textContent).not.toMatch(/1,?900/);
  });

  it('uses one full pair read when a patch base does not match', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair
      .mockResolvedValueOnce(pairHit())
      .mockResolvedValueOnce(pairHit({
        freshness: 'current',
        version: 2,
        summary: { ...summary, current_value: 1600 },
        performance: [
          { date: '2026-03-19', value: 1200, metric: 'value', currency: 'EUR' },
          { date: '2026-03-20', value: 1600, metric: 'value', currency: 'EUR' },
        ],
      }));
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'current',
      version: 2,
      delivery: 'patch',
      performance: undefined,
      performance_patch: {
        kind: 'daily-dated',
        payload_format: 1,
        shape: 'list',
        base_version: 7,
        version: 2,
        dates: ['2026-03-19', '2026-03-20'],
        operations: [],
      },
    }));
    renderDashboard();
    await flushPair();
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(api.fetchDashboardValuationPair).toHaveBeenCalledTimes(2);
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?600/);
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?600/);
  });

  it('applies a linked-range patch and keeps the backend Metric Sheet payload', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({ freshness: 'current' }));
    const linkedBase = {
      status: 'saved',
      freshness: 'current',
      version: 1,
      payload_format: 1,
      valuation_date: '2026-03-20',
      range_start: '2025-03-20',
      range_end: '2026-03-20',
      metric: 'value',
      range: '3Y',
      benchmark: null,
      display_currency: 'EUR',
      portfolio_scope: 'all',
      portfolio_id: null,
      performance: [
        { date: '2026-03-19', value: 1200, metric: 'value', currency: 'EUR' },
        { date: '2026-03-20', value: 1250, metric: 'value', currency: 'EUR' },
      ],
      metric_sheet: {
        status: 'saved',
        freshness: 'current',
        version: 1,
        range: '3Y',
        benchmark: null,
        display_currency: 'EUR',
        payload: {
          metrics: { return: { twror: 0.11 } },
          range: { code: '3Y', start: '2025-03-20', end: '2026-03-20' },
          warnings: [],
        },
      },
    };
    api.fetchDashboardLinkedRange.mockResolvedValue(linkedBase);
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'current',
      version: 2,
      delivery: 'patch',
      performance: undefined,
      performance_patch: {
        kind: 'daily-dated',
        payload_format: 1,
        shape: 'list',
        base_version: 1,
        version: 2,
        range: '1Y',
        dates: ['2026-03-19', '2026-03-20'],
        operations: [],
      },
      linked_range: {
        ...linkedBase,
        version: 2,
        delivery: 'patch',
        performance: undefined,
        performance_patch: {
          kind: 'daily-dated',
          payload_format: 1,
          shape: 'list',
          base_version: 1,
          version: 2,
          range: '3Y',
          dates: ['2026-03-19', '2026-03-20'],
          operations: [
            {
              op: 'replace',
              date: '2026-03-20',
              point: { date: '2026-03-20', value: 1700, metric: 'value', currency: 'EUR' },
            },
          ],
        },
        metric_sheet: {
          ...linkedBase.metric_sheet,
          version: 2,
          payload: {
            metrics: { return: { twror: 0.19 } },
            range: { code: '3Y', start: '2025-03-20', end: '2026-03-20' },
            warnings: [],
          },
        },
      },
    }));
    renderDashboard();
    await flushPair();
    fireEvent.click(within(screen.getByRole('group', { name: 'performance-time-range' })).getByRole('button', { name: '3Y' }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?250/);
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(api.fetchDashboardValuationPair.mock.calls.length).toBe(1);
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?700/);
    expect(screen.getByTestId('dashboard-metric-sheet-anchor')).toHaveAttribute(
      'data-dashboard-provenance',
      'saved'
    );
    expect(screen.getByText('+19.00%')).toBeTruthy();
    expect(api.getPortfolioMetricSheet.mock.calls.some((call) => call[0]?.range === '3Y')).toBe(false);
  });

  it('falls back only the mismatched linked base and still applies the pair patch', async () => {
    vi.useFakeTimers();
    __setSavedDashboardPairEnabledForTests(true);
    api.fetchDashboardValuationPair.mockResolvedValue(pairHit({ freshness: 'current' }));
    const linkedBase = {
      status: 'saved',
      freshness: 'current',
      version: 1,
      payload_format: 1,
      valuation_date: '2026-03-20',
      range_start: '2025-03-20',
      range_end: '2026-03-20',
      metric: 'value',
      range: '3Y',
      benchmark: null,
      display_currency: 'EUR',
      portfolio_scope: 'all',
      portfolio_id: null,
      performance: [
        { date: '2026-03-19', value: 1200, metric: 'value', currency: 'EUR' },
        { date: '2026-03-20', value: 1250, metric: 'value', currency: 'EUR' },
      ],
    };
    api.fetchDashboardLinkedRange
      .mockResolvedValueOnce(linkedBase)
      .mockResolvedValueOnce({
        ...linkedBase,
        version: 2,
        performance: [
          { date: '2026-03-19', value: 1200, metric: 'value', currency: 'EUR' },
          { date: '2026-03-20', value: 1650, metric: 'value', currency: 'EUR' },
        ],
      });
    api.checkDashboardValuationPair.mockResolvedValue(pairHit({
      freshness: 'current',
      version: 2,
      delivery: 'patch',
      summary: { ...summary, current_value: 1500 },
      performance: undefined,
      performance_patch: {
        kind: 'daily-dated',
        payload_format: 1,
        shape: 'list',
        base_version: 1,
        version: 2,
        range: '1Y',
        dates: ['2026-03-19', '2026-03-20'],
        operations: [
          {
            op: 'replace',
            date: '2026-03-20',
            point: { date: '2026-03-20', value: 1500, metric: 'value', currency: 'EUR' },
          },
        ],
      },
      linked_range: {
        ...linkedBase,
        version: 2,
        delivery: 'patch',
        performance: undefined,
        performance_patch: {
          kind: 'daily-dated',
          payload_format: 1,
          shape: 'list',
          base_version: 9,
          version: 2,
          range: '3Y',
          dates: ['2026-03-19', '2026-03-20'],
          operations: [],
        },
      },
    }));
    renderDashboard();
    await flushPair();
    fireEvent.click(within(screen.getByRole('group', { name: 'performance-time-range' })).getByRole('button', { name: '3Y' }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    await act(async () => {
      vi.advanceTimersByTime(400);
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(api.fetchDashboardValuationPair).toHaveBeenCalledTimes(1);
    expect(api.fetchDashboardLinkedRange).toHaveBeenCalledTimes(2);
    expect(screen.getByLabelText('Current portfolio value').textContent).toMatch(/1,?500/);
    expect(screen.getByLabelText('Chart latest value').textContent).toMatch(/1,?650/);
  });
});
