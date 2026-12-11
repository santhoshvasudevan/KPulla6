# Implementation tickets and verification gates

The approved specifications were split into **34 published tickets: 29 implementation slices and 5 verification gates**. All carry ready-for-agent and native parent/blocking relationships. This is a work plan, not a claim that implementation or acceptance has occurred.

Parents: [#84 — Scalable imports, reconciliation and dashboard](https://github.com/santhoshvasudevan/KPulla6/issues/84) and [#85 — transaction entry and pending investment review](https://github.com/santhoshvasudevan/KPulla6/issues/85). Their issue bodies, states, labels and comments were preserved.

## Ticket map

T01–T34 are the approved planning identifiers. GitHub issue numbers and native dependencies are authoritative for execution.

| Plan | Published ticket | Parent | Blocked by |
|------|------------------|--------|------------|
| T01 | [#86 — Show Broker and Tagesgeld as separate accounts in one portfolio](https://github.com/santhoshvasudevan/KPulla6/issues/86) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | None |
| T02 | [#87 — Record paired Broker-to-savings transfers](https://github.com/santhoshvasudevan/KPulla6/issues/87) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#86](https://github.com/santhoshvasudevan/KPulla6/issues/86) |
| T03 | [#88 — Import native Broker stock trades with repeatable preview and apply](https://github.com/santhoshvasudevan/KPulla6/issues/88) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#86](https://github.com/santhoshvasudevan/KPulla6/issues/86) |
| T04 | [#89 — Import Broker deposits, withdrawals, income, fees and transfer movements](https://github.com/santhoshvasudevan/KPulla6/issues/89) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#87](https://github.com/santhoshvasudevan/KPulla6/issues/87), [#88](https://github.com/santhoshvasudevan/KPulla6/issues/88) |
| T05 | [#90 — Import Tagesgeld statements and resolve overlapping cash history](https://github.com/santhoshvasudevan/KPulla6/issues/90) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#87](https://github.com/santhoshvasudevan/KPulla6/issues/87), [#88](https://github.com/santhoshvasudevan/KPulla6/issues/88) |
| T06 | [#91 — Import corporate actions and security migration without duplicate holdings](https://github.com/santhoshvasudevan/KPulla6/issues/91) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#89](https://github.com/santhoshvasudevan/KPulla6/issues/89) |
| T07 | [#92 — Import the bond purchase, coupon and principal-redemption lifecycle](https://github.com/santhoshvasudevan/KPulla6/issues/92) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#89](https://github.com/santhoshvasudevan/KPulla6/issues/89) |
| T08 | [#93 — MIDPOINT: verify native imports and paired account reconciliation](https://github.com/santhoshvasudevan/KPulla6/issues/93) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#90](https://github.com/santhoshvasudevan/KPulla6/issues/90), [#91](https://github.com/santhoshvasudevan/KPulla6/issues/91), [#92](https://github.com/santhoshvasudevan/KPulla6/issues/92) |
| T09 | [#94 — Preview and apply audited historical statement corrections](https://github.com/santhoshvasudevan/KPulla6/issues/94) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#93](https://github.com/santhoshvasudevan/KPulla6/issues/93) |
| T10 | [#95 — Move contribution review to Transactions and link it from Portfolio Health](https://github.com/santhoshvasudevan/KPulla6/issues/95) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | None |
| T11 | [#96 — Reconcile imported account evidence and confirm supported contribution coverage](https://github.com/santhoshvasudevan/KPulla6/issues/96) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#94](https://github.com/santhoshvasudevan/KPulla6/issues/94), [#95](https://github.com/santhoshvasudevan/KPulla6/issues/95) |
| T12 | [#97 — Exclude cash principal from invested cost and investment profit](https://github.com/santhoshvasudevan/KPulla6/issues/97) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | None |
| T13 | [#98 — Include earned income in realized results with an inspectable breakdown](https://github.com/santhoshvasudevan/KPulla6/issues/98) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#97](https://github.com/santhoshvasudevan/KPulla6/issues/97) |
| T14 | [#99 — Report net profit after recorded costs, withholding and refunds](https://github.com/santhoshvasudevan/KPulla6/issues/99) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#98](https://github.com/santhoshvasudevan/KPulla6/issues/98) |
| T15 | [#100 — Deliver the compact dashboard cards and concise Allocation Preview](https://github.com/santhoshvasudevan/KPulla6/issues/100) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#95](https://github.com/santhoshvasudevan/KPulla6/issues/95), [#99](https://github.com/santhoshvasudevan/KPulla6/issues/99) |
| T16 | [#101 — Enlarge Allocation History and replace date selection with historical inspection](https://github.com/santhoshvasudevan/KPulla6/issues/101) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | None |
| T17 | [#102 — Show aligned cumulative return, drawdown and daily return with dated value](https://github.com/santhoshvasudevan/KPulla6/issues/102) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | None |
| T18 | [#103 — Find mutual fund schemes by name with read-only code selection](https://github.com/santhoshvasudevan/KPulla6/issues/103) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | None |
| T19 | [#104 — Suggest owned scheme folios and allow a new folio number](https://github.com/santhoshvasudevan/KPulla6/issues/104) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#103](https://github.com/santhoshvasudevan/KPulla6/issues/103) |
| T20 | [#105 — Assist MF dates, exact NAV and confirmed payment/charge entry](https://github.com/santhoshvasudevan/KPulla6/issues/105) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#103](https://github.com/santhoshvasudevan/KPulla6/issues/103) |
| T21 | [#106 — Show a scoped transaction-review queue linked from Portfolio Health](https://github.com/santhoshvasudevan/KPulla6/issues/106) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | None |
| T22 | [#107 — Reject MF overselling against the complete dated folio history](https://github.com/santhoshvasudevan/KPulla6/issues/107) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | None |
| T23 | [#108 — Save a paid-only pending MF purchase without inventing units](https://github.com/santhoshvasudevan/KPulla6/issues/108) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#105](https://github.com/santhoshvasudevan/KPulla6/issues/105), [#106](https://github.com/santhoshvasudevan/KPulla6/issues/106) |
| T24 | [#109 — Complete pending MF purchases through a confirmed preview](https://github.com/santhoshvasudevan/KPulla6/issues/109) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#108](https://github.com/santhoshvasudevan/KPulla6/issues/108) |
| T25 | [#110 — MIDPOINT: verify MF entry, pending purchase and unit guards](https://github.com/santhoshvasudevan/KPulla6/issues/110) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#104](https://github.com/santhoshvasudevan/KPulla6/issues/104), [#107](https://github.com/santhoshvasudevan/KPulla6/issues/107), [#109](https://github.com/santhoshvasudevan/KPulla6/issues/109) |
| T26 | [#111 — Record executed pending redemptions and received or awaited proceeds](https://github.com/santhoshvasudevan/KPulla6/issues/111) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#110](https://github.com/santhoshvasudevan/KPulla6/issues/110) |
| T27 | [#112 — Value pending receivables and qualify affected portfolio reporting](https://github.com/santhoshvasudevan/KPulla6/issues/112) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#111](https://github.com/santhoshvasudevan/KPulla6/issues/111) |
| T28 | [#113 — Search stocks by company name in the Stock Name field](https://github.com/santhoshvasudevan/KPulla6/issues/113) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | None |
| T29 | [#114 — Check stock prices against compatible cached OHLC ranges](https://github.com/santhoshvasudevan/KPulla6/issues/114) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#106](https://github.com/santhoshvasudevan/KPulla6/issues/106), [#113](https://github.com/santhoshvasudevan/KPulla6/issues/113) |
| T30 | [#115 — Fetch missing price references and resolve reviewed stock exceptions](https://github.com/santhoshvasudevan/KPulla6/issues/115) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#114](https://github.com/santhoshvasudevan/KPulla6/issues/114) |
| T31 | [#116 — Implement external savings funding review and verify final transaction-entry workflows](https://github.com/santhoshvasudevan/KPulla6/issues/116) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#112](https://github.com/santhoshvasudevan/KPulla6/issues/112), [#115](https://github.com/santhoshvasudevan/KPulla6/issues/115) |
| T32 | [#117 — Integrate pending activity with the new dashboard, profit and charts](https://github.com/santhoshvasudevan/KPulla6/issues/117) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#100](https://github.com/santhoshvasudevan/KPulla6/issues/100), [#101](https://github.com/santhoshvasudevan/KPulla6/issues/101), [#102](https://github.com/santhoshvasudevan/KPulla6/issues/102), [#112](https://github.com/santhoshvasudevan/KPulla6/issues/112) |
| T33 | [#118 — FINAL SCALABLE GATE: verify corrected accounts, coverage and dashboard reporting](https://github.com/santhoshvasudevan/KPulla6/issues/118) | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | [#96](https://github.com/santhoshvasudevan/KPulla6/issues/96), [#117](https://github.com/santhoshvasudevan/KPulla6/issues/117) |
| T34 | [#119 — FINAL COMBINED GATE: cross-spec regression, concurrency and rollout handoff](https://github.com/santhoshvasudevan/KPulla6/issues/119) | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | [#116](https://github.com/santhoshvasudevan/KPulla6/issues/116), [#118](https://github.com/santhoshvasudevan/KPulla6/issues/118) |

## Midpoint and final gates

Each implementation slice includes its own targeted regression tests and relevant documentation. These gates independently verify integrated behavior; they are not permission to postpone tests until the end.

- [#93](https://github.com/santhoshvasudevan/KPulla6/issues/93) — **MIDPOINT: verify native imports and paired account reconciliation**: Independently verify the first complete source-import workflow before enabling historical correction work.
- [#110](https://github.com/santhoshvasudevan/KPulla6/issues/110) — **MIDPOINT: verify MF entry, pending purchase and unit guards**: Verify the complete purchase/review flow and new oversell guard before adding executed pending redemptions.
- [#116](https://github.com/santhoshvasudevan/KPulla6/issues/116) — **Implement external savings funding review and verify final transaction-entry workflows**: Implement evidence-backed classification of existing imported savings funding without posting cash, and independently accept the completed transaction-entry workflows before combined dashboard acceptance.
- [#118](https://github.com/santhoshvasudevan/KPulla6/issues/118) — **FINAL SCALABLE GATE: verify corrected accounts, coverage and dashboard reporting**: Accept the complete Scalable/import/reconciliation/dashboard workflow including shared pending-aware reporting.
- [#119](https://github.com/santhoshvasudevan/KPulla6/issues/119) — **FINAL COMBINED GATE: cross-spec regression, concurrency and rollout handoff**: Deliver one reproducible acceptance and rollout-readiness report for both specifications before any live correction is considered.

Historical correction work is blocked by the import midpoint gate. Pending redemption work is blocked by the MF-purchase/unit-guard midpoint gate. Shared pending reporting integration precedes final Scalable acceptance, and the combined final gate waits for both stream-final gates.

## Execution and safety

- **Delivery branch: Morecharts.** The user explicitly combined specifications #84/#85 and tickets #86–#119 into this branch. This is a batch-specific exception to one-ticket/one-branch: retain focused commits and reviewable per-ticket diffs on Morecharts.
- Start from the latest published Morecharts tip and preserve all earlier ticket commits. Work the native dependency frontier; ready-for-agent does not override an open blocker. Use one active writer per checkout/branch and coordinate shared form/dashboard edits rather than concurrent writers or separate main-based ticket branches.
- Push completed ticket commits to Morecharts for subsequent work. Keep main unchanged during implementation. A later Morecharts-to-main PR requires combined final acceptance and explicit merge authorization; do not merge individual tickets into main.
- Test through authenticated APIs and actual visible workflows. Use synthetic SQLite and mocked providers for ordinary tests; locking/concurrency proof requires explicitly verified disposable PostgreSQL.
- Running-app acceptance requires actual Chrome evidence, reviewed commit, environment identity, commands and pass/fail results. Mocked component/chart tests do not count as browser acceptance.
- Never seed, clean, migrate or correct the real dev portfolio as a test environment. A live correction remains a separate concrete preview, backup, pre/post safety-check and approval operation.
- Full publication verification checked all 34 bodies, labels, parent links and blocking edges. No implementation was performed by publication.

## Specifications

- [Scalable account imports, reconciliation and dashboard reporting](scalable-import-reconciliation-dashboard.md)
- [Name-first transaction entry and pending investment review](transaction-entry-pending-investments.md)
