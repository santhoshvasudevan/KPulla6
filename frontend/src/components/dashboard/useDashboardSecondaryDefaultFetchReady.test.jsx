import { render, act } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { useDashboardSecondaryDefaultFetchReady } from './useDashboardSecondaryDefaultFetchReady';
import {
  DASHBOARD_DEFAULT_FETCH_CANDIDATE_A,
  DASHBOARD_DEFAULT_FETCH_CANDIDATE_B,
  __setDashboardDefaultFetchCandidateForTests,
} from './dashboardDefaultFetchSchedule';

function Probe({ ready, sheetKey, sheetResult, onValue }) {
  const value = useDashboardSecondaryDefaultFetchReady(ready, {
    metricSheetRequestKey: sheetKey,
    metricSheetResult: sheetResult,
  });
  onValue(value);
  return null;
}

describe('useDashboardSecondaryDefaultFetchReady', () => {
  afterEach(() => {
    __setDashboardDefaultFetchCandidateForTests(null);
  });

  it('candidate A opens both gates in the same turn as settings/scope', () => {
    __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_A);
    let latest = null;
    render(
      <Probe
        ready
        sheetKey="k1"
        sheetResult={null}
        onValue={(v) => { latest = v; }}
      />
    );
    expect(latest).toEqual({
      metricSheetFetchReady: true,
      allocationHistoryFetchReady: true,
    });
  });

  it('candidate B opens Metric Sheet after a microtask and Allocation after settlement', async () => {
    __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_B);
    let latest = null;
    const { rerender } = render(
      <Probe
        ready
        sheetKey="k1"
        sheetResult={null}
        onValue={(v) => { latest = v; }}
      />
    );
    expect(latest).toEqual({
      metricSheetFetchReady: false,
      allocationHistoryFetchReady: false,
    });

    await act(async () => {
      await Promise.resolve();
    });
    expect(latest).toEqual({
      metricSheetFetchReady: true,
      allocationHistoryFetchReady: false,
    });

    rerender(
      <Probe
        ready
        sheetKey="k1"
        sheetResult={{ key: 'k1', status: 'ready', data: null }}
        onValue={(v) => { latest = v; }}
      />
    );
    expect(latest).toEqual({
      metricSheetFetchReady: true,
      allocationHistoryFetchReady: true,
    });
  });

  it('resets when settings/scope become unready', async () => {
    __setDashboardDefaultFetchCandidateForTests(DASHBOARD_DEFAULT_FETCH_CANDIDATE_B);
    let latest = null;
    const { rerender } = render(
      <Probe
        ready
        sheetKey="k1"
        sheetResult={{ key: 'k1', status: 'ready' }}
        onValue={(v) => { latest = v; }}
      />
    );
    await act(async () => {
      await Promise.resolve();
    });
    expect(latest.metricSheetFetchReady).toBe(true);
    expect(latest.allocationHistoryFetchReady).toBe(true);

    rerender(
      <Probe
        ready={false}
        sheetKey="k1"
        sheetResult={{ key: 'k1', status: 'ready' }}
        onValue={(v) => { latest = v; }}
      />
    );
    expect(latest).toEqual({
      metricSheetFetchReady: false,
      allocationHistoryFetchReady: false,
    });
  });
});
