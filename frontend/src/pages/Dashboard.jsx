import PendingValuationNotice from '../components/dashboard/PendingValuationNotice';
import { createPortal } from 'react-dom';
import { useEffect, useLayoutEffect, useState, useMemo, useRef, useId } from 'react';
import { Link } from 'react-router-dom';
import {
  fetchDashboardSummary,
  fetchPortfolioPerformance,
  fetchAllocationHistory,
  fetchNetContributions,
  fetchReconciliationReport,
  fetchTransactionReview,
  fetchBenchmarkIndices,
  getPortfolioMetricSheet,
} from '../api';
import { CONTRIBUTION_COVERAGE_REVIEW_PATH } from '../components/dashboard/ContributionCoverageReviewSection';
import { formatCurrency } from '../utils/formatters';
import { usePortfolio } from '../portfolioContext';
import {
  PageHeader,
  KpiCard,
  CurrencyValue,
  PercentValue,
  LoadingState,
  ErrorState,
  WarningBanner,
  SegmentedControl,
  EmptyState,
  SectionHeader,
} from '../components/ui';
import {
  MetricSheetSection,
  MetricSheetSummaryCards,
  MetricSheetRiskReturnTable,
  MetricSheetBenchmarkTable,
  MetricSheetWarnings,
  MetricSheetPeriodicReturnsTable,
  MetricSheetDrawdownPeriodsTable,
} from '../components/metricSheet';
import DashboardAllocationPreview from '../components/dashboard/DashboardAllocationPreview';
import DashboardPerformancePanels from '../components/dashboard/DashboardPerformancePanels';
import DashboardAllocationHistoryChart from '../components/dashboard/DashboardAllocationHistoryChart';
import DashboardPortfolioHealth, {
  buildPortfolioHealthItems,
} from '../components/dashboard/DashboardPortfolioHealth';
import PortfolioCashAccounts from '../components/PortfolioCashAccounts';
import {
  LineChart,
  Line,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  BarChart,
  Bar,
  Legend,
} from 'recharts';
import {
  ChartFrame,
  ChartControls,
  ChartLegend,
  ChartEmptyState,
  getSeriesColorForRole,
  getSeriesStrokeProps,
  buildLegendItems,
  CHART_SERIES_ROLES,
  getComparisonBarFill,
  getChartGridProps,
  getChartAxisStroke,
  getChartAxisTick,
  getChartTooltipStyle,
  getChartLegendStyle,
  getChartBarInvestedColor,
  ChartRechartsTooltip,
  getChartMargin,
  getChartCrosshairCursorProps,
  getChartActiveDotProps,
  getChartMinTickGap,
  getChartHeight,
  getChartAnimationProps,
} from '../components/charts';
import {
  buildDashboardPerformanceChartConfig,
  findLatestValidChartReading,
} from '../components/dashboard/dashboardPerformanceChart';
import './Dashboard.css';

const DASHBOARD_SECTION_NAV = [
  { href: '#dashboard-overview', label: 'Overview' },
  { href: '#dashboard-performance', label: 'Performance' },
  { href: '#dashboard-allocation', label: 'Allocation' },
  { href: '#dashboard-health', label: 'Health' },
  { href: '#dashboard-metric-sheet', label: 'Metric Sheet' },
];

const METRIC_OPTIONS = [
  { value: 'value', label: 'Value' },
  { value: 'cumulative_return', label: 'Cumulative Return' },
  { value: 'twror', label: 'TWROR' },
];

const RANGE_OPTIONS = ['7D', '30D', 'YTD', '1Y', '3Y', '5Y', 'ALL'];

function plTone(val) {
  if (val == null || Number.isNaN(Number(val))) return 'neutral';
  const n = Number(val);
  if (n > 0) return 'positive';
  if (n < 0) return 'negative';
  return 'neutral';
}

function kpiVariantFromTone(tone) {
  if (tone === 'positive') return 'gain';
  if (tone === 'negative') return 'loss';
  return 'neutral';
}

const METRIC_DEFINITIONS = {
  'Current Value': 'Holdings at latest cached prices and NAVs, plus included cash and fixed deposits.',
  'Total Invested': 'Remaining FIFO purchase cost of stocks and mutual funds, excluding fees and sold lots, plus included fixed-deposit principal. Broker cash and bank cash are excluded.',
  'Total P/L': 'Realized P/L plus Unrealized P/L. Cash principal is excluded.',
  'Unrealized P/L': 'Current value of remaining investments minus their remaining cost. Broker and bank cash do not create profit or loss.',
  'Realized P/L': 'Gross sale gains plus net credited dividends, bond coupons, broker cash interest, savings cash interest, and recognized fixed-deposit income, minus recorded trading costs, sale withholding, and other taxes, plus proven refunds. Cash principal and redemption principal are excluded.',
  'XIRR': 'Annualized money-weighted return reflecting the timing of cash flows. Cash-aware portfolios include cash.',
  'Net Contributions': 'Known external deposits minus withdrawals since inception in display currency. Partial history is labeled and never presented as lifetime truth.',
};

const METRIC_OPEN_EVENT = 'dashboard-metric-open';

function RealizedBreakdown({ breakdown, currency }) {
  if (!breakdown?.lines?.length) return null;
  const moneyCurrency = breakdown.currency || currency;
  return (
    <section
      className="realized-breakdown"
      aria-label="Realized P/L breakdown"
      data-testid="realized-breakdown"
    >
      <h2>Realized P/L breakdown</h2>
      <dl>
        {breakdown.lines.map((line) => (
          <div key={line.key} data-testid={`realized-line-${line.key}`}>
            <dt>{line.label}</dt>
            <dd>
              {line.net == null ? (
                'Unavailable'
              ) : (
                <CurrencyValue
                  value={line.net}
                  currency={moneyCurrency}
                  tone={plTone(line.net)}
                  showSign
                />
              )}
            </dd>
            {line.gross != null ? (
              <p>
                Gross{' '}
                <CurrencyValue value={line.gross} currency={moneyCurrency} />
              </p>
            ) : null}
            {line.withholding != null ? (
              <p>
                Withholding{' '}
                <CurrencyValue value={line.withholding} currency={moneyCurrency} showSign />
              </p>
            ) : null}
            {line.detail_status === 'net_only' ? <p>Tax detail unavailable</p> : null}
            {line.detail_status === 'withholding_unavailable' ? <p>Withholding not disclosed</p> : null}
            {line.detail_status === 'fx_unavailable' ? <p>FX unavailable</p> : null}
            {line.detail_status === 'fx_partial' ? <p>Only converted amounts are included</p> : null}
          </div>
        ))}
      </dl>
      {(breakdown.warnings || []).map((warning) => (
        <p key={warning}>{warning}</p>
      ))}
    </section>
  );
}

function MetricLabel({ name }) {
  const tooltipId = useId();
  const buttonRef = useRef(null);
  const tipRef = useRef(null);
  const [open, setOpen] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [position, setPosition] = useState(null);
  const definition = METRIC_DEFINITIONS[name];
  const reveal = () => {
    window.dispatchEvent(new CustomEvent(METRIC_OPEN_EVENT, { detail: tooltipId }));
    setOpen(true);
  };
  useEffect(() => {
    const onOther = (event) => {
      if (event.detail === tooltipId) return;
      setOpen(false);
      setPinned(false);
    };
    window.addEventListener(METRIC_OPEN_EVENT, onOther);
    return () => window.removeEventListener(METRIC_OPEN_EVENT, onOther);
  }, [tooltipId]);
  useLayoutEffect(() => {
    if (!open) return undefined;
    const button = buttonRef.current;
    const tip = tipRef.current;
    if (!button || !tip) return undefined;
    const rect = button.getBoundingClientRect();
    const margin = 12;
    const width = Math.min(280, Math.max(160, window.innerWidth - margin * 2));
    let left = rect.left;
    if (left + width > window.innerWidth - margin) left = window.innerWidth - margin - width;
    if (left < margin) left = margin;
    const height = tip.offsetHeight || tip.scrollHeight || 0;
    const belowTop = rect.bottom + 8;
    const aboveTop = rect.top - height - 8;
    let top = belowTop;
    if (height > 0 && belowTop + height > window.innerHeight - margin && aboveTop >= margin) {
      top = aboveTop;
    }
    if (top < margin) top = margin;
    const maxHeight = Math.max(96, window.innerHeight - top - margin);
    setPosition({ left, top, width, maxHeight });
    return undefined;
  }, [open]);
  useEffect(() => {
    if (!open) return undefined;
    const close = (event) => {
      if (event.type === 'keydown' && event.key !== 'Escape') return;
      if (event.type === 'pointerdown' && buttonRef.current?.contains(event.target)) return;
      if (event.type === 'keydown' && event.key === 'Escape') buttonRef.current?.focus();
      setOpen(false);
      setPinned(false);
    };
    document.addEventListener('pointerdown', close);
    document.addEventListener('keydown', close);
    window.addEventListener('resize', close);
    window.addEventListener('scroll', close, true);
    return () => {
      document.removeEventListener('pointerdown', close);
      document.removeEventListener('keydown', close);
      window.removeEventListener('resize', close);
      window.removeEventListener('scroll', close, true);
    };
  }, [open]);
  return (
    <span className="dashboard-metric-label">
      {name}
      <button
        ref={buttonRef}
        type="button"
        className="dashboard-metric-info"
        aria-label={`About ${name}`}
        aria-expanded={open}
        aria-describedby={open ? tooltipId : undefined}
        onMouseEnter={reveal}
        onMouseLeave={() => {
          if (!pinned && document.activeElement !== buttonRef.current) setOpen(false);
        }}
        onFocus={reveal}
        onBlur={() => { if (!pinned) setOpen(false); }}
        onKeyDown={(event) => {
          if (event.key !== 'Escape' || !open) return;
          event.stopPropagation();
          setOpen(false);
          setPinned(false);
        }}
        onClick={() => {
          if (pinned) {
            setPinned(false);
            setOpen(false);
          } else {
            setPinned(true);
            reveal();
          }
        }}
      >
        <span aria-hidden="true">ⓘ</span>
      </button>
      {open && definition ? createPortal(
        <span
          ref={tipRef}
          id={tooltipId}
          role="tooltip"
          className={pinned ? 'dashboard-metric-definition dashboard-metric-definition--pinned' : 'dashboard-metric-definition'}
          style={position
            ? { left: position.left, top: position.top, width: position.width, maxHeight: position.maxHeight }
            : { left: 12, top: 12, width: Math.min(280, window.innerWidth - 24), visibility: 'hidden' }}
        >
          {definition}
        </span>,
        document.body,
      ) : null}
    </span>
  );
}

export default function Dashboard() {
  const { apiQuery, selectedPortfolioName, settingsLoaded } = usePortfolio();
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [metric, setMetric] = useState('value');
  const [timeRange, setTimeRange] = useState('1Y');
  const [allocationHistoryRange, setAllocationHistoryRange] = useState('ALL');
  const [performanceData, setPerformanceData] = useState(null);
  const [seriesLoading, setSeriesLoading] = useState(true);
  const [benchmarkOptions, setBenchmarkOptions] = useState([]);
  const [selectedBenchmark, setSelectedBenchmark] = useState('');
  const [metricSheetData, setMetricSheetData] = useState(null);
  const [metricSheetLoading, setMetricSheetLoading] = useState(true);
  const [metricSheetError, setMetricSheetError] = useState('');
  const [allocationHistory, setAllocationHistory] = useState(null);
  const [allocationHistoryLoading, setAllocationHistoryLoading] = useState(true);
  const [netContributions, setNetContributions] = useState(undefined);
  const [reconciliationReport, setReconciliationReport] = useState(null);
  const [transactionReview, setTransactionReview] = useState(null);
  const summaryRequestIdRef = useRef(0);
  const performanceRequestIdRef = useRef(0);
  const metricSheetRequestIdRef = useRef(0);
  const allocationHistoryRequestIdRef = useRef(0);
  const netContributionsRequestIdRef = useRef(0);
  const reconciliationRequestIdRef = useRef(0);
  const transactionReviewRequestIdRef = useRef(0);

  const showBenchmarkPicker =
    metric === 'cumulative_return' || metric === 'twror';

  const shortChartRange = timeRange === '7D' || timeRange === '30D';

  useEffect(() => {
    if (!settingsLoaded || !apiQuery) return;

    const requestId = ++summaryRequestIdRef.current;
    setLoading(true);
    setError('');
    fetchDashboardSummary(apiQuery, { includeTimeseries: false })
      .then((data) => {
        if (requestId !== summaryRequestIdRef.current) return;
        setSummary(data);
        setLoading(false);
      })
      .catch((err) => {
        if (requestId !== summaryRequestIdRef.current) return;
        setError(err.message);
        setLoading(false);
      });
  }, [settingsLoaded, apiQuery]);

  useEffect(() => {
    if (!settingsLoaded || !apiQuery) return;
    const requestId = ++reconciliationRequestIdRef.current;
    fetchReconciliationReport(apiQuery)
      .then((data) => {
        if (requestId !== reconciliationRequestIdRef.current) return;
        setReconciliationReport(data);
      })
      .catch(() => {
        if (requestId !== reconciliationRequestIdRef.current) return;
        setReconciliationReport(null);
      });
  }, [settingsLoaded, apiQuery]);

  useEffect(() => {
    if (!settingsLoaded || !apiQuery) return undefined;
    const requestId = ++transactionReviewRequestIdRef.current;
    const requestScopeKey = JSON.stringify(apiQuery);
    const query = apiQuery;
    setTransactionReview(null);
    fetchTransactionReview(query)
      .then((data) => {
        if (requestId !== transactionReviewRequestIdRef.current) return;
        const matches = query.portfolio_id != null
          ? data?.portfolio_scope === 'single' && data.portfolio_id === query.portfolio_id
          : data?.portfolio_scope === 'all' && data?.portfolio_id == null;
        if (!matches) return;
        setTransactionReview({
          scopeKey: requestScopeKey,
          status: 'ready',
          count: data.count,
        });
      })
      .catch(() => {
        if (requestId !== transactionReviewRequestIdRef.current) return;
        setTransactionReview({ scopeKey: requestScopeKey, status: 'error', count: null });
      });
    return undefined;
  }, [settingsLoaded, apiQuery]);

  useEffect(() => {
    let cancelled = false;
    fetchBenchmarkIndices()
      .then((rows) => {
        if (cancelled) return;
        setBenchmarkOptions(Array.isArray(rows) ? rows : []);
      })
      .catch(() => {
        if (!cancelled) setBenchmarkOptions([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!settingsLoaded || !apiQuery) return;

    const requestId = ++performanceRequestIdRef.current;
    setSeriesLoading(true);
    const benchParam =
      showBenchmarkPicker && selectedBenchmark ? selectedBenchmark : null;
    fetchPortfolioPerformance(metric, benchParam, timeRange, apiQuery)
      .then((d) => {
        if (requestId !== performanceRequestIdRef.current) return;
        setPerformanceData(d);
        setSeriesLoading(false);
      })
      .catch((e) => {
        if (requestId !== performanceRequestIdRef.current) return;
        setError(e.message);
        setSeriesLoading(false);
      });
  }, [metric, selectedBenchmark, showBenchmarkPicker, timeRange, settingsLoaded, apiQuery]);

  useEffect(() => {
    if (!settingsLoaded || !apiQuery) return;

    const requestId = ++metricSheetRequestIdRef.current;
    setMetricSheetLoading(true);
    setMetricSheetError('');

    const params = {
      ...apiQuery,
      range: timeRange,
    };
    if (selectedBenchmark) {
      params.benchmark = selectedBenchmark;
    }

    getPortfolioMetricSheet(params)
      .then((data) => {
        if (requestId !== metricSheetRequestIdRef.current) return;
        setMetricSheetData(data);
        setMetricSheetLoading(false);
      })
      .catch((err) => {
        if (requestId !== metricSheetRequestIdRef.current) return;
        setMetricSheetError(err.message || 'Failed to load Metric Sheet');
        setMetricSheetData(null);
        setMetricSheetLoading(false);
      });
  }, [settingsLoaded, apiQuery, timeRange, selectedBenchmark]);

  useEffect(() => {
    if (!settingsLoaded || !apiQuery) return;
    const requestId = ++allocationHistoryRequestIdRef.current;
    setAllocationHistoryLoading(true);
    fetchAllocationHistory(allocationHistoryRange, apiQuery)
      .then((data) => {
        if (requestId !== allocationHistoryRequestIdRef.current) return;
        setAllocationHistory(data);
        setAllocationHistoryLoading(false);
      })
      .catch(() => {
        if (requestId !== allocationHistoryRequestIdRef.current) return;
        setAllocationHistory(null);
        setAllocationHistoryLoading(false);
      });
  }, [settingsLoaded, apiQuery, allocationHistoryRange]);

  useEffect(() => {
    if (!settingsLoaded || !apiQuery) return;
    const requestId = ++netContributionsRequestIdRef.current;
    setNetContributions(undefined);
    fetchNetContributions(apiQuery)
      .then((data) => {
        if (requestId !== netContributionsRequestIdRef.current) return;
        setNetContributions(data);
      })
      .catch(() => {
        if (requestId !== netContributionsRequestIdRef.current) return;
        setNetContributions(null);
      });
  }, [settingsLoaded, apiQuery]);

  const chartMetricLabel =
    metric === 'value'
      ? 'Value History'
      : metric === 'cumulative_return'
        ? 'Cumulative Return %'
        : 'TWROR %';
  const isPercentMetric = metric !== 'value';
  const displayCurrency = summary?.display_currency || summary?.base_currency || 'EUR';

  const chartConfig = useMemo(
    () =>
      buildDashboardPerformanceChartConfig(performanceData, {
        metric,
        chartMetricLabel,
        displayCurrency,
      }),
    [performanceData, metric, chartMetricLabel, displayCurrency]
  );

  const { chartData, lines, comparisonWarnings } = chartConfig;

  const portfolioTotalsBarData = useMemo(() => {
    if (!summary) return [];
    return [
      {
        label: 'Portfolio',
        invested: Number(summary.total_invested) || 0,
        current: Number(summary.current_value) || 0,
      },
    ];
  }, [summary]);

  const allocationChartData = useMemo(() => {
    const buckets = summary?.allocation_buckets?.buckets;
    if (!Array.isArray(buckets)) return [];
    return buckets.filter((b) => b.value == null || Number(b.value) > 0);
  }, [summary]);

  const allocationTotal = useMemo(
    () => allocationChartData.reduce((sum, b) => sum + (Number(b.value) || 0), 0),
    [allocationChartData]
  );

  const currentBarFill = summary
    ? getComparisonBarFill(summary.unrealized_pl ?? 0, 0)
    : getComparisonBarFill(0, 0);

  const portfolioHealthItems = useMemo(
    () =>
      buildPortfolioHealthItems({
        summary,
        comparisonWarnings,
        metricSheetWarnings: metricSheetData?.warnings || [],
        reconciliationStatus: reconciliationReport?.status,
        transactionReview:
          transactionReview?.scopeKey === JSON.stringify(apiQuery) ? transactionReview : null,
      }),
    [summary, comparisonWarnings, metricSheetData, reconciliationReport, transactionReview, apiQuery]
  );

  if (!settingsLoaded || loading) {
    return (
      <LoadingState
        message={
          !settingsLoaded ? 'Loading display settings…' : 'Loading portfolio overview…'
        }
      />
    );
  }
  if (error) return <ErrorState title="Error loading dashboard" message={error} />;
  if (!summary) return null;

  const formatChartValue = (val) => {
    const n = Number(val);
    if (!Number.isFinite(n)) return '';
    const abs = Math.abs(n);
    if (abs >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
    if (abs >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
    return n.toFixed(2);
  };

  const formatAxisMonthYear = (d) => {
    try {
      const dt = new Date(`${d}T00:00:00Z`);
      const mon = new Intl.DateTimeFormat('en-US', { month: 'short' }).format(dt);
      const yy = String(dt.getUTCFullYear() % 100).padStart(2, '0');
      return `${mon}-${yy}`;
    } catch {
      return d;
    }
  };

  const formatAxisDayMonth = (d) => {
    try {
      const dt = new Date(`${d}T00:00:00Z`);
      return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' }).format(dt);
    } catch {
      return d;
    }
  };

  const axisDateFormatter = shortChartRange ? formatAxisDayMonth : formatAxisMonthYear;

  const unrealizedAmount = Number(summary.unrealized_pl);
  const unrealizedSign =
    summary.unrealized_pl == null ? '' : unrealizedAmount < 0 ? '−' : unrealizedAmount > 0 ? '+' : '';
  const investedCurrentLabel =
    summary.unrealized_pl == null
      ? 'Unrealized P/L —'
      : `Unrealized P/L ${unrealizedSign}${formatCurrency(Math.abs(unrealizedAmount), displayCurrency)}`;

  const headerSubtitle = [
    selectedPortfolioName || 'All Portfolios',
    displayCurrency,
    'Cached prices, NAVs, benchmarks, and FX',
  ].join(' · ');

  const rangeOptions = RANGE_OPTIONS.map((r) => ({ value: r, label: r }));

  const metricSheetSubtitle = metricSheetData?.range
    ? `Quantitative Statistics · ${metricSheetData.range.code} (${metricSheetData.range.start} – ${metricSheetData.range.end})`
    : `Quantitative Statistics · ${timeRange}`;

  const chartFooter = (
    <>
      {seriesLoading ? (
        <WarningBanner severity="info" message="Loading chart…" />
      ) : null}
      {comparisonWarnings.map((w) => (
        <WarningBanner key={w} severity="warning" message={w} />
      ))}
    </>
  );

  const performanceControls = (
    <ChartControls>
      <SegmentedControl
        ariaLabel="performance-metric"
        options={METRIC_OPTIONS}
        value={metric}
        onChange={setMetric}
      />
      <SegmentedControl
        ariaLabel="performance-time-range"
        options={rangeOptions}
        value={timeRange}
        onChange={setTimeRange}
      />
    </ChartControls>
  );

  const chartLegendItems =
    lines.length > 1 ? buildLegendItems(lines) : [];

  const portfolioLine =
    lines.find((ln) => ln.role === CHART_SERIES_ROLES.portfolio) ?? lines[0];
  const benchmarkDataKeys = lines
    .filter((ln) => ln.role === CHART_SERIES_ROLES.benchmark)
    .map((ln) => ln.dataKey);
  const latestChartReading =
    portfolioLine && chartData.length
      ? findLatestValidChartReading(chartData, portfolioLine.dataKey)
      : null;
  const latestChartValue = latestChartReading?.value ?? null;
  const latestChartDate = latestChartReading?.date ?? null;

  const chartAnimate =
    !seriesLoading && chartData.length > 0 && !error;
  const chartAnimationProps = getChartAnimationProps({ active: chartAnimate });

  const formatChartReadoutValue = (val) => {
    if (val == null || !Number.isFinite(Number(val))) return '—';
    if (isPercentMetric) return `${Number(val).toFixed(2)}%`;
    return formatCurrency(val, displayCurrency);
  };

  return (
    <div className="dashboard">
      <header className="dashboard-hero" id="dashboard-overview">
        <PageHeader
          eyebrow="Whole wealth overview"
          title="Portfolio Overview"
          subtitle={headerSubtitle}
        />
        <div className="dashboard-hero__value" aria-label="Current portfolio value">
          <span className="dashboard-hero__value-label">
            <MetricLabel name="Current Value" />
          </span>
          <div className="dashboard-hero__value-amount">
            <CurrencyValue value={summary.current_value} currency={displayCurrency} />
          </div>
          <p className="dashboard-hero__value-note">
              {summary.market_data_last_sync_at
                ? `Market data refreshed on ${new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }).format(new Date(summary.market_data_last_sync_at))}`
                : 'Market data refresh time unavailable'}
          </p>
        </div>
      </header>

      <PendingValuationNotice report={summary.pending_valuation} currency={displayCurrency} />

      <nav className="dashboard-section-nav" aria-label="Dashboard section navigation">
        {DASHBOARD_SECTION_NAV.map((item) => (
          <a key={item.href} className="dashboard-section-nav__link" href={item.href}>
            {item.label}
          </a>
        ))}
      </nav>

      <div className="dashboard-kpi-strip" data-testid="dashboard-kpi-strip">
        <KpiCard
          label={<MetricLabel name="Net Contributions" />}
          variant={netContributions?.net_contributions != null && netContributions.net_contributions < 0 ? 'warning' : 'neutral'}
          helperText={
            netContributions?.coverage_status === 'partial_known'
              ? 'Since inception (partial)'
              : netContributions
                ? 'Since inception'
                : undefined
          }
          value={
            netContributions === undefined ? '—' : (
              <span className="dashboard-net-contributions-value">
                {!netContributions || netContributions.net_contributions == null
                  ? 'Unavailable'
                  : (
                    <CurrencyValue
                      value={netContributions.net_contributions}
                      currency={netContributions.currency || displayCurrency}
                      tone={plTone(netContributions.net_contributions)}
                      showSign
                    />
                  )}
                {netContributions?.net_contributions != null && netContributions.net_contributions < 0 ? (
                  <span className="dashboard-review-warning" role="img" aria-label="Withdrawals exceed recorded contributions">
                    {' '}⚠ Review
                  </span>
                ) : null}
              </span>
            )
          }
        />
        <KpiCard
          label={<MetricLabel name="Total P/L" />}
          variant={kpiVariantFromTone(plTone(summary.total_pl))}
          value={
            <CurrencyValue
              value={summary.total_pl}
              currency={displayCurrency}
              tone={plTone(summary.total_pl)}
              showSign
            />
          }
        />
        <KpiCard
          label={<MetricLabel name="Realized P/L" />}
          variant={kpiVariantFromTone(plTone(summary.realized_pl))}
          value={
            <CurrencyValue
              value={summary.realized_pl}
              currency={displayCurrency}
              tone={plTone(summary.realized_pl)}
              showSign
            />
          }
        />
        <KpiCard
          label={<MetricLabel name="Unrealized P/L" />}
          variant={kpiVariantFromTone(plTone(summary.unrealized_pl))}
          value={
            <CurrencyValue
              value={summary.unrealized_pl}
              currency={displayCurrency}
              tone={plTone(summary.unrealized_pl)}
              showSign
            />
          }
        />
        <KpiCard
          label={<MetricLabel name="XIRR" />}
          variant={kpiVariantFromTone(plTone(summary.xirr))}
          value={<PercentValue value={summary.xirr} tone={plTone(summary.xirr)} showSign />}
        />
      </div>

      <RealizedBreakdown breakdown={summary.realized_breakdown} currency={displayCurrency} />

      {summary.fx_status === 'fx_unavailable' ? (
        <WarningBanner
          severity="warning"
          message="FX unavailable for one or more dates."
          className="dashboard-banner"
        />
      ) : null}

      {summary.nav_provisional ? (
        <WarningBanner
          severity="warning"
          message="Current value uses unverified provisional mutual fund NAVs until cached provider NAVs are available."
          className="dashboard-banner"
        />
      ) : null}

      {netContributions?.net_contributions != null && netContributions.net_contributions < 0 ? (
        <WarningBanner
          severity="error"
          message="Withdrawals exceed recorded contributions; this may reflect profit withdrawals or incomplete funding history. Open contribution coverage review."
          className="dashboard-banner"
          action={
            <Link to={CONTRIBUTION_COVERAGE_REVIEW_PATH}>Review funding diagnostics</Link>
          }
        />
      ) : null}

      <section
        className="dashboard-portfolio-details"
        aria-label="Portfolio details"
        data-testid="dashboard-portfolio-details"
      >
        <KpiCard
          label={<MetricLabel name="Total Invested" />}
          size="compact"
          value={<CurrencyValue value={summary.total_invested} currency={displayCurrency} />}
        />
        <PortfolioCashAccounts accounts={summary.cash_accounts} />
      </section>

      <div className="dashboard-top-fold">
        <div className="dashboard-performance-column" id="dashboard-performance">
          <ChartFrame
            title="Performance Center"
            subtitle={chartMetricLabel}
            density="dashboard"
            footer={chartFooter}
            className="dashboard-performance-center"
            toolbar={performanceControls}
            legend={chartLegendItems.length ? <ChartLegend items={chartLegendItems} /> : null}
            panelClassName="dashboard-chart-panel"
          >
            {metric === 'value' && summary.has_fixed_deposits ? (
              <WarningBanner
                severity="info"
                message="Value chart and return metrics include Fixed Deposits and included Bank Cash where applicable."
                className="dashboard-banner dashboard-banner--inline"
              />
            ) : null}
            {latestChartValue != null ? (
              <div className="dashboard-chart-readout" aria-label="Chart latest value">
                <span className="dashboard-chart-readout__label">{chartMetricLabel}</span>
                <strong className="dashboard-chart-readout__value">
                  {formatChartReadoutValue(latestChartValue)}
                </strong>
                {latestChartDate ? (
                  <span className="dashboard-chart-readout__date">
                    {axisDateFormatter(latestChartDate)} · {timeRange}
                  </span>
                ) : null}
              </div>
            ) : null}
            <ResponsiveContainer width="100%" height={getChartHeight('dashboard')}>
              <LineChart data={chartData} margin={getChartMargin('dashboard')}>
                <CartesianGrid
                  {...getChartGridProps()}
                  vertical={false}
                  strokeOpacity={0.32}
                />
                <XAxis
                  dataKey="date"
                  axisLine={false}
                  tickLine={false}
                  stroke={getChartAxisStroke()}
                  tick={{ ...getChartAxisTick(), fontSize: 11 }}
                  tickFormatter={axisDateFormatter}
                  interval="preserveStartEnd"
                  minTickGap={getChartMinTickGap('dashboard', shortChartRange)}
                  dy={6}
                />
                <YAxis
                  axisLine={false}
                  tickLine={false}
                  width={52}
                  stroke={getChartAxisStroke()}
                  tick={{ ...getChartAxisTick(), fontSize: 11 }}
                  tickFormatter={(v) =>
                    isPercentMetric ? `${Number(v).toFixed(1)}%` : formatChartValue(v)
                  }
                />
                <Tooltip
                  content={
                    <ChartRechartsTooltip
                      labelFormatter={axisDateFormatter}
                      valueKind={isPercentMetric ? 'percent' : 'currency'}
                      currency={displayCurrency}
                      benchmarkKeys={benchmarkDataKeys}
                    />
                  }
                  cursor={getChartCrosshairCursorProps('dashboard')}
                />
                {portfolioLine ? (
                  <Area
                    type="monotone"
                    dataKey={portfolioLine.dataKey}
                    stroke="none"
                    fill={getSeriesColorForRole(CHART_SERIES_ROLES.portfolio)}
                    fillOpacity={isPercentMetric ? 0.08 : 0.14}
                    {...chartAnimationProps}
                  />
                ) : null}
                {lines.map((ln) => {
                  const strokeProps = getSeriesStrokeProps(ln.role);
                  return (
                    <Line
                      key={ln.dataKey}
                      type="monotone"
                      dataKey={ln.dataKey}
                      name={ln.name}
                      stroke={ln.stroke}
                      strokeWidth={strokeProps.strokeWidth}
                      strokeDasharray={strokeProps.strokeDasharray}
                      strokeOpacity={strokeProps.strokeOpacity}
                      dot={false}
                      activeDot={getChartActiveDotProps(ln.role)}
                      connectNulls={false}
                      {...chartAnimationProps}
                    />
                  );
                })}
              </LineChart>
            </ResponsiveContainer>
            {!seriesLoading && chartData.length === 0 ? (
              <ChartEmptyState
                title="No performance data for this portfolio."
                className="dashboard-chart-empty"
              />
            ) : null}
          </ChartFrame>
        </div>

        <aside className="dashboard-side-rail" aria-label="Dashboard supporting insights">
          <div id="dashboard-allocation">
          <DashboardAllocationPreview
            buckets={allocationChartData}
            currency={summary.allocation_buckets?.currency || displayCurrency}
            total={allocationTotal}
          />
          </div>
          <div id="dashboard-health">
          <DashboardPortfolioHealth items={portfolioHealthItems} />
          </div>
        </aside>
      </div>

      <section className="dashboard-lower-scroll" aria-label="Dashboard analytics">
        <SectionHeader
          title="Operating View"
          subtitle="Metric Sheet, allocation context, and portfolio totals lower in the scroll."
          className="dashboard-lower-scroll__header"
        />

        <MetricSheetSection
          id="dashboard-metric-sheet"
          className="dashboard-metric-sheet"
          subtitle={metricSheetSubtitle}
          actions={
            <select
              aria-label="metric-sheet-benchmark"
              className="metric-sheet__benchmark-select dashboard-metric-sheet__benchmark-select"
              value={selectedBenchmark}
              onChange={(e) => setSelectedBenchmark(e.target.value)}
            >
              <option value="">No benchmark</option>
              {benchmarkOptions.map((b) => (
                <option key={b.symbol} value={b.symbol}>
                  {b.name || b.display_name || b.symbol}
                </option>
              ))}
            </select>
          }
        >
          {metricSheetLoading ? (
            <LoadingState message="Loading Metric Sheet…" variant="skeleton" />
          ) : metricSheetError ? (
            <ErrorState title="Metric Sheet unavailable" message={metricSheetError} />
          ) : metricSheetData ? (
            <>
              <MetricSheetWarnings warnings={metricSheetData.warnings} />
              <MetricSheetSummaryCards metrics={metricSheetData.metrics} />
              <MetricSheetRiskReturnTable metrics={metricSheetData.metrics} />
              {selectedBenchmark && metricSheetData.benchmark ? (
                <MetricSheetBenchmarkTable benchmark={metricSheetData.benchmark} />
              ) : null}
              <MetricSheetPeriodicReturnsTable
                periodicReturns={metricSheetData.periodic_returns}
              />
              {metricSheetData.performance_panels ? (
                <DashboardPerformancePanels
                  panels={metricSheetData.performance_panels}
                  rangeCode={metricSheetData.range?.code || timeRange}
                  portfolioName={selectedPortfolioName}
                  sharpeRatio={metricSheetData.metrics?.risk?.sharpe_ratio}
                />
              ) : null}
              <MetricSheetDrawdownPeriodsTable
                drawdownPeriods={metricSheetData.drawdown_periods}
                drawdownSeries={metricSheetData.drawdown_series}
                showChart={!metricSheetData.performance_panels}
              />
            </>
          ) : null}
        </MetricSheetSection>

        <ChartFrame
          title="Invested vs Current"
          subtitle="Portfolio totals comparison"
          density="compact"
          compact
          className="dashboard-invested-current"
          panelClassName="dashboard-chart-panel dashboard-chart-panel--compact"
        >
          <ResponsiveContainer width="100%" height={getChartHeight('compact')}>
            <BarChart
              layout="vertical"
              data={portfolioTotalsBarData}
              margin={{ top: 8, right: 24, left: 72, bottom: 8 }}
            >
              <CartesianGrid {...getChartGridProps()} horizontal={false} />
              <XAxis
                type="number"
                stroke={getChartAxisStroke()}
                tick={getChartAxisTick()}
                tickFormatter={(v) => formatChartValue(v)}
              />
              <YAxis
                type="category"
                dataKey="label"
                width={68}
                stroke={getChartAxisStroke()}
                tick={{ ...getChartAxisTick(), fontSize: 11 }}
              />
              <Tooltip
                contentStyle={getChartTooltipStyle()}
                formatter={(value, name) => [
                  formatCurrency(Number(value), displayCurrency),
                  name,
                ]}
                labelFormatter={() => investedCurrentLabel}
              />
              <Legend wrapperStyle={getChartLegendStyle()} />
              <Bar dataKey="invested" name="Total Invested" fill={getChartBarInvestedColor()} />
              <Bar dataKey="current" name="Current Value" fill={currentBarFill} />
            </BarChart>
          </ResponsiveContainer>
        </ChartFrame>

        <ChartFrame
          title="Allocation History"
          subtitle={`Allocation History range: ${allocationHistoryRange}${allocationHistoryRange === 'ALL' ? ' (inception → today)' : ''}`}
          density="dashboard"
          className="dashboard-invested-current"
          panelClassName="dashboard-chart-panel dashboard-allocation-history-panel"
          toolbar={
            <ChartControls>
              <SegmentedControl
                ariaLabel="Allocation History range"
                options={rangeOptions}
                value={allocationHistoryRange}
                onChange={setAllocationHistoryRange}
              />
            </ChartControls>
          }
          footer={
            allocationHistory?.warnings?.map((w) => (
              <WarningBanner key={w} severity="warning" message={w} />
            ))
          }
        >
          <DashboardAllocationHistoryChart
            allocationHistory={allocationHistory}
            loading={allocationHistoryLoading}
            axisDateFormatter={axisDateFormatter}
          />
        </ChartFrame>
      </section>

    </div>
  );
}
