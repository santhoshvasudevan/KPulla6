import { render as rtlRender, screen, waitFor, fireEvent, act, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { createElement } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { useEffect } from 'react';
import Dashboard from './Dashboard';
import { getChartGainColor, getChartLossColor } from '../components/charts/chartTheme';
import * as api from '../api';
import { PortfolioProvider, usePortfolio } from '../portfolioContext';
import samplePortfolioMetricSheetPayload from '../components/metricSheet/fixtures/samplePortfolioMetricSheetPayload';
import {
  DASHBOARD_DEFAULT_FETCH_CANDIDATE_A,
  DASHBOARD_DEFAULT_FETCH_CANDIDATE_B,
  __setDashboardDefaultFetchCandidateForTests,
} from '../components/dashboard/dashboardDefaultFetchSchedule';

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
  createReconciliationCheckpoint: vi.fn(),
  createReconciliationEvidence: vi.fn(),
  confirmReconciliationCoverage: vi.fn(),
  supersedeReconciliationCheckpoint: vi.fn(),
  fetchBenchmarkIndices: vi.fn(),
  getPortfolioMetricSheet: vi.fn(),
  fetchTransactions: vi.fn(),
  fetchPortfolios: vi.fn(),
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
  invalidateDashboardSummaryCache: vi.fn(),
}));

vi.mock('recharts', async () => {
  return {
    ResponsiveContainer: ({ children }) => <div data-testid="recharts-wrapper">{children}</div>,
    LineChart: ({ children }) => <div>{children}</div>,
    BarChart: ({ children }) => <div>{children}</div>,
    AreaChart: ({ children }) => <div data-testid="area-chart">{children}</div>,
    Line: () => <div />,
    Bar: ({ children, dataKey, fill }) => (
      <div data-testid={`bar-${dataKey}`} data-fill={fill}>
        {children}
      </div>
    ),
    Cell: ({ fill }) => <div data-testid="bar-cell" data-fill={fill} />,
    Area: ({ dataKey, stackId, connectNulls, name }) => (
      <div
        data-testid={`allocation-band-${dataKey || 'unknown'}`}
        data-stack-id={stackId}
        data-connect-nulls={String(connectNulls)}
        data-name={name}
      />
    ),
    ReferenceArea: ({ className }) => (
      <div className={className} data-testid="reference-area" />
    ),
    XAxis: ({ tickFormatter }) => <div data-testid="x-axis">{tickFormatter ? tickFormatter('2026-01-01') : ''}</div>,
    CartesianGrid: () => <div />,
    Legend: () => <div data-testid="chart-legend" />,
    YAxis: ({ tickFormatter }) => <div data-testid="y-axis">{tickFormatter ? tickFormatter(1234.567) : ''}</div>,
    Tooltip: ({ formatter, labelFormatter, content: Content }) => {
      if (Content) {
        const tooltipProps = {
          active: true,
          payload: [{ value: 987.654, dataKey: 'value', name: 'Value History', color: '#3b82f6' }],
          label: '2026-01-01',
        };
        const rendered =
          typeof Content === 'function'
            ? Content(tooltipProps)
            : createElement(Content.type, { ...Content.props, ...tooltipProps });
        return <div data-testid="chart-tooltip">{rendered}</div>;
      }
      const formatted = formatter ? formatter(987.654) : '';
      const label = labelFormatter ? labelFormatter('Portfolio') : '';
      return (
        <div data-testid="chart-tooltip">
          {label ? <span>{label}</span> : null}
          {Array.isArray(formatted) ? formatted[0] : formatted}
        </div>
      );
    },
    PieChart: ({ children }) => <div data-testid="pie-chart">{children}</div>,
    Pie: ({ children }) => <div data-testid="pie">{children}</div>,
  };
});

const mockSummary = {
  base_currency: 'EUR',
  fx_status: 'ok',
  total_invested: 15000,
  current_value: 18500,
  realized_pl: 500,
  unrealized_pl: 3000,
  total_pl: 3500,
  xirr: 0.125,
  holdings: [
    { asset_symbol: 'AAA', quantity: 1, invested: 10000, current_value: 11000 },
    { asset_symbol: 'BBB', quantity: 2, invested: 5000, current_value: 7500 },
  ],
  timeseries: [
    { date: '2026-05-01', portfolio_value: 18000, invested_amount: 15000 },
    { date: '2026-05-02', portfolio_value: 18500, invested_amount: 15000 }
  ],
  allocation_buckets: {
    currency: 'EUR',
    fx_status: 'ok',
    cash_allocation: {
      currency: 'EUR',
      cash_value: 0,
      total_value: 18500,
      status: 'ok',
      percentage: 0,
    },
    buckets: [
      { label: 'Equity', value: 12000 },
      { label: 'Debt', value: 5000 },
      { label: 'Other', value: 1500 },
    ],
  },
};

const mockPerf = [
  { date: '2026-01-01', value: 100, metric: 'value', currency: 'EUR' },
  { date: '2026-01-02', value: 110, metric: 'value', currency: 'EUR' },
];

const DASHBOARD_SUMMARY_OPTS = { includeTimeseries: false };

const mockMetricSheet = { ...samplePortfolioMetricSheetPayload };

function render(ui, options) {
  return rtlRender(<MemoryRouter>{ui}</MemoryRouter>, options);
}

function installAutoIntersectObserver() {
  globalThis.IntersectionObserver = class AutoIntersectObserver {
    constructor(callback) {
      this.callback = callback;
    }

    observe(element) {
      // Activate in a microtask so the observer effect can finish attaching first.
      Promise.resolve().then(() => {
        this.callback([{ isIntersecting: true, target: element }]);
      });
    }

    unobserve() {}

    disconnect() {}
  };
}

function installDeferredObserver() {
  const instances = [];
  globalThis.IntersectionObserver = class DeferredObserver {
    constructor(callback) {
      this.callback = callback;
      instances.push(this);
    }

    observe(element) {
      this.element = element;
    }

    unobserve() {}

    disconnect() {}
  };
  return {
    triggerAll() {
      for (const instance of instances) {
        instance.callback([{ isIntersecting: true, target: instance.element }]);
      }
    },
  };
}

describe('Dashboard Component', () => {
  beforeEach(() => {
    __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_A);
    installAutoIntersectObserver();
    api.fetchDashboardSummary.mockReset();
    api.fetchPortfolioPerformance.mockReset();
    api.fetchAllocationHistory.mockReset();
    api.fetchNetContributions.mockReset();
    api.fetchReconciliationReport.mockReset();
    api.fetchTransactionReview.mockReset();
    api.fetchTransactionReview.mockResolvedValue({
      portfolio_scope: 'all',
      portfolio_id: null,
      count: 0,
      transactions: [],
    });
    api.fetchBenchmarkIndices.mockReset();
    api.getPortfolioMetricSheet.mockReset();
    api.fetchPortfolios?.mockReset?.();
    api.fetchPortfolioPerformance.mockResolvedValue([]);
    api.fetchAllocationHistory.mockResolvedValue({
      currency: 'EUR',
      range: 'ALL',
      points: [],
      warnings: [],
    });
    api.fetchNetContributions.mockResolvedValue({
      currency: 'EUR',
      gross_contributions: 10000,
      gross_withdrawals: 2000,
      net_contributions: 8000,
      opening_capital: null,
      coverage_status: 'known_from_inception',
    });
    api.fetchReconciliationReport.mockResolvedValue({
      revision: 'abc',
      status: 'needs_review',
      coverage_since: null,
      net_contributions: {},
      warnings: ['No evidence checkpoints recorded.'],
      checkpoint: null,
      evidence: [],
      blockers: ['missing_checkpoint', 'missing_evidence'],
    });
    api.getPortfolioMetricSheet.mockResolvedValue(mockMetricSheet);
    api.fetchBenchmarkIndices.mockResolvedValue([
      { symbol: '^GSPC', name: 'S&P 500' },
      { symbol: '^IXIC', name: 'Nasdaq Composite' },
    ]);
    api.fetchPortfolios?.mockResolvedValue?.([]);
    api.getSettings?.mockResolvedValue?.({ display_currency: 'EUR' });
  });

  afterEach(() => {
    __setDashboardDefaultFetchCandidateForTests(null);
  });

  it('renders summary current value including cash from backend fixture', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      current_value: 19700,
      cash_summary: {
        display_currency: 'EUR',
        total_display_value: 1200,
        balances: [
          {
            portfolio_id: 1,
            portfolio_name: 'Default',
            currency: 'EUR',
            native_balance: 1200,
            display_value: 1200,
          },
        ],
      },
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(
        within(screen.getByLabelText('Current portfolio value')).getByText(/€19,700\.00/)
      ).toBeInTheDocument();
    });
  });

  it('shows scoped cash account names, inclusion, and native balances', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      cash_accounts: [
        {
          account_kind: 'BROKER',
          account_name: 'Broker Cash',
          portfolio_id: 1,
          portfolio_name: 'Default',
          included_in_portfolio: true,
          native_currency: 'EUR',
          native_balance: 100,
          counts_in_combined_value: true,
        },
        {
          account_kind: 'BANK',
          account_name: 'Tagesgeld',
          bank_account_id: 4,
          portfolio_id: 1,
          portfolio_name: 'Default',
          included_in_portfolio: true,
          native_currency: 'EUR',
          native_balance: 40,
          counts_in_combined_value: true,
        },
      ],
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    const table = await screen.findByRole('table', { name: 'Portfolio cash accounts' });
    expect(within(table).getByText('Tagesgeld')).toBeInTheDocument();
    expect(within(table).getByText('Broker')).toBeInTheDocument();
    expect(within(table).getByText('€100.00')).toBeInTheDocument();
    expect(within(table).getByText('€40.00')).toBeInTheDocument();
    expect(within(table).getAllByText('Yes').length).toBeGreaterThan(0);
  });

  it('shows the dashboard shell and honest placeholders before summary resolves', async () => {
    api.fetchDashboardSummary.mockReturnValueOnce(new Promise(() => {})); // never resolves
    api.fetchPortfolioPerformance.mockReturnValueOnce(new Promise(() => {}));
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    expect(await screen.findByRole('heading', { name: 'Portfolio Overview' })).toBeInTheDocument();
    expect(screen.getByLabelText('Dashboard section navigation')).toBeInTheDocument();
    expect(screen.getByLabelText('Current portfolio value')).toHaveAttribute('aria-busy', 'true');
    expect(screen.getByLabelText('Current value pending')).toHaveTextContent('—');
    expect(screen.getByTestId('dashboard-kpi-strip')).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getAllByText(/loading portfolio overview/i).length).toBeGreaterThan(0);
    });
    expect(screen.queryByText('€0.00')).not.toBeInTheDocument();
    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalled();
    });
  });

  it('renders hero current value and Performance Center after data loads', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getByLabelText('Current portfolio value')).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: 'Performance Center' })).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: 'Allocation History' })).toBeInTheDocument();
      expect(screen.getByText('Whole wealth overview')).toBeInTheDocument();
    });
  });

  it('renders Portfolio Health review queue from backend warnings', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      warnings: ['Oversell detected for AAA'],
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getByText('Portfolio Health')).toBeInTheDocument();
      expect(screen.getByText('Oversell detected for AAA')).toBeInTheDocument();
    });
  });

  it('links the transaction review count without replacing contribution coverage', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    api.fetchTransactionReview.mockResolvedValue({
      portfolio_scope: 'all',
      portfolio_id: null,
      count: 3,
      transactions: [],
    });
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    const review = await screen.findByRole('link', { name: '3 transactions require review' });
    expect(review).toHaveAttribute('href', '/transactions#transaction-review');
    const coverage = screen.getByRole('link', { name: 'Contribution coverage — Needs review' });
    expect(coverage).toHaveAttribute('href', '/transactions#contribution-coverage-review');
    expect(review).not.toBe(coverage);
  });

  it('shows a transaction review failure without a count', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    api.fetchTransactionReview.mockRejectedValue(new Error('offline'));
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    expect(await screen.findByText('Transaction review could not be loaded.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /transactions require review/ })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Contribution coverage — Needs review' })).toBeInTheDocument();
  });

  it('keeps benchmark active return in Metric Sheet and out of the headline', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    const benchSel = await screen.findByLabelText('metric-sheet-benchmark');
    fireEvent.change(benchSel, { target: { value: '^GSPC' } });

    await waitFor(() => {
      expect(screen.getByText('Active Return')).toBeInTheDocument();
    });
    expect(within(screen.getByTestId('dashboard-kpi-strip')).queryByText('Benchmark delta')).not.toBeInTheDocument();
  });

  it('renders summary cards after data loads', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      const hero = screen.getByLabelText('Current portfolio value');
      const strip = screen.getByTestId('dashboard-kpi-strip');
      const details = screen.getByTestId('dashboard-portfolio-details');
      expect(within(hero).getByText('Current Value')).toBeInTheDocument();
      expect(within(details).getByText('Total Invested')).toBeInTheDocument();
      expect(within(strip).getByText('Net Contributions')).toBeInTheDocument();
      expect(within(details).getByRole('button', { name: 'About Total Invested' })).toBeInTheDocument();
      expect(screen.queryByTitle(/latest cached prices and NAVs/i)).not.toBeInTheDocument();
      expect(within(strip).getByRole('button', { name: 'About Unrealized P/L' })).toHaveAttribute('aria-expanded', 'false');
      expect(within(strip).getByRole('button', { name: 'About Total P/L' })).toBeInTheDocument();
      expect(within(strip).getByText('Total P/L')).toBeInTheDocument();
      expect(within(strip).getByText('XIRR')).toBeInTheDocument();
      expect(within(hero).getByText(/€18,500\.00/)).toBeInTheDocument();
      expect(within(strip).queryByText(/€18,500\.00/)).not.toBeInTheDocument();
      expect(within(strip).getByText(/€3,500\.00/)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'About Total Invested' }));
    expect(await screen.findByRole('tooltip')).toHaveTextContent(/excluding fees and sold lots/i);
    expect(screen.getByRole('tooltip')).toHaveTextContent(/broker cash and bank cash are excluded/i);
  });

  it('shows API unrealized profit when cash makes current value exceed invested cost', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      total_invested: 1000,
      current_value: 5000,
      realized_pl: 0,
      unrealized_pl: -200,
      total_pl: -200,
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    const kpi = await screen.findByTestId('dashboard-kpi-strip');
    await waitFor(() => {
      expect(within(kpi).getAllByTitle('−€200.00')).toHaveLength(2);
    });
    expect(within(kpi).queryByTitle('+€4,000.00')).not.toBeInTheDocument();
    expect(screen.getByTestId('bar-current')).toHaveAttribute('data-fill', getChartLossColor());
    expect(screen.getByTestId('bar-current').getAttribute('data-fill')).not.toBe(getChartGainColor());
    expect(screen.getByText('Unrealized P/L −€200.00')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'About Unrealized P/L' }));
    expect(await screen.findByRole('tooltip')).toHaveTextContent(
      /broker and bank cash do not create profit or loss/i
    );
  });

  it('renders Cash / Bank Cash allocation bucket from backend', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      allocation_buckets: {
        currency: 'EUR',
        fx_status: 'ok',
        cash_allocation: {
          currency: 'EUR',
          cash_value: 2500,
          total_value: 21000,
          status: 'ok',
          percentage: 11.9,
        },
        buckets: [
          { label: 'Equity', value: 12000 },
          { label: 'Debt', value: 5000 },
          { label: 'Cash / Bank Cash', value: 2500, percentage: 11.9 },
          { label: 'Other', value: 1500 },
        ],
      },
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getByText('Allocation Preview')).toBeInTheDocument();
      expect(screen.getByText('Cash / Bank Cash')).toBeInTheDocument();
    });
    expect(screen.queryByText(/Cash Allocation %:/)).not.toBeInTheDocument();
    const cashRow = screen.getByText('Cash / Bank Cash').closest('.dashboard-allocation-row');
    expect(cashRow).toHaveTextContent('€2,500.00');
    expect(cashRow).toHaveTextContent('11.9%');
    expect(screen.getByTestId('allocation-preview-bar').children).toHaveLength(4);
    const kpi = within(screen.getByTestId('dashboard-kpi-strip'));
    expect(kpi.queryByRole('button', { name: /About Cash Allocation %/i })).not.toBeInTheDocument();
    expect(kpi.queryByText('11.9%')).not.toBeInTheDocument();
  });

  it('shows unavailable cash allocation status from backend', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      allocation_buckets: {
        currency: 'EUR',
        fx_status: 'fx_unavailable',
        cash_allocation: {
          currency: 'EUR',
          cash_value: 0,
          total_value: 0,
          status: 'unavailable',
          percentage: null,
          unavailable_reason: 'fx_unavailable',
        },
        buckets: [
          { label: 'Equity', value: 12000 },
          { label: 'Debt', value: 5000 },
          { label: 'Other', value: 1500 },
        ],
      },
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('Equity')).toBeInTheDocument();
      expect(screen.getByText(/Cash allocation unavailable \(fx_unavailable\)/)).toBeInTheDocument();
    });
    expect(screen.queryByText(/Cash Allocation %:/)).not.toBeInTheDocument();
    const kpi = within(screen.getByTestId('dashboard-kpi-strip'));
    expect(kpi.queryByRole('button', { name: /About Cash Allocation %/i })).not.toBeInTheDocument();
    expect(kpi.queryByText('Unavailable')).not.toBeInTheDocument();
    expect(screen.getByTestId('allocation-preview-bar').children).toHaveLength(3);
  });

  it('loads Allocation History at ALL by default and keeps Performance on 1Y', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(api.fetchAllocationHistory).toHaveBeenCalledWith('ALL', expect.any(Object));
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
        'value',
        null,
        '1Y',
        expect.any(Object)
      );
    });
    const allocationRange = screen.getByRole('group', { name: 'Allocation History range' });
    fireEvent.click(within(allocationRange).getByRole('button', { name: '1Y' }));
    await waitFor(() => {
      expect(api.fetchAllocationHistory).toHaveBeenCalledWith('1Y', expect.any(Object));
    });
    expect(api.fetchPortfolioPerformance.mock.calls.at(-1)[2]).toBe('1Y');
  });

  it('renders allocation preview from backend allocation_buckets', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getByText('Allocation Preview')).toBeInTheDocument();
      expect(screen.getByText('Equity')).toBeInTheDocument();
    });
  });

  it('shows FD value-chart note when summary has FDs', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      has_fixed_deposits: true,
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(
        screen.getByText(/value chart and return metrics include fixed deposits/i)
      ).toBeInTheDocument();
    });
    expect(
      screen.queryByText(/return metrics may still exclude/i)
    ).not.toBeInTheDocument();
  });

  it('displays XIRR as a percentage', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getByText('+12.50%')).toBeInTheDocument();
    });
  });

  it('renders charts after data loads', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getAllByTestId('recharts-wrapper').length).toBeGreaterThan(0);
    });
  });

  it('shows an error state on API failure', async () => {
    api.fetchDashboardSummary.mockRejectedValueOnce(new Error('Network error'));
    api.fetchPortfolioPerformance.mockResolvedValueOnce([]);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Error loading dashboard' })).toBeInTheDocument();
      expect(screen.getByText('Network error')).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalled();
    });
  });

  it('formats value history axis compactly and tooltip values to 2 decimals', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getAllByTestId('y-axis')[0]).toHaveTextContent('1.2K');
      expect(screen.getAllByTestId('chart-tooltip')[0]).toHaveTextContent(/987\.65/);
      expect(screen.getAllByTestId('x-axis')[0]).toHaveTextContent('Jan-26');
    });
  });

  it('renders Dashboard in-page anchor navigation without route-duplicate labels', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      const sectionNav = screen.getByLabelText('Dashboard section navigation');
      expect(within(sectionNav).getByRole('link', { name: 'Overview' })).toHaveAttribute(
        'href',
        '#dashboard-overview'
      );
      expect(within(sectionNav).getByRole('link', { name: 'Performance' })).toHaveAttribute(
        'href',
        '#dashboard-performance'
      );
      expect(within(sectionNav).getByRole('link', { name: 'Allocation' })).toHaveAttribute(
        'href',
        '#dashboard-allocation'
      );
      expect(within(sectionNav).getByRole('link', { name: 'Health' })).toHaveAttribute(
        'href',
        '#dashboard-health'
      );
      expect(within(sectionNav).getByRole('link', { name: 'Metric Sheet' })).toHaveAttribute(
        'href',
        '#dashboard-metric-sheet'
      );
      expect(within(sectionNav).queryByRole('link', { name: 'Holdings' })).not.toBeInTheDocument();
      expect(within(sectionNav).queryByRole('link', { name: 'Activity' })).not.toBeInTheDocument();
      expect(within(sectionNav).queryByRole('link', { name: 'Cash Ledger' })).not.toBeInTheDocument();
      expect(within(sectionNav).queryByRole('link', { name: 'Analytics' })).not.toBeInTheDocument();
    });
    expect(document.getElementById('dashboard-metric-sheet')).toBeInTheDocument();
  });

  it('associates Metric Sheet heading with the metric-sheet anchor target', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      const metricSheetSection = document.getElementById('dashboard-metric-sheet');
      expect(metricSheetSection).toBeInTheDocument();
      expect(
        within(metricSheetSection).getByRole('heading', { name: 'Metric Sheet' })
      ).toBeInTheDocument();
    });
  });

  it('applies dashboard anchor scroll offset to section targets', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(document.getElementById('dashboard-overview')).toBeInTheDocument();
    });

    for (const id of [
      'dashboard-overview',
      'dashboard-performance',
      'dashboard-allocation',
      'dashboard-health',
      'dashboard-metric-sheet',
    ]) {
      const target = document.getElementById(id);
      expect(target).toBeInTheDocument();
      expect(getComputedStyle(target).scrollMarginTop).not.toBe('0px');
    }
  });

  it('renders Performance Center metric and range controls', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getByLabelText('performance-metric')).toBeInTheDocument();
      expect(screen.getByLabelText('performance-time-range')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Value' })).toBeInTheDocument();
      const perfRange = screen.getByRole('group', { name: 'performance-time-range' });
      expect(within(perfRange).getByRole('button', { name: '1Y' })).toBeInTheDocument();
      expect(screen.getByRole('group', { name: 'Allocation History range' })).toBeInTheDocument();
    });
  });

  it('renders Portfolio Health queue with scroll container for multiple items', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      warnings: ['Warning one', 'Warning two', 'Warning three', 'Warning four', 'Warning five'],
      fx_status: 'fx_unavailable',
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    api.getPortfolioMetricSheet.mockResolvedValueOnce({ ...mockMetricSheet, warnings: [] });
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      const healthList = screen.getByLabelText('Portfolio health checks');
      expect(healthList).toHaveAttribute('data-item-count', '7');
      expect(screen.getByRole('link', { name: 'Contribution coverage — Needs review' })).toHaveAttribute(
        'href',
        '/transactions#contribution-coverage-review'
      );
      expect(healthList).toHaveClass('dashboard-health-list');
      expect(screen.getByText('Warning five')).toBeInTheDocument();
    });
  });

  it('shows chart latest value readout from backend series', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getByLabelText('Chart latest value')).toBeInTheDocument();
      expect(screen.getByLabelText('Chart latest value')).toHaveTextContent('110');
    });
  });

  it('chart readout uses latest valid value point and skips trailing nulls', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      current_value: 1840000,
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce([
      { date: '2026-05-01', value: 35982, metric: 'value', currency: 'EUR' },
      { date: '2026-05-02', value: 1840000, metric: 'value', currency: 'EUR' },
      { date: '2026-05-03', value: null, metric: 'value', currency: 'EUR' },
    ]);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      const readout = screen.getByLabelText('Chart latest value');
      expect(readout).toHaveTextContent('1,840,000');
      expect(readout).not.toHaveTextContent('35,982');
    });
    expect(screen.getByLabelText('Current portfolio value')).toHaveTextContent('1,840,000');
  });

  it('Value mode maps performance points value field without coercing null to zero', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce({
      points: [
        { date: '2026-05-01', value: 1840000, metric: 'value', currency: 'EUR' },
        { date: '2026-05-02', value: null, metric: 'value', currency: 'EUR' },
      ],
      warnings: ['FX unavailable for one or more dates.'],
    });
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getByLabelText('Chart latest value')).toHaveTextContent('1,840,000');
    });
  });

  it('renders metric control and calls performance endpoint on change', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    api.fetchPortfolioPerformance.mockResolvedValueOnce([
      { date: '2026-01-01', value: 0, metric: 'twror', currency: 'EUR' },
    ]);

    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    expect(await screen.findByRole('group', { name: 'performance-metric' })).toBeInTheDocument();

    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith('value', null, '1Y', { portfolio_scope: 'all', display_currency: 'EUR' });
    });
    fireEvent.click(screen.getByRole('button', { name: 'TWROR' }));
    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith('twror', null, '1Y', { portfolio_scope: 'all', display_currency: 'EUR' });
    });
  });

  it('uses portfolio_id when a specific portfolio is selected', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider
        initialPortfolios={[{ id: 2, name: 'Growth', is_active: true, is_default: false }]}
        initialSelection={{ mode: 'portfolio', id: 2, name: 'Growth' }}
        disableFetch
      >
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalledWith(
        { portfolio_id: 2, display_currency: 'EUR' },
        DASHBOARD_SUMMARY_OPTS
      );
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith('value', null, '1Y', { portfolio_id: 2, display_currency: 'EUR' });
    });
  });

  it('presents provisional NAV quality from the API and follows scope changes', async () => {
    const folioWarning =
      'Mutual fund 120503 folio F1 is valued with an unverified provisional NAV from 2026-03-12';
    const seriesWarning =
      'Some portfolio values in this range use unverified provisional mutual fund NAVs; results are not fully verified.';
    const banner = /Current value uses unverified provisional mutual fund NAVs/;
    api.fetchDashboardSummary.mockImplementation((query) => Promise.resolve(
      query.portfolio_id === 2
        ? mockSummary
        : { ...mockSummary, nav_provisional: true, warnings: [folioWarning] }
    ));
    api.fetchPortfolioPerformance.mockImplementation((metric, bench, range, query) => Promise.resolve(
      query.portfolio_id === 2 ? mockPerf : { points: mockPerf, warnings: [seriesWarning] }
    ));
    function ScopeSwitch() {
      const { selectPortfolio } = usePortfolio();
      return <button type="button" onClick={() => selectPortfolio(2, 'Growth')}>Select Growth</button>;
    }
    render(
      <PortfolioProvider
        initialPortfolios={[{ id: 2, name: 'Growth', is_active: true, is_default: false }]}
        disableFetch
      >
        <ScopeSwitch />
        <Dashboard />
      </PortfolioProvider>
    );

    expect((await screen.findAllByText(banner)).length).toBeGreaterThan(0);
    await waitFor(() => expect(screen.getAllByText(seriesWarning).length).toBeGreaterThan(0));
    expect(screen.getByText(folioWarning)).toBeInTheDocument();
    expect(within(screen.getByTestId('dashboard-kpi-strip')).queryByText('Review')).not.toBeInTheDocument();
    expect(within(screen.getByTestId('dashboard-kpi-strip')).queryByText('Data status')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Select Growth' }));
    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalledWith(
        { portfolio_id: 2, display_currency: 'EUR' },
        DASHBOARD_SUMMARY_OPTS
      );
    });
    await waitFor(() => expect(screen.queryByText(banner)).toBeNull());
    await waitFor(() => expect(screen.queryByText(seriesWarning)).toBeNull());
    expect(screen.queryByText(folioWarning)).toBeNull();
    expect(within(screen.getByTestId('dashboard-kpi-strip')).queryByText('Data status')).not.toBeInTheDocument();
    expect(within(screen.getByTestId('dashboard-kpi-strip')).queryByText('Good')).not.toBeInTheDocument();
  });

  it('renders an empty performance state safely when performance series is empty', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      total_invested: 0,
      current_value: 0,
      holdings: [],
      timeseries: [],
      xirr: null,
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce([]);

    render(
      <PortfolioProvider
        initialPortfolios={[{ id: 3, name: 'Empty', is_active: true, is_default: false }]}
        initialSelection={{ mode: 'portfolio', id: 3, name: 'Empty' }}
        disableFetch
      >
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(screen.getByText('Current Value')).toBeInTheDocument();
      expect(screen.getByText(/No performance data for this portfolio/i)).toBeInTheDocument();
    });
  });

  it('renders time range pills and calls performance with selected range', async () => {
    api.fetchDashboardSummary.mockResolvedValue(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    const perfRange = await screen.findByRole('group', { name: 'performance-time-range' });
    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith('value', null, '1Y', { portfolio_scope: 'all', display_currency: 'EUR' });
    });

    const btn30 = within(perfRange).getByRole('button', { name: '30D' });
    expect(btn30).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(btn30);
    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith('value', null, '30D', { portfolio_scope: 'all', display_currency: 'EUR' });
    });
    expect(btn30).toHaveAttribute('aria-pressed', 'true');

    const btnYtd = within(perfRange).getByRole('button', { name: 'YTD' });
    fireEvent.click(btnYtd);
    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith('value', null, 'YTD', { portfolio_scope: 'all', display_currency: 'EUR' });
    });
  });

  it('metric control and range filter work together', async () => {
    api.fetchDashboardSummary.mockResolvedValue(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    await screen.findByText('Current Value');
    const perfRange = screen.getByRole('group', { name: 'performance-time-range' });
    fireEvent.click(within(perfRange).getByRole('button', { name: 'ALL' }));
    fireEvent.click(screen.getByRole('button', { name: 'Cumulative Return' }));
    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
        'cumulative_return',
        null,
        'ALL',
        { portfolio_scope: 'all', display_currency: 'EUR' }
      );
    });
  });

  it('Invested vs Current uses portfolio totals only (two bars, no per-asset split)', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByText('Invested vs Current')).toBeInTheDocument();
      expect(screen.getByTestId('bar-invested')).toBeInTheDocument();
    });
    expect(screen.getByTestId('bar-current')).toBeInTheDocument();
    expect(screen.queryByTestId('bar-AAA')).not.toBeInTheDocument();
  });

  it('Current Value bar follows unrealized profit, not cash-inclusive value minus cost', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    const { unmount } = render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByTestId('bar-current')).toHaveAttribute('data-fill', '#22c55e');
    });
    unmount();

    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      current_value: 12000,
      total_invested: 15000,
      unrealized_pl: -500,
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByTestId('bar-current')).toHaveAttribute('data-fill', '#ef4444');
    });
  });

  it('does not show chart benchmark selector for Value History', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.queryByLabelText('benchmark-indices')).not.toBeInTheDocument();
    });
  });

  it('shows Metric Sheet benchmark selector on Value History', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    await waitFor(() => {
      expect(screen.getByLabelText('metric-sheet-benchmark')).toBeInTheDocument();
      expect(api.fetchBenchmarkIndices).toHaveBeenCalled();
    });
  });

  it('shows Metric Sheet benchmark selector for Cumulative Return %', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Cumulative Return' }));
    await waitFor(() => {
      expect(screen.getByLabelText('metric-sheet-benchmark')).toBeInTheDocument();
    });
  });

  it('shows Metric Sheet benchmark selector for TWROR', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    fireEvent.click(await screen.findByRole('button', { name: 'TWROR' }));
    await waitFor(() => {
      expect(screen.getByLabelText('metric-sheet-benchmark')).toBeInTheDocument();
    });
  });

  it('selecting a Metric Sheet benchmark calls performance with benchmark when return metric is active', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Cumulative Return' }));

    const benchSel = await screen.findByLabelText('metric-sheet-benchmark');
    fireEvent.change(benchSel, { target: { value: '^GSPC' } });

    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
        'cumulative_return',
        '^GSPC',
        '1Y',
        { portfolio_scope: 'all', display_currency: 'EUR' }
      );
    });
  });

  it('renders benchmark comparison payload (two lines) for return metrics', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce({
      metric: 'cumulative_return',
      series: [
        { type: 'portfolio', name: 'Portfolio', data: [{ date: '2026-01-01', value: 0.0 }] },
        { type: 'benchmark', symbol: '^GSPC', name: 'S&P 500', data: [{ date: '2026-01-01', value: 0.0 }] },
      ],
      warnings: [],
    });
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Cumulative Return' }));

    await waitFor(() => {
      expect(screen.getAllByTestId('chart-legend').length).toBeGreaterThanOrEqual(1);
    });
  });

  it('passes display_currency=INR to summary and performance when settings use INR', async () => {
    api.getSettings.mockResolvedValue({ display_currency: 'INR' });
    api.fetchDashboardSummary.mockResolvedValue({
      ...mockSummary,
      base_currency: 'EUR',
      display_currency: 'INR',
      fx_status: 'ok',
    });
    api.fetchPortfolioPerformance.mockResolvedValue([
      { date: '2026-01-01', value: 9000, metric: 'value', currency: 'INR' },
    ]);

    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalledWith(
        {
          portfolio_scope: 'all',
          display_currency: 'INR',
        },
        DASHBOARD_SUMMARY_OPTS
      );
    });
    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith('value', null, '1Y', {
        portfolio_scope: 'all',
        display_currency: 'INR',
      });
    });
  });

  it('requests summary without timeseries and still renders KPI cards', async () => {
    api.getSettings.mockResolvedValue({ display_currency: 'EUR' });
    const summaryNoTimeseries = {
      base_currency: 'EUR',
      display_currency: 'EUR',
      fx_status: 'ok',
      total_invested: 15000,
      current_value: 18500,
      realized_pl: 500,
      unrealized_pl: 3000,
      total_pl: 3500,
      xirr: 0.125,
      timeseries: [],
    };
    api.fetchDashboardSummary.mockResolvedValueOnce(summaryNoTimeseries);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);

    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalledWith(
        expect.objectContaining({ portfolio_scope: 'all', display_currency: 'EUR' }),
        DASHBOARD_SUMMARY_OPTS
      );
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
        'value',
        null,
        '1Y',
        expect.objectContaining({ portfolio_scope: 'all', display_currency: 'EUR' })
      );
      expect(within(screen.getByLabelText('Current portfolio value')).getByText(/€18,500\.00/)).toBeInTheDocument();
      expect(within(screen.getByTestId('dashboard-kpi-strip')).getByText('Total P/L')).toBeInTheDocument();
    });
  });

  it('renders backend-provided INR values without local conversion', async () => {
    api.getSettings.mockResolvedValue({ display_currency: 'INR' });
    api.fetchDashboardSummary.mockResolvedValue({
      ...mockSummary,
      base_currency: 'EUR',
      display_currency: 'INR',
      fx_status: 'ok',
      current_value: 1665000,
      total_invested: 1350000,
      unrealized_pl: 315000,
      total_pl: 315000,
    });
    api.fetchPortfolioPerformance.mockResolvedValue([
      { date: '2026-01-01', value: 1665000, metric: 'value', currency: 'INR' },
    ]);

    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(
        within(screen.getByLabelText('Current portfolio value')).getByText(/₹1,665,000\.00/)
      ).toBeInTheDocument();
      expect(screen.getAllByText(/₹315,000\.00/).length).toBeGreaterThanOrEqual(1);
    });
  });

  it('keeps large INR KPI values on one line inside metric cards', async () => {
    api.getSettings.mockResolvedValue({ display_currency: 'INR' });
    api.fetchDashboardSummary.mockResolvedValue({
      ...mockSummary,
      display_currency: 'INR',
      current_value: 16650000,
      total_invested: 13500000,
      total_pl: 3150000,
    });
    api.fetchPortfolioPerformance.mockResolvedValue([
      { date: '2026-01-01', value: 16650000, metric: 'value', currency: 'INR' },
    ]);

    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    await waitFor(() => {
      const heroValue = within(screen.getByLabelText('Current portfolio value')).getByTitle(
        '₹16,650,000.00'
      );
      expect(heroValue.textContent).toBe('₹16,650,000.00');
      expect(
        within(screen.getByTestId('dashboard-portfolio-details')).getByTitle('₹13,500,000.00')
      ).toBeInTheDocument();
    });

    expect(
      within(screen.getByLabelText('Current portfolio value'))
        .getByTitle('₹16,650,000.00')
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId('dashboard-kpi-strip')).queryByTitle('₹16,650,000.00')
    ).not.toBeInTheDocument();
  });

  it('does not fetch summary or performance until settings are loaded', async () => {
    let resolveSettings;
    api.getSettings.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveSettings = () => resolve({ display_currency: 'INR' });
      })
    );
    api.fetchDashboardSummary.mockResolvedValue({
      ...mockSummary,
      display_currency: 'INR',
    });
    api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    expect(screen.getAllByText(/loading display settings/i).length).toBeGreaterThan(0);
    expect(api.fetchDashboardSummary).not.toHaveBeenCalled();
    expect(api.fetchPortfolioPerformance).not.toHaveBeenCalled();

    await act(async () => {
      resolveSettings();
    });

    await waitFor(() => {
      expect(api.fetchDashboardSummary).toHaveBeenCalledTimes(1);
      expect(api.fetchDashboardSummary).toHaveBeenCalledWith(
        {
          portfolio_scope: 'all',
          display_currency: 'INR',
        },
        DASHBOARD_SUMMARY_OPTS
      );
    });
    expect(api.fetchDashboardSummary).not.toHaveBeenCalledWith(
      expect.objectContaining({ display_currency: 'EUR' }),
      DASHBOARD_SUMMARY_OPTS
    );
    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith('value', null, '1Y', {
        portfolio_scope: 'all',
        display_currency: 'INR',
      });
    });
  });

  it('ignores stale summary responses when apiQuery changes', async () => {
    api.getSettings.mockResolvedValue({ display_currency: 'INR' });
    api.updateSettings.mockResolvedValue({ display_currency: 'EUR' });

    let resolveInr;
    let resolveEur;
    api.fetchDashboardSummary.mockImplementation((params) => {
      if (params.display_currency === 'INR') {
        return new Promise((resolve) => {
          resolveInr = () =>
            resolve({
              ...mockSummary,
              display_currency: 'INR',
              current_value: 1665000,
            });
        });
      }
      return new Promise((resolve) => {
        resolveEur = () =>
          resolve({
            ...mockSummary,
            display_currency: 'EUR',
            current_value: 8500,
          });
      });
    });
    api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

    function FlipToEurAfterLoad() {
      const { settingsLoaded, setDisplayCurrency } = usePortfolio();
      useEffect(() => {
        if (!settingsLoaded) return;
        void setDisplayCurrency('EUR');
      }, [settingsLoaded, setDisplayCurrency]);
      return <Dashboard />;
    }

    render(
      <PortfolioProvider>
        <FlipToEurAfterLoad />
      </PortfolioProvider>
    );

    await waitFor(() => expect(api.fetchDashboardSummary).toHaveBeenCalledTimes(2));

    await act(async () => {
      resolveEur();
    });
    await waitFor(() => {
      expect(
        within(screen.getByLabelText('Current portfolio value')).getByText(/€8,500\.00/)
      ).toBeInTheDocument();
    });

    await act(async () => {
      resolveInr();
    });
    await waitFor(() => {
      expect(
        within(screen.getByLabelText('Current portfolio value')).getByText(/€8,500\.00/)
      ).toBeInTheDocument();
    });
    expect(
      within(screen.getByLabelText('Current portfolio value')).queryByText(/₹1,665,000\.00/)
    ).not.toBeInTheDocument();
  });

  it('ignores stale performance responses when apiQuery changes', async () => {
    api.getSettings.mockResolvedValue({ display_currency: 'INR' });
    api.updateSettings.mockResolvedValue({ display_currency: 'EUR' });
    api.fetchDashboardSummary.mockImplementation((params) =>
      Promise.resolve({
        ...mockSummary,
        display_currency: params.display_currency,
        current_value: params.display_currency === 'INR' ? 1665000 : 8500,
      })
    );

    let resolveInrPerf;
    let resolveEurPerf;
    api.fetchPortfolioPerformance.mockImplementation((_metric, _bench, _range, params) => {
      if (params.display_currency === 'INR') {
        return new Promise((resolve) => {
          resolveInrPerf = () => resolve([{ date: '2026-01-01', value: 1665000, currency: 'INR' }]);
        });
      }
      return new Promise((resolve) => {
        resolveEurPerf = () => resolve([{ date: '2026-01-01', value: 8500, currency: 'EUR' }]);
      });
    });

    let setDisplayCurrencyRef;
    function Harness() {
      const { setDisplayCurrency } = usePortfolio();
      setDisplayCurrencyRef = setDisplayCurrency;
      return <Dashboard />;
    }

    render(
      <PortfolioProvider>
        <Harness />
      </PortfolioProvider>
    );

    await waitFor(() => {
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
        'value',
        null,
        '1Y',
        { portfolio_scope: 'all', display_currency: 'INR' }
      );
    });

    await act(async () => {
      await setDisplayCurrencyRef('EUR');
    });

    await waitFor(() => expect(api.fetchPortfolioPerformance).toHaveBeenCalledTimes(2));

    await act(async () => {
      resolveEurPerf();
    });
    await waitFor(() => {
      expect(
        within(screen.getByLabelText('Current portfolio value')).getByText(/€8,500\.00/)
      ).toBeInTheDocument();
      expect(screen.getByLabelText('Chart latest value')).toHaveTextContent('€8,500.00');
    });

    await act(async () => {
      resolveInrPerf();
    });
    await waitFor(() => {
      expect(screen.getByLabelText('Chart latest value')).toHaveTextContent('€8,500.00');
    });
    expect(screen.getByLabelText('Chart latest value')).not.toHaveTextContent('1,665,000');
  });

  describe('Metric Sheet', () => {
    it('calls getPortfolioMetricSheet with scope, range, currency, and benchmark', async () => {
      api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(api.getPortfolioMetricSheet).toHaveBeenCalledWith({
          portfolio_scope: 'all',
          display_currency: 'EUR',
          range: '1Y',
        });
      });
    });

    it('renders Metric Sheet metrics after successful fetch', async () => {
      api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      const metricSheetSection = await waitFor(() => {
        const section = screen
          .getByRole('heading', { name: 'Metric Sheet' })
          .closest('.dashboard-metric-sheet');
        expect(within(section).getByText('Cumulative Return')).toBeInTheDocument();
        return section;
      });
      expect(metricSheetSection).toHaveClass('metric-sheet');
      expect(metricSheetSection.closest('.dashboard-charts')).toBeNull();
      expect(within(metricSheetSection).getByText('Sharpe Ratio')).toBeInTheDocument();
      expect(within(metricSheetSection).getByText('+12.34%')).toBeInTheDocument();
    });

    it('renders periodic returns and worst drawdown periods from backend', async () => {
      api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      const metricSheetSection = await waitFor(() => {
        const card = screen
          .getByRole('heading', { name: 'Metric Sheet' })
          .closest('.ui-section-card');
        expect(within(card).getByText('Periodic returns')).toBeInTheDocument();
        expect(within(card).getByText('Calendar-Year Return')).toBeInTheDocument();
        return card;
      });
      expect(within(metricSheetSection).getByText('Worst drawdowns')).toBeInTheDocument();
      expect(
        within(metricSheetSection).getByRole('heading', { name: 'Drawdown', level: 3 })
      ).toBeInTheDocument();
      expect(within(metricSheetSection).getByRole('columnheader', { name: 'Jan' })).toBeInTheDocument();
      expect(within(metricSheetSection).getAllByText('+2.10%').length).toBeGreaterThan(0);
      expect(within(metricSheetSection).getByText('Recovered')).toBeInTheDocument();
    });

    it('replaces the standalone drawdown chart with aligned performance panels', async () => {
      api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
      api.getPortfolioMetricSheet.mockResolvedValueOnce({
        ...mockMetricSheet,
        performance_panels: {
          currency: 'EUR',
          return_unit: 'fraction',
          value_unit: 'currency',
          points: [
            {
              date: '2026-01-03',
              daily_return: null,
              cumulative_return: null,
              drawdown: null,
              portfolio_value: null,
            },
            {
              date: '2026-01-04',
              daily_return: 0.1,
              cumulative_return: 0.1,
              drawdown: 0,
              portfolio_value: 2200,
            },
          ],
        },
      });

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      expect(await screen.findByRole('heading', { name: 'Cumulative return' })).toBeInTheDocument();
      expect(screen.getByRole('heading', { name: 'Daily return' })).toBeInTheDocument();
      expect(screen.getByText('Worst drawdowns')).toBeInTheDocument();
      expect(document.querySelector('[data-drawdown-regions]')).not.toBeInTheDocument();
      fireEvent.mouseEnter(screen.getByRole('button', { name: '2026-01-03, unavailable' }));
      const readout = screen.getByTestId('performance-panel-readout');
      expect(readout).toHaveTextContent('Unavailable');
      expect(readout).not.toHaveTextContent('€2,200.00');
    });

    it('handles Metric Sheet payload without periodic_returns or drawdown_periods', async () => {
      api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
      const { periodic_returns: _p, drawdown_periods: _d, ...legacy } = mockMetricSheet;
      api.getPortfolioMetricSheet.mockResolvedValueOnce(legacy);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(
          screen.getByText(/no monthly return data available for this range/i)
        ).toBeInTheDocument();
      });
    });

    it('displays backend Metric Sheet warnings', async () => {
      api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
      api.getPortfolioMetricSheet.mockResolvedValueOnce(mockMetricSheet);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        const metricSheetSection = screen
          .getByRole('heading', { name: 'Metric Sheet' })
          .closest('.ui-section-card');
        expect(within(metricSheetSection).getByText(/split-adjusted/i)).toBeInTheDocument();
      });
    });

    it('shows em dash for null metric values', async () => {
      api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
      api.getPortfolioMetricSheet.mockResolvedValueOnce({
        ...mockMetricSheet,
        metrics: {
          return: {
            cumulative_return: null,
            cagr: null,
            xirr: null,
            xirr_scope: 'full_scope',
            twror: null,
          },
          risk: {
            volatility_annualized: null,
            downside_deviation: null,
            sharpe_ratio: null,
            sortino_ratio: null,
          },
          drawdown: {
            max_drawdown: null,
            longest_drawdown_days: null,
            calmar_ratio: null,
          },
          periods: {
            best_day: null,
            worst_day: null,
            win_rate: null,
            average_daily_return: null,
          },
        },
        benchmark: null,
        warnings: ['Insufficient daily returns to compute risk metrics.'],
      });

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(screen.getAllByText('—').length).toBeGreaterThan(0);
        expect(screen.getByText('Volatility (annualized)')).toBeInTheDocument();
      });
    });

    it('Metric Sheet failure does not break the Dashboard', async () => {
      api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
      api.getPortfolioMetricSheet.mockRejectedValueOnce(new Error('Analytics unavailable'));

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(screen.getByText('Current Value')).toBeInTheDocument();
        expect(screen.getByText('Metric Sheet unavailable')).toBeInTheDocument();
        expect(screen.getByText('Analytics unavailable')).toBeInTheDocument();
      });
      expect(screen.queryByRole('alert', { name: /error loading dashboard/i })).not.toBeInTheDocument();
    });

    it('refetches Metric Sheet when range changes', async () => {
      api.fetchDashboardSummary.mockResolvedValue(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      const perfRange = await screen.findByRole('group', { name: 'performance-time-range' });
      fireEvent.click(within(perfRange).getByRole('button', { name: '30D' }));

      await waitFor(() => {
        expect(api.getPortfolioMetricSheet).toHaveBeenCalledWith(
          expect.objectContaining({ range: '30D' })
        );
      });
    });

    it('passes benchmark to Metric Sheet when benchmark is selected', async () => {
      api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      const benchSel = await screen.findByLabelText('metric-sheet-benchmark');
      fireEvent.change(benchSel, { target: { value: '^GSPC' } });

      await waitFor(() => {
        expect(api.getPortfolioMetricSheet).toHaveBeenCalledWith(
          expect.objectContaining({
            portfolio_scope: 'all',
            display_currency: 'EUR',
            range: '1Y',
            benchmark: '^GSPC',
          })
        );
      });
    });

    it('ignores stale Metric Sheet responses when apiQuery changes', async () => {
      api.getSettings.mockResolvedValue({ display_currency: 'INR' });
      api.updateSettings.mockResolvedValue({ display_currency: 'EUR' });
      api.fetchDashboardSummary.mockResolvedValue({
        ...mockSummary,
        display_currency: 'EUR',
        current_value: 8500,
      });
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

      let resolveInrSheet;
      let resolveEurSheet;
      api.getPortfolioMetricSheet.mockImplementation((params) => {
        if (params.display_currency === 'INR') {
          return new Promise((resolve) => {
            resolveInrSheet = () =>
              resolve({
                ...mockMetricSheet,
                metrics: {
                  ...mockMetricSheet.metrics,
                  return: {
                    ...mockMetricSheet.metrics.return,
                    cumulative_return: 0.99,
                  },
                },
              });
          });
        }
        return new Promise((resolve) => {
          resolveEurSheet = () =>
            resolve({
              ...mockMetricSheet,
              metrics: {
                ...mockMetricSheet.metrics,
                return: {
                  ...mockMetricSheet.metrics.return,
                  cumulative_return: 0.1234,
                },
              },
            });
        });
      });

      function FlipToEurAfterLoad() {
        const { settingsLoaded, setDisplayCurrency } = usePortfolio();
        useEffect(() => {
          if (!settingsLoaded) return;
          void setDisplayCurrency('EUR');
        }, [settingsLoaded, setDisplayCurrency]);
        return <Dashboard />;
      }

      render(
        <PortfolioProvider>
          <FlipToEurAfterLoad />
        </PortfolioProvider>
      );

      await waitFor(() => expect(api.getPortfolioMetricSheet).toHaveBeenCalledTimes(2));

      const metricSheetSection = () =>
        screen.getByRole('heading', { name: 'Metric Sheet' }).closest('.ui-section-card');

      await act(async () => {
        resolveEurSheet();
      });
      await waitFor(() => {
        expect(within(metricSheetSection()).getByText('+12.34%')).toBeInTheDocument();
      });

      await act(async () => {
        resolveInrSheet();
      });
      await waitFor(() => {
        expect(within(metricSheetSection()).getByText('+12.34%')).toBeInTheDocument();
      });
      expect(within(metricSheetSection()).queryByText('+99.00%')).not.toBeInTheDocument();
    });
  });

  describe('progressive overview-first loading (#134)', () => {
    it('starts Value History when scope is ready without waiting for summary (#144)', async () => {
      let resolveSummary;
      api.fetchDashboardSummary.mockImplementation(
        () =>
          new Promise((resolve) => {
            resolveSummary = () => resolve(mockSummary);
          })
      );
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => expect(api.fetchDashboardSummary).toHaveBeenCalledTimes(1));
      await waitFor(() => {
        expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
          'value',
          null,
          '1Y',
          { portfolio_scope: 'all', display_currency: 'EUR' }
        );
      });
      expect(screen.getByLabelText('Current value pending')).toBeInTheDocument();

      await act(async () => {
        resolveSummary();
      });

      expect(
        await within(screen.getByLabelText('Current portfolio value')).findByText(/€18,500\.00/)
      ).toBeInTheDocument();
    });

    it('keeps overview summary failures local while Value History still starts (#144)', async () => {
      api.fetchDashboardSummary.mockRejectedValueOnce(new Error('Summary boom'));
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      expect(await screen.findByRole('heading', { name: 'Portfolio Overview' })).toBeInTheDocument();
      expect(await screen.findByText('Error loading dashboard')).toBeInTheDocument();
      expect(screen.getByText('Summary boom')).toBeInTheDocument();
      expect(screen.getByLabelText('Dashboard section navigation')).toBeInTheDocument();
      await waitFor(() => {
        expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
          'value',
          null,
          '1Y',
          { portfolio_scope: 'all', display_currency: 'EUR' }
        );
      });
    });

    it('keeps cumulative return gated on Summary while Value History is independent (#144 fix-1)', async () => {
      let resolveSummary;
      api.fetchDashboardSummary.mockImplementation(
        () =>
          new Promise((resolve) => {
            resolveSummary = () => resolve(mockSummary);
          })
      );
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => expect(api.fetchPortfolioPerformance).toHaveBeenCalledTimes(1));
      expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
        'value',
        null,
        '1Y',
        { portfolio_scope: 'all', display_currency: 'EUR' }
      );

      const metricGroup = await screen.findByRole('group', { name: 'performance-metric' });
      fireEvent.click(within(metricGroup).getByRole('button', { name: 'Cumulative Return' }));

      expect(api.fetchPortfolioPerformance).toHaveBeenCalledTimes(1);
      expect(
        within(document.getElementById('dashboard-performance')).getByText(
          'Waiting for overview…'
        )
      ).toBeInTheDocument();

      await act(async () => {
        resolveSummary();
      });

      await waitFor(() => {
        expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
          'cumulative_return',
          null,
          '1Y',
          { portfolio_scope: 'all', display_currency: 'EUR' }
        );
      });
      expect(api.fetchPortfolioPerformance.mock.calls.filter((c) => c[0] === 'cumulative_return')).toHaveLength(1);
    });

    it('starts Metric Sheet and Allocation History without scroll (candidate A)', async () => {
      __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_A);
      const deferred = installDeferredObserver();
      api.fetchDashboardSummary.mockResolvedValue(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(api.fetchDashboardSummary).toHaveBeenCalled();
        expect(api.fetchPortfolioPerformance).toHaveBeenCalled();
        expect(api.getPortfolioMetricSheet).toHaveBeenCalledTimes(1);
        expect(api.fetchAllocationHistory).toHaveBeenCalledTimes(1);
      });
      expect(screen.queryByRole('button', { name: 'Load Metric Sheet' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Load Allocation History' })).not.toBeInTheDocument();
      expect(screen.getByText('Portfolio Health')).toBeInTheDocument();

      await act(async () => {
        deferred.triggerAll();
      });
      expect(api.getPortfolioMetricSheet).toHaveBeenCalledTimes(1);
      expect(api.fetchAllocationHistory).toHaveBeenCalledTimes(1);
    });

    it('candidate B starts Allocation only after Metric Sheet settles, while Summary is pending', async () => {
      __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_B);
      const order = [];
      let summarySettled = false;
      let resolveSummary;
      let resolveSheet;
      api.fetchDashboardSummary.mockImplementation(
        () =>
          new Promise((resolve) => {
            order.push('summary');
            resolveSummary = () => {
              summarySettled = true;
              resolve(mockSummary);
            };
          })
      );
      api.fetchPortfolioPerformance.mockImplementation(() => {
        order.push('performance');
        return Promise.resolve(mockPerf);
      });
      api.getPortfolioMetricSheet.mockImplementation(
        () =>
          new Promise((resolve) => {
            expect(summarySettled).toBe(false);
            order.push('metric_sheet');
            resolveSheet = () => resolve(mockMetricSheet);
          })
      );
      api.fetchAllocationHistory.mockImplementation(() => {
        expect(summarySettled).toBe(false);
        order.push('allocation_history');
        return Promise.resolve({
          currency: 'EUR',
          range: 'ALL',
          points: [],
          warnings: [],
        });
      });

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(order).toEqual(expect.arrayContaining(['summary', 'performance', 'metric_sheet']));
      });
      expect(order).not.toContain('allocation_history');
      expect(api.fetchAllocationHistory).not.toHaveBeenCalled();

      await act(async () => {
        resolveSheet();
      });

      await waitFor(() => {
        expect(order).toContain('allocation_history');
      });
      expect(order.indexOf('allocation_history')).toBeGreaterThan(order.indexOf('metric_sheet'));
      expect(summarySettled).toBe(false);
      expect(screen.getByLabelText('Current value pending')).toBeInTheDocument();

      await act(async () => {
        resolveSummary();
      });
    });

    it('candidate B frees the lower slot on Metric Sheet failure without waiting on Summary', async () => {
      __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_B);
      let summarySettled = false;
      let resolveSummary;
      api.fetchDashboardSummary.mockImplementation(
        () =>
          new Promise((resolve) => {
            resolveSummary = () => {
              summarySettled = true;
              resolve(mockSummary);
            };
          })
      );
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);
      api.getPortfolioMetricSheet.mockRejectedValueOnce(new Error('Sheet boom'));
      api.fetchAllocationHistory.mockImplementation(() => {
        expect(summarySettled).toBe(false);
        return Promise.resolve({
          currency: 'EUR',
          range: 'ALL',
          points: [],
          warnings: [],
        });
      });

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      expect(await screen.findByText('Metric Sheet unavailable')).toBeInTheDocument();
      await waitFor(() => {
        expect(api.fetchAllocationHistory).toHaveBeenCalledTimes(1);
      });
      expect(summarySettled).toBe(false);

      await act(async () => {
        resolveSummary();
      });
    });

    it('candidate B ignores stale Metric Sheet settlement for a prior request key', async () => {
      __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_B);
      let resolveOneY;
      let resolveThirtyD;
      api.fetchDashboardSummary.mockResolvedValue(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);
      api.getPortfolioMetricSheet.mockImplementation((params) => {
        if (params.range === '1Y') {
          return new Promise((resolve) => {
            resolveOneY = () => resolve(mockMetricSheet);
          });
        }
        return new Promise((resolve) => {
          resolveThirtyD = () =>
            resolve({
              ...mockMetricSheet,
              range: { code: '30D' },
            });
        });
      });

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => expect(api.getPortfolioMetricSheet).toHaveBeenCalled());
      expect(api.fetchAllocationHistory).not.toHaveBeenCalled();

      const perfRange = await screen.findByRole('group', { name: 'performance-time-range' });
      fireEvent.click(within(perfRange).getByRole('button', { name: '30D' }));

      await waitFor(() => {
        expect(api.getPortfolioMetricSheet).toHaveBeenCalledWith(
          expect.objectContaining({ range: '30D' })
        );
      });
      expect(api.fetchAllocationHistory).not.toHaveBeenCalled();

      await act(async () => {
        resolveOneY();
      });
      expect(api.fetchAllocationHistory).not.toHaveBeenCalled();

      await act(async () => {
        resolveThirtyD();
      });
      await waitFor(() => {
        expect(api.fetchAllocationHistory).toHaveBeenCalledTimes(1);
      });
    });

    it('candidate B does not refetch settled Allocation when only Metric Sheet range changes', async () => {
      __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_B);
      api.fetchDashboardSummary.mockResolvedValue(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);
      api.getPortfolioMetricSheet.mockResolvedValue(mockMetricSheet);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(api.fetchAllocationHistory).toHaveBeenCalledTimes(1);
      });
      expect(
        await screen.findByRole('heading', { name: 'Allocation History' })
      ).toBeInTheDocument();

      const perfRange = screen.getByRole('group', { name: 'performance-time-range' });
      fireEvent.click(within(perfRange).getByRole('button', { name: '30D' }));

      await waitFor(() => {
        expect(api.getPortfolioMetricSheet).toHaveBeenCalledWith(
          expect.objectContaining({ range: '30D' })
        );
      });
      await waitFor(() => {
        expect(api.fetchAllocationHistory).toHaveBeenCalledTimes(1);
      });
      expect(screen.getByRole('heading', { name: 'Allocation History' })).toBeInTheDocument();
    });

    it('starts lower panels while Summary is still pending (candidate A)', async () => {
      __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_A);
      let resolveSummary;
      api.fetchDashboardSummary.mockImplementation(
        () =>
          new Promise((resolve) => {
            resolveSummary = () => resolve(mockSummary);
          })
      );
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(api.getPortfolioMetricSheet).toHaveBeenCalledTimes(1);
        expect(api.fetchAllocationHistory).toHaveBeenCalledTimes(1);
        expect(api.fetchPortfolioPerformance).toHaveBeenCalled();
      });
      expect(screen.getByLabelText('Current value pending')).toBeInTheDocument();

      await act(async () => {
        resolveSummary();
      });
    });

    it('starts lower panels when Summary fails (candidate A)', async () => {
      __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_A);
      api.fetchDashboardSummary.mockRejectedValueOnce(new Error('Summary boom'));
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      expect(await screen.findByText('Error loading dashboard')).toBeInTheDocument();
      await waitFor(() => {
        expect(api.getPortfolioMetricSheet).toHaveBeenCalledTimes(1);
        expect(api.fetchAllocationHistory).toHaveBeenCalledTimes(1);
      });
    });

    it('shows genuine empty Metric Sheet completion, not spinner or error', async () => {
      __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_A);
      api.fetchDashboardSummary.mockResolvedValue(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);
      api.getPortfolioMetricSheet.mockResolvedValue(null);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      expect(
        await screen.findByText('Metric Sheet has no data for this selection.')
      ).toBeInTheDocument();
      expect(screen.queryByText('Loading Metric Sheet…')).not.toBeInTheDocument();
      expect(screen.queryByText('Metric Sheet unavailable')).not.toBeInTheDocument();
    });

    it('keeps Metric Sheet errors local and distinct from empty completion', async () => {
      __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_A);
      api.fetchDashboardSummary.mockResolvedValue(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);
      api.getPortfolioMetricSheet.mockRejectedValueOnce(new Error('Sheet boom'));

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      expect(await screen.findByText('Metric Sheet unavailable')).toBeInTheDocument();
      expect(screen.getByText('Sheet boom')).toBeInTheDocument();
      expect(
        screen.queryByText('Metric Sheet has no data for this selection.')
      ).not.toBeInTheDocument();
      expect(
        within(screen.getByLabelText('Current portfolio value')).getByText(/€18,500\.00/)
      ).toBeInTheDocument();
    });

    it('passes correct scope and range to Metric Sheet and Allocation History', async () => {
      __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_A);
      api.fetchDashboardSummary.mockResolvedValue(mockSummary);
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(api.getPortfolioMetricSheet).toHaveBeenCalledWith({
          portfolio_scope: 'all',
          display_currency: 'EUR',
          range: '1Y',
        });
        expect(api.fetchAllocationHistory).toHaveBeenCalledWith('ALL', {
          portfolio_scope: 'all',
          display_currency: 'EUR',
        });
      });
    });

    it('keeps Value History failures local to the chart', async () => {
      api.fetchDashboardSummary.mockResolvedValue(mockSummary);
      api.fetchPortfolioPerformance.mockRejectedValueOnce(new Error('Chart boom'));

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(screen.getByText('Value History unavailable')).toBeInTheDocument();
        expect(screen.getAllByText('Chart boom').length).toBeGreaterThan(0);
      });
      expect(
        within(screen.getByLabelText('Current portfolio value')).getByText(/€18,500\.00/)
      ).toBeInTheDocument();
      expect(screen.getByText('Portfolio Health')).toBeInTheDocument();
      expect(screen.queryByRole('heading', { name: 'Error loading dashboard' })).not.toBeInTheDocument();
    });

    it('ignores stale in-flight Value History when range changes rapidly', async () => {
      api.fetchDashboardSummary.mockResolvedValue(mockSummary);
      let resolveOneY;
      let resolveThirtyD;
      api.fetchPortfolioPerformance.mockImplementation((_metric, _bench, range) => {
        if (range === '1Y') {
          return new Promise((resolve) => {
            resolveOneY = () =>
              resolve([
                { date: '2026-01-01', value: 100, metric: 'value', currency: 'EUR' },
                { date: '2026-01-02', value: 999, metric: 'value', currency: 'EUR' },
              ]);
          });
        }
        return new Promise((resolve) => {
          resolveThirtyD = () =>
            resolve([
              { date: '2026-03-01', value: 200, metric: 'value', currency: 'EUR' },
              { date: '2026-03-02', value: 210, metric: 'value', currency: 'EUR' },
            ]);
        });
      });

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      const perfRange = await screen.findByRole('group', { name: 'performance-time-range' });
      await waitFor(() => expect(api.fetchPortfolioPerformance).toHaveBeenCalled());
      fireEvent.click(within(perfRange).getByRole('button', { name: '30D' }));

      await waitFor(() => {
        expect(api.fetchPortfolioPerformance).toHaveBeenCalledWith(
          'value',
          null,
          '30D',
          { portfolio_scope: 'all', display_currency: 'EUR' }
        );
      });

      await act(async () => {
        resolveThirtyD();
      });
      await waitFor(() => {
        expect(screen.getByLabelText('Chart latest value')).toHaveTextContent('€210.00');
      });

      await act(async () => {
        resolveOneY();
      });
      await waitFor(() => {
        expect(screen.getByLabelText('Chart latest value')).toHaveTextContent('€210.00');
      });
      expect(screen.getByLabelText('Chart latest value')).not.toHaveTextContent('€999.00');
    });

    it('clears settled Value History success on the first render after range changes', async () => {
      api.fetchDashboardSummary.mockResolvedValue(mockSummary);
      let resolveThirtyD;
      api.fetchPortfolioPerformance.mockImplementation((_metric, _bench, range) => {
        if (range === '30D') {
          return new Promise((resolve) => {
            resolveThirtyD = () =>
              resolve([
                { date: '2026-03-01', value: 200, metric: 'value', currency: 'EUR' },
                { date: '2026-03-02', value: 210, metric: 'value', currency: 'EUR' },
              ]);
          });
        }
        return Promise.resolve(mockPerf);
      });

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(screen.getByLabelText('Chart latest value')).toHaveTextContent('€110.00');
      });

      const perfRange = screen.getByRole('group', { name: 'performance-time-range' });
      fireEvent.click(within(perfRange).getByRole('button', { name: '30D' }));

      expect(screen.queryByLabelText('Chart latest value')).not.toBeInTheDocument();
      expect(screen.getByText(/loading chart/i)).toBeInTheDocument();
      expect(screen.queryByText(/no performance data for this portfolio/i)).not.toBeInTheDocument();

      await act(async () => {
        resolveThirtyD();
      });
      await waitFor(() => {
        expect(screen.getByLabelText('Chart latest value')).toHaveTextContent('€210.00');
      });
    });

    it('clears a settled Value History error when switching metric before the next response', async () => {
      api.fetchDashboardSummary.mockResolvedValue(mockSummary);
      api.fetchPortfolioPerformance
        .mockRejectedValueOnce(new Error('Chart boom'))
        .mockImplementation(() => new Promise(() => {}));

      render(
        <PortfolioProvider>
          <Dashboard />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(screen.getByText('Value History unavailable')).toBeInTheDocument();
        expect(screen.getByText('Chart boom')).toBeInTheDocument();
      });

      fireEvent.click(screen.getByRole('button', { name: 'TWROR' }));

      expect(screen.queryByText('Value History unavailable')).not.toBeInTheDocument();
      expect(screen.queryByText('Chart boom')).not.toBeInTheDocument();
      expect(screen.getByText(/loading chart/i)).toBeInTheDocument();
    });

    it('does not leak Net Contributions or reconciliation status across display currency', async () => {
      api.getSettings.mockResolvedValue({ display_currency: 'INR' });
      api.updateSettings.mockResolvedValue({ display_currency: 'EUR' });
      api.fetchDashboardSummary.mockImplementation((params) =>
        Promise.resolve({
          ...mockSummary,
          display_currency: params.display_currency,
          current_value: params.display_currency === 'INR' ? 1665000 : 8500,
        })
      );
      api.fetchPortfolioPerformance.mockResolvedValue(mockPerf);
      api.fetchNetContributions.mockImplementation((params) => {
        if (params.display_currency === 'INR') {
          return Promise.resolve({
            currency: 'INR',
            net_contributions: 800000,
            coverage_status: 'known_from_inception',
          });
        }
        return new Promise(() => {});
      });
      api.fetchReconciliationReport.mockImplementation((params) => {
        if (params.display_currency === 'INR') {
          return Promise.resolve({
            revision: 'inr',
            status: 'needs_review',
            coverage_since: null,
            net_contributions: {},
            warnings: [],
            checkpoint: null,
            evidence: [],
            blockers: ['missing_checkpoint'],
          });
        }
        return new Promise(() => {});
      });

      let setDisplayCurrencyRef;
      function Harness() {
        const { setDisplayCurrency } = usePortfolio();
        setDisplayCurrencyRef = setDisplayCurrency;
        return <Dashboard />;
      }

      render(
        <PortfolioProvider>
          <Harness />
        </PortfolioProvider>
      );

      await waitFor(() => {
        expect(screen.getByText('+₹800,000.00')).toBeInTheDocument();
        expect(screen.getByRole('link', { name: 'Contribution coverage — Needs review' })).toBeInTheDocument();
      });

      await act(async () => {
        await setDisplayCurrencyRef('EUR');
      });

      await waitFor(() => {
        expect(screen.queryByText('+₹800,000.00')).not.toBeInTheDocument();
        expect(screen.getByLabelText('Net contributions pending')).toBeInTheDocument();
        expect(screen.queryByRole('link', { name: 'Contribution coverage — Needs review' })).not.toBeInTheDocument();
      });
      expect(screen.getByText(/All Portfolios · EUR/)).toBeInTheDocument();
    });
  });

 it('opens one unclipped definition on click and dismisses with Escape', async () => {
    api.fetchDashboardSummary.mockReset().mockResolvedValue({ ...mockSummary, market_data_last_sync_at: '2026-12-03T14:00:00Z' });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(<PortfolioProvider><Dashboard /></PortfolioProvider>);
    expect(await screen.findByText(/Market data refreshed on 03 Dec 2026/)).toBeInTheDocument();
    const button = screen.getByRole('button', { name: 'About Current Value' });
    fireEvent.click(button);
    expect(screen.getAllByRole('tooltip')).toHaveLength(1);
    expect(screen.getByRole('tooltip').parentElement).toBe(document.body);
    expect(screen.getByRole('tooltip')).toHaveTextContent('Holdings at latest cached prices');
    expect(button.closest('[title]')).toBeNull();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
    fireEvent.click(button);
    fireEvent.click(button);
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  });

  it('links Needs review coverage to Transactions and keeps the net contributions qualifier', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    const link = await screen.findByRole('link', { name: 'Contribution coverage — Needs review' });
    expect(link).toHaveAttribute('href', '/transactions#contribution-coverage-review');
    expect(screen.getByText('Since inception')).toBeInTheDocument();
    expect(screen.queryByText('Contribution coverage review')).not.toBeInTheDocument();
    expect(screen.queryByText(/Contribution coverage status:/)).not.toBeInTheDocument();
  });

  it('hides the coverage health link unless review is required', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    api.fetchReconciliationReport.mockResolvedValueOnce({
      revision: 'abc',
      status: 'complete_from_inception',
      coverage_since: null,
      net_contributions: {},
      warnings: [],
      checkpoints: [],
      evidence: [],
    });
    render(
      <PortfolioProvider
        initialPortfolios={[{ id: 2, name: 'Growth', is_active: true, is_default: false }]}
        initialSelection={{ mode: 'portfolio', id: 2, name: 'Growth' }}
        disableFetch
      >
        <Dashboard />
      </PortfolioProvider>
    );
    await screen.findByText('Net Contributions');
    await waitFor(() => {
      expect(api.fetchReconciliationReport).toHaveBeenCalledWith({
        portfolio_id: 2,
        display_currency: 'EUR',
      });
    });
    expect(screen.queryByRole('link', { name: 'Contribution coverage — Needs review' })).not.toBeInTheDocument();
    expect(screen.getByText('Since inception')).toBeInTheDocument();
  });

  it('shows the API realized breakdown without adding a headline card or summing lines', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      realized_pl: 999,
      unrealized_pl: 1,
      total_pl: 1000,
      realized_breakdown: {
        currency: 'EUR',
        fx_status: 'ok',
        warnings: ['Unconverted income is excluded from Realized P/L.'],
        lines: [
          { key: 'sale_gains', label: 'Sale gains', net: 40, gross: null, withholding: null, detail_status: 'not_income' },
          { key: 'dividends', label: 'Dividends', net: 18.4, gross: 25, withholding: 6.6, detail_status: 'gross_and_withholding' },
          { key: 'coupons', label: 'Bond coupons', net: 10, gross: 11.5, withholding: 1.5, detail_status: 'gross_and_withholding' },
          { key: 'broker_cash_interest', label: 'Broker cash interest', net: 5, gross: 6, withholding: 1, detail_status: 'gross_and_withholding' },
          { key: 'savings_cash_interest', label: 'Savings cash interest', net: 0.4, gross: null, withholding: null, detail_status: 'net_only' },
          { key: 'fixed_deposit_income', label: 'Fixed-deposit income', net: null, gross: null, withholding: null, detail_status: 'fx_unavailable' },
        ],
      },
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    const breakdown = await screen.findByTestId('realized-breakdown');
    expect(within(screen.getByTestId('dashboard-kpi-strip')).getByTitle('+€999.00')).toBeInTheDocument();
    expect(within(breakdown).getByTitle('+€40.00')).toBeInTheDocument();
    expect(within(breakdown).getByTitle('+€18.40')).toBeInTheDocument();
    expect(within(breakdown).getAllByText(/Gross/).length).toBeGreaterThan(0);
    expect(within(breakdown).getByTitle('€25.00')).toBeInTheDocument();
    expect(within(breakdown).getByTitle('+€6.60')).toBeInTheDocument();
    expect(within(breakdown).getByText('Broker cash interest')).toBeInTheDocument();
    expect(within(breakdown).getByText('Savings cash interest')).toBeInTheDocument();
    expect(within(breakdown).getByText('Tax detail unavailable')).toBeInTheDocument();
    expect(within(breakdown).getByText('Unavailable')).toBeInTheDocument();
    expect(within(breakdown).getByText('FX unavailable')).toBeInTheDocument();
    expect(within(breakdown).getByText(/Unconverted income is excluded/)).toBeInTheDocument();
    expect(within(breakdown).queryByTitle('+€999.00')).not.toBeInTheDocument();
    expect(screen.queryByText('Cash Interest Earned')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Realized P/L breakdown' })).toBeInTheDocument();
    expect(within(screen.getByTestId('dashboard-kpi-strip')).getByRole('button', { name: 'About Realized P/L' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'About Realized P/L' }));
    expect(await screen.findByRole('tooltip')).toHaveTextContent(/net credited dividends/i);
    expect(screen.getByRole('tooltip')).toHaveTextContent(/redemption principal are excluded/i);
  });

  it('shows unknown withholding and a partial line without inventing zero tax', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      realized_pl: 34,
      unrealized_pl: 0,
      total_pl: 34,
      fx_status: 'fx_partial',
      warnings: ['Some income in a line could not be converted and is excluded from Realized P/L.'],
      realized_breakdown: {
        currency: 'EUR',
        fx_status: 'fx_partial',
        warnings: ['Some income in a line could not be converted and is excluded from Realized P/L.'],
        lines: [
          { key: 'dividends', label: 'Dividends', net: 25, gross: 25, withholding: null, detail_status: 'withholding_unavailable' },
          { key: 'coupons', label: 'Bond coupons', net: 4, gross: 4, withholding: 0, detail_status: 'gross_and_withholding' },
          { key: 'broker_cash_interest', label: 'Broker cash interest', net: 5, gross: null, withholding: null, detail_status: 'fx_partial' },
        ],
      },
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    const breakdown = await screen.findByTestId('realized-breakdown');
    const dividends = within(breakdown).getByTestId('realized-line-dividends');
    expect(within(dividends).getByTitle('€25.00')).toBeInTheDocument();
    expect(within(dividends).getByText('Withholding not disclosed')).toBeInTheDocument();
    expect(within(dividends).queryByTitle('€0.00')).not.toBeInTheDocument();

    const coupons = within(breakdown).getByTestId('realized-line-coupons');
    expect(within(coupons).getByTitle('€0.00')).toBeInTheDocument();
    expect(within(coupons).queryByText('Withholding not disclosed')).not.toBeInTheDocument();

    const interest = within(breakdown).getByTestId('realized-line-broker_cash_interest');
    expect(within(interest).getByTitle('+€5.00')).toBeInTheDocument();
    expect(within(interest).getByText('Only converted amounts are included')).toBeInTheDocument();
    expect(within(interest).queryByText('Unavailable')).not.toBeInTheDocument();
    expect(within(breakdown).getByText(/could not be converted/i)).toBeInTheDocument();
  });

  it('shows gross sale gains apart from recorded costs and proven refunds', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      realized_pl: 86,
      unrealized_pl: 1,
      total_pl: 87,
      realized_breakdown: {
        currency: 'EUR',
        fx_status: 'ok',
        warnings: [],
        lines: [
          { key: 'sale_gains', label: 'Sale gains', net: 100, gross: null, withholding: null, detail_status: 'not_income' },
          { key: 'trading_costs', label: 'Trading costs', net: -11, gross: null, withholding: null, detail_status: 'known' },
          { key: 'sale_withholding', label: 'Sale withholding', net: -4, gross: null, withholding: null, detail_status: 'known' },
          { key: 'standalone_tax', label: 'Taxes', net: -1, gross: null, withholding: null, detail_status: 'known' },
          { key: 'refunds', label: 'Refunds', net: 2, gross: null, withholding: null, detail_status: 'known' },
        ],
      },
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    const breakdown = await screen.findByTestId('realized-breakdown');
    expect(within(screen.getByTestId('dashboard-kpi-strip')).getByTitle('+€86.00')).toBeInTheDocument();
    expect(within(breakdown).getByText('Trading costs')).toBeInTheDocument();
    expect(within(breakdown).getByText('Sale withholding')).toBeInTheDocument();
    expect(within(breakdown).getByText('Taxes')).toBeInTheDocument();
    expect(within(breakdown).getByText('Refunds')).toBeInTheDocument();
    expect(within(breakdown).getByTitle('+€100.00')).toBeInTheDocument();
    expect(within(breakdown).getByTitle('−€11.00')).toBeInTheDocument();
    expect(within(breakdown).getByTitle('+€2.00')).toBeInTheDocument();
    expect(within(breakdown).queryByTitle('+€86.00')).not.toBeInTheDocument();
  });

  it('shows five headline cards and keeps warnings and deep links outside that row', async () => {
    api.fetchNetContributions.mockResolvedValueOnce({
      currency: 'EUR',
      net_contributions: 8000,
      coverage_status: 'partial_known',
    });
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      fx_status: 'fx_unavailable',
      warnings: ['Latest cached NAV missing for mutual fund SCHEME'],
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );

    const strip = await screen.findByTestId('dashboard-kpi-strip');
    for (const label of ['Net Contributions', 'Total P/L', 'Realized P/L', 'Unrealized P/L', 'XIRR']) {
      expect(within(strip).getByText(label)).toBeInTheDocument();
    }
    expect(within(strip).getAllByRole('button', { name: /^About / })).toHaveLength(5);
    expect(within(strip).queryByText('Current Value')).not.toBeInTheDocument();
    expect(within(strip).queryByText('Total Invested')).not.toBeInTheDocument();
    expect(within(strip).queryByText('Data status')).not.toBeInTheDocument();
    expect(within(strip).queryByText('Cash Allocation %')).not.toBeInTheDocument();
    expect(within(strip).queryByText('Benchmark delta')).not.toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText('Since inception (partial)')).toBeInTheDocument();
    });
    expect(within(screen.getByTestId('dashboard-portfolio-details')).getByText('Total Invested')).toBeInTheDocument();
    expect(screen.getByText('Latest cached NAV missing for mutual fund SCHEME')).toBeInTheDocument();
    expect(screen.getAllByText('FX unavailable for one or more dates.').length).toBeGreaterThan(0);
    expect(screen.getByRole('link', { name: 'Overview' })).toHaveAttribute('href', '#dashboard-overview');
    expect(screen.getByRole('link', { name: 'Performance' })).toHaveAttribute('href', '#dashboard-performance');
    expect(screen.getByRole('link', { name: 'Allocation' })).toHaveAttribute('href', '#dashboard-allocation');
    expect(screen.getByRole('link', { name: 'Health' })).toHaveAttribute('href', '#dashboard-health');
    expect(screen.getByRole('link', { name: 'Metric Sheet' })).toHaveAttribute('href', '#dashboard-metric-sheet');
    expect(screen.getByRole('link', { name: 'Contribution coverage — Needs review' }))
      .toHaveAttribute('href', '/transactions#contribution-coverage-review');
    expect(screen.getByText(/All Portfolios · EUR/)).toBeInTheDocument();
  });

  it('puts missing prices in Portfolio Health when holdings say so', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      warnings: [],
      holdings: [{ asset_symbol: 'AAA', price_status: 'price_missing' }],
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    expect(await screen.findByText('Cached price or NAV is missing for 1 holding.')).toBeInTheDocument();
    expect(within(screen.getByTestId('dashboard-kpi-strip')).queryByText('Data status')).not.toBeInTheDocument();
  });

  it('shows backend bucket share and native amount without a cash headline', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      allocation_buckets: {
        currency: 'EUR',
        fx_status: 'ok',
        buckets: [
          { label: 'Equity', value: 50, percentage: 40, native_value: 100, native_currency: 'USD', currency: 'EUR' },
          { label: 'Debt', value: 50, percentage: 60 },
        ],
      },
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    const equity = (await screen.findByText('Equity')).closest('.dashboard-allocation-row');
    expect(equity).toHaveTextContent('€50.00');
    expect(equity).toHaveTextContent('$100.00');
    expect(equity).toHaveTextContent('40.0%');
    expect(equity).not.toHaveTextContent('50.0%');
    expect(screen.getByText('Debt').closest('.dashboard-allocation-row')).toHaveTextContent('60.0%');
    expect(screen.queryByText(/Cash Allocation %:/)).not.toBeInTheDocument();
    expect(screen.getByTestId('allocation-preview-bar').children).toHaveLength(2);
  });

  it('keeps an empty allocation preview from inventing a cash percentage', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce({
      ...mockSummary,
      current_value: 0,
      total_invested: 0,
      realized_pl: null,
      unrealized_pl: null,
      total_pl: null,
      xirr: null,
      allocation_buckets: {
        currency: 'EUR',
        fx_status: 'ok',
        buckets: [],
        cash_allocation: { status: 'unavailable', unavailable_reason: 'nonpositive_total', percentage: null },
      },
    });
    api.fetchPortfolioPerformance.mockResolvedValueOnce([]);
    render(
      <PortfolioProvider
        initialPortfolios={[{ id: 3, name: 'Empty', is_active: true, is_default: false }]}
        initialSelection={{ mode: 'portfolio', id: 3, name: 'Empty' }}
        disableFetch
      >
        <Dashboard />
      </PortfolioProvider>
    );
    expect(await screen.findByText(/Allocation preview unavailable/)).toBeInTheDocument();
    expect(screen.queryByText(/Cash Allocation %:/)).not.toBeInTheDocument();
    expect(screen.getByText(/Cash allocation unavailable \(nonpositive_total\)/)).toBeInTheDocument();
    const strip = screen.getByTestId('dashboard-kpi-strip');
    expect(within(strip).getByText('XIRR')).toBeInTheDocument();
    expect(within(strip).getByText('N/A')).toBeInTheDocument();
    expect(screen.getByText(/Empty · EUR/)).toBeInTheDocument();
  });

  it('opens one unclipped definition from the keyboard and dismisses it', async () => {
    api.fetchDashboardSummary.mockResolvedValueOnce(mockSummary);
    api.fetchPortfolioPerformance.mockResolvedValueOnce(mockPerf);
    render(
      <PortfolioProvider>
        <Dashboard />
      </PortfolioProvider>
    );
    const total = await screen.findByRole('button', { name: 'About Total P/L' });
    const xirr = screen.getByRole('button', { name: 'About XIRR' });
    expect(total).not.toHaveAttribute('tabindex', '-1');
    const originalRect = HTMLElement.prototype.getBoundingClientRect;
    const originalHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetHeight');
    const previousWidth = window.innerWidth;
    const previousHeight = window.innerHeight;
    window.innerWidth = 960;
    window.innerHeight = 720;
    HTMLElement.prototype.getBoundingClientRect = function metricRect() {
      if (this.getAttribute?.('aria-label') === 'About Total P/L') {
        return {
          left: 900, right: 940, top: 680, bottom: 708, width: 40, height: 28, x: 900, y: 680, toJSON() { return {}; },
        };
      }
      return { left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0, x: 0, y: 0, toJSON() { return {}; } };
    };
    Object.defineProperty(HTMLElement.prototype, 'offsetHeight', {
      configurable: true,
      get() {
        return this.getAttribute?.('role') === 'tooltip' ? 180 : 0;
      },
    });
    try {
      await act(async () => {
        total.focus();
        fireEvent.focus(total);
      });
      const tip = await screen.findByRole('tooltip');
      expect(total).toHaveFocus();
      const left = Number.parseFloat(tip.style.left);
      const top = Number.parseFloat(tip.style.top);
      const width = Number.parseFloat(tip.style.width);
      expect(left).toBeGreaterThanOrEqual(12);
      expect(top).toBeGreaterThanOrEqual(12);
      expect(left + width).toBeLessThanOrEqual(window.innerWidth - 12);
      expect(top + 180).toBeLessThanOrEqual(window.innerHeight - 12);
      expect(screen.getAllByRole('tooltip')).toHaveLength(1);
      expect(tip).toHaveTextContent('Realized P/L plus Unrealized P/L');
      expect(within(screen.getByTestId('dashboard-kpi-strip')).queryByText('Realized P/L plus Unrealized P/L')).not.toBeInTheDocument();
      fireEvent.click(xirr);
      expect(screen.getAllByRole('tooltip')).toHaveLength(1);
      expect(screen.getByRole('tooltip')).toHaveTextContent(/money-weighted return/i);
      expect(screen.getByRole('tooltip')).not.toHaveTextContent('Realized P/L plus Unrealized P/L');
      fireEvent.keyDown(document, { key: 'Escape' });
      expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
      expect(xirr).toHaveFocus();
    } finally {
      HTMLElement.prototype.getBoundingClientRect = originalRect;
      if (originalHeight) Object.defineProperty(HTMLElement.prototype, 'offsetHeight', originalHeight);
      window.innerWidth = previousWidth;
      window.innerHeight = previousHeight;
    }
  });

});
