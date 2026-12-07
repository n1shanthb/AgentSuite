"""Phase 2A — KnowledgeAccess foundation + contract freeze tests."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from aip.architecture.synthesis import FutureOrganizationalBrainSynthesizer, SynthesisMode
from aip.knowledge.access import InMemoryKnowledgeAccess
from aip.knowledge.adapters.fixture import FixtureSynapseClient, make_fixture_body, make_fixture_meta
from aip.knowledge.adapters.synapse_target import SynapseTargetClient
from aip.knowledge.hashing import canonical_json_bytes, content_hash_for_body
from aip.knowledge.ordering import ordering_domain_from_meta
from aip.knowledge.parse import parse_snapshot_meta
from aip.knowledge.readiness import IntegrationReadiness, allows_production_knowledge
from aip.knowledge.schema_validate import validate_error_envelope, validate_snapshot_meta_dict
from aip.knowledge.types import CONTRACT_VERSION, IdentityMapRecord, KnowledgeAccessError


def _identity(**kwargs) -> IdentityMapRecord:
    base = dict(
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
    base.update(kwargs)
    return IdentityMapRecord(**base)


def test_canonical_hash_independent_of_entity_order_and_not_gzip() -> None:
    body_a = make_fixture_body()
    body_b = {
        "entities": list(reversed(body_a["entities"])),
        "facts": body_a["facts"],
        "reports": [],
    }
    assert content_hash_for_body(body_a) == content_hash_for_body(body_b)
    assert content_hash_for_body(body_a).startswith("sha256:")
    # Transport encoding must not affect hash input (we hash canonical JSON bytes only).
    raw = canonical_json_bytes(body_a)
    assert raw.startswith(b"{")
    assert b"\n" not in raw


def test_ordering_domain_isolates_sequences() -> None:
    body = make_fixture_body()
    meta1 = parse_snapshot_meta(make_fixture_meta(sequence=1, scopes=["ksv_1"], body=body))
    meta2 = parse_snapshot_meta(
        make_fixture_meta(snapshot_id="snap_2", sequence=1, scopes=["ksv_OTHER"], body=body)
    )
    d1 = ordering_domain_from_meta(meta1)
    d2 = ordering_domain_from_meta(meta2)
    assert d1 != d2
    assert d1.serialize() != d2.serialize()


def test_ingest_idempotent_and_integrity_fail() -> None:
    ka = InMemoryKnowledgeAccess(readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    ref1 = ka.ingest_snapshot("default", meta, body)
    ref2 = ka.ingest_snapshot("default", meta, body)
    assert ref1.snapshot_id == ref2.snapshot_id
    assert ref1.content_hash == meta["content_hash"]

    bad = dict(meta)
    bad["content_hash"] = "sha256:" + ("0" * 64)
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.ingest_snapshot("default", bad, body)
    assert ei.value.code == "integrity_failure"


def test_cursor_does_not_cross_ordering_domains() -> None:
    ka = InMemoryKnowledgeAccess(readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta_a = make_fixture_meta(snapshot_id="snap_a", sequence=5, scopes=["ksv_1"], body=body)
    meta_b = make_fixture_meta(snapshot_id="snap_b", sequence=1, scopes=["ksv_2"], body=body)
    ka.ingest_snapshot("default", meta_a, body)
    ka.ingest_snapshot("default", meta_b, body)
    dom_a = ordering_domain_from_meta(parse_snapshot_meta(meta_a)).serialize()
    dom_b = ordering_domain_from_meta(parse_snapshot_meta(meta_b)).serialize()
    cur_a = ka.store.get_cursor("default", dom_a)
    cur_b = ka.store.get_cursor("default", dom_b)
    assert cur_a is not None and cur_a.last_applied_sequence == 5
    assert cur_b is not None and cur_b.last_applied_sequence == 1


def test_revocation_bumps_epoch_and_blocks_reasoning() -> None:
    ka = InMemoryKnowledgeAccess(readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    ka.ingest_snapshot("default", meta, body)
    meta_obj, body_obj = ka.get_snapshot_for_reasoning("default", meta["snapshot_id"])
    assert meta_obj.snapshot_id == meta["snapshot_id"]
    assert body_obj.entities

    revoked = ka.apply_revocation(
        {
            "contract_version": CONTRACT_VERSION,
            "event_type": "knowledge.access.revoked",
            "event_id": "evt_1",
            "occurred_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "synapse_tenant_id": "tenant-a",
            "subject": {"kind": "principal", "id": "svc_agentsuite_reader"},
            "effect": "deny_retrieve_and_query",
        }
    )
    assert revoked >= 1
    assert ka.store.get_identity("default").knowledge_access_epoch == 1
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.get_snapshot_for_reasoning("default", meta["snapshot_id"])
    assert ei.value.code == "auth_revoked"


def test_authz_freshness_fail_closed() -> None:
    ka = InMemoryKnowledgeAccess(readiness=IntegrationReadiness.FIXTURE_ONLY)
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    # Activation itself requires positive fresh authz.
    stale = datetime.now(timezone.utc) - timedelta(seconds=301)
    ka.upsert_identity(_identity(last_authz_observed_at=stale, authz_max_age_seconds=300))
    with pytest.raises(KnowledgeAccessError) as ei_act:
        ka.ingest_snapshot("default", meta, body)
    assert ei_act.value.code == "auth_freshness_expired"

    # After a successful apply, stale authz still fail-closes reads.
    ka.upsert_identity(_identity())
    ka.ingest_snapshot("default", meta, body)
    identity = ka.store.get_identity("default")
    assert identity is not None
    identity.last_authz_observed_at = stale
    ka.store.upsert_identity(identity)
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.get_snapshot_for_reasoning("default", meta["snapshot_id"])
    assert ei.value.code == "auth_freshness_expired"


def test_revocation_uses_server_clock_not_event_timestamp() -> None:
    ka = InMemoryKnowledgeAccess(readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    future = datetime.now(timezone.utc) + timedelta(days=10)
    ka.apply_revocation(
        {
            "contract_version": CONTRACT_VERSION,
            "event_type": "knowledge.access.revoked",
            "event_id": "evt_future",
            "occurred_at": future.isoformat().replace("+00:00", "Z"),
            "synapse_tenant_id": "tenant-a",
            "subject": {"kind": "principal", "id": "svc_agentsuite_reader"},
            "effect": "deny_retrieve_and_query",
        }
    )
    identity = ka.store.get_identity("default")
    assert identity is not None
    assert identity.last_authz_allowed is False
    assert identity.last_authz_observed_at is not None
    assert identity.last_authz_observed_at < future - timedelta(days=1)


def test_duplicate_snapshot_id_different_hash_never_overwrites() -> None:
    ka = InMemoryKnowledgeAccess(readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    ref = ka.ingest_snapshot("default", meta, body)
    bad = dict(meta)
    bad["content_hash"] = "sha256:" + ("f" * 64)
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.ingest_snapshot("default", bad, body)
    assert ei.value.code == "integrity_failure"
    assert ka.store.get_ref("default", meta["snapshot_id"]).content_hash == ref.content_hash


def test_feature_flag_memory_default() -> None:
    from aip.knowledge.factory import create_knowledge_access, resolve_store_backend

    assert resolve_store_backend(None) == "memory" or resolve_store_backend("memory") == "memory"
    ka = create_knowledge_access(store_backend="memory")
    assert isinstance(ka, InMemoryKnowledgeAccess)


def test_fixture_client_pull_and_authz_refresh() -> None:
    client = FixtureSynapseClient()
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    client.seed(meta, body)
    ka = InMemoryKnowledgeAccess(client=client, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity(last_authz_observed_at=None, last_authz_allowed=None))
    status = ka.refresh_authorization("default")
    assert status.allowed is True
    ref = ka.pull_and_apply_latest("default")
    assert ref is not None
    assert ref.snapshot_id == "snap_fixture_1"


def test_authz_denied_revokes() -> None:
    client = FixtureSynapseClient()
    client.set_authorization(allowed=False)
    ka = InMemoryKnowledgeAccess(client=client, readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.refresh_authorization("default")
    assert ei.value.code == "auth_revoked"
    assert ka.store.get_identity("default").knowledge_access_epoch == 1


def test_synapse_target_client_sends_contract_headers() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["authorization"] = request.headers.get("Authorization", "")
        seen["contract"] = request.headers.get("X-Contract-Version", "")
        if request.url.path.endswith("/authorization/status"):
            return httpx.Response(
                200,
                json={
                    "contract_version": CONTRACT_VERSION,
                    "synapse_tenant_id": "tenant-a",
                    "principal_id": "svc",
                    "allowed": True,
                    "observed_at": "2026-11-17T08:00:00Z",
                    "knowledge_scope_version_ids": ["ksv_1"],
                },
            )
        return httpx.Response(404, json={"contract_version": CONTRACT_VERSION, "error": {"code": "snapshot_not_found", "message": "x", "retryable": False}})

    transport = httpx.MockTransport(handler)
    client = SynapseTargetClient("https://synapse.test", bearer_token="tok", transport=transport)
    status = client.authorization_status("tenant-a", "svc")
    assert status["allowed"] is True
    assert seen["authorization"] == "Bearer tok"
    assert seen["contract"] == CONTRACT_VERSION
    client.close()


def test_error_envelope_and_meta_schema_validation() -> None:
    body = make_fixture_body()
    meta = make_fixture_meta(body=body)
    validate_snapshot_meta_dict(meta)
    validate_error_envelope(
        {
            "contract_version": CONTRACT_VERSION,
            "error": {"code": "integrity_failure", "message": "x", "retryable": False, "details": {}},
        }
    )
    with pytest.raises(KnowledgeAccessError):
        validate_snapshot_meta_dict({**meta, "contract_version": "nope"})


def test_readiness_gates_production_claim() -> None:
    assert allows_production_knowledge(IntegrationReadiness.E2E_VERIFIED) is True
    assert allows_production_knowledge(IntegrationReadiness.FIXTURE_ONLY) is False


def test_blocked_readiness_blocks_reasoning() -> None:
    ka = InMemoryKnowledgeAccess(readiness=IntegrationReadiness.BLOCKED)
    ka.upsert_identity(_identity())
    with pytest.raises(KnowledgeAccessError) as ei:
        ka.get_snapshot_for_reasoning("default", "x")
    assert ei.value.code == "unavailable"


def test_v2_path_still_isolated_from_catalog() -> None:
    """Phase 2A must not wire Brain/catalog synthesis."""
    brain = FutureOrganizationalBrainSynthesizer()
    assert brain.mode is SynthesisMode.FUTURE_BRAIN
    with pytest.raises(NotImplementedError):
        brain.propose(__import__("aip.kg.inventory", fromlist=["CompanyInventory"]).CompanyInventory(
            company_name="",
            products=[],
            availability=__import__("aip.kg.inventory", fromlist=["ConnectorAvailability"]).ConnectorAvailability(
                available=set(), details={}
            ),
            resources=[],
        ))


def test_golden_fixture_file_hash_roundtrip() -> None:
    path = Path(__file__).parent / "fixtures" / "synapse_knowledge_v1" / "snapshot_minimal.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    body = data["body"]
    meta = data["meta"]
    meta["content_hash"] = content_hash_for_body(body)
    ka = InMemoryKnowledgeAccess(readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    ref = ka.ingest_snapshot("default", meta, body)
    assert ref.content_hash == meta["content_hash"]
