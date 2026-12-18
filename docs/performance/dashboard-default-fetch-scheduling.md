# Dashboard default-fetch scheduling (#151)

**Status:** Review-only candidates prepared (#151 fix-1: candidate B uses a real one-slot lower-panel overlap). Hosted signed-in production-build acceptance is **not** claimed here. Orcha owns the #152 release choice.

**Related:** [dashboard-read-paths.md](./dashboard-read-paths.md) · [dashboard-read-baseline.md](./dashboard-read-baseline.md) · parent [#152](https://github.com/santhoshvasudevan/KPulla6/issues/152) · ticket [#151](https://github.com/santhoshvasudevan/KPulla6/issues/151)

---

## Behavior

Once Portfolio selection and display currency are ready:

1. **Summary** and **Value History** (`metric=value`) start independently. Value History does not wait for Summary completion or success. Cumulative return / TWROR remain Summary-gated.
2. **Metric Sheet** and **Allocation History** start automatically. They do **not** wait for viewport intersection, a Load click, or Summary completion/success.
3. Selection-required reports (for example Compare after picking assets) stay selection-gated.
4. Panel failures stay local. A genuine empty ready payload counts as completion; a shell, spinner, or error does not.

## Candidates

| Candidate | Build control | Request wave |
|-----------|---------------|--------------|
| **A** (tentative review-only default) | unset or `VITE_DASHBOARD_DEFAULT_FETCH_CANDIDATE=A` | All four default reads may start in the same settings-ready wave |
| **B** | `VITE_DASHBOARD_DEFAULT_FETCH_CANDIDATE=B` | Summary + Value History start first. Lower panels use **one shared slot**: Metric Sheet starts after the primary wave; Allocation History starts automatically only when that slot frees on Metric Sheet success, genuine empty, or failure for the **current** Metric Sheet request key. Stale Metric Sheet completions do not unlock another key. An already-settled Allocation panel is not cleared or refetched when only an unrelated Metric Sheet selector (for example chart range) changes. No arbitrary wall-clock delay and no wait on Summary |

**Tradeoff (B):** a stalled or very slow Metric Sheet delays Allocation History because the single lower slot stays occupied. That is intentional for the limited-overlap experiment; there is no timeout bypass.

Code: `frontend/src/components/dashboard/dashboardDefaultFetchSchedule.js`, `useDashboardSecondaryDefaultFetchReady.js`, wired from `Dashboard.jsx`.

Do **not** treat Vitest or synthetic fixture order as proof that either candidate meets the five-second page target.

## Hosted evidence still required

When an authorized signed-in Playwright session is available (Cologne app + Ireland Supabase):

- Production frontend build for each candidate separately.
- Saved defaults and All Portfolios / EUR comparison.
- Fresh navigation and warm in-app transition, repeated per candidate.
- Clock from navigation to Current Value and to last default below-fold panel ready **without scrolling**.
- Keep browser timings separate from isolated Django driver timings (for example independent #149 Metric Sheet wall time is backend-only diagnostic, not browser wall or competition).

## Synthetic diagnostic (not acceptance)

Isolated production-build fixture observers under `.orchestration/runs/kpulla6-151/` (initial) and `.orchestration/runs/kpulla6-151-fix-1/` (one-slot B correction) record redacted request start order and readiness only. No cookies, credentials, or response bodies. Not a substitute for hosted acceptance.
