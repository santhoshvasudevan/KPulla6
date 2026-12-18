import { afterEach, describe, expect, it } from 'vitest';
import {
  DASHBOARD_DEFAULT_FETCH_CANDIDATE_A,
  DASHBOARD_DEFAULT_FETCH_CANDIDATE_B,
  __setDashboardDefaultFetchCandidateForTests,
  allocationHistoryDefaultFetchAllowed,
  getDashboardDefaultFetchCandidate,
  metricSheetDefaultFetchAllowed,
  metricSheetSlotSettled,
  secondaryDefaultFetchesAllowed,
} from './dashboardDefaultFetchSchedule';

describe('dashboardDefaultFetchSchedule', () => {
  afterEach(() => {
    __setDashboardDefaultFetchCandidateForTests(null);
  });

  it('defaults to tentative review-only candidate A', () => {
    __setDashboardDefaultFetchCandidateForTests(null);
    expect(getDashboardDefaultFetchCandidate()).toBe(DASHBOARD_DEFAULT_FETCH_CANDIDATE_A);
  });

  it('honors test override for candidate B', () => {
    __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_B);
    expect(getDashboardDefaultFetchCandidate()).toBe(DASHBOARD_DEFAULT_FETCH_CANDIDATE_B);
  });

  it('blocks Metric Sheet until settings/scope are ready', () => {
    expect(
      metricSheetDefaultFetchAllowed({
        candidate: 'A',
        settingsAndScopeReady: false,
        primaryWaveStarted: true,
      })
    ).toBe(false);
  });

  it('allows Metric Sheet immediately for candidate A when settings are ready', () => {
    expect(
      metricSheetDefaultFetchAllowed({
        candidate: 'A',
        settingsAndScopeReady: true,
        primaryWaveStarted: false,
      })
    ).toBe(true);
  });

  it('requires primary wave start for candidate B Metric Sheet', () => {
    expect(
      metricSheetDefaultFetchAllowed({
        candidate: 'B',
        settingsAndScopeReady: true,
        primaryWaveStarted: false,
      })
    ).toBe(false);
    expect(
      metricSheetDefaultFetchAllowed({
        candidate: 'B',
        settingsAndScopeReady: true,
        primaryWaveStarted: true,
      })
    ).toBe(true);
  });

  it('treats ready and error as slot settlement for the current key only', () => {
    expect(metricSheetSlotSettled({ key: 'k1', status: 'ready' }, 'k1')).toBe(true);
    expect(metricSheetSlotSettled({ key: 'k1', status: 'error' }, 'k1')).toBe(true);
    expect(metricSheetSlotSettled({ key: 'k1', status: 'loading' }, 'k1')).toBe(false);
    expect(metricSheetSlotSettled({ key: 'stale', status: 'ready' }, 'k1')).toBe(false);
  });

  it('allows Allocation immediately for candidate A', () => {
    expect(
      allocationHistoryDefaultFetchAllowed({
        candidate: 'A',
        settingsAndScopeReady: true,
        primaryWaveStarted: false,
        metricSheetResult: null,
        metricSheetRequestKey: 'k1',
      })
    ).toBe(true);
  });

  it('candidate B Allocation waits for current-key Metric Sheet settlement', () => {
    expect(
      allocationHistoryDefaultFetchAllowed({
        candidate: 'B',
        settingsAndScopeReady: true,
        primaryWaveStarted: true,
        metricSheetResult: { key: 'k1', status: 'loading' },
        metricSheetRequestKey: 'k1',
      })
    ).toBe(false);
    expect(
      allocationHistoryDefaultFetchAllowed({
        candidate: 'B',
        settingsAndScopeReady: true,
        primaryWaveStarted: true,
        metricSheetResult: { key: 'k1', status: 'ready', data: null },
        metricSheetRequestKey: 'k1',
      })
    ).toBe(true);
    expect(
      allocationHistoryDefaultFetchAllowed({
        candidate: 'B',
        settingsAndScopeReady: true,
        primaryWaveStarted: true,
        metricSheetResult: { key: 'old', status: 'ready' },
        metricSheetRequestKey: 'k1',
      })
    ).toBe(false);
  });

  it('keeps secondaryDefaultFetchesAllowed as Metric Sheet gate alias', () => {
    expect(
      secondaryDefaultFetchesAllowed({
        candidate: 'B',
        settingsAndScopeReady: true,
        primaryWaveStarted: true,
      })
    ).toBe(true);
  });
});
