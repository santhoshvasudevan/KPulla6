import { useEffect, useState } from 'react';
import {
  DASHBOARD_DEFAULT_FETCH_CANDIDATE_A,
  getDashboardDefaultFetchCandidate,
  allocationHistoryDefaultFetchAllowed,
  metricSheetDefaultFetchAllowed,
} from './dashboardDefaultFetchSchedule';

/**
 * Gates for default Metric Sheet / Allocation History fetches (#151 fix-1).
 *
 * Candidate A: both true as soon as settings/scope are ready.
 * Candidate B: Metric Sheet after a primary-wave microtask; Allocation History
 * only when the single lower-panel slot frees on current-key Metric Sheet
 * settlement (ready/empty/error). Independent of Summary completion.
 *
 * @param {boolean} settingsAndScopeReady
 * @param {{
 *   metricSheetRequestKey?: string | null,
 *   metricSheetResult?: { key?: string, status?: string } | null,
 * }} [panelState]
 * @returns {{ metricSheetFetchReady: boolean, allocationHistoryFetchReady: boolean }}
 */
export function useDashboardSecondaryDefaultFetchReady(
  settingsAndScopeReady,
  {
    metricSheetRequestKey = null,
    metricSheetResult = null,
  } = {},
) {
  const candidate = getDashboardDefaultFetchCandidate();
  const [primaryWaveStarted, setPrimaryWaveStarted] = useState(false);

  useEffect(() => {
    if (!settingsAndScopeReady) {
      setPrimaryWaveStarted(false);
      return undefined;
    }
    if (candidate === DASHBOARD_DEFAULT_FETCH_CANDIDATE_A) {
      setPrimaryWaveStarted(false);
      return undefined;
    }
    let cancelled = false;
    queueMicrotask(() => {
      if (!cancelled) setPrimaryWaveStarted(true);
    });
    return () => {
      cancelled = true;
    };
  }, [settingsAndScopeReady, candidate]);

  const metricSheetFetchReady = metricSheetDefaultFetchAllowed({
    candidate,
    settingsAndScopeReady,
    primaryWaveStarted,
  });
  const allocationHistoryFetchReady = allocationHistoryDefaultFetchAllowed({
    candidate,
    settingsAndScopeReady,
    primaryWaveStarted,
    metricSheetResult,
    metricSheetRequestKey,
  });

  return { metricSheetFetchReady, allocationHistoryFetchReady };
}
