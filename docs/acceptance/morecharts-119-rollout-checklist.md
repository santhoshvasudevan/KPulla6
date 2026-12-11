# #119 rollout and private real-data correction-preview checklist

**Status:** authored for handoff only. **Do not execute** from the #119 acceptance
ticket. Live rollout and any real portfolio correction require separate, explicit
approval after this gate.

Pinned acceptance tip for this checklist:
`61245211402171c70508314faa485efd76ce8944` on `Morecharts`. If product code changes
after this tip, re-pin the commit and rerun affected #119 checks before using this
list. Fix-1 closed Chrome MF ops / pending-lock / provider-ban evidence gaps on the
same tip without application code changes; re-confirm the tip hash before rollout.

## A. Pre-rollout (migrations / running app)

1. Confirm GitHub branch, local HEAD, and `origin/Morecharts` agree on the intended
   tip (`git status -sb`, `git rev-parse HEAD`, `git ls-remote origin refs/heads/Morecharts`).
2. Confirm write access to the checkout and Docker (`docker compose ps`).
3. Run `make ports` and identify which PIDs serve backend/frontend/docs; do not
   confuse acceptance loopback ports with developer services.
4. Run `make backup-db` and confirm the backup file path and size on disk.
5. Run `make db-safety-check` and record database name, portfolio count, transaction
   count, and historical price count.
6. Inspect the migration plan (`makemigrations --check --dry-run` already clean at
   acceptance; re-check before apply). Apply **only** approved migrations via
   `make migrate` after backup — never runtime `ALTER TABLE`.
7. Re-run `make db-safety-check` after migrate; compare counts and investigate drift.
8. Verify the running app against the migrated database (health, login, one scoped
   dashboard read). No provider refresh is required for read-path acceptance.

## B. Private real-data correction preview (separate approval)

1. Obtain explicit written approval naming the private sources to reconcile.
2. Keep a fresh backup from step A4; do not proceed without it.
3. Build a **preview-only** correction proposal that lists every addition, edit, and
   reversal; per-account opening/closing cash; unit effects; contribution and coverage
   revision impact; and FX assumptions (cached rates only).
4. Source reality check: compare broker/savings statement totals to ledger native
   balances before applying anything.
5. Record pre-apply `make db-safety-check` counts again.
6. Apply only after a **second**, separate approval of that preview. Retries must be
   revision-bound; do not invent opening balances.
7. Post-apply: `make db-safety-check`, spot-check scoped Current Value / Net
   Contributions / coverage status, and retain the backup until sign-off.

## C. Explicit non-goals for #119

- Do not close parent #84/#85 from this checklist.
- Do not merge Morecharts to main without a later authorized PR.
- Do not deploy.
- Do not run destructive resets (`make db-reset`, volume deletes, bulk transaction
  deletes).
- Do not point acceptance harnesses at the live Postgres URL or `.env` database.

## D. Evidence to attach when someone later executes this list

- Backup file path + checksum/size
- Pre/post `make db-safety-check` outputs
- Exact commit migrated/running
- Preview artifact path and approver identity/time
- Commands run and exit codes
