/**
 * Saved Dashboard valuation pair (#167). Off unless the production/dev build
 * sets VITE_SAVED_DASHBOARD_PAIR. Tests may override without source edits.
 */

let testOverride = null;

export function savedDashboardPairEnabled() {
  if (testOverride === true || testOverride === false) return testOverride;
  const raw = String(import.meta.env?.VITE_SAVED_DASHBOARD_PAIR || '')
    .trim()
    .toLowerCase();
  return raw === '1' || raw === 'true' || raw === 'yes' || raw === 'on';
}

export function __setSavedDashboardPairEnabledForTests(value) {
  testOverride = value == null ? null : Boolean(value);
}
