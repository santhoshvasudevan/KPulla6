import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { fetchReconciliationReport } from '../../api';
import { usePortfolio } from '../../portfolioContext';
import DashboardReconciliationPanel from './DashboardReconciliationPanel';

export const CONTRIBUTION_COVERAGE_REVIEW_ID = 'contribution-coverage-review';
export const CONTRIBUTION_COVERAGE_REVIEW_HASH = `#${CONTRIBUTION_COVERAGE_REVIEW_ID}`;
export const LEGACY_CONTRIBUTION_COVERAGE_REVIEW_HASH = '#dashboard-reconciliation';
export const CONTRIBUTION_COVERAGE_REVIEW_PATH = `/transactions${CONTRIBUTION_COVERAGE_REVIEW_HASH}`;

export function LegacyContributionReviewRedirect() {
  const location = useLocation();
  const navigate = useNavigate();

  useEffect(() => {
    if (location.hash !== LEGACY_CONTRIBUTION_COVERAGE_REVIEW_HASH) return;
    if (!/\/dashboard$/.test(location.pathname)) return;
    navigate(
      {
        pathname: location.pathname.replace(/\/dashboard$/, '/transactions'),
        hash: CONTRIBUTION_COVERAGE_REVIEW_HASH,
      },
      { replace: true },
    );
  }, [location.hash, location.pathname, navigate]);

  return null;
}

function scopeKeyFor(query) {
  return JSON.stringify(query || null);
}

export default function ContributionCoverageReviewSection() {
  const { apiQuery, settingsLoaded, portfolios } = usePortfolio();
  const location = useLocation();
  const [loaded, setLoaded] = useState(null);
  const requestIdRef = useRef(0);
  const scopeKey = scopeKeyFor(settingsLoaded ? apiQuery : null);
  const report = loaded?.scopeKey === scopeKey ? loaded.report : null;

  useEffect(() => {
    if (!settingsLoaded || !apiQuery) return undefined;
    const requestId = ++requestIdRef.current;
    const requestScopeKey = scopeKeyFor(apiQuery);
    const query = apiQuery;
    let cancelled = false;
    fetchReconciliationReport(query)
      .then((data) => {
        if (cancelled || requestId !== requestIdRef.current) return;
        setLoaded({ scopeKey: requestScopeKey, report: data });
      })
      .catch(() => {
        if (cancelled || requestId !== requestIdRef.current) return;
        setLoaded({ scopeKey: requestScopeKey, report: null });
      });
    return () => {
      cancelled = true;
    };
  }, [settingsLoaded, apiQuery]);

  useEffect(() => {
    if (!report) return;
    if (
      location.hash !== CONTRIBUTION_COVERAGE_REVIEW_HASH
      && location.hash !== LEGACY_CONTRIBUTION_COVERAGE_REVIEW_HASH
    ) {
      return;
    }
    const target = document.getElementById(CONTRIBUTION_COVERAGE_REVIEW_ID);
    if (typeof target?.scrollIntoView === 'function') {
      target.scrollIntoView({ block: 'start' });
    }
  }, [location.hash, report]);

  return (
    <DashboardReconciliationPanel
      report={report}
      apiQuery={report ? apiQuery : null}
      portfolios={portfolios}
      onChanged={async () => {
        const requestId = ++requestIdRef.current;
        const requestScopeKey = scopeKeyFor(apiQuery);
        const query = apiQuery;
        const data = await fetchReconciliationReport(query);
        if (requestId !== requestIdRef.current) return;
        setLoaded({ scopeKey: requestScopeKey, report: data });
      }}
    />
  );
}
