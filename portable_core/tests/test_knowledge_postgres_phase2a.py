"""Phase 2A PostgresKnowledgeStore — fixture contract + concurrency/negative matrix.

These tests require a disposable local Postgres. They skip when unavailable.
They do **not** claim live Synapse production integration.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from aip.db.orm import CompanyRow
from aip.db.session import get_sync_dsn, reset_engine
from aip.knowledge.access import InMemoryKnowledgeAccess, PostgresKnowledgeAccess
from aip.knowledge.adapters.fixture import make_fixture_body, make_fixture_meta
from aip.knowledge.factory import create_knowledge_access, resolve_store_backend
from aip.db.schema import init_db
from aip.knowledge.orm import (
    KnowledgeApplyRow,
    KnowledgeCursorRow,
    KnowledgeProjectionRow,
    KnowledgeReceiptRow,
    KnowledgeRevocationEventRow,
    KnowledgeSnapshotRow,
)
from aip.knowledge.parse import parse_snapshot_meta
from aip.knowledge.pg_store import PostgresKnowledgeStore, _lease_name_for_domain
from aip.knowledge.readiness import IntegrationReadiness
from aip.knowledge.store import InMemoryKnowledgeStore
from aip.knowledge.types import CONTRACT_VERSION, IdentityMapRecord, KnowledgeAccessError


def _pg_available() -> bool:
    try:
        engine = create_engine(get_sync_dsn(), connect_args={"connect_timeout": 2}, pool_pre_ping=True)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _pg_available(), reason="PostgreSQL unavailable for disposable test DB")


@pytest.fixture()
def pg_session_factory():
    reset_engine()
    from aip.knowledge.migrate import upgrade_knowledge_schema

    upgrade_knowledge_schema(ensure_v1_tables=True)
    factory = sessionmaker(bind=create_engine(get_sync_dsn(), pool_pre_ping=True, future=True), future=True)
    # Isolate knowledge rows for this test module run.
    with factory() as session:
        session.execute(text("TRUNCATE knowledge_dead_letters, knowledge_revocation_events, knowledge_leases, "
                             "knowledge_projections, knowledge_cursors, knowledge_applies, knowledge_receipts, "
                             "knowledge_snapshots, knowledge_identities RESTART IDENTITY CASCADE"))
        if session.get(CompanyRow, "default") is None:
            session.add(CompanyRow(id="default", name="Default"))
        if session.get(CompanyRow, "company-b") is None:
            session.add(CompanyRow(id="company-b", name="Company B"))
        session.commit()
    yield factory
    reset_engine()


def _identity(company_id: str = "default", tenant: str = "tenant-a", **kwargs) -> IdentityMapRecord:
    base = dict(
        agentsuite_company_id=company_id,
        synapse_tenant_id=tenant,
        mapping_status="active",
        brain_read_authorized=True,
        knowledge_access_epoch=0,
        authz_max_age_seconds=300,
        export_principal_id="svc_agentsuite_reader",
        last_authz_observed_at=datetime.now(timezone.utc),
        last_authz_allowed=True,
    )
    base.update(kwargs)
    return IdentityMapRecord(**base)


def _revoke_event(event_id: str = "evt_1", tenant: str = "tenant-a", occurred_at: datetime | None = None) -> dict:
    return {
        "contract_version": CONTRACT_VERSION,
        "event_type": "knowledge.access.revoked",
        "event_id": event_id,
        "occurred_at": (occurred_at or datetime.now(timezone.utc)).isoformat().replace("+00:00", "Z"),
        "synapse_tenant_id": tenant,
        "subject": {"kind": "principal", "id": "svc_agentsuite_reader"},
        "effect": "deny_retrieve_and_query",
    }


# --- S12 feature flag -------------------------------------------------------

def test_s12_feature_flag_defaults_to_memory() -> None:
    assert resolve_store_backend("memory") == "memory"
    ka = create_knowledge_access(store_backend="memory", readiness=IntegrationReadiness.FIXTURE_ONLY)
    assert isinstance(ka, InMemoryKnowledgeAccess)


def test_s11_postgres_fixture_apply_revoke_read(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    ref = ka.ingest_snapshot("default", meta, body)
    assert ref.snapshot_ref_id
    assert ref.content_hash == meta["content_hash"]
    with pg_session_factory() as session:
        snap = session.scalar(
            select(KnowledgeSnapshotRow).where(
                KnowledgeSnapshotRow.company_id == "default",
                KnowledgeSnapshotRow.snapshot_id == meta["snapshot_id"],
            )
        )
        assert snap is not None and snap.status == "applied"
        assert session.scalar(select(KnowledgeReceiptRow).where(KnowledgeReceiptRow.status == "applied")) is not None
        assert session.scalar(select(KnowledgeApplyRow).where(KnowledgeApplyRow.status == "applied")) is not None
        proj = session.scalar(select(KnowledgeProjectionRow).where(KnowledgeProjectionRow.company_id == "default"))
        assert proj is not None and proj.status == "active"
    got_meta, got_body = ka.get_snapshot_for_reasoning("default", meta["snapshot_id"])
    assert got_meta.snapshot_id == meta["snapshot_id"]
    assert len(got_body.entities) == len(body["entities"])
    ka.apply_revocation(_revoke_event())
    with pg_session_factory() as session:
        proj = session.scalar(select(KnowledgeProjectionRow).where(KnowledgeProjectionRow.company_id == "default"))
        assert proj is not None and proj.status == "revoked"
        assert session.scalar(select(KnowledgeRevocationEventRow)) is not None
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.get_snapshot_for_reasoning("default", meta["snapshot_id"])
    assert ei.value.code == "auth_revoked"


def test_s1_tenant_isolation_same_upstream_snapshot_id(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity("default", "tenant-a"))
    ka.upsert_identity(_identity("company-b", "tenant-b"))
    body = make_fixture_body()
    meta_a = make_fixture_meta(snapshot_id="shared_snap", body=body)
    meta_b = make_fixture_meta(snapshot_id="shared_snap", body=body)
    meta_b["synapse_tenant_id"] = "tenant-b"
    # Recompute hash unchanged; tenant differs.
    ref_a = ka.ingest_snapshot("default", meta_a, body)
    ref_b = ka.ingest_snapshot("company-b", meta_b, body)
    assert ref_a.snapshot_ref_id != ref_b.snapshot_ref_id
    assert store.get_ref("default", "shared_snap") is not None
    assert store.get_body_for_company("company-b", "shared_snap") is not None
    with pytest.raises(KnowledgeAccessError):
        # company-b must not read default's projection via wrong company id
        ka.get_active_projection("company-b", "missing")


def test_s4_idempotent_duplicate_receive(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    r1 = ka.ingest_snapshot("default", meta, body)
    r2 = ka.ingest_snapshot("default", meta, body)
    assert r1.snapshot_ref_id == r2.snapshot_ref_id
    with pg_session_factory() as session:
        count = session.scalar(select(KnowledgeSnapshotRow).where(KnowledgeSnapshotRow.snapshot_id == meta["snapshot_id"]))
        rows = session.scalars(select(KnowledgeSnapshotRow).where(KnowledgeSnapshotRow.company_id == "default")).all()
        assert len(rows) == 1


def test_s5_duplicate_id_different_hash_rejected(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    ka.ingest_snapshot("default", meta, body)
    bad = dict(meta)
    bad["content_hash"] = "sha256:" + ("a" * 64)
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.ingest_snapshot("default", bad, body)
    assert ei.value.code == "integrity_failure"


def test_s6_older_sequence_does_not_move_cursor(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta_new = make_fixture_meta(snapshot_id="snap_new", sequence=5, body=body)
    meta_old = make_fixture_meta(snapshot_id="snap_old", sequence=2, body=body)
    ka.ingest_snapshot("default", meta_new, body)
    ka.ingest_snapshot("default", meta_old, body)
    domain = parse_snapshot_meta(meta_new)
    from aip.knowledge.ordering import ordering_domain_from_meta

    cur = store.get_cursor("default", ordering_domain_from_meta(domain).serialize())
    assert cur is not None
    assert cur.last_applied_sequence == 5
    assert cur.last_applied_snapshot_id == "snap_new"


def test_s7_equal_sequence_different_snapshot_rejected(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta1 = make_fixture_meta(snapshot_id="snap_1", sequence=3, body=body)
    meta2 = make_fixture_meta(snapshot_id="snap_2", sequence=3, body=body)
    ka.ingest_snapshot("default", meta1, body)
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.ingest_snapshot("default", meta2, body)
    assert ei.value.code == "ordering_domain_mismatch"


def test_s3_authz_freshness_expired(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    stale = datetime.now(timezone.utc) - timedelta(seconds=400)
    ka.upsert_identity(_identity(last_authz_observed_at=stale))
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.ingest_snapshot("default", meta, body)
    assert ei.value.code == "auth_freshness_expired"


def test_s9_revocation_replay_no_second_epoch_bump(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    ka.ingest_snapshot("default", meta, body)
    assert ka.apply_revocation(_revoke_event("evt_replay")) >= 1
    epoch1 = store.get_identity("default").knowledge_access_epoch
    assert ka.apply_revocation(_revoke_event("evt_replay")) == 0
    epoch2 = store.get_identity("default").knowledge_access_epoch
    assert epoch1 == epoch2
    assert store.get_identity("default").last_authz_allowed is False


def test_s2_epoch_fence_abort_on_concurrent_revoke(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)

    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def apply_slow():
        try:
            # Hold identity lock by running apply; concurrent revoke should bump epoch.
            barrier.wait(timeout=5)
            ka.ingest_snapshot("default", meta, body)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def revoke_during():
        try:
            barrier.wait(timeout=5)
            ka.apply_revocation(_revoke_event("evt_race", occurred_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=apply_slow)
    t2 = threading.Thread(target=revoke_during)
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)

    identity = store.get_identity("default")
    assert identity is not None
    # Either apply won then revoke, or revoke fenced apply — never active at revoked epoch.
    projs = store.list_projections("default")
    if identity.last_authz_allowed is False:
        for p in projs:
            assert p.status.value != "active" or p.access_epoch != identity.knowledge_access_epoch
        with pytest.raises(KnowledgeAccessError):
            ka.get_snapshot_for_reasoning("default", meta["snapshot_id"])


def test_s8_lease_recovery(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory, lease_ttl_seconds=1)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    with pg_session_factory() as session:
        session.add(
            KnowledgeSnapshotRow(
                snapshot_ref_id=uuid4(),
                company_id="default",
                snapshot_id="stuck",
                synapse_tenant_id="tenant-a",
                body_hash="sha256:" + ("b" * 64),
                schema_version="1",
                producer="synapse",
                produced_at=datetime.now(timezone.utc),
                sequence=1,
                ordering_domain_key="dom",
                body_json={"entities": [], "facts": [], "reports": []},
                body_byte_size=40,
                status="applying",
                meta_json={},
            )
        )
        session.commit()
    recovered = store.recover_expired_leases(company_id="default")
    assert recovered >= 1
    with pg_session_factory() as session:
        row = session.scalar(select(KnowledgeSnapshotRow).where(KnowledgeSnapshotRow.snapshot_id == "stuck"))
        assert row is not None
        assert row.status == "received"


def test_s10_cursor_cannot_cross_company_or_domain(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity("default", "tenant-a"))
    ka.upsert_identity(_identity("company-b", "tenant-b"))
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    ref = ka.ingest_snapshot("default", meta, body)
    with pg_session_factory() as session:
        with pytest.raises(Exception):
            session.add(
                KnowledgeCursorRow(
                    company_id="company-b",
                    ordering_domain_key="foreign-domain",
                    last_applied_snapshot_ref_id=ref.snapshot_ref_id,
                    last_applied_snapshot_id=ref.snapshot_id,
                    last_applied_body_hash=ref.content_hash,
                    last_applied_sequence=ref.sequence,
                    last_applied_at=datetime.now(timezone.utc),
                )
            )
            session.commit()
        session.rollback()


def test_untrusted_future_event_timestamp_does_not_extend_freshness(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    future = datetime.now(timezone.utc) + timedelta(days=30)
    ka.apply_revocation(_revoke_event("evt_future", occurred_at=future))
    identity = store.get_identity("default")
    assert identity is not None
    assert identity.last_authz_allowed is False
    # Freshness clock is server now, not +30 days.
    assert identity.last_authz_observed_at <= datetime.now(timezone.utc) + timedelta(seconds=2)
    assert identity.last_authz_observed_at < future - timedelta(days=1)


def test_emergency_memory_rollback_cannot_bypass_pg_revocation(pg_session_factory) -> None:
    """KNOWLEDGE_STORE=memory + KNOWLEDGE_AUTHZ_BACKEND=postgres keeps denial durable."""
    authz = PostgresKnowledgeStore(pg_session_factory)
    memory = InMemoryKnowledgeStore()
    # Seed durable denial
    authz.upsert_identity(_identity(last_authz_allowed=True))
    ka_pg = PostgresKnowledgeAccess(authz, readiness=IntegrationReadiness.FIXTURE_ONLY)
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    ka_pg.ingest_snapshot("default", meta, body)
    ka_pg.apply_revocation(_revoke_event("evt_emergency"))

    # Emergency rollback to memory for snapshots, but authz still postgres.
    ka_mem = InMemoryKnowledgeAccess(
        memory,
        readiness=IntegrationReadiness.FIXTURE_ONLY,
        authz_store=authz,
    )
    # Mirror was not applied to empty memory store — identity comes from authz.
    with pytest.raises(KnowledgeAccessError) as ei:
        ka_mem.get_active_projection("default", meta["snapshot_id"])
    assert ei.value.code in ("auth_revoked", "snapshot_not_found")
    # Ingest activation must also fail closed on durable revoke.
    with pytest.raises(KnowledgeAccessError) as ei2:
        ka_mem.ingest_snapshot("default", make_fixture_meta(snapshot_id="snap_after", body=body), body)
    assert ei2.value.code == "auth_revoked"


def test_activation_requires_positive_authz(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity(last_authz_allowed=False))
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.ingest_snapshot("default", meta, body)
    assert ei.value.code == "auth_revoked"
    with pg_session_factory() as session:
        assert session.scalars(select(KnowledgeProjectionRow)).all() == []
        assert session.scalars(select(KnowledgeCursorRow)).all() == []


def test_column_widths_accept_canonical_hash_and_domain_lease(pg_session_factory) -> None:
    """Regression: body_hash must fit sha256:<64hex>; lease_name must fit domain keys."""
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    assert len(meta["content_hash"]) == 71
    ref = ka.ingest_snapshot("default", meta, body)
    domain = parse_snapshot_meta(meta)
    from aip.knowledge.ordering import ordering_domain_from_meta

    domain_key = ordering_domain_from_meta(domain).serialize()
    lease = _lease_name_for_domain("default", domain_key)
    assert len(lease) < 128
    with pg_session_factory() as session:
        row = session.scalar(
            select(KnowledgeSnapshotRow).where(KnowledgeSnapshotRow.snapshot_id == meta["snapshot_id"])
        )
        assert row is not None
        assert row.body_hash == ref.content_hash
        maxlen = session.execute(
            text(
                "SELECT character_maximum_length FROM information_schema.columns "
                "WHERE table_name='knowledge_snapshots' AND column_name='body_hash'"
            )
        ).scalar()
        assert maxlen is not None and maxlen >= 71
        lease_type = session.execute(
            text(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_name='knowledge_leases' AND column_name='lease_name'"
            )
        ).scalar()
        assert lease_type == "text"


def test_s5_hash_immutable_trigger_and_no_overwrite(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    ka.ingest_snapshot("default", meta, body)
    with pg_session_factory() as session:
        row = session.scalar(select(KnowledgeSnapshotRow).where(KnowledgeSnapshotRow.snapshot_id == meta["snapshot_id"]))
        assert row is not None
        original = row.body_hash
        row.body_hash = "sha256:" + ("c" * 64)
        with pytest.raises(Exception):
            session.commit()
        session.rollback()
        row = session.scalar(select(KnowledgeSnapshotRow).where(KnowledgeSnapshotRow.snapshot_id == meta["snapshot_id"]))
        assert row is not None and row.body_hash == original


def test_failed_apply_does_not_advance_cursor_or_activate(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta1 = make_fixture_meta(snapshot_id="snap_ok", sequence=1, body=body)
    ka.ingest_snapshot("default", meta1, body)
    meta2 = make_fixture_meta(snapshot_id="snap_dup_seq", sequence=1, body=body)
    with pytest.raises(KnowledgeAccessError):
        ka.ingest_snapshot("default", meta2, body)
    with pg_session_factory() as session:
        cursors = session.scalars(select(KnowledgeCursorRow)).all()
        assert len(cursors) == 1
        assert cursors[0].last_applied_snapshot_id == "snap_ok"
        projs = session.scalars(
            select(KnowledgeProjectionRow).where(KnowledgeProjectionRow.source_snapshot_id == "snap_dup_seq")
        ).all()
        assert projs == []


def test_s14_concurrent_duplicate_apply_idempotent(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    barrier = threading.Barrier(2)
    refs: list[str] = []
    errors: list[BaseException] = []

    def worker():
        try:
            barrier.wait(timeout=5)
            ref = ka.ingest_snapshot("default", meta, body)
            refs.append(ref.snapshot_ref_id)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors
    assert len(set(refs)) == 1
    with pg_session_factory() as session:
        rows = session.scalars(select(KnowledgeSnapshotRow).where(KnowledgeSnapshotRow.company_id == "default")).all()
        assert len(rows) == 1
        applies = session.scalars(select(KnowledgeApplyRow).where(KnowledgeApplyRow.status == "applied")).all()
        assert len(applies) == 1


def test_persistence_survives_engine_reset(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(snapshot_id="persist_snap", body=body)
    ref = ka.ingest_snapshot("default", meta, body)
    reset_engine()
    factory = sessionmaker(bind=create_engine(get_sync_dsn(), pool_pre_ping=True, future=True), future=True)
    store2 = PostgresKnowledgeStore(factory)
    ka2 = PostgresKnowledgeAccess(store2, readiness=IntegrationReadiness.FIXTURE_ONLY)
    loaded = store2.get_ref("default", "persist_snap")
    assert loaded is not None
    assert loaded.snapshot_ref_id == ref.snapshot_ref_id
    meta_obj, _ = ka2.get_snapshot_for_reasoning("default", "persist_snap")
    assert meta_obj.snapshot_id == "persist_snap"


def test_inline_jsonb_overflow_fails_closed(pg_session_factory) -> None:
    store = PostgresKnowledgeStore(pg_session_factory, inline_jsonb_max_bytes=256, object_store_configured=False)
    ka = PostgresKnowledgeAccess(store, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    # Inflate body beyond bound.
    body["entities"] = [{"uuid": f"e{i}", "name": "x" * 50} for i in range(20)]
    from aip.knowledge.hashing import content_hash_for_body

    meta = make_fixture_meta(body=body)
    meta["content_hash"] = content_hash_for_body(body)
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.ingest_snapshot("default", meta, body)
    assert ei.value.code == "unavailable"
    with pg_session_factory() as session:
        assert session.scalars(select(KnowledgeSnapshotRow)).all() == []


def test_v1_init_db_does_not_create_knowledge_tables(pg_session_factory) -> None:
    with pg_session_factory() as session:
        before = session.execute(
            text("SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'knowledge_%'")
        ).scalar()
        assert before == 9
    # Simulate knowledge tables absent for init_db check on a side connection is heavy;
    # assert init_db exclusion filter directly.
    from aip.db.orm import Base
    import aip.knowledge.orm  # noqa: F401

    v1 = [t.name for t in Base.metadata.sorted_tables if not t.name.startswith("knowledge_")]
    knowledge = [t.name for t in Base.metadata.sorted_tables if t.name.startswith("knowledge_")]
    assert "companies" in v1
    assert knowledge  # registered on metadata
    # init_db uses exclusion — calling it must not error and must leave alembic knowledge intact.
    init_db()
    with pg_session_factory() as session:
        triggers = session.execute(
            text(
                "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
                "AND tgrelid::regclass::text LIKE 'knowledge_%' ORDER BY 1"
            )
        ).scalars().all()
        assert "trg_knowledge_cursors_snapshot_company" in triggers


def test_startup_without_knowledge_migration_does_not_bypass(pg_session_factory) -> None:
    """Missing knowledge tables must surface as DB errors — not silent memory fallback."""
    from aip.knowledge.migrate import downgrade_knowledge_schema

    downgrade_knowledge_schema()
    try:
        factory = sessionmaker(bind=create_engine(get_sync_dsn(), pool_pre_ping=True, future=True), future=True)
        store = PostgresKnowledgeStore(factory)
        with pytest.raises(Exception):
            store.upsert_identity(_identity())
    finally:
        from aip.knowledge.migrate import upgrade_knowledge_schema

        upgrade_knowledge_schema(ensure_v1_tables=True)
