"""PostgreSQL-backed KnowledgeStore with transactional receive/apply and epoch fencing."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from aip.knowledge.bounds import (
    DEFAULT_INLINE_JSONB_MAX_BYTES,
    assert_inline_body_allowed,
    assert_projection_payload_allowed,
)
from aip.knowledge.hashing import content_hash_for_body
from aip.knowledge.orm import (
    KnowledgeApplyRow,
    KnowledgeCursorRow,
    KnowledgeDeadLetterRow,
    KnowledgeIdentityRow,
    KnowledgeLeaseRow,
    KnowledgeProjectionRow,
    KnowledgeReceiptRow,
    KnowledgeRevocationEventRow,
    KnowledgeSnapshotRow,
)
from aip.knowledge.ordering import ordering_domain_from_meta
from aip.knowledge.store import SnapshotReceipt
from aip.knowledge.types import (
    IdentityMapRecord,
    KnowledgeAccessError,
    KnowledgeProjection,
    KnowledgeSnapshotMeta,
    KnowledgeSnapshotRef,
    ProjectionStatus,
    RevocationEvent,
    SnapshotBody,
    SnapshotCursor,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _db_now(session: Session) -> datetime:
    """Trusted PostgreSQL transaction time (not client wall clock)."""
    value = session.scalar(select(func.now()))
    assert value is not None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _lease_name_for_domain(company_id: str, domain_key: str) -> str:
    digest = hashlib.sha256(f"{company_id}|{domain_key}".encode("utf-8")).hexdigest()
    return f"snap-apply:{digest}"


def _clamp_observed_at(observed_at: datetime, *, now: datetime | None = None) -> datetime:
    """Never let untrusted/event timestamps extend freshness into the future."""
    now = now or _utcnow()
    if observed_at.tzinfo is None:
        observed_at = observed_at.replace(tzinfo=timezone.utc)
    if observed_at > now:
        return now
    return observed_at


def _identity_from_row(row: KnowledgeIdentityRow) -> IdentityMapRecord:
    return IdentityMapRecord(
        agentsuite_company_id=row.company_id,
        synapse_tenant_id=row.synapse_tenant_id,
        mapping_status=row.mapping_status,
        brain_read_authorized=row.brain_read_authorized,
        knowledge_access_epoch=int(row.knowledge_access_epoch),
        authz_max_age_seconds=int(row.authz_max_age_seconds),
        last_authz_observed_at=row.last_authz_observed_at,
        last_authz_allowed=row.last_authz_allowed,
        export_principal_id=row.export_principal_id,
    )


def _meta_from_row(row: KnowledgeSnapshotRow) -> KnowledgeSnapshotMeta:
    meta = dict(row.meta_json or {})
    return KnowledgeSnapshotMeta(
        snapshot_id=row.snapshot_id,
        sequence=int(row.sequence),
        created_at=row.produced_at,
        synapse_tenant_id=row.synapse_tenant_id,
        ontology_version=str(meta.get("ontology_version", "")),
        schema_version=row.schema_version,
        fact_scope=str(meta.get("fact_scope", "")),
        acl_policy=str(meta.get("acl_policy", "")),
        export_principal_id=str(meta.get("export_principal_id", "")),
        knowledge_scope_version_ids=tuple(meta.get("knowledge_scope_version_ids") or ()),
        content_hash=row.body_hash,
        hash_alg=str(meta.get("hash_alg", "sha256")),
        entity_count=int(meta.get("entity_count", 0)),
        fact_count=int(meta.get("fact_count", 0)),
        byte_size=int(row.body_byte_size),
        validation_passed=bool(meta.get("validation_passed", True)),
        contract_version=str(meta.get("contract_version", "agentsuite.synapse.knowledge.v1")),
        agentsuite_company_id_hint=meta.get("agentsuite_company_id_hint"),
    )


def _body_from_row(row: KnowledgeSnapshotRow) -> SnapshotBody | None:
    if row.body_json is None:
        return None
    raw = row.body_json
    return SnapshotBody(
        entities=tuple(raw.get("entities") or ()),
        facts=tuple(raw.get("facts") or ()),
        reports=tuple(raw.get("reports") or ()),
    )


def _ref_from_row(row: KnowledgeSnapshotRow) -> KnowledgeSnapshotRef:
    return KnowledgeSnapshotRef(
        agentsuite_company_id=row.company_id,
        snapshot_id=row.snapshot_id,
        sequence=int(row.sequence),
        content_hash=row.body_hash,
        ordering_domain_key=row.ordering_domain_key,
        access_epoch_at_apply=int(row.knowledge_access_epoch or 0),
        received_at=row.received_at,
        integrity="verified",
        snapshot_ref_id=str(row.snapshot_ref_id),
    )


def _projection_from_row(row: KnowledgeProjectionRow) -> KnowledgeProjection:
    payload = row.payload_json or {}
    body_raw = payload.get("body") or {}
    body = SnapshotBody(
        entities=tuple(body_raw.get("entities") or ()),
        facts=tuple(body_raw.get("facts") or ()),
        reports=tuple(body_raw.get("reports") or ()),
    )
    return KnowledgeProjection(
        agentsuite_company_id=row.company_id,
        snapshot_id=row.source_snapshot_id,
        ordering_domain_key=row.ordering_domain_key,
        access_epoch=int(row.access_epoch),
        status=ProjectionStatus(row.status),
        entity_ids=tuple(payload.get("entity_ids") or ()),
        fact_ids=tuple(payload.get("fact_ids") or ()),
        body=body,
        created_at=row.updated_at,
        snapshot_ref_id=str(row.source_snapshot_ref_id),
    )


class PostgresKnowledgeStore:
    """Durable KnowledgeStore — AgentSuite ops SoT for snapshots/authz/cursors."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        inline_jsonb_max_bytes: int = DEFAULT_INLINE_JSONB_MAX_BYTES,
        object_store_configured: bool = False,
        lease_ttl_seconds: int = 120,
    ) -> None:
        self._session_factory = session_factory
        self.inline_jsonb_max_bytes = inline_jsonb_max_bytes
        self.object_store_configured = object_store_configured
        self.lease_ttl_seconds = lease_ttl_seconds

    def session(self) -> Session:
        return self._session_factory()

    # --- identity / authz -------------------------------------------------

    def upsert_identity(self, record: IdentityMapRecord) -> None:
        with self._session_factory() as session:
            row = session.get(KnowledgeIdentityRow, record.agentsuite_company_id)
            if row is None:
                row = KnowledgeIdentityRow(company_id=record.agentsuite_company_id)
                session.add(row)
            row.synapse_tenant_id = record.synapse_tenant_id
            row.knowledge_access_epoch = record.knowledge_access_epoch
            row.last_authz_allowed = record.last_authz_allowed
            row.last_authz_observed_at = record.last_authz_observed_at
            row.mapping_status = record.mapping_status
            row.brain_read_authorized = record.brain_read_authorized
            row.export_principal_id = record.export_principal_id
            row.authz_max_age_seconds = record.authz_max_age_seconds
            row.updated_at = _utcnow()
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise KnowledgeAccessError(
                    "tenant_mismatch",
                    "synapse_tenant_id already mapped to another company",
                    retryable=False,
                    details={"error": str(exc.orig) if getattr(exc, "orig", None) else str(exc)},
                ) from exc

    def get_identity(self, company_id: str) -> IdentityMapRecord | None:
        with self._session_factory() as session:
            row = session.get(KnowledgeIdentityRow, company_id)
            return _identity_from_row(row) if row else None

    def find_company_for_tenant(self, tenant_id: str) -> IdentityMapRecord | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(KnowledgeIdentityRow).where(
                    KnowledgeIdentityRow.synapse_tenant_id == tenant_id,
                    KnowledgeIdentityRow.mapping_status == "active",
                )
            )
            return _identity_from_row(row) if row else None

    def refresh_authz_fields(
        self,
        company_id: str,
        *,
        allowed: bool,
        observed_at: datetime,
        reason: str | None = None,
        bump_epoch: bool = False,
    ) -> IdentityMapRecord:
        with self._session_factory() as session:
            row = session.execute(
                select(KnowledgeIdentityRow)
                .where(KnowledgeIdentityRow.company_id == company_id)
                .with_for_update()
            ).scalar_one()
            now = _db_now(session)
            observed = _clamp_observed_at(observed_at, now=now)
            row.last_authz_allowed = allowed
            row.last_authz_observed_at = observed
            row.last_authz_reason = reason
            if bump_epoch or not allowed:
                row.knowledge_access_epoch = int(row.knowledge_access_epoch) + 1
                self._revoke_projections_tx(session, company_id)
            row.updated_at = now
            session.commit()
            session.refresh(row)
            return _identity_from_row(row)

    def apply_revocation(self, event: RevocationEvent, *, issuer: str = "synapse") -> int:
        """Persist revocation with server-clock freshness; replay-safe."""
        with self._session_factory() as session:
            identity = session.scalar(
                select(KnowledgeIdentityRow)
                .where(
                    KnowledgeIdentityRow.synapse_tenant_id == event.synapse_tenant_id,
                    KnowledgeIdentityRow.mapping_status == "active",
                )
                .with_for_update()
            )
            if identity is None:
                raise KnowledgeAccessError("tenant_mismatch", "no company for revocation tenant", retryable=False)

            existing = session.scalar(
                select(KnowledgeRevocationEventRow).where(
                    KnowledgeRevocationEventRow.issuer == issuer,
                    KnowledgeRevocationEventRow.synapse_tenant_id == event.synapse_tenant_id,
                    KnowledgeRevocationEventRow.event_id == event.event_id,
                )
            )
            if existing is not None:
                return 0

            now = _db_now(session)
            previous = int(identity.knowledge_access_epoch)
            identity.knowledge_access_epoch = previous + 1
            identity.last_authz_allowed = False
            # DB server clock only — do not extend freshness from event.occurred_at.
            identity.last_authz_observed_at = now
            identity.last_authz_reason = f"revoked:{event.event_id}"
            identity.updated_at = now

            session.add(
                KnowledgeRevocationEventRow(
                    company_id=identity.company_id,
                    issuer=issuer,
                    synapse_tenant_id=event.synapse_tenant_id,
                    event_id=event.event_id,
                    event_type=event.event_type,
                    event_occurred_at=event.occurred_at,
                    recorded_at=now,
                    reason=event.effect,
                    previous_epoch=previous,
                    new_epoch=previous + 1,
                    raw_event_json={
                        "event_id": event.event_id,
                        "occurred_at": event.occurred_at.isoformat(),
                        "subject_kind": event.subject_kind,
                        "subject_id": event.subject_id,
                    },
                )
            )
            count = self._revoke_projections_tx(session, identity.company_id)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                return 0
            return count

    def _revoke_projections_tx(self, session: Session, company_id: str) -> int:
        rows = session.scalars(
            select(KnowledgeProjectionRow).where(
                KnowledgeProjectionRow.company_id == company_id,
                KnowledgeProjectionRow.status == ProjectionStatus.ACTIVE.value,
            )
        ).all()
        for row in rows:
            row.status = ProjectionStatus.REVOKED.value
            row.updated_at = _utcnow()
        return len(rows)

    # --- snapshot receive / apply ----------------------------------------

    def apply_snapshot_atomic(
        self,
        *,
        company_id: str,
        meta: KnowledgeSnapshotMeta,
        body: SnapshotBody,
        require_fresh_authz: bool = True,
    ) -> KnowledgeSnapshotRef:
        """Receive + apply in one transaction with epoch fencing and authz gate."""
        body_dict = body.to_dict()
        computed = content_hash_for_body(body_dict)
        if computed != meta.content_hash:
            raise KnowledgeAccessError(
                "integrity_failure",
                f"content_hash mismatch: meta={meta.content_hash} computed={computed}",
                retryable=False,
                details={"snapshot_id": meta.snapshot_id},
            )
        byte_size = assert_inline_body_allowed(
            body_dict,
            max_bytes=self.inline_jsonb_max_bytes,
            object_store_configured=self.object_store_configured,
        )
        domain_key = ordering_domain_from_meta(meta).serialize()
        owner = f"apply:{uuid4()}"
        # Stable short lease key — domain serialization can exceed VARCHAR limits.
        lease_name = _lease_name_for_domain(company_id, domain_key)

        with self._session_factory() as session:
            identity = session.execute(
                select(KnowledgeIdentityRow)
                .where(KnowledgeIdentityRow.company_id == company_id)
                .with_for_update()
            ).scalar_one_or_none()
            if identity is None or identity.mapping_status != "active":
                raise KnowledgeAccessError("tenant_mismatch", "no active IdentityMap", retryable=False)
            if not identity.brain_read_authorized:
                raise KnowledgeAccessError("brain_read_denied", "brain_read_authorized is false", retryable=False)
            if meta.synapse_tenant_id != identity.synapse_tenant_id:
                raise KnowledgeAccessError(
                    "tenant_mismatch",
                    "snapshot tenant does not match IdentityMap",
                    retryable=False,
                )
            if not meta.validation_passed:
                raise KnowledgeAccessError("snapshot_not_found", "snapshot validation_passed is false", retryable=False)

            now = _db_now(session)
            if require_fresh_authz:
                self._ensure_authz_fresh_row(identity, now=now)

            epoch_at_start = int(identity.knowledge_access_epoch)
            self._acquire_lease_tx(session, company_id=company_id, lease_name=lease_name, owner_id=owner, now=now)

            existing = session.scalar(
                select(KnowledgeSnapshotRow).where(
                    KnowledgeSnapshotRow.company_id == company_id,
                    KnowledgeSnapshotRow.snapshot_id == meta.snapshot_id,
                )
            )
            if existing is not None:
                if existing.body_hash != meta.content_hash:
                    session.add(
                        KnowledgeDeadLetterRow(
                            company_id=company_id,
                            payload_json={"snapshot_id": meta.snapshot_id, "new_hash": meta.content_hash},
                            error_code="integrity_failure",
                            error_detail="snapshot_id reused with different content_hash",
                        )
                    )
                    session.commit()
                    raise KnowledgeAccessError(
                        "integrity_failure",
                        "snapshot_id reused with different content_hash",
                        retryable=False,
                    )
                applied = session.scalar(
                    select(KnowledgeApplyRow).where(
                        KnowledgeApplyRow.company_id == company_id,
                        KnowledgeApplyRow.snapshot_id == meta.snapshot_id,
                        KnowledgeApplyRow.body_hash == meta.content_hash,
                        KnowledgeApplyRow.status == "applied",
                    )
                )
                if applied is not None:
                    self._release_lease_tx(session, company_id, lease_name, owner)
                    session.commit()
                    return _ref_from_row(existing)

            cursor = session.execute(
                select(KnowledgeCursorRow)
                .where(
                    KnowledgeCursorRow.company_id == company_id,
                    KnowledgeCursorRow.ordering_domain_key == domain_key,
                )
                .with_for_update()
            ).scalar_one_or_none()

            if (
                cursor
                and cursor.last_applied_sequence is not None
                and cursor.last_applied_sequence == meta.sequence
                and cursor.last_applied_snapshot_id != meta.snapshot_id
            ):
                raise KnowledgeAccessError(
                    "ordering_domain_mismatch",
                    "duplicate sequence with different snapshot_id in same ordering domain",
                    retryable=False,
                )

            advance_cursor = True
            detail = None
            if cursor and cursor.last_applied_sequence is not None and meta.sequence < cursor.last_applied_sequence:
                advance_cursor = False
                detail = "older_than_cursor_stored_without_cursor_advance"

            if existing is None:
                snap_ref = uuid4()
                snap = KnowledgeSnapshotRow(
                    snapshot_ref_id=snap_ref,
                    company_id=company_id,
                    snapshot_id=meta.snapshot_id,
                    synapse_tenant_id=meta.synapse_tenant_id,
                    body_hash=meta.content_hash,
                    schema_version=meta.schema_version,
                    producer="synapse",
                    produced_at=meta.created_at,
                    sequence=meta.sequence,
                    ordering_domain_key=domain_key,
                    body_json=body_dict,
                    body_object_uri=None,
                    body_byte_size=byte_size,
                    compression="none",
                    knowledge_access_epoch=epoch_at_start,
                    meta_json=meta.to_dict(),
                    received_at=now,
                    status="received",
                )
                session.add(snap)
                session.flush()
            else:
                snap = existing
                snap_ref = snap.snapshot_ref_id
                snap.status = "received"

            prior_receipt = session.scalar(
                select(KnowledgeReceiptRow).where(
                    KnowledgeReceiptRow.company_id == company_id,
                    KnowledgeReceiptRow.snapshot_id == meta.snapshot_id,
                    KnowledgeReceiptRow.body_hash == meta.content_hash,
                )
            )
            if prior_receipt is None:
                session.add(
                    KnowledgeReceiptRow(
                        receipt_id=uuid4(),
                        company_id=company_id,
                        snapshot_ref_id=snap_ref,
                        snapshot_id=meta.snapshot_id,
                        body_hash=meta.content_hash,
                        schema_version=meta.schema_version,
                        ordering_domain_key=domain_key,
                        received_at=now,
                        status="received",
                        detail=detail,
                    )
                )
            else:
                prior_receipt.status = "received"
                prior_receipt.detail = detail

            # Epoch fence immediately before activation.
            session.refresh(identity)
            if int(identity.knowledge_access_epoch) != epoch_at_start:
                snap.status = "rejected"
                session.add(
                    KnowledgeApplyRow(
                        company_id=company_id,
                        snapshot_ref_id=snap_ref,
                        snapshot_id=meta.snapshot_id,
                        body_hash=meta.content_hash,
                        knowledge_access_epoch=epoch_at_start,
                        applied_at=now,
                        status="rejected",
                        rejection_reason="epoch_changed",
                    )
                )
                self._release_lease_tx(session, company_id, lease_name, owner)
                session.commit()
                raise KnowledgeAccessError(
                    "auth_revoked",
                    "knowledge_access_epoch changed before activation",
                    retryable=True,
                )

            if require_fresh_authz:
                self._ensure_authz_fresh_row(identity, now=_db_now(session))

            payload = {
                "entity_ids": [str(e["uuid"]) for e in body.entities],
                "fact_ids": [str(f["uuid"]) for f in body.facts],
                "body": body_dict,
            }
            assert_projection_payload_allowed(payload, max_bytes=self.inline_jsonb_max_bytes)
            projection_name = f"snap:{meta.snapshot_id}"
            existing_proj = session.scalar(
                select(KnowledgeProjectionRow).where(
                    KnowledgeProjectionRow.company_id == company_id,
                    KnowledgeProjectionRow.projection_name == projection_name,
                )
            )
            if existing_proj is None:
                session.add(
                    KnowledgeProjectionRow(
                        company_id=company_id,
                        projection_name=projection_name,
                        payload_json=payload,
                        source_snapshot_ref_id=snap_ref,
                        source_snapshot_id=meta.snapshot_id,
                        source_body_hash=meta.content_hash,
                        ordering_domain_key=domain_key,
                        access_epoch=epoch_at_start,
                        status=ProjectionStatus.ACTIVE.value if advance_cursor else ProjectionStatus.ACTIVE.value,
                        updated_at=now,
                    )
                )
            else:
                existing_proj.payload_json = payload
                existing_proj.source_snapshot_ref_id = snap_ref
                existing_proj.source_body_hash = meta.content_hash
                existing_proj.access_epoch = epoch_at_start
                existing_proj.status = ProjectionStatus.ACTIVE.value
                existing_proj.updated_at = now

            if advance_cursor:
                if cursor is None:
                    cursor = KnowledgeCursorRow(
                        company_id=company_id,
                        ordering_domain_key=domain_key,
                    )
                    session.add(cursor)
                cursor.last_applied_snapshot_ref_id = snap_ref
                cursor.last_applied_snapshot_id = meta.snapshot_id
                cursor.last_applied_body_hash = meta.content_hash
                cursor.last_applied_sequence = meta.sequence
                cursor.last_applied_at = now
                cursor.updated_at = now

            snap.status = "applied"
            snap.knowledge_access_epoch = epoch_at_start
            existing_apply = session.scalar(
                select(KnowledgeApplyRow).where(
                    KnowledgeApplyRow.company_id == company_id,
                    KnowledgeApplyRow.snapshot_id == meta.snapshot_id,
                    KnowledgeApplyRow.body_hash == meta.content_hash,
                )
            )
            if existing_apply is None:
                session.add(
                    KnowledgeApplyRow(
                        company_id=company_id,
                        snapshot_ref_id=snap_ref,
                        snapshot_id=meta.snapshot_id,
                        body_hash=meta.content_hash,
                        knowledge_access_epoch=epoch_at_start,
                        applied_at=now,
                        status="applied",
                        rejection_reason=detail,
                    )
                )
            else:
                existing_apply.status = "applied"
                existing_apply.knowledge_access_epoch = epoch_at_start
                existing_apply.applied_at = now
                existing_apply.rejection_reason = detail
            receipt_row = session.scalar(
                select(KnowledgeReceiptRow).where(
                    KnowledgeReceiptRow.company_id == company_id,
                    KnowledgeReceiptRow.snapshot_id == meta.snapshot_id,
                    KnowledgeReceiptRow.body_hash == meta.content_hash,
                )
            )
            if receipt_row is not None:
                receipt_row.status = "applied"
            # Final fence
            session.refresh(identity)
            if int(identity.knowledge_access_epoch) != epoch_at_start:
                session.rollback()
                raise KnowledgeAccessError(
                    "auth_revoked",
                    "knowledge_access_epoch changed at commit fence",
                    retryable=True,
                )

            self._release_lease_tx(session, company_id, lease_name, owner)
            session.commit()
            session.refresh(snap)
            return _ref_from_row(snap)

    def _ensure_authz_fresh_row(
        self, identity: KnowledgeIdentityRow, *, now: datetime | None = None
    ) -> None:
        now = now or _utcnow()
        if identity.last_authz_allowed is False:
            raise KnowledgeAccessError(
                "auth_revoked",
                "last authorization observation denied access",
                retryable=False,
            )
        if identity.last_authz_observed_at is None or identity.last_authz_allowed is not True:
            raise KnowledgeAccessError(
                "auth_freshness_expired",
                "no successful authorization observation in bound",
                retryable=True,
            )
        observed = identity.last_authz_observed_at
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=timezone.utc)
        age = (now - observed).total_seconds()
        if age > identity.authz_max_age_seconds:
            raise KnowledgeAccessError(
                "auth_freshness_expired",
                f"authorization observation age {age:.0f}s exceeds {identity.authz_max_age_seconds}s",
                retryable=True,
            )

    def _acquire_lease_tx(
        self,
        session: Session,
        *,
        company_id: str,
        lease_name: str,
        owner_id: str,
        now: datetime | None = None,
    ) -> None:
        now = now or _db_now(session)
        expires = now + timedelta(seconds=self.lease_ttl_seconds)
        row = session.scalar(
            select(KnowledgeLeaseRow)
            .where(
                KnowledgeLeaseRow.company_id == company_id,
                KnowledgeLeaseRow.lease_name == lease_name,
            )
            .with_for_update()
        )
        if row is None:
            session.add(
                KnowledgeLeaseRow(
                    company_id=company_id,
                    lease_name=lease_name,
                    owner_id=owner_id,
                    acquired_at=now,
                    expires_at=expires,
                    fencing_token=1,
                )
            )
            session.flush()
            return
        if row.expires_at > now and row.owner_id != owner_id:
            raise KnowledgeAccessError(
                "unavailable",
                "apply lease held by another worker",
                retryable=True,
                details={"lease_name": lease_name, "owner_id": row.owner_id},
            )
        row.owner_id = owner_id
        row.acquired_at = now
        row.expires_at = expires
        row.fencing_token = int(row.fencing_token) + 1
        session.flush()

    def _release_lease_tx(self, session: Session, company_id: str, lease_name: str, owner_id: str) -> None:
        row = session.scalar(
            select(KnowledgeLeaseRow).where(
                KnowledgeLeaseRow.company_id == company_id,
                KnowledgeLeaseRow.lease_name == lease_name,
                KnowledgeLeaseRow.owner_id == owner_id,
            )
        )
        if row is not None:
            row.expires_at = _db_now(session) - timedelta(seconds=1)

    def recover_expired_leases(self, *, company_id: str | None = None) -> int:
        """Crash recovery: expire leases past TTL so apply can retry."""
        with self._session_factory() as session:
            now = _db_now(session)
            q = select(KnowledgeLeaseRow).where(KnowledgeLeaseRow.expires_at > now)
            if company_id:
                q = q.where(KnowledgeLeaseRow.company_id == company_id)
            # Mark stale applying snapshots back to received when lease expired.
            snaps = session.scalars(
                select(KnowledgeSnapshotRow).where(KnowledgeSnapshotRow.status == "applying")
            ).all()
            recovered = 0
            for snap in snaps:
                lease = session.scalar(
                    select(KnowledgeLeaseRow).where(
                        KnowledgeLeaseRow.company_id == snap.company_id,
                        KnowledgeLeaseRow.lease_name
                        == _lease_name_for_domain(snap.company_id, snap.ordering_domain_key),
                    )
                )
                if lease is None or lease.expires_at <= now:
                    snap.status = "received"
                    recovered += 1
            session.execute(
                update(KnowledgeLeaseRow)
                .where(KnowledgeLeaseRow.expires_at <= now)
                .values(owner_id="expired")
            )
            session.commit()
            return recovered

    # --- reads ------------------------------------------------------------

    def get_ref(self, company_id: str, snapshot_id: str) -> KnowledgeSnapshotRef | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(KnowledgeSnapshotRow).where(
                    KnowledgeSnapshotRow.company_id == company_id,
                    KnowledgeSnapshotRow.snapshot_id == snapshot_id,
                )
            )
            return _ref_from_row(row) if row else None

    def get_meta(self, snapshot_id: str) -> KnowledgeSnapshotMeta | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(KnowledgeSnapshotRow).where(KnowledgeSnapshotRow.snapshot_id == snapshot_id).limit(1)
            )
            return _meta_from_row(row) if row else None

    def get_meta_for_company(self, company_id: str, snapshot_id: str) -> KnowledgeSnapshotMeta | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(KnowledgeSnapshotRow).where(
                    KnowledgeSnapshotRow.company_id == company_id,
                    KnowledgeSnapshotRow.snapshot_id == snapshot_id,
                )
            )
            return _meta_from_row(row) if row else None

    def get_body(self, snapshot_id: str) -> SnapshotBody | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(KnowledgeSnapshotRow).where(KnowledgeSnapshotRow.snapshot_id == snapshot_id).limit(1)
            )
            return _body_from_row(row) if row else None

    def get_body_for_company(self, company_id: str, snapshot_id: str) -> SnapshotBody | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(KnowledgeSnapshotRow).where(
                    KnowledgeSnapshotRow.company_id == company_id,
                    KnowledgeSnapshotRow.snapshot_id == snapshot_id,
                )
            )
            return _body_from_row(row) if row else None

    def get_cursor(self, company_id: str, domain_key: str) -> SnapshotCursor | None:
        with self._session_factory() as session:
            row = session.get(KnowledgeCursorRow, {"company_id": company_id, "ordering_domain_key": domain_key})
            if row is None:
                return None
            return SnapshotCursor(
                agentsuite_company_id=row.company_id,
                ordering_domain_key=row.ordering_domain_key,
                last_applied_sequence=int(row.last_applied_sequence) if row.last_applied_sequence is not None else None,
                last_applied_snapshot_id=row.last_applied_snapshot_id,
                last_applied_content_hash=row.last_applied_body_hash,
                last_applied_at=row.last_applied_at,
                last_applied_snapshot_ref_id=str(row.last_applied_snapshot_ref_id)
                if row.last_applied_snapshot_ref_id
                else None,
            )

    def get_projection(self, company_id: str, snapshot_id: str) -> KnowledgeProjection | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(KnowledgeProjectionRow).where(
                    KnowledgeProjectionRow.company_id == company_id,
                    KnowledgeProjectionRow.source_snapshot_id == snapshot_id,
                )
            )
            return _projection_from_row(row) if row else None

    def list_projections(self, company_id: str) -> list[KnowledgeProjection]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(KnowledgeProjectionRow).where(KnowledgeProjectionRow.company_id == company_id)
            ).all()
            return [_projection_from_row(r) for r in rows]

    def find_receipt(self, company_id: str, snapshot_id: str, content_hash: str) -> SnapshotReceipt | None:
        with self._session_factory() as session:
            row = session.scalar(
                select(KnowledgeReceiptRow)
                .where(
                    KnowledgeReceiptRow.company_id == company_id,
                    KnowledgeReceiptRow.snapshot_id == snapshot_id,
                    KnowledgeReceiptRow.body_hash == content_hash,
                )
                .order_by(KnowledgeReceiptRow.received_at.desc())
            )
            if row is None:
                return None
            return SnapshotReceipt(
                agentsuite_company_id=row.company_id,
                snapshot_id=row.snapshot_id,
                content_hash=row.body_hash,
                ordering_domain_key=row.ordering_domain_key,
                processing_state="applied" if row.status in ("received", "applied") else row.status,
                detail=row.detail or "",
                created_at=row.received_at,
            )

    def assert_cursor_domain_invariant(self, company_id: str, domain_key: str, snapshot_ref_id: str) -> None:
        """Defensive check used by tests / recovery — also enforced by DB trigger."""
        with self._session_factory() as session:
            snap = session.get(KnowledgeSnapshotRow, UUID(snapshot_ref_id))
            if snap is None:
                raise KnowledgeAccessError("snapshot_not_found", "snapshot_ref missing", retryable=False)
            if snap.company_id != company_id or snap.ordering_domain_key != domain_key:
                raise KnowledgeAccessError(
                    "ordering_domain_mismatch",
                    "cursor cannot reference snapshot from another company or domain",
                    retryable=False,
                )
