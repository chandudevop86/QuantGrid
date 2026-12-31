# QuantGrid AI Organization V1

**Status:** architecture and governance foundation on an isolated feature branch. This document does not claim that new autonomous agents, dashboard screens, notification delivery, or production services are active.

## Objective

Coordinate the existing QuantGrid specialist-agent capabilities as one auditable engineering and trading-research organization. The owner remains the final decision-maker. The organization is advisory and workflow-oriented; it is not an autonomous production operator.

## Existing capability inventory

The repository already contains useful building blocks. V1 must integrate and reuse them rather than create duplicate agents:

| Organization role | Existing repository capability | V1 status / boundary |
|---|---|---|
| Executive coordinator | `Backend/application/agents/master_orchestrator.py`, `automation/agent_plan.py`, `automation/agent_runner.py`, master-agent workflows | Existing fail-closed policy and planning primitives. A unified persistent coordinator/UI is not yet established by this change. |
| Engineering / CTO | AI service API, architecture, database, DevOps, infrastructure and performance agents | Existing static/repository analysis. No autonomous merge or production write authority. |
| Security / CISO | AI service security agent, security workflows and ethical-hacker workflow | Existing scanning and CI checks. Findings require evidence and human triage. |
| QA / independent assurance | Testing agent, CI workflows, independent-review contract/provenance/gate scripts | Existing automated checks and review contracts. Contract-test success is not a substitute for a separate independent review attempt. |
| Quant / market research | `quantgrid_specialists.py`, market analyst, financial risk and market-data validation | Existing read-only research/preflight primitives. Market outputs are not order authorizations. |
| Finance / CFO | Financial-risk specialist | Risk-oriented checks exist; accounting, billing, cloud-cost allocation and corporate finance workflows are not established. |
| Legal / compliance | Approval policy and compliance-related agent plans | Dedicated legal review and authoritative regulatory sign-off are not established. AI output is not legal advice. |
| Marketing / growth | No verified dedicated implementation in this inventory | Proposed role only; no customer messaging or campaign automation. |
| HR / people operations | No verified dedicated implementation in this inventory | Proposed role only; no employee records or personnel decisions. |
| Procurement / suppliers | No verified dedicated implementation in this inventory | Proposed role only; no purchase orders or payments. |

## Operating model

1. **Owner** — sets goals, constraints and priority; retains final authority.
2. **Executive coordinator** — decomposes work, assigns specialist roles, tracks dependencies and consolidates evidence.
3. **Specialists** — produce bounded findings, proposed changes and source-linked evidence.
4. **Independent assurance** — checks implementation and test evidence without approving its own work.
5. **Release gate** — reports readiness and blockers; never merges or deploys.
6. **Audit trail** — records request, owner, branch/commit, agent, inputs, outputs, evidence, status and approval state.

## Agent output contract

Every task result must contain:
- stable task ID and role/agent ID;
- scope and explicit non-goals;
- repository ref and exact commit SHA when code is involved;
- evidence references (file/line, test command/result, CI run and exact head);
- findings with severity, confidence and reproducibility;
- proposed action, owner and rollback/containment note;
- status: `planned`, `running`, `blocked`, `passed`, `failed`, or `needs_owner_approval`;
- explicit statement of whether the agent changed anything.

Missing evidence is **unknown**, never pass. Agents must not invent test results, CI outcomes, reviewer identities, regulatory conclusions or business metrics.

## Authority and safety

### Allowed without owner approval (within isolated CI/local scope)
- read repository and approved telemetry;
- run allow-listed tests, static analysis and dependency scans;
- create plans, reports and proposed patches;
- prepare an isolated branch and draft PR;
- recommend remediation and rollback steps.

### Requires separate owner approval
- merge or close a PR where closure changes project state;
- production deployment, restart or configuration mutation;
- change broker credentials, token lifecycle, risk limits, strategy settings or trading mode;
- enable live trading, alter customer access, or change regulatory/security policy;
- send external customer communications, spend money, place supplier orders or create HR decisions.

### Prohibited
- live broker order placement or fund withdrawal by agents;
- bypassing risk, security, audit, CI or independent-review gates;
- reading or publishing secrets, broker tokens or customer private data;
- self-approval, fabricated evidence, or treating an LLM response as authorization.

All unknown actions fail closed to owner review. Paper mode remains the only permitted trading mode for this V1 work.

## Delivery phases

### Phase 1 — inventory and governance (this branch)
- document existing agents and capability gaps;
- define machine-readable role registry and authority boundaries;
- establish acceptance criteria for future integration.

### Phase 2 — coordinator and task ledger
- integrate existing planning and approval policy;
- persist task/agent run metadata and evidence;
- add idempotency, bounded retries, cancellation and failure states;
- expose read-only API contracts.

### Phase 3 — dashboard
- show agent status, assignments, evidence, blockers, PR/CI state and approval queue;
- distinguish proposed, running, verified and owner-approved actions;
- no interactive control may imply that a click itself authorizes a deployment or trade.

### Phase 4 — specialist integration
- connect existing agents through explicit typed inputs/outputs;
- add only evidence-backed CFO, legal/compliance and marketing capabilities;
- require separate security and privacy review before external integrations.

### Phase 5 — verification and release
- unit, integration, contract, security and frontend tests;
- exact-head CI and independent review;
- draft PR only until the owner separately authorizes merge or deployment.

## Acceptance criteria

- Existing agent behavior is preserved; no duplicate coordinator or agent registry is introduced.
- Every agent has a declared capability, status, data boundary and prohibited action list.
- Coordinator cannot grant its own approval or call live-order/deployment paths.
- Unknown, malformed, stale or incomplete evidence fails closed.
- Task history is traceable to exact commit and CI evidence.
- Paper/live separation and audit logging remain intact.
- No merge, deployment, live trading, credential renewal or production configuration change occurs as part of V1.

## Current implementation note

This branch now includes the organization contract, role registry, and a local SQLite task-ledger primitive with append-only application events. The ledger is not yet connected to the API or dashboard and does not authenticate actors or grant approvals. The pending owner-approval state cannot be cleared through the ledger; a future authenticated approval service must be designed and reviewed separately. Exact-head automated tests and independent review remain required.
