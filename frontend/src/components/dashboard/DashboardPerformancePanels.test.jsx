import { createElement } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import DashboardPerformancePanels, { performancePanelHeight } from './DashboardPerformancePanels';

vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }) => <div data-testid="recharts-wrapper">{children}</div>,
  AreaChart: ({ children, data, syncId }) => (
    <div
      data-testid="performance-area-chart"
      data-sync-id={syncId}
      data-dates={(data || []).map((point) => point.date).join(',')}
    >
      {children}
    </div>
  ),
  Area: ({ dataKey, connectNulls }) => (
    <div data-testid={`performance-area-${dataKey}`} data-connect-nulls={String(connectNulls)} />
  ),
  XAxis: () => <div />,
  YAxis: () => <div />,
  CartesianGrid: () => <div />,
  Tooltip: ({ content: Content }) => {
    if (!Content) return null;
    const sample = {
      active: true,
      label: '2026-01-04',
      payload: [
        {
          dataKey: 'cumulative_return',
          payload: {
            date: '2026-01-04',
            cumulative_return: 0.1,
            drawdown: 0,
            daily_return: 0.1,
            portfolio_value: 2200,
          },
        },
      ],
    };
    const rendered = typeof Content === 'function'
      ? Content(sample)
      : createElement(Content.type, { ...Content.props, ...sample });
    return <div>{rendered}</div>;
  },
}));

const panels = {
  currency: 'EUR',
  return_unit: 'fraction',
  value_unit: 'currency',
  points: [
    {
      date: '2026-01-01',
      daily_return: null,
      cumulative_return: null,
      drawdown: null,
      portfolio_value: 1000,
    },
    {
      date: '2026-01-02',
      daily_return: 0,
      cumulative_return: 0,
      drawdown: 0,
      portfolio_value: 2000,
    },
    {
      date: '2026-01-03',
      daily_return: null,
      cumulative_return: null,
      drawdown: null,
      portfolio_value: null,
      qualifier: 'FX unavailable',
    },
    {
      date: '2026-01-04',
      daily_return: 0.1,
      cumulative_return: 0.1,
      drawdown: 0,
      portfolio_value: 2200,
      pending: 'valuation',
    },
  ],
};

describe('DashboardPerformancePanels', () => {
  it('aligns three themed panels and keeps a gap on its own date', () => {
    expect(performancePanelHeight(1280)).toBe(220);
    expect(performancePanelHeight(600)).toBe(160);
    render(
      <DashboardPerformancePanels
        panels={panels}
        rangeCode="1Y"
        portfolioName="Scalablefolio"
        sharpeRatio={1.24}
      />,
    );

    expect(screen.getByRole('heading', { name: 'Cumulative return' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Drawdown' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Daily return' })).toBeInTheDocument();
    expect(screen.getAllByTestId('performance-area-chart')).toHaveLength(3);
    screen.getAllByTestId('performance-area-chart').forEach((chart) => {
      expect(chart).toHaveAttribute('data-sync-id', 'dashboard-performance-panels');
      expect(chart).toHaveAttribute('data-dates', '2026-01-01,2026-01-02,2026-01-03,2026-01-04');
    });
    expect(screen.getByTestId('performance-area-cumulative_return')).toHaveAttribute('data-connect-nulls', 'false');
    expect(screen.getByTestId('performance-area-drawdown')).toHaveAttribute('data-connect-nulls', 'false');
    expect(screen.getByTestId('performance-area-daily_return')).toHaveAttribute('data-connect-nulls', 'false');
    expect(screen.getByText(/Scalablefolio · 1Y · EUR/)).toBeInTheDocument();
    expect(screen.getByText('Sharpe 1.24')).toBeInTheDocument();
    const tooltips = screen.getAllByTestId('performance-panel-tooltip-cumulative_return');
    expect(tooltips[0]).toHaveTextContent('2026-01-04');
    expect(tooltips[0]).toHaveTextContent('+10.00%');
  });

  it.each(['Statement-supported pending proceeds', 'Estimated pending proceeds', 'Pending proceeds unavailable'])('retains the API pending qualifier %s during date inspection', (qualifier) => {
    render(<DashboardPerformancePanels panels={{...panels, points: [{date: '2026-03-16', portfolio_value: null, daily_return: null, cumulative_return: null, drawdown: null, qualifier}]}} />);
    fireEvent.focus(screen.getByRole('button', {name: '2026-03-16, unavailable'}));
    expect(screen.getByTestId('performance-panel-readout')).toHaveTextContent(qualifier);
    expect(screen.getByTestId('performance-panel-readout')).toHaveTextContent('Unavailable');
  });

  it('inspects money and percentages by hover, keyboard, and touch without moving a gap', () => {
    render(<DashboardPerformancePanels panels={panels} sharpeRatio={null} />);
    const readout = screen.getByTestId('performance-panel-readout');
    const funded = screen.getByRole('button', { name: '2026-01-02' });
    const gap = screen.getByRole('button', { name: '2026-01-03, unavailable' });
    const later = screen.getByRole('button', { name: '2026-01-04' });

    fireEvent.mouseEnter(funded);
    expect(readout).toHaveTextContent('2026-01-02');
    expect(readout).toHaveTextContent('€2,000.00');
    expect(readout).not.toHaveTextContent('€2,200.00');
    expect(readout).not.toHaveTextContent('€1,100.00');

    fireEvent.focus(gap);
    expect(readout).toHaveTextContent('2026-01-03');
    expect(readout).toHaveTextContent('Unavailable');
    expect(readout).toHaveTextContent('FX unavailable');
    expect(readout).not.toHaveTextContent('€2,000.00');
    expect(readout).not.toHaveTextContent('€2,200.00');

    fireEvent.pointerUp(later);
    expect(readout).toHaveTextContent('Portfolio value €2,200.00');
    expect(readout).toHaveTextContent('Cumulative return +10.00%');
    expect(readout).toHaveTextContent('Pending valuation');
    expect(readout).not.toHaveTextContent('€1,100.00');

    fireEvent.keyDown(screen.getByRole('toolbar', { name: 'Inspect performance date' }), { key: 'ArrowLeft' });
    expect(readout).toHaveTextContent('2026-01-03');
    expect(readout).not.toHaveTextContent('€2,200.00');
    expect(screen.getByText('Sharpe unavailable')).toBeInTheDocument();
  });
});