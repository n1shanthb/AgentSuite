# Phase 2A — PostgreSQL migration proposal (revised)

**Document status:** Revised after review — **DDL not applied**  
**Prior verdict on v1 proposal:** **NO-GO**  
**This revision assessment:** **CONDITIONAL GO** — see §12  
**Date:** 2026-11-17  
**Preserves:** Synapse = KG SoT; AgentSuite = ops SoT; frozen KnowledgeAccess / ADR contract  
**Does not:** recreate Synapse graph DB; authorize Brain/workflow work; modify production code

Phase 2A runtime today uses `InMemoryKnowledgeStore`. This document is the durable Postgres design for review **before** any migration is written or applied.

---

## 0. Review response summary

| Review theme | Correction in this revision |
|--------------|----------------------------|
| Snapshot identity / tenant isolation | Internal `snapshot_ref_id`; upstream ids scoped; ordering-domain columns + validated key |
| Epoch fencing | Shared lock protocol; epoch check at commit; read-time epoch + 300s freshness |
| Durable idempotent processing | Receipt ≠ apply; DB uniqueness; replay/out-of-order/crash rules |
| Projection storage | Bounded JSONB **manifest** (+ optional content-addressed body); not a graph DB |
| Relational constraints | Exact PKs/FKs/CHECKs/UNIQUEs/indexes; `companies.id` String(64) |
| Receipts / revocation | Current state vs attempt history; issuer+tenant+event_id; revoke never restores |
| Rollout / rollback | Additive DDL; feature flag; fixture/Postgres tests without live Synapse |

---

## 1. Ownership boundary (unchanged)

| Data | Owner |
|------|-------|
| Canonical entities/facts/episodes/ontology | **Synapse** |
| IdentityMap, cursors, receipts, epochs, bounded projections | **AgentSuite Postgres** |
| Execution grants / agents / workflows / runs | **AgentSuite** (existing + future; not this migration) |

Seven logical table families remain. Physical layout expands receipts/attempts and uses an internal snapshot reference id.

**Existing ORM company id:** `companies.id` = `String(64)` (e.g. `"default"`). All `agentsuite_company_id` columns are `VARCHAR(64)` **FK → companies(id)**.

---

## 2. Snapshot identity and tenant isolation

### 2.1 Internal snapshot reference

**`snapshot_ref_id`** = AgentSuite-generated opaque id (`snapref_` + ulid/uuid).

Used as the **consistent foreign key** across:

- `knowledge_snapshot_refs`
- `knowledge_snapshot_bodies`
- `knowledge_projections`
- `knowledge_cursors.last_applied_snapshot_ref_id`
- `knowledge_snapshot_receipts` / attempts

**Upstream `synapse_snapshot_id` is never used alone for authorization isolation.** Authorization always includes `agentsuite_company_id` (+ epoch / brain-read gates).

### 2.2 Uniqueness domains

| Identity | Uniqueness scope |
|----------|------------------|
| `snapshot_ref_id` | Global PK (AgentSuite-internal) |
| `(agentsuite_company_id, synapse_tenant_id, synapse_snapshot_id)` | Unique — same upstream id may exist for another company only if IdentityMap allowed (normally one active company per tenant; see §6) |
| `(agentsuite_company_id, ordering_domain_key, sequence)` | Unique among **applied** snapshots (enforced on refs with `apply_state = 'applied'`) |
| `(agentsuite_company_id, ordering_domain_key)` | One cursor row |

### 2.3 Ordering domain — store components and validate key

Store **both** the serialized `ordering_domain_key` **and** its components. On write, recompute key from components and **CHECK / application assert** equality.

Components (ADR Decision 1):

```text
synapse_tenant_id
export_principal_id
scope_fingerprint          -- sha256 hex of sorted knowledge_scope_version_ids
fact_scope                 -- active | all
acl_policy                 -- strict | balanced | permissive
ordering_domain_key        -- deterministic join of the above
```

Also persist `knowledge_scope_version_ids JSONB` (sorted array) for audit/rebuild of fingerprint.

Cursors reference `last_applied_snapshot_ref_id` **only** when that ref’s `(company_id, ordering_domain_key)` matches the cursor’s domain (enforced in apply transaction; defensive CHECK via trigger or app invariant — see §6).

---

## 3. Authorization epoch fencing

### 3.1 State on IdentityMap

`knowledge_access_epoch BIGINT NOT NULL` — monotonic per company.  
`last_authz_observed_at`, `last_authz_allowed`, `authz_max_age_seconds` (default 300).

### 3.2 Shared lock protocol

**All** snapshot-apply activations and revocation epoch bumps take:

```sql
SELECT ... FROM knowledge_identity_maps
 WHERE agentsuite_company_id = $company
 FOR UPDATE;
```

in the same transaction as the mutating writes.

### 3.3 Snapshot apply fencing (pseudocode)

```text
BEGIN;
  identity = SELECT * FROM knowledge_identity_maps WHERE company=$c FOR UPDATE;
  assert identity.active AND brain_read_authorized;
  epoch_at_start = identity.knowledge_access_epoch;

  -- durable receive (idempotent) — see §4
  receipt = upsert_received(...);

  verify content_hash; reject conflicting hash (unique violation / explicit reject);
  validate ordering_domain components → key;

  IF sequence < cursor.last_applied_sequence FOR same domain:
      store ref as applied_historical (or received-only per §4); DO NOT move cursor; COMMIT; return;

  build projection rows with access_epoch := epoch_at_start;

  -- re-read epoch under same lock (same row already locked)
  IF identity.knowledge_access_epoch != epoch_at_start:
      ROLLBACK;  -- or mark receipt rejected_epoch_changed; never activate
      fail closed;

  activate projection; advance cursor; set receipt.state=applied;
COMMIT;
```

**Never activate** a projection if epoch changed after `epoch_at_start` and before commit.

### 3.4 Revocation fencing (pseudocode)

```text
BEGIN;
  identity = SELECT * FROM knowledge_identity_maps WHERE company=$c FOR UPDATE;
  -- or resolve company via (issuer, synapse_tenant_id)

  INSERT revocation_event (issuer, tenant, event_id, ...) ON CONFLICT DO NOTHING;
  IF not inserted: COMMIT; return;  -- replay safe, no epoch bump

  identity.knowledge_access_epoch += 1;
  identity.last_authz_allowed = false;
  identity.last_authz_observed_at = event.occurred_at;

  UPDATE knowledge SET status='revoked', revoked_at=now()
   WHERE company=$c AND status='active';

  -- do NOT clear receipt history; do NOT reactivate prior projections
COMMIT;
```

Revocation **never restores** access. Restoration requires a **new** successful authz observation + **new** snapshot apply under the new epoch (new projection rows or re-apply with new `access_epoch`).

### 3.5 KnowledgeAccess reads (fail closed)

Before serving projection/body for **new reasoning**:

1. Load IdentityMap; require `mapping_status=active` and `brain_read_authorized`.  
2. Require `last_authz_allowed IS TRUE`.  
3. Require `now - last_authz_observed_at <= authz_max_age_seconds` (default **300**); else `auth_freshness_expired`.  
4. Load projection by `(company, snapshot_ref_id)`; require `status='active'` AND `access_epoch = identity.knowledge_access_epoch`.  
5. Else fail closed (`auth_revoked` / `auth_freshness_expired` / `unavailable`).

---

## 4. Durable and idempotent processing

### 4.1 Separate receive from apply

| State | Meaning |
|-------|---------|
| `received` | Meta+hash(+body) durably stored; not activated for reasoning |
| `applying` | Worker claimed apply (lease); crash → recoverable |
| `applied` | Projection active (or historical non-cursor apply); cursor updated if appropriate |
| `rejected` | Terminal failure (integrity, tenant, epoch race, policy) |
| `skipped_older` | Valid store; sequence behind cursor; not current |

**Current state** lives on `knowledge_snapshot_receipts`.  
**Attempt history** lives on `knowledge_snapshot_receipt_attempts` (append-only).

### 4.2 DB-enforced idempotency

- Unique `(agentsuite_company_id, synapse_tenant_id, synapse_snapshot_id, content_hash)` on receipt/ref for successful receive path.  
- Same snapshot id + **different** hash → insert conflict or explicit `rejected` row with `integrity_failure`; **never** overwrite body.  
- Re-receive same hash → no-op return existing `snapshot_ref_id`.

### 4.3 Replay / out-of-order / cursor regression

- **Replay same hash:** idempotent success.  
- **Out-of-order older sequence (same domain):** allow `received`/`skipped_older`; **forbid** decreasing `last_applied_sequence`.  
- **Equal sequence, different snapshot_id (same domain):** reject (`ordering_domain_mismatch`).  
- **Interrupted `applying`:** recovery job finds leases older than TTL, resets to `received` or retries apply under epoch fence; must not create two `active` projections for same domain “current” cursor.

### 4.4 Crash recovery

1. On startup/worker tick: find receipts `applying` with `lease_expires_at < now()` → set `received` + attempt row `crashed`, retry apply.  
2. Never mark `applied` until projection + cursor (if advancing) commit with epoch fence.  
3. Orphan bodies without receipt: GC job; not readable for reasoning.  
4. Do **not** assume Synapse still has the snapshot for re-download after revoke/delete — recovery must prefer **local durable body** keyed by `snapshot_ref_id` / content_hash when present.

---

## 5. Projection storage (not a graph DB)

### 5.1 Decision (frozen for this proposal)

**Projection = bounded JSONB manifest**, not a node/edge graph schema.

Contents (minimized):

- `entity_ids` (Synapse UUIDs present in snapshot)  
- `fact_ids`  
- optional `resource_hints` (type/external_id extracted for AgentSuite resource maps)  
- `content_hash`, `ontology_version`, `synapse_snapshot_id`  
- **no** full episode text warehouses, embeddings, or adjacency indexes as SoT

**Body storage:** optional `knowledge_snapshot_bodies` row (JSONB or bytea of canonical body) **content-addressed by hash**, FK to `snapshot_ref_id`.  

**Default for Phase 2A Postgres:** store canonical body JSONB when `byte_size <= 8 MiB`; larger bodies → object-store URI + hash (see §8). Reasoning uses local body when active; live Synapse retrieve is **enrichment / rebuild assist**, not required for every read if body retained.

### 5.2 Bounds

| Bound | Initial value |
|-------|----------------|
| Max entities in projection | 50_000 |
| Max facts | 200_000 |
| Max body JSONB | 8 MiB |
| Max object-store object | 64 MiB (align Synapse export cap) |

Exceed → `rejected` / `unavailable`, do not activate.

### 5.3 Revocation behavior

- Logical: `status='revoked'`, unreadable to KnowledgeAccess.  
- Physical: async wipe/null `body_json` / delete object; manifest may remain for audit with redaction policy (**Open** TTL).  
- Must not re-activate on event replay.

---

## 6. Complete table design and SQL constraints

> Types: `VARCHAR(64)` for company ids to match `companies.id`.  
> Timestamps: `TIMESTAMPTZ`.  
> Exact SQL is proposal text — **not executed**.

### 6.1 `knowledge_identity_maps`

```sql
CREATE TABLE knowledge_identity_maps (
  agentsuite_company_id   VARCHAR(64) PRIMARY KEY
    REFERENCES companies(id),
  synapse_tenant_id       TEXT NOT NULL,
  mapping_status          TEXT NOT NULL CHECK (mapping_status IN ('active','disabled')),
  brain_read_authorized   BOOLEAN NOT NULL DEFAULT FALSE,
  knowledge_access_epoch  BIGINT NOT NULL DEFAULT 0 CHECK (knowledge_access_epoch >= 0),
  authz_max_age_seconds   INT NOT NULL DEFAULT 300 CHECK (authz_max_age_seconds > 0),
  last_authz_observed_at  TIMESTAMPTZ,
  last_authz_allowed      BOOLEAN,
  export_principal_id     TEXT,
  created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One active AgentSuite company per Synapse tenant (single-tenant product today).
-- Reassess if multi-company-per-tenant is required; until then keep this fence.
CREATE UNIQUE INDEX uq_knowledge_identity_active_tenant
  ON knowledge_identity_maps (synapse_tenant_id)
  WHERE mapping_status = 'active';
```

**Rationale for unique active tenant:** prevents two companies from sharing one Synapse tenant’s snapshots/epochs and accidentally crossing authorization domains. Disabled rows may retain historical tenant values (partial unique allows multiples only when not active — if multiple disabled share tenant, use additional surrogate; prefer soft-disable single row).

### 6.2 `knowledge_snapshot_refs`

```sql
CREATE TABLE knowledge_snapshot_refs (
  snapshot_ref_id         TEXT PRIMARY KEY,  -- snapref_…
  agentsuite_company_id   VARCHAR(64) NOT NULL REFERENCES companies(id),
  synapse_tenant_id       TEXT NOT NULL,
  synapse_snapshot_id     TEXT NOT NULL,
  sequence                BIGINT NOT NULL CHECK (sequence >= 0),
  content_hash            TEXT NOT NULL CHECK (content_hash ~ '^sha256:[0-9a-f]{64}$'),
  -- ordering domain components
  export_principal_id     TEXT NOT NULL,
  scope_fingerprint       TEXT NOT NULL CHECK (scope_fingerprint ~ '^[0-9a-f]{64}$'),
  knowledge_scope_version_ids JSONB NOT NULL,
  fact_scope              TEXT NOT NULL CHECK (fact_scope IN ('active','all')),
  acl_policy              TEXT NOT NULL CHECK (acl_policy IN ('strict','balanced','permissive')),
  ordering_domain_key     TEXT NOT NULL,
  ontology_version        TEXT NOT NULL,
  schema_version          TEXT NOT NULL,
  meta_json               JSONB NOT NULL,
  integrity               TEXT NOT NULL CHECK (integrity IN ('verified','hash_mismatch','unsigned')),
  apply_state             TEXT NOT NULL CHECK (apply_state IN (
                            'received','applying','applied','rejected','skipped_older')),
  access_epoch_at_apply   BIGINT,  -- set when applied
  received_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
  applied_at              TIMESTAMPTZ,
  lease_owner             TEXT,
  lease_expires_at        TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_snapref_company_tenant_upstream
  ON knowledge_snapshot_refs (agentsuite_company_id, synapse_tenant_id, synapse_snapshot_id);

-- One applied snapshot per sequence within ordering domain
CREATE UNIQUE INDEX uq_snapref_domain_sequence_applied
  ON knowledge_snapshot_refs (agentsuite_company_id, ordering_domain_key, sequence)
  WHERE apply_state = 'applied';

CREATE INDEX ix_snapref_company_domain_seq
  ON knowledge_snapshot_refs (agentsuite_company_id, ordering_domain_key, sequence);

-- App must validate: ordering_domain_key == join(components)
```

### 6.3 `knowledge_snapshot_bodies`

```sql
CREATE TABLE knowledge_snapshot_bodies (
  snapshot_ref_id         TEXT PRIMARY KEY
    REFERENCES knowledge_snapshot_refs(snapshot_ref_id) ON DELETE CASCADE,
  agentsuite_company_id   VARCHAR(64) NOT NULL REFERENCES companies(id),
  content_hash            TEXT NOT NULL CHECK (content_hash ~ '^sha256:[0-9a-f]{64}$'),
  storage_kind            TEXT NOT NULL CHECK (storage_kind IN ('jsonb','object_store')),
  body_json               JSONB,
  object_uri              TEXT,
  object_etag             TEXT,
  byte_size               BIGINT NOT NULL CHECK (byte_size >= 0),
  created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
  purged_at               TIMESTAMPTZ,
  CHECK (
    (storage_kind = 'jsonb' AND body_json IS NOT NULL AND object_uri IS NULL)
    OR (storage_kind = 'object_store' AND object_uri IS NOT NULL)
    OR (purged_at IS NOT NULL AND body_json IS NULL AND object_uri IS NULL)
  )
);

CREATE INDEX ix_snapbody_company ON knowledge_snapshot_bodies (agentsuite_company_id);
```

### 6.4 `knowledge_cursors`

```sql
CREATE TABLE knowledge_cursors (
  agentsuite_company_id          VARCHAR(64) NOT NULL REFERENCES companies(id),
  ordering_domain_key            TEXT NOT NULL,
  -- denormalized domain components for validation
  synapse_tenant_id              TEXT NOT NULL,
  export_principal_id            TEXT NOT NULL,
  scope_fingerprint              TEXT NOT NULL,
  fact_scope                     TEXT NOT NULL CHECK (fact_scope IN ('active','all')),
  acl_policy                     TEXT NOT NULL CHECK (acl_policy IN ('strict','balanced','permissive')),
  last_applied_sequence          BIGINT,
  last_applied_snapshot_ref_id   TEXT REFERENCES knowledge_snapshot_refs(snapshot_ref_id),
  last_applied_content_hash      TEXT,
  last_applied_at                TIMESTAMPTZ,
  PRIMARY KEY (agentsuite_company_id, ordering_domain_key),
  CHECK (
    (last_applied_sequence IS NULL AND last_applied_snapshot_ref_id IS NULL)
    OR (last_applied_sequence IS NOT NULL AND last_applied_snapshot_ref_id IS NOT NULL)
  )
);

CREATE INDEX ix_cursor_ref ON knowledge_cursors (last_applied_snapshot_ref_id);
```

**Domain match:** apply transaction loads ref by `last_applied_snapshot_ref_id` and asserts `ref.ordering_domain_key = cursor.ordering_domain_key` and component equality. Optional DB trigger can enforce this on UPDATE.

### 6.5 `knowledge_projections`

```sql
CREATE TABLE knowledge_projections (
  snapshot_ref_id         TEXT PRIMARY KEY
    REFERENCES knowledge_snapshot_refs(snapshot_ref_id) ON DELETE CASCADE,
  agentsuite_company_id   VARCHAR(64) NOT NULL REFERENCES companies(id),
  ordering_domain_key     TEXT NOT NULL,
  access_epoch            BIGINT NOT NULL CHECK (access_epoch >= 0),
  status                  TEXT NOT NULL CHECK (status IN ('active','revoked','quarantined')),
  entity_ids              JSONB NOT NULL,
  fact_ids                JSONB NOT NULL,
  resource_hints          JSONB NOT NULL DEFAULT '[]'::jsonb,
  content_hash            TEXT NOT NULL,
  ontology_version        TEXT NOT NULL,
  created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
  revoked_at              TIMESTAMPTZ
);

-- At most one active projection per company+domain may be treated as "current"
-- by cursor; multiple active historical pins allowed only if product requires.
-- Fence: no two actives with same domain and same access_epoch competing as current
-- is enforced via cursor pointer, not unique-active-all.

CREATE INDEX ix_proj_company_status_epoch
  ON knowledge_projections (agentsuite_company_id, status, access_epoch);

CREATE INDEX ix_proj_company_domain
  ON knowledge_projections (agentsuite_company_id, ordering_domain_key);
```

### 6.6 `knowledge_snapshot_receipts` (current state)

```sql
CREATE TABLE knowledge_snapshot_receipts (
  receipt_id              BIGSERIAL PRIMARY KEY,
  snapshot_ref_id         TEXT NOT NULL UNIQUE
    REFERENCES knowledge_snapshot_refs(snapshot_ref_id) ON DELETE CASCADE,
  agentsuite_company_id   VARCHAR(64) NOT NULL REFERENCES companies(id),
  synapse_tenant_id       TEXT NOT NULL,
  synapse_snapshot_id     TEXT NOT NULL,
  content_hash            TEXT NOT NULL,
  ordering_domain_key     TEXT NOT NULL,
  processing_state        TEXT NOT NULL CHECK (processing_state IN (
                            'received','applying','applied','rejected','skipped_older')),
  detail                  TEXT NOT NULL DEFAULT '',
  updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX uq_receipt_idempotency
  ON knowledge_snapshot_receipts
  (agentsuite_company_id, synapse_tenant_id, synapse_snapshot_id, content_hash);
```

### 6.7 `knowledge_snapshot_receipt_attempts` (history)

```sql
CREATE TABLE knowledge_snapshot_receipt_attempts (
  attempt_id              BIGSERIAL PRIMARY KEY,
  receipt_id              BIGINT NOT NULL
    REFERENCES knowledge_snapshot_receipts(receipt_id) ON DELETE CASCADE,
  attempt_no              INT NOT NULL CHECK (attempt_no >= 1),
  from_state              TEXT NOT NULL,
  to_state                TEXT NOT NULL,
  result                  TEXT NOT NULL CHECK (result IN ('ok','error','crash')),
  error_code              TEXT,
  detail                  TEXT,
  created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (receipt_id, attempt_no)
);
```

### 6.8 `knowledge_revocation_events`

```sql
CREATE TABLE knowledge_revocation_events (
  issuer                  TEXT NOT NULL,           -- upstream issuer id / service name
  synapse_tenant_id       TEXT NOT NULL,
  event_id                TEXT NOT NULL,
  subject_kind            TEXT NOT NULL CHECK (subject_kind IN ('principal','scope_version','tenant')),
  subject_id              TEXT NOT NULL,
  effect                  TEXT NOT NULL CHECK (effect = 'deny_retrieve_and_query'),
  occurred_at             TIMESTAMPTZ NOT NULL,
  payload_json            JSONB NOT NULL,
  agentsuite_company_id   VARCHAR(64) REFERENCES companies(id),
  epoch_after             BIGINT,                  -- epoch value after processing
  processed_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (issuer, synapse_tenant_id, event_id)
);

CREATE INDEX ix_revoke_company ON knowledge_revocation_events (agentsuite_company_id, processed_at DESC);
```

Replay of the same `(issuer, tenant, event_id)` is a no-op (PK conflict → skip). It **must not** decrement epoch or set projections back to `active`.

---

## 7. Object-store consistency (if used)

1. Write object first with key `sha256/{hash}` (immutable).  
2. Insert `knowledge_snapshot_bodies` with `object_uri` + `content_hash` in same DB transaction as `received` receipt **after** HEAD/ETag verify.  
3. If DB commits but object missing → receipt stays `received`/`rejected`; reasoning fail closed; repair job re-fetches from Synapse **only if still authorized**, else leave purged.  
4. If object exists without DB row → GC by lifecycle policy (not readable).  
5. On revoke: DB status first; async delete object; never rely on Synapse still serving the snapshot.

---

## 8. Security and concurrency test matrix

| # | Scenario | Expected |
|---|----------|----------|
| S1 | Two companies, same upstream snapshot id string | Isolated by company FK; no cross read |
| S2 | Apply under epoch E; concurrent revoke bumps to E+1 before commit | Apply aborts; no active projection at E |
| S3 | Authz observation age > 300s | Read fail closed `auth_freshness_expired` |
| S4 | Duplicate receive same hash | Idempotent; one `snapshot_ref_id` |
| S5 | Same upstream id, different hash | Reject; no overwrite |
| S6 | Older sequence after cursor advanced | `skipped_older`; cursor unchanged |
| S7 | Equal sequence different snapshot_id same domain | Reject |
| S8 | Crash mid-`applying` | Lease expiry → retry; no duplicate active current |
| S9 | Revocation event replay | No second epoch bump; projections stay revoked |
| S10 | Cursor points at ref in other domain | Apply/update rejected by invariant |
| S11 | Postgres store + fixture client only (no live Synapse) | Full apply/revoke/read tests pass |
| S12 | Feature flag off | Code paths use InMemory or no-op; tables unused |
| S13 | Body purged after revoke | Reasoning denied; audit refs ok |
| S14 | Concurrent two applies same domain | Serialized by IdentityMap `FOR UPDATE` + unique sequence |

---

## 9. Rollout procedure (additive, V1-preserving)

1. **Approve** this revised proposal (CONDITIONAL GO → GO).  
2. Add migration creating tables above **empty** — no changes to `agents`, `workspaces`, `runs`, V1 ingest.  
3. Ship `PostgresKnowledgeStore` behind flag `KNOWLEDGE_STORE=memory|postgres` (default `memory` until soak).  
4. CI: contract tests against **Postgres + FixtureSynapseClient** (no live Synapse required).  
5. Concurrency/crash tests in CI (matrix §8).  
6. Staging: optional live Synapse pull when P0 ready; readiness remains non-`e2e_verified` until P0 E2E gate.  
7. Enable `postgres` flag per environment deliberately.

**No backfill** of Synapse history required.

---

## 10. Rollback procedure (prefer flag, not DROP)

1. Set `KNOWLEDGE_STORE=memory` (or disable KnowledgeAccess Postgres reads) — **immediate**.  
2. Leave tables in place (additive). Do **not** DROP in emergency rollback.  
3. Optional later: migrate-down only in non-prod after data disposition review.  
4. Revoked/deleted Synapse snapshots are **not** assumed retrievable; rollback must not depend on re-hydration from Synapse for safety-critical denial (denial already local via epoch/status).

V1 catalog ingest / Temporal / agents tables untouched.

---

## 11. Explicit non-goals

- Neo4j / FalkorDB / Graphiti inside AgentSuite  
- Full graph adjacency schema  
- Brain / workflow IR / agent synthesis tables  
- AUTHORITY.md edits  
- Applying DDL in this task  

---

## 12. GO / NO-GO assessment

### Prior proposal (v1)
**NO-GO** — insufficient isolation, epoch fencing, receipt/apply split, constraints, and rollback safety.

### This revised proposal (v2)

| Criterion | Status |
|-----------|--------|
| Internal snapshot_ref identity | Addressed |
| Tenant/company + ordering-domain uniqueness | Addressed |
| Epoch fencing + 300s freshness | Addressed |
| Receive vs apply + crash recovery | Addressed |
| Projection ≠ graph DB | Addressed (bounded manifest) |
| Exact SQL constraints | Addressed |
| Revocation replay safety | Addressed |
| Additive rollout / flag rollback | Addressed |
| Fixture/Postgres without live Synapse | Addressed |

**Assessment: CONDITIONAL GO for writing an additive migration implementing §6.**

Conditions before elevating to unconditional GO / applying DDL:

1. Reviewer accepts **unique active Synapse tenant → one company** partial index.  
2. Reviewer accepts **8 MiB JSONB body default** + object-store overflow.  
3. Migration tooling: **Alembic** selected (versioned revisions + downgrade). V1 spine may still use `schema.py` `create_all`; knowledge-plane tables are Alembic-owned under `portable_core/migrations/` (`alembic.ini`).  
4. Concurrency/negative tests authored in `portable_core/tests/test_knowledge_postgres_phase2a.py` (require disposable Postgres; skip when unavailable).

**Authoring GO / Apply NO-GO:** migration + `PostgresKnowledgeStore` may be authored and tested on disposable local DBs. **Still NO-GO:** applying migrations to production/shared DBs, enabling `KNOWLEDGE_STORE=postgres` in production, or claiming live Synapse E2E readiness.

---

*End of revised Phase 2A PostgreSQL migration proposal.*
