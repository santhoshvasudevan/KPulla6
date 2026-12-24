# Saved default Dashboard readiness

Local synthetic production-build measurement for the opt-in saved default Dashboard. This is not hosted Cologne/Ireland acceptance and does not authorize live migrate, backfill, or rollout.

The signed [Dashboard refresh inventory](dashboard-refresh-inventory.md) stays the writer catalog. This page records the #170 local measurement method.

## Method

- Disposable shared in-memory SQLite and a flag-on production frontend on loopback ports `18270`/`18271`.
- Signed-in All Portfolios / EUR, viewport 1440×900, `scrollY === 0`.
- One inert same-session `performance.now` clock starts at Dashboard navigation.
- Fresh samples open a new document. Warm samples click the in-app Dashboard link from an established Settings page and require the same document id.
- Saved-ready requires Current Value, Known Net Contributions, visible contribution coverage, completed transaction review, Portfolio Health, default Metric Sheet, Allocation History, Value History, and completed setup, without scrolling. Each saved group must have a successful matching payload version and freshness plus a rendered ready or true-empty section.
- Current requires the same sections plus `Saved result. Current.` or completed independent reads. Updating, failed, older saved, shells, and spinners do not count as current. Independent reports count only after matching completed reads and rendered ready. They cannot count as saved.
- Five fresh and five warm samples, unchanged and immediately after distinct covered commits. Every valid sample stays in the matrix, including occasional disposable locking or worker failures. A miss is recorded; samples are not dropped or relabeled.

## Commit, navigation, and stage clocks

Post-commit fresh and warm samples run the covered `POST /api/v1/transactions` and the following navigation in the **same** ready browser evaluation. Fresh uses a direct document `goto`/`reload` of `/dashboard` with the signed-in context. Warm clicks the in-app Dashboard link. Navigation starts immediately after HTTP confirmation and does not wait for publication.

The runner records an observed navigation wall timestamp (`Date.now`) and an inert-page monotonic timestamp at goto/click. It does not copy the HTTP confirmation time onto navigation, and it does not treat `0.0` as a measured commit-to-navigation interval.

The source-commit anchor is the disposable server’s `django.db.transaction.on_commit` timestamp, written to `commit-events.jsonl` with the transaction id and covered generation. The HTTP `201` is confirmation only: the worker can claim after persist and before the response returns. Claim, diagnostic hold, build, and publication timestamps come from the same disposable-server process monotonic clock and are matched to that generation in `worker-events.jsonl`.

Stage reporting:

- `http_confirm_to_navigation_s` is the same-browser-clock interval from POST confirmation to the observed navigation start.
- True commit-to-navigation is bracketed: the lower bound is HTTP-confirm-to-navigation, and the upper bound is POST-start-to-navigation, because the persisted commit sits inside the POST window.
- A same-host wall estimate `nav_wall - on_commit_wall` is recorded with an explicit uncertainty label. Browser and server monotonic clocks are not assumed identical.
- `commit_to_claim_s`, `claim_to_build_s`, `build_to_publish_s`, and `claim_to_publish_s` use the disposable-server monotonic clock. Negative same-process deltas stay visible and are not clipped to zero.
- `publish_to_current` is a bracket, because UI completion is observed on the browser clock.
- Saved-ready `< 2.000 s` and current `< 5.000 s` remain navigation-clock gates. Sub-budgets are diagnostic only.

The measurement worker claims first, then holds 900 ms, then publishes, so a post-commit navigation can observe Updating, then Current. That hold is diagnostic only and is included in the recorded sub-budgets.

Controls reject false green: delayed pair, failed pair, missing group with delayed independent fallback, malformed group with failed independent fallback, stale old group after a newer version, and a partial shell. Clock honesty controls reject a fabricated zero commit-to-navigation and a runner that assigns navigation time from HTTP confirmation.

Switching from the hit user to the no-saved user wipes the named Bowser session so the second login is real. No saved result is **N/A**, not a pass.

Reproduce:

```bash
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_readiness_170.py --self-check
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_readiness_170_tests.py
backend/.venv/bin/python3 scripts/acceptance/saved_dashboard_readiness_170.py
```

Protected live/preview ports `8000`, `5173`, `8002`, `18176`, and `18177` stay untouched. The runner refuses `.env` and populated evidence directories.
