# AGENTSUITE_V2_CONTRACT_DESIGN.md

**Phase:** 1 — Agent, Workflow & Capability Contract Design  
**Status:** **Design-reviewed** (provisionally approved) — **not implemented**  
**Revision date:** 2026-11-17 (targeted corrections post provisional approval)  
**Inputs:** Local Authority (V2 vision, gitignored), `docs/AGENTSUITE_ARCHITECTURE_DISCOVERY.md`, `docs/ARCHITECTURE_V2_FOUNDATION.md`, Phase 0 `aip.architecture.*`, V1 ORM/policy/evidence/Temporal/Agents SDK, architecture review feedback  

**Label legend**

| Label | Meaning |
|-------|---------|
| **Approved** | Decided by Authority and/or this architecture review |
| **Recommended** | Proposed here; still needs explicit approval before implementation |
| **Open** | Unresolved; must not be treated as decided |
| **V1-compat** | Shipping legacy constraint; change only with a migration plan |

This document defines **logical contracts only**. It does not authorize ORM tables, migrations, compilers, product code, or the database phase. Phase 1 does **not** automatically authorize Phase 2+.

---

## 0. Review status — what is locked vs open

### 0.1 Approved by this review

| # | Decision | Label |
|---|----------|-------|
| 1 | Immutable `AgentRevision` / `WorkflowRevision` with **opaque stable identities** (`agent_id`, `workflow_id`, `revision_id`) | **Approved** |
| 2 | Effective authorization = scoped grants ∩ intersection + **explicit denials** + **explicit cross-workspace** authorization; workspace membership is **not** a grant; missing auth **fails closed** | **Approved** |
| 3 | `CapabilitySpec` abstracts desired capabilities from connector implementations | **Approved** |
| 4 | `BrainProposalPackage` includes explicit **`no_automation`** | **Approved** |
| 5 | Every run **pins** an immutable workflow `revision_id` | **Approved** |
| 6 | Workflow graphs are **acyclic (DAG)** as the initial default | **Approved** |
| 7 | Logical agent/workflow/capability/BrainProposalPackage contracts (incl. three state machines, IR dataflow, reuse matrix, multi-axis readiness) as Phase 1 foundation | **Approved** (design-reviewed) |
| 8 | Idempotency key identifies the **logical operation**, not the retry attempt | **Approved** |
| 9 | Required/optional branch, join, skip, connector-wait, and evidence semantics in §4.5–4.6 | **Approved** |
| 10 | Problem **fingerprints** are deduplication signals; **subject_id** is the stable identity | **Approved** |

### 0.2 Explicitly undecided (do not treat as approved)

| Topic | Status |
|-------|--------|
| Temporal **IR interpreter** vs **compilation** strategy | **Open** (interpreter remains preferred for evaluation only) |
| Physical KG / database architecture | **Open** |
| Agent memory persistence | **Open** |
| Connector hot-install mechanism | **Open** |
| Exact persistence / ORM schemas | **Open** |

### 0.3 Remaining **Recommended** items (implementation ADR later)

See §18. Non-blocking for design-reviewed status; must be decided before coding those surfaces.

---

## 1. Executive summary

V1 agents are catalog stamps executed as `job_type` handlers. V2 requires **versioned definitions** the Organizational Brain can draft, auditors can ground, and a future Temporal-based executor can run — without a fixed specialization catalog.

**Design-reviewed contract stack** (**Approved** foundation; not implemented)

1. **AgentDefinition + AgentRevision** — opaque stable id; immutable revisions; persistent or workflow-local; typed IO; capabilities; grants; origin evidence.  
2. **WorkflowDefinition + WorkflowRevision (IR)** — DAG with typed IO, bindings, artifacts, required/optional branches, joins, gates, evidence; **never** conflated with run state.  
3. **CapabilitySpec** + **multi-axis readiness** — installation, authentication, health, version compatibility, resource authorization, and policy readiness evaluated independently.  
4. **EffectiveAuthorization** — membership ≠ grant; fail closed; intersection + deny-wins; issuer-scoped cross-workspace grants; rechecked every tool call.  
5. **BrainProposalPackage** — stable `subject_id`, fingerprints as dedupe signals only, evidence freshness, lineage, merge/split, `no_automation`.  
6. **Three separate state machines** — Definition lifecycle ≠ Capability readiness ≠ Execution status.  
7. **Logical-operation idempotency** — retry `attempt` never alters the idempotency key.

**Phase 0 bridge:** `LegacyCatalogAgentSynthesizer` / `FutureOrganizationalBrainSynthesizer` remain the isolation boundary; these contracts are what a future Brain must emit.

---

## 2. Three independent state machines

**Failure of the prior draft:** a single diagram moved a workflow definition into `running` when execution started. That conflates product entity lifecycle with a run. (**Corrected below — Recommended for approval.**)

### 2.1 Machine A — Definition lifecycle (AgentDefinition / WorkflowDefinition)

Applies to the **stable product entity** and which **revision** is current for activation. It does **not** change when a run starts.

| State | Meaning |
|-------|---------|
| `proposed` | Present only inside a BrainProposalPackage / awaiting audit |
| `draft` | Audited or human-authored; not activated for new triggers |
| `active` | Eligible to be triggered / invoked (subject to readiness & policy) |
| `disabled` | Operator/policy suspended; revisions retained |
| `retired` | Superseded or obsolete; no new invocations |

```mermaid
stateDiagram-v2
  [*] --> proposed
  proposed --> draft: audit_accept
  proposed --> [*]: audit_reject_or_no_automation
  draft --> active: activation_policy_pass
  draft --> disabled: operator_or_policy
  active --> disabled: suspend
  disabled --> active: resume
  active --> retired: supersede_or_obsolete
  draft --> retired: never_activated_and_abandoned
  retired --> [*]
```

**Notes**

- Starting a `WorkflowRun` leaves the definition in `active` (or whatever it was).  
- “Blocked on capability” is **not** a definition lifecycle state; it is Machine B / Machine C.  
- Optional display flag `invocation_eligible = (lifecycle==active) AND readiness_ok` may be derived — it is not a fourth lifecycle state. **Recommended.**

### 2.2 Machine B — Capability / connector readiness (multi-axis)

Not a single linear chain. Each axis is evaluated independently; **executable** is a derived conjunction. **Recommended.**

| Axis | Values (illustrative) | Independent of |
|------|----------------------|----------------|
| `installation` | `absent` \| `present` | auth, grants |
| `authentication` | `none` \| `valid` \| `expired` \| `revoked` | install (may be present but revoked) |
| `health` | `unknown` \| `healthy` \| `degraded` \| `unreachable` | grants |
| `version_compatibility` | `compatible` \| `incompatible` \| `unknown` | auth |
| `resource_authorization` | `none` \| `partial` \| `sufficient` for requested resources | connector health |
| `policy_readiness` | `denied` \| `hil_required` \| `allowed` | connector install |

```text
executable(capability, resources, action_context) :=
  installation == present
  AND authentication == valid
  AND health ∈ {healthy, degraded}   # Open: whether degraded allows writes
  AND version_compatibility == compatible
  AND resource_authorization == sufficient
  AND policy_readiness ∈ {allowed, hil_required}
```

If `policy_readiness == hil_required`, the capability is *conditionally* executable only after HIL approval for that invocation.

**Derived readiness for a definition/revision** (not a lifecycle state):

| Derived | Meaning |
|---------|---------|
| `ready` | All required capabilities executable (or hil-gated) for declared grants |
| `partially_ready` | Some branches/nodes ready; others not |
| `not_ready` | Critical path cannot execute |

### 2.3 Machine C — Execution status (WorkflowRun / NodeRun / AgentInvocation)

Independent of definition lifecycle.

**WorkflowRun status**

| State | Meaning |
|-------|---------|
| `pending` | Created; not started |
| `running` | At least one node in progress |
| `awaiting_hil` | Blocked on approval signal |
| `awaiting_capability` | Blocked on readiness axis(es) |
| `awaiting_join` | Waiting for parallel branch completion per join policy |
| `succeeded` | Completion condition satisfied |
| `failed` | Failure condition / unrecoverable node failure |
| `cancelled` | Operator or policy cancel |
| `partially_completed` | Terminal with intentional incomplete branches (per IR policy) |

**NodeRun status**

| State | Meaning |
|-------|---------|
| `pending` \| `ready` \| `running` | Scheduling |
| `succeeded` \| `failed` \| `skipped` | Terminal for node |
| `awaiting_hil` \| `awaiting_capability` | Wait states |
| `uncertain_side_effect` | External write may have occurred; evidence incomplete (**Recommended**) |

```mermaid
stateDiagram-v2
  [*] --> pending
  pending --> running: start
  running --> awaiting_hil
  running --> awaiting_capability
  running --> awaiting_join
  awaiting_hil --> running: signal_approved
  awaiting_hil --> cancelled: signal_rejected
  awaiting_capability --> running: readiness_reconciled
  awaiting_join --> running: join_satisfied
  running --> succeeded
  running --> failed
  running --> partially_completed
  running --> cancelled
```

**Invariant:** `WorkflowDefinition.lifecycle` never equals `running`. Only `WorkflowRun.status` may.

---

## 3. Agent contract

### 3.1 Identity (**Approved**)

| Field | Role |
|-------|------|
| `agent_id` | Opaque stable identity |
| `revision_id` | Opaque immutable snapshot id |
| `revision` | Monotonic integer for humans |
| `content_hash` | Integrity of revision payload |
| `lifecycle_class` | `persistent` \| `workflow_local` (**Approved** concept) |
| `definition_status` | Machine A only: `proposed`\|`draft`\|`active`\|`disabled`\|`retired` |

Do not use specialization/`job_type` as identity (**Approved** anti-catalog; **V1-compat** for legacy rows).

### 3.2 AgentRevision logical fields (illustrative, consistent naming)

```yaml
# ILLUSTRATIVE — not a DB schema
AgentRevision:
  agent_id: "agt_01HZX…"          # opaque
  revision_id: "agtr_01HZY…"      # opaque
  revision: 3
  content_hash: "sha256:…"
  company_id: "default"
  lifecycle_class: persistent
  definition_status: active       # Machine A — NOT execution status
  name: string
  mission: string
  instructions: string
  runtime:
    profile: openai_agents
    model_hint: string | null
    timeout_sec: int
    max_concurrency: int
  capabilities_required:
    - capability_id: "cap.github.issues.assign"
      version_range: "1.x"
  tools_authorized:
    - tool_id: "github.issues.assign"
      policy_mode: allow | hil | deny
  resource_grants:                # allow list
    - resource: { type: github_repo, id: "acme/payments" }
      actions: [issues.read, issues.assign]
  resource_denies: []             # explicit denies (deny wins)
  policy_refs: ["pol_…"]
  evidence_contracts: ["ev.github.issue_assigned"]
  io:
    input_schema: { $id: "agt_01HZX….input.v3", type: object, … }
    output_schema: { $id: "agt_01HZX….output.v3", type: object, … }
  memory:
    mode: none | ephemeral | persistent_keyed
    key_template: string | null   # Open: storage backend
  triggers:                       # persistent only
    - kind: webhook | schedule | manual | workflow_node
      filter: {}
  origin:
    problem_ids: ["prob_…"]
    evidence_refs: [{ ref: "kg:…", observed_at: "…" }]
    synthesized_by: brain | human | legacy_catalog
    rationale: string
  reconciliation:
    on_readiness_change: revalidate
    on_auth_revoked: disable_new_invocations  # definition may stay active but not_ready
  supersedes_revision_id: "agtr_…" | null
```

**Separation:** `definition_status` (Machine A) vs derived `readiness` (Machine B) vs per-invocation `AgentInvocation.status` (Machine C). Prior draft’s `activation: ready|blocked_*` is replaced by Machine B derivation. **Recommended.**

### 3.3 Definition ≠ invocation ≠ history (**Approved** conceptually)

| Concept | Record |
|---------|--------|
| Definition / revision | `AgentRevision` |
| Invocation binding | workflow node or trigger + reduced grants + pinned `revision_id` |
| Execution | `AgentInvocation` / `NodeRun` with evidence |

### 3.4 OpenAI Agents SDK mapping

| Field | SDK use | Label |
|-------|---------|-------|
| `mission` + `instructions` | Agent instructions | **Recommended** |
| `tools_authorized` ∩ executable capabilities ∩ effective grants | `function_tool` bindings | **Recommended** |
| Deterministic tool nodes | Bypass SDK | **Recommended** |

**V1-compat:** existing handlers become Capability implementations, not agent identity. Wrapper mode remains valid for single-tool nodes.

### 3.5 Persistent agent reuse compatibility (**Recommended** — needs approval)

A `persistent_agent_invoke` node is **compatible** only if **all** checks pass at bind/audit time and again at execution start:

| Check | Rule |
|-------|------|
| Mission suitability | Node declares `required_mission_tags` or a structured `intent_contract`; agent `mission`/`capability` set must satisfy the contract — **not** free-text NLP as sole gate (**Open** exact matching mechanism; Recommended: explicit `provides_intents[]` on agent vs `requires_intents[]` on node) |
| Input contract | Workflow binding must produce a payload **valid against** agent `io.input_schema` |
| Output contract | Agent `io.output_schema` must satisfy downstream consumers (schema compatibility ≤) |
| Capabilities | `node.capabilities_required ⊆ agent.capabilities_required` (or agent’s authorized tools cover node needs) |
| Permissions | `node.resource_grants ⊆ agent.resource_grants` after deny evaluation; cross-workspace grants present if needed |
| Revision pinning | Node specifies `revision_id` **or** `revision_pin_policy: exact_revision_id` only — floating `latest_active` is **Open** and disallowed by default under Approved run pinning spirit |
| Definition status | Agent `definition_status == active` |
| Readiness | Required capabilities not `not_ready` for the reduced grants (or node sits behind `capability_gate`) |

**Incompatible inputs:** binder/audit **rejects** the workflow revision (or marks the node invalid) rather than coercing. At runtime, schema validation failure → `NodeRun.failed` with no tool calls.

---

## 4. Workflow IR contract

### 4.1 Layers (**Approved** / **Recommended**)

| Layer | Meaning | Label |
|-------|---------|-------|
| WorkflowDefinition | Stable `workflow_id`, `definition_status` (Machine A) | **Approved** concept |
| WorkflowRevision | Immutable IR DAG + schemas | **Approved** immutability |
| CompiledPlan | Future Temporal binding | **Open** / evaluation preferred for interpreter |
| WorkflowRun | Execution pinned to `revision_id` (Machine C) | **Approved** pinning |
| NodeRun | Per-node execution | **Recommended** |

### 4.2 WorkflowRevision shape (with dataflow)

```yaml
WorkflowRevision:
  workflow_id: "wf_01HZ…"
  revision_id: "wfr_01HZ…"
  revision: 5
  content_hash: "sha256:…"
  definition_status: active       # copied/projected from definition; not run state
  objective: string
  owner_workspace_id: "ws_…"
  problem_ids: ["prob_…"]
  evidence_refs: [{ ref: "kg:…", observed_at: "…", freshness_class: current|stale }]
  io:
    input_schema: { … }           # workflow-level typed input
    output_schema: { … }          # validated workflow output contract
  cross_workspace_grants:
    - grant_id: "xwg_…"
      effect: allow
      from_workspace_id: "ws_a"
      to_workspace_id: "ws_b"
      resources:
        - resource: { type: github_repo, id: "acme/ledger" }
          actions: [issues.read]
      issued_by: { issuer_id: "principal_…", issuer_kind: human_admin }
      scope: { max_actions: [issues.read] }
      not_before: null
      expires_at: null
      revoked_at: null
  triggers:
    - kind: manual | webhook | schedule | signal
      config: {}
  graph:
    nodes: [WorkflowNode]
    edges: [WorkflowEdge]
  join_defaults:
    strategy: wait_all | wait_any | wait_n
    failure_propagation: fail_fast | continue_other_branches | cancel_siblings
  completion:
    success_when: "terminals.success satisfied AND output_schema valid"
    failure_when: "fail_fast triggered OR required branch failed"
  policies:
    activation: auto | hil | manual
  reconciliation:
    on_new_evidence: propose_new_revision | notify
    on_readiness_change: revalidate_runs_and_gates
```

### 4.3 WorkflowNode (typed)

```yaml
WorkflowNode:
  node_id: "n_collect"
  kind: agent | persistent_agent_invoke | tool | parallel | join
        | condition | approval | capability_gate | validate_evidence | terminal
  name: string
  # Typed IO
  input_schema: { … } | null      # if null, inherit binding-only
  output_schema: { … } | null
  # Data bindings: map node inputs from workflow input, upstream outputs, or artifacts
  input_bindings:
    - target: "$.issue_ref"
      source: "workflow.input.issue_ref"
    - target: "$.context"
      source: "nodes.n_prior.output.summary"
  artifact_outputs:
    - name: "timeline"
      artifact_type: "text/markdown"
      ref_field: "$.artifacts.timeline"
  # Authorization reduction
  resource_grants: […]
  resource_denies: […]
  capabilities_required:
    - capability_id: "cap.github.issues.read"
      version_range: "1.x"
  # Kind-specific
  agent_ref:                      # persistent_agent_invoke
    agent_id: "agt_…"
    revision_id: "agtr_…"         # required under default pin policy
    requires_intents: ["triage.email"]
  tool_ref:                       # tool node
    capability_id: "cap.jira.issue.create"
  condition:                      # condition node
    predicate:
      op: eq
      left: "nodes.n_score.output.severity"
      right: "high"
  join:                           # join node
    strategy: wait_all
    failure_propagation: fail_fast
    branch_from: ["n_gh", "n_jira", "n_slack"]
  branch_required: true | false   # default true; see §4.5
  capability_wait:
    timeout_sec: int | null       # null = wait until cancelled / definition change
    on_timeout: fail_branch | skip_if_optional | fail_run
  evidence:
    contract_id: "ev.…" | null
    propagate_to: ["workflow.evidence_bag", "nodes.n_validate"]
    required_for_success: true | false
  on_error:
    action: fail | skip_if_optional | retry | compensate_hint
  retry: { max: 3, backoff_sec: 5 }
  timeout_sec: 600
```

```yaml
WorkflowEdge:
  edge_id: "e1"
  from: "n_a"
  to: "n_b"
  kind: sequence | on_success | on_failure | on_condition
  predicate: null | { … }         # required when kind=on_condition
```

### 4.4 Graph invariants (**Approved** DAG + dataflow)

1. Graph is a **DAG** (Approved default).  
2. Typed workflow `input_schema` / `output_schema` present.  
3. Every non-entry node input is fully bound or has defaults; no unbound required fields.  
4. Binding sources reference only ancestor nodes (no cycles; respects DAG).  
5. Write/`tool`/`agent` consequential nodes declare `evidence.contract_id`.  
6. Grants on nodes ⊆ workflow effective universe; cross-workspace resources require `cross_workspace_grants`.  
7. `persistent_agent_invoke` passes reuse compatibility (§3.5).  
8. Parallel fan-out uses explicit `parallel` or multi-edge; every fan-out has a `join` (or terminal per branch with documented completion policy).  
9. `capability_gate` required on paths whose capabilities may be `not_ready` at activation.  
10. Condition predicates are **structured** (no free-form LLM code in IR).  
11. Every fan-out branch declares `branch_required` (default `true`).

### 4.5 Parallel execution, branches, joins, and waits (**Approved**)

**Branch requirement**

| `branch_required` | Meaning |
|-------------------|---------|
| `true` (default) | Branch must reach a **successful** terminal node outcome for join success under `wait_all` / toward `wait_n` counts |
| `false` | Branch is optional; may end `skipped` or `unavailable` without counting as success |

**Node / branch terminal outcomes** (Machine C — never conflated with definition lifecycle)

| Outcome | Counts as success? | Typical cause |
|---------|--------------------|---------------|
| `succeeded` | Yes | Completed with valid outputs / required evidence PASS |
| `failed` | No | Error, auth deny, required evidence FAIL |
| `skipped` | **No** | Optional branch bypassed by predicate or policy; or optional branch after wait timeout with `on_timeout: skip_if_optional` |
| `unavailable` | **No** | Optional branch blocked on capability/connector; not executed |
| `awaiting_capability` | Not terminal | Required or optional branch waiting on readiness |
| `uncertain_side_effect` | **No** | External write may have occurred; not success until reconciled |

**Hard rule:** `skipped` and `unavailable` are **never** treated as successful. They must not satisfy required evidence, must not inflate join success counts, and must not alone produce WorkflowRun `succeeded`.

**Join completion**

| Strategy | Completes successfully when |
|----------|----------------------------|
| `wait_all` | Every **required** branch has `succeeded`. Optional branches may be `succeeded`, `skipped`, or `unavailable`. Any **required** branch `failed` / timed-out-as-fail → join fails (subject to `failure_propagation`) |
| `wait_any` | At least one **required** branch `succeeded` (if any required exist); else at least one optional `succeeded`. `skipped`/`unavailable` do not satisfy `wait_any` |
| `wait_n` | At least N branches with outcome **`succeeded`** (skipped/unavailable excluded from N) |

**Failure propagation**

| Mode | Behavior |
|------|----------|
| `fail_fast` | First **required** branch failure → cancel in-flight siblings → WorkflowRun toward `failed` (or compensation hints) |
| `continue_other_branches` | Failed required branch recorded; others may continue; run may end `failed` or `partially_completed` per completion rules — still **not** `succeeded` if any required branch failed |

**Connector / capability waits**

1. `capability_gate` (or non-ready tool/agent node) → NodeRun `awaiting_capability`.  
2. `capability_wait.timeout_sec` elapsed:  
   - required branch → `on_timeout: fail_branch` (default) or `fail_run`;  
   - optional branch → may `skip_if_optional` → outcome `skipped` or `unavailable` (**not** success).  
3. Readiness reconciliation may resume waiters; it does not rewrite past `skipped`/`failed` without an explicit new NodeRun attempt.

**Data after join:** structured `{ branch_id: { outcome, output | null } }`. Bindings that require a branch output must fail closed if that branch’s outcome ≠ `succeeded`.

### 4.6 Evidence propagation & validated outputs (**Approved**)

- Nodes may push evidence refs into `workflow_run.evidence_bag` tagged with `node_id`, `branch_id`, and branch `outcome`.  
- Evidence from `skipped` / `unavailable` branches is informational only and **cannot** satisfy a contract marked `required_for_success: true`.  
- `validate_evidence` → `PASS` \| `FAIL` \| `NO_EVIDENCE` (**V1-compat** / **Approved**).  
- Workflow `succeeded` requires: completion condition met, `output_schema` valid, and every `required_for_success` evidence contract `PASS`.  
- `NO_EVIDENCE` or missing branch output on a required write path ⇒ not `succeeded`.  
- Partial connector graphs may yield `partially_completed` only when IR completion rules explicitly allow it **and** no required branch failed; optional gaps remain non-success outcomes.

### 4.7 Generality

Nodes are typed by capability, grants, and schemas — not by scenario playbooks (**Approved** anti-example).

---

## 5. Capability contract

### 5.1 Distinctions (**Approved**)

Desired → Declared (`CapabilitySpec`) → Implemented by connector binding → Independently readiness-gated → Executable (derived).

### 5.2 CapabilitySpec (**Approved** abstraction)

```yaml
CapabilitySpec:
  capability_id: "cap.notion.page.update"
  version: "1.0.0"
  system: notion
  verb: update_page
  side_effect_class: read | write | ambiguous
  input_schema: { … }
  output_schema: { … }
  resource_types: [notion_page]
  evidence_contract_id: "ev.notion.page_updated"
  connector_bindings:
    - connector_id: "conn.notion.mcp"
      min_connector_api: "1.2.0"
      adapter_ref: "…"
```

### 5.3 Readiness snapshot (replaces linear state model)

```yaml
CapabilityReadiness:
  capability_id: "cap.notion.page.update"
  requested_version_range: "1.x"
  resolved_version: null | "1.0.0"
  axes:
    installation: absent
    authentication: none
    health: unknown
    version_compatibility: unknown
    resource_authorization: none
    policy_readiness: denied | hil_required | allowed
  derived:
    executable: false
    block_reasons: ["installation.absent", "authentication.none", …]
  evaluated_at: "ISO-8601"
  evaluation_basis:
    connector_id: null
    resource_ids: ["page_123"]
```

A workflow may **retain** Notion nodes while `executable=false`. Definition stays `active`; runs enter `awaiting_capability`. Never emit fake PASS (**Approved**).

Connector install/auth → **revalidation only**; grants unchanged unless a separate authorization decision updates them (**Approved**).

### 5.4 Version matching (**Open** details / **Recommended** direction)

- Requirements use version ranges.  
- Registry resolves a binding only if `version_compatibility == compatible`.  
- Multi-binding preference and semver strictness remain **Open**.

### 5.5 V1 mapping (**V1-compat**)

`job_type` ≈ early `capability_id`. `EXECUTABLE_SYSTEMS` ≈ coarse install/auth proxy. Evidence contracts seed `evidence_contract_id`.

---

## 6. Effective authorization (precise)

### 6.1 Resource identity (**Approved**)

```yaml
ResourceRef:
  type: github_repo | jira_project | gmail_mailbox | notion_page | …
  id: string                      # system-native stable id
  workspace_id: string | null     # owning workspace when known
```

Actions are **granular** strings namespaced by system (`issues.read`, `issues.assign`, `pages.write`) — not coarse `read`/`write` alone. **Approved.**

### 6.2 Workspace membership is not a grant (**Approved**)

- A workspace’s resource **membership / inventory / universe** enumerates what *exists in scope* for discovery and UI.  
- Membership **never** authorizes tool invocation by itself.  
- Access requires an explicit `effect: allow` grant that survives intersection and deny evaluation.  
- **Missing authorization fails closed** (DENY). Absence of a matching allow is equivalent to deny; there is no implicit allow.

### 6.3 Grant objects

```yaml
Grant:
  effect: allow | deny
  resource: ResourceRef | { type, id_pattern }   # Open: whether patterns allowed
  actions: [string]
  conditions: []                                  # Open: time/IP/etc.
  source: company_policy | workspace_grant | agent | workflow | node | cross_workspace
  grant_id: string
```

`workspace_grant` means an **explicit** allow/deny record attached to a workspace — distinct from membership lists.

### 6.4 Cross-workspace grants (**Approved**)

```yaml
CrossWorkspaceGrant:
  grant_id: "xwg_…"
  effect: allow | deny
  from_workspace_id: "ws_a"          # workflow / caller owner
  to_workspace_id: "ws_b"            # resource owner
  resources: [{ resource: ResourceRef, actions: [string] }]
  issued_by:                         # authorized issuer only
    issuer_id: "principal_…"
    issuer_kind: human_admin | policy_engine | approved_automation
  scope:                             # must not exceed issuer authority
    max_actions: [string]
    notes: string
  not_before: "ISO-8601" | null
  expires_at: "ISO-8601" | null
  revoked_at: "ISO-8601" | null
  revocation_reason: string | null
```

Rules:

1. Resource whose owning workspace ≠ workflow `owner_workspace_id` requires a **non-revoked, in-force** cross-workspace grant covering that resource+action.  
2. Only **authorized issuers** may create/revoke these grants; Brain/LLM output cannot mint them.  
3. KG edges / inventory co-occurrence never grant access.  
4. Expiry or revocation → immediate loss of allow; execution-time recheck mandatory.  
5. Deny-effect cross-workspace entries win over allows.

### 6.5 Evaluation formula (**Approved** intersection + deny + fail closed)

For subject S attempting `action` on `resource` at **every** tool invocation:

```text
1. If no explicit allow path can be assembled → DENY (fail closed)
2. Collect candidate grants from:
   company_policy, explicit workspace_grant records (not membership),
   agent_revision, workflow_revision, node,
   cross_workspace grants when resource.workspace ≠ owner
3. Discard grants that are expired, not_yet_valid, or revoked
4. If any applicable effect=deny matches → DENY
5. Effective allows = intersection across mandatory layers
   (company ∩ workspace_grant ∩ agent ∩ workflow/node [∩ cross_workspace if needed])
6. If action ∈ Effective allows for this exact resource → ALLOW
   (then still apply HIL / policy_readiness)
7. Else DENY
```

### 6.6 Execution-time revocation (**Approved**)

| Event | Behavior |
|-------|----------|
| Auth revoked / expired | Readiness axis flips; **new** tool calls DENY (fail closed) |
| Cross-workspace grant expired/revoked | Dropped before step 5; DENY if still needed |
| Grant removed/denied | Recalculate effective auth **before each** tool invocation |
| Policy → deny/HIL | Block or pause for signal |
| In-flight write after revoke mid-call | fail closed or `uncertain_side_effect` — never silent success |
| Definition still `active` | Allowed; readiness may become `not_ready`; runs wait or fail |

Authorization for **reading context** (KG excerpts) is a separate grant class from **external mutation**. **Approved.**

### 6.7 Privilege expansion prevention

LLM output, connector install, and workflow reuse cannot add allows. Node grants ⊆ agent grants. Cross-workspace requires issuer-scoped objects (§6.4).

### 6.8 V1 policy / HIL

Existing Policy/HIL/Routing Auditor paths remain for legacy runs (**V1-compat**). V2 adds node/agent grant intersection **without removing** those checks.

---

## 7. Concurrency, idempotency, and uncertain side effects

Logical contracts only — not a locking product. Idempotency identity rules below are **Approved**; concurrency_class product choices remain **Open**.

### 7.1 Distinctions (**Approved**)

| Concept | Definition |
|---------|------------|
| **Logical operation identity** | Stable id for one intended external mutation within a run/node binding, e.g. `logical_operation_id = hash(workflow_run_id, node_id, capability_id, resource_id, operation_fingerprint)` |
| **Idempotency key** | Equals (or is a deterministic projection of) the **logical operation identity**. **Retry attempts must not alter it.** |
| **Retry attempt** | Monotonic `attempt` / Temporal retry counter used for observability and backoff only — **never** folded into the idempotency key |
| **External deduplication support** | Whether the connector/API honors the key (native idempotency headers, upsert semantics, etc.). If unsupported, the platform still *records* the key and relies on evidence reconciliation — it does not pretend the external system deduped |
| **Uncertain side effect** | NodeRun outcome when the platform cannot prove whether the logical operation committed externally |
| **Conflict prevention** | Optional leases/locks — orthogonal to idempotency; **Open** which classes ship |

Idempotency enables **safe retry of the same logical write**. It does **not** provide mutual exclusion against other workflows or runs.

### 7.2 Contract rules (**Approved** for key identity)

1. Every write capability invocation carries `idempotency_key` derived **only** from logical operation identity — **not** from `attempt`.  
2. All retries of that operation reuse the **identical** key.  
3. A new logical operation (different node, resource, or intentional re-issue after reconciliation) receives a **new** key.  
4. Platform stores `(logical_operation_id, idempotency_key, attempt, external_dedupe: supported|unsupported|unknown)`.  
5. If `external_dedupe != supported`, retries are gated by evidence re-read / reconciler policy to reduce duplicate side effects — still without changing the key.  
6. Timeout/crash after a send that may have committed → `NodeRun.uncertain_side_effect` (**not** success). Reconciler re-reads external state before another attempt of the **same** logical operation (same key) or before opening a new logical operation.  
7. Concurrent runs on the same resource remain possible by default; evidence may `FAIL`. `concurrency_class` remains **Open**.  
8. Compensations are IR hints, not distributed transactions (**Open** automation depth).

---

## 8. BrainProposalPackage (extended)

### 8.1 Purpose (**Approved**)

Emit zero or more draft agent/workflow revisions, or `no_automation`, with auditability, stable subjects, and fingerprint-assisted dedupe.

### 8.2 Subject identity vs fingerprints (**Approved**)

| Concept | Role |
|---------|------|
| `subject_id` | **Stable opaque identity** for a problem or responsibility record |
| `fingerprint` | **Deduplication signal** computed from current evidence features — **not** a canonical identity |
| Evidence evolution | Fingerprints may change as evidence is added, corrected, or marked stale; `subject_id` persists unless an audited merge/split says otherwise |

```yaml
BrainProposalPackage:
  proposal_id: "bpp_01HZ…"          # opaque stable
  company_id: "default"
  created_at: "ISO-8601"
  decision: propose_automation | no_automation | propose_subject_merge | propose_subject_split
  rationale: string

  subjects:
    - subject_id: "prob_01HZ…"      # stable identity (canonical)
      subject_kind: problem | responsibility
      fingerprints:                 # dedupe signals only — may be many over time
        - value: "sha256:…"
          algorithm: "evidence_v1"
          computed_at: "ISO-8601"
          evidence_refs: ["kg:…"]
      display_summary: string
      status: open | merged | split | closed

  # Evidence provenance & freshness (may evolve across packages)
  evidence:
    - ref: "kg:obs:…"
      source_system: github
      observed_at: "ISO-8601"
      ingested_at: "ISO-8601"
      freshness_class: current | stale | unknown
      trust_class: verified_external | inferred | human
      subject_ids: ["prob_…"]       # linkage; not identity replacement

  # Lineage
  lineage:
    supersedes_proposal_id: "bpp_…" | null
    responds_to_reconciliation_id: "rec_…" | null
    brain_version: string
    parent_subject_ids: ["prob_…"]

  # Deduplication (fingerprint-assisted; subject_id authoritative)
  dedupe:
    matched_subject_ids: ["prob_…"]
    matched_fingerprints: ["sha256:…"]
    matched_agent_ids: ["agt_…"]
    matched_workflow_ids: ["wf_…"]
    action: create_new | reuse_existing | revise_existing | suppress_duplicate
            | propose_merge | propose_split

  subject_reconciliation:           # auditable merge/split proposals
    - kind: merge | split
      source_subject_ids: ["prob_a", "prob_b"]
      target_subject_ids: ["prob_c"]  # merge→one; split→many
      rationale: string
      requires_audit: true

  # Payloads
  agents: [AgentRevision]           # definition_status=proposed
  workflows: [WorkflowRevision]
  reuse_plans:
    - agent_id: "agt_…"
      revision_id: "agtr_…"
      workflow_node_bindings: […]

  reconciliation:
    mode: none | on_readiness | on_new_evidence | on_subject_graph_change
    instructions: string

  audit_expectations:
    require_grounded_resources: true
    require_known_capabilities: true
    allow_non_executable_capabilities: true
```

### 8.3 Rediscovery, evolution, merge/split (**Approved**)

1. Matching a fingerprint suggests candidate `subject_id`s; it does **not** mint or replace identity by itself.  
2. Evolving evidence → new fingerprint entries on the **same** `subject_id`; may trigger `revise_existing` automation revisions.  
3. If fingerprints collide across distinct subjects → Brain may `propose_merge` (audited); subjects remain separate until merge accepted.  
4. If one subject’s evidence diverges into separable concerns → `propose_split` (audited) allocating new `subject_id`s with lineage to the parent.  
5. Prefer `suppress_duplicate` / `reuse_existing` when an active healthy definition already covers the matched **subject_id**.  
6. Never silently create parallel agents solely because a fingerprint string matched.  
7. All merge/split/dedupe actions are append-only auditable reconciliation records.

### 8.4 Decision options (**Approved**)

Reuse persistent · create persistent · create workflow-local · deterministic tool-only workflow · **no_automation** · propose subject merge/split (identity graph only).

Criteria remain general (evidence strength, recurrence, blast radius, schema fit) — not keyword heuristics.

---

## 9. Temporal integration (evaluation posture)

**Approved:** Temporal stays the durable outer orchestrator; no LangGraph as second durable engine.

| Approach | Status |
|----------|--------|
| **A — IR interpreter workflow** | **Preferred for further evaluation** — not finalized |
| **B — Compile IR to child workflows** | Alternative under study |

Shared requirements if either is later approved: LLM only in activities; pin `revision_id`; HIL signals; readiness waits; idempotent write activities; continue-as-new for long runs.

Risks: nondeterminism, history growth, replay side effects — mitigations unchanged in spirit from prior draft.

---

## 10. State diagrams (summary)

### Definition vs run (must not merge)

```mermaid
flowchart TB
  subgraph MachineA [Definition_lifecycle]
    D1[proposed]
    D2[draft]
    D3[active]
    D4[disabled]
    D5[retired]
  end
  subgraph MachineB [Readiness_axes]
    R1[installation]
    R2[authentication]
    R3[health]
    R4[version]
    R5[resource_authz]
    R6[policy]
  end
  subgraph MachineC [WorkflowRun]
    E1[pending]
    E2[running]
    E3[awaiting_capability]
    E4[succeeded]
  end
  D3 -.->|may_start_run| E1
  R1 -.->|derived_executable| E3
```

### Brain flow

```mermaid
flowchart LR
  Ev[Evidence] --> Brain
  Brain --> BPP[BrainProposalPackage]
  BPP -->|no_automation| Stop[Audit_record_only]
  BPP -->|propose| Audit[Deterministic_Audit]
  Audit --> Drafts[draft_definitions]
  Drafts --> Act[Activation_policy]
  Act --> Active[definition_status_active]
  Active --> Runs[WorkflowRuns_Machine_C]
```

---

## 11. Concrete JSON examples (internally consistent)

### 11.1 Persistent multi-repo agent (scenario 1)

```json
{
  "agent_id": "agt_01HZXEXAMPLE0001",
  "revision_id": "agtr_01HZXEXAMPLE0002",
  "revision": 2,
  "content_hash": "sha256:demo",
  "lifecycle_class": "persistent",
  "definition_status": "active",
  "name": "Issue Assigner",
  "mission": "Assign newly opened issues within authorized repositories.",
  "provides_intents": ["github.issues.assign"],
  "instructions": "Use only authorized github issue tools. Never access repos outside resource_grants.",
  "capabilities_required": [
    {"capability_id": "cap.github.issues.assign", "version_range": "1.x"},
    {"capability_id": "cap.github.issues.read", "version_range": "1.x"}
  ],
  "tools_authorized": [
    {"tool_id": "github.issues.assign", "policy_mode": "allow"},
    {"tool_id": "github.issues.read", "policy_mode": "allow"}
  ],
  "resource_grants": [
    {"effect": "allow", "resource": {"type": "github_repo", "id": "acme/payments", "workspace_id": "ws_pay"}, "actions": ["issues.read", "issues.assign"]},
    {"effect": "allow", "resource": {"type": "github_repo", "id": "acme/ledger", "workspace_id": "ws_pay"}, "actions": ["issues.read", "issues.assign"]},
    {"effect": "allow", "resource": {"type": "github_repo", "id": "acme/risk", "workspace_id": "ws_risk"}, "actions": ["issues.read", "issues.assign"]}
  ],
  "resource_denies": [],
  "io": {
    "input_schema": {
      "type": "object",
      "required": ["repo", "issue_number"],
      "properties": {
        "repo": {"type": "string"},
        "issue_number": {"type": "integer"}
      }
    },
    "output_schema": {
      "type": "object",
      "required": ["assignee", "issue_url"],
      "properties": {
        "assignee": {"type": "string"},
        "issue_url": {"type": "string"}
      }
    }
  },
  "evidence_contracts": ["ev.github.issue_assigned"]
}
```

Cross-workspace use of `acme/risk` from a payments-owned workflow additionally requires a `cross_workspace_grants` entry (scenario 2).

### 11.2 Workflow with bindings, join, and Notion gate (scenarios 2–3, parallel)

```json
{
  "workflow_id": "wf_01HZYEXAMPLE0001",
  "revision_id": "wfr_01HZYEXAMPLE0005",
  "revision": 5,
  "definition_status": "active",
  "objective": "Investigate correlated incident signals and document findings",
  "owner_workspace_id": "ws_pay",
  "problem_ids": ["prob_01HZINCIDENT01"],
  "io": {
    "input_schema": {
      "type": "object",
      "required": ["incident_key"],
      "properties": {"incident_key": {"type": "string"}}
    },
    "output_schema": {
      "type": "object",
      "required": ["report_artifact_ref", "evidence_bag"],
      "properties": {
        "report_artifact_ref": {"type": "string"},
        "evidence_bag": {"type": "array"}
      }
    }
  },
  "cross_workspace_grants": [
    {
      "grant_id": "xwg_01HZ…",
      "effect": "allow",
      "from_workspace_id": "ws_pay",
      "to_workspace_id": "ws_risk",
      "resources": [
        {"resource": {"type": "github_repo", "id": "acme/risk", "workspace_id": "ws_risk"}, "actions": ["issues.read"]}
      ],
      "issued_by": {"issuer_id": "principal_admin_1", "issuer_kind": "human_admin"},
      "scope": {"max_actions": ["issues.read"], "notes": "incident read-only"},
      "not_before": null,
      "expires_at": null,
      "revoked_at": null
    }
  ],
  "graph": {
    "nodes": [
      {
        "node_id": "n_fanout",
        "kind": "parallel",
        "input_bindings": [{"target": "$.incident_key", "source": "workflow.input.incident_key"}]
      },
      {
        "node_id": "n_gh",
        "kind": "tool",
        "branch_required": true,
        "capabilities_required": [{"capability_id": "cap.github.issues.read", "version_range": "1.x"}],
        "resource_grants": [
          {"effect": "allow", "resource": {"type": "github_repo", "id": "acme/payments", "workspace_id": "ws_pay"}, "actions": ["issues.read"]}
        ],
        "input_bindings": [{"target": "$.incident_key", "source": "workflow.input.incident_key"}],
        "output_schema": {"type": "object", "required": ["issues"]}
      },
      {
        "node_id": "n_jira",
        "kind": "tool",
        "branch_required": true,
        "capabilities_required": [{"capability_id": "cap.jira.issue.search", "version_range": "1.x"}],
        "input_bindings": [{"target": "$.incident_key", "source": "workflow.input.incident_key"}],
        "output_schema": {"type": "object", "required": ["tickets"]}
      },
      {
        "node_id": "n_slack_gate",
        "kind": "capability_gate",
        "branch_required": false,
        "capabilities_required": [{"capability_id": "cap.slack.channel.read", "version_range": "1.x"}],
        "capability_wait": {"timeout_sec": 3600, "on_timeout": "skip_if_optional"}
      },
      {
        "node_id": "n_slack",
        "kind": "tool",
        "branch_required": false,
        "capabilities_required": [{"capability_id": "cap.slack.channel.read", "version_range": "1.x"}],
        "output_schema": {"type": "object", "required": ["messages"]}
      },
      {
        "node_id": "n_join",
        "kind": "join",
        "join": {
          "strategy": "wait_all",
          "failure_propagation": "continue_other_branches",
          "branch_from": ["n_gh", "n_jira", "n_slack"]
        }
      },
      {
        "node_id": "n_notion_gate",
        "kind": "capability_gate",
        "branch_required": true,
        "capabilities_required": [{"capability_id": "cap.notion.page.update", "version_range": "1.x"}],
        "capability_wait": {"timeout_sec": null, "on_timeout": "fail_branch"}
      },
      {
        "node_id": "n_notion",
        "kind": "agent",
        "capabilities_required": [{"capability_id": "cap.notion.page.update", "version_range": "1.x"}],
        "resource_grants": [
          {"effect": "allow", "resource": {"type": "notion_page", "id": "page_123", "workspace_id": "ws_pay"}, "actions": ["pages.write"]}
        ],
        "input_bindings": [
          {"target": "$.findings", "source": "nodes.n_join.output"}
        ],
        "artifact_outputs": [
          {"name": "report", "artifact_type": "text/markdown", "ref_field": "$.artifacts.report"}
        ],
        "evidence": {"contract_id": "ev.notion.page_updated", "propagate_to": ["workflow.evidence_bag"]}
      },
      {
        "node_id": "n_validate",
        "kind": "validate_evidence",
        "evidence": {"contract_id": "ev.notion.page_updated"}
      },
      {
        "node_id": "n_success",
        "kind": "terminal",
        "name": "success"
      }
    ],
    "edges": [
      {"edge_id": "e0", "from": "n_fanout", "to": "n_gh", "kind": "sequence"},
      {"edge_id": "e1", "from": "n_fanout", "to": "n_jira", "kind": "sequence"},
      {"edge_id": "e2", "from": "n_fanout", "to": "n_slack_gate", "kind": "sequence"},
      {"edge_id": "e3", "from": "n_slack_gate", "to": "n_slack", "kind": "sequence"},
      {"edge_id": "e4", "from": "n_gh", "to": "n_join", "kind": "on_success"},
      {"edge_id": "e5", "from": "n_jira", "to": "n_join", "kind": "on_success"},
      {"edge_id": "e6", "from": "n_slack", "to": "n_join", "kind": "on_success"},
      {"edge_id": "e7", "from": "n_join", "to": "n_notion_gate", "kind": "sequence"},
      {"edge_id": "e8", "from": "n_notion_gate", "to": "n_notion", "kind": "sequence"},
      {"edge_id": "e9", "from": "n_notion", "to": "n_validate", "kind": "sequence"},
      {"edge_id": "e10", "from": "n_validate", "to": "n_success", "kind": "on_success"}
    ]
  },
  "join_defaults": {
    "strategy": "wait_all",
    "failure_propagation": "continue_other_branches"
  }
}
```

**Partial connector availability:** if Slack is `installation=absent`, `n_slack_gate` waits then may end `unavailable`/`skipped` because `branch_required: false` — **not** success. GH/Jira remain required. Join `wait_all` succeeds only if every required branch `succeeded`; Slack’s non-success outcome is recorded in join output and must not satisfy required evidence. Notion remains required: timeout or absence → fail, not skip.

### 11.3 Incompatible persistent reuse (extra scenario)

```json
{
  "node_id": "n_bad_reuse",
  "kind": "persistent_agent_invoke",
  "agent_ref": {
    "agent_id": "agt_01HZXEXAMPLE0001",
    "revision_id": "agtr_01HZXEXAMPLE0002",
    "requires_intents": ["gmail.support.reply"]
  },
  "input_bindings": [
    {"target": "$.thread_id", "source": "workflow.input.thread_id"}
  ]
}
```

Audit result: **reject** — agent `provides_intents` lacks `gmail.support.reply`; input_schema requires `repo`/`issue_number` but bindings supply `thread_id`. No runtime coercion.

### 11.4 BrainProposalPackage — no automation (scenario 8)

```json
{
  "proposal_id": "bpp_01HZEXAMPLE0042",
  "decision": "no_automation",
  "rationale": "One-off high blast-radius decision with no recurring responsibility fingerprint.",
  "subjects": [
    {
      "subject_id": "prob_01HZONESHOT01",
      "subject_kind": "problem",
      "fingerprints": [
        {
          "value": "sha256:oneshot",
          "algorithm": "evidence_v1",
          "computed_at": "2026-11-17T00:05:00Z",
          "evidence_refs": ["kg:obs:1"]
        }
      ],
      "display_summary": "Executive exception request",
      "status": "open"
    }
  ],
  "evidence": [
    {
      "ref": "kg:obs:1",
      "source_system": "email",
      "observed_at": "2026-11-17T00:00:00Z",
      "ingested_at": "2026-11-17T00:05:00Z",
      "freshness_class": "current",
      "trust_class": "human"
    }
  ],
  "lineage": {
    "supersedes_proposal_id": null,
    "responds_to_reconciliation_id": null,
    "brain_version": "future",
    "parent_subject_ids": ["prob_01HZONESHOT01"]
  },
  "dedupe": {
    "matched_subject_ids": [],
    "matched_fingerprints": [],
    "matched_agent_ids": [],
    "matched_workflow_ids": [],
    "action": "suppress_duplicate"
  },
  "subject_reconciliation": [],
  "agents": [],
  "workflows": [],
  "reuse_plans": [],
  "reconciliation": {"mode": "none", "instructions": ""}
}
```

### 11.5 Repeated discovery of the same problem

A new fingerprint may **signal** overlap with `subject_id: prob_…` already covered by `agt_01HZXEXAMPLE0001`. Dedupe binds via **matched subject_id** (fingerprint is only a hint) → `reuse_existing` / `suppress_duplicate`. If evidence later diverges, Brain emits `propose_subject_split` / `propose_merge` for audit — it does not retarget identity by fingerprint string alone.

---

## 12. Scenario stress tests (critical)

Format: Evidence → Proposal → Contract → Audit → Activation → Execution/Block → Reconciliation.

| # | Scenario | Contract stress result |
|---|----------|------------------------|
| 1 | Persistent assigner @ 3 repos | One agent; three grants; readiness per repo; definition stays `active` while runs execute |
| 2 | Cross-repo incident GH/Jira/Slack | Parallel + join; issuer-scoped cross-workspace grant; Slack optional ≠ success |
| 3 | Notion unavailable | Required gate waits/fails; definition stays `active`; never PASS via skip |
| 4 | Email agent reused by many workflows | Each invoke pins `revision_id`; node grants ⊆ agent; IO schemas must match each caller |
| 5 | Access revoked mid-run | Fail closed on new calls; in-flight → fail/`uncertain_side_effect`; membership irrelevant |
| 6 | New KG evidence widens scope | New **revision**; old runs keep pinned `revision_id`; subject_id stable, fingerprint may change |
| 7 | Overlapping external writes | Same logical op → same idempotency key across retries; ≠ mutual exclusion |
| 8 | No automation | `decision: no_automation`; no definitions activated |
| 9 | Parallel branches | Required must succeed; skipped/unavailable never count as success |
| 10 | Partial connectors | Optional → unavailable/skipped; required → wait/fail; evidence tags outcomes |
| 11 | Reuse with incompatible inputs | Audit reject / bind fail; no silent schema coercion |
| 12 | Repeated discovery | Fingerprint signals dedupe; subject_id canonical; merge/split audited |

**Challenge outcomes**

- Prior single state machine **fails** scenario 5 clarity → fixed by Machines A/B/C.  
- Treating skip/unavailable as success **fails** scenarios 3/9/10 → fixed in §4.5–4.6.  
- Idempotency key including `attempt` **fails** safe retry → fixed in §7.  
- Membership-as-grant **fails** scenario 5 → fixed in §6.2.  
- Fingerprint-as-identity **fails** evolving evidence / merge-split → fixed in §8.2–8.3.

---

## 13. Design tradeoffs

| Tradeoff | Lean | Notes |
|----------|------|-------|
| Intent matching for reuse | Explicit `provides_intents` / `requires_intents` | Avoid pure embedding as sole gate |
| Optional parallel branches | Explicit `branch_required` | **Approved**; skip ≠ success |
| Optimistic vs leased writes | Record idempotent ops; leases optional | `concurrency_class` **Open** |
| Interpreter vs compile | Evaluate interpreter first | **Open** / not finalized |
| Floating agent revision on invoke | Disallow by default | Aligns with Approved run pinning |
| Degraded health allows writes | **Open** | Conservative: read-only when degraded |
| Fingerprint vs subject_id | subject_id canonical | Fingerprints are dedupe signals only |

---

## 14. Unresolved architectural decisions (**Open**)

Explicitly undecided (also listed in §0.2):

1. Temporal IR interpreter vs compilation strategy; CompiledPlan format.  
2. Physical Living KG / database architecture.  
3. Agent memory persistence backend.  
4. Connector hot-install mechanism.  
5. Exact persistence / ORM schemas.

Additional open design details (not Phase 1 blockers for design-reviewed status):

6. Frozen JSON Schema IDs for IR.  
7. Whether cycles ever allowed post-DAG default.  
8. Intent-matching algorithm details (beyond explicit intent lists).  
9. Capability semver / multi-binding preference.  
10. Break-glass temporary grants.  
11. Cross-workspace admin UX (issuers are contractually required; UI/roles TBD).  
12. `wait_any` cancel-sibling mechanics.  
13. Whether `id_pattern` grants are allowed.  
14. First-ship `concurrency_class` set.  
15. Compensation automation depth.  
16. Whether `health=degraded` permits writes.

---

## 15. Database design requirements (logical only)

Prior list retained and extended:

- Identity + immutable revision history (agents, workflows)  
- Definition lifecycle status (Machine A) separate from run tables (Machine C)  
- CapabilitySpec + per-axis readiness snapshots  
- Connector install/auth/health records  
- Grant/deny rows including cross-workspace  
- WorkflowRun / NodeRun / evidence_bag / artifacts  
- `uncertain_side_effect` and reconciliation events  
- BrainProposalPackage, stable `subject_id`, fingerprint signals, merge/split audit, lineage, dedupe  
- Logical operation / idempotency key records (attempt separate); uncertain side-effect reconciliation  
- Cross-workspace grants with issuer, expiry, revocation  
- Policy versions  

No physical DB product choice in this phase (**Open**).

---

## 16. Compatibility implications for V1 (**V1-compat**)

| V1 | V2 projection |
|----|---------------|
| `AgentRow.status` / `activation` | Split into Machine A + derived readiness |
| `tool_scope` / workspace lists | Coarse; not effective grants |
| `job_type` | Capability implementation ids |
| `Run`/`Job` | Precursors to WorkflowRun/NodeRun |
| Catalog synthesizer | Legacy path until Brain ships |
| Evidence PASS/FAIL/NO_EVIDENCE | Preserved |

Additive migration strategy remains **Recommended**, not authorized.

---

## 17. Risks and failure modes

| Risk | Mitigation |
|------|------------|
| Conflating definition with run in UI/API | Enforce separate fields/machines |
| Treating readiness as lifecycle | Derived flags only |
| Schema-incompatible reuse | Hard audit/runtime validation |
| Duplicate agents on rediscovery | Stable subject_id + fingerprint signals + audited merge/split |
| Assuming idempotency prevents conflicts | Key ≠ lock; evidence / optional leases |
| Folding retry attempt into idempotency key | Forbidden — logical operation identity only |
| Treating skip/unavailable as success | §4.5 hard rule |
| Membership mistaken for grant | §6.2 fail closed |
| Finalizing Temporal too early | Remains **Open** |
| Deny rules missing | Deny-wins + fail closed |
| Fake success on blocked connectors | Gates; required waits fail; optional ≠ PASS |

---

## 18. Post-review status

### Design-reviewed (**Approved** foundation)

Phase 1 logical contracts for Agent, Workflow IR, Capability, authorization, idempotency identity, branch/join/evidence semantics, and BrainProposalPackage (including subject vs fingerprint) are **design-reviewed**. They are **not implemented**.

### Still **Recommended** before coding those surfaces

1. Exact JSON Schema IDs / frozen IR schema artifacts.  
2. Intent-matching mechanism beyond explicit intent lists.  
3. Default `concurrency_class` product choice (optimistic vs lease).  
4. `wait_any` cancel-sibling mechanics.  
5. Whether degraded connector health permits writes.  
6. Compensation automation depth.

### Must remain **Open** until dedicated ADRs

- Temporal interpreter vs compilation  
- Physical KG/database architecture  
- Agent memory persistence  
- Connector hot-install  
- Exact persistence schemas  

**Do not automatically begin the next phase** from this document alone.

---

## 19. What this document is not

- Not implementation authorization  
- Not a database schema or migration  
- Not a finalized Temporal execution design  
- Not a dump of private Authority text  
- Not a claim that V2 is running  
- Not approval to start Phase 2+ without an explicit go-ahead  

---

*End of Phase 1 contract design — design-reviewed 2026-11-17; not implemented.*
