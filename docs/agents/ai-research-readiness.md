# Research release gates

Keep QUANTGRID_AI_RESEARCH_ENABLED unset until verified. Admin only.
Configure dedicated SELECT-only market and vector DSNs. Pre-index approved documents using a separate writer. Install local generation and nomic-embed-text models.

Run the read-only preflight using the configured service environment:
```sh
/root/venv/bin/python services/ai-agent-service/readiness_cli.py
```
It checks model presence, Redis PING, and direct effective table privileges and role flags. It emits booleans only and exits nonzero on failure. Passing does not authorize deployment: verify actual inference, vector retrieval, Redis scripting permissions, database role memberships and indirect write privileges, watchdog file access/freshness, and English/Telugu browser flows separately.

Redis rate limiting is distributed, but inference concurrency remains per process. Use a single backend process until distributed inference concurrency is verified. Watchdog writes a mode-0600 sanitized status file; backend must have authorized read access. Never loosen directory permissions broadly. Confirm all CI checks and browser tests. No live trading activation or broker orders. Rollback: unset research enable flag and restart backend using approved deployment procedure.
