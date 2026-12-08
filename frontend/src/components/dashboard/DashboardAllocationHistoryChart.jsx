import { useEffect, useMemo, useState } from 'react';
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
  getChartTooltipStyle,
} from '../charts';
import { EmptyState, LoadingState, WarningBanner } from '../ui';

const SERIES = [
  { key: 'equity', label: 'Equity', color: '#2563eb' },
  { key: 'debt', label: 'Debt', color: '#7c3aed' },
  { key: 'cash', label: 'Cash', color: '#16a34a' },
  { key: 'other', label: 'Other', color: '#f59e0b' },
  { key: 'pending', label: 'Pending', color: '#0f766e' },
];

const BASE_KEYS = ['equity', 'debt', 'cash', 'other'];

export function allocationHistoryChartHeight(width = typeof window === 'undefined' ? 1280 : window.innerWidth) {
  if (width < 720) return 240;
  if (width < 960) return 360;
  return 480;
}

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

function pointQualifier(point) {
  if (!point) return null;
  if (typeof point.qualifier === 'string' && point.qualifier.trim()) return point.qualifier.trim();
  if (point.estimated === true) return 'Estimated';
  return null;
}

function bucketQualifier(bucket) {
  if (!bucket || typeof bucket !== 'object') return null;
  if (typeof bucket.qualifier === 'string' && bucket.qualifier.trim()) return bucket.qualifier.trim();
  if (bucket.estimated === true) return 'Estimated';
  return null;
}

function currentObservation(allocationHistory) {
  const points = allocationHistory?.points;
  if (!Array.isArray(points) || points.length === 0) return null;
  if (allocationHistory.as_of) {
    return points.find((point) => point.date === allocationHistory.as_of) || {
      date: allocationHistory.as_of,
      status: 'unavailable',
      reason: 'missing_current',
      total_value: null,
      equity: null,
      debt: null,
      cash: null,
      other: null,
    };
  }
  return points[points.length - 1];
}

function rowKeys(point) {
  const keys = [...BASE_KEYS];
  if (point && Object.prototype.hasOwnProperty.call(point, 'pending')) keys.push('pending');
  return keys;
}

function seriesLabel(key) {
  return SERIES.find((series) => series.key === key)?.label || key;
}

function AllocationHistoryTooltip({ active, payload, label, currency }) {
  if (!active || !payload?.length) return null;
  const point = payload[0]?.payload;
  if (!point || point.status !== 'ok') {
    return (
      <div className="ui-chart-tooltip" style={getChartTooltipStyle()} data-testid="allocation-history-tooltip">
        <div className="ui-chart-tooltip__label">{axisDateFormatter(label)}</div>
        <div>Unavailable{point?.reason ? ` (${point.reason})` : ' observation (data gap)'}</div>
      </div>
    );
  }
  const keys = BASE_KEYS.filter((key) => point[key] != null || point[`${key}Value`] != null);
  if (point.pending != null || point.pendingValue != null) keys.push('pending');
  return (
    <div className="ui-chart-tooltip" style={getChartTooltipStyle()} data-testid="allocation-history-tooltip">
      <div className="ui-chart-tooltip__label">{axisDateFormatter(label)}</div>
      {point.qualifier ? <div>{point.qualifier}</div> : null}
      <ul className="ui-chart-tooltip__list">
        {keys.map((key) => (
          <li key={key}>
            <strong>{seriesLabel(key)}</strong>
            {': '}
            {formatPercent(point[key])}
            {' · '}
            {point[`${key}Value`] == null ? '—' : formatCurrency(point[`${key}Value`], currency)}
          </li>
        ))}
      </ul>
      <div>
        Total: {point.totalValue == null ? '—' : formatCurrency(point.totalValue, currency)}
      </div>
    </div>
  );
}

function BucketTable({ point, currency, caption, label }) {
  const available = point?.status === 'ok';
  return (
    <table className="dashboard-allocation-history__table" aria-label={label}>
      <caption>{caption}</caption>
      <thead>
        <tr>
          <th scope="col">Bucket</th>
          <th scope="col">Percentage</th>
          <th scope="col">Amount ({currency})</th>
        </tr>
      </thead>
      <tbody>
        {rowKeys(point).map((key) => {
          const bucket = point?.[key];
          const note = available ? bucketQualifier(bucket) : null;
          return (
            <tr key={key}>
              <th scope="row">{seriesLabel(key)}</th>
              <td>{available ? formatPercent(bucket?.percentage) : '—'}</td>
              <td>
                {available && bucket?.value != null ? formatCurrency(bucket.value, currency) : '—'}
                {note ? ` ${note}` : ''}
              </td>
            </tr>
          );
        })}
        <tr>
          <th scope="row">Total</th>
          <td>—</td>
          <td>{available && point.total_value != null ? formatCurrency(point.total_value, currency) : '—'}</td>
        </tr>
      </tbody>
    </table>
  );
}

export default function DashboardAllocationHistoryChart({
  allocationHistory,
  loading = false,
  axisDateFormatter: formatAxisDate = axisDateFormatter,
}) {
  const [inspectedDate, setInspectedDate] = useState('');
  const [plotHeight, setPlotHeight] = useState(() => allocationHistoryChartHeight());
  const currency = allocationHistory?.currency || 'EUR';

  useEffect(() => {
    const onResize = () => setPlotHeight(allocationHistoryChartHeight());
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  useEffect(() => {
    setInspectedDate('');
  }, [allocationHistory]);

  const chartData = useMemo(() => {
    const points = allocationHistory?.points;
    if (!Array.isArray(points)) return [];
    return points.map((point) => {
      const ok = point.status === 'ok';
      return {
        date: point.date,
        status: point.status,
        reason: point.reason || null,
        qualifier: pointQualifier(point),
        totalValue: ok ? point.total_value ?? null : null,
        equity: ok ? point.equity?.percentage ?? null : null,
        debt: ok ? point.debt?.percentage ?? null : null,
        cash: ok ? point.cash?.percentage ?? null : null,
        other: ok ? point.other?.percentage ?? null : null,
        pending: ok && point.pending ? point.pending.percentage ?? null : null,
        equityValue: ok ? point.equity?.value ?? null : null,
        debtValue: ok ? point.debt?.value ?? null : null,
        cashValue: ok ? point.cash?.value ?? null : null,
        otherValue: ok ? point.other?.value ?? null : null,
        pendingValue: ok && point.pending ? point.pending.value ?? null : null,
      };
    });
  }, [allocationHistory]);

  const current = currentObservation(allocationHistory);
  const inspected = (allocationHistory?.points || []).find((point) => point.date === inspectedDate) || null;
  const hasOther = chartData.some((point) => point.other != null && Number(point.other) > 0);
  const hasPending = (allocationHistory?.points || []).some((point) => Object.prototype.hasOwnProperty.call(point, 'pending'));
  const visibleSeries = SERIES.filter((series) => {
    if (series.key === 'other') return hasOther;
    if (series.key === 'pending') return hasPending;
    return true;
  });

  const moveInspection = (event) => {
    if (!chartData.length) return;
    const index = chartData.findIndex((point) => point.date === inspectedDate);
    let next = index;
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = index < 0 ? 0 : Math.min(chartData.length - 1, index + 1);
    else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = index < 0 ? chartData.length - 1 : Math.max(0, index - 1);
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = chartData.length - 1;
    else return;
    event.preventDefault();
    setInspectedDate(chartData[next].date);
  };

  if (loading) {
    return <LoadingState message="Loading allocation history…" variant="skeleton" />;
  }

  if (!allocationHistory) {
    return <EmptyState title="Allocation history unavailable" message="No allocation history response for this scope." />;
  }

  if (!chartData.length) {
    return <ChartEmptyState title="No allocation history" message="No sampled observations in this range." />;
  }

  const okCount = chartData.filter((point) => point.status === 'ok').length;
  const currentCaption = (
    <>
      Current allocation as of <time dateTime={current?.date}>{current ? formatAxisDate(current.date) : '—'}</time>
      {current?.status !== 'ok' ? ' — unavailable' : ''}
      {current?.status !== 'ok' && current?.reason ? ` (${current.reason})` : ''}
      {pointQualifier(current) ? ` — ${pointQualifier(current)}` : ''}
    </>
  );

  return (
    <div className="dashboard-allocation-history" data-testid="allocation-history-chart">
      {okCount === 0 ? (
        <WarningBanner severity="warning" message="All observations in this range are unavailable data gaps." />
      ) : null}
      <div
        className="dashboard-allocation-history__plot"
        data-testid="allocation-history-plot"
        style={{ height: plotHeight }}
        aria-hidden="true"
      >
        <ResponsiveContainer width="100%" height="100%">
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
              tickFormatter={(value) => `${Number(value).toFixed(0)}%`}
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
      </div>

      <div
        className="dashboard-allocation-history__dates"
        role="toolbar"
        aria-label="Inspect historical allocation"
        onKeyDown={moveInspection}
      >
        {chartData.map((point) => (
          <button
            key={point.date}
            type="button"
            aria-pressed={inspectedDate === point.date}
            aria-label={point.status === 'ok' ? point.date : `${point.date}, unavailable`}
            onMouseEnter={() => setInspectedDate(point.date)}
            onFocus={() => setInspectedDate(point.date)}
            onPointerUp={() => setInspectedDate(point.date)}
          >
            <time dateTime={point.date}>{formatAxisDate(point.date)}</time>
          </button>
        ))}
      </div>

      <div data-testid="allocation-history-readout" aria-live="polite">
        {inspected ? (
          <BucketTable
            point={inspected}
            currency={currency}
            label={`Historical allocation on ${inspected.date}`}
            caption={(
              <>
                Historical allocation on <time dateTime={inspected.date}>{formatAxisDate(inspected.date)}</time>
                {inspected.status !== 'ok' ? ' — unavailable' : ''}
                {inspected.status !== 'ok' && inspected.reason ? ` (${inspected.reason})` : ''}
                {pointQualifier(inspected) ? ` — ${pointQualifier(inspected)}` : ''}
              </>
            )}
          />
        ) : (
          <p>Hover, focus, or touch a historical date. The current table stays on the latest as-of date.</p>
        )}
      </div>

      {current ? (
        <BucketTable
          point={current}
          currency={currency}
          label="Current allocation"
          caption={currentCaption}
        />
      ) : null}
    </div>
  );
}
