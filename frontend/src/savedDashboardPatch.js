const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function performancePoints(payload) {
  if (Array.isArray(payload)) return { shape: 'list', points: payload };
  if (
    payload
    && typeof payload === 'object'
    && Array.isArray(payload.points)
  ) {
    return { shape: 'points', points: payload.points, warnings: payload.warnings };
  }
  return null;
}

function isoDay(value) {
  const day = String(value || '');
  if (!ISO_DATE.test(day)) return null;
  const parsed = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== day) return null;
  return day;
}

function orderedDates(points) {
  let previous = null;
  const seen = new Set();
  for (const point of points) {
    const day = isoDay(point?.date);
    if (!day || seen.has(day)) return null;
    if (previous && day <= previous) return null;
    seen.add(day);
    previous = day;
  }
  return true;
}

function integerVersion(value) {
  return Number.isInteger(value) && value >= 1;
}

export function heldChartBaseMatches(base, expected) {
  return Boolean(
    base
    && base.performance != null
    && expected
    && base.selectionKey === expected.selectionKey
    && base.range === expected.range
    && integerVersion(base.version)
    && integerVersion(expected.version)
    && base.version === expected.version
    && Number(base.format) === Number(expected.format)
  );
}

export function applyDailyPatch(basePayload, patch) {
  if (!patch || patch.kind !== 'daily-dated' || Number(patch.payload_format) !== 1) {
    return null;
  }
  if (!integerVersion(patch.base_version) || !integerVersion(patch.version)) return null;
  if (patch.version <= patch.base_version) return null;
  const base = performancePoints(basePayload);
  if (!base || base.shape !== patch.shape || !orderedDates(base.points)) return null;
  if (!Array.isArray(patch.dates) || !Array.isArray(patch.operations)) return null;
  if (!orderedDates(patch.dates.map((day) => ({ date: day })))) return null;

  const byDate = new Map(base.points.map((point) => [point.date, point]));
  const changedDates = [];
  const seenOps = new Set();
  for (const operation of patch.operations) {
    const day = isoDay(operation?.date);
    if (!day || seenOps.has(day)) return null;
    seenOps.add(day);
    if (operation.op === 'remove') {
      if (!byDate.has(day)) return null;
      byDate.delete(day);
      changedDates.push(day);
      continue;
    }
    if (operation.op !== 'replace' && operation.op !== 'unavailable') return null;
    const point = operation.point;
    if (!point || point.date !== day || !Object.prototype.hasOwnProperty.call(point, 'metric')) {
      return null;
    }
    if (operation.op === 'unavailable' && point.value != null) return null;
    if (operation.op === 'replace' && point.value == null) return null;
    byDate.set(day, point);
    changedDates.push(day);
  }
  if (byDate.size !== patch.dates.length) return null;
  const rebuilt = [];
  for (const day of patch.dates) {
    if (!byDate.has(day)) return null;
    rebuilt.push(byDate.get(day));
  }
  const payload = base.shape === 'list'
    ? rebuilt
    : { points: rebuilt, warnings: patch.envelope?.warnings };
  if (base.shape === 'points' && !patch.envelope) return null;
  return { payload, changedDates };
}

export function resolveSavedChartDelivery(data, heldBase, heldVersion, expected = {}) {
  if (!data || data.status !== 'saved') return { status: 'miss' };
  const heldPayload = heldChartBaseMatches(heldBase, {
    selectionKey: expected.selectionKey,
    range: expected.range,
    version: heldVersion,
    format: expected.format ?? data.payload_format ?? 1,
  })
    ? heldBase.performance
    : null;
  if (!data.delivery || data.delivery === 'full') {
    return { status: 'full', payload: data.performance, data };
  }
  if (data.delivery === 'unchanged') {
    if (!integerVersion(data.version) || !integerVersion(heldVersion) || data.version !== heldVersion) {
      return { status: 'fallback' };
    }
    if (heldPayload == null) return { status: 'fallback' };
    return { status: 'unchanged', payload: heldPayload, data };
  }
  if (data.delivery !== 'patch') return { status: 'fallback' };
  const patch = data.performance_patch;
  if (!patch || !integerVersion(patch.base_version) || !integerVersion(patch.version)) {
    return { status: 'fallback' };
  }
  if (patch.version <= patch.base_version) return { status: 'fallback' };
  if (!integerVersion(data.version) || patch.base_version !== heldVersion) return { status: 'fallback' };
  if (patch.version !== data.version) return { status: 'fallback' };
  if (expected.range && patch.range !== expected.range) return { status: 'fallback' };
  if (heldPayload == null) return { status: 'fallback' };
  const applied = applyDailyPatch(heldPayload, patch);
  if (!applied) return { status: 'fallback' };
  return {
    status: 'patch',
    payload: applied.payload,
    changedDates: applied.changedDates,
    operations: patch.operations,
    data,
  };
}

export function savedPatchMotion({ delivery, operations, reducedMotion }) {
  if (delivery !== 'patch') {
    return { animateSeries: delivery !== 'unchanged', cue: false, changedDates: [] };
  }
  const ops = Array.isArray(operations) ? operations : [];
  const compatible = ops.length > 0 && ops.every((operation) => operation?.op === 'replace');
  return {
    animateSeries: false,
    cue: compatible && !reducedMotion,
    changedDates: compatible ? ops.map((operation) => operation.date) : [],
  };
}
