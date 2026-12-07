# AGENTSUITE_V2_EXTERNAL_KG_DATA_ARCHITECTURE_STUDY.md

**Phase:** 2 — Data architecture & external knowledge-graph integration  
**Type:** Architecture study (**analysis only — not implemented**)  
**Status:** Direction **accepted**; §20 target contract; Phase 2A KnowledgeAccess foundation authorized under ADR freeze — **Synapse E2E not operational**  
**Revision date:** 2026-11-17  
**Phase 2A ADR:** `docs/adr/ADR-2026-11-17-synapse-knowledge-contract-freeze.md`  
**Migration proposal (unapplied):** `docs/PHASE_2A_POSTGRES_MIGRATION_PROPOSAL.md`  
**Upstream KG project:** Synapse V2 — GitHub [`navdeep-r/CDC`](https://github.com/navdeep-r/CDC)  
**Inputs:** Local Authority (V2), Phase 0/1 docs, AgentSuite KG/ORM code, Synapse `main` inspection, architecture review (incl. authority to request Synapse changes)

**Label legend**

| Label | Meaning |
|-------|---------|
| **Approved** | Locked by Authority, Phase 1, and/or Phase 2 architecture review |
| **Recommended** | Proposed interface rule; may still need explicit approval before coding |
| **Documented** | Stated in Synapse README/docs; not independently runtime-verified here |
| **Verified-in-repo** | Observed in Synapse or AgentSuite source on the inspected revisions |
| **Open** | Unresolved / implementation-specific until interface decisions land |
| **V1-compat** | Shipping AgentSuite legacy constraint |

---

## 1. Executive summary

AgentSuite must **not** become a second knowledge-graph ingestion platform.

### Accepted architectural direction (**Approved**)

1. **Synapse V2** owns the canonical organizational KG (ingestion, entity resolution, temporal facts, graph provenance).  
2. **AgentSuite V2** owns operational intelligence and automation state in **PostgreSQL**.  
3. **Hybrid knowledge access:** versioned authorized snapshots for grounding; targeted Synapse queries for enrichment.  
4. **No** second Graphiti/Neo4j/FalkorDB knowledge system inside AgentSuite.  
5. Local knowledge projections are **bounded, authorized, derived, and rebuildable** — not a second source of truth.

Strengthened previously: **(A–E)** snapshot identity, revocation, pin+enrichment consistency, delivery, retention.

**New strategy (this revision):** AgentSuite is designed against the **target** Synapse–AgentSuite integration contract (§20), not frozen to today’s Synapse API gaps. Current Synapse limitations remain documented for migration adapters and honesty about readiness. Parallel development is intended once the target contract is jointly approved.

**No schemas, migrations, or code are authorized by this document. Do not begin the next implementation phase from this edit alone.**

---

## 2. Synapse / AgentSuite responsibility boundary

### 2.1 Synapse — Knowledge Intelligence Infrastructure

| Owns | Does not own |
|------|----------------|
| Raw source ingestion (docs, GitHub, Gmail, …) | Agent / workflow product entities |
| Parsing, chunking, extraction, ontology | Execution connectors for automation writes (AgentSuite’s) |
| Entity resolution & canonical KG identities | Resource **execution** grants |
| Temporal fact history & graph storage | WorkflowRun / NodeRun / HIL |
| Graph-level provenance (episodes, sources) | Action evidence / validation PASS/FAIL/NO_EVIDENCE |
| Graph query & knowledge-scope RBAC | Policy-controlled automation activation |
| Versioned KG snapshot export | Organizational Brain decisions |

### 2.2 AgentSuite — Operational Intelligence and Execution

| Owns | Does not own |
|------|----------------|
| Organizational Brain reasoning over **authorized** knowledge | Canonical org entity resolution |
| Problem / responsibility `subject_id`s, merge/split | Raw document sync from enterprise systems |
| Hypotheses, BrainProposalPackage, automation assessment | Full temporal KG history store |
| AgentDefinition/Revision, WorkflowDefinition/Revision/IR | Graph indexing / Graphiti pipeline |
| CapabilitySpec, connector readiness, execution grants | Synapse tenant RBAC administration |
| WorkflowRun/NodeRun, approvals, action+validation evidence | Inventing organizational facts when Synapse is down |
| Reconciliation of automation vs new knowledge versions | |

### 2.3 Derived intelligence and feedback placement (**Recommended**)

| Artifact | Home |
|----------|------|
| Graph facts, episodes, ontology, knowledge scopes | Synapse (SoT) |
| Snapshot copies / cursors AgentSuite processed | AgentSuite ops DB (references + optional bounded cache) |
| Problems, hypotheses, proposals, agent/workflow defs | AgentSuite ops DB |
| Execution & validation evidence | AgentSuite ops DB |
| Optional feedback to Synapse (e.g. “automation created for subject”) | **Future** Synapse ingest of AgentSuite events — **Open**; not required for Phase 2 MVP |

**Hard distinction (Approved conceptually / Phase 1):** Synapse facts ≠ AgentSuite hypotheses/proposals/decisions. Storage, UI, and authorization must not conflate them.

---

## 3. Verified versus documented Synapse capabilities

Upstream inspected: [`navdeep-r/CDC`](https://github.com/navdeep-r/CDC) `main` (read-only via GitHub API). Treat runtime deployments as **unverified** unless separately proven.

### 3.1 Documented (README / module docs)

- Graphiti-backed temporal KG; Neo4j / FalkorDB backends.  
- Document, GitHub, Gmail ingestion; closed ontology; entity resolution; bi-temporal facts.  
- Provenance / receipts / observability.  
- Hybrid chat retrieval; RBAC knowledge scopes.  
- Versioned snapshot exports; `SYNAPSE_AGENTSUITE_SYNC_URL` / delivery settings.  
- Internal `kg_events` CDC-style pipeline design (Kafka **not built yet** per `kg_events/README.md`).

### 3.2 Verified-in-repo (source present)

| Capability | Evidence |
|------------|----------|
| Snapshot build + validation | `backend/kg_export/snapshots.py` — gzip JSON with `version`, `entities`, `facts`, `reports`, ACL policy, fact_scope |
| Export HTTP API | `backend/app/routers/export.py` — generate, list, download, notify/deliver |
| ACL policies on export | `strict` / `balanced` / `permissive` via accessControlHandling |
| Authorized graph reads | `backend/kg_acl/authorized_graph.py` — fail-closed scope filtering |
| Canonical node shapes | `kg_serializer` / `kg_contracts` models (identity, source, attention, provenance) |
| AgentSuite delivery intent | `_deliver_snapshot` POSTs decompressed snapshot JSON to configured URL; env `SYNAPSE_AGENTSUITE_SYNC_URL` |
| Default delivery URL | Falls back to `http://localhost:8001/api/v1/graph/sync` (Synapse’s own port) if unset |

### 3.3 Gaps / mismatches (important)

| Topic | Finding |
|-------|---------|
| AgentSuite consumer | **No** `/api/.../graph/sync` (or equivalent) exists in AgentSuite today (**Verified-in-repo** absence) |
| README vs code paths | README lists `POST /api/v1/export/snapshot`; code exposes `/snapshot/generate` under export router — path naming may differ by mount prefix (**Documented ≠ assume exact URL**) |
| Downstream change-feed for AgentSuite | **Not verified.** `kg_events` is Synapse’s **inbound** enterprise event pipeline, not a proven AgentSuite subscription API |
| Incremental snapshot diffs | Export “diff” fields in list API largely echo counts, not a verified incremental change cursor API |
| Live query contract for automation principals | Graph search/chat APIs **Documented**; machine-to-machine brain query SLA / service account patterns need explicit Synapse ADR |
| End-to-end delivery | Push code exists; successful AgentSuite receipt **not verified** (no consumer) |
| Snapshot `tenant_id` / `ontology_version` / `content_hash` / export principal | **Absent** from SnapshotBuilder payload (**Verified-in-repo**) |
| Monotonic per-tenant snapshot sequence | **Absent** — version is `v{timestamp}-{4 hex}` only |
| Authenticated/signed outbound delivery | **Absent** in `_deliver_snapshot` (plain HTTP POST, 15s) |
| AgentSuite pull-as-primary | Feasible with existing list/download APIs; preferred until push is secured |

---

## 4. Integration alternatives

| Model | Description | Fit for Brain |
|-------|-------------|---------------|
| **A. Snapshot ingestion** | Synapse exports versioned authorized snapshots; AgentSuite consumes | Strong version pin; weak for ad-hoc deep traversal without huge snapshots |
| **B. Graph query service** | AgentSuite only queries Synapse live | Fresh; weak reproducible “what justified this draft?” without session/snapshot pins |
| **C. Hybrid** | Snapshots/notifications + targeted live queries | Best balance for grounding + enrichment |

### Evaluation summary

| Criterion | A | B | C |
|-----------|---|---|---|
| Reproducible draft grounding | High | Low–med | High |
| Fresh neighborhood detail | Low | High | High |
| Avoid full-graph duplication | Med (if filtered) | High | High |
| Synapse outage resilience | Partial (last snapshot) | Low | Partial |
| Aligns with existing Synapse export code | High | Partial | High |
| Complexity | Med | Med | Med–high |

**Recommendation: Model C (Hybrid)** — **Approved** by Phase 2 architecture review.

---

## 5. Proposed interface contracts

Conceptual contracts for AgentSuite behavior (A–E). The **jointly target** wire contract for parallel Synapse/AgentSuite development is authoritative in **§20** (`agentsuite.synapse.knowledge.v1`). Section 5 describes consumer semantics; §20 is what Synapse is asked to implement. Implementation shapes (tables, object stores, exact auth token format) remain **Open** until the joint ADR.

### 5.1 Tenant / company mapping

```yaml
IdentityMap:
  synapse_tenant_id: string
  synapse_org_id: string | null
  agentsuite_company_id: string          # today often "default" (V1-compat)
  mapping_status: active | disabled
  brain_read_authorized: bool            # AgentSuite-side gate independent of Synapse
  knowledge_access_epoch: int            # bumps on revoke; gates projection use
```

---

### 5.A Snapshot identity, ordering, integrity, scope, tenant binding (**strengthened**)

#### What Synapse provides today (**Verified-in-repo**)

| Field / behavior | Present? | Notes |
|------------------|----------|-------|
| `version` string | Yes | `_next_version()` → `v{YYYYMMDD-HHMMSS}-{4 hex uuid chars}` — unique-ish label, **not** a monotonic integer sequence |
| `created_at` ISO-8601 | Yes | On payload |
| `fact_scope` | Yes | `active` (export filters invalid/expired) or `all` |
| `report_scope` | Yes | |
| `acl_policy` | Yes | `strict` \| `balanced` \| `permissive` after tag filtering |
| `entities[]` / `facts[]` / `reports[]` | Yes | ACL-filtered; entities trimmed to those referenced by kept facts |
| Pre-delivery validation | Yes | orphan edges, ontology relation resolvability vs **current** registry, ACL provenance tags, size/empty checks |
| On-disk gzip + DB row | Yes | `passed`, counts, path, `fetched_at` / `notified_at` |
| `tenant_id` in payload | **No** | Not in SnapshotBuilder payload |
| `ontology_version` in payload | **No** | Validates against live ontology at build; version id not exported |
| `content_hash` / signature | **No** | Not computed in builder |
| `authorization_principal` / scope ids | **No** | Export uses caller’s AuthorizedGraph, but principal/scope versions are not written into the snapshot JSON |
| Strict total order API | **No** | List is `ORDER BY created_at DESC`; version string is time-prefixed but concurrent same-second versions rely on random suffix |

**Verified payload skeleton:** `{ version, created_at, fact_scope, report_scope, acl_policy, entities[], facts[], reports[] }`.

#### Required consumer contract (AgentSuite must enforce even before Synapse upgrades)

```yaml
KnowledgeSnapshotRef:                         # logical; storage Open
  snapshot_version: string                    # Synapse version string as opaque id
  created_at: ISO-8601
  content_hash: sha256                        # AgentSuite computes over canonical bytes if upstream absent
  fact_scope: active | all
  report_scope: string
  acl_policy: strict | balanced | permissive
  byte_size: int
  # Binding — fail closed if unresolved
  synapse_tenant_id: string | null            # from payload when available; else from delivery channel metadata / IdentityMap config
  agentsuite_company_id: string               # required before accept
  ontology_version: string | null             # null => treat as "unknown; compatible only with care"
  export_principal_id: string | null
  export_scope_version_ids: [string]          # Open until Synapse exports them
  passed: bool                                # reject if false
  integrity: verified | hash_mismatch | unsigned
```

#### Ordering rules (**Accepted** direction)

1. Treat `snapshot_version` as an **opaque identifier**, not a sortable sequence number.  
2. Order known snapshots by `(created_at ASC, snapshot_version ASC)` within a company.  
3. Cursor advances only after successful authorize+integrity+apply for that company.  
4. Do not assume versions are gap-free; missing versions are recovered via Synapse download/list APIs that **exist**, not invented feeds.  
5. “Newer” means strictly greater `created_at`, or equal `created_at` with different version only after explicit operator/force policy (**Open** tie-break product rule).  
6. Optional monotonic `sequence` per tenant remains a **Proposed Synapse change**.

#### Integrity rules (**Accepted** direction)

1. On receive/download: compute SHA-256 of the exact JSON bytes accepted.  
2. Persist hash on `KnowledgeSnapshotRef`.  
3. If Synapse later supplies `content_hash`, compare; mismatch → reject (`integrity=hash_mismatch`).  
4. Until Synapse signs payloads, integrity is **transport + hash-at-rest**, not cryptographic origin proof — **upstream gap**.

#### Scope & tenant binding (**Accepted** direction)

1. Reject snapshot if IdentityMap cannot bind it to exactly one `agentsuite_company_id`.  
2. Reject if `synapse_tenant_id` (when present) disagrees with IdentityMap.  
3. Record `fact_scope` + `acl_policy`; Brain “current truth” grounding requires `fact_scope=active` unless a historical analysis mode is explicit.  
4. `permissive` exports require elevated AgentSuite accept policy (**Open** default; lean reject or HIL).  
5. Snapshot ACL filtering is **necessary but not sufficient**; AgentSuite still applies brain-read authorization (§5.B).

#### Upstream Synapse changes needed for robust identity (not implemented today)

1. Emit `tenant_id`, `ontology_version`, `content_hash`, export `principal_id`, and active `scope_version_ids` inside every snapshot.  
2. Optionally emit monotonic `sequence` per tenant in addition to opaque `version`.  
3. Align README paths with actual export router mounts.

---

### 5.3 Entity / relationship projection (consumer view)

AgentSuite treats Synapse entities/facts as **foreign knowledge objects**, keyed by Synapse UUIDs plus external resource refs when present. Local projections are **derived** and **rebuildable** from Synapse snapshots/queries (**Approved**).

### 5.4 Temporal validity

Prefer `fact_scope=active` for current org truth. Consume temporal fields on facts when present (`invalid_at` / `expired_at` filtered at export for active scope — **Verified-in-repo**).

### 5.5 Provenance references

```yaml
KnowledgeEvidenceRef:
  kind: synapse_fact | synapse_entity | synapse_episode | synapse_report
  synapse_id: string
  snapshot_version: string               # required pin for grounding citations
  source_class: snapshot_grounding | live_enrichment
  observed_at: ISO-8601 | null
  freshness_class: current | stale | revoked | unknown
  access_epoch: int                      # increments on revocation; see §5.B
```

### 5.B Revocation, invalidation, deletion, retention of knowledge access (**strengthened**)

**Hard rule (Accepted):** Previously exported snapshot bytes and local projections must **not** remain usable as inputs to **new** Brain reasoning after knowledge access is revoked. Historical audit may retain **references and redacted decision records**, not unconstrained graph replay for new inference.

#### Knowledge access enforcement points

| Gate | Behavior |
|------|----------|
| Live Synapse query | Requires valid Synapse principal **and** AgentSuite `brain_read_authorized` |
| Local projection read for **new** reasoning | Requires `access_epoch` current **and** projection `authorization_status=active` |
| Grounding citation on **new** proposal | Snapshot must be non-revoked for current epoch; else fail closed / `no_automation` |
| Historical proposal audit | May show pinned refs + stored reasoning provenance; must label knowledge as `revoked`/`historical` if epoch moved |

#### Revocation triggers

| Trigger | AgentSuite effect |
|---------|-------------------|
| Synapse knowledge scope / principal revoked | Bump company `access_epoch`; disable live queries; set all local projections `authorization_status=revoked` |
| IdentityMap disabled | Same as revoke for that company |
| ACL policy no longer acceptable | Mark affected snapshots non-usable for new reasoning |
| Tenant mismatch / export principal change | Reject new accepts; may revoke prior projections pending re-export |
| Operator revoke | Explicit revoke API (future) → same epoch bump |

#### Cache / projection invalidation

1. **Logical revoke is immediate** for KnowledgeAccess used by Brain (fail closed).  
2. Physical deletion of projection blobs may be async but must be unreachable to Brain as soon as epoch bumps.  
3. Rebuild only from a **newly authorized** Synapse snapshot/query after access restored.  
4. Diff indexes and neighborhood caches are discarded or marked revoked with the epoch.

#### Deletion semantics

| Case | Rule |
|------|------|
| Fact removed in newer snapshot | Prior fact must not be treated as current; fingerprint/reconcile subjects; do not resurrect from revoked cache |
| Entity gone | Drop from authorized resource map used for discovery; execution grants separately fail closed if resource invalid |
| Snapshot file deleted upstream | Local ref remains for audit metadata; cannot refresh; mark `upstream_missing` |

#### Retention classes (see also §5.E)

- **Revoked projections:** not for reasoning; delete or encrypt-quarantine per retention policy (**Open** TTL).  
- **Evidence refs on old proposals:** durable pointers + freshness=`revoked` allowed for audit.  
- **LLM context:** ephemeral; never a retention store.

Cross-workspace knowledge reads (if any) need explicit AgentSuite policy, distinct from execution grants.

---

### 5.C Combining pinned snapshots and live enrichment (**strengthened**)

#### Three contexts (**Approved** direction)

| Context | Role | Live Synapse? |
|---------|------|---------------|
| Draft grounding snapshot | Justifies BrainProposalPackage | Enrichment only if labeled |
| Activation audit snapshot | Re-check before activation | Same rules; record both pins |
| Execution-time reality | Grants, connectors, external systems | Not KG snapshot |

A snapshot never substitutes for execution-time permission or connector checks.

#### Consistency rules (**Accepted** direction)

1. **Primary store for a brain job:** one pinned `grounding_snapshot_version` (and its authorized projection at current `access_epoch`).  
2. **Grounding citations** that justify automation MUST resolve from the pinned snapshot (or a newer activation pin). Enrichment alone is insufficient for consequential proposals.  
3. **Live enrichment** results are tagged `source_class=live_enrichment` with `retrieved_at`, optional Synapse request id, and **must not** silently overwrite snapshot-grounded facts in the proposal evidence bag.  
4. **Contradiction detection:** if enrichment conflicts with a pinned fact for the same entity/relation (value, validity, or existence), record `KnowledgeConflict` and either exclude enrichment from grounding, escalate to HIL / `no_automation`, or restart on a newer pin. Automatic “prefer live” is **forbidden**.  
5. Enrichment-only facts (absent from pin) are `enrichment_only` — non-grounding until included in a new pin.  
6. Live query that **denies** a pinned fact/entity is a **revocation signal** → treat as access loss for that object; do not use for new reasoning.  
7. Until Synapse offers `AsOf-Snapshot` / knowledge sessions (**not verified**), enrichment is best-effort and weaker than pinned grounding.  
8. Activation re-validates non-revoked epoch + accessible pin; newer snapshot conflicts trigger reconciliation, not silent activation.  
9. Mid-flight epoch bump or policy-stale pin → stop; never finish as freshly grounded.

#### Provenance packaging

`GroundedContextBundle` includes: pin, `content_hash`, `access_epoch`, `facts_from_pin[]`, `enrichment[]`, `hypotheses[]`, `conflicts[]`, freshness, and explicit fact vs hypothesis labels.

---

### 5.D Secure durable Synapse→AgentSuite delivery (**strengthened**)

#### What exists today (**Verified-in-repo**) — do not invent endpoints

| Mechanism | Status |
|-----------|--------|
| Generate snapshot | Export router `POST .../snapshot/generate` (mount prefix per Synapse app) |
| List snapshots | `GET .../snapshots` |
| Download gzip | `GET .../snapshots/{version}/download` (`latest` = newest **passed**) |
| Notify/deliver | `POST .../snapshots/{version}/notify` + auto-deliver after generate |
| Push body | Decompressed snapshot **JSON** via `httpx.AsyncClient.post(url, json=...)` |
| Auth on push | **Not verified** — no signing/HMAC/Bearer headers in `_deliver_snapshot` |
| Timeout | 15s |
| Default URL | `SYNAPSE_AGENTSUITE_SYNC_URL` / related env, else **`http://localhost:8001/api/v1/graph/sync`** (Synapse port — wrong for AgentSuite) |
| AgentSuite receiver | **Does not exist** |
| Downstream change-feed | **Not verified** (do not invent) |

#### Required delivery contract (**Recommended**; AgentSuite + Synapse upgrades)

**Channel (MVP using existing Synapse APIs):**

1. **Push (optional):** Synapse POSTs snapshot JSON to a configured AgentSuite URL.  
2. **Pull (required fallback):** AgentSuite lists/downloads by version using Synapse export APIs.  
3. **Replay:** re-download by version; never invent a delta feed.

**AgentSuite receiver semantics (endpoint path/name Open until impl ADR):**

| Concern | Rule |
|---------|------|
| Authentication | Reject unauthenticated delivery. **Upstream gap:** Synapse push must send a shared secret/JWT/mTLS — not present in verified code. Until then, prefer **AgentSuite-initiated pull** with Synapse auth as primary path. |
| Tenant binding | Resolve company via IdentityMap before accept; else 4xx and no cursor move |
| Acknowledgement | Return success only after durable persist of `KnowledgeSnapshotRef` + content hash (+ blob/pointer). Processing/apply may be async but ack means “durably received.” |
| Deduplication | Key = `(agentsuite_company_id, snapshot_version, content_hash)`; same version+hash → ack no-op; same version **different** hash → `integrity_failure` quarantine |
| Integrity | AgentSuite-computed SHA-256 over accepted bytes; compare to upstream hash when Synapse adds it |
| Acknowledgement body | Logical `{ delivery_id?, snapshot_version, content_hash, processing_state: received\|rejected }` — exact JSON **Open** |
| Retry | Synapse may retry notify/deliver; AgentSuite idempotent. Pull retries with backoff (**Open** schedule). Synapse-side durable outbox **not verified** — Proposed Synapse change |
| Poison / invalid | Validate schema/ACL/tenant/`passed`; do not advance apply cursor; surface `snapshot_invalid` |
| Recovery | Prefer pull: list `passed` versions, download gaps by version (existing APIs). Force-reprocess **Open** ops control |
| Ordering | Apply using §5.A; ignore older than last **applied** cursor unless force-reprocess |

**MVP posture:** AgentSuite-initiated **pull** with Synapse authentication is the secure path until outbound push gains signing/mTLS (**Verified limitation** today).

**Explicit non-claims:** No AgentSuite receiver is shipping. No Kafka/downstream entity delta feed for AgentSuite is verified. Do not invent those endpoints.

---

### 5.7 Pagination / size limits

Synapse builder default max ~64MB (**Verified-in-repo**). AgentSuite rejects empty/failed/`passed=false` payloads. Live query pagination remains a Synapse contract hardening item (**Open**).

### 5.8 Incremental change cursor

```yaml
KnowledgeCursor:
  last_received_snapshot_version: string | null
  last_applied_snapshot_version: string | null
  last_applied_created_at: ISO-8601 | null
  access_epoch: int
  optional_event_cursor: string | null    # only if Synapse later ships a feed
```

Cursor is per `agentsuite_company_id`. Snapshot_version remains opaque (§5.A).

### 5.10–5.12 Stale / errors

```text
stale := revoked_epoch
      OR (now - created_at > policy.max_age)
      OR newer passed snapshot exists for company
      OR ontology_version incompatible/unknown under policy
```

States: `synapse_unreachable` | `auth_revoked` | `ontology_mismatch` | `snapshot_invalid` | `integrity_failure` | `tenant_mismatch` | `duplicate_delivery` | `upstream_missing` | `ok`.

---

## 6. Identity and authorization mapping

### 6.1 Mapping rules (**Recommended**)

| Synapse | AgentSuite |
|---------|------------|
| tenant / org | `company_id` via explicit IdentityMap |
| entity UUID | foreign knowledge id / resource map |
| external_id (repo, mailbox, …) | `ResourceRef` for **execution** grants |
| knowledge scope | **brain-read** only |
| workspace | mapping algorithm still **Open** |

### 6.2 Visibility ≠ execution (**Approved**)

KG visibility never grants tool execution. Phase 1 fail-closed grants remain authoritative for writes.

### 6.3 Dual enforcement

1. Synapse RBAC / export ACL.  
2. AgentSuite brain-read + `access_epoch` + execution grants/HIL.

### 6.4 Revocation / deletion

See **§5.B**. Summary: epoch bump → projections unreadable for new Brain work; live queries stop; audit refs survive as historical/revoked.

---

## 7. Snapshot and temporal consistency for Brain reasoning

See **§5.C** for the strengthened pinned-vs-live rules. Section 7 defers to 5.C to avoid divergent contracts.

---

## 8. Incremental update and reconciliation

### 8.1 How AgentSuite learns Synapse changed

| Mechanism | Status | Role |
|-----------|--------|------|
| Snapshot push (deliver/notify) | Producer **Verified-in-repo**; secure auth **missing**; consumer **missing** | Optional until secured |
| Pull list/download | **Verified-in-repo** | **Primary MVP** |
| User-triggered sync | Supported | Ops |
| Polling new versions | No new Synapse API required | Practical |
| Entity delta change-feed | **Not verified** | Do not invent |
| Raw document CDC into AgentSuite | Forbidden | |

### 8.2 Processing semantics (**Recommended**)

- Advance `last_applied_*` only after authorize + integrity + projection rebuild for current epoch.  
- Idempotent on version/hash.  
- Out-of-order older snapshots: ignore for “current” projection; may store meta for audit.  
- Gap recovery via download-by-version / latest passed.  
- Backpressure: one apply pipeline per company (**Open** concurrency knobs).  
- Changed-neighborhood diff triggers selective subject re-eval — not full-company brain by default.

### 8.3 Avoiding expensive full-company brain runs

Unchanged intent: attention/resource/fingerprint deltas or rare scheduled full scan.

---

## 9. AgentSuite data ownership

### 9.1 Durable operational domain (non-knowledge SoT)

Phase 1 records plus IdentityMap, cursors, grants, runs, action/validation evidence, proposals, revisions.

### 5.E / 9.E Minimum local knowledge retention (**Accepted** direction)

| Class | What is kept | Retention | Usable for new Brain reasoning? |
|-------|--------------|-----------|----------------------------------|
| **E1 Durable evidence references** | `KnowledgeEvidenceRef` (ids, snapshot_version, content_hash, source_class); links from subjects/proposals; reasoning provenance ids | Long-lived audit | Only if freshness allows **and** `access_epoch` still authorizes the underlying projection **or** data is re-fetched under current access |
| **E2 Bounded authorized projection** | Latest authorized snapshot subset / resource map / neighborhoods needed for grounding | Current epoch only; rebuildable | Yes iff `authorization_status=active` |
| **E3 Delivery & cursor metadata** | Received/applied versions, hashes, acks, quarantine reasons | Durable ops | N/A |
| **E4 Ephemeral LLM context** | Prompt bundles / retrieval traces | Job/session TTL; scrubbed | Never durable org truth |

**Audit vault vs active store:** E1 (+ optional encrypted blob pointers) may remain after revoke for compliance APIs that are **not** wired into default `KnowledgeAccess` reasoning. E2 becomes unreachable to Brain immediately on epoch bump (logical revoke), with physical delete/quarantine async (**Open** TTL).

**Must not persist as AgentSuite SoT:** full Synapse graph, ontology registry, unrestricted historical fact warehouses, prompt text as substitute for refs.

**Rebuild rule:** E2 reconstructible from Synapse download-by-version **when still authorized**; if Synapse denies download after revoke, reasoning blocks and only E1 audit refs remain.

Exact byte limits, object-store vs Postgres, and agent memory backend remain **Open**.

---

## 10. Operational database comparison

Primary question: **AgentSuite ops persistence**, not Synapse’s graph engine.

| Option | Summary | Complexity | SoT duplication | Latency | Network dep | Fit |
|--------|---------|------------|-----------------|---------|-------------|-----|
| **A. Postgres + on-demand Synapse queries** | Ops in Postgres; knowledge live | Low | Low | Query-bound | High | Good baseline |
| **B. Postgres + authorized projections** | Store snapshot subsets / resource maps | Med | Low–med | Better offline draft | Med | **Best MVP** |
| **C. Postgres + FTS/vector for AgentSuite derived intel** | Search proposals/subjects/runs | Med | None for KG | Good for ops search | Low | Additive later |
| **D. Postgres + local graph replica of selected Synapse data** | Mini Neo4j/Falkor | High | High risk | Low local | Med | Avoid initially |
| **E. Separate local graph engine** | Only with measured need | Very high | High | — | — | Reject by default |

**Recommendation: B as primary, with A-style live queries for enrichment, and C when search UX needs it.**  
**Do not select Neo4j for AgentSuite merely because Synapse uses Neo4j.**

### Compatibility

V1 already uses Postgres for companies/workspaces/agents/runs (**V1-compat**). Extending Postgres preserves migration path.

---

## 11. Knowledge access for the Brain

### 11.1 `KnowledgeAccess` interface (**Recommended**)

```text
KnowledgeAccess
  get_snapshot(version) -> Snapshot
  get_latest_passed_snapshot_meta() -> KnowledgeSnapshotRef
  lookup_entity(synapse_id | ResourceRef, *, pin) -> EntityView
  neighborhood(seed_ids, depth, relation_filters, *, pin) -> SubgraphView
  facts_for(entity_id, *, as_of, pin) -> FactView[]
  provenance(fact_or_entity_id, *, pin) -> KnowledgeEvidenceRef[]
  search(query, scope, *, pin, limit) -> Hits
  changes_since(cursor) -> ChangeSet                 # snapshot-diff MVP; event-feed later
  freshness(pin) -> FreshnessReport
```

### 11.2 Where queries run

| Need | System |
|------|--------|
| Pinned grounding subgraph for a proposal | AgentSuite snapshot projection (B) |
| Ad-hoc deep traversal / semantic search | Synapse live query (A), labeled enrichment |
| Subject/proposal/run history | AgentSuite Postgres |
| Connector/authz readiness | AgentSuite |

### 11.3 Authorization & minimization

- Every retrieval checks IdentityMap, `brain_read_authorized`, and current `access_epoch` (§5.B).  
- Revoked / wrong-epoch projections return empty/deny to Brain — never silently serve pre-revoke cache.  
- Return only fields needed; do not re-expand Synapse ACL removals.  
- Package `GroundedContextBundle` per §5.C (pin, hash, epoch, pin facts vs enrichment vs hypotheses vs conflicts).  
- E4 LLM context is ephemeral (§5.E).

Do **not** invent a second org SoT inside the prompt cache.

---

## 12. Provenance and evidence

| Class | Definition | Owner |
|-------|------------|-------|
| **Knowledge evidence** | Synapse facts/entities/episodes with temporal validity | Synapse; referenced by AgentSuite |
| **Reasoning provenance** | Facts + observations + model steps justifying a subject/proposal | AgentSuite |
| **Execution evidence** | External mutation receipts from tools | AgentSuite |
| **Validation evidence** | Independent PASS/FAIL/NO_EVIDENCE | AgentSuite |

### Reconstructability (**Recommended** audit chain)

1. Why problem discovered → subject + knowledge evidence refs + reasoning provenance.  
2. Why agent created/reused → BrainProposalPackage + reuse compatibility checks.  
3. Why workflow synthesized → IR revision + objective evidence.  
4. Why activation permitted → activation policy decision + audit snapshot pin.  
5. What executed → NodeRun tool calls + idempotency keys.  
6. Whether verified → validation evidence.

---

## 13. Failure and outage behavior

| Condition | Brain draft | Activation | Execution | Notes |
|-----------|-------------|------------|-----------|-------|
| Synapse unreachable | Block **new** grounded drafts; allow drafts only if policy permits explicitly stale pin with warning | Block if audit requires fresh pin | Continue if grants/connectors OK | Never claim fresh evidence |
| Stale snapshot | Warn; prefer `no_automation` or refresh | Require refresh or HIL | Unaffected | |
| Auth revoked (Synapse) | Epoch bump; block knowledge reads & projections for **new** reasoning | Block | Unaffected for already-authorized **execution** tools | Historical proposals keep revoked refs for audit only |
| Ontology incompatible | Reject snapshot | Block | Unaffected | |
| Invalid/partial snapshot | Reject; no cursor advance | Block | Unaffected | |
| Duplicate delivery | Idempotent no-op | — | — | |
| Tenant mismatch | Reject | — | — | |
| Resource IDs invalid | Reconcile grants → dormant/not_ready | Block affected | Fail closed | |
| Upstream fact corrected | New snapshot → reconcile proposals | May supersede drafts | Historical runs keep pins | |

Execution-time authorization and live action validation remain mandatory regardless of KG state.

---

## 14. V1 migration (non-destructive; not implemented)

### 14.1 Current V1 path (**Verified-in-repo**)

`POST /api/context/ingest` → `extract_inventory` → `provision_workspaces_from_inventory` → **legacy catalog synthesis** → persist agents. Raw JSON in `context_documents`. No graph DB. Phase 0 isolates `LegacyCatalogAgentSynthesizer` vs `FutureOrganizationalBrainSynthesizer`.

### 14.2 Reuse vs replace

| Piece | Fate |
|-------|------|
| Inventory extraction helpers | Possibly adapt as **snapshot→resource map** adapter |
| Workspace upsert | Evolve; keep ids where possible |
| Catalog synthesis | Legacy-only; not Brain path |
| `context_documents` paste | Compatibility adapter for demos/tests |
| Coupling ingest→agent create | **Break** for Synapse path: knowledge apply ≠ synthesis |
| Postgres company/workspace/agent/run | Survive; extend |
| Demo smoke injection | Remain behind flags; never treat as Synapse truth |

### 14.3 Transition sketch

1. Add Synapse consumer + cursor tables (future impl phase).  
2. Dual-run: paste ingest still works (`V1-compat`).  
3. Brain reads KnowledgeAccess; catalog path untouched until cutover.  
4. Delete paste-as-primary only after Brain+Synapse path meets acceptance criteria.

---

## 15. Performance and validation plan

**No fabricated results.** Propose experiments to run when implementation is authorized.

| Experiment | Metric | Pass idea (to be calibrated) |
|------------|--------|------------------------------|
| Snapshot ingest latency | p50/p95 apply time vs size | Document curves; no guess SLA yet |
| Incremental processing | Time to diff+reconcile two snapshots | Prefer ≪ full brain |
| Neighborhood retrieval | p95 local pin vs live Synapse | Compare tradeoff |
| Authz traversal | Attempts outside scope denied | 100% fail closed |
| Entity mapping stability | UUID↔ResourceRef across renames | No grant orphans without reconcile |
| Duplicate delivery | Double POST same version | Single apply |
| Stale recovery | Cursor reset / gap fetch | Correct newest pin |
| Provenance completeness | Sample proposals have knowledge+reasoning refs | Audit checklist |
| Subject stability | Fingerprint change without subject_id churn | Expected |
| Outage behavior | Synapse down suite | Drafts don’t claim fresh |
| Ops DB | Postgres query plans for runs/grants | Within existing capacity |

Distinguish **hypothesis** (“hybrid reduces full-brain cost”) from **measured evidence** (pending).

---

## 16. Recommended architecture (unchanged ownership)

**Accepted:**

1. Synapse = canonical organizational KG SoT.  
2. AgentSuite = operational intelligence & automation SoT in PostgreSQL.  
3. Hybrid KnowledgeAccess = versioned grounding + authorized graph retrieval.  
4. No second graph DB / KG extraction stack inside AgentSuite.  
5. Local projections bounded, authorized, derived, rebuildable.  
6. AgentSuite designs to the **target** cross-team contract (§20); adapters hide Synapse’s present vs future surface.  
7. Synapse integration is **not operational** until authenticated E2E tests against real Synapse pass; otherwise explicit `blocked` / `unavailable`.

---

## 17. Current Synapse gaps (informational only)

Today’s Synapse `main` still lacks several P0 target fields/behaviors (see earlier verification: non-monotonic version string, missing tenant/ontology/hash/principal in payload, unauthenticated push, no AgentSuite change-feed). Those facts guide **compat adapters** and readiness flags — they must **not** shrink the Organizational Brain or KnowledgeAccess design. Upstream change requests are listed in §20.10.

---

## 18. Open product decisions (non-contract)

- Workspace boundary discovery algorithm.  
- Exact Postgres / object-store physical schemas.  
- Projection size bounds; revoke TTL.  
- Exact wire auth mechanism among approved options (mTLS vs signed JWT vs HMAC) — choose in joint ADR.  
- Agent memory; connector hot-install; Temporal IR strategy; AgentSuite→Synapse feedback events.  
- Authority wording update naming Synapse as Living KG SoT (**separate** PR).

---

## 19. What this document is not

- Not authorization to implement either codebase.  
- Not a Synapse PR.  
- Not a physical schema.  
- Not an Authority edit.  
- Not a claim that Synapse already implements the target contract.  
- Not automatic kickoff of the next engineering phase.

---

## 20. Synapse–AgentSuite Cross-Team Integration Contract

**Status:** Proposed for joint approval (**Recommended** until both teams sign off).  
**Purpose:** Enable **parallel development**. AgentSuite builds to this contract via stable internal abstractions + adapters. Synapse implements the upstream surface. Neither team waits on the other’s full stack if contract schemas and fixtures are agreed.

**Contract versioning:** `agentsuite.synapse.knowledge.v1` (initial). Breaking changes require a new major interface version and dual-run negotiation (§20.7).

### 20.1 Responsibility matrix

| Concern | Synapse-owned | AgentSuite-owned | Shared versioned interface |
|---------|---------------|------------------|----------------------------|
| Canonical entities/facts/episodes/ontology | ✓ | | Ontology id + entity/fact id schemes in contract |
| Ingest, extraction, entity resolution | ✓ | | |
| Graph storage / Graphiti / Neo4j / FalkorDB | ✓ | **Forbidden** as AgentSuite KG | |
| Knowledge-scope RBAC & export ACL | ✓ | Enforce brain-read + epoch locally | Principal/scope ids in snapshot meta |
| Snapshot generation, integrity, ordered identity | ✓ | Verify hash; pin; cursor | Snapshot meta + body schema |
| AuthN service-to-service for retrieve/notify | ✓ issue credentials / sign | ✓ validate; store secrets | Auth profiles in contract |
| Knowledge revocation signals | ✓ emit | ✓ bump `access_epoch`; block reasoning | Revocation event schema |
| Operational agents/workflows/runs/grants | | ✓ | |
| Brain proposals, subjects, reconciliation | | ✓ | Evidence refs cite Synapse ids + pins |
| Bounded projections / cursor / receipts | | ✓ (derived) | |
| Hybrid KnowledgeAccess orchestration | | ✓ | Query request/response shapes |
| Contract schemas, fixtures, CDC tests | | | ✓ both maintain |

### 20.2 Classification of requirements

#### Synapse-owned implementation (P0 unless noted)

- Emit target snapshot metadata and bodies.  
- Monotonic per-tenant ordering.  
- Service principals, scoped export/query.  
- Authenticated retrieve (and signed notify when P1).  
- Revocation APIs/events.  
- Machine-readable errors.  
- P1: as-of queries, change notifications, KnowledgeChangeSet, neighborhood+provenance APIs.

#### AgentSuite-owned implementation

- `KnowledgeAccess`, adapters, cursors, `access_epoch`, projections.  
- IdentityMap company↔tenant.  
- Brain grounding/enrichment rules (§5.C).  
- Execution grants (separate from knowledge visibility).  
- Integration-readiness status; blocked/unavailable when upstream missing.  
- Contract tests + fixtures (never fake production evidence).

#### Shared versioned interface contracts

- Snapshot identity/meta/body.  
- Retrieve / list / revoke / error envelopes.  
- Evidence ref shapes.  
- P1 ChangeSet + notify + as-of query envelopes.  
- Compatibility/`Accept-Contract-Version` negotiation.

#### Optional future enhancements (beyond P1)

- AgentSuite→Synapse feedback of automation outcomes.  
- Incremental compressed snapshots / pagination of huge graphs.  
- Cross-region replication SLAs.

### 20.3 P0 requirements (must for production integration claim)

| ID | Requirement | Primary owner |
|----|-------------|---------------|
| P0-1 | Stable snapshot identity + **explicit ordering** (`snapshot_id` opaque + `sequence` monotonic per tenant) | Synapse emit; AgentSuite cursor |
| P0-2 | Tenant/company mapping fields on every snapshot + IdentityMap | Shared |
| P0-3 | Authorization principal + knowledge-scope version binding on snapshot | Synapse |
| P0-4 | Ontology/schema version on snapshot | Synapse |
| P0-5 | Snapshot content integrity (`content_hash`, alg) | Synapse emit; AgentSuite verify |
| P0-6 | Authenticated service-to-service **retrieval** (list/get snapshot) | Synapse + AgentSuite |
| P0-7 | Explicit knowledge **revocation** semantics (principal/scope/tenant) | Synapse signal; AgentSuite enforce |
| P0-8 | Reproducible snapshot retrieval by id (immutable bytes for that id) | Synapse |
| P0-9 | Consistent machine-readable errors | Shared envelope |

### 20.4 P1 enhancements

| ID | Enhancement | Primary owner |
|----|-------------|----------------|
| P1-1 | Snapshot-consistent graph queries (`as_of_snapshot_id` / knowledge session) | Synapse |
| P1-2 | Signed snapshot-change notifications (version/id only; body via retrieve) | Synapse |
| P1-3 | Incremental `KnowledgeChangeSet` (changed/invalidated entity & fact ids) | Synapse |
| P1-4 | Efficient neighborhood retrieval with provenance | Synapse |

### 20.5 Snapshot identity and authorization semantics

```yaml
# Shared logical meta — agentsuite.synapse.knowledge.v1
KnowledgeSnapshotMeta:
  contract_version: "agentsuite.synapse.knowledge.v1"
  snapshot_id: string                 # opaque stable id (may equal today's version string during compat)
  sequence: integer                   # STRICTLY monotonic per synapse_tenant_id
  created_at: ISO-8601
  synapse_tenant_id: string
  agentsuite_company_id_hint: string | null  # optional; AgentSuite IdentityMap is authoritative
  ontology_version: string
  schema_version: string              # snapshot body schema
  fact_scope: active | all
  acl_policy: strict | balanced | permissive
  export_principal_id: string
  knowledge_scope_version_ids: [string]
  content_hash: string                # hex
  hash_alg: "sha256"
  entity_count: int
  fact_count: int
  byte_size: int
  validation_passed: true             # only passed snapshots are retrievable as authoritative
```

**Ordering:** Within a tenant, higher `sequence` is newer. `snapshot_id` is immutable. AgentSuite cursor stores `(synapse_tenant_id, sequence, snapshot_id, content_hash)`.

**Authorization:** Retrieval and queries require a Synapse service principal whose scopes cover the snapshot. AgentSuite additionally requires IdentityMap active + `brain_read_authorized`. Revocation of principal/scopes ⇒ Synapse denies retrieve/query; AgentSuite bumps `access_epoch` and blocks new reasoning on prior projections (§5.B).

**Integrity:** Body bytes for `snapshot_id` never change; hash mismatch ⇒ reject.

### 20.6 Concrete request/response examples (illustrative)

Paths are **contract logical names**, not claims of today’s Synapse routes. Exact URL mounting is jointly decided in the interface ADR (**Open** string literals).

#### P0 — List snapshots

```http
GET /integration/v1/tenants/{synapse_tenant_id}/snapshots?after_sequence=42&limit=50
Authorization: Bearer <svc_token>
X-Contract-Version: agentsuite.synapse.knowledge.v1
```

```json
{
  "contract_version": "agentsuite.synapse.knowledge.v1",
  "items": [
    {
      "snapshot_id": "snap_01HZX…",
      "sequence": 43,
      "created_at": "2026-11-17T08:00:00Z",
      "synapse_tenant_id": "tenant-a",
      "ontology_version": "onto-2026.11.1",
      "schema_version": "snapshot_body.v1",
      "fact_scope": "active",
      "acl_policy": "strict",
      "export_principal_id": "svc_agentsuite_reader",
      "knowledge_scope_version_ids": ["ksv_1"],
      "content_hash": "sha256:ab…",
      "hash_alg": "sha256",
      "entity_count": 1200,
      "fact_count": 5400,
      "byte_size": 2200000,
      "validation_passed": true
    }
  ],
  "next_cursor": null
}
```

#### P0 — Retrieve snapshot (reproducible)

```http
GET /integration/v1/tenants/{synapse_tenant_id}/snapshots/{snapshot_id}
Authorization: Bearer <svc_token>
X-Contract-Version: agentsuite.synapse.knowledge.v1
```

Response: `Content-Type: application/gzip` or JSON envelope with `meta` + `body` where `body` matches meta `content_hash`. Repeated GET returns identical bytes.

#### P0 — Revocation notice (pull or signed push)

```json
{
  "contract_version": "agentsuite.synapse.knowledge.v1",
  "event_type": "knowledge.access.revoked",
  "event_id": "evt_…",
  "occurred_at": "2026-11-17T09:00:00Z",
  "synapse_tenant_id": "tenant-a",
  "subject": {
    "kind": "principal" | "scope_version" | "tenant",
    "id": "svc_agentsuite_reader"
  },
  "effect": "deny_retrieve_and_query",
  "invalidates_snapshots_before_sequence": null
}
```

AgentSuite: bump `knowledge_access_epoch`; KnowledgeAccess fails closed for new reasoning.

#### P0 — Error envelope

```json
{
  "contract_version": "agentsuite.synapse.knowledge.v1",
  "error": {
    "code": "auth_revoked" | "tenant_mismatch" | "snapshot_not_found" | "ontology_incompatible" | "integrity_failure" | "rate_limited" | "unavailable",
    "message": "human readable",
    "retryable": false,
    "details": {}
  }
}
```

#### P1 — As-of neighborhood (enhancement)

```http
POST /integration/v1/tenants/{id}/query/neighborhood
Authorization: Bearer <svc_token>
X-Contract-Version: agentsuite.synapse.knowledge.v1
```

```json
{
  "as_of_snapshot_id": "snap_01HZX…",
  "seed_entity_ids": ["ent_…"],
  "max_depth": 2,
  "relation_types": ["depends_on"],
  "include_provenance": true,
  "limit": 500
}
```

#### P1 — KnowledgeChangeSet

```json
{
  "contract_version": "agentsuite.synapse.knowledge.v1",
  "from_sequence": 43,
  "to_sequence": 44,
  "from_snapshot_id": "snap_a",
  "to_snapshot_id": "snap_b",
  "changed_entity_ids": ["ent_1"],
  "changed_fact_ids": ["fact_9"],
  "invalidated_entity_ids": ["ent_2"],
  "invalidated_fact_ids": ["fact_3"],
  "content_hash": "sha256:…"
}
```

#### P1 — Signed change notification

```json
{
  "event_type": "snapshot.created",
  "snapshot_id": "snap_b",
  "sequence": 44,
  "synapse_tenant_id": "tenant-a",
  "content_hash": "sha256:…",
  "signature": "…"
}
```

Body retrieval remains via P0 GET (notification is not the knowledge body).

### 20.7 Backward compatibility / version negotiation

1. Clients send `X-Contract-Version` (or equivalent).  
2. Synapse supports at least one prior major while deprecating.  
3. Unknown version → `ontology_incompatible`-class error with `retryable=false` and supported versions listed in `details`.  
4. During transition, Synapse may expose a **compat adapter** mapping legacy export JSON into `KnowledgeSnapshotMeta` (AgentSuite prefers target shape; legacy adapter is temporary).  
5. AgentSuite adapters: `SynapseTargetClient` (v1 contract) and optional `SynapseLegacyExportAdapter` (current main) behind the same `KnowledgeAccess` port.

### 20.8 AgentSuite internal abstractions (design-to-future)

```text
KnowledgeAccess          # port used by Organizational Brain
  get_snapshot(meta|id)
  list_snapshots(after_sequence)
  neighborhood(...)      # P1; until ready → Unavailable
  changes_since(...)     # P1; until ready → derive locally or Unavailable
  freshness / revoke_status

KnowledgeSnapshotRef     # durable pin + hash + sequence + epoch
KnowledgeEvidenceRef     # citations with source_class pin|enrichment
KnowledgeChangeSet       # P1 incremental; optional local diff stand-in for tests only
KnowledgeConflict        # pin vs enrichment contradictions
IntegrationReadiness     # enum: contract_approved | fixture_only | legacy_adapter | e2e_verified | blocked
```

Upstream URLs, gzip vs JSON, and today’s router names stay **inside adapters**. Brain code never branches on “Synapse missing field X” except via readiness/unavailable results.

### 20.9 Independent AgentSuite implementation (after contract approval)

Allowed **without** claiming live Synapse integration:

| Mechanism | Allowed use | Forbidden use |
|-----------|-------------|---------------|
| Versioned contract JSON schemas | Compile/validate adapters | Ship as prod evidence |
| Deterministic fixtures (golden snapshots) | Unit/integration tests | Ops console “real” KG |
| Local contract adapters / fakes | CI | Production KnowledgeAccess default |
| Consumer-driven contract tests | Verify request/response shapes | Replace E2E |
| `IntegrationReadiness` flags | Gate features | Hide failures |

**Rule:** Missing Synapse P0 capability ⇒ explicit `blocked` / `unavailable` for knowledge-dependent Brain paths — never synthetic PASS or invented org facts.

### 20.10 Exact upstream change requests (Synapse team)

Please implement against `agentsuite.synapse.knowledge.v1`:

1. **P0-1/8:** Immutable `snapshot_id` + per-tenant monotonic `sequence`; GET by id returns stable bytes.  
2. **P0-2..5:** Meta fields: `synapse_tenant_id`, `ontology_version`, `schema_version`, `export_principal_id`, `knowledge_scope_version_ids`, `content_hash`/`hash_alg`, fact/acl scope.  
3. **P0-6:** Service-account auth on list/get (and query when present); document credential issuance.  
4. **P0-7:** Revocation events or queryable revocation status for principal/scope/tenant.  
5. **P0-9:** Error envelope with stable `code` enum.  
6. Fix delivery defaults (no self-POST to Synapse port); if push retained, **sign** it (P1-2).  
7. **P1-1..4** as scheduled enhancements.  
8. Publish OpenAPI/JSON Schema for the integration surface; keep console export as a producer of the same meta.

Compat: existing gzip export may continue internally if a translator emits v1 meta.

### 20.11 Acceptance tests per P0 requirement

| ID | Acceptance test (pass/fail) |
|----|----------------------------|
| P0-1 | Two snapshots for same tenant have `sequence_2 > sequence_1`; cursor never applies lower sequence as “current” |
| P0-2 | Snapshot with unknown/mismatched tenant rejected by AgentSuite; mapped tenant applies |
| P0-3 | Principal without scope cannot retrieve; with scope can; meta records principal/scopes |
| P0-4 | Incompatible `ontology_version` policy → reject/block with machine code |
| P0-5 | Bit-flip body fails hash verify; accept only matching hash |
| P0-6 | Unauthenticated retrieve denied; authenticated allowed |
| P0-7 | After revoke, retrieve/query denied; AgentSuite epoch bumps; new Brain grounding blocked; audit refs remain historical |
| P0-8 | Two GETs of same `snapshot_id` yield identical content_hash |
| P0-9 | Each failure mode returns documented `error.code` |

P1 tests are defined when those APIs schedule; until then AgentSuite marks features `unavailable`.

### 20.12 Integration verification criteria (operational claim)

Synapse integration may be labeled **operational** only when:

1. Joint contract `agentsuite.synapse.knowledge.v1` approved.  
2. All P0 acceptance tests pass against **deployed** Synapse (not fixtures alone).  
3. Authenticated retrieve works for the AgentSuite service principal.  
4. Revocation test demonstrates fail-closed Brain behavior.  
5. No production path serves fixture/fake knowledge as live evidence.  
6. `IntegrationReadiness=e2e_verified` set deliberately by operators/CI.

### 20.13 AgentSuite sequencing & modules implementable independently

#### Sequencing (after explicit engineering kickoff — not this doc alone)

1. Joint approve §20 contract (+ JSON schemas).  
2. AgentSuite: ports/adapters/fixtures/CDC tests + readiness enum.  
3. AgentSuite: IdentityMap, cursor, epoch, projection apply against **fixtures** / legacy adapter.  
4. Synapse: P0 surface.  
5. E2E P0 suite against real Synapse → readiness upgrade.  
6. Brain synthesis wired to KnowledgeAccess (still no catalog fallback).  
7. P1 Synapse APIs → enable enrichment/changeset paths.

#### Can proceed on AgentSuite **before** Synapse finishes P0 (design/impl when authorized)

| Module | Why independent |
|--------|-----------------|
| `KnowledgeAccess` port + domain types (`KnowledgeSnapshotRef`, `KnowledgeEvidenceRef`, `KnowledgeChangeSet`, `KnowledgeConflict`) | Stable abstractions |
| Fixture-backed adapter + contract schema validators | Parallel CI |
| Consumer-driven contract tests | Locks request/response expectations |
| IdentityMap + `knowledge_access_epoch` + brain-read gates | Local authz |
| Cursor / receipt / idempotent apply pipeline (against fixtures) | Delivery semantics |
| Bounded projection builder + rebuild/drop-on-revoke | Local ops DB |
| `IntegrationReadiness` + unavailable/blocked surfacing in Brain APIs | Honesty |
| Phase 1 agent/workflow/capability/grant models (ops SoT) | No Synapse dependency |
| Pin vs enrichment conflict recorder | Uses abstract refs |
| Legacy paste ingest isolation (Phase 0) remains | Compat only |

#### Should wait for Synapse P0 (or stay behind feature flag / blocked)

| Module | Dependency |
|--------|------------|
| Production Synapse retrieve adapter | P0-6 auth retrieve |
| Claiming “live org knowledge” in UI/Brain | P0 E2E verification |
| Automatic reconcile from real snapshot stream | P0-1..8 live |
| As-of enrichment queries | P1-1 |
| Push notification consumer | P1-2 (signed) |
| ChangeSet-driven incremental reconcile | P1-3 |

---

*End of Phase 2 external KG data architecture study — target cross-team contract added 2026-11-17; not implemented.*

