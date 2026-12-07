"""In-memory durable store for Phase 2A (default when KNOWLEDGE_STORE=memory)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from aip.knowledge.types import (
    IdentityMapRecord,
    KnowledgeProjection,
    KnowledgeSnapshotMeta,
    KnowledgeSnapshotRef,
    SnapshotBody,
    SnapshotCursor,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class SnapshotReceipt:
    agentsuite_company_id: str
    snapshot_id: str
    content_hash: str
    ordering_domain_key: str
    processing_state: str  # received | applied | rejected
    detail: str = ""
    created_at: datetime = field(default_factory=_utcnow)
    snapshot_ref_id: str = ""


class InMemoryKnowledgeStore:
    """Process-local durable semantics for tests and emergency memory mode.

    Authorization decisions that must survive memory rollback should be written
    through a durable authz backend (see ``factory.create_knowledge_access``).
    """

    def __init__(self) -> None:
        self.identity_maps: dict[str, IdentityMapRecord] = {}
        self.snapshot_meta: dict[str, KnowledgeSnapshotMeta] = {}
        self.snapshot_bodies: dict[str, SnapshotBody] = {}
        self.refs: dict[tuple[str, str], KnowledgeSnapshotRef] = {}
        self.cursors: dict[tuple[str, str], SnapshotCursor] = {}
        self.projections: dict[tuple[str, str], KnowledgeProjection] = {}
        self.receipts: list[SnapshotReceipt] = []
        self.processed_event_ids: set[str] = set()
        self.revocation_events: list[dict[str, Any]] = []

    def upsert_identity(self, record: IdentityMapRecord) -> None:
        self.identity_maps[record.agentsuite_company_id] = record

    def get_identity(self, company_id: str) -> IdentityMapRecord | None:
        return self.identity_maps.get(company_id)

    def find_company_for_tenant(self, tenant_id: str) -> IdentityMapRecord | None:
        for rec in self.identity_maps.values():
            if rec.synapse_tenant_id == tenant_id and rec.mapping_status == "active":
                return rec
        return None

    def save_snapshot(
        self,
        *,
        meta: KnowledgeSnapshotMeta,
        body: SnapshotBody,
        ref: KnowledgeSnapshotRef,
    ) -> None:
        self.snapshot_meta[meta.snapshot_id] = meta
        self.snapshot_bodies[meta.snapshot_id] = body
        self.refs[(ref.agentsuite_company_id, meta.snapshot_id)] = ref

    def get_ref(self, company_id: str, snapshot_id: str) -> KnowledgeSnapshotRef | None:
        return self.refs.get((company_id, snapshot_id))

    def get_meta(self, snapshot_id: str) -> KnowledgeSnapshotMeta | None:
        return self.snapshot_meta.get(snapshot_id)

    def get_body(self, snapshot_id: str) -> SnapshotBody | None:
        return self.snapshot_bodies.get(snapshot_id)

    def get_cursor(self, company_id: str, domain_key: str) -> SnapshotCursor | None:
        return self.cursors.get((company_id, domain_key))

    def set_cursor(self, cursor: SnapshotCursor) -> None:
        # Prevent cross-company / cross-domain cursor references.
        if cursor.last_applied_snapshot_ref_id:
            for ref in self.refs.values():
                if ref.snapshot_ref_id == cursor.last_applied_snapshot_ref_id:
                    if ref.agentsuite_company_id != cursor.agentsuite_company_id:
                        raise ValueError("cursor company mismatch vs snapshot_ref")
                    if ref.ordering_domain_key != cursor.ordering_domain_key:
                        raise ValueError("cursor ordering_domain mismatch vs snapshot_ref")
                    break
        self.cursors[(cursor.agentsuite_company_id, cursor.ordering_domain_key)] = cursor

    def set_projection(self, projection: KnowledgeProjection) -> None:
        self.projections[(projection.agentsuite_company_id, projection.snapshot_id)] = projection

    def get_projection(self, company_id: str, snapshot_id: str) -> KnowledgeProjection | None:
        return self.projections.get((company_id, snapshot_id))

    def list_projections(self, company_id: str) -> list[KnowledgeProjection]:
        return [p for (c, _), p in self.projections.items() if c == company_id]

    def add_receipt(self, receipt: SnapshotReceipt) -> None:
        self.receipts.append(receipt)

    def find_receipt(self, company_id: str, snapshot_id: str, content_hash: str) -> SnapshotReceipt | None:
        for r in reversed(self.receipts):
            if (
                r.agentsuite_company_id == company_id
                and r.snapshot_id == snapshot_id
                and r.content_hash == content_hash
            ):
                return r
        return None
