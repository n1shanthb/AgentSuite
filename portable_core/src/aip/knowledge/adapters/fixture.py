"""Deterministic Synapse fixture adapter — tests only, never production knowledge."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from aip.knowledge.hashing import content_hash_for_body
from aip.knowledge.types import CONTRACT_VERSION, KnowledgeAccessError


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def make_fixture_body(
    *,
    entities: list[dict[str, Any]] | None = None,
    facts: list[dict[str, Any]] | None = None,
    reports: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "entities": entities
        or [
            {"uuid": "ent_a", "name": "RepoA"},
            {"uuid": "ent_b", "name": "RepoB"},
        ],
        "facts": facts
        or [
            {
                "uuid": "fact_1",
                "source_uuid": "ent_a",
                "target_uuid": "ent_b",
                "relation_type": "depends_on",
            }
        ],
        "reports": reports or [],
    }


def make_fixture_meta(
    *,
    snapshot_id: str = "snap_fixture_1",
    sequence: int = 1,
    tenant_id: str = "tenant-a",
    principal_id: str = "svc_agentsuite_reader",
    scopes: list[str] | None = None,
    fact_scope: str = "active",
    acl_policy: str = "strict",
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body = body or make_fixture_body()
    content_hash = content_hash_for_body(body)
    return {
        "contract_version": CONTRACT_VERSION,
        "snapshot_id": snapshot_id,
        "sequence": sequence,
        "created_at": "2026-11-17T08:00:00Z",
        "synapse_tenant_id": tenant_id,
        "agentsuite_company_id_hint": "default",
        "ontology_version": "onto-2026.11.1",
        "schema_version": "snapshot_body.v1",
        "fact_scope": fact_scope,
        "acl_policy": acl_policy,
        "export_principal_id": principal_id,
        "knowledge_scope_version_ids": scopes or ["ksv_1"],
        "content_hash": content_hash,
        "hash_alg": "sha256",
        "entity_count": len(body["entities"]),
        "fact_count": len(body["facts"]),
        "byte_size": 100,
        "validation_passed": True,
    }


class FixtureSynapseClient:
    """In-process fake implementing SynapseKnowledgeClient for CDC/unit tests."""

    def __init__(self) -> None:
        self._snapshots: dict[str, tuple[dict, dict]] = {}  # snapshot_id -> (meta, body)
        self._authz_allowed = True
        self._authz_scopes: list[str] = ["ksv_1"]

    def seed(self, meta: dict[str, Any], body: dict[str, Any]) -> None:
        self._snapshots[str(meta["snapshot_id"])] = (deepcopy(meta), deepcopy(body))

    def set_authorization(self, *, allowed: bool, scopes: list[str] | None = None) -> None:
        self._authz_allowed = allowed
        if scopes is not None:
            self._authz_scopes = list(scopes)

    def list_snapshots(self, tenant_id: str, *, after_sequence: int | None = None) -> list[dict]:
        items = []
        for meta, _ in self._snapshots.values():
            if meta["synapse_tenant_id"] != tenant_id:
                continue
            if after_sequence is not None and int(meta["sequence"]) <= after_sequence:
                continue
            items.append(deepcopy(meta))
        return sorted(items, key=lambda m: int(m["sequence"]))

    def get_snapshot(self, tenant_id: str, snapshot_id: str) -> tuple[dict, dict]:
        pair = self._snapshots.get(snapshot_id)
        if pair is None or pair[0]["synapse_tenant_id"] != tenant_id:
            raise KnowledgeAccessError("snapshot_not_found", f"unknown snapshot {snapshot_id}", retryable=False)
        return deepcopy(pair[0]), deepcopy(pair[1])

    def authorization_status(self, tenant_id: str, principal_id: str) -> dict:
        return {
            "contract_version": CONTRACT_VERSION,
            "synapse_tenant_id": tenant_id,
            "principal_id": principal_id,
            "allowed": self._authz_allowed,
            "observed_at": _utcnow_iso(),
            "knowledge_scope_version_ids": list(self._authz_scopes),
            "deny_reason": None if self._authz_allowed else "fixture_denied",
        }
