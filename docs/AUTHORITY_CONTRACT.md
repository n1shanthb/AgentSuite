> **Version-controlled contract.** This file is the sanitized, git-tracked Authority
> contract for clones and CI. A local `AUTHORITY.md` may still exist (gitignored) as an
> operator working copy; when both differ, reconcile via PR to this path.
> Scanned for credentials before commit — architecture/policy content only.

## Authority Document (Source of Truth)

This document is the **authoritative scope + architecture contract** for this project. If an implementation detail conflicts with this doc, the implementation is considered wrong unless this doc is updated via PR first.

**Document status (locked framing):**
- **Target architecture (V2)** — the next-generation product vision and approved decisions below. New modules must follow V2.
- **Legacy baseline (V1)** — the currently shipping implementation. V1 may continue via explicit compatibility paths until replacement milestones are approved.
- **Architecture approval does not authorize immediate implementation of every target feature.** Engineering proceeds only through independently approved phases.

Evidence of current V1 behavior is summarized in `docs/AGENTSUITE_ARCHITECTURE_DISCOVERY.md`. That discovery is descriptive of *today’s code*, not a license to treat catalog-stamping as the future contract.

---

## Product statement (V2 — authoritative)

AgentSuite is an **organizational intelligence and autonomous workflow orchestration platform**.

It ingests and continuously enriches organizational knowledge from company systems, understands company structure and operational relationships, discovers grounded problems and recurring responsibilities, and automatically synthesizes appropriate **agents** and **executable workflows**.

A company contains multiple **workspaces**. Each workspace may contain many repositories and resources from different connected systems.

An **Organizational Brain** combines LLM reasoning with deterministic grounding, capability validation, authorization, and policy enforcement. The brain can create:

1. **Persistent agents** for recurring operations.
2. **Problem-specific multi-agent workflows**.
3. **Workflow-local agents**.
4. Workflows that **reuse** existing persistent agents.
5. Proposed agents and workflows that reference **unavailable connectors** and become executable when requirements are satisfied (reconciliation — not silent fake success).

**Workflow creation must not depend on a fixed list of agent role identities.**

**Workflows and agents are both first-class product entities.** Workflows represent coordinated work; agents represent reusable or workflow-scoped reasoning capabilities.

The system must preserve **human oversight**, **external evidence validation**, and **least-privilege execution**.

### End-result goals (resume-ready — preserved)

- **Distributed & scalable**: async execution, horizontally scalable workers, bounded concurrency, rate limits, backpressure.
- **Reliable by design**: durable orchestration, retries/backoff, timeouts, idempotency keys, compensations where safe.
- **Governed autonomy**: dynamic policy/HIL, least-privilege tools, resource-level authorization, workflow-node scope reduction.
- **Verifiable outcomes**: agent/workflow claims must be supported by external evidence or fail validation (`PASS` / `FAIL` / `NO_EVIDENCE`).
- **Operational excellence**: append-only audit, observability, execution history, approvals inbox, reproducible workflows, explicit blocked states.

---

## Anti-example-coding rule (locked — whole system)

Examples anywhere (this doc, discovery notes, phases, chat, comments, demos) are **pedagogical only**.

- **Do not** implement features “for that example” or only along the example’s path (specific product names, a payment incident, a particular repository, mail→GitHub pairings, Notion doc updates, one smoke-repo story, one happy path).
- **Do** implement the **underlying concept**: general schemas, capability contracts, policies, workflow graphs, auditors, evidence contracts, and connector interfaces that remain correct when company, workspace, problem, agent set, or connector configuration changes.
- Organizational Brain discovery, agent synthesis, workflow synthesis, connector activation, authorization, HIL, validation, UI, and connector usage all inherit this rule.
- If a PR only works for the example case and would need a new `if`/branch for the next case, it is **wrong** under this Authority.
- The LLM must not invent unsupported capabilities or organizational facts merely to satisfy a demonstration.

---

## Non-goals

### Platform non-goals (preserved)
- Multi-tenant SaaS isolation (current product is **single tenant** unless a future Authority revision says otherwise).
- End-user “chatbot” experience (agents are reasoning/execution units, not chat personas).
- Replacing enterprise IAM; we implement scoped credentials and least privilege inside our app.
- Fabricated external execution or mock evidence for unavailable integrations.

### Explicitly not locked by this Authority (open / pending design)
- Specific graph database, vector database, or event-store product selection for the Living KG.
- Exact Workflow IR/DSL schema, compiler, and execution-state schema.
- Hot-install / plugin loader mechanics for connectors.
- Exact workspace-discovery algorithm (product vs department vs service vs other boundaries).
- Introducing LangGraph or any second durable orchestration system (default: **do not**).

---

## V1 legacy baseline vs V2 target (mandatory distinction)

### Current V1 (shipping legacy — compatibility only)

Working today (see discovery report):

- KG JSON ingest and **ephemeral inventory**.
- Product-based workspace provisioning.
- Hardcoded `SPECIALIZATION_CATALOG` and inventory-gated catalog agent stamping.
- Fixed `job_type` execution handlers; Agents SDK often wraps the same handlers.
- Temporal `CompanyRunWorkflow` / `ProductRunWorkflow` orchestration.
- Four executable connectors (GitHub MCP, Jira MCP, Gmail native, Calendar native).
- Workspace-level resource allowlists (not per-agent ACLs).
- Agent directory + run-based ops UI.
- Evidence validation (`PASS` / `FAIL` / `NO_EVIDENCE`) and HIL via Temporal signals.

### Target V2 (authoritative vision)

- Living organizational knowledge and problem discovery.
- Organizational Brain.
- Genuine dynamic agent identity and configuration (not catalog stamps).
- Persistent and workflow-local agent lifecycles; workflow-aware reuse.
- First-class dynamically synthesized workflows (definition ≠ execution).
- Dynamic capability registry and dormant connector-dependent nodes.
- Fine-grained agent/node resource permissions.
- Workflow revisioning and reconciliation.
- Workflow-centric “river” UI (plus Agents directory).

### Legacy assumptions that are NOT future requirements

These V1 behaviors are **legacy compatibility**, not V2 design goals. New V2 modules must not silently fall back to them:

- Fixed specialization identities / treating `SPECIALIZATION_CATALOG` as the complete agent universe.
- Product × catalog fan-out as the synthesis model.
- Agent mission text as presentation over fixed execution behavior.
- Treating `job_type` as the universal agent identity.
- Assuming all agent capabilities must be executable at synthesis time.
- Requiring full re-ingest solely to activate a newly available connector (V2: reconciliation).
- Treating workspace membership as sufficient resource permission.
- Treating independent jobs as equivalent to a synthesized workflow.
- Automatically creating agents for every inventory resource.
- Treating KG attention / `recommended_agent` hints as commands to create specific catalog roles.

Legacy execution paths may temporarily remain for product compatibility until explicit replacement milestones are approved. Do not silently rewrite working infrastructure merely because the target differs.

---

## Organizational hierarchy (V2 — approved)

**Company → Workspaces → Resources**

The company also owns or governs shared organizational knowledge, connector installations, permissions, policies, agents, and workflows.

### Workspace

A workspace is a **logical organizational or operational boundary**. It is **not** equivalent to a single repository.

One workspace may contain:

- Multiple GitHub repositories.
- Multiple Jira projects.
- Slack workspaces and channels.
- Gmail accounts, labels, or communication scopes.
- Calendars.
- Notion workspaces, databases, and pages.
- Resources from future connected systems.

Workspaces may represent products, departments, services, or other meaningful boundaries when justified by KG evidence or explicit user configuration.

**The precise workspace-discovery and boundary-selection algorithm is not finalized (open).**

### Resource and agent access rules (approved)

- An agent **may** work across multiple repositories within its **authorized** scope.
- Two agents in the same workspace **may** receive different resource permissions.
- Workflow nodes **may** receive **narrower** permissions than their underlying agents (intersection of agent authorization and invocation-specific grants).
- Cross-workspace workflows are a **target capability** and require **explicitly authorized resource grants**. KG relationships alone **never** grant access.
- Do **not** preserve any rule implying every repository becomes a separate workspace, or that agents automatically inherit unrestricted workspace access.

### V1 compatibility note

V1 stores multi-resource allowlists on the workspace (`repo_scope`, etc.) and largely shares them across agents. That is legacy behavior to evolve toward per-agent / per-node grants — not the V2 end state.

---

## Organizational Brain (V2 — approved subsystem)

The **Organizational Brain** transforms organizational knowledge into justified operational intelligence.

### Conceptual stages

1. Organizational understanding.
2. Evidence gathering and correlation.
3. Problem and recurring-responsibility discovery.
4. Opportunity assessment and prioritization.
5. Workflow planning.
6. Agent synthesis or existing-agent reuse.
7. Deterministic validation and authorization.
8. Draft persistence.
9. Policy-controlled activation.
10. Continuous reconciliation as knowledge or connector availability changes.

The brain **must** be able to conclude that **no new agent or workflow is justified**.

KG attention hints and `recommended_agent` labels are **evidence to evaluate**, not unconditional instructions to create agents.

### LLM responsibilities

- Interpret organizational context.
- Identify relationships and operational patterns.
- Form evidence-supported hypotheses.
- Discover problems and recurring responsibilities.
- Propose meaningful agent identities and missions (not limited to a fixed role catalog).
- Decompose problems into coherent workflows.
- Determine when an existing agent can be reused.
- Select desired capability classes.
- Propose execution paths, dependencies, and completion conditions.

### Deterministic responsibilities

- Validate structured data.
- Resolve and verify organizational resources.
- Check evidence provenance.
- Enforce capability contracts.
- Verify permissions and resource access.
- Enforce connector availability at execution.
- Validate workflow graph structure.
- Apply organizational policies.
- Enforce human approvals.
- Prevent unauthorized tool execution.
- Manage lifecycle transitions and reconciliation.
- Preserve reproducible execution and auditability.

### Anti-patterns (locked)

- Do **not** implement semantic problem discovery as a giant hardcoded keyword rules engine.
- Do **not** allow an LLM to grant itself permissions, invent executable capabilities, fabricate organizational facts, or bypass deterministic controls.

### LLM vs deterministic split (preserved and extended)

Determinism establishes **facts, bounds, and enforcement**. The LLM establishes **meaning, hypotheses, and proposed plans**. Auditors and policy engines decide what becomes executable.

Distinguish at all times:

- **Organizational facts** — entities/relationships supported by evidence.
- **Operational observations** — what happened in connected systems.
- **Reasoned hypotheses** — brain inferences with supporting evidence and uncertainty.

These categories must not be conflated in storage, UI, or authorization.

---

## Automatic discovery and policy-controlled activation (APPROVED)

The brain should automatically:

- Analyze available organizational evidence.
- Discover grounded operational problems.
- Identify recurring responsibilities.
- Generate **draft** agent definitions.
- Generate **draft** workflow definitions.
- Reconcile existing definitions against new knowledge.

Discovery and synthesis must **not** require manual prompting for every opportunity.

**Discovery, synthesis, activation, and external execution are distinct lifecycle events.**

Activation is controlled by **deterministic policy**:

- Low-risk operations may activate automatically when explicitly authorized by policy.
- Higher-risk operations require appropriate human approval.
- Missing permissions or connectors **block execution**; they must not fabricate success.
- An approved workflow definition does **not** imply blanket authorization for all future writes. Consequential tool calls remain subject to execution-time policy and approval checks.
- Do not assume all generated workflows should execute immediately.

---

## Unified agent model (APPROVED)

An agent is a **versioned, configurable reasoning unit**, not a directory label over fixed `job_type` handlers.

### Conceptual definition

- Stable identity.
- Name and mission.
- Reasoning instructions.
- Intended capabilities.
- Authorized tools.
- Resource scopes.
- Operational policies.
- Evidence requirements.
- Lifecycle configuration.
- Optional persistent state or memory.
- Origin and justification evidence.
- Execution/runtime configuration.

The agent runtime must support **materially different** reasoning and tool-use behavior within authorized capability boundaries.

### Agent lifecycles

**Persistent agents** — Long-lived definitions for recurring work (examples are illustrative, not a closed catalog: issue assignment, email support, PR review, meeting scheduling). Invoked via events, schedules, user requests, or workflows. **Persistent does not mean a continuously running LLM process.**

**Workflow-local agents** — Purpose-specific agents configured for a particular workflow or workflow revision.

**Shared agent invocation** — A persistent agent may serve as a node in one or more workflows. The workflow **must not** automatically inherit all permissions of that agent. Effective permissions = intersection of authorized scopes and invocation-specific grants.

All agent types share the same execution and authorization foundation. Agent **definitions** and **execution histories** must be distinguishable.

### V1 Director / catalog agents (legacy)

V1’s Director + fixed specializations (`GitHubPRReviewerAgent`, etc.) and Routing Auditor remain valid **compatibility** mechanisms. They are not the V2 definition of agent identity. V2 routing/planning is subsumed by the Organizational Brain + workflow graph; specialist reuse remains first-class.

---

## Dynamic workflow synthesis (V2 — approved product entity)

A **workflow** is a first-class product entity: an operational objective plus an executable dependency graph.

### A workflow may contain

- Agent execution nodes.
- Reused persistent-agent nodes.
- Deterministic tool-operation nodes.
- Triggers.
- Conditional branches / parallel branches / joins.
- Evidence validation nodes.
- Human approval gates.
- Connector availability gates.
- Completion and failure states.

### Each synthesized workflow must have

- Grounded purpose and supporting evidence.
- Defined scope and explicit capability requirements.
- Clearly defined node dependencies.
- Appropriate permissions; execution and approval policies.
- Completion conditions.
- Stable identity and revision history.

### Design rules

- Design coherent workflows around problems; do not generate unrelated agents and hope they collaborate.
- Not every node requires an LLM agent; keep deterministic operations deterministic when reasoning is unnecessary.
- Reuse existing agents without cloning identities.
- **Workflow definitions are separated from workflow executions.**

### Open (pending detailed design)

Exact Workflow IR/DSL, database schema, graph compiler, and execution state model. Do not treat unapproved schema fields as finalized Authority decisions.

### V1 Runs / Jobs (legacy)

V1 `Run` + `Job` records and Temporal Company/Product runs are the current execution substrate. They remain authoritative for V1 compatibility. V2 workflows compile/interpret onto Temporal-based infrastructure (see Orchestration); Runs/Jobs may map to executions of a workflow revision — exact mapping is pending design.

---

## Capability registry and connectors (V2 — approved direction)

### Distinctions the platform must make

1. Desired capability.
2. Declared connector/tool capability.
3. Installed connector.
4. Authenticated connector.
5. Authorized resource scope.
6. Currently executable capability.

The brain may propose agents/workflows requiring systems not yet connected. Retain those definitions in an explicit **blocked** state. When a compatible connector becomes available, **reconciliation** checks tool contract, credentials, permissions, and resources — only then may the node become executable. Do **not** require rediscovering/regenerating the entire workflow solely because a connector was installed.

**A connector installation must never silently expand an agent’s authorization.**

### Connector extensibility

Future connectors must be addable through a generalized capability/connector interface — **not** by hardcoding every system into a central specialization catalogue. Precise hot-install/plugin architecture is **not finalized (open)**.

### Current working connectors (V1 — preserve)

- GitHub via MCP (+ App/token helpers as implemented).
- Jira via MCP.
- Gmail via native Google APIs (OAuth).
- Google Calendar via native Google APIs (OAuth).

Slack, Notion, AWS, and others are **potential future integrations**, not claims of current executable support.

Preserve real connector execution and evidence validation. **No simulated success** for unavailable integrations.

### Evidence contracts (preserved; extensible)

Successful consequential writes require machine-checkable evidence. Canonical minimums for current job/capability types include:

- `github.create_issue` → `issue_url`, `repo`, `issue_number`
- `github.review_pr` → `pr_url`, `review_comment_urls[]` or `review_id`
- `github.create_or_update_workflow` → `repo`, `commit_sha`, `file_path`, `workflow_url`
- `jira.create_ticket` → `issue_key`, `browse_url`
- `jira.transition_ticket` → `issue_key`, `transition_id` (or changelog marker)
- `gmail.send_email` → `message_id`, `thread_id`
- `calendar.create_event` / `calendar.update_event` → `calendar_id`, `event_id`

New capabilities must define evidence contracts before they can succeed validation. Missing/unverifiable evidence must not `PASS`.

---

## Knowledge graph (V2 target + V1 reality)

### Living Organizational Knowledge Graph (target capability)

The future system must reason over:

- Organizational entities; workspace and resource relationships.
- Ownership and dependencies.
- Operational signals and events.
- Evidence and provenance.
- Problems and hypotheses; confidence and uncertainty.
- Changing organizational state and historical context.

Facts, observations, and hypotheses must remain distinguishable.

### Persistence architecture — NOT DECIDED

Do **not** lock Neo4j, a particular graph DB, vector DB, event store, or physical graph schema in this Authority.

- **PostgreSQL** remains the existing authoritative relational store for current operational records.
- **Redis** remains non-authoritative (cache, rate limits, optional locks).

KG storage, synchronization, versioning, temporal semantics, entity resolution, and search require a **separate architecture investigation**. Any database proposal must justify complexity against actual query/workload needs.

### V1 KG ingest (legacy compatibility)

V1 accepts graph JSON (`nodes[]` / `edges[]`) and flat `{company, products[]}` pastes; builds ephemeral inventory; stores raw text on context documents. Sample dumps are pedagogical, not a closed schema whitelist.

**Infer, do not obey blindly (preserved):** attention / `recommended_agent` strings are hints to evaluate, not Authority role commands. V2 strengthens this: hints never force catalog role creation.

---

## Canonical architecture and locked technology

### Core components (V2-oriented)

- **Control Plane API (FastAPI)** — company/workspace config, policies, approvals, agent and workflow definitions/executions, brain draft APIs, status for the frontend.
- **Organizational Brain** — discovery, synthesis, reconciliation (LLM + deterministic auditors).
- **Temporal (durable orchestration)** — workflow state, retries, timeouts, fan-out/fan-in, long-running execution, HIL pause/resume via signals. **Temporal remains the durable orchestration foundation for the target design.** Exact compilation/runtime pattern from workflow definitions → Temporal is **pending design**.
- **Execution plane (workers)** — Temporal activities: brain steps, agent execution (OpenAI Agents SDK), deterministic tool operations, validation.
- **Data plane** — PostgreSQL (authoritative operational records); Redis (non-authoritative support).
- **Capability registry + connectors** — installed/authenticated/authorized/executable distinctions; MCP and native adapters as appropriate.
- **Policy engine + HIL + independent validation** — preserved and strengthened.

### Technology decisions (locked unless a separate approved ADR changes them)

- **Agent runtime:** OpenAI Agents SDK (preferred reasoning/tool-execution runtime within authorized steps).
- **Workflow engine:** Temporal (Python `temporalio`). **Do not introduce LangGraph by default. Do not replace Temporal merely because dynamic workflows are required. Do not create two competing durable orchestration systems.**
- **API:** FastAPI.
- **Persistence:** Postgres + Redis (roles as above).
- **Connectors (current):** GitHub/Jira via MCP; Gmail/Calendar via native Google APIs with OAuth.

Existing deterministic job handlers should be evaluated for **reuse as capability implementations**, not treated as the complete universe of agent behavior.

### V1 Temporal workflows (legacy names — compatibility)

- `CompanyRunWorkflow` / `ProductRunWorkflow` / inbound Gmail & GitHub workflows / `ValidationWorkflow` remain the V1 execution path.
- V2 must not casually delete them without a replacement milestone; evolution should compile richer workflow definitions onto Temporal rather than inventing a second durable engine.

---

## Security and execution invariants (locked — preserve and strengthen)

- Least-privilege tool access.
- Resource-level authorization.
- Workflow-node-specific scope reduction.
- Execution-time permission checks.
- Policy-controlled activation.
- Human approval for consequential actions where required.
- Structured and validated tool arguments.
- External evidence for successful writes.
- Independent verification of consequential actions.
- Durable execution; timeouts and retries; idempotency.
- Explicit connector-blocked states.
- Append-only audit history.
- No fabricated external execution.
- No privilege escalation through LLM output.
- No automatic permission grants based solely on KG relationships.
- No silent authorization expansion after connector installation.
- Clear separation of observations, inferences, and verified facts.
- Canonical validation outcomes: **PASS**, **FAIL**, **NO_EVIDENCE**.
- Partial workflow execution must accurately distinguish completed, failed, blocked, and pending work.

### Human-in-the-loop and policy (preserved contract)

- Policies are changeable without redeploy and apply to new work.
- When approval is required: block → Approvals Inbox → approve/deny/edit → resume via Temporal signal with immutable approval record.
- Approved definitions ≠ blanket write authorization for all future tool calls.

### Optional Nalvis reliability layer (experiment — sandbox)

AgentSuite may optionally wrap selected consequential external mutations with **Nalvis** Effect Contracts for claim-gated dispatch and independent effect observation.

- **Preserved:** existing agents, Temporal Product/Company orchestration, connectors, business logic, policy engine, Approvals Inbox / HIL, and Validation Agent contracts.
- **Additive:** durable business operation identity (not `run_id`-only), signed grants bound to approved intent/scope, no blind redispatch of uncertain mutations, declared downstream `Requires` hold/release.
- **Infra:** separate Nalvis ledger database/schema; shared Temporal host with an isolated task queue (`nalvis-actions`). Do not merge Nalvis tables into the AgentSuite app schema.
- **Mode:** sandbox/experiment only until a separate production approval. No production mutations from this experiment path.
- **Evidence:** independent provider/harness readback must correlate the intended operation and verify intended properties; mutation responses are not authoritative evidence.

### Observability & audit (must-have)

- Append-only audit for state transitions and external tool calls.
- Distributed traces across API → Temporal → Activity → connector.
- Reconstructible execution timelines in the UI.

---

## Frontend vision (V2 target + V1 compatibility)

Frontend remains an **operations console**, not a chat UI.

### Target navigation

Company → Workspaces → Workflows → Agents → Resources and Integrations → Executions and Evidence → Policies and Approvals.

### Workflow river (UX concept — library not locked)

A workflow should be viewable as a flowing path of nodes (agents, deterministic ops, branches, joins, approvals, connector gates). Operators inspect purpose, evidence, stages, agents, scopes, blockers, live state, outputs/validations, approvals, and history.

Persistent agents remain independently discoverable in an Agents directory.

Do **not** lock React Flow, Cytoscape, or custom SVG without further evaluation. The river is a product UX concept.

### V1 UI surfaces (compatibility)

Context Studio, Projects/workspaces, Runs, Approvals, Policies, Integrations, Validation, Agents, Ops console inventory graph remain valid until workflow-centric UI milestones replace/extend them.

### Anti-fake-data rule (locked)

The ops console must not ship synthetic/seeded operational records (fake runs, agents, approvals, integrations health, validations, or fabricated workflow executions). Empty lists and explicit empty/error states are required when the control plane has no data. Parse-preview of operator-pasted input is allowed; inventing tenant history is not.

---

## Change control and implementation sequencing

### Anti-drift rule (preserved)

- Any change to scope, workflow semantics, evidence requirements, or UI product surfaces must update this doc in the same PR.
- “It works in code” is unacceptable if it violates this document.
- Any new implementation must identify which **approved** architectural decisions it implements.

### Authority precedence

The **V2 target architecture supersedes conflicting V1 product and synthesis assumptions**. Existing V1 functionality may continue through **explicit compatibility paths**.

### Phase 0 — Foundation and legacy isolation (authorized as the next engineering gate when separately kicked off)

- Create architecture branch.
- Isolate catalog-driven synthesis.
- Preserve working execution infrastructure.
- Introduce minimal boundaries.
- Add regression tests.
- Avoid unapproved database schemas.

**Do not start Phase 0 automatically from this Authority edit alone.** Phase 0 still requires an explicit engineering kickoff.

### Subsequent phases — NOT YET AUTHORIZED

Potential workstreams (not an approved sequence):

- Organizational Brain design.
- KG/database architecture analysis.
- Agent definition and lifecycle model.
- Workflow IR and compiler.
- Dynamic capability registry.
- Fine-grained authorization.
- Workflow execution runtime.
- Reconciliation.
- Workflow-centric frontend.

Database and KG storage architecture require separate analysis before commitment.

---

## Decision registry (quick reference)

### Approved in this Authority revision

- V2 product vision (org intelligence + workflow orchestration).
- Company → Workspaces → multi-resource hierarchy; per-agent / node scopes; explicit cross-workspace grants.
- Organizational Brain (LLM + deterministic) with draft→policy-controlled activation.
- Automatic discovery/synthesis with distinct activation/execution lifecycle.
- Unified agent model (persistent, workflow-local, shared invocation with reduced grants).
- First-class dynamic workflows (definition ≠ execution).
- Capability registry distinctions; dormant/blocked nodes; reconciliation on connector availability.
- Temporal remains durable orchestration foundation; OpenAI Agents SDK preferred agent runtime; no LangGraph-by-default; no dual durable engines.
- Security/evidence/HIL/anti-fake-data invariants preserved and strengthened.
- Workflow-centric UI vision (river concept; viz library open).
- Catalog-stamping and related V1 synthesis assumptions reclassified as legacy-only.

### Explicitly open / pending

- Workspace boundary discovery algorithm.
- Living KG physical storage and sync architecture.
- Workflow IR/DSL, schema, compiler, execution-state model.
- Connector hot-install / plugin loader design.
- Exact Temporal compilation pattern for V2 workflow definitions.
- Visualization library for the workflow river.
- Sequencing and milestones after Phase 0.

### Conflicting requirements reconciled

| Tension | Resolution in this doc |
|---------|------------------------|
| V1 fixed catalog vs V2 dynamic agents | Catalog/V1 Director paths = legacy compatibility; V2 forbids catalog-as-universe |
| Discovery asked for LangGraph evaluation | Authority locks Temporal; LangGraph not introduced by default |
| Living KG vs Postgres today | Living KG is target capability; physical store undecided; Postgres remains SoT for current ops records |
| Auto-discovery vs safety | Discovery/synthesis automatic; activation/execution policy-gated |
| Workspace multi-resource vs agent ACLs | Multi-resource workspaces approved; unrestricted inheritance forbidden; V1 shared allowlists = legacy |

No irreconcilable conflicts remain after this revision; open items are marked as pending design rather than forced choices.
