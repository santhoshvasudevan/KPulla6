import PendingValuationNotice from '../components/dashboard/PendingValuationNotice';
import { createPortal } from 'react-dom';
import { useEffect, useLayoutEffect, useState, useMemo, useRef, useId } from 'react';
import { Link } from 'react-router-dom';
import {
  fetchDashboardSummary,
  fetchDashboardValuationPair,
  fetchDashboardLinkedRange,
  checkDashboardValuationPair,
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
import { useDashboardSecondaryDefaultFetchReady } from '../components/dashboard/useDashboardSecondaryDefaultFetchReady';
import { savedDashboardPairEnabled } from '../savedDashboardPairFlag';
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
  prefersReducedMotion,
} from '../components/charts';
import {
  buildDashboardPerformanceChartConfig,
  findLatestValidChartReading,
} from '../components/dashboard/dashboardPerformanceChart';
import { resolveSavedChartDelivery, savedPatchMotion } from '../savedDashboardPatch';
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
const SAVED_PAIR_FORMAT = 1;
const SAVED_PAIR_TIMEOUT_MS = 8000;
const SAVED_PAIR_OBSERVE_MS = 8000;
const SAVED_PAIR_CHECK_MS = 400;
const SAVED_PAIR_CHECK_MIN_MS = 400;
const SAVED_PAIR_CHECK_MAX_MS = 2000;
const SAVED_PAIR_FRESHNESS = new Set([
  'current',
  'saved_not_established_current',
  'updating',
  'update_failed',
]);
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function clampSavedPairCheckMs(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return SAVED_PAIR_CHECK_MS;
  return Math.min(SAVED_PAIR_CHECK_MAX_MS, Math.max(SAVED_PAIR_CHECK_MIN_MS, Math.round(n)));
}

function advisedSavedPairCheckMs(value) {
  if (value == null || value === '') return SAVED_PAIR_CHECK_MS;
  return clampSavedPairCheckMs(value);
}

function dashboardDocumentHidden() {
  return Boolean(
    typeof document !== 'undefined'
    && (document.hidden || document.visibilityState === 'hidden')
  );
}

function savedPairOutcomeUnknown(freshness) {
  return freshness !== 'saved_not_established_current' && freshness !== 'current';
}

function savedPairStatusLabel(freshness) {
  if (freshness === 'updating') return 'Updating saved result.';
  if (freshness === 'update_failed') return 'Saved update failed. Waiting to fall back.';
  if (freshness === 'current') return 'Saved result. Current.';
  return 'Saved result. Not established current.';
}

function pairSummaryShape(summary) {
  return Boolean(
    summary
    && typeof summary === 'object'
    && !Array.isArray(summary)
    && Object.prototype.hasOwnProperty.call(summary, 'current_value')
  );
}

function pairPerformanceShape(performance) {
  if (Array.isArray(performance)) return true;
  return Boolean(
    performance
    && typeof performance === 'object'
    && Array.isArray(performance.points)
  );
}

function pairResponseMatchesSelection(data, apiQuery) {
  if (!data || data.status !== 'saved') return false;
  if (!SAVED_PAIR_FRESHNESS.has(data.freshness)) return false;
  if (data.metric !== 'value' || data.range !== '1Y' || data.benchmark) return false;
  if (Number(data.payload_format) !== SAVED_PAIR_FORMAT) return false;
  if (!Number.isInteger(data.version) || data.version < 1) return false;
  if (
    !ISO_DATE.test(String(data.valuation_date || ''))
    || !ISO_DATE.test(String(data.range_start || ''))
    || !ISO_DATE.test(String(data.range_end || ''))
  ) {
    return false;
  }
  if (
    String(data.display_currency || '').toUpperCase()
    !== String(apiQuery?.display_currency || '').toUpperCase()
  ) {
    return false;
  }
  if (apiQuery?.portfolio_id != null) {
    if (Number(data.portfolio_id) !== Number(apiQuery.portfolio_id)) return false;
    if (data.portfolio_scope) return false;
  } else if (data.portfolio_scope !== 'all' || data.portfolio_id != null) {
    return false;
  }
  return pairSummaryShape(data.summary) && pairPerformanceShape(data.performance);
}

function savedGroupFreshnessOk(group) {
  return Boolean(group && SAVED_PAIR_FRESHNESS.has(group.freshness));
}

function savedGroupVersionOk(group, pairVersion) {
  if (group?.version == null || pairVersion == null) return group?.version == null;
  return Number(group.version) === Number(pairVersion);
}

function dashboardReadinessAttrs({
  ready,
  provenance,
  freshness,
  version,
  scope,
  currency,
}) {
  return {
    'data-dashboard-ready': ready ? 'true' : 'false',
    'data-dashboard-provenance': provenance || '',
    'data-dashboard-freshness': freshness || '',
    'data-dashboard-version': version == null ? '' : String(version),
    'data-dashboard-scope': scope || '',
    'data-dashboard-currency': currency || '',
  };
}

function linkedRangeMatchesSelection(data, apiQuery, range) {
  if (!data || data.status !== 'saved') return false;
  if (!SAVED_PAIR_FRESHNESS.has(data.freshness)) return false;
  if (data.metric !== 'value' || data.range !== range || data.benchmark) return false;
  if (Number(data.payload_format) !== SAVED_PAIR_FORMAT) return false;
  if (!Number.isInteger(data.version) || data.version < 1) return false;
  if (
    String(data.display_currency || '').toUpperCase()
    !== String(apiQuery?.display_currency || '').toUpperCase()
  ) {
    return false;
  }
  if (apiQuery?.portfolio_id != null) {
    if (Number(data.portfolio_id) !== Number(apiQuery.portfolio_id)) return false;
    if (data.portfolio_scope) return false;
  } else if (data.portfolio_scope !== 'all' || data.portfolio_id != null) {
    return false;
  }
  return pairPerformanceShape(data.performance);
}

function savedLinkedMetricSheetPayload(linked, apiQuery, range) {
  const group = linked?.metric_sheet;
  if (!group || group.status !== 'saved' || !savedGroupFreshnessOk(group)) return null;
  if (!savedGroupVersionOk(group, linked?.version)) return null;
  if (group.range !== range || group.benchmark) return null;
  if (
    String(group.display_currency || '').toUpperCase()
    !== String(apiQuery?.display_currency || '').toUpperCase()
  ) {
    return null;
  }
  const payload = group.payload;
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
  if (!payload.metrics || typeof payload.metrics !== 'object') return null;
  if (!payload.range || typeof payload.range !== 'object') return null;
  return payload;
}

function savedMetricSheetPayload(data, apiQuery) {
  const group = data?.metric_sheet;
  if (!group || group.status !== 'saved' || !savedGroupFreshnessOk(group)) return null;
  if (!savedGroupVersionOk(group, data?.version)) return null;
  if (group.range !== '1Y' || group.benchmark) return null;
  if (
    String(group.display_currency || '').toUpperCase()
    !== String(apiQuery?.display_currency || '').toUpperCase()
  ) {
    return null;
  }
  const payload = group.payload;
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
  if (!payload.metrics || typeof payload.metrics !== 'object') return null;
  if (!payload.range || typeof payload.range !== 'object') return null;
  return payload;
}

function savedAllocationHistoryPayload(data, apiQuery) {
  const group = data?.allocation_history;
  if (!group || group.status !== 'saved' || !savedGroupFreshnessOk(group)) return null;
  if (!savedGroupVersionOk(group, data?.version)) return null;
  if (group.range !== 'ALL') return null;
  if (
    String(group.display_currency || '').toUpperCase()
    !== String(apiQuery?.display_currency || '').toUpperCase()
  ) {
    return null;
  }
  const payload = group.payload;
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
  if (!Array.isArray(payload.points) || payload.range == null || payload.currency == null) {
    return null;
  }
  return payload;
}

function savedCurrencyGroupPayload(group, apiQuery, pairVersion) {
  if (!group || group.status !== 'saved' || !savedGroupFreshnessOk(group)) return null;
  if (!savedGroupVersionOk(group, pairVersion)) return null;
  if (
    String(group.display_currency || '').toUpperCase()
    !== String(apiQuery?.display_currency || '').toUpperCase()
  ) {
    return null;
  }
  const payload = group.payload;
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
  return payload;
}

function savedNetContributionsPayload(data, apiQuery) {
  const payload = savedCurrencyGroupPayload(data?.net_contributions, apiQuery, data?.version);
  if (!payload || !Object.prototype.hasOwnProperty.call(payload, 'net_contributions')) {
    return null;
  }
  return payload;
}

function savedReconciliationPayload(data, apiQuery) {
  const payload = savedCurrencyGroupPayload(data?.reconciliation, apiQuery, data?.version);
  if (!payload || payload.status == null || payload.revision == null) return null;
  return payload;
}

function savedTransactionReviewPayload(data, apiQuery) {
  const group = data?.transaction_review;
  if (!group || group.status !== 'saved' || !savedGroupFreshnessOk(group)) return null;
  if (!savedGroupVersionOk(group, data?.version)) return null;
  const payload = group.payload;
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
  if (!Number.isFinite(Number(payload.count))) return null;
  const matches = apiQuery?.portfolio_id != null
    ? payload.portfolio_scope === 'single' && payload.portfolio_id === apiQuery.portfolio_id
    : payload.portfolio_scope === 'all' && payload.portfolio_id == null;
  if (!matches) return null;
  return payload;
}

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

function PlaceholderValue({ label = 'Waiting for overview' }) {
  return (
    <span className="dashboard-placeholder-value" aria-label={label}>
      —
    </span>
  );
}

export default function Dashboard() {
  const {
    apiQuery,
    selectedPortfolioName,
    settingsLoaded,
    settingsError,
    selectedDisplayCurrency,
    dashboardScopeReady,
    dashboardScopeError,
    dashboardDefaultScope,
    dashboardDefaultPortfolioId,
    ensureDashboardDefaultApplied,
    portfoliosLoaded,
  } = usePortfolio();

  useLayoutEffect(() => {
    ensureDashboardDefaultApplied?.();
  }, [
    ensureDashboardDefaultApplied,
    settingsLoaded,
    settingsError,
    portfoliosLoaded,
    dashboardScopeReady,
  ]);
  const [summary, setSummary] = useState(null);
  const [summaryScopeKey, setSummaryScopeKey] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [errorScopeKey, setErrorScopeKey] = useState(null);
  const [metric, setMetric] = useState('value');
  const [timeRange, setTimeRange] = useState('1Y');
  const [allocationHistoryRange, setAllocationHistoryRange] = useState('ALL');
  const [performanceResult, setPerformanceResult] = useState(null);
  const [benchmarkOptions, setBenchmarkOptions] = useState([]);
  const [selectedBenchmark, setSelectedBenchmark] = useState('');
  const [metricSheetResult, setMetricSheetResult] = useState(null);
  const [allocationHistoryResult, setAllocationHistoryResult] = useState(null);
  const [netContributionsResult, setNetContributionsResult] = useState(null);
  const [reconciliationResult, setReconciliationResult] = useState(null);
  const [transactionReview, setTransactionReview] = useState(null);
  const summaryRequestIdRef = useRef(0);
  const performanceRequestIdRef = useRef(0);
  const pairRequestIdRef = useRef(0);
  const pairHoldRef = useRef(false);
  const savedPairKeyRef = useRef(null);
  const pairAbortRef = useRef(null);
  const [pairStatus, setPairStatus] = useState('miss');
  const [savedPairActive, setSavedPairActive] = useState(false);
  const [pairFreshness, setPairFreshness] = useState(null);
  const [pairVersion, setPairVersion] = useState(null);
  const pairCheckInFlightRef = useRef(false);
  const pairVersionRef = useRef(null);
  const pairFreshnessRef = useRef(null);
  const pairCheckDelayRef = useRef(SAVED_PAIR_CHECK_MS);
  const pairCheckAbortRef = useRef(null);
  const pairObserveStartedRef = useRef(null);
  const metricSheetRequestIdRef = useRef(0);
  const allocationHistoryRequestIdRef = useRef(0);
  const savedMetricSheetKeyRef = useRef(null);
  const savedLinkedRangeKeyRef = useRef(null);
  const linkedRangeRequestIdRef = useRef(0);
  const linkedRangeAbortRef = useRef(null);
  const savedPairPerformanceRef = useRef(null);
  const savedLinkedPerformanceRef = useRef(null);
  const savedPairBaseRef = useRef(null);
  const savedLinkedBaseRef = useRef(null);
  const chartPatchOpsRef = useRef([]);
  const savedPairMetricPayloadRef = useRef(null);
  const patchFallbackUsedRef = useRef(false);
  const [chartDelivery, setChartDelivery] = useState('full');
  const savedAllocationHistoryKeyRef = useRef(null);
  const savedNetContributionsKeyRef = useRef(null);
  const savedReconciliationKeyRef = useRef(null);
  const savedTransactionReviewKeyRef = useRef(null);
  const allocationHistoryRangeRef = useRef(allocationHistoryRange);
  allocationHistoryRangeRef.current = allocationHistoryRange;
  const timeRangeRef = useRef(timeRange);
  timeRangeRef.current = timeRange;
  const previousLinkedRangeRef = useRef(timeRange);
  const selectedBenchmarkRef = useRef(selectedBenchmark);
  selectedBenchmarkRef.current = selectedBenchmark;
  const netContributionsRequestIdRef = useRef(0);
  const reconciliationRequestIdRef = useRef(0);
  const transactionReviewRequestIdRef = useRef(0);

  const settingsAndScopeReady = Boolean(
    settingsLoaded && apiQuery && dashboardScopeReady && !settingsError && !dashboardScopeError
  );
  const selectionMatchesSavedDefault = Boolean(
    apiQuery
    && (
      dashboardDefaultScope === 'portfolio'
        ? Number(apiQuery.portfolio_id) === Number(dashboardDefaultPortfolioId)
        : apiQuery.portfolio_scope === 'all'
    )
  );
  const pairEligible = Boolean(
    savedDashboardPairEnabled()
    && settingsAndScopeReady
    && selectionMatchesSavedDefault
    && metric === 'value'
    && !selectedBenchmark
  );

  const showBenchmarkPicker =
    metric === 'cumulative_return' || metric === 'twror';

  const shortChartRange = timeRange === '7D' || timeRange === '30D';
  const scopeKey = apiQuery ? JSON.stringify(apiQuery) : null;
  const summaryMatchesScope = Boolean(summary) && summaryScopeKey === scopeKey;
  const overviewFailed = Boolean(error) && errorScopeKey === scopeKey;
  const summaryReadyForScope = summaryMatchesScope && !loading && !overviewFailed;
  // #144: only Value History may start without Summary; return metrics keep the prior gate.
  const performanceReadyForScope =
    metric === 'value'
      ? Boolean(settingsLoaded && apiQuery && dashboardScopeReady)
      : summaryReadyForScope;
  const performanceRequestKey = scopeKey
    ? JSON.stringify({
        ...apiQuery,
        metric,
        range: timeRange,
        benchmark: showBenchmarkPicker && selectedBenchmark ? selectedBenchmark : '',
      })
    : null;
  const metricSheetRequestKey = scopeKey
    ? JSON.stringify({
        ...apiQuery,
        range: timeRange,
        benchmark: selectedBenchmark || '',
      })
    : null;
  const allocationHistoryRequestKey = scopeKey
    ? JSON.stringify({
        ...apiQuery,
        allocationHistoryRange,
      })
    : null;

  const { metricSheetFetchReady, allocationHistoryFetchReady } =
    useDashboardSecondaryDefaultFetchReady(settingsAndScopeReady, {
      metricSheetRequestKey,
      metricSheetResult,
    });

  useEffect(() => {
    const invalidateIndependentReads = () => {
      summaryRequestIdRef.current += 1;
      performanceRequestIdRef.current += 1;
    };
    const abortPairRead = () => {
      if (pairAbortRef.current) {
        pairAbortRef.current.abort();
        pairAbortRef.current = null;
      }
    };
    const clearHeldSavedGroups = () => {
      const holdingDefaultMetric = Boolean(
        savedMetricSheetKeyRef.current
        && timeRangeRef.current === '1Y'
        && !selectedBenchmarkRef.current
      );
      const holdingDefaultAllocation = Boolean(
        savedAllocationHistoryKeyRef.current
        && allocationHistoryRangeRef.current === 'ALL'
      );
      savedMetricSheetKeyRef.current = null;
      savedAllocationHistoryKeyRef.current = null;
      const holdingNet = Boolean(savedNetContributionsKeyRef.current);
      const holdingRecon = Boolean(savedReconciliationKeyRef.current);
      const holdingReview = Boolean(savedTransactionReviewKeyRef.current);
      savedNetContributionsKeyRef.current = null;
      savedReconciliationKeyRef.current = null;
      savedTransactionReviewKeyRef.current = null;
      if (holdingDefaultMetric) {
        metricSheetRequestIdRef.current += 1;
        setMetricSheetResult(null);
      }
      if (holdingDefaultAllocation) {
        allocationHistoryRequestIdRef.current += 1;
        setAllocationHistoryResult(null);
      }
      if (holdingNet) {
        netContributionsRequestIdRef.current += 1;
        setNetContributionsResult(null);
      }
      if (holdingRecon) {
        reconciliationRequestIdRef.current += 1;
        setReconciliationResult(null);
      }
      if (holdingReview) {
        transactionReviewRequestIdRef.current += 1;
        setTransactionReview(null);
      }
    };
    const clearSavedDisplay = () => {
      const hadSavedPair = Boolean(savedPairKeyRef.current);
      clearHeldSavedGroups();
      if (!hadSavedPair) return;
      savedPairKeyRef.current = null;
      setSummary(null);
      setSummaryScopeKey(null);
      setPerformanceResult(null);
    };

    if (!pairEligible) {
      pairRequestIdRef.current += 1;
      invalidateIndependentReads();
      abortPairRead();
      pairHoldRef.current = false;
      clearSavedDisplay();
      setPairStatus('miss');
      setSavedPairActive(false);
      setPairFreshness(null);
      setPairVersion(null);
      pairVersionRef.current = null;
      pairFreshnessRef.current = null;
      pairCheckDelayRef.current = SAVED_PAIR_CHECK_MS;
      pairObserveStartedRef.current = null;
      return undefined;
    }

    const requestId = ++pairRequestIdRef.current;
    const requestScopeKey = JSON.stringify(apiQuery);
    const pairKey = JSON.stringify({
      ...apiQuery,
      metric: 'value',
      range: '1Y',
      benchmark: '',
    });
    invalidateIndependentReads();
    abortPairRead();
    pairHoldRef.current = true;
    savedPairKeyRef.current = null;
    savedMetricSheetKeyRef.current = null;
    savedAllocationHistoryKeyRef.current = null;
    savedNetContributionsKeyRef.current = null;
    savedReconciliationKeyRef.current = null;
    savedTransactionReviewKeyRef.current = null;
    setPairStatus('pending');
    setSavedPairActive(false);
    setPairFreshness(null);
    setPairVersion(null);
    setSummary(null);
    setSummaryScopeKey(null);
    setPerformanceResult({ key: pairKey, status: 'loading' });
    setLoading(true);
    setError('');
    setErrorScopeKey(null);

    const controller = new AbortController();
    pairAbortRef.current = controller;
    const timeoutId = window.setTimeout(() => controller.abort(), SAVED_PAIR_TIMEOUT_MS);

    fetchDashboardValuationPair(apiQuery, { signal: controller.signal })
      .then((data) => {
        if (requestId !== pairRequestIdRef.current) return;
        if (!pairResponseMatchesSelection(data, apiQuery)) {
          pairHoldRef.current = false;
          setPairStatus('miss');
          setSavedPairActive(false);
          pairVersionRef.current = null;
          pairFreshnessRef.current = null;
          pairCheckDelayRef.current = SAVED_PAIR_CHECK_MS;
          pairObserveStartedRef.current = null;
          return;
        }
        setSummary(data.summary);
        setSummaryScopeKey(requestScopeKey);
        setLoading(false);
        savedPairPerformanceRef.current = data.performance;
        savedPairBaseRef.current = {
          selectionKey: requestScopeKey,
          range: '1Y',
          version: data.version,
          format: data.payload_format,
          performance: data.performance,
        };
        if (timeRangeRef.current === '1Y') {
          setPerformanceResult({
            key: pairKey,
            status: 'ready',
            data: data.performance,
          });
        }
        const metricPayload = savedMetricSheetPayload(data, apiQuery);
        savedPairMetricPayloadRef.current = metricPayload;
        if (metricPayload && timeRangeRef.current === '1Y' && !selectedBenchmark) {
          const metricKey = JSON.stringify({
            ...apiQuery,
            range: '1Y',
            benchmark: '',
          });
          metricSheetRequestIdRef.current += 1;
          savedMetricSheetKeyRef.current = metricKey;
          setMetricSheetResult({ key: metricKey, status: 'ready', data: metricPayload });
        } else {
          savedMetricSheetKeyRef.current = null;
        }
        const allocationPayload = savedAllocationHistoryPayload(data, apiQuery);
        if (allocationPayload && allocationHistoryRangeRef.current === 'ALL') {
          const allocationKey = JSON.stringify({
            ...apiQuery,
            allocationHistoryRange: 'ALL',
          });
          allocationHistoryRequestIdRef.current += 1;
          savedAllocationHistoryKeyRef.current = allocationKey;
          setAllocationHistoryResult({
            key: allocationKey,
            status: 'ready',
            data: allocationPayload,
          });
        } else {
          savedAllocationHistoryKeyRef.current = null;
        }
        const netPayload = savedNetContributionsPayload(data, apiQuery);
        if (netPayload) {
          const netKey = JSON.stringify(apiQuery);
          netContributionsRequestIdRef.current += 1;
          savedNetContributionsKeyRef.current = netKey;
          setNetContributionsResult({ key: netKey, status: 'ready', data: netPayload });
        } else {
          savedNetContributionsKeyRef.current = null;
        }
        const reconPayload = savedReconciliationPayload(data, apiQuery);
        if (reconPayload) {
          const reconKey = JSON.stringify(apiQuery);
          reconciliationRequestIdRef.current += 1;
          savedReconciliationKeyRef.current = reconKey;
          setReconciliationResult({ key: reconKey, status: 'ready', data: reconPayload });
        } else {
          savedReconciliationKeyRef.current = null;
        }
        const reviewPayload = savedTransactionReviewPayload(data, apiQuery);
        if (reviewPayload) {
          const reviewKey = JSON.stringify(apiQuery);
          transactionReviewRequestIdRef.current += 1;
          savedTransactionReviewKeyRef.current = reviewKey;
          setTransactionReview({
            scopeKey: reviewKey,
            status: 'ready',
            count: reviewPayload.count,
          });
        } else {
          savedTransactionReviewKeyRef.current = null;
        }
        savedPairKeyRef.current = pairKey;
        setPairStatus('hit');
        setSavedPairActive(true);
        setPairFreshness(data.freshness);
        setPairVersion(data.version);
        pairVersionRef.current = data.version;
        pairFreshnessRef.current = data.freshness;
        pairCheckDelayRef.current = advisedSavedPairCheckMs(data.next_check_ms);
        pairObserveStartedRef.current = Date.now();
      })
      .catch(() => {
        if (requestId !== pairRequestIdRef.current) return;
        pairHoldRef.current = false;
        setPairStatus('miss');
        setSavedPairActive(false);
        setPairFreshness(null);
        setPairVersion(null);
        pairVersionRef.current = null;
        pairFreshnessRef.current = null;
        pairCheckDelayRef.current = SAVED_PAIR_CHECK_MS;
        pairObserveStartedRef.current = null;
      })
    .finally(() => {
      window.clearTimeout(timeoutId);
      if (pairAbortRef.current === controller) pairAbortRef.current = null;
    });

    return () => {
      window.clearTimeout(timeoutId);
      controller.abort();
      if (pairAbortRef.current === controller) pairAbortRef.current = null;
    };
  }, [
    settingsLoaded,
    apiQuery,
    dashboardScopeReady,
    pairEligible,
  ]);

  useEffect(() => {
    if (!savedPairActive || !pairEligible || !apiQuery) return undefined;
    let cancelled = false;
    patchFallbackUsedRef.current = false;
    const requestId = pairRequestIdRef.current;
    const requestScopeKey = JSON.stringify(apiQuery);
    const pairKey = JSON.stringify({
      ...apiQuery,
      metric: 'value',
      range: '1Y',
      benchmark: '',
    });
    if (pairObserveStartedRef.current == null) {
      pairObserveStartedRef.current = Date.now();
    }

    let checkTimeoutId = null;
    let windowTimeoutId = null;

    const clearCheckTimeout = () => {
      if (checkTimeoutId != null) {
        window.clearTimeout(checkTimeoutId);
        checkTimeoutId = null;
      }
    };

    const clearWindowTimeout = () => {
      if (windowTimeoutId != null) {
        window.clearTimeout(windowTimeoutId);
        windowTimeoutId = null;
      }
    };

    const abortCheck = () => {
      if (pairCheckAbortRef.current) {
        pairCheckAbortRef.current.abort();
        pairCheckAbortRef.current = null;
      }
      pairCheckInFlightRef.current = false;
    };

    const remainingObserveMs = () => {
      const started = pairObserveStartedRef.current;
      if (started == null) return SAVED_PAIR_OBSERVE_MS;
      return Math.max(0, SAVED_PAIR_OBSERVE_MS - (Date.now() - started));
    };

    const observeExpired = () => remainingObserveMs() <= 0;

    const fallBackIndependent = () => {
      cancelled = true;
      clearCheckTimeout();
      clearWindowTimeout();
      abortCheck();
      pairHoldRef.current = false;
      savedPairKeyRef.current = null;
      const holdingDefaultMetric = Boolean(
        savedMetricSheetKeyRef.current
        && timeRangeRef.current === '1Y'
        && !selectedBenchmarkRef.current
      );
      const holdingDefaultAllocation = Boolean(
        savedAllocationHistoryKeyRef.current
        && allocationHistoryRangeRef.current === 'ALL'
      );
      savedMetricSheetKeyRef.current = null;
      savedAllocationHistoryKeyRef.current = null;
      const holdingNet = Boolean(savedNetContributionsKeyRef.current);
      const holdingRecon = Boolean(savedReconciliationKeyRef.current);
      const holdingReview = Boolean(savedTransactionReviewKeyRef.current);
      savedNetContributionsKeyRef.current = null;
      savedReconciliationKeyRef.current = null;
      savedTransactionReviewKeyRef.current = null;
      if (holdingDefaultMetric) {
        metricSheetRequestIdRef.current += 1;
        setMetricSheetResult(null);
      }
      if (holdingDefaultAllocation) {
        allocationHistoryRequestIdRef.current += 1;
        setAllocationHistoryResult(null);
      }
      if (holdingNet) {
        netContributionsRequestIdRef.current += 1;
        setNetContributionsResult(null);
      }
      if (holdingRecon) {
        reconciliationRequestIdRef.current += 1;
        setReconciliationResult(null);
      }
      if (holdingReview) {
        transactionReviewRequestIdRef.current += 1;
        setTransactionReview(null);
      }
      setSavedPairActive(false);
      setPairStatus('miss');
      setPairFreshness(null);
      setPairVersion(null);
      pairVersionRef.current = null;
      pairFreshnessRef.current = null;
      pairCheckDelayRef.current = SAVED_PAIR_CHECK_MS;
      pairObserveStartedRef.current = null;
    };

    const expireObservation = () => {
      if (cancelled || requestId !== pairRequestIdRef.current) return;
      clearCheckTimeout();
      clearWindowTimeout();
      abortCheck();
      if (savedPairOutcomeUnknown(pairFreshnessRef.current)) {
        fallBackIndependent();
        return;
      }
      cancelled = true;
    };

    const applyPair = (data) => {
      if (cancelled || requestId !== pairRequestIdRef.current) return 'ignored';
      if (!pairResponseMatchesSelection(data, apiQuery)) {
        fallBackIndependent();
        return 'fallback';
      }
      const heldVersion = pairVersionRef.current;
      if (
        heldVersion != null
        && Number.isInteger(data.version)
        && data.version < heldVersion
      ) {
        return 'ignored';
      }
      setSummary(data.summary);
      setSummaryScopeKey(requestScopeKey);
      setLoading(false);
      savedPairPerformanceRef.current = data.performance;
      savedPairBaseRef.current = {
        selectionKey: requestScopeKey,
        range: '1Y',
        version: data.version,
        format: data.payload_format,
        performance: data.performance,
      };
      if (timeRangeRef.current === '1Y') {
        setPerformanceResult({
          key: pairKey,
          status: 'ready',
          data: data.performance,
        });
      }
      const incomingVersion = Number.isInteger(data.version) ? data.version : null;
      const metricPayload = savedMetricSheetPayload(data, apiQuery);
      savedPairMetricPayloadRef.current = metricPayload;
      if (metricPayload && timeRangeRef.current === '1Y' && !selectedBenchmarkRef.current) {
        const metricKey = JSON.stringify({
          ...apiQuery,
          range: '1Y',
          benchmark: '',
        });
        metricSheetRequestIdRef.current += 1;
        savedMetricSheetKeyRef.current = metricKey;
        setMetricSheetResult({ key: metricKey, status: 'ready', data: metricPayload });
      } else if (
        savedMetricSheetKeyRef.current
        && timeRangeRef.current === '1Y'
        && !selectedBenchmarkRef.current
        && (incomingVersion == null || heldVersion == null || incomingVersion >= heldVersion)
      ) {
        metricSheetRequestIdRef.current += 1;
        savedMetricSheetKeyRef.current = null;
        setMetricSheetResult(null);
      }
      const allocationPayload = savedAllocationHistoryPayload(data, apiQuery);
      if (allocationPayload && allocationHistoryRangeRef.current === 'ALL') {
        const allocationKey = JSON.stringify({
          ...apiQuery,
          allocationHistoryRange: 'ALL',
        });
        allocationHistoryRequestIdRef.current += 1;
        savedAllocationHistoryKeyRef.current = allocationKey;
        setAllocationHistoryResult({
          key: allocationKey,
          status: 'ready',
          data: allocationPayload,
        });
      } else if (
        savedAllocationHistoryKeyRef.current
        && allocationHistoryRangeRef.current === 'ALL'
        && (incomingVersion == null || heldVersion == null || incomingVersion >= heldVersion)
      ) {
        allocationHistoryRequestIdRef.current += 1;
        savedAllocationHistoryKeyRef.current = null;
        setAllocationHistoryResult(null);
      }
      const netPayload = savedNetContributionsPayload(data, apiQuery);
      if (netPayload) {
        const netKey = JSON.stringify(apiQuery);
        netContributionsRequestIdRef.current += 1;
        savedNetContributionsKeyRef.current = netKey;
        setNetContributionsResult({ key: netKey, status: 'ready', data: netPayload });
      } else if (
        savedNetContributionsKeyRef.current
        && (incomingVersion == null || heldVersion == null || incomingVersion >= heldVersion)
      ) {
        netContributionsRequestIdRef.current += 1;
        savedNetContributionsKeyRef.current = null;
        setNetContributionsResult(null);
      }
      const reconPayload = savedReconciliationPayload(data, apiQuery);
      if (reconPayload) {
        const reconKey = JSON.stringify(apiQuery);
        reconciliationRequestIdRef.current += 1;
        savedReconciliationKeyRef.current = reconKey;
        setReconciliationResult({ key: reconKey, status: 'ready', data: reconPayload });
      } else if (
        savedReconciliationKeyRef.current
        && (incomingVersion == null || heldVersion == null || incomingVersion >= heldVersion)
      ) {
        reconciliationRequestIdRef.current += 1;
        savedReconciliationKeyRef.current = null;
        setReconciliationResult(null);
      }
      const reviewPayload = savedTransactionReviewPayload(data, apiQuery);
      if (reviewPayload) {
        const reviewKey = JSON.stringify(apiQuery);
        transactionReviewRequestIdRef.current += 1;
        savedTransactionReviewKeyRef.current = reviewKey;
        setTransactionReview({
          scopeKey: reviewKey,
          status: 'ready',
          count: reviewPayload.count,
        });
      } else if (
        savedTransactionReviewKeyRef.current
        && (incomingVersion == null || heldVersion == null || incomingVersion >= heldVersion)
      ) {
        transactionReviewRequestIdRef.current += 1;
        savedTransactionReviewKeyRef.current = null;
        setTransactionReview(null);
      }
      savedPairKeyRef.current = pairKey;
      setSavedPairActive(true);
      setPairStatus('hit');
      setPairFreshness(data.freshness);
      setPairVersion(data.version);
      pairVersionRef.current = data.version;
      pairFreshnessRef.current = data.freshness;
      pairCheckDelayRef.current = advisedSavedPairCheckMs(data.next_check_ms);
      return 'applied';
    };

    const fallBackHeldLinkedRange = (activeRange) => {
      if (activeRange === '1Y' || timeRangeRef.current !== activeRange) return;
      const linkedKey = JSON.stringify({
        ...apiQuery,
        metric: 'value',
        range: activeRange,
        benchmark: '',
      });
      const metricKey = JSON.stringify({
        ...apiQuery,
        range: activeRange,
        benchmark: '',
      });
      const holdingSavedLinked = savedLinkedRangeKeyRef.current === linkedKey;
      const holdingSavedMetric = savedMetricSheetKeyRef.current === metricKey;
      if (!holdingSavedLinked && !holdingSavedMetric) return;
      linkedRangeRequestIdRef.current += 1;
      if (linkedRangeAbortRef.current) {
        linkedRangeAbortRef.current.abort();
        linkedRangeAbortRef.current = null;
      }
      savedLinkedRangeKeyRef.current = null;
      if (holdingSavedMetric) savedMetricSheetKeyRef.current = null;
      const perfId = ++performanceRequestIdRef.current;
      if (holdingSavedLinked) {
        setPerformanceResult({ key: linkedKey, status: 'loading' });
        fetchPortfolioPerformance('value', null, activeRange, apiQuery)
          .then((payload) => {
            if (perfId !== performanceRequestIdRef.current) return;
            if (timeRangeRef.current !== activeRange) return;
            setPerformanceResult({ key: linkedKey, status: 'ready', data: payload });
          })
          .catch((err) => {
            if (perfId !== performanceRequestIdRef.current) return;
            setPerformanceResult({
              key: linkedKey,
              status: 'error',
              error: err.message || 'Failed to load Value History',
            });
          });
      }
      if (holdingSavedMetric) {
        const metricId = ++metricSheetRequestIdRef.current;
        setMetricSheetResult({ key: metricKey, status: 'loading' });
        getPortfolioMetricSheet({ ...apiQuery, range: activeRange })
          .then((sheet) => {
            if (metricId !== metricSheetRequestIdRef.current) return;
            if (timeRangeRef.current !== activeRange) return;
            setMetricSheetResult({ key: metricKey, status: 'ready', data: sheet });
          })
          .catch((err) => {
            if (metricId !== metricSheetRequestIdRef.current) return;
            setMetricSheetResult({
              key: metricKey,
              status: 'error',
              error: err.message || 'Failed to load Metric Sheet',
            });
          });
      }
    };

    const scheduleNextCheck = () => {
      if (cancelled || requestId !== pairRequestIdRef.current) return;
      if (observeExpired()) {
        expireObservation();
        return;
      }
      if (dashboardDocumentHidden()) return;
      if (pairCheckInFlightRef.current || checkTimeoutId != null) return;
      const delay = Math.min(pairCheckDelayRef.current, remainingObserveMs());
      checkTimeoutId = window.setTimeout(() => {
        checkTimeoutId = null;
        tick();
      }, delay);
    };

    const tick = () => {
      if (cancelled || requestId !== pairRequestIdRef.current) return;
      if (observeExpired()) {
        expireObservation();
        return;
      }
      if (dashboardDocumentHidden()) return;
      if (pairCheckInFlightRef.current) return;
      pairCheckInFlightRef.current = true;
      const controller = new AbortController();
      pairCheckAbortRef.current = controller;
      const checkTimeout = window.setTimeout(() => {
        controller.abort();
      }, remainingObserveMs());
      const issuedRange = timeRangeRef.current;
      const selectionStillCurrent = () => (
        !cancelled
        && requestId === pairRequestIdRef.current
        && timeRangeRef.current === issuedRange
        && JSON.stringify(apiQuery) === requestScopeKey
      );
      checkDashboardValuationPair(apiQuery, pairVersionRef.current, {
        signal: controller.signal,
        linkedRange: issuedRange,
        acceptPatch: true,
      })
        .then(async (data) => {
          if (!selectionStillCurrent()) return;
          if (observeExpired()) {
            expireObservation();
            return;
          }
          if (!data || data.status !== 'saved') {
            fallBackIndependent();
            return;
          }
          const heldVersion = pairVersionRef.current;
          const pairExpected = {
            selectionKey: requestScopeKey,
            range: '1Y',
            format: data.payload_format || 1,
          };
          const pairDelivery = resolveSavedChartDelivery(
            data,
            savedPairBaseRef.current,
            heldVersion,
            pairExpected,
          );
          const activeRange = issuedRange;
          let linked = data.linked_range;
          let linkedDelivery = null;
          const linkedKey = JSON.stringify({
            ...apiQuery,
            metric: 'value',
            range: activeRange,
            benchmark: '',
          });
          if (activeRange !== '1Y' && linked && linked.status === 'saved') {
            linkedDelivery = resolveSavedChartDelivery(
              linked,
              savedLinkedBaseRef.current,
              savedLinkedBaseRef.current?.version,
              {
                selectionKey: linkedKey,
                range: activeRange,
                format: linked.payload_format || 1,
              },
            );
          }
          const pairNeedsFallback = pairDelivery.status === 'fallback';
          const linkedNeedsFallback = linkedDelivery?.status === 'fallback';
          if (pairNeedsFallback || linkedNeedsFallback) {
            if (patchFallbackUsedRef.current) {
              if (pairNeedsFallback) fallBackIndependent();
              else fallBackHeldLinkedRange(activeRange);
              return;
            }
            patchFallbackUsedRef.current = true;
          }
          if (pairNeedsFallback) {
            const fullPair = await fetchDashboardValuationPair(apiQuery, {
              signal: controller.signal,
            });
            if (!selectionStillCurrent()) return;
            if (!fullPair || fullPair.status !== 'saved') {
              fallBackIndependent();
              return;
            }
            setChartDelivery('full');
            chartPatchOpsRef.current = [];
            const appliedFull = applyPair(fullPair);
            if (appliedFull !== 'applied') return;
          } else {
            const pairPayload = pairDelivery.payload;
            const pairForApply = {
              ...data,
              performance: pairPayload,
            };
            setChartDelivery(pairDelivery.status === 'unchanged' ? 'unchanged' : pairDelivery.status);
            chartPatchOpsRef.current = pairDelivery.status === 'patch' ? (pairDelivery.operations || []) : [];
            const applied = applyPair(pairForApply);
            if (applied !== 'applied') return;
          }
          if (activeRange === '1Y') return;
          if (linkedNeedsFallback) {
            const linkedRequestAtStart = linkedRangeRequestIdRef.current;
            const fullLinked = await fetchDashboardLinkedRange(apiQuery, activeRange, {
              signal: controller.signal,
            });
            if (!selectionStillCurrent()) return;
            if (
              linkedRangeRequestIdRef.current !== linkedRequestAtStart
              && savedLinkedBaseRef.current?.selectionKey === linkedKey
              && Number(savedLinkedBaseRef.current?.version) === Number(pairVersionRef.current)
            ) {
              return;
            }
            if (
              fullLinked
              && fullLinked.status === 'saved'
              && linkedRangeMatchesSelection(fullLinked, apiQuery, activeRange)
            ) {
              linked = fullLinked;
              linkedDelivery = { status: 'full', payload: fullLinked.performance };
            } else {
              fallBackHeldLinkedRange(activeRange);
              return;
            }
          }
          const linkedVersionOk = Boolean(
            linked
            && Number.isInteger(linked.version)
            && Number(linked.version) === Number(data.version)
            && (
              pairVersionRef.current == null
              || Number(linked.version) === Number(pairVersionRef.current)
            )
          );
          const linkedPayload = linkedDelivery?.payload;
          const linkedForApply = linkedPayload == null
            ? linked
            : { ...linked, performance: linkedPayload };
          if (
            linkedVersionOk
            && linkedRangeMatchesSelection(linkedForApply, apiQuery, activeRange)
          ) {
            linkedRangeRequestIdRef.current += 1;
            savedLinkedRangeKeyRef.current = linkedKey;
            savedLinkedPerformanceRef.current = linkedForApply.performance;
            savedLinkedBaseRef.current = {
              selectionKey: linkedKey,
              range: activeRange,
              version: linkedForApply.version,
              format: linkedForApply.payload_format,
              performance: linkedForApply.performance,
            };
            if (linkedDelivery?.status === 'patch') {
              chartPatchOpsRef.current = linkedDelivery.operations || [];
              setChartDelivery('patch');
            }
            setPerformanceResult({
              key: linkedKey,
              status: 'ready',
              data: linkedForApply.performance,
            });
            const linkedMetric = savedLinkedMetricSheetPayload(
              linkedForApply,
              apiQuery,
              activeRange,
            );
            if (linkedMetric) {
              const metricKey = JSON.stringify({
                ...apiQuery,
                range: activeRange,
                benchmark: '',
              });
              metricSheetRequestIdRef.current += 1;
              savedMetricSheetKeyRef.current = metricKey;
              setMetricSheetResult({ key: metricKey, status: 'ready', data: linkedMetric });
            }
            return;
          }
          fallBackHeldLinkedRange(activeRange);
        })
        .catch((err) => {
          if (cancelled || requestId !== pairRequestIdRef.current) return;
          if (err?.name === 'AbortError') {
            if (observeExpired()) expireObservation();
            return;
          }
        })
        .finally(() => {
          window.clearTimeout(checkTimeout);
          if (pairCheckAbortRef.current === controller) pairCheckAbortRef.current = null;
          pairCheckInFlightRef.current = false;
          if (!cancelled && requestId === pairRequestIdRef.current) {
            scheduleNextCheck();
          }
        });
    };

    const onVisibilityChange = () => {
      if (cancelled || requestId !== pairRequestIdRef.current) return;
      if (dashboardDocumentHidden()) {
        clearCheckTimeout();
        abortCheck();
        return;
      }
      if (observeExpired()) {
        expireObservation();
        return;
      }
      scheduleNextCheck();
    };

    windowTimeoutId = window.setTimeout(() => {
      windowTimeoutId = null;
      expireObservation();
    }, remainingObserveMs());
    document.addEventListener('visibilitychange', onVisibilityChange);
    scheduleNextCheck();
    return () => {
      cancelled = true;
      clearCheckTimeout();
      clearWindowTimeout();
      abortCheck();
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [savedPairActive, pairEligible, apiQuery]);

  useEffect(() => {
    if (!settingsLoaded || !apiQuery || !dashboardScopeReady) return;
    if (pairHoldRef.current) return;

    const requestId = ++summaryRequestIdRef.current;
    const requestScopeKey = JSON.stringify(apiQuery);
    setLoading(true);
    setError('');
    setErrorScopeKey(null);
    fetchDashboardSummary(apiQuery, { includeTimeseries: false })
      .then((data) => {
        if (requestId !== summaryRequestIdRef.current) return;
        setSummary(data);
        setSummaryScopeKey(requestScopeKey);
        setLoading(false);
      })
      .catch((err) => {
        if (requestId !== summaryRequestIdRef.current) return;
        setSummary(null);
        setSummaryScopeKey(null);
        setError(err.message);
        setErrorScopeKey(requestScopeKey);
        setLoading(false);
      });
  }, [settingsLoaded, apiQuery, dashboardScopeReady, pairEligible, pairStatus]);

  useEffect(() => {
    if (!settingsLoaded || !apiQuery || !dashboardScopeReady) return;
    if (pairEligible && pairHoldRef.current) {
      if (pairStatus !== 'hit') return;
      if (savedReconciliationKeyRef.current === JSON.stringify(apiQuery)) return;
    }
    const requestId = ++reconciliationRequestIdRef.current;
    const requestKey = JSON.stringify(apiQuery);
    setReconciliationResult({ key: requestKey, status: 'loading' });
    fetchReconciliationReport(apiQuery)
      .then((data) => {
        if (requestId !== reconciliationRequestIdRef.current) return;
        setReconciliationResult({ key: requestKey, status: 'ready', data });
      })
      .catch(() => {
        if (requestId !== reconciliationRequestIdRef.current) return;
        setReconciliationResult({ key: requestKey, status: 'error', data: null });
      });
  }, [settingsLoaded, apiQuery, dashboardScopeReady, pairEligible, pairStatus]);

  useEffect(() => {
    if (!settingsLoaded || !apiQuery || !dashboardScopeReady) return undefined;
    if (pairEligible && pairHoldRef.current) {
      if (pairStatus !== 'hit') return undefined;
      if (savedTransactionReviewKeyRef.current === JSON.stringify(apiQuery)) return undefined;
    }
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
  }, [settingsLoaded, apiQuery, dashboardScopeReady, pairEligible, pairStatus]);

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
    if (!settingsLoaded || !apiQuery || !dashboardScopeReady || !performanceReadyForScope || !performanceRequestKey) {
      return;
    }
    if (pairHoldRef.current && metric === 'value' && !selectedBenchmark) {
      return;
    }

    const requestId = ++performanceRequestIdRef.current;
    const requestKey = performanceRequestKey;
    setPerformanceResult({ key: requestKey, status: 'loading' });
    const benchParam =
      showBenchmarkPicker && selectedBenchmark ? selectedBenchmark : null;
    fetchPortfolioPerformance(metric, benchParam, timeRange, apiQuery)
      .then((d) => {
        if (requestId !== performanceRequestIdRef.current) return;
        setPerformanceResult({ key: requestKey, status: 'ready', data: d });
      })
      .catch((e) => {
        if (requestId !== performanceRequestIdRef.current) return;
        setPerformanceResult({
          key: requestKey,
          status: 'error',
          error: e.message || 'Failed to load Value History',
        });
      });
  }, [
    metric,
    selectedBenchmark,
    showBenchmarkPicker,
    timeRange,
    settingsLoaded,
    apiQuery,
    dashboardScopeReady,
    performanceReadyForScope,
    performanceRequestKey,
    pairEligible,
    pairStatus,
  ]);

  useEffect(() => {
    if (
      !settingsLoaded
      || !apiQuery
      || !dashboardScopeReady
      || !metricSheetFetchReady
      || !metricSheetRequestKey
    ) {
      return;
    }
    if (pairEligible && pairHoldRef.current && !selectedBenchmark) {
      if (pairStatus !== 'hit') return;
      if (savedMetricSheetKeyRef.current === metricSheetRequestKey) return;
      // Returning to 1Y restores the held pair Metric Sheet in the linked-range effect.
      // Do not start a competing independent 1Y read while that saved payload is held.
      if (
        timeRange === '1Y'
        && savedPairActive
        && savedPairMetricPayloadRef.current
      ) {
        return;
      }
      if (timeRange !== '1Y') return;
    }
    if (
      metricSheetResult?.key === metricSheetRequestKey
      && (metricSheetResult.status === 'loading'
        || metricSheetResult.status === 'ready'
        || metricSheetResult.status === 'error')
    ) {
      return;
    }

    const requestId = ++metricSheetRequestIdRef.current;
    const requestKey = metricSheetRequestKey;
    setMetricSheetResult({ key: requestKey, status: 'loading' });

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
        setMetricSheetResult({ key: requestKey, status: 'ready', data });
      })
      .catch((err) => {
        if (requestId !== metricSheetRequestIdRef.current) return;
        setMetricSheetResult({
          key: requestKey,
          status: 'error',
          error: err.message || 'Failed to load Metric Sheet',
        });
      });
  }, [
    settingsLoaded,
    apiQuery,
    dashboardScopeReady,
    timeRange,
    selectedBenchmark,
    metricSheetFetchReady,
    metricSheetRequestKey,
    metricSheetResult,
    pairEligible,
    pairStatus,
    savedPairActive,
  ]);

  useEffect(() => {
    if (!pairEligible || !savedPairActive || !apiQuery || metric !== 'value' || selectedBenchmark) {
      return undefined;
    }
    const previousRange = previousLinkedRangeRef.current;
    previousLinkedRangeRef.current = timeRange;
    if (timeRange === '1Y' && previousRange === '1Y') {
      return undefined;
    }
    performanceRequestIdRef.current += 1;
    metricSheetRequestIdRef.current += 1;
    linkedRangeRequestIdRef.current += 1;
    if (linkedRangeAbortRef.current) {
      linkedRangeAbortRef.current.abort();
      linkedRangeAbortRef.current = null;
    }
    if (timeRange === '1Y') {
      const pairKey = JSON.stringify({
        ...apiQuery,
        metric: 'value',
        range: '1Y',
        benchmark: '',
      });
      if (savedPairPerformanceRef.current != null) {
        setPerformanceResult({
          key: pairKey,
          status: 'ready',
          data: savedPairPerformanceRef.current,
        });
      }
      const metricPayload = savedPairMetricPayloadRef.current;
      if (metricPayload) {
        const metricKey = JSON.stringify({
          ...apiQuery,
          range: '1Y',
          benchmark: '',
        });
        savedMetricSheetKeyRef.current = metricKey;
        setMetricSheetResult({ key: metricKey, status: 'ready', data: metricPayload });
      }
      savedLinkedRangeKeyRef.current = null;
      savedLinkedBaseRef.current = null;
      savedLinkedPerformanceRef.current = null;
      return undefined;
    }

    const requestId = ++linkedRangeRequestIdRef.current;
    const linkedKey = JSON.stringify({
      ...apiQuery,
      metric: 'value',
      range: timeRange,
      benchmark: '',
    });
    const metricKey = JSON.stringify({
      ...apiQuery,
      range: timeRange,
      benchmark: '',
    });
    savedLinkedRangeKeyRef.current = null;
    savedMetricSheetKeyRef.current = null;
    setPerformanceResult({ key: linkedKey, status: 'loading' });
    setMetricSheetResult({ key: metricKey, status: 'loading' });
    if (linkedRangeAbortRef.current) linkedRangeAbortRef.current.abort();
    const controller = new AbortController();
    linkedRangeAbortRef.current = controller;

    const fallBackIndependentRange = () => {
      if (requestId !== linkedRangeRequestIdRef.current) return;
      if (timeRangeRef.current !== timeRange) return;
      const perfId = ++performanceRequestIdRef.current;
      fetchPortfolioPerformance('value', null, timeRange, apiQuery)
        .then((data) => {
          if (perfId !== performanceRequestIdRef.current) return;
          if (timeRangeRef.current !== timeRange) return;
          setPerformanceResult({ key: linkedKey, status: 'ready', data });
        })
        .catch((err) => {
          if (perfId !== performanceRequestIdRef.current) return;
          setPerformanceResult({
            key: linkedKey,
            status: 'error',
            error: err.message || 'Failed to load Value History',
          });
        });
      const metricId = ++metricSheetRequestIdRef.current;
      getPortfolioMetricSheet({ ...apiQuery, range: timeRange })
        .then((data) => {
          if (metricId !== metricSheetRequestIdRef.current) return;
          if (timeRangeRef.current !== timeRange) return;
          setMetricSheetResult({ key: metricKey, status: 'ready', data });
        })
        .catch((err) => {
          if (metricId !== metricSheetRequestIdRef.current) return;
          setMetricSheetResult({
            key: metricKey,
            status: 'error',
            error: err.message || 'Failed to load Metric Sheet',
          });
        });
    };

    fetchDashboardLinkedRange(apiQuery, timeRange, { signal: controller.signal })
      .then((data) => {
        if (requestId !== linkedRangeRequestIdRef.current) return;
        if (timeRangeRef.current !== timeRange) return;
        if (!linkedRangeMatchesSelection(data, apiQuery, timeRange)) {
          fallBackIndependentRange();
          return;
        }
        if (
          pairVersionRef.current != null
          && Number(data.version) !== Number(pairVersionRef.current)
        ) {
          fallBackIndependentRange();
          return;
        }
        savedLinkedRangeKeyRef.current = linkedKey;
        savedLinkedPerformanceRef.current = data.performance;
        savedLinkedBaseRef.current = {
          selectionKey: linkedKey,
          range: timeRange,
          version: data.version,
          format: data.payload_format,
          performance: data.performance,
        };
        setPerformanceResult({
          key: linkedKey,
          status: 'ready',
          data: data.performance,
        });
        const linkedMetric = savedLinkedMetricSheetPayload(data, apiQuery, timeRange);
        if (linkedMetric) {
          savedMetricSheetKeyRef.current = metricKey;
          setMetricSheetResult({ key: metricKey, status: 'ready', data: linkedMetric });
        } else {
          const metricId = ++metricSheetRequestIdRef.current;
          getPortfolioMetricSheet({ ...apiQuery, range: timeRange })
            .then((sheet) => {
              if (metricId !== metricSheetRequestIdRef.current) return;
              if (timeRangeRef.current !== timeRange) return;
              setMetricSheetResult({ key: metricKey, status: 'ready', data: sheet });
            })
            .catch((err) => {
              if (metricId !== metricSheetRequestIdRef.current) return;
              setMetricSheetResult({
                key: metricKey,
                status: 'error',
                error: err.message || 'Failed to load Metric Sheet',
              });
            });
        }
      })
      .catch((err) => {
        if (requestId !== linkedRangeRequestIdRef.current) return;
        if (err?.name === 'AbortError') return;
        fallBackIndependentRange();
      });

    return () => {
      controller.abort();
      if (linkedRangeAbortRef.current === controller) linkedRangeAbortRef.current = null;
    };
  }, [
    pairEligible,
    savedPairActive,
    apiQuery,
    metric,
    selectedBenchmark,
    timeRange,
  ]);

  useEffect(() => {
    if (
      !settingsLoaded
      || !apiQuery
      || !dashboardScopeReady
      || !allocationHistoryFetchReady
      || !allocationHistoryRequestKey
    ) {
      return;
    }
    if (
      pairEligible
      && pairHoldRef.current
      && allocationHistoryRange === 'ALL'
    ) {
      if (pairStatus !== 'hit') return;
      if (savedAllocationHistoryKeyRef.current === allocationHistoryRequestKey) return;
    }
    // Keep an already-settled panel for this key; do not refetch when the
    // lower-panel slot merely re-opens after an unrelated Metric Sheet key change.
    if (
      allocationHistoryResult?.key === allocationHistoryRequestKey
      && (allocationHistoryResult.status === 'loading'
        || allocationHistoryResult.status === 'ready'
        || allocationHistoryResult.status === 'error')
    ) {
      return;
    }
    const requestId = ++allocationHistoryRequestIdRef.current;
    const requestKey = allocationHistoryRequestKey;
    setAllocationHistoryResult({ key: requestKey, status: 'loading' });
    fetchAllocationHistory(allocationHistoryRange, apiQuery)
      .then((data) => {
        if (requestId !== allocationHistoryRequestIdRef.current) return;
        setAllocationHistoryResult({ key: requestKey, status: 'ready', data });
      })
      .catch((err) => {
        if (requestId !== allocationHistoryRequestIdRef.current) return;
        setAllocationHistoryResult({
          key: requestKey,
          status: 'error',
          error: err.message || 'Failed to load Allocation History',
        });
      });
  }, [
    settingsLoaded,
    apiQuery,
    dashboardScopeReady,
    allocationHistoryRange,
    allocationHistoryFetchReady,
    allocationHistoryRequestKey,
    allocationHistoryResult,
    pairEligible,
    pairStatus,
  ]);

  useEffect(() => {
    if (!settingsLoaded || !apiQuery || !dashboardScopeReady) return;
    if (pairEligible && pairHoldRef.current) {
      if (pairStatus !== 'hit') return;
      if (savedNetContributionsKeyRef.current === JSON.stringify(apiQuery)) return;
    }
    const requestId = ++netContributionsRequestIdRef.current;
    const requestKey = JSON.stringify(apiQuery);
    setNetContributionsResult({ key: requestKey, status: 'loading' });
    fetchNetContributions(apiQuery)
      .then((data) => {
        if (requestId !== netContributionsRequestIdRef.current) return;
        setNetContributionsResult({ key: requestKey, status: 'ready', data });
      })
      .catch(() => {
        if (requestId !== netContributionsRequestIdRef.current) return;
        setNetContributionsResult({ key: requestKey, status: 'error', data: null });
      });
  }, [settingsLoaded, apiQuery, dashboardScopeReady, pairEligible, pairStatus]);

  const chartMetricLabel =
    metric === 'value'
      ? 'Value History'
      : metric === 'cumulative_return'
        ? 'Cumulative Return %'
        : 'TWROR %';
  const isPercentMetric = metric !== 'value';
  const displaySummary = summaryMatchesScope ? summary : null;
  const displayCurrency =
    displaySummary?.display_currency
    || displaySummary?.base_currency
    || selectedDisplayCurrency
    || apiQuery?.display_currency
    || 'EUR';

  const performanceMatches = performanceResult?.key === performanceRequestKey;
  const seriesLoading = Boolean(
    performanceReadyForScope
    && (!performanceMatches || performanceResult?.status === 'loading')
  );
  const seriesError =
    performanceMatches && performanceResult?.status === 'error'
      ? (performanceResult.error || 'Failed to load Value History')
      : '';
  const performanceData =
    performanceMatches && performanceResult?.status === 'ready'
      ? performanceResult.data
      : null;
  const performanceCurrent = performanceData != null;

  const metricSheetMatches = metricSheetResult?.key === metricSheetRequestKey;
  const metricSheetLoading = Boolean(
    metricSheetFetchReady
    && (!metricSheetMatches || metricSheetResult?.status === 'loading')
  );
  const metricSheetError =
    metricSheetMatches && metricSheetResult?.status === 'error'
      ? (metricSheetResult.error || 'Failed to load Metric Sheet')
      : '';
  const metricSheetData =
    metricSheetMatches && metricSheetResult?.status === 'ready'
      ? metricSheetResult.data
      : null;
  const metricSheetCurrent = metricSheetData != null;

  const allocationHistoryMatches = allocationHistoryResult?.key === allocationHistoryRequestKey;
  // Keep showing a settled Allocation panel while B waits for the Metric Sheet slot.
  const allocationHistoryLoading = Boolean(
    allocationHistoryFetchReady
    && (!allocationHistoryMatches || allocationHistoryResult?.status === 'loading')
  );
  const allocationHistoryError =
    allocationHistoryMatches && allocationHistoryResult?.status === 'error'
      ? (allocationHistoryResult.error || 'Failed to load Allocation History')
      : '';
  const allocationHistory =
    allocationHistoryMatches && allocationHistoryResult?.status === 'ready'
      ? allocationHistoryResult.data
      : null;
  const allocationHistoryCurrent = allocationHistory != null;

  const netContributionsMatches = netContributionsResult?.key === scopeKey;
  const netContributions = !netContributionsMatches
    ? undefined
    : netContributionsResult.status === 'loading'
      ? undefined
      : netContributionsResult.status === 'ready'
        ? netContributionsResult.data
        : null;

  const reconciliationMatches = reconciliationResult?.key === scopeKey;
  const reconciliationReport =
    reconciliationMatches && reconciliationResult?.status === 'ready'
      ? reconciliationResult.data
      : null;
  const reviewMatches = transactionReview?.scopeKey === scopeKey;
  const reviewReady = Boolean(
    reviewMatches && (transactionReview?.status === 'ready' || transactionReview?.status === 'error')
  );
  const reviewComplete = Boolean(reviewMatches && transactionReview?.status === 'ready');
  const readinessScope = apiQuery?.portfolio_id != null ? `portfolio:${apiQuery.portfolio_id}` : 'all';
  const readinessCurrency = apiQuery?.display_currency || displayCurrency || '';
  const summaryProvenance = savedPairActive && summaryMatchesScope ? 'saved' : (displaySummary ? 'independent' : '');
  const performanceProvenance = savedPairActive && performanceCurrent && (
    (timeRange === '1Y' && savedPairKeyRef.current)
    || savedLinkedRangeKeyRef.current === performanceRequestKey
  )
    ? 'saved'
    : (performanceCurrent ? 'independent' : '');
  const metricProvenance = metricSheetCurrent
    ? (savedMetricSheetKeyRef.current === metricSheetRequestKey ? 'saved' : 'independent')
    : '';
  const allocationProvenance = allocationHistoryCurrent
    ? (savedAllocationHistoryKeyRef.current === allocationHistoryRequestKey ? 'saved' : 'independent')
    : '';
  const netProvenance = netContributionsMatches && netContributionsResult?.status === 'ready'
    ? (savedNetContributionsKeyRef.current === scopeKey ? 'saved' : 'independent')
    : '';
  const reconProvenance = reconciliationReport
    ? (savedReconciliationKeyRef.current === scopeKey ? 'saved' : 'independent')
    : '';
  const reviewProvenance = reviewComplete
    ? (savedTransactionReviewKeyRef.current === scopeKey ? 'saved' : 'independent')
    : '';

  const chartConfig = useMemo(
    () =>
      buildDashboardPerformanceChartConfig(performanceCurrent ? performanceData : null, {
        metric,
        chartMetricLabel,
        displayCurrency,
      }),
    [performanceCurrent, performanceData, metric, chartMetricLabel, displayCurrency]
  );

  const { chartData, lines, comparisonWarnings } = chartConfig;

  const portfolioTotalsBarData = useMemo(() => {
    if (!displaySummary) return [];
    return [
      {
        label: 'Portfolio',
        invested: Number(displaySummary.total_invested) || 0,
        current: Number(displaySummary.current_value) || 0,
      },
    ];
  }, [displaySummary]);

  const allocationChartData = useMemo(() => {
    const buckets = displaySummary?.allocation_buckets?.buckets;
    if (!Array.isArray(buckets)) return [];
    return buckets.filter((b) => b.value == null || Number(b.value) > 0);
  }, [displaySummary]);

  const allocationTotal = useMemo(
    () => allocationChartData.reduce((sum, b) => sum + (Number(b.value) || 0), 0),
    [allocationChartData]
  );

  const currentBarFill = displaySummary
    ? getComparisonBarFill(displaySummary.unrealized_pl ?? 0, 0)
    : getComparisonBarFill(0, 0);

  const portfolioHealthItems = useMemo(
    () =>
      buildPortfolioHealthItems({
        summary: displaySummary,
        comparisonWarnings,
        metricSheetWarnings: metricSheetCurrent ? metricSheetData?.warnings || [] : [],
        reconciliationStatus: reconciliationReport?.status,
        transactionReview:
          transactionReview?.scopeKey === scopeKey ? transactionReview : null,
      }),
    [
      displaySummary,
      comparisonWarnings,
      metricSheetCurrent,
      metricSheetData,
      reconciliationReport,
      transactionReview,
      scopeKey,
    ]
  );

  const overviewPending =
    !settingsLoaded
    || !dashboardScopeReady
    || (Boolean(scopeKey) && !summaryMatchesScope && !overviewFailed);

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

  const unrealizedAmount = displaySummary ? Number(displaySummary.unrealized_pl) : null;
  const unrealizedSign =
    !displaySummary || displaySummary.unrealized_pl == null
      ? ''
      : unrealizedAmount < 0
        ? '−'
        : unrealizedAmount > 0
          ? '+'
          : '';
  const investedCurrentLabel =
    !displaySummary || displaySummary.unrealized_pl == null
      ? 'Unrealized P/L —'
      : `Unrealized P/L ${unrealizedSign}${formatCurrency(Math.abs(unrealizedAmount), displayCurrency)}`;

  const headerSubtitle = [
    selectedPortfolioName || 'All Portfolios',
    overviewPending
      ? (selectedDisplayCurrency || apiQuery?.display_currency || '…')
      : displayCurrency,
    'Cached prices, NAVs, benchmarks, and FX',
  ].join(' · ');

  const rangeOptions = RANGE_OPTIONS.map((r) => ({ value: r, label: r }));

  const metricSheetSubtitle = metricSheetCurrent && metricSheetData?.range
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
    !seriesLoading && chartData.length > 0 && !seriesError;
  const reducedMotion = prefersReducedMotion();
  const patchMotion = savedPatchMotion({
    delivery: chartDelivery,
    operations: chartPatchOpsRef.current,
    reducedMotion,
  });
  const chartAnimationProps = getChartAnimationProps({
    active: chartAnimate && patchMotion.animateSeries,
  });
  const patchCueDates = new Set(patchMotion.cue ? patchMotion.changedDates : []);
  const patchCueDot = (props) => {
    const day = props?.payload?.date;
    if (!patchCueDates.has(day)) return null;
    return (
      <circle
        cx={props.cx}
        cy={props.cy}
        r={3.5}
        fill={props.stroke}
        data-dashboard-changed-point={day}
      />
    );
  };

  const formatChartReadoutValue = (val) => {
    if (val == null || !Number.isFinite(Number(val))) return '—';
    if (isPercentMetric) return `${Number(val).toFixed(2)}%`;
    return formatCurrency(val, displayCurrency);
  };

  const pendingStatusMessage = settingsError
    ? settingsError
    : !settingsLoaded
      ? 'Loading display settings…'
      : !dashboardScopeReady
        ? 'Loading dashboard default…'
        : 'Loading portfolio overview…';

  if (settingsError) {
    return (
      <div className="dashboard">
        <ErrorState title="Error loading settings" message={settingsError} />
      </div>
    );
  }

  if (dashboardScopeError) {
    return (
      <div className="dashboard">
        <ErrorState title="Error loading portfolios" message={dashboardScopeError} />
      </div>
    );
  }

  return (
    <div className="dashboard">
      <header className="dashboard-hero" id="dashboard-overview">
        <PageHeader
          eyebrow="Whole wealth overview"
          title="Portfolio Overview"
          subtitle={headerSubtitle}
        />
        <div
          className="dashboard-hero__value"
          aria-label="Current portfolio value"
          aria-busy={overviewPending || undefined}
          {...dashboardReadinessAttrs({
            ready: Boolean(displaySummary) && !overviewPending,
            provenance: summaryProvenance,
            freshness: savedPairActive ? pairFreshness : (displaySummary ? 'current' : ''),
            version: savedPairActive ? pairVersion : null,
            scope: readinessScope,
            currency: readinessCurrency,
          })}
        >
          <span className="dashboard-hero__value-label">
            <MetricLabel name="Current Value" />
          </span>
          <div className="dashboard-hero__value-amount">
            {displaySummary ? (
              <CurrencyValue value={displaySummary.current_value} currency={displayCurrency} />
            ) : (
              <PlaceholderValue label="Current value pending" />
            )}
          </div>
          {savedPairActive && pairEligible ? (
            <p className="dashboard-saved-pair-note" role="status">
              {savedPairStatusLabel(pairFreshness)}
            </p>
          ) : null}
          <p className="dashboard-hero__value-note">
            {overviewPending
              ? pendingStatusMessage
              : displaySummary?.market_data_last_sync_at
                ? `Market data refreshed on ${new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }).format(new Date(displaySummary.market_data_last_sync_at))}`
                : overviewFailed
                  ? 'Overview unavailable'
                  : 'Market data refresh time unavailable'}
          </p>
        </div>
      </header>

      {overviewFailed ? (
        <ErrorState title="Error loading dashboard" message={error} />
      ) : null}

      {overviewPending ? (
        <div className="dashboard-overview-status" role="status" aria-live="polite">
          {pendingStatusMessage}
        </div>
      ) : null}

      {displaySummary ? (
        <PendingValuationNotice report={displaySummary.pending_valuation} currency={displayCurrency} />
      ) : null}

      <nav className="dashboard-section-nav" aria-label="Dashboard section navigation">
        {DASHBOARD_SECTION_NAV.map((item) => (
          <a key={item.href} className="dashboard-section-nav__link" href={item.href}>
            {item.label}
          </a>
        ))}
      </nav>

      <div
        className="dashboard-kpi-strip"
        data-testid="dashboard-kpi-strip"
        aria-busy={overviewPending || undefined}
        {...dashboardReadinessAttrs({
          ready: netContributions !== undefined,
          provenance: netProvenance,
          freshness: netProvenance === 'saved' ? pairFreshness : (netProvenance ? 'current' : ''),
          version: netProvenance === 'saved' ? pairVersion : null,
          scope: readinessScope,
          currency: readinessCurrency,
        })}
      >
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
            netContributions === undefined ? (
              <PlaceholderValue label="Net contributions pending" />
            ) : (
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
          variant={displaySummary ? kpiVariantFromTone(plTone(displaySummary.total_pl)) : 'neutral'}
          value={
            displaySummary ? (
              <CurrencyValue
                value={displaySummary.total_pl}
                currency={displayCurrency}
                tone={plTone(displaySummary.total_pl)}
                showSign
              />
            ) : (
              <PlaceholderValue label="Total P/L pending" />
            )
          }
        />
        <KpiCard
          label={<MetricLabel name="Realized P/L" />}
          variant={displaySummary ? kpiVariantFromTone(plTone(displaySummary.realized_pl)) : 'neutral'}
          value={
            displaySummary ? (
              <CurrencyValue
                value={displaySummary.realized_pl}
                currency={displayCurrency}
                tone={plTone(displaySummary.realized_pl)}
                showSign
              />
            ) : (
              <PlaceholderValue label="Realized P/L pending" />
            )
          }
        />
        <KpiCard
          label={<MetricLabel name="Unrealized P/L" />}
          variant={displaySummary ? kpiVariantFromTone(plTone(displaySummary.unrealized_pl)) : 'neutral'}
          value={
            displaySummary ? (
              <CurrencyValue
                value={displaySummary.unrealized_pl}
                currency={displayCurrency}
                tone={plTone(displaySummary.unrealized_pl)}
                showSign
              />
            ) : (
              <PlaceholderValue label="Unrealized P/L pending" />
            )
          }
        />
        <KpiCard
          label={<MetricLabel name="XIRR" />}
          variant={displaySummary ? kpiVariantFromTone(plTone(displaySummary.xirr)) : 'neutral'}
          value={
            displaySummary ? (
              <PercentValue value={displaySummary.xirr} tone={plTone(displaySummary.xirr)} showSign />
            ) : (
              <PlaceholderValue label="XIRR pending" />
            )
          }
        />
      </div>

      {displaySummary ? (
        <RealizedBreakdown breakdown={displaySummary.realized_breakdown} currency={displayCurrency} />
      ) : null}

      {displaySummary?.fx_status === 'fx_unavailable' ? (
        <WarningBanner
          severity="warning"
          message="FX unavailable for one or more dates."
          className="dashboard-banner"
        />
      ) : null}

      {displaySummary?.nav_provisional ? (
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
          value={
            displaySummary ? (
              <CurrencyValue value={displaySummary.total_invested} currency={displayCurrency} />
            ) : (
              <PlaceholderValue label="Total invested pending" />
            )
          }
        />
        {displaySummary ? (
          <PortfolioCashAccounts accounts={displaySummary.cash_accounts} />
        ) : (
          <div className="dashboard-deferred-placeholder" aria-hidden="true" />
        )}
      </section>

      <div className="dashboard-top-fold">
        <div
          className="dashboard-performance-column"
          id="dashboard-performance"
          {...dashboardReadinessAttrs({
            ready: performanceCurrent,
            provenance: performanceProvenance,
            freshness: performanceProvenance === 'saved' ? pairFreshness : (performanceProvenance ? 'current' : ''),
            version: performanceProvenance === 'saved' ? pairVersion : null,
            scope: readinessScope,
            currency: readinessCurrency,
          })}
          data-dashboard-delivery={chartDelivery}
          data-dashboard-animation={chartAnimationProps.isAnimationActive ? 'on' : 'off'}
          data-dashboard-changed-cue={patchMotion.cue ? 'on' : 'off'}
        >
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
            {metric === 'value' && displaySummary?.has_fixed_deposits ? (
              <WarningBanner
                severity="info"
                message="Value chart and return metrics include Fixed Deposits and included Bank Cash where applicable."
                className="dashboard-banner dashboard-banner--inline"
              />
            ) : null}
            {seriesError ? (
              <ErrorState title="Value History unavailable" message={seriesError} />
            ) : null}
            {!seriesError && latestChartValue != null ? (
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
            {!seriesError ? (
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
                        dot={patchMotion.cue && ln.role === CHART_SERIES_ROLES.portfolio ? patchCueDot : false}
                        activeDot={getChartActiveDotProps(ln.role)}
                        connectNulls={false}
                        {...chartAnimationProps}
                      />
                    );
                  })}
                </LineChart>
              </ResponsiveContainer>
            ) : null}
            {!seriesError && !seriesLoading && performanceReadyForScope && chartData.length === 0 ? (
              <ChartEmptyState
                title="No performance data for this portfolio."
                className="dashboard-chart-empty"
              />
            ) : null}
            {!performanceReadyForScope && !seriesError ? (
              <div className="dashboard-chart-pending" role="status" aria-live="polite">
                {metric !== 'value' && overviewPending
                  ? 'Waiting for overview…'
                  : 'Value History not started'}
              </div>
            ) : null}
          </ChartFrame>
        </div>

        <aside className="dashboard-side-rail" aria-label="Dashboard supporting insights">
          <div id="dashboard-allocation">
          <DashboardAllocationPreview
            buckets={allocationChartData}
            currency={displaySummary?.allocation_buckets?.currency || displayCurrency}
            total={allocationTotal}
          />
          </div>
          <div
            id="dashboard-health"
            {...dashboardReadinessAttrs({
              ready: Boolean(reconciliationReport) && reviewComplete,
              provenance: reconProvenance && reviewProvenance
                ? (reconProvenance === 'saved' && reviewProvenance === 'saved' ? 'saved' : 'independent')
                : '',
              freshness: reconProvenance === 'saved' && reviewProvenance === 'saved'
                ? pairFreshness
                : ((reconProvenance && reviewProvenance) ? 'current' : ''),
              version: reconProvenance === 'saved' && reviewProvenance === 'saved' ? pairVersion : null,
              scope: readinessScope,
              currency: readinessCurrency,
            })}
            data-health-coverage={reconciliationReport ? 'ready' : 'pending'}
            data-health-review={reviewComplete ? 'ready' : 'pending'}
          >
          <DashboardPortfolioHealth items={portfolioHealthItems} />
          </div>
        </aside>
      </div>

      <section className="dashboard-lower-scroll" aria-label="Dashboard analytics">
        <SectionHeader
          title="Operating View"
          subtitle="Metric Sheet, allocation context, and portfolio totals. Default data starts without scrolling."
          className="dashboard-lower-scroll__header"
        />

        <div
          className="dashboard-deferred-panel"
          data-testid="dashboard-metric-sheet-anchor"
          {...dashboardReadinessAttrs({
            ready: metricSheetCurrent,
            provenance: metricProvenance,
            freshness: metricProvenance === 'saved' ? pairFreshness : (metricProvenance ? 'current' : ''),
            version: metricProvenance === 'saved' ? pairVersion : null,
            scope: readinessScope,
            currency: readinessCurrency,
          })}
        >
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
            ) : metricSheetCurrent ? (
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
            ) : metricSheetFetchReady ? (
              <EmptyState title="Metric Sheet has no data for this selection." />
            ) : (
              <LoadingState message="Loading Metric Sheet…" variant="skeleton" />
            )}
          </MetricSheetSection>
        </div>

        <ChartFrame
          title="Invested vs Current"
          subtitle="Portfolio totals comparison"
          density="compact"
          compact
          className="dashboard-invested-current"
          panelClassName="dashboard-chart-panel dashboard-chart-panel--compact"
        >
          {displaySummary ? (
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
          ) : (
            <div className="dashboard-deferred-placeholder" role="status">
              Waiting for overview…
            </div>
          )}
        </ChartFrame>

        <div
          className="dashboard-deferred-panel"
          data-testid="dashboard-allocation-history-anchor"
          {...dashboardReadinessAttrs({
            ready: allocationHistoryCurrent,
            provenance: allocationProvenance,
            freshness: allocationProvenance === 'saved' ? pairFreshness : (allocationProvenance ? 'current' : ''),
            version: allocationProvenance === 'saved' ? pairVersion : null,
            scope: readinessScope,
            currency: readinessCurrency,
          })}
        >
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
              <>
                {allocationHistoryError ? (
                  <WarningBanner severity="warning" message={allocationHistoryError} />
                ) : null}
                {allocationHistoryCurrent
                  ? allocationHistory?.warnings?.map((w) => (
                      <WarningBanner key={w} severity="warning" message={w} />
                    ))
                  : null}
              </>
            }
          >
            {allocationHistoryError ? (
              <ErrorState title="Allocation History unavailable" message={allocationHistoryError} />
            ) : (
              <DashboardAllocationHistoryChart
                allocationHistory={allocationHistoryCurrent ? allocationHistory : null}
                loading={
                  allocationHistoryLoading
                  || (!allocationHistoryCurrent
                    && !allocationHistoryError
                    && !allocationHistoryFetchReady)
                }
                axisDateFormatter={axisDateFormatter}
              />
            )}
          </ChartFrame>
        </div>
      </section>

    </div>
  );
}
