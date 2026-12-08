# Morecharts remaining-ticket acceptance — 8 December 2026

Baseline: `87f3481`. Implemented commits: `da18b7f` (#115), `2e9a237`
(#115 retry display), `144fd02` (#117 allocation integration).
No merge, deployment, or real portfolio correction was performed.

## Checks

- `make test-all`: backend 2005 passed / 41 skipped. Initial frontend run
  exposed one outdated allocation fixture; the subsequent complete frontend run
  (`cd frontend && npm test -- --run`) passed 864 tests. Production build passed.
- Final targeted pending dashboard/reporting API suites: 10 passed; stock
  resolution API suite: 9 passed. Final transaction form suite: 90 passed.
- `make docs-build`, `make docs-check`, `git diff --check`, and SQLite
  `manage.py makemigrations --check --dry-run` passed.
- Disposable SQLite migrated through market_data.0011 and transactions.0019.
- Disposable PostgreSQL: unit guard 2, pending purchase 2, completion 2,
  redemption 2, broker import 3, transfer 3, correction 2, contribution review 14,
  stock fetch lease 1 passed. Each suite asserted its dedicated database identity.
- There is no separate frontend typecheck command; production compilation uses Vite.

## Observed Chrome acceptance

Isolated frontend `127.0.0.1:5174` proxied only the synthetic SQLite backend
on port 8001. The developer's normal services and portfolio records were untouched.
Market providers were replaced with synthetic failures in the acceptance process.

- Stock `Uni` suggestions led with Unity Software (U), followed by other matches.
- A price-mismatch transaction retained price 15 and comparison evidence after
  explicit exception acceptance; its review disappeared while other items remained.
- Missing-reference fetch reported provider failure and enforced a countdown;
  the execution price stayed unchanged.
- Scheme search selected Synthetic Entry Acceptance Direct Growth (116001),
  filled the read-only code, and displayed cached exact-date NAV 10.
- Independent missing NAV date allowed payment 100 to save pending without units.
  Statement units 10 plus NAV 10 completed the same purchase; the pending review
  disappeared and one completed transaction appeared.
- An awaited redemption receipt of 40 on 16 March changed the review to Received,
  retaining a separate unresolved NAV reason and prohibiting another cash posting.
- Dashboard showed unknown pending allocation as unavailable, with no fabricated
  100% weight. Transaction review and contribution coverage remained separate links.

This is partial browser acceptance, not clearance of every final-gate scenario.
Complete final entry, corrected account coverage, supersession/stale confirmation,
and combined source/FX journeys remain unaccepted.

## Blocking finding: external savings funding classification

A complete synthetic broker export (deposit 1000, interest 10) and savings export
(Deposit 500, Interest 5) imported and reimported without duplicating cash.
Current Value was 1515 and realized income 15. Known Net Contributions was 1000.
A Deposit label alone does not establish external provenance, so this is not
permission to count every savings deposit automatically.

The missing capability is an audited action to establish proven external funding
against the existing imported savings movement. Import decisions provide occurrence,
broker pairing and unlinked only. `SAVINGS_DEPOSIT` and `SAVINGS_WITHDRAWAL` are
ignored by both return-flow classification and Known Net Contributions. Coverage
notes do not change that classification. A second manual cash entry would duplicate
cash and must not be used as a workaround.

Required follow-up: classify existing imported savings movements with evidence,
actor/time, ownership, stale-revision protection and transfer exclusion; include
proven external movements once in contributions and dated return flows; expose
unresolved provenance visibly. Add API/UI and disposable PostgreSQL contention
coverage. Then rerun #116, #118 and #119 acceptance. Parent specifications #84/#85
remain open; no final gate is declared passed by this report.

## Rollout and private correction checklist

Before any live rollout, separately authorize it and pin the published, local and
running commits. Run `make backup-db`, confirm the backup file, and record
`make db-safety-check` counts before migrations. Inspect the migration plan, apply
only approved migrations, then repeat safety checks and verify the running app.
A real-data correction requires its own private source reconciliation and reviewed
preview naming every addition/edit/reversal, account balances, cash/unit effects,
contributions and coverage revision. Obtain separate approval before applying it.
Do not reset, seed, delete or rewrite live data as acceptance.
