# PR 213 paper-only release checklist

Status: blocked until evidence is recorded. This checklist is not an approval or deployment script.

## Before merge
- Record exact head SHA and successful results for all seven CI workflows, including real PostgreSQL tests without skips.
- Review backend and frontend regressions, migration compatibility, and unresolved P0 execution bypasses.
- Obtain explicit release approval. Do not enable real-money orders.

## Before deployment
- Verify current production mode and broker submission guards independently; abort if paper-only operation cannot be established.
- Record deployed revision, configuration inventory (no secrets), service health and database schema version.
- Create a fresh protected PostgreSQL backup and verify restoration in an isolated environment.
- Rehearse migration and application rollback against an isolated copy; do not assume an older binary is compatible with a newer schema.
- Confirm watchdog, worker, Redis, database and broker readiness; distinguish expired broker credentials from infrastructure health.

## After authorized paper-only deployment
- Verify health, authenticated dashboard, fresh quotes during market hours, paper execution and exit accounting, and notification delivery.
- Confirm no real broker orders were submitted and live execution remains blocked.
- Record results and stop rollout if any check fails.

## Rollback
- Halt rollout and paper automation if necessary; preserve order and audit evidence.
- Restore the previous approved application revision only after schema compatibility is verified.
- Never automatically restore an old database over newer trading records. Escalate database recovery for explicit review and reconciliation.

Live trading is a separate release decision requiring independent approval, trusted instrument data, authenticated broker schema verification, execution-path audit, and verified account-wide INR 5,000 exposure enforcement.
