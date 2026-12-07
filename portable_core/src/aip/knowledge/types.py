"""Domain types for KnowledgeAccess (Phase 2A)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

CONTRACT_VERSION = "agentsuite.synapse.knowledge.v1"
DEFAULT_AUTHZ_MAX_AGE_SECONDS = 300


class ProjectionStatus(str, Enum):
    ACTIVE = "active"
    REVOKED = "revoked"
    QUARANTINED = "quarantined"


class FreshnessClass(str, Enum):
    CURRENT = "current"
    STALE = "stale"
    REVOKED = "revoked"
    UNKNOWN = "unknown"


class SourceClass(str, Enum):
    SNAPSHOT_GROUNDING = "snapshot_grounding"
    LIVE_ENRICHMENT = "live_enrichment"


@dataclass(frozen=True)
class KnowledgeSnapshotMeta:
    snapshot_id: str
    sequence: int
    created_at: datetime
    synapse_tenant_id: str
    ontology_version: str
    schema_version: str
    fact_scope: str
    acl_policy: str
    export_principal_id: str
    knowledge_scope_version_ids: tuple[str, ...]
    content_hash: str
    hash_alg: str
    entity_count: int
    fact_count: int
    byte_size: int
    validation_passed: bool
    contract_version: str = CONTRACT_VERSION
    agentsuite_company_id_hint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "snapshot_id": self.snapshot_id,
            "sequence": self.sequence,
            "created_at": self.created_at.isoformat().replace("+00:00", "Z")
            if self.created_at.tzinfo
            else self.created_at.isoformat() + "Z",
            "synapse_tenant_id": self.synapse_tenant_id,
            "agentsuite_company_id_hint": self.agentsuite_company_id_hint,
            "ontology_version": self.ontology_version,
            "schema_version": self.schema_version,
            "fact_scope": self.fact_scope,
            "acl_policy": self.acl_policy,
            "export_principal_id": self.export_principal_id,
            "knowledge_scope_version_ids": list(self.knowledge_scope_version_ids),
            "content_hash": self.content_hash,
            "hash_alg": self.hash_alg,
            "entity_count": self.entity_count,
            "fact_count": self.fact_count,
            "byte_size": self.byte_size,
            "validation_passed": self.validation_passed,
        }


@dataclass(frozen=True)
class SnapshotBody:
    entities: tuple[dict[str, Any], ...]
    facts: tuple[dict[str, Any], ...]
    reports: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entities": [dict(e) for e in self.entities],
            "facts": [dict(f) for f in self.facts],
            "reports": [dict(r) for r in self.reports],
        }


@dataclass(frozen=True)
class KnowledgeSnapshotRef:
    agentsuite_company_id: str
    snapshot_id: str
    sequence: int
    content_hash: str
    ordering_domain_key: str
    access_epoch_at_apply: int
    received_at: datetime
    integrity: str  # verified | hash_mismatch | unsigned
    snapshot_ref_id: str = ""  # AgentSuite-internal opaque id (UUID string)


@dataclass(frozen=True)
class SnapshotCursor:
    agentsuite_company_id: str
    ordering_domain_key: str
    last_applied_sequence: int | None
    last_applied_snapshot_id: str | None
    last_applied_content_hash: str | None
    last_applied_at: datetime | None
    last_applied_snapshot_ref_id: str | None = None


@dataclass
class IdentityMapRecord:
    agentsuite_company_id: str
    synapse_tenant_id: str
    mapping_status: str  # active | disabled
    brain_read_authorized: bool
    knowledge_access_epoch: int = 0
    authz_max_age_seconds: int = DEFAULT_AUTHZ_MAX_AGE_SECONDS
    last_authz_observed_at: datetime | None = None
    last_authz_allowed: bool | None = None
    export_principal_id: str | None = None


@dataclass(frozen=True)
class AuthorizationStatus:
    synapse_tenant_id: str
    principal_id: str
    allowed: bool
    observed_at: datetime
    knowledge_scope_version_ids: tuple[str, ...]
    contract_version: str = CONTRACT_VERSION
    deny_reason: str | None = None


@dataclass(frozen=True)
class RevocationEvent:
    event_id: str
    occurred_at: datetime
    synapse_tenant_id: str
    subject_kind: str
    subject_id: str
    effect: str = "deny_retrieve_and_query"
    contract_version: str = CONTRACT_VERSION
    event_type: str = "knowledge.access.revoked"
    invalidates_snapshots_before_sequence: int | None = None


@dataclass(frozen=True)
class KnowledgeEvidenceRef:
    kind: str
    synapse_id: str
    snapshot_id: str
    content_hash: str | None
    source_class: SourceClass
    freshness_class: FreshnessClass
    access_epoch: int
    observed_at: datetime | None = None


@dataclass(frozen=True)
class KnowledgeProjection:
    agentsuite_company_id: str
    snapshot_id: str
    ordering_domain_key: str
    access_epoch: int
    status: ProjectionStatus
    entity_ids: tuple[str, ...]
    fact_ids: tuple[str, ...]
    body: SnapshotBody
    created_at: datetime
    snapshot_ref_id: str = ""


class KnowledgeAccessError(Exception):
    """Fail-closed knowledge access failure with machine code."""

    def __init__(self, code: str, message: str, *, retryable: bool = False, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details or {}

    def to_envelope(self) -> dict[str, Any]:
        return {
            "contract_version": CONTRACT_VERSION,
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": self.retryable,
                "details": self.details,
            },
        }
