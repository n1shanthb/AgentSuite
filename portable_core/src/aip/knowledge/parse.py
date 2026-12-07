"""Parse wire dicts into domain types."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from aip.knowledge.schema_validate import (
    validate_authorization_status_dict,
    validate_revocation_event_dict,
    validate_snapshot_body_dict,
    validate_snapshot_meta_dict,
)
from aip.knowledge.types import (
    AuthorizationStatus,
    KnowledgeSnapshotMeta,
    RevocationEvent,
    SnapshotBody,
)


def _parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse_snapshot_meta(data: dict[str, Any]) -> KnowledgeSnapshotMeta:
    validate_snapshot_meta_dict(data)
    scopes = tuple(str(s) for s in data["knowledge_scope_version_ids"])
    return KnowledgeSnapshotMeta(
        contract_version=str(data["contract_version"]),
        snapshot_id=str(data["snapshot_id"]),
        sequence=int(data["sequence"]),
        created_at=_parse_dt(str(data["created_at"])),
        synapse_tenant_id=str(data["synapse_tenant_id"]),
        agentsuite_company_id_hint=data.get("agentsuite_company_id_hint"),
        ontology_version=str(data["ontology_version"]),
        schema_version=str(data["schema_version"]),
        fact_scope=str(data["fact_scope"]),
        acl_policy=str(data["acl_policy"]),
        export_principal_id=str(data["export_principal_id"]),
        knowledge_scope_version_ids=scopes,
        content_hash=str(data["content_hash"]),
        hash_alg=str(data["hash_alg"]),
        entity_count=int(data["entity_count"]),
        fact_count=int(data["fact_count"]),
        byte_size=int(data["byte_size"]),
        validation_passed=bool(data["validation_passed"]),
    )


def parse_snapshot_body(data: dict[str, Any]) -> SnapshotBody:
    validate_snapshot_body_dict(data)
    return SnapshotBody(
        entities=tuple(dict(e) for e in data["entities"]),
        facts=tuple(dict(f) for f in data["facts"]),
        reports=tuple(dict(r) for r in data["reports"]),
    )


def parse_authorization_status(data: dict[str, Any]) -> AuthorizationStatus:
    validate_authorization_status_dict(data)
    return AuthorizationStatus(
        contract_version=str(data["contract_version"]),
        synapse_tenant_id=str(data["synapse_tenant_id"]),
        principal_id=str(data["principal_id"]),
        allowed=bool(data["allowed"]),
        observed_at=_parse_dt(str(data["observed_at"])),
        knowledge_scope_version_ids=tuple(str(s) for s in data.get("knowledge_scope_version_ids") or []),
        deny_reason=data.get("deny_reason"),
    )


def parse_revocation_event(data: dict[str, Any]) -> RevocationEvent:
    validate_revocation_event_dict(data)
    subject = data["subject"]
    return RevocationEvent(
        contract_version=str(data["contract_version"]),
        event_type=str(data["event_type"]),
        event_id=str(data["event_id"]),
        occurred_at=_parse_dt(str(data["occurred_at"])),
        synapse_tenant_id=str(data["synapse_tenant_id"]),
        subject_kind=str(subject["kind"]),
        subject_id=str(subject["id"]),
        effect=str(data.get("effect") or "deny_retrieve_and_query"),
        invalidates_snapshots_before_sequence=data.get("invalidates_snapshots_before_sequence"),
    )
