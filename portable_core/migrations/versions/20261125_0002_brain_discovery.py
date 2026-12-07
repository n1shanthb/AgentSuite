"""Discovery-only Brain durability, exact audit transitions and scoped pins.

Canonical proposal hash: sha256 of UTF-8 PostgreSQL JSONB text (server verified).
Only apply to explicitly selected disposable development databases during this gate.
"""

from alembic import op

revision = "20261125_0002"
down_revision = "20261117_0001"
branch_labels = None
depends_on = None

SQL = r"""
DO $$ BEGIN
IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='knowledge_snapshots'::regclass
 AND contype IN ('p','u') AND cardinality(conkey)=2 AND conkey @> ARRAY[
 (SELECT attnum FROM pg_attribute WHERE attrelid='knowledge_snapshots'::regclass AND attname='company_id'),
 (SELECT attnum FROM pg_attribute WHERE attrelid='knowledge_snapshots'::regclass AND attname='snapshot_ref_id')]::smallint[])
THEN ALTER TABLE knowledge_snapshots ADD CONSTRAINT uq_knowledge_snapshots_company_ref UNIQUE(company_id,snapshot_ref_id);
END IF; END $$;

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
  created_at              TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  updated_at              TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  completed_at            TIMESTAMPTZ,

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


CREATE INDEX ix_brain_jobs_company_view_created
  ON brain_jobs (company_id, knowledge_view_id, created_at DESC);
CREATE INDEX ix_brain_jobs_status_running
  ON brain_jobs (status) WHERE status = 'running';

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

ALTER TABLE brain_jobs
  ADD CONSTRAINT uq_brain_jobs_id_company_view
  UNIQUE (job_id, company_id, knowledge_view_id);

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
  created_at              TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  updated_at              TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  created_by_job_id       TEXT NOT NULL,
  last_lease_fencing_token BIGINT,

  CONSTRAINT fk_brain_subjects_origin_job
    FOREIGN KEY (created_by_job_id, company_id, knowledge_view_id)
    REFERENCES brain_jobs (job_id, company_id, knowledge_view_id)
    DEFERRABLE INITIALLY DEFERRED
);



ALTER TABLE brain_subjects
  ADD CONSTRAINT uq_brain_subjects_id_company_view
  UNIQUE (subject_id, company_id, knowledge_view_id);

CREATE INDEX ix_brain_subjects_company_view
  ON brain_subjects (company_id, knowledge_view_id);
CREATE INDEX ix_brain_subjects_grounding
  ON brain_subjects (company_id, knowledge_view_id, grounding_status);

CREATE TABLE brain_subject_fingerprints (
  fingerprint_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  subject_id              TEXT NOT NULL,
  company_id              VARCHAR(64) NOT NULL REFERENCES companies(id),
  knowledge_view_id       TEXT NOT NULL,
  fingerprint_value       TEXT NOT NULL,  -- e.g. sha256:...
  algorithm               TEXT NOT NULL DEFAULT 'evidence_v1',
  evidence_refs           JSONB NOT NULL DEFAULT '[]'::jsonb,
  computed_at             TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  job_id                  TEXT REFERENCES brain_jobs(job_id),

  CONSTRAINT uq_brain_fp_subject_assignment
    UNIQUE (company_id, knowledge_view_id, fingerprint_value, subject_id),

  CONSTRAINT fk_brain_fp_subject_scope
    FOREIGN KEY (subject_id, company_id, knowledge_view_id)
    REFERENCES brain_subjects (subject_id, company_id, knowledge_view_id)
    ON DELETE CASCADE
    DEFERRABLE INITIALLY DEFERRED
);

CREATE INDEX ix_brain_fp_lookup
  ON brain_subject_fingerprints (company_id, knowledge_view_id, fingerprint_value);



CREATE TABLE brain_proposals (
  proposal_id             TEXT PRIMARY KEY,
  job_id                  TEXT NOT NULL,
  company_id              VARCHAR(64) NOT NULL REFERENCES companies(id),
  knowledge_view_id       TEXT NOT NULL,
  subject_id              TEXT NOT NULL,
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
  audit_version BIGINT NOT NULL DEFAULT 0,
  audit_status            TEXT NOT NULL
    CHECK (audit_status IN ('pending', 'accepted', 'rejected')),
  activation_eligible     BOOLEAN NOT NULL DEFAULT FALSE,
  lease_fencing_token     BIGINT NOT NULL,
  created_at              TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

  CONSTRAINT fk_brain_proposals_job_scope
    FOREIGN KEY (job_id, company_id, knowledge_view_id)
    REFERENCES brain_jobs (job_id, company_id, knowledge_view_id)
    DEFERRABLE INITIALLY DEFERRED,

  CONSTRAINT fk_brain_proposals_subject_scope
    FOREIGN KEY (subject_id, company_id, knowledge_view_id)
    REFERENCES brain_subjects (subject_id, company_id, knowledge_view_id)
    DEFERRABLE INITIALLY DEFERRED,

  CONSTRAINT ck_brain_proposals_no_synthesis CHECK (
    (body_json->'agents' = '[]'::jsonb AND body_json->'workflows' = '[]'::jsonb) IS TRUE
  ),
  CONSTRAINT ck_brain_proposals_activation_off CHECK (
    activation_eligible IS FALSE
  ),
  CONSTRAINT ck_brain_proposals_body_activation_flag CHECK (
    (body_json->'activation_eligible' = 'false'::jsonb) IS TRUE
  ),
  CONSTRAINT ck_brain_proposals_body_mode CHECK (
    (body_json->>'mode' = 'discovery_only') IS TRUE
  )
);

CREATE INDEX ix_brain_proposals_job ON brain_proposals (job_id);
CREATE INDEX ix_brain_proposals_company_view_created
  ON brain_proposals (company_id, knowledge_view_id, created_at DESC);
CREATE INDEX ix_brain_proposals_subject ON brain_proposals (subject_id);

CREATE TABLE brain_proposal_audit_events (
  event_id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  audit_version BIGINT NOT NULL,
  event_txid xid8 NOT NULL,
  UNIQUE(proposal_id, audit_version),
  proposal_id             TEXT NOT NULL REFERENCES brain_proposals(proposal_id),
  from_status             TEXT
    CHECK (from_status IS NULL OR from_status IN ('pending', 'accepted', 'rejected')),
  to_status               TEXT NOT NULL
    CHECK (to_status IN ('pending', 'accepted', 'rejected')),
  reasons_json            JSONB NOT NULL DEFAULT '[]'::jsonb,
  actor                   TEXT NOT NULL DEFAULT 'brain_auditor',
  recorded_at             TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  CONSTRAINT ck_brain_audit_transition CHECK (
    (from_status IS NULL AND to_status IN ('pending', 'accepted'))
    OR (from_status = 'pending' AND to_status IN ('accepted', 'rejected'))
  )
);

CREATE INDEX ix_brain_proposal_audit_proposal
  ON brain_proposal_audit_events (proposal_id, recorded_at);

CREATE FUNCTION brain_proposals_immutable_fields() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP = 'INSERT' THEN
 IF NEW.audit_status NOT IN ('pending','accepted') THEN RAISE EXCEPTION 'illegal initial audit status'; END IF;
 NEW.audit_version := 0; RETURN NEW; END IF;
 IF (to_jsonb(NEW) - ARRAY['audit_status','audit_version']) IS DISTINCT FROM
    (to_jsonb(OLD) - ARRAY['audit_status','audit_version']) THEN
   RAISE EXCEPTION 'brain_proposals immutable fields cannot be updated';
 END IF;
 NEW.audit_version := OLD.audit_version;
 IF NEW.audit_status IS DISTINCT FROM OLD.audit_status THEN
  IF OLD.audit_status <> 'pending' OR NEW.audit_status NOT IN ('accepted','rejected') THEN
   RAISE EXCEPTION 'illegal audit_status transition';
  END IF;
  NEW.audit_version := OLD.audit_version + 1;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER trg_brain_proposals_immutable BEFORE INSERT OR UPDATE ON brain_proposals
 FOR EACH ROW EXECUTE FUNCTION brain_proposals_immutable_fields();

CREATE FUNCTION brain_proposals_verify_hash() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF jsonb_typeof(NEW.body_json) IS DISTINCT FROM 'object' OR
 NEW.body_hash IS DISTINCT FROM ('sha256:' || encode(sha256(convert_to(NEW.body_json::text,'UTF8')),'hex')) THEN
 RAISE EXCEPTION 'body_hash must match canonical PostgreSQL JSONB text'; END IF;
 IF (NEW.body_json->>'proposal_id') IS DISTINCT FROM NEW.proposal_id OR
 (NEW.body_json->>'company_id') IS DISTINCT FROM NEW.company_id OR
 (NEW.body_json->>'knowledge_view_id') IS DISTINCT FROM NEW.knowledge_view_id OR
 (NEW.body_json->>'decision') IS DISTINCT FROM NEW.decision THEN
 RAISE EXCEPTION 'proposal envelope mismatch'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER trg_brain_proposals_body_hash BEFORE INSERT ON brain_proposals
 FOR EACH ROW EXECUTE FUNCTION brain_proposals_verify_hash();

CREATE FUNCTION brain_proposal_audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'proposal and audit history are append-only'; END $$;
CREATE TRIGGER trg_brain_proposal_audit_no_update BEFORE UPDATE OR DELETE ON brain_proposal_audit_events
 FOR EACH ROW EXECUTE FUNCTION brain_proposal_audit_append_only();
CREATE TRIGGER trg_brain_proposals_no_delete BEFORE DELETE ON brain_proposals
 FOR EACH ROW EXECUTE FUNCTION brain_proposal_audit_append_only();

CREATE FUNCTION brain_audit_bind_transition() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p brain_proposals;
BEGIN
 SELECT * INTO STRICT p FROM brain_proposals WHERE proposal_id=NEW.proposal_id FOR UPDATE;
 IF NEW.to_status IS DISTINCT FROM p.audit_status OR
 NEW.from_status IS DISTINCT FROM (CASE WHEN p.audit_version=0 THEN NULL ELSE 'pending' END) THEN
 RAISE EXCEPTION 'audit event does not describe current transition'; END IF;
 NEW.audit_version := p.audit_version;
 NEW.event_txid := pg_current_xact_id();
 NEW.recorded_at := clock_timestamp();
 RETURN NEW;
END $$;
CREATE TRIGGER trg_brain_audit_bind BEFORE INSERT ON brain_proposal_audit_events
 FOR EACH ROW EXECUTE FUNCTION brain_audit_bind_transition();

CREATE FUNCTION brain_proposals_audit_event_required() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='UPDATE' AND NEW.audit_status IS NOT DISTINCT FROM OLD.audit_status THEN RETURN NEW; END IF;
 IF NOT EXISTS (SELECT 1 FROM brain_proposal_audit_events WHERE proposal_id=NEW.proposal_id
  AND audit_version=NEW.audit_version AND event_txid=pg_current_xact_id()
  AND to_status=NEW.audit_status
  AND from_status IS NOT DISTINCT FROM (CASE WHEN TG_OP='INSERT' THEN NULL ELSE OLD.audit_status END)) THEN
 RAISE EXCEPTION 'proposal transition requires exact same-transaction audit event'; END IF;
 RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER trg_brain_proposals_audit_required AFTER INSERT OR UPDATE ON brain_proposals
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION brain_proposals_audit_event_required();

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
  created_at              TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),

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
ALTER TABLE brain_proposals ADD CONSTRAINT uq_brain_proposal_subject_scope UNIQUE(proposal_id,subject_id,company_id,knowledge_view_id);
ALTER TABLE brain_subjects ADD CONSTRAINT fk_brain_subject_latest FOREIGN KEY(last_proposal_id,subject_id,company_id,knowledge_view_id)
 REFERENCES brain_proposals(proposal_id,subject_id,company_id,knowledge_view_id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE brain_subject_fingerprints ADD CONSTRAINT fk_brain_fp_job_scope FOREIGN KEY(job_id,company_id,knowledge_view_id)
 REFERENCES brain_jobs(job_id,company_id,knowledge_view_id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE brain_leases ADD CONSTRAINT ck_brain_lease_token CHECK(fencing_token>0);
ALTER TABLE brain_jobs ADD COLUMN request_json JSONB NOT NULL DEFAULT '{}'::jsonb;
"""


def upgrade():
    op.execute(SQL)


def downgrade():
    op.execute("ALTER TABLE brain_subjects DROP CONSTRAINT fk_brain_subject_latest")
    for table in (
        "brain_hypothesis_attempts",
        "brain_proposal_audit_events",
        "brain_subject_fingerprints",
        "brain_proposals",
        "brain_subjects",
        "brain_leases",
        "brain_jobs",
    ):
        op.execute(f"DROP TABLE {table}")
    for fn in (
        "brain_jobs_pin_snapshot_match",
        "brain_proposals_immutable_fields",
        "brain_proposals_verify_hash",
        "brain_proposal_audit_append_only",
        "brain_audit_bind_transition",
        "brain_proposals_audit_event_required",
    ):
        op.execute(f"DROP FUNCTION {fn}()")
    # Keep the additive company/ref UNIQUE: it may predate this revision and is harmless.
