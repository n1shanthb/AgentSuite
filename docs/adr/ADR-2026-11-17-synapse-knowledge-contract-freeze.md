# ADR: Synapse–AgentSuite Knowledge Contract Freeze (Phase 2A)

**Date:** 2026-11-17  
**Status:** Accepted for AgentSuite Phase 2A implementation  
**Contract:** `agentsuite.synapse.knowledge.v1`  
**Related:** `docs/AGENTSUITE_V2_EXTERNAL_KG_DATA_ARCHITECTURE_STUDY.md` §20  

## Context

Phase 2A implements AgentSuite-owned `KnowledgeAccess` against the **target** Synapse integration contract. Three interoperability gaps must be frozen before code and schemas diverge between teams.

## Decision 1 — Ordering domain isolation

**Problem:** A numeric `sequence` is only comparable within a single export universe. Comparing sequences across tenants, principals, scope sets, or export views is invalid and can advance cursors incorrectly.

**Decision:** Define an explicit **OrderingDomain**:

```text
OrderingDomainKey = (
  synapse_tenant_id,
  export_principal_id,
  scope_fingerprint,   # sha256 of sorted knowledge_scope_version_ids, hex
  fact_scope,          # active | all
  acl_policy           # strict | balanced | permissive
)
```

- `sequence` is strictly monotonic **only inside one OrderingDomain**.  
- AgentSuite cursors are keyed by `(agentsuite_company_id, OrderingDomainKey)`.  
- Snapshots from a different domain never update another domain’s “current” cursor.  
- `snapshot_id` remains a globally opaque immutable identifier; uniqueness is required per tenant at minimum.

**Consequences:** Synapse must emit stable `export_principal_id`, `knowledge_scope_version_ids`, `fact_scope`, and `acl_policy` on every snapshot. AgentSuite IdentityMap binds company → tenant; domain binding uses snapshot meta as received.

## Decision 2 — Content hash over canonical payload (not transport)

**Problem:** Hashing gzip bytes or pretty-printed JSON makes integrity checks brittle across compressors and HTTP stacks.

**Decision:**

1. **Hashed object** = snapshot **body** only: `{ "entities", "facts", "reports" }`. Metadata is not included in `content_hash` (meta carries the hash).  
2. **Canonicalization:**  
   - Recursively sort object keys.  
   - Sort `entities` by `uuid` (string).  
   - Sort `facts` by `uuid` (string).  
   - Sort `reports` by `id` if present else by canonical JSON of the report.  
   - Emit UTF-8 JSON with `separators=(",", ":")`, no insignificant whitespace, `ensure_ascii=False`.  
3. **`content_hash`** = `"sha256:" + hex(sha256(canonical_utf8_bytes))`.  
4. **Gzip / HTTP encoding** are transport-only and **never** enter the hash.  
5. AgentSuite always recomputes the hash from the decoded body and compares to meta; mismatch → `integrity_failure`.

**Consequences:** Synapse and AgentSuite must share this canonicalization (schemas + fixtures in-repo). Producers may store bodies in any order on disk if they re-canonicalize before hashing.

## Decision 3 — P0 revocation detection protocol

**Problem:** Cached projections must not feed new Brain reasoning after knowledge access is revoked. Detection must be bounded and fail-closed.

**Decision:**

1. **`knowledge_access_epoch`** (monotonic int per `agentsuite_company_id`) bumps on any of:  
   - Synapse `knowledge.access.revoked` event (principal | scope_version | tenant).  
   - Authenticated status check returning denied.  
   - Local IdentityMap / `brain_read_authorized` disabled.  
2. **Authorization freshness bound** `authz_max_age_seconds` (default **300**):  
   - Before serving knowledge for **new reasoning**, AgentSuite requires a successful authz status observation for that company+principal with `observed_at >= now - authz_max_age_seconds`.  
   - If the bound is exceeded and a refresh cannot be completed → **fail closed** (`auth_freshness_expired` / `unavailable`).  
3. **P0 detection channels** (either sufficient):  
   - **Pull:** `GET .../authorization/status` (target contract).  
   - **Push:** signed `knowledge.access.revoked` event (when Synapse ships; until then pull-only is valid).  
4. **Invalidation:** On epoch bump, all projections for that company with `epoch < current` become unreadable to `KnowledgeAccess` reasoning APIs immediately (logical revoke). Physical delete may be async.  
5. Historical evidence **references** may remain for audit with `freshness_class=revoked`; they are not re-injectable as current grounding.

**Consequences:** Fixture/test adapters may simulate status and revoke events. Production must not claim integration until live P0-7 tests pass.

## Out of scope

- Organizational Brain, workflow IR interpreter, new agent synthesis.  
- Postgres migrations (proposed separately for review).  
- Synapse codebase changes (requested via §20.10 / this ADR).

## References

- Machine schemas: `portable_core/contracts/synapse_knowledge_v1/`  
- Implementation: `portable_core/src/aip/knowledge/`
