# Approved implementation specifications

These specifications synthesize the two design records approved on 6 December 2026. They describe future behavior, not a released implementation or approval to mutate live portfolio data. Existing API, migration and data-safety rules remain in effect until the corresponding changes are implemented and verified.

| Specification | Scope | GitHub specification | Status |
|---------------|-------|----------------------|--------|
| [Scalable account imports, reconciliation and dashboard reporting](scalable-import-reconciliation-dashboard.md) | Two-account reporting, native statement imports, audited correction, contribution coverage, profit definitions and dashboard/chart changes | [#84](https://github.com/santhoshvasudevan/KPulla6/issues/84) | Design and test boundaries approved; ready-for-agent; not implemented |
| [Name-first transaction entry and pending investment review](transaction-entry-pending-investments.md) | Scheme/stock search, folio suggestions, pending purchases/redemptions, unit guards, price checks, review queue and pending-aware reporting | [#85](https://github.com/santhoshvasudevan/KPulla6/issues/85) | Scheme search (#103), owned folio suggestions (#104), exact NAV dates and classified amounts (#105), the scoped review queue (#106), dated folio unit rejection (#107), paid-only pending purchase recording (#108), and confirmed completion that reuses the original payment (#109) are implemented. Redemptions and price checks are not. |

## Published implementation tickets

The approved breakdown is published as **34 tickets (#86–#119): 29 implementation slices and 5 verification gates**. See the [ticket map and midpoint/final acceptance gates](implementation-tickets.md) for parent links, native blockers and execution guidance. Publication and dependency verification are complete; implementation and runtime acceptance have not started.

## Shared contracts and implementation order

- **Batch delivery branch: Morecharts.** Both specifications and tickets #86–#119 accumulate focused per-ticket commits on this branch, with one active writer and native blockers respected. This explicit user instruction overrides the normal per-ticket branch convention for the batch. Merge to main only through a later accepted and authorized batch PR.
- Agree additive source identity, review, pending valuation and metric-response contracts before dependent phases. Search/form work can proceed independently; native import, pending lifecycle and reporting must converge on the same financial orchestration boundaries.
- Preserve separate broker/bank ledgers and reuse the existing pending payment-to-allotment valuation seam. Never maintain competing versions of cash, units, contribution or profit calculations.
- Split subsequent implementation tickets into focused, reviewable phases with explicit dependencies. Specification publication is separate from implementation, rollout and approval of any real-data correction.
- Verify through authenticated API workflows, Transactions/Dashboard tests and isolated Chrome acceptance using synthetic data and mocked providers. Use disposable PostgreSQL for true concurrency proofs, never live dev data.
- Do not publish private statement rows, actual account identifiers, portfolio totals or reconciliation reports in GitHub Issues or committed fixtures.

## Related documentation

- [Approved decision records](../decisions.md)
- [Product rules and current implementation constraints](../product-rules.md)
- [Development and data-safety workflow](../workflows.md)
- [Earlier pending purchase interval specification](../maintenance/pending-mutual-fund-purchases-spec.md)
