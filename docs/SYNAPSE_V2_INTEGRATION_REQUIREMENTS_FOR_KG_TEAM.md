# Synapse V2 Integration Requirements for the Knowledge Graph Team

**Audience:** Synapse V2 engineering (canonical organizational knowledge graph)  
**Downstream consumer:** AgentSuite (operational automation platform — knowledge *consumer* only)  
**Contract version:** `agentsuite.synapse.knowledge.v1`  
**Document type:** Engineering specification (standalone)  
**Date:** 2026-11-17  
**Status:** Proposed for Synapse implementation planning — routes marked **TO IMPLEMENT** are target APIs, not claims of current production endpoints  

**Authoritative freezes (prefer these if older docs disagree):**

1. Ordering domain, canonical body hashing, and revocation/freshness protocol: AgentSuite ADR *Synapse–AgentSuite Knowledge Contract Freeze* (2026-11-17).  
2. Machine-readable shapes: JSON Schemas shipped as `agentsuite.synapse.knowledge.v1` (`snapshot_meta`, `snapshot_body`, `authorization_status`, `revocation_event`, `error_envelope`).  

**Known discrepancy:** An earlier architecture study text described monotonic `sequence` “per tenant.” The **frozen ADR overrides** that: `sequence` is monotonic **only within an OrderingDomain** (tenant + export principal + scope fingerprint + fact_scope + acl_policy).

---

## 1. Executive summary

AgentSuite needs Synapse to expose a **versioned, authorized, integrity-protected, reproducibly retrievable** knowledge integration API. Synapse remains the **sole canonical organizational knowledge graph**. AgentSuite will not run Graphiti/Neo4j/FalkorDB as a second org KG and will not re-implement Synapse ingestion or entity resolution.

**P0** delivers: ordered snapshots, tenant binding, export authorization context, ontology/schema versions, canonical SHA-256 body hashes, authenticated M2M retrieve/list/status, revocation/freshness hooks, immutable get-by-id, and standard errors.

**P0 is done only when** authenticated tests against a real Synapse deployment pass AgentSuite’s consumer-driven contract suite—not merely when code exists in the Synapse repository.

**P1** adds as-of graph queries, signed change notifications, incremental change sets, and neighborhood/provenance APIs. **P2** is optional roadmap.

Exact M2M credential mechanism (mTLS vs signed JWT vs HMAC) is a **joint integration ADR** — not silently assumed in this document.

---

## 2. System ownership boundary

### Synapse owns

- Canonical organizational knowledge graph  
- Source ingestion and synchronization  
- Entity resolution  
- Temporal graph facts and relationships  
- Graph-level provenance  
- Knowledge access control (RBAC / knowledge scopes)  
- Snapshot generation, storage, and retrieval  
- Knowledge change and invalidation signals  

### AgentSuite owns

- Operational intelligence and problem discovery  
- Agent and workflow synthesis  
- Automation definitions and execution  
- Operational database  
- Execution-specific authorization (tool/resource grants)  
- Human approvals  
- Action and validation evidence  

### Explicit non-goals for Synapse

- Organizational Brain / LLM automation planning  
- Agent lifecycle product entities  
- Workflow interpreter / Temporal execution policies  
- AgentSuite execution grants or HIL inbox  

### Explicit non-goals for AgentSuite

- Duplicating Synapse KG extraction  
- Becoming canonical graph storage  

Knowledge **visibility** granted by Synapse never implies AgentSuite **execution** rights on external systems.

---

## 3. Contract version and compatibility

| Item | Value |
|------|--------|
| Contract id | `agentsuite.synapse.knowledge.v1` |
| Client header | `X-Contract-Version: agentsuite.synapse.knowledge.v1` |
| Negotiation | Unknown version → machine error with supported versions in `details` |
| Breaking changes | New major contract id; dual-run during deprecation |

Snapshot **body** schema version is a separate field (`schema_version`, e.g. `snapshot_body.v1`). Ontology version is `ontology_version`.

---

## 4. Mandatory P0 requirements

Requirement template fields appear under each ID.

---

### REQ-P0-1 — Snapshot identity and ordering

| Field | Content |
|-------|---------|
| **Priority** | P0 |
| **Description** | Every authoritative export has an immutable `snapshot_id` and a monotonic integer `sequence` **within one OrderingDomain**. |
| **Rationale** | Downstream cursors must advance safely; sequences from different principals/scopes/views must not be compared. |
| **Synapse responsibility** | Assign ids/sequences; persist immutably; expose list/get ordered by sequence within domain filters. |
| **API / data contract** | Meta fields `snapshot_id`, `sequence`, plus domain fields (see REQ-P0-3). |
| **Acceptance criteria** | For fixed OrderingDomain, `sequence` strictly increases for successive validated snapshots; get-by-id never changes bytes; list pagination by `after_sequence` is gap-recoverable. |
| **Dependencies** | Durable snapshot store; transactional sequence allocator per domain. |
| **Verification** | Automated tests: two exports → `sequence_2 > sequence_1` same domain; different domain may reuse sequences independently. |

**OrderingDomain (frozen ADR):**

```text
OrderingDomainKey = (
  synapse_tenant_id,
  export_principal_id,
  scope_fingerprint,   # sha256 hex of sorted unique knowledge_scope_version_ids JSON array
  fact_scope,          # "active" | "all"
  acl_policy           # "strict" | "balanced" | "permissive"
)
```

**Scope fingerprint algorithm:**

1. Take `knowledge_scope_version_ids` as unique strings.  
2. Sort lexicographically.  
3. UTF-8 JSON array with `separators=(",", ":")`, `ensure_ascii=False`.  
4. `scope_fingerprint = hex(sha256(bytes))` (64 hex chars, **no** `sha256:` prefix on fingerprint).  

**Sequence assignment:** Allocate `sequence = last_sequence(domain) + 1` in the same transaction that commits a `validation_passed=true` snapshot for that domain. Never reuse a sequence for a different `snapshot_id` in the same domain.

**Pagination / recovery:** `GET .../snapshots?after_sequence=N&limit=L` returns items with `sequence > N` for the caller’s authorized domain view, ordered ascending. Clients recover gaps by walking `after_sequence`.

---

### REQ-P0-2 — Tenant binding

| Field | Content |
|-------|---------|
| **Priority** | P0 |
| **Description** | Every snapshot meta and status/revoke payload includes authoritative `synapse_tenant_id`. |
| **Rationale** | Prevents cross-tenant leakage; AgentSuite maps tenant → its own company id locally. |
| **Synapse responsibility** | Embed tenant on export; enforce tenant isolation on list/get/status. |
| **API / data contract** | Required string field `synapse_tenant_id` on meta/status/events. Optional `agentsuite_company_id_hint` (non-authoritative). |
| **Acceptance criteria** | Principal scoped to tenant A cannot list/get tenant B snapshots; wrong-tenant path → `tenant_mismatch` or `auth_revoked`. |
| **Dependencies** | Multi-tenant graph isolation (existing Synapse tenancy model). |
| **Verification** | Dual-tenant isolation tests with separate principals. |

---

### REQ-P0-3 — Authorization context on snapshots

| Field | Content |
|-------|---------|
| **Priority** | P0 |
| **Description** | Snapshot meta must declare who exported it and under which knowledge scopes / ACL policy / fact scope. |
| **Rationale** | Downstream isolation and cursor domains depend on these fields; retrieval must re-check authorization. |
| **Synapse responsibility** | Populate and enforce at export and retrieve time via AuthorizedGraph / knowledge scopes. |
| **Required meta fields** | `export_principal_id`, `knowledge_scope_version_ids`, `fact_scope`, `acl_policy`, plus derived `scope_fingerprint` (may be computed by either side; Synapse SHOULD emit it for clarity — **schema gap:** not yet in `snapshot_meta.schema.json`; add in schema revision or document as derived). |
| **Acceptance criteria** | Export only includes facts allowed by ACL policy + principal scopes; retrieve denied if principal/scopes no longer authorize. |
| **Dependencies** | Existing `kg_acl` / knowledge scope versions. |
| **Verification** | Same tenant, two principals with different scopes → different snapshot contents and domains. |

**Note:** AgentSuite maintains its own authorization epoch for local projection fencing. Synapse should expose current allow/deny via REQ-P0-6/7; an optional Synapse-side revision counter may appear in status `details` but is not required for P0 if status `observed_at` + `allowed` are correct.

---

### REQ-P0-4 — Ontology and schema versioning

| Field | Content |
|-------|---------|
| **Priority** | P0 |
| **Description** | Meta includes `ontology_version` and `schema_version` (`snapshot_body.v1` initially). |
| **Rationale** | Consumers reject incompatible knowledge shapes safely. |
| **Synapse responsibility** | Stamp versions at export; document supported matrix; reject or flag incompatible retrieves. |
| **API / data contract** | Meta fields; error `ontology_incompatible` when client contract/ontology unsupported. |
| **Acceptance criteria** | Client sending unsupported `X-Contract-Version` receives error listing supported versions; body schema mismatches documented. |
| **Dependencies** | Ontology registry. |
| **Verification** | Contract negotiation negative tests. |

---

### REQ-P0-5 — Content integrity (canonical body hash)

| Field | Content |
|-------|---------|
| **Priority** | P0 |
| **Description** | `content_hash` = SHA-256 over canonical UTF-8 JSON of snapshot **body only**. |
| **Rationale** | Transport (gzip/HTTP) must not affect integrity; both teams verify identically. |
| **Synapse responsibility** | Compute hash at commit; store with snapshot; return in meta; body get returns bytes that hash to meta. |
| **Algorithm (frozen ADR — do not substitute)** | See below. |
| **Acceptance criteria** | Repeated GET → same hash; reordering entities in storage before canonicalize still same hash; gzip envelope does not change hash. |
| **Dependencies** | Immutable blob store. |
| **Verification** | Golden vectors shared with AgentSuite fixtures. |

**Hashed object:**

```json
{
  "entities": [ ... ],
  "facts": [ ... ],
  "reports": [ ... ]
}
```

**Canonicalization:**

1. Sort `entities` by string `uuid`.  
2. Sort `facts` by string `uuid`.  
3. Sort `reports` by `id` if present, else by canonical JSON of the report object.  
4. Recursively sort all object keys.  
5. Serialize with UTF-8, `ensure_ascii=false`, `separators=(",", ":")` (no spaces).  
6. `content_hash = "sha256:" + hex(sha256(utf8_bytes))`.  
7. Meta is **not** included in the hash. Gzip/HTTP are **not** included.

**Example (illustrative structural — hash must be computed by implementation):**

Body before canonicalize may list `ent_b` before `ent_a`; after canonicalize entities are ordered by `uuid`. Both teams’ hashers MUST agree on the same `content_hash` string matching `^sha256:[0-9a-f]{64}$`.

---

### REQ-P0-6 — Authenticated machine-to-machine retrieval

| Field | Content |
|-------|---------|
| **Priority** | P0 |
| **Description** | Versioned M2M APIs: list snapshots, get snapshot, authorization status. |
| **Rationale** | Pull-primary integration; AgentSuite must not trust unauthenticated pushes. |
| **Synapse responsibility** | Implement **TO IMPLEMENT** routes; issue least-privilege service principals; enforce scopes. |
| **API / data contract** | §7. Credential mechanism via **joint ADR** (mTLS / JWT / HMAC). |
| **Acceptance criteria** | Unauthenticated → deny; scoped principal retrieves only authorized tenants/scopes; pagination works. |
| **Dependencies** | AuthN/AuthZ stack; REQ-P0-1..5. |
| **Verification** | Live authenticated CDC tests from AgentSuite. |

Also expose rate limits (document headers) and idempotent GETs.

---

### REQ-P0-7 — Revocation and freshness

| Field | Content |
|-------|---------|
| **Priority** | P0 |
| **Description** | Synapse must make authorization state observable so AgentSuite can enforce a **300-second** freshness bound and fail closed. |
| **Rationale** | Past snapshot possession must not remain an indefinite read grant after revoke. |
| **Synapse responsibility** | (a) `authorization/status` pull API; and/or (b) authenticated `knowledge.access.revoked` events. Deny further retrieve when principal/scope/tenant revoked. |
| **API / data contract** | `authorization_status.schema.json`, `revocation_event.schema.json`. |
| **Acceptance criteria** | After principal revoke, GET snapshot → deny; status returns `allowed=false`; AgentSuite can bump local epoch. Partial scope removal reduces future export/retrieve sets. |
| **Dependencies** | RBAC revoke paths. |
| **Verification** | Revoke matrix in §10. |

**AgentSuite-side (for Synapse awareness only):** maintains `knowledge_access_epoch` and refuses new reasoning if last successful status is older than 300s or denied. Synapse need not implement AgentSuite epochs.

**P0 minimum:** status polling is sufficient. Signed push revoke events are strongly recommended and may land with P0 or early P1, but status MUST work for P0 Done.

---

### REQ-P0-8 — Immutable reproducible retrieval

| Field | Content |
|-------|---------|
| **Priority** | P0 |
| **Description** | `GET` by `snapshot_id` under valid auth returns the same canonical body and matching `content_hash` for the retention window. |
| **Rationale** | Downstream pins and audit require bit-stable knowledge. |
| **Synapse responsibility** | Immutable blob; retention policy documented (recommend ≥ 90 days for passed snapshots unless legal delete). |
| **API / data contract** | Get snapshot response `{ "meta": ..., "body": ... }`. |
| **Acceptance criteria** | Two GETs identical hash; missing → `snapshot_not_found`; expired/deleted → `snapshot_not_found` or dedicated `snapshot_expired` in `details.code` mapping (see errors). |
| **Dependencies** | Object/blob store. |
| **Verification** | Replay GET tests. |

---

### REQ-P0-9 — Standard errors and contract negotiation

| Field | Content |
|-------|---------|
| **Priority** | P0 |
| **Description** | All error responses use the shared envelope; stable `error.code` values. |
| **Rationale** | AgentSuite maps codes to fail-closed behavior without scraping HTML. |
| **Synapse responsibility** | Emit envelope; set retryable correctly; include correlation id. |
| **API / data contract** | `error_envelope.schema.json`. |
| **Acceptance criteria** | Codes cover auth failure, auth_revoked, tenant_mismatch, snapshot_not_found, ontology_incompatible, integrity_failure, rate_limited, unavailable; optional details for expired snapshots. |
| **Dependencies** | None. |
| **Verification** | Negative contract tests. |

**Suggested HTTP mapping:**

| Code | HTTP |
|------|------|
| auth failure / missing creds | 401 |
| auth_revoked / brain-equivalent deny | 403 |
| tenant_mismatch | 403 |
| snapshot_not_found | 404 |
| ontology_incompatible | 409 or 400 |
| integrity_failure | 409 |
| rate_limited | 429 |
| unavailable | 503 |

Include `X-Request-Id` / correlation id on responses.

---

## 5. P1 enhancements (not P0 blockers)

### REQ-P1-1 — Snapshot-consistent graph queries

| Field | Content |
|-------|---------|
| **Priority** | P1 |
| **Description** | Query APIs accept `as_of_snapshot_id` (or knowledge session) so results are consistent with a pinned snapshot. |
| **Rationale** | Enrichment must not silently mix incompatible graph versions. |
| **Synapse responsibility** | Implement as-of semantics or document impossibility per backend. |
| **Acceptance criteria** | Results only include facts valid in that snapshot’s export set. |
| **Dependencies** | P0 retrieve. |
| **Verification** | As-of vs live divergence tests. |

### REQ-P1-2 — Signed snapshot change notifications

| Field | Content |
|-------|---------|
| **Priority** | P1 |
| **Description** | Authenticated/signed `snapshot.created` (and optionally revoked) notices carrying `snapshot_id`, `sequence`, `synapse_tenant_id`, `content_hash` — **not** the full body. |
| **Rationale** | Efficient wake-up; body still via P0 GET. |
| **Synapse responsibility** | Outbox + signature; retries; replay-safe event ids. |
| **Acceptance criteria** | Duplicate delivery safe; tamper fails verify; AgentSuite pull remains source of truth for body. |
| **Dependencies** | Joint signing ADR. |
| **Verification** | Replay and signature negative tests. |

Do **not** require Kafka unless measured need; HTTP webhook or polling remains acceptable.

### REQ-P1-3 — Incremental KnowledgeChangeSet

| Field | Content |
|-------|---------|
| **Priority** | P1 |
| **Description** | Diff between two sequences in the **same OrderingDomain**: changed/invalidated entity and fact ids; tombstones; gap recovery. |
| **Rationale** | Avoid full snapshot download for small deltas. |
| **Synapse responsibility** | Compute/store diffs or generate on demand. |
| **Acceptance criteria** | Applying changeset to snapshot A yields content equivalent to snapshot B for id sets; gaps detectable. |
| **Dependencies** | P0-1. |
| **Verification** | Fixture change-set apply tests. |

**Schema status:** KnowledgeChangeSet JSON Schema **not yet published** in `synapse_knowledge_v1` — Synapse+AgentSuite must add `changeset.schema.json` before P1-3 Done.

### REQ-P1-4 — Authorized neighborhood retrieval + provenance

| Field | Content |
|-------|---------|
| **Priority** | P1 |
| **Description** | Efficient neighborhood queries with provenance references and temporal validity fields, respecting scopes; preferably `as_of_snapshot_id`. |
| **Rationale** | Downstream enrichment without full graph dump. |
| **Synapse responsibility** | Query API + pagination + provenance refs. |
| **Acceptance criteria** | Scope deny enforced; provenance ids resolvable. |
| **Dependencies** | P0 authz; ideally P1-1. |
| **Verification** | Scope isolation + provenance presence tests. |

---

## 6. P2 roadmap (non-blocking)

| ID | Item |
|----|------|
| P2-1 | Optional ingestion of AgentSuite execution-outcome feedback events |
| P2-2 | Large-graph export pagination / streaming bodies |
| P2-3 | Advanced incremental compression |
| P2-4 | Cross-region delivery SLAs |

---

## 7. Proposed HTTP API specification (**TO IMPLEMENT**)

Base path prefix (logical): `/integration/v1`  
All routes require M2M auth per joint ADR + header `X-Contract-Version: agentsuite.synapse.knowledge.v1`.

### 7.1 List snapshots — **TO IMPLEMENT**

`GET /integration/v1/tenants/{synapse_tenant_id}/snapshots`

**Query:** `after_sequence` (optional int), `limit` (default 50, max 200), optional filters `fact_scope`, `acl_policy`  

**Response 200:**

```json
{
  "contract_version": "agentsuite.synapse.knowledge.v1",
  "items": [
    {
      "contract_version": "agentsuite.synapse.knowledge.v1",
      "snapshot_id": "snap_01JEXAMPLE0001",
      "sequence": 43,
      "created_at": "2026-11-17T08:00:00Z",
      "synapse_tenant_id": "tenant-a",
      "agentsuite_company_id_hint": null,
      "ontology_version": "onto-2026.11.1",
      "schema_version": "snapshot_body.v1",
      "fact_scope": "active",
      "acl_policy": "strict",
      "export_principal_id": "svc_agentsuite_reader",
      "knowledge_scope_version_ids": ["ksv_1"],
      "content_hash": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
      "hash_alg": "sha256",
      "entity_count": 2,
      "fact_count": 1,
      "byte_size": 256,
      "validation_passed": true
    }
  ],
  "next_cursor": null
}
```

**Errors:** 401, 403 (`auth_revoked` / `tenant_mismatch`), 503 (`unavailable`).

### 7.2 Get snapshot — **TO IMPLEMENT**

`GET /integration/v1/tenants/{synapse_tenant_id}/snapshots/{snapshot_id}`

**Response 200:**

```json
{
  "contract_version": "agentsuite.synapse.knowledge.v1",
  "meta": {
    "contract_version": "agentsuite.synapse.knowledge.v1",
    "snapshot_id": "snap_01JEXAMPLE0001",
    "sequence": 43,
    "created_at": "2026-11-17T08:00:00Z",
    "synapse_tenant_id": "tenant-a",
    "agentsuite_company_id_hint": null,
    "ontology_version": "onto-2026.11.1",
    "schema_version": "snapshot_body.v1",
    "fact_scope": "active",
    "acl_policy": "strict",
    "export_principal_id": "svc_agentsuite_reader",
    "knowledge_scope_version_ids": ["ksv_1"],
    "content_hash": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "hash_alg": "sha256",
    "entity_count": 2,
    "fact_count": 1,
    "byte_size": 256,
    "validation_passed": true
  },
  "body": {
    "entities": [
      {"uuid": "ent_a", "name": "Payments API"},
      {"uuid": "ent_b", "name": "Ledger Service"}
    ],
    "facts": [
      {
        "uuid": "fact_1",
        "source_uuid": "ent_a",
        "target_uuid": "ent_b",
        "relation_type": "depends_on"
      }
    ],
    "reports": []
  }
}
```

Optional: also offer `Accept: application/gzip` returning the same JSON object gzipped — hash still over canonical body, not gzip bytes.

### 7.3 Authorization status — **TO IMPLEMENT**

`GET /integration/v1/tenants/{synapse_tenant_id}/authorization/status?principal_id=svc_agentsuite_reader`

```json
{
  "contract_version": "agentsuite.synapse.knowledge.v1",
  "synapse_tenant_id": "tenant-a",
  "principal_id": "svc_agentsuite_reader",
  "allowed": true,
  "observed_at": "2026-11-17T09:00:00Z",
  "knowledge_scope_version_ids": ["ksv_1"],
  "deny_reason": null
}
```

### 7.4 Revocation event (push) — **TO IMPLEMENT** (P0 recommended / P1 acceptable if status is solid)

Payload (AgentSuite ingest endpoint is AgentSuite-owned; Synapse emits):

```json
{
  "contract_version": "agentsuite.synapse.knowledge.v1",
  "event_type": "knowledge.access.revoked",
  "event_id": "evt_01JREVOKEXXX",
  "occurred_at": "2026-11-17T09:05:00Z",
  "synapse_tenant_id": "tenant-a",
  "subject": {
    "kind": "principal",
    "id": "svc_agentsuite_reader"
  },
  "effect": "deny_retrieve_and_query",
  "invalidates_snapshots_before_sequence": null
}
```

### 7.5 Error envelope

```json
{
  "contract_version": "agentsuite.synapse.knowledge.v1",
  "error": {
    "code": "auth_revoked",
    "message": "principal no longer authorized for tenant-a knowledge scopes",
    "retryable": false,
    "details": {
      "correlation_id": "req_01JCORR"
    }
  }
}
```

### 7.6 P1 ChangeSet example (schema pending)

```json
{
  "contract_version": "agentsuite.synapse.knowledge.v1",
  "from_sequence": 43,
  "to_sequence": 44,
  "from_snapshot_id": "snap_01JEXAMPLE0001",
  "to_snapshot_id": "snap_01JEXAMPLE0002",
  "synapse_tenant_id": "tenant-a",
  "export_principal_id": "svc_agentsuite_reader",
  "fact_scope": "active",
  "acl_policy": "strict",
  "knowledge_scope_version_ids": ["ksv_1"],
  "changed_entity_ids": ["ent_a"],
  "changed_fact_ids": ["fact_2"],
  "invalidated_entity_ids": [],
  "invalidated_fact_ids": ["fact_1"],
  "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
}
```

---

## 8. Data schemas and examples

**Published schemas (authoritative shapes):**

| Artifact | Purpose |
|----------|---------|
| `snapshot_meta.schema.json` | Meta required fields |
| `snapshot_body.schema.json` | Body `entities`/`facts`/`reports` |
| `authorization_status.schema.json` | Status pull |
| `revocation_event.schema.json` | Revoke event |
| `error_envelope.schema.json` | Errors |

**Missing schema work (explicit):**

1. Publish `scope_fingerprint` on meta **or** document pure derivation (ADR). Prefer adding optional/required field in a schema minor update.  
2. `list_snapshots_response.schema.json`  
3. `get_snapshot_response.schema.json` (`meta` + `body`)  
4. `changeset.schema.json` (P1)  
5. `snapshot_notification.schema.json` (P1)  

Synapse should vendor/copy the published schemas into its repo and fail CI on incompatible exports.

---

## 9. Security, authorization, and revocation

| Guarantee | Synapse | AgentSuite |
|-----------|---------|------------|
| Tenant isolation on graph/export/retrieve | ✓ | Maps tenant → company; rejects mismatch |
| Least-privilege M2M principal | ✓ issue/scopes | Stores credentials; no privilege expansion |
| Scope-limited reads | ✓ | Does not re-expand ACL-removed facts |
| Snapshot authz binding | ✓ principal/scopes/acl on meta + enforce on GET | Cursor/domain isolation |
| Revocation enforcement | ✓ deny retrieve; status/events | Epoch bump; fail closed; 300s freshness |
| TLS in transit | ✓ | ✓ |
| Audit logging of export/retrieve/deny | ✓ | ✓ local apply/revoke |
| Replay protection (events) | ✓ event_id | Idempotent consume |
| No access escalation via graph edges | ✓ | Execution grants separate |
| Data minimization / redaction in export | ✓ ACL policies | Bounded local projections |
| Snapshot retention/deletion | ✓ policy | Local purge on revoke; no assume re-fetch forever |

**ACL policies (existing Synapse concepts):** `strict` / `balanced` / `permissive` — retain semantics; document precisely in OpenAPI.

---

## 10. Acceptance test matrix

| ID | Test | Expected | Evidence |
|----|------|----------|----------|
| T1 | Two snapshots same OrderingDomain | Monotonic sequence | CI log + fixture ids |
| T2 | Two principals/scopes same tenant | Different domain/content as scoped | Dual principal run |
| T3 | Cross-tenant get/list | Denied | 403 + envelope |
| T4 | Double GET same snapshot_id | Identical content_hash | Hash equality |
| T5 | GET via gzip vs identity encoding | Same content_hash | Transport matrix |
| T6 | Duplicate list/get | Safe / identical | Idempotency |
| T7 | Out-of-order observe (client) | Synapse list still ordered; no sequence reuse | Export stress |
| T8 | Bad contract version | `ontology_incompatible` | Negative test |
| T9 | Ontology mismatch policy | Documented reject/warn | Spec + test |
| T10 | Principal revoke | Status false; GET deny | Revoke drill |
| T11 | Scope version remove | Future exports omit data; old GET policy documented | Scope drill |
| T12 | Status older than 300s (AgentSuite) | Consumer fail closed | Joint test |
| T13 | Unauthorized historical GET after revoke | Deny | Security test |
| T14 | Missing snapshot_id | `snapshot_not_found` | Negative |
| T15 | Synapse outage | `unavailable` retryable | Chaos |
| T16 | Pagination after_sequence | Complete coverage | Walk-to-end |
| T17 | Schema validate meta/body | Pass published JSON Schema | CI |
| T18 | AgentSuite CDC suite vs live | All P0 green | Joint gate |

Supply: OpenAPI, schema pack, fixtures, CI links, signed readiness checklist (§14).

---

## 11. Synapse engineering backlog

Verified Synapse modules to **extend** (from prior source inspection of `navdeep-r/CDC`):  
`backend/kg_export/` (SnapshotBuilder), `backend/app/routers/export.py`, `backend/kg_acl/`, `backend/kg_serializer/`, `backend/kg_contracts/`, ontology registry, existing auth/RBAC. Do not invent unverified paths.

### WS1 — Snapshot export metadata and ordering (P0)

- Deliverables: OrderingDomain sequence allocator; meta fields tenant/principal/scopes/ontology/schema; immutable snapshot_id.  
- Tests: T1, T2, T7.  
- DoD: Validated snapshot rows include all P0 meta fields; sequences monotonic per domain.

### WS2 — Canonical hashing and immutable storage (P0)

- Deliverables: ADR-compatible hasher; store canonical body; meta.content_hash.  
- Tests: T4, T5, T17.  
- DoD: Golden hash vectors match AgentSuite fixtures.

### WS3 — Service authentication and authorization status (P0)

- Deliverables: M2M principal; status endpoint; joint credential ADR.  
- Tests: T3, T10, T12 (joint).  
- DoD: Unauthenticated denied; status reflects revoke within SLA (document).

### WS4 — Retrieval and pagination APIs (P0)

- Deliverables: list/get **TO IMPLEMENT** routes; OpenAPI.  
- Tests: T4, T14, T16.  
- DoD: Reproducible GET; pagination complete.

### WS5 — Revocation and scope-version propagation (P0)

- Deliverables: enforce deny on retrieve; optional signed revoke events.  
- Tests: T10, T11, T13.  
- DoD: Post-revoke GET fails; status `allowed=false`.

### WS6 — Versioning, schemas, errors (P0)

- Deliverables: contract header; error envelope; schema pack in Synapse CI.  
- Tests: T8, T9, T17.  
- DoD: Envelope-only errors for integration routes.

### WS7 — Contract testing and integration verification (P0)

- Deliverables: fixtures; CDC compatibility; readiness declaration.  
- Tests: T18.  
- DoD: Joint sign-off checklist complete.

### WS8 — P1 incremental updates and graph query enhancements

- Deliverables: P1-1..4; changeset schema.  
- Tests: as-of, notify, changeset, neighborhood.  
- DoD: Documented as P1; not required for P0.

---

## 12. Cross-team dependencies and sequencing

```text
Joint approve credential ADR + this requirements doc
        │
        ├─ Synapse: WS1–WS6 in parallel
        │
        └─ AgentSuite: KnowledgeAccess adapters/CDC (separate)
                │
                ▼
        Joint T18 against deployed Synapse
                │
                ▼
        P0 readiness declaration
                │
                ▼
        P1 backlog
```

Synapse provides AgentSuite:

- Frozen OpenAPI for `/integration/v1`  
- Versioned JSON Schemas  
- Valid request/response fixtures  
- Service auth setup instructions  
- Test environment URLs  
- Sample exports (strict/active)  
- Authz/revoke drill scripts  
- Contract test results  
- Changelog + known limitations  
- Explicit **P0 readiness** statement  

---

## 13. Definition of Done (P0)

P0 is **complete** when **all** are true:

1. REQ-P0-1 … REQ-P0-9 implemented on a deployed Synapse environment.  
2. Published OpenAPI + schemas validate successful and error responses.  
3. Acceptance matrix T1–T17 pass on that environment.  
4. AgentSuite consumer-driven contract tests pass against the **real** service (T18).  
5. Written P0 readiness declaration signed by Synapse owner.  

**Not sufficient:** code merged only; unauthenticated export-only paths; undocumented hash differences.

---

## 14. Open decisions needing joint approval

1. M2M credential mechanism (mTLS vs JWT vs HMAC).  
2. Exact public base URL mounting (`/integration/v1` vs existing `/api/v1/export/...` dual surface).  
3. Whether `scope_fingerprint` is emitted by Synapse or derived-only.  
4. Snapshot retention duration and legal-hold deletes.  
5. Whether revoke push is required for P0 or status-only.  
6. P1 notification channel (webhook URL registration).  

---

## 15. Appendix — Verified Synapse capabilities vs target

| Area | Verified in Synapse repo (prior inspection) | Target gap |
|------|---------------------------------------------|------------|
| Snapshot gzip export + ACL policies | Yes (`kg_export`, export router) | Need v1 meta fields + domain sequence |
| List/download snapshots | Yes (legacy paths) | Need **TO IMPLEMENT** integration routes + auth |
| AuthorizedGraph RBAC | Yes (`kg_acl`) | Bind to M2M principal + status API |
| Canonical node models | Yes (`kg_serializer` / contracts) | Align body with hash canonicalization |
| Push to AgentSuite URL | Yes (unauthenticated httpx POST) | Prefer pull; if push kept, must sign |
| Version string `v{time}-{4hex}` | Yes | Replace/augment with immutable id + domain `sequence` |
| `tenant_id` / `ontology_version` / `content_hash` / principal in payload | Absent | Required P0 |
| Downstream change-feed for AgentSuite | Not verified (`kg_events` is inbound) | P1 ChangeSet/notify — not Kafka-mandated |
| Default delivery URL → Synapse :8001 | Misaimed | Fix; do not treat as AgentSuite |

---

## One-page P0 implementation checklist (Synapse)

- [ ] Joint credential ADR approved  
- [ ] OrderingDomain sequence allocator transactional  
- [ ] Immutable `snapshot_id` + reproducible blob store  
- [ ] Meta: tenant, principal, scopes, fact_scope, acl_policy, ontology_version, schema_version, content_hash, validation_passed  
- [ ] Canonical SHA-256 body hash per ADR (entities/facts/reports only)  
- [ ] `GET/LIST /integration/v1/tenants/{id}/snapshots` **TO IMPLEMENT** + auth  
- [ ] `GET .../snapshots/{snapshot_id}` returns `{meta, body}`  
- [ ] `GET .../authorization/status`  
- [ ] Retrieve denied after principal/scope/tenant revoke  
- [ ] Error envelope + `X-Contract-Version` negotiation  
- [ ] OpenAPI + JSON Schemas in CI  
- [ ] Fixtures + golden hashes shared with AgentSuite  
- [ ] Isolation tests (tenant, principal/scope) green  
- [ ] AgentSuite CDC + live T18 green  
- [ ] Written P0 readiness declaration  

---

*End of Synapse V2 integration requirements for the KG team.*
