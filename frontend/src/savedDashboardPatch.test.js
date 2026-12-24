import { describe, expect, it } from 'vitest';
import {
  applyDailyPatch,
  resolveSavedChartDelivery,
  savedPatchMotion,
} from './savedDashboardPatch';

const base = [
  { date: '2026-03-18', value: 10, metric: 'value', currency: 'EUR' },
  { date: '2026-03-19', value: 11, metric: 'value', currency: 'EUR' },
  { date: '2026-03-20', value: 12, metric: 'value', currency: 'EUR' },
];

const held = {
  selectionKey: 'all-eur',
  range: '1Y',
  version: 1,
  format: 1,
  performance: base,
};

describe('savedDashboardPatch', () => {
  it('replays dated operations and keeps unchanged point identity', () => {
    const patch = {
      kind: 'daily-dated',
      payload_format: 1,
      shape: 'list',
      base_version: 1,
      version: 2,
      range: '1Y',
      dates: ['2026-03-18', '2026-03-19', '2026-03-21'],
      operations: [
        { op: 'unavailable', date: '2026-03-19', point: { date: '2026-03-19', value: null, metric: 'value', currency: 'EUR' } },
        { op: 'replace', date: '2026-03-21', point: { date: '2026-03-21', value: 13, metric: 'value', currency: 'EUR' } },
        { op: 'remove', date: '2026-03-20' },
      ],
    };
    const applied = applyDailyPatch(base, patch);
    expect(applied.payload.map((point) => point.date)).toEqual([
      '2026-03-18',
      '2026-03-19',
      '2026-03-21',
    ]);
    expect(applied.payload[0]).toBe(base[0]);
    expect(applied.payload[1].value).toBeNull();
    expect(applied.changedDates).toEqual(['2026-03-19', '2026-03-21', '2026-03-20']);
  });

  it('refuses a mismatched base and asks for one full fallback', () => {
    const resolved = resolveSavedChartDelivery(
      {
        status: 'saved',
        version: 2,
        payload_format: 1,
        delivery: 'patch',
        performance_patch: { kind: 'daily-dated', base_version: 9, version: 2, range: '1Y' },
      },
      held,
      1,
      { selectionKey: 'all-eur', range: '1Y', format: 1 }
    );
    expect(resolved.status).toBe('fallback');
  });

  it('refuses malformed dates, duplicate operations, and points without metric', () => {
    const patch = {
      kind: 'daily-dated',
      payload_format: 1,
      shape: 'list',
      base_version: 1,
      version: 2,
      dates: ['2026-03-18', '2026-03-19', '2026-03-20'],
      operations: [
        { op: 'replace', date: '2026-03-20', point: { date: '2026-03-20', value: 14, metric: 'value' } },
      ],
    };
    expect(applyDailyPatch(base, { ...patch, dates: ['2026-03-20', '2026-03-18', '2026-03-19'] })).toBeNull();
    expect(applyDailyPatch(base, { ...patch, dates: ['2026-03-18', '2026-02-31', '2026-03-20'] })).toBeNull();
    expect(applyDailyPatch(base, { ...patch, version: 1 })).toBeNull();
    expect(applyDailyPatch(base, {
      ...patch,
      operations: [
        { op: 'replace', date: '2026-03-20', point: { date: '2026-03-20', value: 14, metric: 'value' } },
        { op: 'replace', date: '2026-03-20', point: { date: '2026-03-20', value: 15, metric: 'value' } },
      ],
    })).toBeNull();
    expect(applyDailyPatch(base, {
      ...patch,
      operations: [
        { op: 'replace', date: '2026-03-20', point: { date: '2026-03-20', value: 14 } },
      ],
    })).toBeNull();
  });

  it('does not keep an unchanged delivery when the held base is absent', () => {
    const resolved = resolveSavedChartDelivery(
      { status: 'saved', version: 1, payload_format: 1, delivery: 'unchanged', performance: base },
      null,
      1,
      { selectionKey: 'all-eur', range: '1Y', format: 1 }
    );
    expect(resolved.status).toBe('fallback');
  });

  it('disables series animation for a patch and cues only compatible replacements', () => {
    expect(savedPatchMotion({
      delivery: 'patch',
      operations: [{ op: 'replace', date: '2026-03-20' }],
      reducedMotion: false,
    })).toEqual({ animateSeries: false, cue: true, changedDates: ['2026-03-20'] });
    expect(savedPatchMotion({
      delivery: 'patch',
      operations: [{ op: 'remove', date: '2026-03-20' }],
      reducedMotion: false,
    }).cue).toBe(false);
    expect(savedPatchMotion({
      delivery: 'patch',
      operations: [{ op: 'replace', date: '2026-03-20' }],
      reducedMotion: true,
    }).cue).toBe(false);
  });
});
