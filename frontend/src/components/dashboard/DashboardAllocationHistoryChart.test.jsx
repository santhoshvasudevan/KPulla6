import { createElement } from 'react';
import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import DashboardAllocationHistoryChart from './DashboardAllocationHistoryChart';

vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }) => <div data-testid="recharts-wrapper">{children}</div>,
  AreaChart: ({ children, data }) => (
    <div data-testid="allocation-area-chart" data-point-count={data?.length ?? 0}>
      {children}
    </div>
  ),
  Area: ({ dataKey, name, stackId, connectNulls }) => (
    <div
      data-testid={`allocation-band-${dataKey}`}
      data-name={name}
      data-stack-id={stackId}
      data-connect-nulls={String(connectNulls)}
    />
  ),
  XAxis: () => <div data-testid="x-axis" />,
  YAxis: () => <div data-testid="y-axis" />,
  CartesianGrid: () => <div />,
  Legend: ({ payload }) => (
    <div data-testid="allocation-legend">
      {(payload || []).map((item) => (
        <span key={item.id || item.value}>{item.value}</span>
      ))}
    </div>
  ),
  Tooltip: ({ content: Content }) => {
    if (!Content) return null;
    const sample = {
      active: true,
      label: '2026-01-31',
      payload: [
        {
          payload: {
            date: '2026-01-31',
            status: 'ok',
            equity: 40,
            debt: 20,
            cash: 40,
            other: 0,
            equityValue: 400,
            debtValue: 200,
            cashValue: 400,
            otherValue: 0,
            totalValue: 1000,
          },
        },
      ],
    };
    const rendered =
      typeof Content === 'function'
        ? Content(sample)
        : createElement(Content.type, { ...Content.props, ...sample });
    return <div data-testid="chart-tooltip-host">{rendered}</div>;
  },
}));

const cashOnlyHistory = {
  currency: 'EUR',
  range: '1Y',
  points: [
    {
      date: '2026-01-31',
      status: 'ok',
      total_value: 1000,
      equity: { value: 0, percentage: 0 },
      debt: { value: 0, percentage: 0 },
      cash: { value: 1000, percentage: 100 },
      other: { value: 0, percentage: 0 },
    },
    {
      date: '2026-02-28',
      status: 'unavailable',
      reason: 'missing_or_nonpositive_total',
      total_value: null,
      equity: null,
      debt: null,
      cash: null,
      other: null,
    },
  ],
  warnings: [],
};

const mixedHistory = {
  currency: 'EUR',
  range: '1Y',
  points: [
    {
      date: '2026-01-31',
      status: 'ok',
      total_value: 1000,
      equity: { value: 400, percentage: 40 },
      debt: { value: 200, percentage: 20 },
      cash: { value: 300, percentage: 30 },
      other: { value: 100, percentage: 10 },
    },
  ],
  warnings: [],
};

describe('DashboardAllocationHistoryChart', () => {
  it('renders stacked allocation bands with legend and amount inspection for cash-only data', () => {
    render(<DashboardAllocationHistoryChart allocationHistory={cashOnlyHistory} />);

    expect(screen.getByTestId('allocation-area-chart')).toHaveAttribute('data-point-count', '2');
    expect(screen.getByTestId('allocation-band-equity')).toHaveAttribute('data-stack-id', 'allocation');
    expect(screen.getByTestId('allocation-band-debt')).toHaveAttribute('data-connect-nulls', 'false');
    expect(screen.getByTestId('allocation-band-cash')).toHaveAttribute('data-name', 'Cash');
    expect(screen.queryByTestId('allocation-band-other')).not.toBeInTheDocument();
    expect(screen.getByTestId('allocation-legend')).toHaveTextContent('Cash');

    const table = screen.getByRole('table', { name: /allocation history observation details/i });
    expect(within(table).getByRole('row', { name: /Cash/i })).toHaveTextContent('100.00%');
    expect(within(table).getByRole('row', { name: /Cash/i })).toHaveTextContent('€1,000.00');
    expect(screen.getByTestId('allocation-history-tooltip')).toHaveTextContent('Cash');
    expect(screen.getByTestId('allocation-history-tooltip')).toHaveTextContent('€400.00');
  });

  it('keeps Other band when present and exposes mixed bucket amounts', () => {
    render(<DashboardAllocationHistoryChart allocationHistory={mixedHistory} />);
    expect(screen.getByTestId('allocation-band-other')).toBeInTheDocument();
    const table = screen.getByRole('table', { name: /allocation history observation details/i });
    expect(within(table).getByRole('row', { name: /Equity/i })).toHaveTextContent('40.00%');
    expect(within(table).getByRole('row', { name: /Equity/i })).toHaveTextContent('€400.00');
    expect(within(table).getByRole('row', { name: /Other/i })).toHaveTextContent('€100.00');
  });
});
