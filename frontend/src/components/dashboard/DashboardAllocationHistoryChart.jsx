import { useMemo, useState } from 'react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { formatCurrency } from '../../utils/formatters';
import {
  ChartEmptyState,
  getChartAxisStroke,
  getChartAxisTick,
  getChartGridProps,
  getChartHeight,
  getChartTooltipStyle,
} from '../charts';
import { EmptyState, LoadingState, WarningBanner } from '../ui';

const SERIES = [
  { key: 'equity', label: 'Equity', color: '#2563eb' },
  { key: 'debt', label: 'Debt', color: '#7c3aed' },
  { key: 'cash', label: 'Cash', color: '#16a34a' },
  { key: 'other', label: 'Other', color: '#f59e0b' },
];

function axisDateFormatter(value) {
  if (!value) return '';
  const d = new Date(`${value}T00:00:00`);
  if (Number.isNaN(d.getTime())) return String(value);
  return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

function formatPercent(value) {
  if (value == null || Number.isNaN(Number(value))) return '—';
  return `${Number(value).toFixed(2)}%`;
}

function AllocationHistoryTooltip({ active, payload, label, currency }) {
  if (!active || !payload?.length) return null;
  const point = payload[0]?.payload;
  if (!point || point.status !== 'ok') {
    return (
      <div className="ui-chart-tooltip" style={getChartTooltipStyle()} data-testid="allocation-history-tooltip">
        <div className="ui-chart-tooltip__label">{axisDateFormatter(label)}</div>
        <div>Unavailable observation (data gap)</div>
      </div>
    );
  }
  return (
    <div className="ui-chart-tooltip" style={getChartTooltipStyle()} data-testid="allocation-history-tooltip">
      <div className="ui-chart-tooltip__label">{axisDateFormatter(label)}</div>
      <ul className="ui-chart-tooltip__list">
        {SERIES.map((series) => {
          const percentage = point[series.key];
          const amount = point[`${series.key}Value`];
          if (percentage == null && amount == null) return null;
          return (
            <li key={series.key} style={{ color: series.color }}>
              <strong>{series.label}</strong>
              {': '}
              {formatPercent(percentage)}
              {' · '}
              {amount == null ? '—' : formatCurrency(amount, currency)}
            </li>
          );
        })}
      </ul>
      <div>
        Total: {point.totalValue == null ? '—' : formatCurrency(point.totalValue, currency)}
      </div>
    </div>
  );
}

export default function DashboardAllocationHistoryChart({
  allocationHistory,
  loading = false,
  axisDateFormatter: formatAxisDate = axisDateFormatter,
}) {
  const [selectedDate, setSelectedDate] = useState('');
  const currency = allocationHistory?.currency || 'EUR';

  const chartData = useMemo(() => {
    const points = allocationHistory?.points;
    if (!Array.isArray(points)) return [];
    return points.map((pt) => {
      const ok = pt.status === 'ok';
      return {
        date: pt.date,
        status: pt.status,
        totalValue: ok ? pt.total_value ?? null : null,
        equity: ok ? pt.equity?.percentage ?? null : null,
        debt: ok ? pt.debt?.percentage ?? null : null,
        cash: ok ? pt.cash?.percentage ?? null : null,
        other: ok ? pt.other?.percentage ?? null : null,
        equityValue: ok ? pt.equity?.value ?? null : null,
        debtValue: ok ? pt.debt?.value ?? null : null,
        cashValue: ok ? pt.cash?.value ?? null : null,
        otherValue: ok ? pt.other?.value ?? null : null,
      };
    });
  }, [allocationHistory]);

  const hasOther = chartData.some((pt) => pt.other != null && Number(pt.other) > 0);
  const visibleSeries = SERIES.filter((s) => s.key !== 'other' || hasOther);
  const selectedPoint = chartData.find((pt) => pt.date === selectedDate) || chartData.filter((pt) => pt.status === 'ok').at(-1) || null;

  if (loading) {
    return <LoadingState message="Loading allocation history…" variant="skeleton" />;
  }

  if (!allocationHistory) {
    return <EmptyState title="Allocation history unavailable" message="No allocation history response for this scope." />;
  }

  if (!chartData.length) {
    return <ChartEmptyState title="No allocation history" message="No sampled observations in this range." />;
  }

  const okCount = chartData.filter((pt) => pt.status === 'ok').length;
  if (okCount === 0) {
    return (
      <div data-testid="allocation-history-all-gaps">
        <WarningBanner severity="warning" message="All observations in this range are unavailable data gaps." />
        <ChartEmptyState title="No complete observations" message="Missing valuations or FX leave this range empty." />
      </div>
    );
  }

  return (
    <div className="dashboard-allocation-history" data-testid="allocation-history-chart">
      <ResponsiveContainer width="100%" height={getChartHeight('compact')}>
        <AreaChart data={chartData} margin={{ top: 8, right: 24, left: 32, bottom: 8 }}>
          <CartesianGrid {...getChartGridProps()} vertical={false} />
          <XAxis
            dataKey="date"
            tickFormatter={formatAxisDate}
            stroke={getChartAxisStroke()}
            tick={getChartAxisTick()}
          />
          <YAxis
            domain={[0, 100]}
            tickFormatter={(v) => `${Number(v).toFixed(0)}%`}
            stroke={getChartAxisStroke()}
            tick={getChartAxisTick()}
          />
          <Tooltip content={<AllocationHistoryTooltip currency={currency} />} />
          <Legend
            payload={visibleSeries.map((series) => ({
              value: series.label,
              type: 'square',
              color: series.color,
              id: series.key,
            }))}
          />
          {visibleSeries.map((series) => (
            <Area
              key={series.key}
              type="monotone"
              dataKey={series.key}
              name={series.label}
              stackId="allocation"
              stroke={series.color}
              fill={series.color}
              connectNulls={false}
              isAnimationActive={false}
            />
          ))}
        </AreaChart>
      </ResponsiveContainer>

      <div className="dashboard-allocation-history__inspection" data-testid="allocation-history-inspection">
        <label htmlFor="allocation-history-date">Inspect observation</label>
        <select
          id="allocation-history-date"
          value={selectedPoint?.date || ''}
          onChange={(e) => setSelectedDate(e.target.value)}
        >
          {chartData.map((pt) => (
            <option key={pt.date} value={pt.date}>
              {pt.date}
              {pt.status !== 'ok' ? ' (gap)' : ''}
            </option>
          ))}
        </select>
        {selectedPoint ? (
          <table className="dashboard-allocation-history__table" aria-label="Allocation history observation details">
            <caption>
              {selectedPoint.date}
              {selectedPoint.status !== 'ok' ? ' — unavailable gap' : ''}
            </caption>
            <thead>
              <tr>
                <th scope="col">Bucket</th>
                <th scope="col">Percentage</th>
                <th scope="col">Amount ({currency})</th>
              </tr>
            </thead>
            <tbody>
              {visibleSeries.map((series) => (
                <tr key={series.key}>
                  <th scope="row">{series.label}</th>
                  <td>{selectedPoint.status === 'ok' ? formatPercent(selectedPoint[series.key]) : '—'}</td>
                  <td>
                    {selectedPoint.status === 'ok' && selectedPoint[`${series.key}Value`] != null
                      ? formatCurrency(selectedPoint[`${series.key}Value`], currency)
                      : '—'}
                  </td>
                </tr>
              ))}
              <tr>
                <th scope="row">Total</th>
                <td>{selectedPoint.status === 'ok' ? '100.00%' : '—'}</td>
                <td>
                  {selectedPoint.status === 'ok' && selectedPoint.totalValue != null
                    ? formatCurrency(selectedPoint.totalValue, currency)
                    : '—'}
                </td>
              </tr>
            </tbody>
          </table>
        ) : null}
      </div>
    </div>
  );
}
