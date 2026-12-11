import { useEffect, useState } from 'react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { formatCurrency } from '../../utils/formatters';
import { formatMetricPercentFraction, formatMetricRatio } from '../../utils/metricFormatters';
import {
  CHART_SERIES_ROLES,
  ChartEmptyState,
  getChartAxisStroke,
  getChartAxisTick,
  getChartGridProps,
  getChartTooltipStyle,
  getSeriesColorForRole,
} from '../charts';

const PANELS = [
  { key: 'cumulative_return', title: 'Cumulative return', role: CHART_SERIES_ROLES.portfolio },
  { key: 'drawdown', title: 'Drawdown', role: CHART_SERIES_ROLES.loss },
  { key: 'daily_return', title: 'Daily return', role: CHART_SERIES_ROLES.secondary },
];

export function performancePanelHeight(width = typeof window === 'undefined' ? 1280 : window.innerWidth) {
  return width < 720 ? 160 : 220;
}

function formatPercent(value) {
  return formatMetricPercentFraction(value, { showSign: true });
}

function pointQualifier(point) {
  if (!point) return null;
  if (typeof point.qualifier === 'string' && point.qualifier.trim()) return point.qualifier.trim();
  if (point.estimated === true) return 'Estimated';
  return null;
}

function PanelTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  const row = payload[0]?.payload;
  const panel = PANELS.find((item) => payload[0]?.dataKey === item.key);
  return (
    <div className="ui-chart-tooltip" style={getChartTooltipStyle()} data-testid={`performance-panel-tooltip-${panel?.key || 'value'}`}>
      <div className="ui-chart-tooltip__label">{label}</div>
      <div>
        {panel?.title || 'Value'}
        {': '}
        {row?.[panel?.key] == null ? 'Unavailable' : formatPercent(row[panel.key])}
      </div>
    </div>
  );
}

export default function DashboardPerformancePanels({
  panels,
  rangeCode = '',
  portfolioName = '',
  sharpeRatio = null,
}) {
  const points = Array.isArray(panels?.points) ? panels.points : [];
  const currency = panels?.currency || 'EUR';
  const [inspectedDate, setInspectedDate] = useState('');
  const [plotHeight, setPlotHeight] = useState(() => performancePanelHeight());

  useEffect(() => {
    const onResize = () => setPlotHeight(performancePanelHeight());
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  useEffect(() => {
    setInspectedDate('');
  }, [panels]);

  if (!points.length) {
    return <ChartEmptyState title="No performance panels" message="No aligned return observations in this range." />;
  }

  const inspected = points.find((point) => point.date === inspectedDate) || null;
  const moveInspection = (event) => {
    const index = points.findIndex((point) => point.date === inspectedDate);
    let next = index;
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = index < 0 ? 0 : Math.min(points.length - 1, index + 1);
    else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = index < 0 ? points.length - 1 : Math.max(0, index - 1);
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = points.length - 1;
    else return;
    event.preventDefault();
    setInspectedDate(points[next].date);
  };

  return (
    <section className="dashboard-performance-panels" aria-label="Performance panels" data-testid="performance-panels">
      <header className="dashboard-performance-panels__header">
        <p>
          {[portfolioName, rangeCode, currency].filter(Boolean).join(' · ')}
        </p>
        <p>
          Sharpe {sharpeRatio == null ? 'unavailable' : formatMetricRatio(sharpeRatio)}
        </p>
      </header>
      {PANELS.map((panel) => (
        <div key={panel.key} className="dashboard-performance-panels__panel" data-testid={`performance-panel-${panel.key}`}>
          <h3 className="dashboard-performance-panels__title">{panel.title}</h3>
          <div style={{ height: plotHeight }}>
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart
                data={points}
                syncId="dashboard-performance-panels"
                margin={{ top: 8, right: 16, left: 8, bottom: 8 }}
              >
                <CartesianGrid {...getChartGridProps()} vertical={false} />
                <XAxis
                  dataKey="date"
                  stroke={getChartAxisStroke()}
                  tick={getChartAxisTick()}
                />
                <YAxis
                  stroke={getChartAxisStroke()}
                  tick={getChartAxisTick()}
                  tickFormatter={(value) => formatPercent(value)}
                />
                <Tooltip content={<PanelTooltip />} />
                <Area
                  type="monotone"
                  dataKey={panel.key}
                  name={panel.title}
                  stroke={getSeriesColorForRole(panel.role)}
                  fill={getSeriesColorForRole(panel.role)}
                  fillOpacity={0.16}
                  connectNulls={false}
                  isAnimationActive={false}
                  dot={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>
      ))}
      <div
        className="dashboard-performance-panels__dates"
        role="toolbar"
        aria-label="Inspect performance date"
        onKeyDown={moveInspection}
      >
        {points.map((point) => {
          const missing = point.portfolio_value == null && point.cumulative_return == null && point.drawdown == null && point.daily_return == null;
          return (
            <button
              key={point.date}
              type="button"
              aria-pressed={inspectedDate === point.date}
              aria-label={missing ? `${point.date}, unavailable` : point.date}
              onMouseEnter={() => setInspectedDate(point.date)}
              onFocus={() => setInspectedDate(point.date)}
              onPointerUp={() => setInspectedDate(point.date)}
            >
              <time dateTime={point.date}>{point.date}</time>
            </button>
          );
        })}
      </div>
      <div data-testid="performance-panel-readout" aria-live="polite">
        {inspected ? (
          <>
            <p>
              <time dateTime={inspected.date}>{inspected.date}</time>
            </p>
            <p>Portfolio value {inspected.portfolio_value == null ? 'Unavailable' : formatCurrency(inspected.portfolio_value, currency)}</p>
            <p>Cumulative return {inspected.cumulative_return == null ? 'Unavailable' : formatPercent(inspected.cumulative_return)}</p>
            <p>Drawdown {inspected.drawdown == null ? 'Unavailable' : formatPercent(inspected.drawdown)}</p>
            <p>Daily return {inspected.daily_return == null ? 'Unavailable' : formatPercent(inspected.daily_return)}</p>
            {pointQualifier(inspected) ? <p>{pointQualifier(inspected)}</p> : null}
            {Object.prototype.hasOwnProperty.call(inspected, 'pending') ? (
              <p>Pending {typeof inspected.pending === 'string' ? inspected.pending : ''}</p>
            ) : null}
          </>
        ) : (
          <p>Hover, focus, or touch a date. Portfolio value stays in {currency}; returns stay percentages.</p>
        )}
      </div>
    </section>
  );
}
