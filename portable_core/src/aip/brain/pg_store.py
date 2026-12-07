"""Transactional discovery store. PostgreSQL is authoritative; no process-local results.

Lock order: Brain lease, Brain job, knowledge identity, fingerprint, subject.
Phase 2A revoke takes only the identity and projections, never Brain locks.
The identity lock deliberately spans assessment in this initial development slice.
"""

from __future__ import annotations

import json
from contextvars import ContextVar
from dataclasses import asdict
from uuid import uuid4

from sqlalchemy import text

from aip.brain.store import BrainLease
from aip.brain.types import (
    AssessmentOutcome,
    BrainJobResult,
    BrainJobStatus,
    BrainSubject,
    GroundingStatus,
    PinMeta,
    SubjectKind,
)
from aip.knowledge.types import KnowledgeAccessError


class BrainLeaseConflict(RuntimeError):
    """Retry through Temporal; a live or superseding worker owns this view."""


def _json(value):
    return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False)


def _result(row, proposals):
    pin = (
        None
        if row["pin_snapshot_ref_id"] is None
        else PinMeta(
            row["pin_snapshot_id"],
            str(row["pin_snapshot_ref_id"]),
            row["pin_content_hash"],
            row["pin_epoch"],
            row["knowledge_view_id"],
        )
    )
    return BrainJobResult(
        row["job_id"],
        BrainJobStatus(row["status"]),
        [AssessmentOutcome(v) for v in row["assessment_outcomes"]],
        pin,
        [p["proposal_id"] for p in proposals],
        proposals,
        row["error_json"],
        row["metrics_json"],
    )


class _Attempts:
    def __init__(self, store):
        self.store = store

    def append(self, attempt):
        state = self.store._require_state()
        # Persist only validation labels and opaque identifier; never prompts or claims.
        state["session"].execute(
            text("""INSERT INTO brain_hypothesis_attempts
          (job_id,company_id,knowledge_view_id,hypothesis_id,citation_validation,semantic_support,retention_expires_at)
          VALUES (:job,:company,:view,:hyp,:citation,:semantic,clock_timestamp()+interval '7 days')"""),
            dict(
                job=state["job"],
                company=state["company"],
                view=state["view"],
                hyp=str(attempt["hypothesis_id"])[:128],
                citation=attempt["citation"],
                semantic=attempt["semantic"],
            ),
        )


class PostgresBrainStore:
    def __init__(self, session_factory, *, lease_ttl_seconds=120):
        self.session_factory = session_factory
        if lease_ttl_seconds <= 0:
            raise ValueError("lease TTL must be positive")
        self.lease_ttl_seconds = lease_ttl_seconds
        self._state: ContextVar = ContextVar(f"brain_tx_{id(self)}", default=None)
        self.hypothesis_attempts = _Attempts(self)

    def _require_state(self):
        state = self._state.get()
        if state is None:
            raise RuntimeError("Brain writes require execute_job transaction")
        return state

    def get_job(self, job_id):
        state = self._state.get()
        if state:
            return self._get_job(state["session"], job_id)
        with self.session_factory() as session:
            return self._get_job(session, job_id)

    @staticmethod
    def _get_job(session, job_id):
        row = (
            session.execute(
                text("SELECT * FROM brain_jobs WHERE job_id=:id"), {"id": job_id}
            )
            .mappings()
            .first()
        )
        if row is None or row["status"] == "running":
            return None
        proposals = list(
            session.execute(
                text(
                    "SELECT body_json FROM brain_proposals WHERE job_id=:id ORDER BY created_at,proposal_id"
                ),
                {"id": job_id},
            ).scalars()
        )
        return _result(row, proposals)

    def acquire_lease(self, company_id, knowledge_view_id, owner_id, ttl_seconds=120):
        state = self._state.get()
        if state:
            return state["lease"]
        if ttl_seconds <= 0:
            raise ValueError("lease TTL must be positive")
        with self.session_factory.begin() as session:
            row = (
                session.execute(
                    text("""INSERT INTO brain_leases
             (company_id,knowledge_view_id,owner_id,acquired_at,expires_at,fencing_token)
             VALUES (:c,:v,:o,clock_timestamp(),clock_timestamp()+:ttl * interval '1 second',1)
             ON CONFLICT(company_id,knowledge_view_id) DO UPDATE SET
             owner_id=EXCLUDED.owner_id, acquired_at=clock_timestamp(),
             expires_at=clock_timestamp()+:ttl * interval '1 second',
             fencing_token=brain_leases.fencing_token+1
             WHERE brain_leases.expires_at <= clock_timestamp()
             RETURNING *"""),
                    dict(
                        c=company_id, v=knowledge_view_id, o=owner_id, ttl=ttl_seconds
                    ),
                )
                .mappings()
                .first()
            )
            if row is None:
                raise BrainLeaseConflict("brain lease held by another execution")
            return BrainLease(
                company_id,
                knowledge_view_id,
                owner_id,
                row["expires_at"],
                row["fencing_token"],
            )

    def renew_lease(self, lease, ttl_seconds=120):
        if ttl_seconds <= 0:
            raise ValueError("lease TTL must be positive")
        with self.session_factory.begin() as session:
            session.execute(
                text("""SELECT 1 FROM brain_leases WHERE company_id=:c AND knowledge_view_id=:v
             FOR UPDATE"""),
                dict(c=lease.company_id, v=lease.knowledge_view_id),
            ).first()
            expiry = session.execute(
                text("""UPDATE brain_leases SET expires_at=clock_timestamp()+:ttl * interval '1 second'
             WHERE company_id=:c AND knowledge_view_id=:v AND owner_id=:o AND fencing_token=:t
             AND expires_at>clock_timestamp() RETURNING expires_at"""),
                dict(
                    c=lease.company_id,
                    v=lease.knowledge_view_id,
                    o=lease.owner_id,
                    t=lease.fencing_token,
                    ttl=ttl_seconds,
                ),
            ).scalar_one_or_none()
            if expiry is None:
                raise BrainLeaseConflict("expired or superseded lease")
            lease.expires_at = expiry
            return lease

    def release_lease(
        self, company_id, knowledge_view_id, owner_id, fencing_token=None
    ):
        if self._state.get():
            return  # Release only after the publication transaction commits or rolls back.
        if fencing_token is None:
            raise ValueError("release requires fencing token")
        with self.session_factory.begin() as session:
            session.execute(
                text("""UPDATE brain_leases SET expires_at=greatest(acquired_at+interval '1 microsecond',clock_timestamp())
             WHERE company_id=:c AND knowledge_view_id=:v AND owner_id=:o AND fencing_token=:t"""),
                dict(c=company_id, v=knowledge_view_id, o=owner_id, t=fencing_token),
            )

    def _fence(self, state):
        session = state["session"]
        valid = session.execute(
            text("""SELECT 1 FROM brain_leases WHERE company_id=:c AND knowledge_view_id=:v
         AND owner_id=:o AND fencing_token=:t AND expires_at>clock_timestamp()"""),
            dict(
                c=state["company"],
                v=state["view"],
                o=state["lease"].owner_id,
                t=state["lease"].fencing_token,
            ),
        ).scalar()
        if valid != 1:
            raise BrainLeaseConflict("lease expired or superseded before publication")
        valid = session.execute(
            text("""SELECT 1 FROM knowledge_identities WHERE company_id=:c
         AND mapping_status='active' AND brain_read_authorized IS TRUE AND last_authz_allowed IS TRUE
         AND knowledge_access_epoch=:epoch AND last_authz_observed_at <= clock_timestamp()
         AND last_authz_observed_at >= clock_timestamp()-least(300,authz_max_age_seconds)*interval '1 second' """),
            dict(c=state["company"], epoch=state["epoch"]),
        ).scalar()
        if valid != 1:
            raise KnowledgeAccessError(
                "auth_revoked",
                "publication authorization absent, stale or epoch changed",
                retryable=True,
            )

    def execute_job(self, request, knowledge, assess):
        from aip.brain.hypothesis import (
            HypothesisStructuredOutputError,
            HypothesisTimeoutError,
        )

        try:
            return self._execute_job(request, knowledge, assess)
        except (HypothesisStructuredOutputError, HypothesisTimeoutError) as exc:
            # Roll back the complete discovery transaction first. A separate fenced
            # transaction records the failed assessment without any proposal.
            return self._record_failed_assessment(request, exc)

    def _record_failed_assessment(self, request, exc):
        with self.session_factory() as session:
            view = session.execute(
                text("SELECT knowledge_view_id FROM brain_jobs WHERE job_id=:j"),
                dict(j=request.job_id),
            ).scalar_one()
        lease = self.acquire_lease(
            request.company_id, view, f"brain-failure:{uuid4().hex}", 30
        )
        try:
            with self.session_factory.begin() as session:
                session.execute(
                    text(
                        "SELECT 1 FROM brain_leases WHERE company_id=:c AND knowledge_view_id=:v FOR UPDATE"
                    ),
                    dict(c=request.company_id, v=view),
                ).one()
                row = (
                    session.execute(
                        text("SELECT * FROM brain_jobs WHERE job_id=:j FOR UPDATE"),
                        dict(j=request.job_id),
                    )
                    .mappings()
                    .one()
                )
                if row["status"] != "running":
                    return self._get_job(session, request.job_id)
                from aip.brain.hypothesis import HypothesisTimeoutError

                code = (
                    "hypothesis_timeout"
                    if isinstance(exc, HypothesisTimeoutError)
                    else "hypothesis_structured_output"
                )
                result = BrainJobResult(
                    request.job_id,
                    BrainJobStatus.FAILED_ASSESSMENT,
                    [AssessmentOutcome.FAILED_ASSESSMENT],
                    error=dict(code=code, message=str(exc), retryable=True),
                )
                changed = session.execute(
                    text("""UPDATE brain_jobs SET status='failed_assessment',
                 assessment_outcomes='["failed_assessment"]',error_json=CAST(:error AS jsonb),
                 lease_owner_id=:owner,lease_fencing_token=:token,completed_at=clock_timestamp(),updated_at=clock_timestamp()
                 WHERE job_id=:j AND status='running' AND EXISTS(SELECT 1 FROM brain_leases
                 WHERE company_id=:c AND knowledge_view_id=:v AND owner_id=:owner AND fencing_token=:token
                 AND expires_at>clock_timestamp())"""),
                    dict(
                        error=_json(result.error),
                        owner=lease.owner_id,
                        token=lease.fencing_token,
                        j=request.job_id,
                        c=request.company_id,
                        v=view,
                    ),
                ).rowcount
                if changed != 1:
                    raise BrainLeaseConflict("failed assessment lost its lease")
                return result
        finally:
            self.release_lease(
                request.company_id, view, lease.owner_id, lease.fencing_token
            )

    def _execute_job(self, request, knowledge, assess):
        if request.mode != "discovery_only":
            raise ValueError("Slice 3A only accepts discovery_only")
        existing = self.get_job(request.job_id)
        if existing:
            self._check_request(request)
            return existing
        # The pin is selected via KnowledgeAccess, then checked under the identity lock.
        snapshot_id = request.snapshot_id
        if snapshot_id is None:
            projections = knowledge.store.list_projections(request.company_id)
            snapshot_id = projections[-1].snapshot_id if projections else None
        meta, _ = knowledge.get_snapshot_for_reasoning(request.company_id, snapshot_id)
        from aip.knowledge.ordering import ordering_domain_from_meta

        view = ordering_domain_from_meta(meta).serialize()
        if request.knowledge_view_id is not None and request.knowledge_view_id != view:
            raise ValueError("requested knowledge view differs from pin")
        ref = knowledge.store.get_ref(request.company_id, snapshot_id)
        lease = self.acquire_lease(
            request.company_id,
            view,
            f"brain:{uuid4().hex}",
            ttl_seconds=self.lease_ttl_seconds,
        )
        try:
            # Durable running record allows interrupted work to be located and retried.
            with self.session_factory.begin() as session:
                session.execute(
                    text("""INSERT INTO brain_jobs(job_id,company_id,knowledge_view_id,trigger,status,request_json,hypothesis_mode)
                 VALUES (:j,:c,:v,:trigger,'running',CAST(:request AS jsonb),:mode) ON CONFLICT(job_id) DO NOTHING"""),
                    dict(
                        j=request.job_id,
                        c=request.company_id,
                        v=view,
                        trigger=request.trigger,
                        request=_json(asdict(request)),
                        mode=request.force_hypothesis_mode or "configured",
                    ),
                )
            with self.session_factory.begin() as session:
                session.execute(
                    text(
                        "SELECT 1 FROM brain_leases WHERE company_id=:c AND knowledge_view_id=:v FOR UPDATE"
                    ),
                    dict(c=request.company_id, v=view),
                ).one()
                job = (
                    session.execute(
                        text("SELECT * FROM brain_jobs WHERE job_id=:j FOR UPDATE"),
                        dict(j=request.job_id),
                    )
                    .mappings()
                    .one()
                )
                self._validate_request(job, request)
                if job["status"] != "running":
                    return self._get_job(session, request.job_id)
                identity = (
                    session.execute(
                        text(
                            "SELECT * FROM knowledge_identities WHERE company_id=:c FOR UPDATE"
                        ),
                        dict(c=request.company_id),
                    )
                    .mappings()
                    .one()
                )
                state = dict(
                    session=session,
                    company=request.company_id,
                    view=view,
                    job=request.job_id,
                    lease=lease,
                    epoch=identity["knowledge_access_epoch"],
                    pin=PinMeta(
                        snapshot_id,
                        str(ref.snapshot_ref_id),
                        ref.content_hash,
                        identity["knowledge_access_epoch"],
                        view,
                    ),
                )
                token = self._state.set(state)
                try:
                    self._fence(state)
                    session.execute(
                        text("""UPDATE brain_jobs SET pin_snapshot_id=:snap,pin_snapshot_ref_id=:ref,
                     pin_content_hash=:hash,pin_epoch=:epoch,lease_owner_id=:o,lease_fencing_token=:t,
                     updated_at=clock_timestamp() WHERE job_id=:j"""),
                        dict(
                            snap=snapshot_id,
                            ref=ref.snapshot_ref_id,
                            hash=ref.content_hash,
                            epoch=state["epoch"],
                            o=lease.owner_id,
                            t=lease.fencing_token,
                            j=request.job_id,
                        ),
                    )
                    # Lock the snapshot after identity; revoke never acquires Brain locks.
                    snapshot = session.execute(
                        text(
                            "SELECT status FROM knowledge_snapshots WHERE snapshot_ref_id=:r FOR SHARE"
                        ),
                        dict(r=ref.snapshot_ref_id),
                    ).scalar_one()
                    if snapshot != "applied":
                        raise KnowledgeAccessError(
                            "auth_revoked",
                            "grounding snapshot is not applied",
                            retryable=False,
                        )
                    result = assess()
                    self.save_job(result)
                    return result
                finally:
                    self._state.reset(token)
        finally:
            self.release_lease(
                request.company_id, view, lease.owner_id, lease.fencing_token
            )

    @staticmethod
    def _validate_request(row, request):
        old = row["request_json"]
        # A job ID names one assessment, including its selected reasoning path.
        for key in (
            "company_id",
            "snapshot_id",
            "knowledge_view_id",
            "mode",
            "trigger",
            "subject_focus",
            "pin_policy",
            "force_hypothesis_mode",
            "force_timeout",
            "token_budget",
        ):
            if old.get(key) != getattr(request, key):
                raise ValueError(f"job_id reused with different {key}")

    def _check_request(self, request):
        with self.session_factory() as session:
            row = (
                session.execute(
                    text("SELECT request_json FROM brain_jobs WHERE job_id=:j"),
                    dict(j=request.job_id),
                )
                .mappings()
                .one()
            )
            self._validate_request(row, request)

    def save_job(self, result):
        state = self._require_state()
        self._fence(
            state
        )  # server time after reasoning and every intervening lock wait
        if result.pin is not None and result.pin != state["pin"]:
            raise KnowledgeAccessError(
                "auth_revoked", "assessment pin changed", retryable=True
            )
        changed = (
            state["session"]
            .execute(
                text("""UPDATE brain_jobs SET status=:status,assessment_outcomes=CAST(:outcomes AS jsonb),
         error_json=CAST(:error AS jsonb),metrics_json=CAST(:metrics AS jsonb),updated_at=clock_timestamp(),completed_at=clock_timestamp()
         WHERE job_id=:j AND status='running' AND lease_owner_id=:owner AND lease_fencing_token=:token"""),
                dict(
                    status=result.status.value,
                    outcomes=_json([v.value for v in result.assessment_outcomes]),
                    error=_json(result.error),
                    metrics=_json(result.metrics),
                    j=result.job_id,
                    owner=state["lease"].owner_id,
                    token=state["lease"].fencing_token,
                ),
            )
            .rowcount
        )
        if changed != 1:
            raise BrainLeaseConflict(
                "job terminalization must affect exactly one running row"
            )

    def list_subjects(self, *, company_id, knowledge_view_id=None):
        state = self._state.get()
        if state:
            return self._subjects(state["session"], company_id, knowledge_view_id)
        with self.session_factory() as session:
            return self._subjects(session, company_id, knowledge_view_id)

    @staticmethod
    def _subjects(session, company, view):
        rows = session.execute(
            text("""SELECT * FROM brain_subjects WHERE company_id=:c
         AND (CAST(:v AS text) IS NULL OR knowledge_view_id=CAST(:v AS text)) ORDER BY created_at,subject_id"""),
            dict(c=company, v=view),
        ).mappings()
        out = []
        for r in rows:
            fps = list(
                session.execute(
                    text("""SELECT fingerprint_value AS value,algorithm,evidence_refs,computed_at FROM brain_subject_fingerprints
             WHERE subject_id=:s ORDER BY computed_at,fingerprint_id"""),
                    dict(s=r["subject_id"]),
                ).mappings()
            )
            fingerprints = []
            for fp in fps:
                value = dict(fp)
                value["computed_at"] = (
                    fp["computed_at"].isoformat().replace("+00:00", "Z")
                )
                fingerprints.append(value)
            out.append(
                BrainSubject(
                    r["subject_id"],
                    r["company_id"],
                    r["knowledge_view_id"],
                    SubjectKind(r["subject_kind"]),
                    r["status"],
                    GroundingStatus(r["grounding_status"]),
                    fingerprints,
                    r["display_summary"],
                    r["last_proposal_id"],
                    r["covering_agent_ids"],
                    r["covering_workflow_ids"],
                    r["evidence_refs"],
                    r["created_at"],
                    r["updated_at"],
                )
            )
        return out

    def reconcile_subject(self, *, company_id, knowledge_view_id, hypothesis):
        from aip.brain.subjects import (
            fingerprint_for_hypothesis,
            reconcile_subject,
            subject_kind_from_hypothesis,
        )

        state = self._require_state()
        if (company_id, knowledge_view_id) != (state["company"], state["view"]):
            raise ValueError("subject reconciliation scope mismatch")
        fingerprint = fingerprint_for_hypothesis(
            company_id=company_id,
            subject_kind=subject_kind_from_hypothesis(hypothesis),
            hypothesis=hypothesis,
        )
        # Acquire before reading candidates, not only before writing the assignment.
        state["session"].execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            dict(key=_json([company_id, knowledge_view_id, fingerprint])),
        )
        return reconcile_subject(
            self.list_subjects(
                company_id=company_id, knowledge_view_id=knowledge_view_id
            ),
            company_id=company_id,
            knowledge_view_id=knowledge_view_id,
            hypothesis=hypothesis,
        )

    def upsert_subject(self, subject):
        state = self._require_state()
        if (subject.company_id, subject.knowledge_view_id) != (
            state["company"],
            state["view"],
        ):
            raise ValueError("subject scope mismatch")
        session = state["session"]
        # Deterministic lock ordering; non-unique fingerprints remain lookup signals.
        for value in sorted({f["value"] for f in subject.fingerprints}):
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                dict(key=_json([subject.company_id, subject.knowledge_view_id, value])),
            )
        session.execute(
            text("""INSERT INTO brain_subjects(subject_id,company_id,knowledge_view_id,subject_kind,status,grounding_status,
         display_summary,evidence_refs,covering_agent_ids,covering_workflow_ids,last_proposal_id,created_by_job_id,last_lease_fencing_token)
         VALUES (:s,:c,:v,:kind,:status,:ground,:summary,CAST(:refs AS jsonb),CAST(:agents AS jsonb),CAST(:workflows AS jsonb),:last,:job,:token)
         ON CONFLICT(subject_id) DO UPDATE SET status=EXCLUDED.status,grounding_status=EXCLUDED.grounding_status,
         display_summary=EXCLUDED.display_summary,evidence_refs=EXCLUDED.evidence_refs,last_proposal_id=EXCLUDED.last_proposal_id,
         covering_agent_ids=EXCLUDED.covering_agent_ids,covering_workflow_ids=EXCLUDED.covering_workflow_ids,
         updated_at=clock_timestamp(),last_lease_fencing_token=EXCLUDED.last_lease_fencing_token
         WHERE brain_subjects.company_id=EXCLUDED.company_id AND brain_subjects.knowledge_view_id=EXCLUDED.knowledge_view_id"""),
            dict(
                s=subject.subject_id,
                c=subject.company_id,
                v=subject.knowledge_view_id,
                kind=subject.subject_kind.value,
                status=subject.status,
                ground=subject.grounding_status.value,
                summary=subject.display_summary,
                refs=_json(subject.evidence_refs),
                agents=_json(subject.covering_agent_ids),
                workflows=_json(subject.covering_workflow_ids),
                last=subject.last_proposal_id,
                job=state["job"],
                token=state["lease"].fencing_token,
            ),
        )
        for fp in subject.fingerprints:
            session.execute(
                text("""INSERT INTO brain_subject_fingerprints(subject_id,company_id,knowledge_view_id,fingerprint_value,algorithm,evidence_refs,job_id)
             VALUES (:s,:c,:v,:fp,:alg,CAST(:refs AS jsonb),:job) ON CONFLICT(company_id,knowledge_view_id,fingerprint_value,subject_id) DO NOTHING"""),
                dict(
                    s=subject.subject_id,
                    c=subject.company_id,
                    v=subject.knowledge_view_id,
                    fp=fp["value"],
                    alg=fp.get("algorithm", "evidence_v1"),
                    refs=_json(fp.get("evidence_refs", [])),
                    job=state["job"],
                ),
            )

    def save_proposal(self, proposal_id, body):
        state = self._require_state()
        self._fence(state)
        session = state["session"]
        subject = body["subjects"][0]
        ground = session.execute(
            text(
                "SELECT grounding_status FROM brain_subjects WHERE subject_id=:s FOR UPDATE"
            ),
            dict(s=subject["subject_id"]),
        ).scalar_one()
        if ground != "active":
            raise KnowledgeAccessError(
                "auth_revoked", "withdrawn grounding cannot publish", retryable=False
            )
        # The DB defines and verifies the canonical representation, including numeric encoding.
        session.execute(
            text("""INSERT INTO brain_proposals(proposal_id,job_id,company_id,knowledge_view_id,subject_id,decision,body_json,body_hash,audit_status,lease_fencing_token)
         VALUES (:p,:j,:c,:v,:s,:decision,CAST(:body AS jsonb),
         'sha256:'||encode(sha256(convert_to(CAST(:body AS jsonb)::text,'UTF8')),'hex'),'accepted',:token)"""),
            dict(
                p=proposal_id,
                j=state["job"],
                c=state["company"],
                v=state["view"],
                s=subject["subject_id"],
                decision=body["decision"],
                body=_json(body),
                token=state["lease"].fencing_token,
            ),
        )
        session.execute(
            text("""INSERT INTO brain_proposal_audit_events(proposal_id,from_status,to_status,reasons_json)
         VALUES (:p,NULL,'accepted','["deterministic discovery audit passed"]'::jsonb)"""),
            dict(p=proposal_id),
        )

    def recover_interrupted_jobs(self):
        """Return original retry requests whose lease has expired; do not invent success."""
        with self.session_factory() as session:
            return list(
                session.execute(
                    text("""SELECT j.request_json FROM brain_jobs j LEFT JOIN brain_leases l
             USING(company_id,knowledge_view_id) WHERE j.status='running'
             AND (l.expires_at IS NULL OR l.expires_at<=clock_timestamp()) ORDER BY j.created_at""")
                ).scalars()
            )

    def redact_attempts(self, company_id):
        with self.session_factory.begin() as session:
            return session.execute(
                text("""UPDATE brain_hypothesis_attempts SET claims_summary_json='[]',supporting_ref_ids='[]',
             counterevidence_ref_ids='[]',hypothesis_id='redacted',citation_validation=NULL,semantic_support=NULL,
             uncertainty_score=NULL,redacted=true,revoked=true WHERE company_id=:c"""),
                dict(c=company_id),
            ).rowcount

    def purge_expired_attempts(self):
        with self.session_factory.begin() as session:
            return session.execute(
                text(
                    "DELETE FROM brain_hypothesis_attempts WHERE retention_expires_at<=clock_timestamp()"
                )
            ).rowcount
