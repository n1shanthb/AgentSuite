# Brain Slice 3A — PostgreSQL Schema Proposal (FINAL CONTRACT CORRECTIONS — NOT APPLIED)

**Status:** Proposal only — **NO-GO for migration authoring** until this revision is accepted.  
**Do not create or apply the Brain migration yet.**  
**Do not apply to production/shared databases.**

Aligned to Phase 2A knowledge ORM:

- `knowledge_snapshots.snapshot_ref_id` = `UUID` PK  
- `knowledge_identities.company_id` = `VARCHAR(64)` PK → `companies(id)`  
- Revocation takes `SELECT … FROM knowledge_identities … FOR UPDATE`, bumps epoch, sets `last_authz_allowed=false`, uses **server clock** for `last_authz_observed_at`

Architecture remains approved. This revision fixes only the reviewed database-contract defects.

---

## Corrections vs prior draft

| Issue | Prior defect | This revision |
|-------|--------------|---------------|
| Fingerprint uniqueness | Global UNIQUE on `(company, view, fingerprint)` equated FP→identity | Non-unique lookup index; UNIQUE only `(company, view, fingerprint, subject_id)`; collision → merge proposal |
| Authz fencing | Incomplete vs Phase 2A | `FOR UPDATE` on `knowledge_identities` consistent with revoke; freshness + epoch + pin checks |
| Cross-entity FKs | Weak / trigger-only | Composite FKs where practical + targeted triggers |
| Pin epoch | Treated as snapshot property | Authorization observation; validated against identity epoch separately from snapshot row |
| Immutable proposals | Incomplete field set / audit coupling | Full immutable field list; body_hash verify; append-only audit; status transitions gated |
| Atomic publication | Incomplete rollback / terminal assert | Single txn; `UPDATE … WHERE status='running'` must affect exactly 1 row |
| Activation boundary | Slice 3A CHECKs only | Keep hard non-activation; separate future executable artifact tables |

---

## Exact proposed SQL

```sql
-- REVIEW ONLY — not an applied migration
-- Requires: pgcrypto/gen_random_uuid OR use uuid_generate_v4()
-- Depends on: companies(id),
--             knowledge_snapshots(snapshot_ref_id UUID PK, company_id, snapshot_id, body_hash, ordering_domain_key),
--             knowledge_identities(company_id)

-- ===========================================================================
-- 1. Jobs
-- ===========================================================================
CREATE TABLE brain_jobs (
  job_id                  TEXT PRIMARY KEY,
  company_id              VARCHAR(64) NOT NULL REFERENCES companies(id),
  knowledge_view_id       TEXT NOT NULL,  -- OrderingDomainKey.serialize()
  trigger                 TEXT NOT NULL,
  status                  TEXT NOT NULL
    CHECK (status IN (
      'running',
      'succeeded',
      'failed_assessment',
      'blocked_knowledge',
      'blocked_authz',
      'blocked_policy',
      'needs_more_evidence'
    )),
  assessment_outcomes     JSONB NOT NULL DEFAULT '[]'::jsonb,
  pin_snapshot_id         TEXT,
  pin_snapshot_ref_id     UUID,
  pin_content_hash        TEXT,           -- must equal knowledge_snapshots.body_hash
  pin_epoch               BIGINT,         -- auth observation at pin time; NOT a snapshot column
  lease_owner_id          TEXT,
  lease_fencing_token     BIGINT,
  error_json              JSONB,
  metrics_json            JSONB NOT NULL DEFAULT '{}'::jsonb,
  hypothesis_mode         TEXT NOT NULL DEFAULT 'deterministic',
  created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at            TIMESTAMPTZ,

  -- Composite FK: pin ref must belong to same company (when present)
  CONSTRAINT fk_brain_jobs_pin_snapshot
    FOREIGN KEY (company_id, pin_snapshot_ref_id)
    REFERENCES knowledge_snapshots (company_id, snapshot_ref_id)
    DEFERRABLE INITIALLY DEFERRED,

  CONSTRAINT ck_brain_jobs_pin_tuple CHECK (
    (pin_snapshot_id IS NULL AND pin_snapshot_ref_id IS NULL
      AND pin_content_hash IS NULL AND pin_epoch IS NULL)
    OR
    (pin_snapshot_id IS NOT NULL AND pin_snapshot_ref_id IS NOT NULL
      AND pin_content_hash IS NOT NULL AND pin_epoch IS NOT NULL)
  ),

  CONSTRAINT ck_brain_jobs_terminal_completed CHECK (
    (status = 'running' AND completed_at IS NULL)
    OR
    (status <> 'running' AND completed_at IS NOT NULL)
  )
);

-- knowledge_snapshots needs supporting unique for composite FK:
-- ALTER TABLE knowledge_snapshots
--   ADD CONSTRAINT uq_knowledge_snapshots_company_ref
--   UNIQUE (company_id, snapshot_ref_id);
-- (PK already unique on snapshot_ref_id; composite UNIQUE is additive and safe.)

CREATE INDEX ix_brain_jobs_company_view_created
  ON brain_jobs (company_id, knowledge_view_id, created_at DESC);
CREATE INDEX ix_brain_jobs_status_running
  ON brain_jobs (status) WHERE status = 'running';

-- Pin row verification (snapshot_id + body_hash + ordering domain).
-- pin_epoch is NOT checked against the snapshot row — validated vs knowledge_identities in txn.
CREATE OR REPLACE FUNCTION brain_jobs_pin_snapshot_match() RETURNS trigger AS $$
DECLARE
  snap_id     TEXT;
  snap_hash   TEXT;
  snap_domain TEXT;
BEGIN
  IF NEW.pin_snapshot_ref_id IS NULL THEN
    RETURN NEW;
  END IF;
  SELECT snapshot_id, body_hash, ordering_domain_key
    INTO snap_id, snap_hash, snap_domain
    FROM knowledge_snapshots
   WHERE snapshot_ref_id = NEW.pin_snapshot_ref_id
     AND company_id = NEW.company_id;
  IF snap_id IS NULL THEN
    RAISE EXCEPTION 'pin_snapshot_ref_id not found for company';
  END IF;
  IF snap_id <> NEW.pin_snapshot_id THEN
    RAISE EXCEPTION 'pin_snapshot_id mismatch';
  END IF;
  IF snap_hash <> NEW.pin_content_hash THEN
    RAISE EXCEPTION 'pin_content_hash mismatch vs knowledge_snapshots.body_hash';
  END IF;
  IF snap_domain <> NEW.knowledge_view_id THEN
    RAISE EXCEPTION 'knowledge_view_id must equal snapshot ordering_domain_key';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_brain_jobs_pin_snapshot_match
  BEFORE INSERT OR UPDATE OF pin_snapshot_ref_id, pin_snapshot_id, pin_content_hash,
                            company_id, knowledge_view_id
  ON brain_jobs
  FOR EACH ROW EXECUTE FUNCTION brain_jobs_pin_snapshot_match();

-- ===========================================================================
-- 2. Subjects (stable identity ≠ fingerprint)
-- ===========================================================================
CREATE TABLE brain_subjects (
  subject_id              TEXT PRIMARY KEY,
  company_id              VARCHAR(64) NOT NULL REFERENCES companies(id),
  knowledge_view_id       TEXT NOT NULL,
  subject_kind            TEXT NOT NULL
    CHECK (subject_kind IN ('problem', 'responsibility')),
  status                  TEXT NOT NULL
    CHECK (status IN ('open', 'resolved', 'merged', 'split', 'suppressed')),
  grounding_status        TEXT NOT NULL
    CHECK (grounding_status IN ('active', 'evidence_withdrawn', 'knowledge_stale')),
  display_summary         TEXT NOT NULL DEFAULT '',
  evidence_refs           JSONB NOT NULL DEFAULT '[]'::jsonb,
  covering_agent_ids      JSONB NOT NULL DEFAULT '[]'::jsonb,
  covering_workflow_ids   JSONB NOT NULL DEFAULT '[]'::jsonb,
  last_proposal_id        TEXT,
  created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_by_job_id       TEXT NOT NULL,
  last_lease_fencing_token BIGINT,

  -- Subject originates from a job in the same company+view
  CONSTRAINT fk_brain_subjects_origin_job
    FOREIGN KEY (created_by_job_id, company_id, knowledge_view_id)
    REFERENCES brain_jobs (job_id, company_id, knowledge_view_id)
    DEFERRABLE INITIALLY DEFERRED
);

-- Supporting unique for composite FKs from children → subjects / jobs
ALTER TABLE brain_jobs
  ADD CONSTRAINT uq_brain_jobs_id_company_view
  UNIQUE (job_id, company_id, knowledge_view_id);

ALTER TABLE brain_subjects
  ADD CONSTRAINT uq_brain_subjects_id_company_view
  UNIQUE (subject_id, company_id, knowledge_view_id);

CREATE INDEX ix_brain_subjects_company_view
  ON brain_subjects (company_id, knowledge_view_id);
CREATE INDEX ix_brain_subjects_grounding
  ON brain_subjects (company_id, knowledge_view_id, grounding_status);

-- ===========================================================================
-- 3. Fingerprints — lookup signals, NOT subject identity
-- ===========================================================================
CREATE TABLE brain_subject_fingerprints (
  fingerprint_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  subject_id              TEXT NOT NULL,
  company_id              VARCHAR(64) NOT NULL REFERENCES companies(id),
  knowledge_view_id       TEXT NOT NULL,
  fingerprint_value       TEXT NOT NULL,  -- e.g. sha256:...
  algorithm               TEXT NOT NULL DEFAULT 'evidence_v1',
  evidence_refs           JSONB NOT NULL DEFAULT '[]'::jsonb,
  computed_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
  job_id                  TEXT REFERENCES brain_jobs(job_id),

  -- Same fingerprint may attach to the same subject only once
  CONSTRAINT uq_brain_fp_subject_assignment
    UNIQUE (company_id, knowledge_view_id, fingerprint_value, subject_id),

  -- Fingerprint row must stay in subject's company+view
  CONSTRAINT fk_brain_fp_subject_scope
    FOREIGN KEY (subject_id, company_id, knowledge_view_id)
    REFERENCES brain_subjects (subject_id, company_id, knowledge_view_id)
    ON DELETE CASCADE
    DEFERRABLE INITIALLY DEFERRED
);

-- NON-UNIQUE lookup across subjects (collision detection / merge)
CREATE INDEX ix_brain_fp_lookup
  ON brain_subject_fingerprints (company_id, knowledge_view_id, fingerprint_value);

-- NOTE: There is intentionally NO unique index on (company, view, fingerprint) alone.
-- Multiple distinct subjects MAY share a fingerprint value; Brain must emit
-- propose_subject_merge rather than silently merging identities.

-- Advisory lock helper for concurrent first-create (application uses
-- pg_advisory_xact_lock(hashtext(company||'|'||view||'|'||fingerprint))).

-- ===========================================================================
-- 4. Proposals (authoritative; body immutable; discovery-only)
-- ===========================================================================
CREATE TABLE brain_proposals (
  proposal_id             TEXT PRIMARY KEY,
  job_id                  TEXT NOT NULL,
  company_id              VARCHAR(64) NOT NULL REFERENCES companies(id),
  knowledge_view_id       TEXT NOT NULL,
  subject_id              TEXT,  -- null only for pure merge/split envelopes if needed; prefer NOT NULL
  decision                TEXT NOT NULL
    CHECK (decision IN (
      'propose_automation',
      'no_automation',
      'propose_subject_merge',
      'propose_subject_split'
    )),
  body_json               JSONB NOT NULL,
  body_hash               TEXT NOT NULL
    CHECK (body_hash ~ '^sha256:[0-9a-f]{64}$'),
  audit_status            TEXT NOT NULL
    CHECK (audit_status IN ('pending', 'accepted', 'rejected')),
  activation_eligible     BOOLEAN NOT NULL DEFAULT FALSE,
  lease_fencing_token     BIGINT NOT NULL,
  created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),

  CONSTRAINT fk_brain_proposals_job_scope
    FOREIGN KEY (job_id, company_id, knowledge_view_id)
    REFERENCES brain_jobs (job_id, company_id, knowledge_view_id)
    DEFERRABLE INITIALLY DEFERRED,

  CONSTRAINT fk_brain_proposals_subject_scope
    FOREIGN KEY (subject_id, company_id, knowledge_view_id)
    REFERENCES brain_subjects (subject_id, company_id, knowledge_view_id)
    DEFERRABLE INITIALLY DEFERRED,

  -- Discovery-only: never store executable definitions in Slice 3A
  CONSTRAINT ck_brain_proposals_no_synthesis CHECK (
    jsonb_typeof(body_json->'agents') = 'array'
    AND jsonb_array_length(body_json->'agents') = 0
    AND jsonb_typeof(body_json->'workflows') = 'array'
    AND jsonb_array_length(body_json->'workflows') = 0
  ),
  CONSTRAINT ck_brain_proposals_activation_off CHECK (
    activation_eligible IS FALSE
  ),
  CONSTRAINT ck_brain_proposals_body_activation_flag CHECK (
    (body_json->>'activation_eligible') = 'false'
  ),
  CONSTRAINT ck_brain_proposals_body_mode CHECK (
    (body_json->>'mode') = 'discovery_only'
  )
);

CREATE INDEX ix_brain_proposals_job ON brain_proposals (job_id);
CREATE INDEX ix_brain_proposals_company_view_created
  ON brain_proposals (company_id, knowledge_view_id, created_at DESC);
CREATE INDEX ix_brain_proposals_subject ON brain_proposals (subject_id);

-- Immutable proposal fields (workers cannot alter accepted/pending bodies)
CREATE OR REPLACE FUNCTION brain_proposals_immutable_fields() RETURNS trigger AS $$
BEGIN
  IF NEW.proposal_id IS DISTINCT FROM OLD.proposal_id
     OR NEW.job_id IS DISTINCT FROM OLD.job_id
     OR NEW.company_id IS DISTINCT FROM OLD.company_id
     OR NEW.knowledge_view_id IS DISTINCT FROM OLD.knowledge_view_id
     OR NEW.subject_id IS DISTINCT FROM OLD.subject_id
     OR NEW.decision IS DISTINCT FROM OLD.decision
     OR NEW.body_json IS DISTINCT FROM OLD.body_json
     OR NEW.body_hash IS DISTINCT FROM OLD.body_hash
     OR NEW.lease_fencing_token IS DISTINCT FROM OLD.lease_fencing_token
     OR NEW.activation_eligible IS DISTINCT FROM OLD.activation_eligible
     OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
    RAISE EXCEPTION 'brain_proposals immutable fields cannot be updated';
  END IF;
  -- audit_status may change only via controlled transition (see below)
  IF NEW.audit_status IS DISTINCT FROM OLD.audit_status THEN
    IF NOT (
      (OLD.audit_status = 'pending' AND NEW.audit_status IN ('accepted', 'rejected'))
    ) THEN
      RAISE EXCEPTION 'illegal audit_status transition % -> %', OLD.audit_status, NEW.audit_status;
    END IF;
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_brain_proposals_immutable
  BEFORE UPDATE ON brain_proposals
  FOR EACH ROW EXECUTE FUNCTION brain_proposals_immutable_fields();

-- body_hash must match canonical hash of body_json at insert (app computes;
-- DB verifies shape + non-empty; optional trigger if hash function available).
CREATE OR REPLACE FUNCTION brain_proposals_require_body_hash_prefix() RETURNS trigger AS $$
BEGIN
  IF NEW.body_hash IS NULL OR NEW.body_hash !~ '^sha256:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'body_hash must be sha256:<64 hex>';
  END IF;
  IF NEW.body_json IS NULL OR jsonb_typeof(NEW.body_json) <> 'object' THEN
    RAISE EXCEPTION 'body_json must be object';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_brain_proposals_body_hash
  BEFORE INSERT ON brain_proposals
  FOR EACH ROW EXECUTE FUNCTION brain_proposals_require_body_hash_prefix();

-- ===========================================================================
-- 5. Append-only audit history
-- ===========================================================================
CREATE TABLE brain_proposal_audit_events (
  event_id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  proposal_id             TEXT NOT NULL REFERENCES brain_proposals(proposal_id),
  from_status             TEXT
    CHECK (from_status IS NULL OR from_status IN ('pending', 'accepted', 'rejected')),
  to_status               TEXT NOT NULL
    CHECK (to_status IN ('pending', 'accepted', 'rejected')),
  reasons_json            JSONB NOT NULL DEFAULT '[]'::jsonb,
  actor                   TEXT NOT NULL DEFAULT 'brain_auditor',
  recorded_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT ck_brain_audit_transition CHECK (
    (from_status IS NULL AND to_status IN ('pending', 'accepted'))
    OR (from_status = 'pending' AND to_status IN ('accepted', 'rejected'))
  )
);

CREATE INDEX ix_brain_proposal_audit_proposal
  ON brain_proposal_audit_events (proposal_id, recorded_at);

-- Append-only: forbid UPDATE/DELETE for ordinary roles via trigger
CREATE OR REPLACE FUNCTION brain_proposal_audit_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'brain_proposal_audit_events is append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_brain_proposal_audit_no_update
  BEFORE UPDATE OR DELETE ON brain_proposal_audit_events
  FOR EACH ROW EXECUTE FUNCTION brain_proposal_audit_append_only();

-- Status change on proposal MUST be accompanied by an audit event in same txn
-- (enforced by application + deferred constraint trigger pattern):
CREATE OR REPLACE FUNCTION brain_proposals_audit_event_required() RETURNS trigger AS $$
DECLARE
  n INT;
BEGIN
  IF TG_OP = 'INSERT' THEN
    SELECT count(*) INTO n FROM brain_proposal_audit_events
     WHERE proposal_id = NEW.proposal_id AND to_status = NEW.audit_status;
    IF n < 1 THEN
      RAISE EXCEPTION 'inserting proposal requires audit event for status %', NEW.audit_status;
    END IF;
  ELSIF TG_OP = 'UPDATE' AND NEW.audit_status IS DISTINCT FROM OLD.audit_status THEN
    SELECT count(*) INTO n FROM brain_proposal_audit_events
     WHERE proposal_id = NEW.proposal_id
       AND from_status IS NOT DISTINCT FROM OLD.audit_status
       AND to_status = NEW.audit_status
       AND recorded_at >= now() - interval '1 second';  -- same-txn companion
    IF n < 1 THEN
      RAISE EXCEPTION 'audit_status change requires companion audit event';
    END IF;
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Use CONSTRAINT TRIGGER DEFERRABLE so insert order can be: proposal then event,
-- or event-first with deferred check — application should insert event then proposal
-- with matching status, or proposal(pending)+event then update.
CREATE CONSTRAINT TRIGGER trg_brain_proposals_audit_required
  AFTER INSERT OR UPDATE OF audit_status ON brain_proposals
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION brain_proposals_audit_event_required();

-- ===========================================================================
-- 6. Leases (fencing) — consistent with Phase 2A knowledge_leases pattern
-- ===========================================================================
CREATE TABLE brain_leases (
  company_id              VARCHAR(64) NOT NULL REFERENCES companies(id),
  knowledge_view_id       TEXT NOT NULL,
  owner_id                TEXT NOT NULL,
  acquired_at             TIMESTAMPTZ NOT NULL,
  expires_at              TIMESTAMPTZ NOT NULL,
  fencing_token           BIGINT NOT NULL DEFAULT 1,
  PRIMARY KEY (company_id, knowledge_view_id),
  CONSTRAINT ck_brain_leases_expiry CHECK (expires_at > acquired_at)
);

-- ===========================================================================
-- 7. Hypothesis attempts (minimized)
-- ===========================================================================
CREATE TABLE brain_hypothesis_attempts (
  attempt_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  job_id                  TEXT NOT NULL,
  company_id              VARCHAR(64) NOT NULL REFERENCES companies(id),
  knowledge_view_id       TEXT NOT NULL,
  hypothesis_id           TEXT NOT NULL,
  claims_summary_json     JSONB NOT NULL DEFAULT '[]'::jsonb,
  supporting_ref_ids      JSONB NOT NULL DEFAULT '[]'::jsonb,
  counterevidence_ref_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
  uncertainty_score       DOUBLE PRECISION,
  citation_validation     TEXT,
  semantic_support        TEXT,
  redacted                BOOLEAN NOT NULL DEFAULT FALSE,
  revoked                 BOOLEAN NOT NULL DEFAULT FALSE,
  retention_expires_at    TIMESTAMPTZ NOT NULL,
  created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),

  CONSTRAINT fk_brain_hyp_job_scope
    FOREIGN KEY (job_id, company_id, knowledge_view_id)
    REFERENCES brain_jobs (job_id, company_id, knowledge_view_id)
    ON DELETE CASCADE
    DEFERRABLE INITIALLY DEFERRED
);

CREATE INDEX ix_brain_hyp_attempts_job ON brain_hypothesis_attempts (job_id);
CREATE INDEX ix_brain_hyp_attempts_retention
  ON brain_hypothesis_attempts (retention_expires_at)
  WHERE revoked = FALSE AND redacted = FALSE;
```

### Supporting Phase 2A additive prerequisite (knowledge plane)

```sql
-- Required before Brain composite FK can be created:
ALTER TABLE knowledge_snapshots
  ADD CONSTRAINT uq_knowledge_snapshots_company_ref
  UNIQUE (company_id, snapshot_ref_id);
```

---

## Authorization fencing (aligned to Phase 2A)

Phase 2A revocation (`PostgresKnowledgeStore.apply_revocation`):

1. `SELECT knowledge_identities … FOR UPDATE` by active tenant.  
2. Replay-safe insert of revocation event.  
3. `knowledge_access_epoch += 1`.  
4. `last_authz_allowed = false`.  
5. `last_authz_observed_at = server now()` (never trust event.occurred_at).  
6. Mark projections revoked.

Brain publication **must** take the same identity row lock before publishing:

```
SELECT * FROM knowledge_identities
 WHERE company_id = :c
 FOR UPDATE;
```

Publication asserts **all** of:

| Gate | Rule |
|------|------|
| Identity present | row exists, `mapping_status = 'active'` |
| Brain read | `brain_read_authorized = true` |
| Authz allowed | `last_authz_allowed = true` |
| Freshness | `now() - last_authz_observed_at <= authz_max_age_seconds` (default **300**) |
| Epoch match | `knowledge_access_epoch = job.pin_epoch` |
| View/pin | pin ref company+domain+snapshot_id+body_hash match (trigger + txn) |
| Grounding | subject `grounding_status = 'active'`; no revoked/withdrawn evidence for cited refs |

Because revoke and publish both `FOR UPDATE` the identity row, they serialize: a concurrent revoke bumps epoch / clears `last_authz_allowed` before publish can commit → publish fails closed (no stale proposal).

---

## Transaction pseudocode — atomic publication

```
BEGIN;
  -- 1. Lease owner + fencing
  SELECT * FROM brain_leases
   WHERE company_id=:c AND knowledge_view_id=:v
   FOR UPDATE;
  ASSERT owner_id=:owner AND fencing_token=:tok AND expires_at > now();

  -- 2. Job gate (idempotent)
  SELECT * FROM brain_jobs WHERE job_id=:jid FOR UPDATE;
  IF status <> 'running' THEN
    -- return existing proposals for job; no new writes
    COMMIT; RETURN cached;
  END IF;
  ASSERT lease_fencing_token IS NULL OR lease_fencing_token = :tok
        OR lease recovered under new tok recorded on job;

  -- 3. Knowledge authorization (same lock order family as revoke)
  SELECT * FROM knowledge_identities WHERE company_id=:c FOR UPDATE;
  ASSERT mapping_status='active'
     AND brain_read_authorized
     AND last_authz_allowed IS TRUE
     AND last_authz_observed_at IS NOT NULL
     AND (now() - last_authz_observed_at) <= authz_max_age_seconds * interval '1 second'
     AND knowledge_access_epoch = job.pin_epoch;

  -- Pin already validated by FK/trigger; re-read snapshot for defense in depth
  SELECT snapshot_id, body_hash, ordering_domain_key, status
    FROM knowledge_snapshots
   WHERE snapshot_ref_id = job.pin_snapshot_ref_id AND company_id=:c;
  ASSERT snapshot_id = job.pin_snapshot_id
     AND body_hash = job.pin_content_hash
     AND ordering_domain_key = job.knowledge_view_id;

  -- 4. Fingerprint resolution (advisory lock prevents duplicate subject create)
  PERFORM pg_advisory_xact_lock(
    hashtextextended(:c || '|' || :v || '|' || :fp, 0)
  );

  SELECT subject_id FROM brain_subject_fingerprints
   WHERE company_id=:c AND knowledge_view_id=:v AND fingerprint_value=:fp
   FOR SHARE;  -- stabilize set for this txn

  IF count_distinct_subjects = 1 THEN
    attach existing subject_id;
    INSERT fingerprint assignment ON CONFLICT DO NOTHING;  -- uq per subject
  ELSIF count_distinct_subjects > 1 THEN
    -- genuine collision across distinct subjects — NO silent merge
    decision := 'propose_subject_merge';
    pick primary subject for package envelope; do not rewrite subject_ids;
  ELSE
    INSERT brain_subjects (... grounding_status='active', created_by_job_id=:jid);
    INSERT brain_subject_fingerprints (...);
  END IF;

  ASSERT subject.grounding_status = 'active';  -- refuse withdrawn/stale publish

  -- 5. Audited proposal insert
  VERIFY body_hash == sha256(canonical_json(body_json));
  ASSERT activation_eligible=false AND agents=[] AND workflows=[] AND mode=discovery_only;

  INSERT brain_proposal_audit_events (proposal_id, from_status=NULL, to_status='accepted', ...);
  INSERT brain_proposals (..., audit_status='accepted', activation_eligible=FALSE, ...);
  -- deferred trigger confirms audit companion exists

  UPDATE brain_subjects SET last_proposal_id=:pid, updated_at=now()
   WHERE subject_id=:sid;

  -- 6. Complete job — exactly one terminalization
  UPDATE brain_jobs
     SET status=:terminal,
         assessment_outcomes=:outcomes,
         metrics_json=:m,
         completed_at=now(),
         updated_at=now()
   WHERE job_id=:jid AND status='running';
  GET DIAGNOSTICS n = ROW_COUNT;
  ASSERT n = 1;  -- else ROLLBACK

COMMIT;
-- Any exception → full rollback; no partial subject/proposal/job terminal state.
```

### Interrupted txn recovery / idempotency

```
Retry same job_id:
  BEGIN;
    SELECT status FROM brain_jobs WHERE job_id=:jid FOR UPDATE;
    IF terminal:
      SELECT * FROM brain_proposals WHERE job_id=:jid;  -- authoritative
      COMMIT; RETURN;
    IF running AND lease expired:
      reclaim lease (fencing_token++); continue publication under new tok;
    IF running AND lease held by other:
      RAISE retryable_lease_conflict;
  COMMIT;
```

Failed / incomplete assessments terminalize the job **without** inserting `no_automation` packages.

---

## Discovery-only activation boundary (forward compatible)

Slice 3A tables **hard-forbid** executable content:

- `activation_eligible = FALSE` CHECK  
- empty `agents` / `workflows` arrays  
- `mode = discovery_only`  

**Do not weaken these CHECKs** for future slices.

### Forward-compatible separation (Slice 3C–3E — design only)

Introduce **separate** tables later, e.g.:

- `brain_executable_artifacts` (AgentRevision / WorkflowRevision bodies)  
- `brain_activation_requests` / grants  

linked by `proposal_id` but **never** stored inside `brain_proposals.body_json` for Slice 3A rows. Downstream activators must require an artifact row + explicit activation eligibility on that separate record—not on discovery proposals.

---

## Concurrency and security test plan

| ID | Scenario | Expected |
|----|----------|----------|
| FP1 | Two concurrent creates, same fingerprint, empty subject set | Exactly one new subject; other attaches or retries; no dual identity |
| FP2 | Same fingerprint already on two distinct subjects | `propose_subject_merge`; subjects unchanged |
| FP3 | Same fingerprint re-assigned to same subject | Idempotent (UNIQUE subject assignment) |
| FP4 | Lookup index non-unique across subjects | Multiple rows allowed for same FP value + different subject_ids |
| AZ1 | Publish while revoke holds identity FOR UPDATE | Publish waits then fails closed on epoch / last_authz_allowed |
| AZ2 | Authz observation age > 300s | Publication blocked |
| AZ3 | `brain_read_authorized=false` | Blocked |
| AZ4 | `pin_epoch != knowledge_access_epoch` | Blocked |
| AZ5 | Pin content_hash ≠ snapshot.body_hash | Trigger/txn reject |
| AZ6 | Pin view ≠ snapshot.ordering_domain_key | Reject |
| AZ7 | Subject `evidence_withdrawn` | No propose_automation publish |
| XF1 | Proposal company/view ≠ job | FK reject |
| XF2 | Fingerprint company/view ≠ subject | FK reject |
| XF3 | Hypothesis attempt job scope mismatch | FK reject |
| IM1 | UPDATE proposal body_json/body_hash/decision | Trigger reject |
| IM2 | DELETE audit event | Trigger reject |
| IM3 | audit_status pending→accepted without audit event | Deferred trigger reject |
| IM4 | Illegal audit_status accepted→pending | Trigger reject |
| AT1 | Mid-txn kill after subject insert before job terminal | Rollback; retry idempotent |
| AT2 | Double complete same job | Second UPDATE rowcount 0 → no duplicate proposals |
| AT3 | Stale fencing_token publish | Reject |
| AC1 | propose_automation with agents non-empty | CHECK reject |
| AC2 | activation_eligible true | CHECK reject |

---

## Access controls (DB roles)

| Role | Capabilities |
|------|----------------|
| `brain_writer` | INSERT jobs/subjects/fingerprints/proposals/hyp attempts; UPDATE running jobs + subject metadata; **no** UPDATE of proposal immutable fields; **no** UPDATE/DELETE audit events |
| `brain_reader` | SELECT jobs/subjects/proposals; hyp attempts denied |
| `brain_auditor` | SELECT proposals + audit events; SELECT minimized hyp attempts if not redacted |
| `brain_admin` | Redaction/revocation/retention DELETE on hyp attempts only |

---

## GO / NO-GO — authoring additive Alembic migration

**CONDITIONAL GO for authoring** an additive Brain migration **after** this contract revision is accepted, provided the migration also includes the prerequisite:

`UNIQUE (company_id, snapshot_ref_id)` on `knowledge_snapshots`.

**Still NO-GO:**

- Applying to production/shared databases  
- Claiming Postgres Brain durability until store code implements these txns  
- Weakening discovery-only CHECKs  
- Starting Slice 3B / synthesis / activation  

**NO-GO for migration authoring from the previous SQL** (global fingerprint unique index) — superseded by this document.

---

## Separate status — live model-backed hypothesis evaluation

Independent of schema:

| Check | Result |
|-------|--------|
| Key present (`OPENROUTER…`) | Yes (prefix `sk-or-v…`, length reported only) |
| Base URL | `https://openrouter.ai/api/v1` |
| Model setting | `openai/gpt-4o-mini` |
| `GET /models` authenticated | **HTTP 200** |
| Chat completion authenticated | **HTTP 401** `User not found.` |
| Agents SDK `force_hypothesis_mode=agents_sdk` silent fallback to deterministic | **No** — mode selects `OpenAIAgentsHypothesisGenerator` only; failures → `failed_assessment` |

**Blocker:** Provider accepts the key for model listing but rejects chat/completions with 401. Do **not** fabricate successful LLM evaluation. Fix credentials/account entitlement (or switch provider/model) before claiming model-backed Slice 3A success.

Eval artifact remains separate: `portable_core/tests/fixtures/brain_slice_3a/metrics_report_model_backed.json`.

---

*End of final database contract corrections. Migration not authored or applied in this change-set.*
