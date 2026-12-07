"""Phase 2A — AgentSuite KnowledgeAccess foundation.

Consumes the target Synapse contract ``agentsuite.synapse.knowledge.v1``.
Does **not** implement Organizational Brain, workflow IR, or agent synthesis.
Does **not** introduce a second organizational KG engine.

Fixture adapters are for tests only — never production knowledge.
"""

from __future__ import annotations

from aip.knowledge.access import InMemoryKnowledgeAccess, KnowledgeAccess, PostgresKnowledgeAccess
from aip.knowledge.factory import create_knowledge_access
from aip.knowledge.hashing import canonical_snapshot_body, content_hash_for_body
from aip.knowledge.ordering import OrderingDomainKey, ordering_domain_from_meta
from aip.knowledge.readiness import IntegrationReadiness
from aip.knowledge.types import (
    CONTRACT_VERSION,
    AuthorizationStatus,
    IdentityMapRecord,
    KnowledgeAccessError,
    KnowledgeEvidenceRef,
    KnowledgeSnapshotMeta,
    KnowledgeSnapshotRef,
    ProjectionStatus,
    RevocationEvent,
    SnapshotBody,
    SnapshotCursor,
)

__all__ = [
    "CONTRACT_VERSION",
    "AuthorizationStatus",
    "IdentityMapRecord",
    "InMemoryKnowledgeAccess",
    "IntegrationReadiness",
    "KnowledgeAccess",
    "KnowledgeAccessError",
    "KnowledgeEvidenceRef",
    "KnowledgeSnapshotMeta",
    "KnowledgeSnapshotRef",
    "OrderingDomainKey",
    "PostgresKnowledgeAccess",
    "ProjectionStatus",
    "RevocationEvent",
    "SnapshotBody",
    "SnapshotCursor",
    "canonical_snapshot_body",
    "content_hash_for_body",
    "create_knowledge_access",
    "ordering_domain_from_meta",
]
