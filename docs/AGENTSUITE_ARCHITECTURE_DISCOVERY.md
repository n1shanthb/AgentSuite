# AGENTSUITE_ARCHITECTURE_DISCOVERY.md

**Investigation type:** Evidence-based technical due diligence (read-only)  
**Date:** 2026-11-16  
**Repository:** AgentSuite / Nalvis (`E:/agentsuite`)  
**Audience:** External architect designing next-generation architecture  
**Method:** Code and doc inspection; critical-path call-chain tracing. Tests and live connectors were **not** re-executed for this report unless noted.  
**Prior finding verified:** KG synthesis uses hardcoded `SPECIALIZATION_CATALOG` with inventory as instantiation gate (`portable_core/src/aip/kg/synthesizer.py`).

---

### 1. Executive Summary

AgentSuite is a **single-tenant, multi-product operations console** that ingests company knowledge-graph (KG) JSON, materializes **product workspaces** and **specialist agent records**, and executes **governed, evidence-validated jobs** across **GitHub, Jira, Gmail, and Calendar** using **Temporal** for durable orchestration and **PostgreSQL** as source of truth.

**Maturity:** Working v1 spine for ingest → Director route → policy/HIL → connector write → independent validation, with a React ops UI. Local infra is Docker Compose (Postgres/Redis/Temporal). There is **no** checked-in CI, Alembic migration system, Kubernetes/Vercel app deploy, or first-class persisted “workflow definition” product entity.

**Most significant architectural findings:**

1. **Agents are catalog stamps, not KG-invented programs.** Inventory decides *which* fixed specializations to create; role/tools/job types come from `SPECIALIZATION_CATALOG`. Runtime execution collapses to **`job_type` handlers**, optionally wrapped by OpenAI Agents SDK.
2. **Orchestration is Temporal run/job workflows**, not LangGraph and not a user-editable workflow graph. `CompanyRunWorkflow` fans out `ProductRunWorkflow` per workspace; HIL is a Temporal signal.
3. **Workspaces are product-scoped containers** with JSONB multi-resource allowlists (`repo_scope`, etc.). Multiple repos per workspace are schema-supported; **per-agent narrow resource ACLs are not**.
4. **The KG is not a persisted graph database.** Raw JSON is stored; ingest builds an ephemeral inventory and writes relational rows. No incremental graph sync from live connectors into a living KG.
5. **Unavailable connectors become `unsupported` stubs** at ingest time. There is **no automatic reconciliation** that activates stubs when a connector later appears without re-ingest (or equivalent re-synthesis).

Product claims in README/`AUTHORITY.md` about “LLM meaning layer” and “workforce discovery” are **partially true for presentation and selection**, overstated for **capability genesis**.

---

### 2. Repository Architecture Map

#### Top-level layout

| Path | Role |
|------|------|
| `apps/api/` | FastAPI control plane (HTTP, webhooks, tunnel) |
| `apps/worker/` | Temporal worker process |
| `portable_core/src/aip/` | Domain engine (KG, director, jobs, policy, ORM, connectors, LLM, Agents SDK wrap) |
| `frontend/` | React 19 + Vite ops console |
| `infra/` | Postgres init SQL, Temporal dynamic config |
| `scripts/` | Health, smoke, OAuth helpers |
| `demo/` | Sample KG, hackathon video tooling |
| `docs/` | SETUP / FEATURES / ARCHITECTURE |
| `docker-compose.yml` | Postgres 16, Redis 7, Temporal 1.27.2, Temporal UI |
| `AUTHORITY.md` | Scope/architecture contract (gitignored in this clone’s `.gitignore` but present locally) |

#### Runtime processes

```
Browser :5173 (Vite)
    → FastAPI :8000 (apps/api/main.py)
         → Postgres (runs/jobs/agents/…)
         → Temporal client (start workflows / signal HIL)
Temporal Worker (apps/worker/main.py)
    → Activities (aip.orchestration.activities)
         → Director / policy / execute / validate
         → Connectors (MCP GitHub/Jira, native Gmail/Calendar)
         → Redis rate limits
```

#### Entry points

- API: `uvicorn apps.api.main:app` — `apps/api/main.py` (`FastAPI` app, `_startup` → `init_db`)
- Worker: `python -m apps.worker.main` — registers workflows/activities from `aip.orchestration`
- Frontend: `frontend/src/main.tsx` → `App.tsx` (React Router)
- Infra: `docker compose up -d`

#### Key API surfaces (`apps/api/routes_control.py`, webhooks)

- `POST /api/context/ingest`, `GET /api/demo/state`, `DELETE /api/demo/state`
- `GET|POST /api/runs`, timeline, jobs, approvals decide (Temporal signal)
- Policies, validations, agents (+ guardrail CRUD)
- Webhooks: GitHub / Jira / Gmail (+ Gmail simulate)
- Integrations health, connector smoke, cloudflared tunnel

#### Temporal workflows (`portable_core/src/aip/orchestration/workflows.py`)

| Workflow | Purpose |
|----------|---------|
| `CompanyRunWorkflow` | Optional KG ingest activity; fan-out child `ProductRunWorkflow`; aggregate status |
| `ProductRunWorkflow` | Director → policy → draft → HIL wait → execute → validate |
| `ValidationWorkflow` | Standalone validation |
| `GmailInboundWorkflow` | Fetch mail facts → start company run |
| `GithubInboundWorkflow` | Normalize webhook → start company run |
| `HelloWorkflow` | Worker connectivity smoke (`apps/worker/`) |

#### Persistence

- ORM: `portable_core/src/aip/db/orm.py` — `create_all` via `schema.init_db` (**no Alembic**)
- Redis: health + `check_rate_limit` in execute path — **not** source of truth

#### LLM / Agents SDK

- `aip/llm/client.py` — OpenAI-compatible client (OpenAI or OpenRouter)
- `aip/runtime/agents_sdk.py` — optional `agents.Agent`/`Runner`; falls back to `execute_job_type`
- Optional install: `pip install -e ".[agents]"` (`openai-agents`)

#### CI / deploy

- **No `.github/workflows` found**
- **No Dockerfile / k8s / vercel.json** for the app; compose is infra-only

#### Diagram (logical)

```
Context Studio / Webhooks / POST /runs
            │
            ▼
     FastAPI control plane
            │
     ┌──────┴──────┐
     ▼             ▼
  Postgres      Temporal
     ▲             │
     │             ▼
     └──── Worker activities ──► Connectors (GH/Jira/Gmail/Cal)
                      │
                      ▼
                 Redis (rate limit)
```

---

### 3. End-to-End Runtime Trace

#### A. Onboarding / KG ingest (manual Context Studio)

Call chain:

`ContextStudioPage` → `store.ingestContext` → `HttpAdapter.POST /api/context/ingest` → `routes_control` → `aip.kg.persist.ingest_context`

Inside `ingest_context` (`portable_core/src/aip/kg/persist.py`):

1. `build_inventory_from_kg(raw)` — deterministic parse (`kg/inventory.py`)
2. For each product: upsert `WorkspaceRow` with JSONB scopes; `seed_workspace_policies`
3. `propose_agents_from_inventory(inv)` — catalog (+ optional LLM) (`kg/synthesizer.py`)
4. `audit_agent_proposals` — groundedness; restore catalog tools (`kg/auditor.py`)
5. Persist `ContextDocumentRow` (raw + parse_preview) and upsert `AgentRow` / synthesized guardrails
6. Stable agent id: `agt-{role}-{product}`

**User sees after ingest:** workspaces under Projects; agents directory; Ops console graph derived from live store (not a separate graph DB).

#### B. Manual company run

`POST /api/runs` → create `RunRow` → start Temporal `CompanyRunWorkflow` id `company-run-{run_id}`  
→ for each `workspace_id`: child `ProductRunWorkflow`  
→ `director_route_activity` → materialize `JobRow`s  
→ per job: `evaluate_policy_activity` → optional `create_hil_approval_activity` + `wait_condition(approval_decision)` → `execute_job_activity` → `validate_job_activity`  
→ `mark_run_status_activity`

#### C. Inbound event (example: GitHub)

`POST /api/webhooks/github` → start `GithubInboundWorkflow` → `normalize_github_webhook_signal_activity` → `start_company_run_from_signal_activity` → same company/product run path with `signal` payload for Director.

#### D. Execute job (identity vs behavior)

`execute_job_activity` → `execute_job_via_agents_runtime(job_type, action, agent_role=…)`  
→ optional Agents SDK LLM that only wraps **one** tool `execute_specialist_write`  
→ else `execute_job_type(job_type, …)` in `jobs/execute.py` (deterministic connector handlers)

**Conclusion:** Mission text does not drive a unique reasoning program; **job_type** does.

---

### 4. Data Model

#### Nouns (Postgres)

| Entity | Table | Notes |
|--------|-------|-------|
| Company | `companies` | Single-tenant practice: id often `"default"` |
| Context document | `context_documents` | Stores **raw KG text**, parse_preview JSONB |
| Workspace | `workspaces` | **1 row per product name**; scopes as JSONB lists |
| Agent | `agents` | role, tool_scope, workspace_ids[], status, activation, origin, specs |
| Guardrail | `agent_guardrails` | per-agent tool mode allow/hil/deny |
| Policy | `policies` | per `(workspace_id, action)` allow / hil_required / auto_merge |
| Run | `runs` | objectives, workspace_ids[], plan[], signal{}, temporal_workflow_id |
| Job | `jobs` | workspace_id, agent_id, job_type, requested_action, idempotency_key unique |
| Approval | `approvals` | HIL records; temporal_workflow_id for signaling |
| Validation | `validations` | PASS/FAIL/NO_EVIDENCE |
| Audit event | `audit_events` | timeline |
| Integration call | `integration_calls` | last success/error per connector name |

**No tables for:** workflow definitions, workflow nodes/edges, graph nodes/edges, connector installations, resource ACL per agent, Slack/Notion resources as first-class rows.

#### Answers to critical relationship questions

| # | Question | Answer | Evidence |
|---|----------|--------|----------|
| 1 | What creates a workspace? | KG ingest: one workspace per **product** in inventory | `persist.ingest_context` loops `inv.products` |
| 2 | Tied to product / repo / other? | **Tied to product** (`WorkspaceRow.product`); repos are scope lists | `orm.py` WorkspaceRow |
| 3 | ≥5 repos in one workspace? | **Yes (schema + ingest)** — `repo_scope` JSONB list | `orm.py` L62; persist collects all product repos |
| 4 | Can one agent access multiple repos? | **Effectively yes** — agent bound to workspace(s); auditor allows any repo in that workspace scope (no per-agent repo list) | `director/auditor.py` github scope check |
| 5 | Different agents in same workspace different repo access? | **No** — shared workspace `repo_scope`; agents differ by **tool_scope/job_type**, not repo ACL | schema + auditor |
| 6 | Workflow across workspaces? | **Parent run only** — `CompanyRunWorkflow` fans out children; each child is single-workspace. No cross-workspace job in one ProductRun | `workflows.py` L194–209 |
| 7 | Resources shared / duplicated / isolated? | Scopes **copied into workspace JSONB** (duplicated lists). Company-level connector credentials are **shared** via env/settings | config + persist |
| 8 | Where stored? | Postgres tables above; KG raw in `context_documents.raw` | orm |
| 9 | Schema vs app enforcement? | Multi-repo **allowed by schema**; narrow agent ACLs **only in app** (and currently absent). Smoke/app repos **extra allowlist in code** | `extra_github_repos_outside_kg` |
| 10 | Add repos/connectors after onboarding? | Re-ingest updates workspace scopes and re-upserts agents. **No live connector→KG sync.** Unsupported agents stay blocked until re-synthesis sees availability | synthesizer availability checks at propose time |

#### Hardcoded assumptions found

- Single company id `"default"` common path (`persist.ensure_company`)
- Smoke/default scope injection when KG lacks repos/calendars/email (`persist.py`)
- Smoke/App repo bypass of KG workspace scope for demos (`director/auditor.py`, `jobs/execute.py` `_smoke_repo_guard`)
- Executable connector set fixed: `EXECUTABLE_SYSTEMS` = github/jira/gmail/calendar (`evidence/contracts.py`)

---

### 5. Knowledge Graph Capabilities

#### What exists

- **Ingest formats:** Graph `{nodes[], edges[]}` and flat `{company, products[]}` (`kg/inventory.py`)
- **Deterministic inventory:** resources with `kind` (repo, jira_project, calendar, email_group, system, stakeholder, …), owner_product, evidence_path, attrs (including attention hints)
- **Connector availability probe:** credentials/flags → `ConnectorAvailability`
- **Parse preview** for UI
- **Provenance pointers:** `evidence_path` / origin `kgPaths` on agents — not a full graph store

#### What does **not** exist (after inspection)

- Dedicated graph DB / node-edge persistence tables
- Live collection from connected systems into KG
- Confidence scoring model
- Entity resolution service
- Incremental KG updates / sync
- Semantic clustering / “problem discovery” brain
- Query API over graph beyond inventory-at-ingest

#### Capability answers

| Question | Verdict |
|----------|---------|
| Inventory only vs ops problems/activities? | **Primarily inventory + attention hints.** Not a living ops problem graph |
| Repo–repo dependencies? | **Parse may see edges**, but not persisted as queryable dependency model for workflows |
| Correlate incident across GH/Slack/Jira? | **No** durable correlation layer; inbound signals start runs with ephemeral `signal` JSON |
| Ownership / team responsibilities? | **Partial** — owner_product / stakeholders in inventory attrs |
| Unavailable systems? | **Yes** — system nodes → unsupported stubs |
| Facts vs LLM inferences? | **Intended split** (inventory deterministic; LLM synthesis/routing optional). LLM outputs are not stored as separate inference graph |
| Source evidence links? | **Partial** — paths/signals on agent origin; raw doc retained |
| Semantic clustering / problem discovery? | **Not found** as implemented subsystem |

#### Graph → agent transformation (verified)

`raw` → `build_inventory_from_kg` → `propose_agents_from_inventory` (floor recommendations + `_propose_via_catalog` / `_propose_via_llm`) → `audit_agent_proposals` → `AgentRow` upsert.

Ops UI “Company knowledge graph” (`frontend` ops panels / `opsGraph.ts`) **rebuilds a visualization from live workspaces/agents/integrations**, not from a stored KG topology.

---

### 6. Agent Synthesis and Lifecycle

#### Verified prior finding

**Confirmed.** Executable agents are instantiations of `SPECIALIZATION_CATALOG` gated by inventory + connector availability. Auditor restores catalog `tool_scope` / `job_types` / `guardrails` for catalog roles (`kg/auditor.py`).

#### Mechanisms

| Mechanism | Location | Behavior |
|-----------|----------|----------|
| Catalog fan-out | `synthesizer._propose_via_catalog` | product × catalog entry if resource/system present |
| Recommendation floor | `_propose_from_recommendations` | maps `recommended_agent` tokens → catalog roles |
| LLM propose | `_propose_via_llm` | starts from catalog base; may tweak mission/rationale; extras mostly stubs |
| Auditor | `kg/auditor.py` | reject ungrounded; force catalog tools |
| Persist | `kg/persist.py` | stable ids; replace synthesized guardrails |
| ValidationAgent | always if any connector available | read-only |

#### Dynamic vs fixed vs presentation

| Aspect | Classification |
|--------|----------------|
| Which agents appear | **Dynamic selection** from inventory |
| Role / tools / job types | **Fixed catalog** |
| Name/mission | **Mostly template**; LLM may edit mission text |
| Unsupported Slack/AWS/… | **Dynamic stubs**, empty tools |
| UI metrics / origin story | **Presentation** over stamped agents |
| Runtime strategy | **Shared job_type handlers** |

#### Lifecycle

- **Create:** ingest synthesis only (no `POST /api/agents` create found)
- **Update:** re-ingest upsert by stable id; guardrail CRUD via API
- **Delete agent:** not a first-class product API in inspected routes (guardrail delete exists)
- **Activation when connector appears:** requires **re-propose** (re-ingest); no background reconciler found that flips `blocked_missing_connector` → `ready` solely from health probe changes

#### Manual / user-defined agents

Not supported as a first-class create path in control API (inspect: agents GET + metrics + guardrails only).

---

### 7. Connector and Tool Infrastructure

#### Today’s connectors

| System | Implementation | Auth | Operational path |
|--------|----------------|------|------------------|
| GitHub | MCP + GitHub App / token helpers | App PEM / PAT | Writes via `jobs/execute.py` + MCP client |
| Jira | MCP (Atlassian) | token + cloud id | create/transition handlers |
| Gmail | Native Google APIs | OAuth refresh | send + inbound watch/simulate |
| Calendar | Native Google APIs | OAuth | create/update events |
| Slack/Notion/AWS/… | **KG stubs only** | none | non-executable agents |

#### Registration / discovery

- **Not a pluggable connector marketplace.** Systems are coded modules + `EXECUTABLE_SYSTEMS` / evidence contracts.
- Tool “schemas” for agents are **string job_type allowlists**, not independently versioned capability manifests for hot-install.
- MCP used for GitHub/Jira tool transport (`connectors/mcp_client.py`, providers under `connected_systems/`).
- **Cannot install a new connector without code + redeploy** (and evidence contract + execute/validate handlers + policy seeds).

#### Permissions / tools

- Agent gets **selected job types** from catalog, not entire GitHub API surface.
- Workspace scope enforced in **Routing Auditor** (and smoke guards at execute).
- Policy engine: workspace-level allow/deny/HIL per action (`policy/engine.py`).

#### Auth expiry / disconnect

- Health/smoke surfaces OAuth/config errors (e.g. Gmail refresh).
- No investigated automatic pause-all-jobs-on-revoke orchestrator beyond failing activities/connector calls.
- Disconnect ≠ schema uninstall; stubs remain until re-ingest changes status.

#### Desired job requiring unavailable connector

- Can **represent** as unsupported agent / rejected route.
- **Cannot** auto-activate later via reconciliation-only (gap vs proposed architecture D).

---

### 8. Runtime and Workflow Orchestration

#### What an “agent” is at runtime

**Primarily (C) wrapper around predefined job handlers**, with **(B) stored configuration** (role, tool_scope, workspace_ids), optionally **(A)-flavored** Agents SDK loop that still calls one write tool.

Two agents with different missions **do not** get materially different tool-use strategies unless routed to **different job_types**. Mission is not a separate policy/prompt program with distinct tool graphs.

#### Durable execution

- **Temporal** owns run durability, retries, child workflows, HIL `wait_condition`
- Idempotency keys on jobs (`jobs/idempotency.py`, unique constraint)
- Validation re-fetches external evidence (`jobs/validate.py`)

#### Multi-agent coordination

- **Director selects multiple jobs**; ProductRun executes them **sequentially** in a for-loop (`workflows.py`)
- **No agent-to-agent handoff protocol**, no LangGraph (forbidden key in legacy spec validation; **no LangGraph dependency/usage found**)
- **No persisted workflow definition DAG** — only Temporal workflow classes + Run/Job rows

#### Event triggers / schedules

- Webhooks → inbound Temporal workflows → company run
- **No general scheduler/cron subsystem** found for recurring ops beyond connector watches

#### Pause on unavailable connector mid-workflow

- Unsupported agents rejected at routing time
- Mid-run connector failure → activity failure / job fail paths; **not** a first-class “blocked node awaiting connector” workflow state machine for dynamic capability registry

#### OpenAI Agents SDK vs Temporal

- Temporal = orchestration spine (keep)
- Agents SDK = thin optional execute wrap (not the workflow engine)
- Introducing LangGraph would **duplicate** Temporal’s durable state/HIL niche unless carefully scoped to in-activity reasoning only

---

### 9. Frontend Architecture

#### Stack

React 19, React Router 7, Zustand store, Vite proxy `/api` → `:8000`, Tailwind 4.

#### Routes (`frontend/src/App.tsx`)

| Route | Page |
|-------|------|
| `/ops` | Ops console (graph, agents strip, Temporal timeline) |
| `/context` | Context Studio ingest |
| `/integrations` | Connector health / tunnel |
| `/projects` | Workspace list |
| `/projects/:id` | Overview, Runs, Approvals, Policies, Validation, Agents |

#### State / API

- `useDemoStore` + `HttpAdapter` (`frontend/src/lib/api/http-adapter.ts`)
- Anti-fake-data: empty seed (`lib/demo/seed.ts`)

#### Visualization

- Ops graph: **custom SVG layout** (`lib/opsGraph.ts`, `KnowledgeGraphPanel`) — **no** React Flow / Cytoscape / D3 dependency in `package.json`
- Run detail: timeline/jobs UI — not a workflow node editor

#### UX assumptions

- **Agents + Runs + Approvals + Validation** are primary objects
- **Workflows as editable product entities** are not present
- Graph is **ops inventory visualization**, not workflow river

#### Reuse for workflow-centric UI

- Timeline / approval / validation presentation patterns reusable
- Custom SVG graph layout experience exists but is **inventory-oriented**
- **No** node-editor infrastructure ready for workflow authoring

---

### 10. Persistence and Security

#### Schema capability matrix (for proposed future)

| Need | Verdict | Limitation |
|------|---------|------------|
| Persistent reusable agents | **Supported** | `agents` table |
| Workflow-local agents | **Unsupported** | No workflow-scoped agent entity |
| Agents shared across workflows | **N/A / Partial** | No workflow defs; agents shared across runs by id |
| Multiple repos per workspace | **Supported** | `repo_scope` JSONB |
| Narrow permissions per agent | **Partial** | tool_scope yes; **resource ACL no** |
| Workflow-specific permission reductions | **Unsupported** | Policies are workspace-action level |
| Dynamically composed workflows | **Unsupported** as product entity | Temporal classes fixed |
| Workflow graph nodes/edges | **Unsupported** | |
| Workflow execution state | **Partial** | Run/Job/Temporal history — not workflow-def instances |
| Connector-dependent dormant agents | **Partial** | `unsupported` / `blocked_missing_connector` at ingest |
| Blocked workflow nodes awaiting connector | **Unsupported** | |
| Stable workflow identity | **Partial** | Stable Temporal workflow ids for runs; not versioned defs |
| Versioned workflow definitions | **Unsupported** | |
| Historical executions | **Supported** | runs/jobs/validations/audit |
| Cross-workspace resource refs | **Partial / Unsafe** | Parent multi-workspace fan-out; no explicit cross ACL model |
| Problem evidence provenance store | **Partial** | validations + origin paths; not problem clusters |

#### Migrations

- `Base.metadata.create_all` only — **dangerous for production evolution**
- Stable string PKs (`agt-…`, `ws-…`) couple synthesis naming to identity

#### Security / trust boundaries

| Control | Enforced? | Where |
|---------|-----------|-------|
| Connector credentials | Env/settings; not per-workspace vault | `aip/config.py` |
| Workspace write scope | **Yes** at routing (+ smoke exceptions) | `director/auditor.py` |
| Tool allowlist | **Yes** at routing | auditor |
| Policy allow/deny/HIL | **Yes** before execute | `policy/engine.py` + ProductRunWorkflow |
| LLM cannot freely expand tools | **Mostly** — execute uses approved action; SDK tool still calls `execute_job_type` | `agents_sdk.py` |
| Cross-workspace agent writes | **Constrained** to child workspace scope | fan-out design |
| HIL for consequential writes | **Yes** (defaults HIL on many writes) | policy seeds |
| Prompt injection / untrusted connector content | **Limited** — structured actions + drafting; not a full mediation framework | draft/execute |
| Validate tool args | **Partial** — handler-level + evidence contracts | execute/validate |
| LLM modify own permissions | **No API** to self-elevate tool_scope mid-run found | |

Documented Authority policies align reasonably with enforced HIL/evidence; **resource-level least privilege per agent** is weaker than Authority rhetoric.

---

### 11. Proposed Architecture Gap Matrix

#### A. Organizational intelligence brain

| Dimension | Assessment |
|-----------|------------|
| Current | Inventory + optional LLM for agent proposals / Director routing — **not** problem clustering brain |
| Evidence | `kg/synthesizer.py`, `director/router.py`; no problem entity |
| Reuse | Inventory, LLM client, Director auditor patterns |
| Missing | Problem model, evidence grouping, “do nothing” decision object |
| Difficulty | **High** (new domain + UI + persistence) |
| Evolve vs replace | **Extend** control plane; don’t replace Temporal |

#### B. Two agent lifecycles (persistent + workflow-local)

| Dimension | Assessment |
|-----------|------------|
| Current | Persistent catalog agents only |
| Reuse | `agents` table, guardrails, metrics |
| Missing | Workflow-local agent scope, binding to workflow nodes |
| Difficulty | **Medium–High** (schema + synthesis + UI) |
| Risk | Identity explosion if every workflow clones agents |

#### C. Workflow-first synthesis

| Dimension | Assessment |
|-----------|------------|
| Current | Job lists inside Temporal ProductRun — **not** synthesized workflow graphs |
| Reuse | Director job proposals as proto-nodes; Temporal for execution |
| Missing | Workflow DSL/schema, dependencies, branches, completion conditions as data |
| Difficulty | **High** |
| Risk | Duplicating Temporal if LangGraph used as outer orchestrator |

#### D. Dynamic capability registry + dormant activation

| Dimension | Assessment |
|-----------|------------|
| Current | Fixed `EXECUTABLE_SYSTEMS` + evidence contracts; stubs at ingest |
| Missing | Hot registry, install without redeploy, reconciler |
| Difficulty | **High** (platform change) |
| Evolve | Start with reconciler on re-probe **before** full hot-plugins |

#### E. Unified multi-repo workspaces + narrow agent access

| Dimension | Assessment |
|-----------|------------|
| Current | Multi-repo workspace **yes**; narrow agent resource ACL **no** |
| Difficulty | **Medium** (add agent resource allowlists; enforce in auditor + execute) |
| Cross-workspace workflows | Needs explicit grant model — **new** |

#### F. LangGraph + Agents SDK + keep connectors

| Dimension | Assessment |
|-----------|------------|
| Current | Temporal + optional Agents SDK + connectors |
| LangGraph fit | Useful **inside** an activity for branching reasoning; **poor replacement** for Temporal durability/HIL already implemented |
| Cost | Dual orchestration confusion, double checkpoint semantics |
| Recommendation posture | **Challenge default** — prefer Temporal as outer bus |

#### G. Workflow-centric UI

| Dimension | Assessment |
|-----------|------------|
| Current | Ops inventory graph + run timeline |
| Reuse | Timeline, approvals, validation drill-downs |
| Missing | Workflow canvas/editor, node state, blockers |
| Difficulty | **High** frontend; depends on C |

#### Hidden limitations / conceptual risks in the proposal

1. Treating “agents” as the unit of novelty when **execution is job_type-centric** will recreate today’s illusion unless runtime changes.
2. Workflow-first without a **capability/evidence contract registry** recreates unbounded LLM plans the auditor currently prevents.
3. Auto-activation of dormant nodes needs **security review** (who approved scopes when connector appears?).
4. Multi-workspace rivers need **explicit trust boundaries** the current fan-out does not model.
5. Replacing Temporal with LangGraph for HIL/durability would discard battle-tested paths already shipping.

---

### 12. Reusable Assets vs Required Changes

| Subsystem | Classification |
|-----------|----------------|
| Temporal Company/Product/Inbound workflows | **Preserve / Extend** |
| Evidence contracts + ValidationAgent path | **Preserve** |
| Policy engine + HIL signal approvals | **Preserve / Extend** |
| Postgres run/job/approval/validation model | **Extend** |
| Connector execute/validate handlers (GH/Jira/Gmail/Cal) | **Preserve / Extend** |
| Routing Auditor scope checks | **Extend** (add per-agent resource ACL) |
| KG inventory parser | **Extend** (not a full brain) |
| SPECIALIZATION_CATALOG synthesizer | **Refactor** (selection OK; genesis insufficient for proposal) |
| OpenAI Agents SDK wrap | **Extend** carefully (keep deterministic fallback) |
| React ops console / HttpAdapter | **Extend** |
| Ops SVG inventory graph | **Needs investigation** for workflow UI (likely **Replace** for workflow editor) |
| Redis rate limits | **Preserve** |
| `create_all` schema bootstrap | **Replace** with migrations |
| Capability hot-install registry | **New subsystem** |
| Workflow definition store + engine productization | **New subsystem** (or Temporal-as-impl detail) |
| Problem discovery brain | **New subsystem** |
| LangGraph as outer orchestrator | **Needs investigation** — likely **avoid duplication** |

---

### 13. Architectural Risks and Unknowns

**Risks**

- Stable string IDs and catalog coupling make synthesis evolution brittle
- Smoke/app allowlists weaken “KG is truth” narrative in demos/prod confusion
- No CI → regressions in auditor/evidence easy to miss
- Single-tenant assumptions baked into `"default"` company paths
- Gmail OAuth expiry operational fragility
- Dual orchestration (if LangGraph added) risk

**Unknowns / uninspected**

- Full MCP tool surface negotiation edge cases
- Production secret management practices beyond `.env`
- Live Pub/Sub Gmail reliability vs simulate path
- Complete `legacy_harvest/` residual usage
- Whether private/local mock overlays remain in any deployed frontend builds
- Load/perf characteristics of sequential job loop vs parallel
- Exact frontend OpsConsole mock overlay state in current working tree vs committed code (local-only mock was previously used)

---

### 14. Recommended Decision Sequence

Resolve **before** implementation:

1. **Orchestration boundary:** Temporal remains system-of-record for durable runs/HIL — yes/no? (Evidence: existing ProductRunWorkflow.)
2. **Agent ontology:** Is an agent a **config+allowlist** or a **program**? If config, stop promising KG-invented behavior without runtime changes.
3. **Workflow as data:** Persist workflow definitions or keep Temporal-only implicit workflows?
4. **Permission model:** Workspace-scoped vs per-agent resource ACL vs workflow-reduced scopes — pick enforcement points (auditor + execute).
5. **Connector extensibility:** Code-deployed modules vs hot capability registry — decide security model for activation.
6. **KG role:** Inventory snapshot vs continuous org brain — affects storage and sync investment.
7. **UI center of gravity:** Agent directory vs workflow river — drives frontend architecture.

Each decision should cite: schema tables impacted, Temporal contract, auditor invariants, evidence contracts.

---

### 15. Source Evidence Appendix

| Claim | Location |
|-------|----------|
| Catalog specializations | `portable_core/src/aip/kg/synthesizer.py` `SPECIALIZATION_CATALOG` ~L37–113; `_propose_via_catalog` ~L328–367 |
| LLM veneer over catalog | `synthesizer._propose_via_llm` ~L444–503 |
| Auditor restores tools | `portable_core/src/aip/kg/auditor.py` ~L44–72 |
| Ingest → workspaces/agents | `portable_core/src/aip/kg/persist.py` `ingest_context` |
| Workspace multi-scope JSONB | `portable_core/src/aip/db/orm.py` `WorkspaceRow` L54–67 |
| Jobs + idempotency | `orm.py` `JobRow` L141–167 |
| Company/Product Temporal fan-out | `portable_core/src/aip/orchestration/workflows.py` L48–234 |
| HIL wait + signal | `workflows.py` `ProductRunWorkflow` L108–119; signal L53–55 |
| Execute via Agents SDK / fallback | `portable_core/src/aip/runtime/agents_sdk.py` |
| Job type handlers | `portable_core/src/aip/jobs/execute.py` `execute_job_type` |
| Evidence contracts | `portable_core/src/aip/evidence/contracts.py` |
| Routing scope audit | `portable_core/src/aip/director/auditor.py` `audit_routing` |
| Policy defaults | `portable_core/src/aip/policy/engine.py` |
| API routes | `apps/api/routes_control.py`, `apps/api/main.py` |
| Worker registration | `apps/worker/main.py`, `aip/orchestration/__init__.py` |
| Frontend routes | `frontend/src/App.tsx` |
| Ops graph (no React Flow) | `frontend/src/lib/opsGraph.ts`; `frontend/package.json` deps |
| Schema create_all | `portable_core/src/aip/db/schema.py` |
| LangGraph not used (forbidden legacy key only) | `portable_core/src/aip/contracts/spec_validation.py` L14–22 |
| Compose infra | `docker-compose.yml` |

#### Critical call chains

**Ingest:**  
`POST /api/context/ingest` → `persist.ingest_context` → `build_inventory_from_kg` → `propose_agents_from_inventory` → `audit_agent_proposals` → `AgentRow`/`WorkspaceRow`

**Run:**  
`POST /api/runs` → Temporal `CompanyRunWorkflow` → `ProductRunWorkflow` → `director_route_activity` → `evaluate_policy_activity` → (`create_hil_approval_activity` + signal) → `execute_job_activity` → `execute_job_via_agents_runtime` → `execute_job_type` → `validate_job_activity`

**Inbound GitHub:**  
`POST /api/webhooks/github` → `GithubInboundWorkflow` → normalize → `start_company_run_from_signal_activity` → same run chain

---

## Closing (required)

### 1. The five most important discoveries

1. Agents are **inventory-gated catalog stamps**; KG does not invent executable capability.
2. Runtime behavior is **`job_type`-centric**, not mission-centric.
3. Durable orchestration and HIL already exist via **Temporal**, not LangGraph.
4. Workspaces support **multi-repo JSONB scopes**, but **not per-agent resource ACLs**.
5. KG raw is stored; there is **no living graph DB** or connector-driven KG sync.

### 2. The five biggest architectural obstacles

1. Closed `EXECUTABLE_SYSTEMS` + hardcoded execute/validate/policy surfaces block dynamic connectors.
2. No workflow-definition persistence or productized workflow graph.
3. No reconciler for dormant agents/nodes when connectors appear.
4. Schema bootstrapped with `create_all` — weak migration story for redesign.
5. Dual-orchestration risk if LangGraph is introduced as a second durable engine.

### 3. The five most valuable reusable components

1. Temporal Company/Product/Inbound workflow + activity split  
2. Evidence contracts + validation re-fetch pipeline  
3. Policy engine + Approvals inbox + Temporal signal HIL  
4. Routing Auditor groundedness checks  
5. Portable connector execute paths (GitHub/Jira/Gmail/Calendar) + control-plane API/UI

### 4. Architectural decisions before implementation

1. Temporal as outer orchestrator — keep or replace?  
2. Agent = config vs program?  
3. Workflow-as-data model and versioning?  
4. Permission granularity (workspace vs agent vs workflow node)?  
5. Connector plugin model and activation authority?  
6. KG as snapshot inventory vs continuous brain?  

### 5. Evidence missing from this investigation

- Fresh live connector smoke / Pub/Sub proof in this session  
- Production deployment topology and secrets manager  
- Exhaustive frontend component inventory beyond routing/store/ops graph  
- Performance under parallel jobs  
- Complete review of `legacy_harvest/` and all scripts  
- Confirmation of whether any local Ops mock overlay is active in the running frontend process  

---

*End of discovery report. No code, schemas, or dependencies were modified for this investigation.*
