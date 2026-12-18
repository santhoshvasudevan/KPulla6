/**
 * Dashboard default-fetch scheduling candidates (#151 / #151 fix-1).
 *
 * A — start Summary, Value History, Metric Sheet, and Allocation History as soon
 *     as settings/scope are ready (all immediate).
 * B — start Summary and Value History first; after that primary wave, run lower
 *     panels with one shared slot: Metric Sheet first, then Allocation History
 *     only when that slot frees on Metric Sheet success, genuine empty, or
 *     failure for the *current* Metric Sheet request key. Never waits for
 *     Summary completion/success, scroll, or an arbitrary wall-clock delay.
 *
 * Build-time diagnostic: VITE_DASHBOARD_DEFAULT_FETCH_CANDIDATE=A|B.
 * Tentative review-only default is A until hosted comparison chooses a winner.
 */

export const DASHBOARD_DEFAULT_FETCH_CANDIDATE_A = 'A';
export const DASHBOARD_DEFAULT_FETCH_CANDIDATE_B = 'B';

let testOverride = null;

/**
 * @returns {'A' | 'B'}
 */
export function getDashboardDefaultFetchCandidate() {
  if (testOverride === DASHBOARD_DEFAULT_FETCH_CANDIDATE_A
    || testOverride === DASHBOARD_DEFAULT_FETCH_CANDIDATE_B) {
    return testOverride;
  }
  const raw = import.meta.env?.VITE_DASHBOARD_DEFAULT_FETCH_CANDIDATE;
  if (raw === DASHBOARD_DEFAULT_FETCH_CANDIDATE_B || raw === 'b') {
    return DASHBOARD_DEFAULT_FETCH_CANDIDATE_B;
  }
  return DASHBOARD_DEFAULT_FETCH_CANDIDATE_A;
}

/** Test-only override; pass null to clear. */
export function __setDashboardDefaultFetchCandidateForTests(value) {
  testOverride = value == null ? null : value;
}

/**
 * Metric Sheet settled for its current request key (success, empty, or error).
 * Stale results for another key do not count.
 *
 * @param {{ key?: string, status?: string } | null | undefined} metricSheetResult
 * @param {string | null} metricSheetRequestKey
 */
export function metricSheetSlotSettled(metricSheetResult, metricSheetRequestKey) {
  if (!metricSheetRequestKey || !metricSheetResult) return false;
  if (metricSheetResult.key !== metricSheetRequestKey) return false;
  return metricSheetResult.status === 'ready' || metricSheetResult.status === 'error';
}

/**
 * Whether Metric Sheet may start for the current scope.
 *
 * @param {{
 *   candidate?: 'A' | 'B',
 *   settingsAndScopeReady: boolean,
 *   primaryWaveStarted?: boolean,
 * }} args
 */
export function metricSheetDefaultFetchAllowed({
  candidate = getDashboardDefaultFetchCandidate(),
  settingsAndScopeReady,
  primaryWaveStarted = false,
}) {
  if (!settingsAndScopeReady) return false;
  if (candidate === DASHBOARD_DEFAULT_FETCH_CANDIDATE_A) return true;
  return Boolean(primaryWaveStarted);
}

/**
 * Whether Allocation History may start for the current scope.
 * Candidate B requires the single lower-panel slot to be free after Metric Sheet
 * settlement for the current Metric Sheet key.
 *
 * @param {{
 *   candidate?: 'A' | 'B',
 *   settingsAndScopeReady: boolean,
 *   primaryWaveStarted?: boolean,
 *   metricSheetResult?: { key?: string, status?: string } | null,
 *   metricSheetRequestKey?: string | null,
 * }} args
 */
export function allocationHistoryDefaultFetchAllowed({
  candidate = getDashboardDefaultFetchCandidate(),
  settingsAndScopeReady,
  primaryWaveStarted = false,
  metricSheetResult = null,
  metricSheetRequestKey = null,
}) {
  if (!settingsAndScopeReady) return false;
  if (candidate === DASHBOARD_DEFAULT_FETCH_CANDIDATE_A) return true;
  if (!primaryWaveStarted) return false;
  return metricSheetSlotSettled(metricSheetResult, metricSheetRequestKey);
}

/**
 * @deprecated Prefer metricSheetDefaultFetchAllowed / allocationHistoryDefaultFetchAllowed.
 * Kept for older call sites: under B this only means the Metric Sheet wave may start.
 */
export function secondaryDefaultFetchesAllowed(args) {
  return metricSheetDefaultFetchAllowed(args);
}
