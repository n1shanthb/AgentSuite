"""Idempotent snapshot receive/apply and projection build."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Protocol
from uuid import uuid4

from aip.knowledge.bounds import (
    DEFAULT_INLINE_JSONB_MAX_BYTES,
    assert_inline_body_allowed,
    assert_projection_payload_allowed,
)
from aip.knowledge.hashing import content_hash_for_body
from aip.knowledge.ordering import ordering_domain_from_meta
from aip.knowledge.store import InMemoryKnowledgeStore, SnapshotReceipt
from aip.knowledge.types import (
    KnowledgeAccessError,
    KnowledgeProjection,
    KnowledgeSnapshotMeta,
    KnowledgeSnapshotRef,
    ProjectionStatus,
    SnapshotBody,
    SnapshotCursor,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SupportsSnapshotApply(Protocol):
    def get_identity(self, company_id: str) -> Any: ...
    def find_receipt(self, company_id: str, snapshot_id: str, content_hash: str) -> Any: ...
    def get_ref(self, company_id: str, snapshot_id: str) -> KnowledgeSnapshotRef | None: ...
    def get_cursor(self, company_id: str, domain_key: str) -> SnapshotCursor | None: ...
    def save_snapshot(self, *, meta: KnowledgeSnapshotMeta, body: SnapshotBody, ref: KnowledgeSnapshotRef) -> None: ...
    def set_projection(self, projection: KnowledgeProjection) -> None: ...
    def set_cursor(self, cursor: SnapshotCursor) -> None: ...
    def add_receipt(self, receipt: SnapshotReceipt) -> None: ...
    def list_projections(self, company_id: str) -> list[KnowledgeProjection]: ...


def verify_integrity(meta: KnowledgeSnapshotMeta, body: SnapshotBody) -> str:
    computed = content_hash_for_body(body.to_dict())
    if computed != meta.content_hash:
        raise KnowledgeAccessError(
            "integrity_failure",
            f"content_hash mismatch: meta={meta.content_hash} computed={computed}",
            retryable=False,
            details={"snapshot_id": meta.snapshot_id},
        )
    return "verified"


def _require_positive_fresh_authz(identity: Any) -> None:
    """Validate authorization freshness and positive status before snapshot activation."""
    now = _utcnow()
    if identity.last_authz_allowed is False:
        raise KnowledgeAccessError(
            "auth_revoked",
            "last authorization observation denied access — refusing snapshot activation",
            retryable=False,
        )
    if identity.last_authz_observed_at is None or identity.last_authz_allowed is not True:
        raise KnowledgeAccessError(
            "auth_freshness_expired",
            "no successful authorization observation in bound — refusing snapshot activation",
            retryable=True,
        )
    age = (now - identity.last_authz_observed_at).total_seconds()
    if age > identity.authz_max_age_seconds:
        raise KnowledgeAccessError(
            "auth_freshness_expired",
            f"authorization observation age {age:.0f}s exceeds {identity.authz_max_age_seconds}s — refusing activation",
            retryable=True,
        )


def build_bounded_projection(
    *,
    company_id: str,
    meta: KnowledgeSnapshotMeta,
    body: SnapshotBody,
    domain_key: str,
    access_epoch: int,
    snapshot_ref_id: str = "",
    max_entities: int = 50_000,
    max_facts: int = 200_000,
    max_inline_bytes: int = DEFAULT_INLINE_JSONB_MAX_BYTES,
) -> KnowledgeProjection:
    if len(body.entities) > max_entities or len(body.facts) > max_facts:
        raise KnowledgeAccessError(
            "unavailable",
            "snapshot exceeds AgentSuite projection bounds",
            retryable=False,
            details={"max_entities": max_entities, "max_facts": max_facts},
        )
    entity_ids = tuple(str(e["uuid"]) for e in body.entities)
    fact_ids = tuple(str(f["uuid"]) for f in body.facts)
    payload = {
        "entity_ids": list(entity_ids),
        "fact_ids": list(fact_ids),
        "body": body.to_dict(),
    }
    assert_projection_payload_allowed(payload, max_bytes=max_inline_bytes)
    return KnowledgeProjection(
        agentsuite_company_id=company_id,
        snapshot_id=meta.snapshot_id,
        ordering_domain_key=domain_key,
        access_epoch=access_epoch,
        status=ProjectionStatus.ACTIVE,
        entity_ids=entity_ids,
        fact_ids=fact_ids,
        body=body,
        created_at=_utcnow(),
        snapshot_ref_id=snapshot_ref_id,
    )


def apply_snapshot(
    store: SupportsSnapshotApply,
    *,
    company_id: str,
    meta: KnowledgeSnapshotMeta,
    body: SnapshotBody,
    require_fresh_authz: bool = True,
    object_store_configured: bool = False,
    max_inline_bytes: int = DEFAULT_INLINE_JSONB_MAX_BYTES,
) -> KnowledgeSnapshotRef:
    """Durably receive + apply a snapshot idempotently within its ordering domain.

    For PostgresKnowledgeStore, prefer ``store.apply_snapshot_atomic`` (called by
    PostgresKnowledgeAccess) which wraps the same rules in one DB transaction.
    """
    # Postgres path
    apply_atomic = getattr(store, "apply_snapshot_atomic", None)
    if callable(apply_atomic):
        return apply_atomic(
            company_id=company_id,
            meta=meta,
            body=body,
            require_fresh_authz=require_fresh_authz,
        )

    identity = store.get_identity(company_id)
    if identity is None or identity.mapping_status != "active":
        raise KnowledgeAccessError("tenant_mismatch", "no active IdentityMap", retryable=False)
    if not identity.brain_read_authorized:
        raise KnowledgeAccessError("brain_read_denied", "brain_read_authorized is false", retryable=False)
    if meta.synapse_tenant_id != identity.synapse_tenant_id:
        raise KnowledgeAccessError(
            "tenant_mismatch",
            "snapshot tenant does not match IdentityMap",
            retryable=False,
            details={"expected": identity.synapse_tenant_id, "got": meta.synapse_tenant_id},
        )
    if not meta.validation_passed:
        raise KnowledgeAccessError("snapshot_not_found", "snapshot validation_passed is false", retryable=False)

    if require_fresh_authz:
        _require_positive_fresh_authz(identity)

    domain = ordering_domain_from_meta(meta)
    domain_key = domain.serialize()

    prior = store.find_receipt(company_id, meta.snapshot_id, meta.content_hash)
    if prior and prior.processing_state == "applied":
        existing = store.get_ref(company_id, meta.snapshot_id)
        if existing:
            return existing

    conflict = store.get_ref(company_id, meta.snapshot_id)
    if conflict and conflict.content_hash != meta.content_hash:
        store.add_receipt(
            SnapshotReceipt(
                agentsuite_company_id=company_id,
                snapshot_id=meta.snapshot_id,
                content_hash=meta.content_hash,
                ordering_domain_key=domain_key,
                processing_state="rejected",
                detail="same snapshot_id different content_hash",
            )
        )
        raise KnowledgeAccessError(
            "integrity_failure",
            "snapshot_id reused with different content_hash",
            retryable=False,
        )

    integrity = verify_integrity(meta, body)
    assert_inline_body_allowed(
        body.to_dict(),
        max_bytes=max_inline_bytes,
        object_store_configured=object_store_configured,
    )

    epoch_at_start = identity.knowledge_access_epoch
    snapshot_ref_id = conflict.snapshot_ref_id if conflict and conflict.snapshot_ref_id else str(uuid4())

    cursor = store.get_cursor(company_id, domain_key)
    if cursor and cursor.last_applied_sequence is not None and meta.sequence < cursor.last_applied_sequence:
        ref = KnowledgeSnapshotRef(
            agentsuite_company_id=company_id,
            snapshot_id=meta.snapshot_id,
            sequence=meta.sequence,
            content_hash=meta.content_hash,
            ordering_domain_key=domain_key,
            access_epoch_at_apply=epoch_at_start,
            received_at=_utcnow(),
            integrity=integrity,
            snapshot_ref_id=snapshot_ref_id,
        )
        store.save_snapshot(meta=meta, body=body, ref=ref)
        store.add_receipt(
            SnapshotReceipt(
                agentsuite_company_id=company_id,
                snapshot_id=meta.snapshot_id,
                content_hash=meta.content_hash,
                ordering_domain_key=domain_key,
                processing_state="applied",
                detail="older_than_cursor_stored_without_cursor_advance",
                snapshot_ref_id=snapshot_ref_id,
            )
        )
        return ref

    if cursor and cursor.last_applied_sequence == meta.sequence and cursor.last_applied_snapshot_id != meta.snapshot_id:
        raise KnowledgeAccessError(
            "ordering_domain_mismatch",
            "duplicate sequence with different snapshot_id in same ordering domain",
            retryable=False,
        )

    # Re-check authz + epoch immediately before activation commit.
    identity = store.get_identity(company_id)
    if identity is None:
        raise KnowledgeAccessError("tenant_mismatch", "IdentityMap disappeared", retryable=False)
    if require_fresh_authz:
        _require_positive_fresh_authz(identity)
    if identity.knowledge_access_epoch != epoch_at_start:
        raise KnowledgeAccessError(
            "auth_revoked",
            "knowledge_access_epoch changed before activation",
            retryable=True,
        )

    ref = KnowledgeSnapshotRef(
        agentsuite_company_id=company_id,
        snapshot_id=meta.snapshot_id,
        sequence=meta.sequence,
        content_hash=meta.content_hash,
        ordering_domain_key=domain_key,
        access_epoch_at_apply=epoch_at_start,
        received_at=_utcnow(),
        integrity=integrity,
        snapshot_ref_id=snapshot_ref_id,
    )
    projection = build_bounded_projection(
        company_id=company_id,
        meta=meta,
        body=body,
        domain_key=domain_key,
        access_epoch=epoch_at_start,
        snapshot_ref_id=snapshot_ref_id,
        max_inline_bytes=max_inline_bytes,
    )
    store.save_snapshot(meta=meta, body=body, ref=ref)
    store.set_projection(projection)
    store.set_cursor(
        SnapshotCursor(
            agentsuite_company_id=company_id,
            ordering_domain_key=domain_key,
            last_applied_sequence=meta.sequence,
            last_applied_snapshot_id=meta.snapshot_id,
            last_applied_content_hash=meta.content_hash,
            last_applied_at=_utcnow(),
            last_applied_snapshot_ref_id=snapshot_ref_id,
        )
    )
    store.add_receipt(
        SnapshotReceipt(
            agentsuite_company_id=company_id,
            snapshot_id=meta.snapshot_id,
            content_hash=meta.content_hash,
            ordering_domain_key=domain_key,
            processing_state="applied",
            snapshot_ref_id=snapshot_ref_id,
        )
    )
    return ref


def revoke_company_projections(store: SupportsSnapshotApply, company_id: str) -> int:
    """Mark all projections revoked after epoch bump."""
    count = 0
    for proj in store.list_projections(company_id):
        if proj.status is ProjectionStatus.ACTIVE:
            store.set_projection(
                KnowledgeProjection(
                    agentsuite_company_id=proj.agentsuite_company_id,
                    snapshot_id=proj.snapshot_id,
                    ordering_domain_key=proj.ordering_domain_key,
                    access_epoch=proj.access_epoch,
                    status=ProjectionStatus.REVOKED,
                    entity_ids=proj.entity_ids,
                    fact_ids=proj.fact_ids,
                    body=proj.body,
                    created_at=proj.created_at,
                    snapshot_ref_id=proj.snapshot_ref_id,
                )
            )
            count += 1
    return count
