import { Link } from 'react-router-dom';
import { AppCard, StatusBadge } from '../ui';
import { CONTRIBUTION_COVERAGE_REVIEW_PATH } from './ContributionCoverageReviewSection';
import { TRANSACTION_REVIEW_PATH } from './TransactionReviewSection';

const STATUS_LABELS = {
  success: 'Good',
  warning: 'Review',
  info: 'Info',
  neutral: 'Current',
};

/** Build review-queue rows from backend warnings/status fields only. */
export function buildPortfolioHealthItems({
  summary,
  comparisonWarnings = [],
  metricSheetWarnings = [],
  reconciliationStatus = null,
  transactionReview = null,
}) {
  const items = [];

  if (reconciliationStatus === 'needs_review') {
    items.push({
      id: 'contribution-coverage',
      label: 'Contribution coverage — Needs review',
      status: 'warning',
      detail: 'Open the contribution coverage review on Transactions.',
      href: CONTRIBUTION_COVERAGE_REVIEW_PATH,
    });
  }

  if (transactionReview?.status === 'ready' && transactionReview.count > 0) {
    const count = transactionReview.count;
    items.push({
      id: 'transaction-review',
      label: count === 1
        ? '1 transaction requires review'
        : `${count} transactions require review`,
      status: 'warning',
      detail: 'Open the transaction review list. Contribution coverage stays separate.',
      href: TRANSACTION_REVIEW_PATH,
    });
  } else if (transactionReview?.status === 'error') {
    items.push({
      id: 'transaction-review-unavailable',
      label: 'Transaction review',
      status: 'warning',
      detail: 'Transaction review could not be loaded.',
    });
  }

  if (summary?.fx_status === 'fx_unavailable') {
    items.push({
      id: 'fx-status',
      label: 'FX availability',
      status: 'warning',
      detail: 'FX unavailable for one or more dates.',
    });
  }

  if (summary?.nav_provisional) {
    items.push({
      id: 'provisional-nav',
      label: 'Provisional NAV',
      status: 'warning',
      detail: 'Current value uses unverified provisional mutual fund NAVs until cached provider NAVs are available.',
    });
  }

  const cashAllocation = summary?.allocation_buckets?.cash_allocation;
  if (cashAllocation?.status && cashAllocation.status !== 'ok') {
    const messages = Array.isArray(cashAllocation.warnings) && cashAllocation.warnings.length
      ? cashAllocation.warnings
      : [`Cash allocation unavailable (${cashAllocation.unavailable_reason || cashAllocation.status}).`];
    messages.forEach((detail, index) => {
      if (items.some((item) => item.detail === detail)) return;
      items.push({
        id: `cash-allocation-${index}`,
        label: 'Cash allocation',
        status: 'warning',
        detail,
      });
    });
  }

  const missingPriceHoldings = (summary?.holdings || []).filter(
    (holding) => holding?.price_status === 'price_missing' || holding?.nav_status === 'nav_missing',
  );
  const alreadyMentionsMissingValuation = items.some((item) => (
    /missing price|nav missing|cannot be valued|price_missing|nav_missing/i.test(`${item.label} ${item.detail}`)
  ));
  if (missingPriceHoldings.length && !alreadyMentionsMissingValuation) {
    items.push({
      id: 'missing-prices',
      label: 'Missing prices',
      status: 'warning',
      detail: missingPriceHoldings.length === 1
        ? 'Cached price or NAV is missing for 1 holding.'
        : `Cached prices or NAVs are missing for ${missingPriceHoldings.length} holdings.`,
    });
  } else if (summary?.allocation_buckets?.incomplete && !alreadyMentionsMissingValuation) {
    items.push({
      id: 'incomplete-valuation',
      label: 'Missing prices',
      status: 'warning',
      detail: 'One or more holdings cannot be valued from cached prices or NAVs.',
    });
  }

  if (summary?.has_fixed_deposits) {
    items.push({
      id: 'fixed-deposits',
      label: 'Fixed deposits',
      status: 'info',
      detail: 'Value and return metrics include Fixed Deposits where applicable.',
    });
  }

  if (summary?.cash_summary?.total_display_value > 0) {
    items.push({
      id: 'cash-included',
      label: 'Cash included',
      status: 'success',
      detail: 'Portfolio value includes ledger cash balances from the API.',
    });
  }

  (summary?.warnings || []).forEach((warning, index) => {
    items.push({
      id: `summary-warning-${index}`,
      label: 'Portfolio review',
      status: 'warning',
      detail: warning,
    });
  });

  comparisonWarnings.forEach((warning, index) => {
    items.push({
      id: `performance-warning-${index}`,
      label: 'Performance data',
      status: 'warning',
      detail: warning,
    });
  });

  metricSheetWarnings.forEach((warning, index) => {
    items.push({
      id: `metric-sheet-warning-${index}`,
      label: 'Metric Sheet',
      status: 'warning',
      detail: warning,
    });
  });

  if (!items.length) {
    items.push({
      id: 'data-cache',
      label: 'Data cache',
      status: 'success',
      detail: 'No active warnings for the current portfolio scope.',
    });
  }

  return items;
}

export default function DashboardPortfolioHealth({ items }) {
  return (
    <AppCard
      title="Portfolio Health"
      subtitle="Review queue"
      compact
      className="dashboard-health-card"
    >
      <ul
        className="dashboard-health-list"
        aria-label="Portfolio health checks"
        data-item-count={items.length}
      >
        {items.map((item) => (
          <li key={item.id} className="dashboard-health-list__item">
            <div className="dashboard-health-list__header">
              {item.href ? (
                <Link to={item.href} className="dashboard-health-list__label">
                  {item.label}
                </Link>
              ) : (
                <strong className="dashboard-health-list__label">{item.label}</strong>
              )}
              <StatusBadge
                status={item.status}
                label={STATUS_LABELS[item.status] || item.status}
                className="dashboard-health-list__badge"
              />
            </div>
            <p className="dashboard-health-list__detail">{item.detail}</p>
          </li>
        ))}
      </ul>
    </AppCard>
  );
}
