import { AppCard } from '../ui';
import { formatCurrency } from '../../utils/formatters';
import { getSeriesColor } from '../charts/chartTheme';

function bucketShareLabel(bucket, total) {
  const supplied = bucket?.percentage;
  if (supplied != null && supplied !== '' && Number.isFinite(Number(supplied))) {
    return `${Number(supplied).toFixed(1)}%`;
  }
  if (bucket?.value == null || !(total > 0) || !Number.isFinite(Number(bucket.value))) return '—';
  return `${((Number(bucket.value) / total) * 100).toFixed(1)}%`;
}

function bucketBarWidth(bucket, total) {
  const supplied = bucket?.percentage;
  if (supplied != null && supplied !== '' && Number.isFinite(Number(supplied))) {
    return `${Number(supplied)}%`;
  }
  if (bucket?.value == null || !(total > 0) || !Number.isFinite(Number(bucket.value))) return '0%';
  return `${(Number(bucket.value) / total) * 100}%`;
}

export default function DashboardAllocationPreview({
  buckets = [],
  currency = 'EUR',
  total = 0,
}) {
  if (!buckets.length || total <= 0) {
    return (
      <AppCard
        title="Allocation Preview"
        subtitle="Current mix"
        compact
        className="dashboard-allocation-card"
      >
        <p className="dashboard-allocation-empty">
          Allocation preview unavailable until backend allocation buckets are present.
        </p>
      </AppCard>
    );
  }

  return (
    <AppCard
      title="Allocation Preview"
      subtitle="Current mix"
      compact
      className="dashboard-allocation-card"
    >
      <div className="dashboard-allocation-bar" data-testid="allocation-preview-bar" aria-hidden="true">
        {buckets.map((bucket, index) => (
          <span
            key={bucket.label}
            className="dashboard-allocation-bar__segment"
            style={{
              width: bucketBarWidth(bucket, total),
              backgroundColor: getSeriesColor(index),
            }}
          />
        ))}
      </div>
      <dl className="dashboard-allocation-rows">
        {buckets.map((bucket) => (
          <div key={bucket.label} className="dashboard-allocation-row">
            <dt>{bucket.label}</dt>
            <dd>
              <span className="dashboard-allocation-row__value">
                {bucket.value == null || !Number.isFinite(Number(bucket.value))
                  ? 'Unavailable'
                  : formatCurrency(Number(bucket.value), bucket.currency || currency)}
                {bucket.estimated ? ' Estimated' : ''}
              </span>
              {bucket.native_value != null && bucket.native_currency ? (
                <span className="dashboard-allocation-row__native">
                  {formatCurrency(Number(bucket.native_value), bucket.native_currency)}
                </span>
              ) : null}
              <span className="dashboard-allocation-row__weight">
                {bucketShareLabel(bucket, total)}
              </span>
            </dd>
          </div>
        ))}
      </dl>
    </AppCard>
  );
}
