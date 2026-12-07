"""Real PG16 gate. Never probes or migrates an implicit/shared database.

Set BRAIN_TEST_DATABASE_URL to a localhost database ending in _disposable.
The fixture intentionally truncates the selected disposable database's slice tables.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from aip.brain.engine import BrainEngine
from aip.brain.factory import create_brain_store
from aip.brain.pg_store import BrainLeaseConflict, PostgresBrainStore
from aip.brain.types import BrainJobRequest
from aip.config import settings
from aip.db.orm import CompanyRow
from aip.db.schema import init_db
from aip.db.session import reset_engine
from aip.knowledge.access import PostgresKnowledgeAccess
from aip.knowledge.migrate import alembic_config
from aip.knowledge.pg_store import PostgresKnowledgeStore
from aip.knowledge.types import IdentityMapRecord, KnowledgeAccessError
from tests.fixtures.brain_slice_3a.orgs import org_positive_missing_owner


@pytest.fixture(scope="module")
def database():
    dsn = os.getenv("BRAIN_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("explicit BRAIN_TEST_DATABASE_URL required")
    url = make_url(dsn)
    assert url.host in ("127.0.0.1", "localhost") and url.database.endswith(
        "_disposable"
    )
    old = settings.database_url_sync
    settings.database_url_sync = dsn
    reset_engine()
    engine = create_engine(dsn, pool_pre_ping=True)
    with engine.connect() as conn:
        assert (
            conn.execute(text("SHOW server_version_num")).scalar_one().startswith("16")
        )
    init_db()
    command.upgrade(alembic_config(dsn), "head")
    yield sessionmaker(engine), dsn
    engine.dispose()
    reset_engine()
    settings.database_url_sync = old


@pytest.fixture
def seeded(database):
    factory, _ = database
    with factory.begin() as s:
        s.execute(
            text("""TRUNCATE brain_jobs,brain_subjects,brain_subject_fingerprints,brain_proposals,
         brain_proposal_audit_events,brain_leases,brain_hypothesis_attempts,knowledge_identities,knowledge_snapshots CASCADE""")
        )
        if not s.get(CompanyRow, "default"):
            s.add(CompanyRow(id="default", name="Synthetic fixture"))
        if not s.get(CompanyRow, "company-b"):
            s.add(CompanyRow(id="company-b", name="Other fixture"))
    ka = PostgresKnowledgeAccess(PostgresKnowledgeStore(factory))
    ka.upsert_identity(
        IdentityMapRecord(
            agentsuite_company_id="default",
            synapse_tenant_id="tenant-a",
            mapping_status="active",
            brain_read_authorized=True,
            knowledge_access_epoch=0,
            authz_max_age_seconds=300,
            export_principal_id="svc_agentsuite_reader",
            last_authz_observed_at=datetime.now(timezone.utc),
            last_authz_allowed=True,
        )
    )
    org = org_positive_missing_owner()
    ka.ingest_snapshot("default", org["meta"], org["body"])
    store = PostgresBrainStore(factory)
    req = BrainJobRequest(
        "pg_" + uuid4().hex,
        "default",
        snapshot_id=org["meta"]["snapshot_id"],
        force_hypothesis_mode="deterministic",
    )
    return factory, ka, store, req


def run(seeded):
    f, ka, store, req = seeded
    result = BrainEngine(ka, store=store).run(req)
    assert result.status.value == "succeeded", result.to_dict()
    assert result.proposals
    return result


def count(factory, table):
    assert table.startswith("brain_")
    with factory() as s:
        return s.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


def insert_proposal(
    s, original, *, status="pending", body=None, body_hash=None, audit=True
):
    body = copy.deepcopy(body or original)
    pid = "test_" + uuid4().hex
    body["proposal_id"] = pid
    s.execute(
        text("""INSERT INTO brain_proposals(proposal_id,job_id,company_id,knowledge_view_id,subject_id,
     decision,body_json,body_hash,audit_status,lease_fencing_token)
     SELECT :pid,job_id,company_id,knowledge_view_id,subject_id,decision,CAST(:body AS jsonb),
     coalesce(:hash,'sha256:'||encode(sha256(convert_to(CAST(:body AS jsonb)::text,'UTF8')),'hex')),:status,lease_fencing_token
     FROM brain_proposals WHERE proposal_id=:source"""),
        dict(
            pid=pid,
            body=json.dumps(body, default=str),
            hash=body_hash,
            status=status,
            source=original["proposal_id"],
        ),
    )
    if audit:
        s.execute(
            text(
                "INSERT INTO brain_proposal_audit_events(proposal_id,from_status,to_status) VALUES (:p,NULL,:status)"
            ),
            dict(p=pid, status=status),
        )
    return pid


def test_upgrade_downgrade_upgrade(database):
    f, dsn = database
    with f.begin() as s:
        s.execute(
            text(
                "TRUNCATE brain_jobs,brain_subjects,brain_proposals,brain_proposal_audit_events CASCADE"
            )
        )
    command.downgrade(alembic_config(dsn), "20261117_0001")
    with f() as s:
        assert s.execute(text("SELECT to_regclass('brain_jobs')")).scalar() is None
        assert (
            s.execute(text("SELECT to_regclass('knowledge_snapshots')")).scalar()
            is not None
        )
    command.upgrade(alembic_config(dsn), "head")
    with f() as s:
        assert (
            s.execute(text("SELECT version_num FROM alembic_version")).scalar()
            == "20261125_0002"
        )


def test_persisted_and_new_process_store_retry(seeded):
    f, ka, store, req = seeded
    result = run(seeded)
    fresh = PostgresBrainStore(f)
    assert BrainEngine(ka, store=fresh).run(req).to_dict() == result.to_dict()
    assert count(f, "brain_proposals") == len(result.proposals)
    assert count(f, "brain_subjects") == len(
        {p["subjects"][0]["subject_id"] for p in result.proposals}
    )
    assert count(f, "brain_proposal_audit_events") == len(result.proposals)
    assert {
        s.last_proposal_id for s in fresh.list_subjects(company_id="default")
    } == set(result.proposal_ids)


@pytest.mark.parametrize(
    "key,value",
    [
        ("company_id", "company-b"),
        ("snapshot_id", "other"),
        ("knowledge_view_id", "other"),
        ("mode", "activate"),
        ("force_hypothesis_mode", "agents_sdk"),
    ],
)
def test_job_id_cannot_change_scope(seeded, key, value):
    run(seeded)
    f, ka, store, req = seeded
    setattr(req, key, value)
    with pytest.raises(ValueError):
        BrainEngine(ka, store=store).run(req)


@pytest.mark.parametrize(
    "mutation",
    [
        {"agents": [{"id": "executable"}]},
        {"workflows": [{"nodes": []}]},
        {"activation_eligible": True},
        {"activation_eligible": "false"},
        {"mode": "activate"},
        {"agents": None},
        {"workflows": None},
        {"mode": None},
        {"activation_eligible": None},
        {"agents": "MISSING"},
        {"workflows": "MISSING"},
        {"mode": "MISSING"},
        {"activation_eligible": "MISSING"},
    ],
)
def test_discovery_json_null_and_activation_checks(seeded, mutation):
    result = run(seeded)
    f, *_ = seeded
    body = copy.deepcopy(result.proposals[0])
    for key, value in mutation.items():
        if value == "MISSING":
            body.pop(key)
        else:
            body[key] = value
    with pytest.raises(DBAPIError), f.begin() as s:
        insert_proposal(s, result.proposals[0], body=body)


def test_hash_is_verified_not_just_shape(seeded):
    result = run(seeded)
    f, *_ = seeded
    with pytest.raises(DBAPIError, match="body_hash"), f.begin() as s:
        insert_proposal(s, result.proposals[0], body_hash="sha256:" + "a" * 64)


@pytest.mark.parametrize(
    "sql",
    [
        'UPDATE brain_proposals SET body_json=body_json||\'{"rationale":"rewrite"}\'::jsonb',
        "UPDATE brain_proposals SET body_hash='sha256:'||repeat('a',64)",
        "UPDATE brain_proposals SET decision='no_automation'",
        "UPDATE brain_proposals SET activation_eligible=true",
        "DELETE FROM brain_proposals",
        "DELETE FROM brain_proposal_audit_events",
        "UPDATE brain_proposal_audit_events SET actor='rewrite'",
        "UPDATE brain_proposals SET audit_status='pending'",
    ],
)
def test_immutable_proposals_and_append_only_audit(seeded, sql):
    run(seeded)
    f, *_ = seeded
    with pytest.raises(DBAPIError), f.begin() as s:
        s.execute(text(sql))


def test_exact_transaction_audit_required(seeded):
    result = run(seeded)
    f, *_ = seeded
    with pytest.raises(DBAPIError, match="same-transaction"), f.begin() as s:
        insert_proposal(s, result.proposals[0], audit=False)
    with f.begin() as s:
        pid = insert_proposal(s, result.proposals[0])
    with pytest.raises(DBAPIError, match="same-transaction"), f.begin() as s:
        s.execute(
            text(
                "UPDATE brain_proposals SET audit_status='accepted' WHERE proposal_id=:p"
            ),
            dict(p=pid),
        )
    with f.begin() as s:
        s.execute(
            text(
                "UPDATE brain_proposals SET audit_status='accepted' WHERE proposal_id=:p"
            ),
            dict(p=pid),
        )
        s.execute(
            text(
                "INSERT INTO brain_proposal_audit_events(proposal_id,from_status,to_status) VALUES (:p,'pending','accepted')"
            ),
            dict(p=pid),
        )
    with pytest.raises(DBAPIError), f.begin() as s:
        s.execute(
            text(
                "INSERT INTO brain_proposal_audit_events(proposal_id,from_status,to_status) VALUES (:p,'pending','accepted')"
            ),
            dict(p=pid),
        )


@pytest.mark.parametrize(
    "table,sql",
    [
        (
            "brain_subject_fingerprints",
            "UPDATE brain_subject_fingerprints SET company_id='company-b'",
        ),
        (
            "brain_hypothesis_attempts",
            "UPDATE brain_hypothesis_attempts SET company_id='company-b'",
        ),
        ("brain_jobs", "UPDATE brain_jobs SET company_id='company-b'"),
        ("brain_jobs", "UPDATE brain_jobs SET pin_content_hash='wrong'"),
        ("brain_jobs", "UPDATE brain_jobs SET pin_snapshot_id='wrong'"),
        ("brain_jobs", "UPDATE brain_jobs SET knowledge_view_id='wrong'"),
    ],
)
def test_composite_scope_and_pin_match(seeded, table, sql):
    run(seeded)
    f, *_ = seeded
    assert count(f, table) > 0
    with pytest.raises(DBAPIError), f.begin() as s:
        s.execute(text(sql))


@pytest.mark.parametrize(
    "change",
    [
        "last_authz_allowed=false",
        "brain_read_authorized=false",
        "mapping_status='inactive'",
        "last_authz_observed_at=clock_timestamp()-interval '301 seconds'",
        "last_authz_allowed=NULL",
    ],
)
def test_authorization_fail_closed(seeded, change):
    f, ka, store, req = seeded
    with f.begin() as s:
        s.execute(text("UPDATE knowledge_identities SET " + change))
    with pytest.raises(KnowledgeAccessError):
        BrainEngine(ka, store=store).run(req)
    assert count(f, "brain_proposals") == 0


def test_epoch_mismatch_rolls_back_all(seeded, monkeypatch):
    f, ka, store, req = seeded
    original = store.save_job

    def stale(result):
        result.pin.knowledge_access_epoch += 1
        original(result)

    monkeypatch.setattr(store, "save_job", stale)
    with pytest.raises(KnowledgeAccessError):
        run(seeded)
    assert count(f, "brain_proposals") == count(f, "brain_subjects") == 0


@pytest.mark.parametrize("field", ["snapshot_id", "snapshot_ref_id", "content_hash"])
def test_assessment_pin_must_match_locked_job_pin(seeded, monkeypatch, field):
    f, ka, store, req = seeded
    original = store.save_job

    def mismatched(result):
        setattr(result.pin, field, "wrong")
        original(result)

    monkeypatch.setattr(store, "save_job", mismatched)
    with pytest.raises(KnowledgeAccessError):
        run(seeded)
    assert count(f, "brain_proposals") == count(f, "brain_subjects") == 0


def test_second_discovery_retry_preserves_serialized_fingerprints(seeded):
    f, ka, store, req = seeded
    run(seeded)
    req.job_id += "-second"
    second = run(seeded)
    assert PostgresBrainStore(f).get_job(req.job_id).to_dict() == second.to_dict()


def test_crash_before_commit_and_recovery(seeded, monkeypatch):
    f, ka, store, req = seeded
    original = store.save_job

    def crash(result):
        original(result)
        raise RuntimeError("simulated crash before commit")

    monkeypatch.setattr(store, "save_job", crash)
    with pytest.raises(RuntimeError, match="simulated crash"):
        run(seeded)
    for table in (
        "brain_subjects",
        "brain_proposals",
        "brain_proposal_audit_events",
        "brain_hypothesis_attempts",
    ):
        assert count(f, table) == 0
    assert store.recover_interrupted_jobs()[0]["job_id"] == req.job_id
    monkeypatch.setattr(store, "save_job", original)
    result = run(seeded)
    assert PostgresBrainStore(f).get_job(req.job_id).proposal_ids == result.proposal_ids


def test_lease_expiry_takeover_renewal_fencing(seeded):
    f, ka, store, req = seeded
    lease = store.acquire_lease("default", "view", "worker-a", 1)
    with pytest.raises(BrainLeaseConflict):
        store.acquire_lease("default", "view", "worker-b")
    store.renew_lease(lease, 1)
    with f.begin() as s:
        s.execute(
            text(
                "UPDATE brain_leases SET acquired_at=clock_timestamp()-interval '2 seconds',expires_at=clock_timestamp()-interval '1 second'"
            )
        )
    next_lease = store.acquire_lease("default", "view", "worker-b")
    assert next_lease.fencing_token > lease.fencing_token
    with pytest.raises(BrainLeaseConflict):
        store.renew_lease(lease)
    store.release_lease("default", "view", "worker-a", lease.fencing_token)
    store.renew_lease(next_lease)


def test_expiry_after_reasoning_rolls_back(seeded, monkeypatch):
    f, ka, store, req = seeded
    original = store.save_job

    def expired(result):
        store._require_state()["session"].execute(
            text(
                "UPDATE brain_leases SET acquired_at=clock_timestamp()-interval '2 seconds',expires_at=clock_timestamp()-interval '1 second'"
            )
        )
        original(result)

    monkeypatch.setattr(store, "save_job", expired)
    with pytest.raises(BrainLeaseConflict):
        run(seeded)
    assert count(f, "brain_proposals") == count(f, "brain_subjects") == 0


def test_fingerprint_collision_proposes_merge_without_identity_change(seeded):
    f, ka, store, req = seeded
    first = run(seeded)
    with f.begin() as s:
        s.execute(
            text("""INSERT INTO brain_subjects(subject_id,company_id,knowledge_view_id,subject_kind,status,grounding_status,
         display_summary,evidence_refs,created_by_job_id) SELECT 'distinct-subject',company_id,knowledge_view_id,subject_kind,status,
         grounding_status,display_summary,evidence_refs,created_by_job_id FROM brain_subjects LIMIT 1""")
        )
        s.execute(
            text("""INSERT INTO brain_subject_fingerprints(subject_id,company_id,knowledge_view_id,fingerprint_value)
         SELECT 'distinct-subject',company_id,knowledge_view_id,fingerprint_value FROM brain_subject_fingerprints LIMIT 1""")
        )
    req.job_id += "-collision"
    second = run(seeded)
    assert "propose_subject_merge" in {p["decision"] for p in second.proposals}
    assert count(f, "brain_subjects") == len(first.proposals) + 1
    with f() as s:
        assert set(s.execute(text("SELECT status FROM brain_subjects")).scalars()) == {
            "open"
        }


def test_concurrent_first_create_has_one_identity(seeded):
    f, ka, store, req = seeded
    barrier = threading.Barrier(2)

    def submit(i):
        r = copy.deepcopy(req)
        r.job_id += str(i)
        other = PostgresBrainStore(f)
        barrier.wait(timeout=5)
        for _ in range(20):
            try:
                return BrainEngine(ka, store=other).run(r)
            except BrainLeaseConflict:
                time.sleep(0.05)
        raise AssertionError("lease never became available")

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(submit, range(2)))
    assert all(r.proposals for r in results)
    assert count(f, "brain_subjects") == len(results[0].proposals)
    assert count(f, "brain_subject_fingerprints") == len(results[0].proposals)


def test_withdrawn_subject_refuses_publication(seeded):
    f, ka, store, req = seeded
    run(seeded)
    with f.begin() as s:
        s.execute(
            text("UPDATE brain_subjects SET grounding_status='evidence_withdrawn'")
        )
    before = count(f, "brain_proposals")
    req.job_id += "withdrawn"
    result = BrainEngine(ka, store=store).run(req)
    assert not result.proposals
    assert count(f, "brain_proposals") == before


def test_attempts_minimized_redacted_and_expired(seeded):
    f, ka, store, req = seeded
    run(seeded)
    with f() as s:
        row = (
            s.execute(text("SELECT * FROM brain_hypothesis_attempts LIMIT 1"))
            .mappings()
            .one()
        )
        assert (
            row["claims_summary_json"]
            == row["supporting_ref_ids"]
            == row["counterevidence_ref_ids"]
            == []
        )
    assert store.redact_attempts("default") > 0
    with f.begin() as s:
        assert s.execute(
            text(
                "SELECT bool_and(redacted AND revoked AND hypothesis_id='redacted') FROM brain_hypothesis_attempts"
            )
        ).scalar()
        s.execute(
            text(
                "UPDATE brain_hypothesis_attempts SET retention_expires_at=clock_timestamp()-interval '1 second'"
            )
        )
    assert store.purge_expired_attempts() > 0
    assert count(f, "brain_hypothesis_attempts") == 0


def test_factory_opt_in():
    from aip.brain.store import InMemoryBrainStore

    assert isinstance(create_brain_store("memory"), InMemoryBrainStore)
    with pytest.raises(ValueError):
        create_brain_store("invalid")


def test_engine_honors_postgres_feature_flag(seeded, monkeypatch):
    f, ka, store, req = seeded
    monkeypatch.setattr(settings, "brain_store", "postgres")
    assert isinstance(BrainEngine(ka).store, PostgresBrainStore)


def test_fingerprint_lookup_nonunique_assignment_unique(seeded):
    f, ka, store, req = seeded
    run(seeded)
    with f() as s:
        assert (
            s.execute(
                text(
                    "SELECT indisunique FROM pg_index WHERE indexrelid='ix_brain_fp_lookup'::regclass"
                )
            ).scalar_one()
            is False
        )
    with pytest.raises(DBAPIError), f.begin() as s:
        s.execute(
            text("""INSERT INTO brain_subject_fingerprints(subject_id,company_id,knowledge_view_id,fingerprint_value)
         SELECT subject_id,company_id,knowledge_view_id,fingerprint_value FROM brain_subject_fingerprints LIMIT 1""")
        )


def test_unapplied_snapshot_refuses_publication(seeded):
    f, ka, store, req = seeded
    with f.begin() as s:
        s.execute(text("UPDATE knowledge_snapshots SET status='rejected'"))
    with pytest.raises(KnowledgeAccessError):
        BrainEngine(ka, store=store).run(req)
    assert count(f, "brain_proposals") == 0


@pytest.mark.parametrize("mode", ["timeout", "agents_sdk"])
def test_failed_hypothesis_is_durable_without_fallback(seeded, monkeypatch, mode):
    f, ka, store, req = seeded
    if mode == "agents_sdk":
        # Test failure mapping without making any provider call.
        from aip.brain.hypothesis import (
            OpenAIAgentsHypothesisGenerator,
            HypothesisStructuredOutputError,
        )

        def denied(*args):
            raise HypothesisStructuredOutputError("blocked_provider_auth_or_billing")

        monkeypatch.setattr(OpenAIAgentsHypothesisGenerator, "generate", denied)
    req.force_hypothesis_mode = mode
    result = BrainEngine(ka, store=store).run(req)
    assert result.status.value == "failed_assessment"
    assert not result.proposals
    assert PostgresBrainStore(f).get_job(req.job_id).to_dict() == result.to_dict()
    assert count(f, "brain_proposals") == count(f, "brain_subjects") == 0


def test_stale_fencing_token_cannot_publish(seeded, monkeypatch):
    f, ka, store, req = seeded
    original = store.save_job

    def stale(result):
        store._require_state()["lease"].fencing_token -= 1
        original(result)

    monkeypatch.setattr(store, "save_job", stale)
    with pytest.raises(BrainLeaseConflict):
        run(seeded)
    assert count(f, "brain_proposals") == count(f, "brain_subjects") == 0


def test_terminal_rowcount_failure_rolls_back_proposals(seeded, monkeypatch):
    f, ka, store, req = seeded
    original = store.save_job

    def already_terminal(result):
        store._require_state()["session"].execute(
            text(
                "UPDATE brain_jobs SET status='succeeded',completed_at=clock_timestamp() WHERE job_id=:j"
            ),
            dict(j=req.job_id),
        )
        original(result)

    monkeypatch.setattr(store, "save_job", already_terminal)
    with pytest.raises(BrainLeaseConflict, match="exactly one"):
        run(seeded)
    assert count(f, "brain_proposals") == count(f, "brain_subjects") == 0


def test_renewal_uses_server_time_after_lock_wait(seeded):
    f, ka, store, req = seeded
    lease = store.acquire_lease("default", "short-renewal", "worker", 1)
    with ThreadPoolExecutor(1) as pool:
        with f.begin() as s:
            s.execute(
                text(
                    "SELECT 1 FROM brain_leases WHERE knowledge_view_id='short-renewal' FOR UPDATE"
                )
            ).one()
            renewal = pool.submit(store.renew_lease, lease)
            time.sleep(1.1)
        with pytest.raises(BrainLeaseConflict):
            renewal.result(timeout=5)


def revoke_event():
    return dict(
        contract_version="synapse.knowledge.v1",
        event_type="knowledge.access.revoked",
        event_id="revoke_" + uuid4().hex,
        occurred_at=datetime.now(timezone.utc).isoformat(),
        synapse_tenant_id="tenant-a",
        subject={"kind": "principal", "id": "svc_agentsuite_reader"},
        effect="deny_retrieve_and_query",
    )


def test_revoke_waits_for_publication_identity_lock(seeded, monkeypatch):
    f, ka, store, req = seeded
    reached = threading.Event()
    release = threading.Event()
    revoke_started = threading.Event()
    original = store.save_job

    def paused(result):
        reached.set()
        assert release.wait(10)
        original(result)

    monkeypatch.setattr(store, "save_job", paused)

    def revoke():
        revoke_started.set()
        from aip.knowledge.types import CONTRACT_VERSION

        event = revoke_event()
        event["contract_version"] = CONTRACT_VERSION
        return ka.apply_revocation(event)

    with ThreadPoolExecutor(2) as pool:
        publication = pool.submit(BrainEngine(ka, store=store).run, req)
        assert reached.wait(10)
        revocation = pool.submit(revoke)
        assert revoke_started.wait(5)
        time.sleep(0.1)
        assert not revocation.done()
        release.set()
        result = publication.result(timeout=10)
        assert revocation.result(timeout=10) > 0
    assert result.proposals
    req.job_id += "after-revoke"
    with pytest.raises(KnowledgeAccessError):
        BrainEngine(ka, store=store).run(req)
    assert count(f, "brain_proposals") == len(result.proposals)


def test_revoke_first_blocks_waiting_publication(seeded, monkeypatch):
    f, ka, store, req = seeded
    # Let the pre-read finish before a revocation transaction holds the identity.
    ready = threading.Event()
    proceed = threading.Event()
    original = store.acquire_lease

    def pause(*args, **kwargs):
        ready.set()
        assert proceed.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(store, "acquire_lease", pause)
    with ThreadPoolExecutor(1) as pool:
        publication = pool.submit(BrainEngine(ka, store=store).run, req)
        assert ready.wait(10)
        with f.begin() as s:
            s.execute(text("SELECT 1 FROM knowledge_identities FOR UPDATE")).all()
            s.execute(
                text("""UPDATE knowledge_identities SET last_authz_allowed=false,
             knowledge_access_epoch=knowledge_access_epoch+1,last_authz_observed_at=clock_timestamp()""")
            )
            proceed.set()
            time.sleep(0.15)
            assert not publication.done()
        with pytest.raises(KnowledgeAccessError):
            publication.result(timeout=10)
    assert count(f, "brain_subjects") == count(f, "brain_proposals") == 0


def test_server_freshness_rechecked_after_identity_wait(seeded, monkeypatch):
    f, ka, store, req = seeded
    ready = threading.Event()
    proceed = threading.Event()
    original = store.acquire_lease

    def pause(*args, **kwargs):
        ready.set()
        assert proceed.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(store, "acquire_lease", pause)
    with ThreadPoolExecutor(1) as pool:
        publication = pool.submit(BrainEngine(ka, store=store).run, req)
        assert ready.wait(10)
        with f.begin() as s:
            s.execute(text("SELECT 1 FROM knowledge_identities FOR UPDATE")).all()
            s.execute(
                text(
                    "UPDATE knowledge_identities SET last_authz_observed_at=clock_timestamp()-interval '299.5 seconds'"
                )
            )
            proceed.set()
            time.sleep(0.8)
        with pytest.raises(KnowledgeAccessError):
            publication.result(timeout=10)
    assert count(f, "brain_proposals") == 0


async def temporal_client():
    from temporalio.client import Client

    address = os.getenv("BRAIN_TEST_TEMPORAL_ADDRESS")
    if not address:
        pytest.skip("explicit BRAIN_TEST_TEMPORAL_ADDRESS required")
    assert address.startswith(("127.0.0.1:", "localhost:"))
    return await Client.connect(address)


@pytest.mark.asyncio
async def test_temporal_postgres_duplicate_and_replay(seeded):
    from temporalio.worker import Worker, Replayer
    from aip.brain.activities import configure_brain_activities, run_brain_job_activity
    from aip.brain.workflow import BrainJobWorkflow

    client = await temporal_client()
    f, ka, store, req = seeded
    queue = "pg3a-" + uuid4().hex
    configure_brain_activities(knowledge=ka, store=store)
    payload = dict(
        job_id=req.job_id,
        company_id=req.company_id,
        snapshot_id=req.snapshot_id,
        force_hypothesis_mode="deterministic",
    )
    async with Worker(
        client,
        task_queue=queue,
        workflows=[BrainJobWorkflow],
        activities=[run_brain_job_activity],
    ):
        handle = await client.start_workflow(
            BrainJobWorkflow.run, payload, id=uuid4().hex, task_queue=queue
        )
        first = await handle.result()
        second = await client.execute_workflow(
            BrainJobWorkflow.run, payload, id=uuid4().hex, task_queue=queue
        )
    assert first["proposal_ids"] == second["proposal_ids"]
    assert count(f, "brain_proposals") == len(first["proposals"])
    await Replayer(workflows=[BrainJobWorkflow]).replay_workflow(
        await handle.fetch_history()
    )


@pytest.mark.asyncio
async def test_temporal_postgres_timeout_then_recovery(seeded):
    from temporalio.worker import Worker
    from temporalio.client import WorkflowFailureError
    from aip.brain.activities import configure_brain_activities, run_brain_job_activity
    from aip.brain.workflow import BrainJobWorkflowShortTimeout

    client = await temporal_client()
    f, ka, store, req = seeded
    configure_brain_activities(knowledge=ka, store=store)
    queue = "pg3a-timeout-" + uuid4().hex
    payload = dict(
        job_id=req.job_id,
        company_id=req.company_id,
        snapshot_id=req.snapshot_id,
        force_hypothesis_mode="deterministic",
        force_activity_hang_seconds=5,
    )
    async with Worker(
        client,
        task_queue=queue,
        workflows=[BrainJobWorkflowShortTimeout],
        activities=[run_brain_job_activity],
    ):
        with pytest.raises(WorkflowFailureError):
            await client.execute_workflow(
                BrainJobWorkflowShortTimeout.run,
                payload,
                id=uuid4().hex,
                task_queue=queue,
            )
        assert count(f, "brain_proposals") == 0
        payload.pop("force_activity_hang_seconds")
        result = await client.execute_workflow(
            BrainJobWorkflowShortTimeout.run, payload, id=uuid4().hex, task_queue=queue
        )
    assert result["status"] == "succeeded"
    assert count(f, "brain_proposals") == len(result["proposals"])


@pytest.mark.asyncio
async def test_temporal_actual_worker_kill_and_restart(seeded, tmp_path):
    import asyncio
    import subprocess
    import sys
    from dataclasses import asdict
    from aip.brain.workflow import BrainJobWorkflowShortTimeout

    client = await temporal_client()
    f, ka, store, req = seeded
    queue = "pg3a-kill-" + uuid4().hex
    marker = tmp_path / "before-commit.txt"
    env = dict(os.environ, BRAIN_TEST_QUEUE=queue, BRAIN_TEST_CRASH_MARKER=str(marker))
    handle = await client.start_workflow(
        BrainJobWorkflowShortTimeout.run, asdict(req), id=uuid4().hex, task_queue=queue
    )
    worker = subprocess.Popen(
        [sys.executable, "-m", "tests.fixtures.brain_slice_3a.pg_worker"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(150):
            if marker.exists():
                break
            if worker.poll() is not None:
                pytest.fail("worker exited before reaching uncommitted publication")
            await asyncio.sleep(0.1)
        assert marker.exists(), "worker did not reach commit boundary"
        worker.kill()
        await asyncio.to_thread(worker.wait, timeout=5)
        assert count(f, "brain_proposals") == count(f, "brain_subjects") == 0
        # Wait for genuine server-clock lease expiry. No manual recovery writes.
        recoverable = []
        for _ in range(30):
            recoverable = store.recover_interrupted_jobs()
            if recoverable:
                break
            await asyncio.sleep(0.1)
        assert recoverable[0]["job_id"] == req.job_id
        env.pop("BRAIN_TEST_CRASH_MARKER")
        worker = subprocess.Popen(
            [sys.executable, "-m", "tests.fixtures.brain_slice_3a.pg_worker"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        result = await asyncio.wait_for(handle.result(), timeout=25)
        assert result["status"] == "succeeded"
        assert count(f, "brain_proposals") == len(result["proposals"])
        assert (
            PostgresBrainStore(f).get_job(req.job_id).proposal_ids
            == result["proposal_ids"]
        )
    finally:
        if worker.poll() is None:
            worker.kill()
            await asyncio.to_thread(worker.wait, timeout=5)
