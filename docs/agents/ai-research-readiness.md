# Research release gates

Keep QUANTGRID_AI_RESEARCH_ENABLED unset until verified. Admin only.
Configure dedicated SELECT-only market and vector DSNs. Pre-index approved documents using a separate writer. Install local generation and nomic-embed-text models.

Run the preflight using the configured service environment:
```sh
/root/venv/bin/python services/ai-agent-service/readiness_cli.py
```
It checks model presence, actual local generation and embedding, Redis PING and Lua counter/TTL behavior, watchdog freshness and permissions, and direct effective table privileges and role flags. The Redis probe writes a unique synthetic key that expires within 60 seconds; no database writes or broker calls occur. It emits booleans only and exits nonzero on failure. Passing does not authorize deployment: verify actual inference, vector retrieval, Redis scripting permissions, database role memberships and indirect write privileges, watchdog file access/freshness, and English/Telugu browser flows separately.

Redis rate limiting and token-owned inference leases are distributed. A result is rejected if lease ownership is lost before completion. This is not a fencing mechanism for Ollama: a Redis restart, failover or eviction can still permit overlapping work. Keep a single backend process, dedicated non-evicting Redis, and research disabled during infrastructure recovery until restart/failover behavior is validated. Watchdog writes a mode-0600 sanitized status file; backend must have authorized read access. Never loosen directory permissions broadly. Confirm all CI checks and browser tests. No live trading activation or broker orders. Rollback: unset research enable flag and restart backend using approved deployment procedure.


## Deployment acceptance checklist

1. Record the exact approved commit and confirm all six PR workflows passed for that commit. Do not deploy a draft or an unverified head.
2. Confirm a tested rollback target and database backup restoration in staging. Keep research disabled and retain the existing paper-only trading configuration.
3. Provision local Ollama and separate least-privilege Redis and database credentials outside Git. Never print DSNs or tokens. Confirm approved document indexing separately.
4. Run readiness under the actual backend service identity and environment, not an elevated shell that could hide permission failures. The watchdog snapshot must be root-owned, a regular file, not a symlink, and no more than 180 seconds old. If the service cannot read it, stop and arrange narrowly scoped access; do not make the state directory public.
5. Verify the preflight returns preflight_passed=true and order_authorized=false. A passing preflight is necessary but not sufficient.
6. In staging, verify admin English/Telugu research, evidence citations, market freshness labels, duplicate request protection, Redis outage fail-closed behavior, viewer denial, and monitoring degradation. Verify vector retrieval against approved indexed documents.
7. Obtain explicit production research activation approval. Keep live trading disabled independently. Do not grant the research service broker credentials or order permissions.

## Rollback

Disable the research flag in the managed service environment, restart the backend through the approved deployment procedure, and verify research endpoints fail closed and normal paper trading health remains intact. If code rollback is required, use the previously recorded approved deployment target. Do not drop databases, delete reservation records, or change broker settings as part of AI rollback.


### Single-host inference guard

Provision a stable, service-owned private directory for QUANTGRID_AI_HOST_LOCK_PATH
(default /var/lib/quantgrid/ai-inference.lock). All backend workers must use the
same local filesystem inode and service UID. Never unlink or replace the lock
file while workers are running. The host flock is held across the Redis lease
and synchronous inference subprocess; missing or unsafe lock files fail closed.
This protects cooperating workers on one host from volatile Redis key loss.
It does not fence multiple hosts or prove Ollama stops generation after client
timeout or worker death. Keep research disabled after process crashes, model
timeouts or infrastructure failover until operators verify Ollama is idle.
Real restart/failover and orphaned inference tests remain release gates.

### EC2 host-lock preflight

The repository backend unit provisions the same private StateDirectory as the
root watchdog. Verify the installed unit matches before any approved rollout;
repository changes do not update the installed unit automatically. Do not change
the service UID or state directory ownership without a separate migration plan.
With research disabled and inference idle, run readiness under the backend
identity and environment. The host_lock check acquires and closes the actual
lock file without unlinking it; a busy, missing or unsafe directory blocks
readiness. Never delete a lock file to clear contention. This check does not
prove recovery of orphaned Ollama generation or multi-host fencing.
