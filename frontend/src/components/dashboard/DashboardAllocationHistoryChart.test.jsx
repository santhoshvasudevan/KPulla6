import { createElement } from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import DashboardAllocationHistoryChart, { allocationHistoryChartHeight } from './DashboardAllocationHistoryChart';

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
  as_of: '2026-02-28',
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
  as_of: '2026-01-31',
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

const pendingHistory = {
  currency: 'EUR',
  range: '1Y',
  as_of: '2026-03-31',
  points: [
    {
      date: '2026-03-31',
      status: 'ok',
      qualifier: 'Estimated',
      total_value: 1000,
      equity: { value: 500, percentage: 50 },
      debt: { value: 0, percentage: 0 },
      cash: { value: 200, percentage: 20 },
      other: { value: 100, percentage: 10 },
      pending: { value: 200, percentage: 20, qualifier: 'Pending valuation' },
    },
  ],
};

describe('DashboardAllocationHistoryChart', () => {
  it('keeps a desktop plot near 480px and a shorter plot on narrower widths', () => {
    expect(allocationHistoryChartHeight(1280)).toBe(480);
    expect(allocationHistoryChartHeight(1024)).toBe(480);
    expect(allocationHistoryChartHeight(800)).toBe(360);
    expect(allocationHistoryChartHeight(600)).toBe(240);

    render(<DashboardAllocationHistoryChart allocationHistory={mixedHistory} />);
    expect(screen.getByTestId('allocation-history-plot')).toHaveStyle({
      height: `${allocationHistoryChartHeight(window.innerWidth)}px`,
    });
  });

  it('keeps the current table on the unavailable as-of date and leaves gaps unbridged', () => {
    render(<DashboardAllocationHistoryChart allocationHistory={cashOnlyHistory} />);

    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/inspect observation/i)).not.toBeInTheDocument();
    expect(screen.getByTestId('allocation-area-chart')).toHaveAttribute('data-point-count', '2');
    expect(screen.getByTestId('allocation-band-cash')).toHaveAttribute('data-connect-nulls', 'false');
    expect(screen.queryByTestId('allocation-band-other')).not.toBeInTheDocument();

    const current = screen.getByRole('table', { name: 'Current allocation' });
    expect(current.querySelector('time')).toHaveAttribute('datetime', '2026-02-28');
    expect(current).toHaveTextContent('unavailable');
    expect(current).toHaveTextContent('missing_or_nonpositive_total');
    expect(within(current).getByRole('row', { name: /Cash/i })).toHaveTextContent('—');
    expect(current).not.toHaveTextContent('€1,000.00');
    expect(screen.getByTestId('allocation-history-tooltip')).toHaveTextContent('€400.00');
  });

  it('shows an older observation from hover, focus, touch, and keys without changing the current table', () => {
    render(<DashboardAllocationHistoryChart allocationHistory={cashOnlyHistory} />);
    const current = screen.getByRole('table', { name: 'Current allocation' });
    const january = screen.getByRole('button', { name: '2026-01-31' });
    const february = screen.getByRole('button', { name: '2026-02-28, unavailable' });

    fireEvent.mouseEnter(january);
    let historical = screen.getByRole('table', { name: 'Historical allocation on 2026-01-31' });
    expect(within(historical).getByRole('row', { name: /Cash/i })).toHaveTextContent('100.00%');
    expect(within(historical).getByRole('row', { name: /Cash/i })).toHaveTextContent('€1,000.00');
    expect(current).not.toHaveTextContent('€1,000.00');

    fireEvent.focus(february);
    historical = screen.getByRole('table', { name: 'Historical allocation on 2026-02-28' });
    expect(historical).toHaveTextContent('missing_or_nonpositive_total');
    expect(historical).not.toHaveTextContent('€1,000.00');
    expect(current.querySelector('time')).toHaveAttribute('datetime', '2026-02-28');

    fireEvent.pointerUp(january);
    expect(screen.getByRole('table', { name: 'Historical allocation on 2026-01-31' })).toHaveTextContent('€1,000.00');
    expect(current).not.toHaveTextContent('€1,000.00');

    fireEvent.keyDown(screen.getByRole('toolbar', { name: 'Inspect historical allocation' }), { key: 'ArrowRight' });
    historical = screen.getByRole('table', { name: 'Historical allocation on 2026-02-28' });
    expect(historical).toHaveTextContent('unavailable');
    expect(current).not.toHaveTextContent('€1,000.00');
  });

  it('keeps Other on the current table when the as-of observation includes it', () => {
    render(<DashboardAllocationHistoryChart allocationHistory={mixedHistory} />);
    expect(screen.getByTestId('allocation-band-other')).toBeInTheDocument();
    const current = screen.getByRole('table', { name: 'Current allocation' });
    expect(current.querySelector('time')).toHaveAttribute('datetime', '2026-01-31');
    expect(within(current).getByRole('row', { name: /Equity/i })).toHaveTextContent('40.00%');
    expect(within(current).getByRole('row', { name: /Equity/i })).toHaveTextContent('€400.00');
    expect(within(current).getByRole('row', { name: /^Other/i })).toHaveTextContent('€100.00');
  });

  it('renders Pending and an estimate qualifier only from the payload', () => {
    render(<DashboardAllocationHistoryChart allocationHistory={pendingHistory} />);
    expect(screen.getByTestId('allocation-band-pending')).toBeInTheDocument();
    const current = screen.getByRole('table', { name: 'Current allocation' });
    expect(current).toHaveTextContent('Estimated');
    const pending = within(current).getByRole('row', { name: /Pending/i });
    expect(pending).toHaveTextContent('20.00%');
    expect(pending).toHaveTextContent('€200.00');
    expect(pending).toHaveTextContent('Pending valuation');
    expect(within(current).getByRole('row', { name: /^Total/i })).not.toHaveTextContent('100.00%');
  });

  it('keeps an all-gap series visible as the current table', () => {
    render(
      <DashboardAllocationHistoryChart
        allocationHistory={{
          currency: 'EUR',
          range: '1Y',
          as_of: '2026-02-28',
          points: [cashOnlyHistory.points[1]],
        }}
      />,
    );
    expect(screen.getByText(/all observations in this range are unavailable/i)).toBeInTheDocument();
    const current = screen.getByRole('table', { name: 'Current allocation' });
    expect(current).toHaveTextContent('missing_or_nonpositive_total');
    expect(current).not.toHaveTextContent('€1,000.00');
  });

  it('does not replace a missing current observation with an older complete one', () => {
    render(
      <DashboardAllocationHistoryChart
        allocationHistory={{
          ...cashOnlyHistory,
          as_of: '2026-03-31',
        }}
      />,
    );
    const current = screen.getByRole('table', { name: 'Current allocation' });
    expect(current.querySelector('time')).toHaveAttribute('datetime', '2026-03-31');
    expect(current).toHaveTextContent('missing_current');
    expect(current).not.toHaveTextContent('€1,000.00');
  });
});
