# Investigate dashboard performance

## Baseline

Read paths were profiled on real Postgres dev data (STAB-5A/5B). Critical parallel loads target **&lt; 1 s**.

## Diagnostics (read-only)

From `backend/` with venv active:

```bash
python scripts/diagnose_summary_vs_performance.py
python scripts/diagnose_fx_coverage.py
python scripts/diagnose_nav_coverage.py
```

## Docs

- [Dashboard read paths](../performance/dashboard-read-paths.md)
- [Signed-in browser benchmarks and read baseline](../performance/dashboard-read-baseline.md)
- [Local signed-in readiness for the remaining six routes](../performance/signed-in-route-readiness.md)
- [Saved default Dashboard readiness](../performance/saved-dashboard-readiness.md)
- [Saved linked Dashboard ranges](../performance/saved-dashboard-linked-ranges.md)
- [Saved Dashboard changed-date delivery](../performance/saved-dashboard-changed-dates.md)
- [UI-to-API-to-SQL inventory](../performance/dashboard-data-provenance.md)

## When to optimize

Deferred until thresholds are exceeded or data volume grows materially. Do not add live provider calls to read paths as a “fix”.

Troubleshooting: [Dashboard is slow](../troubleshooting/dashboard-slow.md)
