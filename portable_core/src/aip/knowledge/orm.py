"""ORM models for Phase 2A knowledge-plane tables (Alembic-managed)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from aip.db.orm import Base, _utcnow

INLINE_JSONB_MAX_BYTES = 8 * 1024 * 1024


class KnowledgeIdentityRow(Base):
    __tablename__ = "knowledge_identities"
    __table_args__ = (
        # Initial release: one AgentSuite company per Synapse tenant (active or not).
        UniqueConstraint("synapse_tenant_id", name="uq_knowledge_identities_tenant"),
        CheckConstraint("knowledge_access_epoch >= 0", name="ck_knowledge_identities_epoch_nonneg"),
        Index("ix_knowledge_identities_company", "company_id"),
    )

    company_id: Mapped[str] = mapped_column(String(64), ForeignKey("companies.id"), primary_key=True)
    synapse_tenant_id: Mapped[str] = mapped_column(String(128), nullable=False)
    knowledge_access_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    last_authz_allowed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_authz_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_authz_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    mapping_status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    brain_read_authorized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    export_principal_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    authz_max_age_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=300)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class KnowledgeSnapshotRow(Base):
    __tablename__ = "knowledge_snapshots"
    __table_args__ = (
        UniqueConstraint("company_id", "snapshot_id", name="uq_knowledge_snapshots_company_snapshot"),
        UniqueConstraint("company_id", "snapshot_ref_id", name="uq_knowledge_snapshots_company_ref"),
        CheckConstraint(
            f"(body_json IS NULL) OR (octet_length(body_json::text) <= {INLINE_JSONB_MAX_BYTES})",
            name="ck_knowledge_snapshots_body_size",
        ),
        CheckConstraint(
            "(body_json IS NOT NULL) OR (body_object_uri IS NOT NULL)",
            name="ck_knowledge_snapshots_body_present",
        ),
        Index("ix_knowledge_snapshots_company_received", "company_id", "received_at"),
        Index("ix_knowledge_snapshots_domain_seq", "company_id", "ordering_domain_key", "sequence"),
    )

    snapshot_ref_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[str] = mapped_column(String(64), ForeignKey("companies.id"), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(128), nullable=False)
    synapse_tenant_id: Mapped[str] = mapped_column(String(128), nullable=False)
    body_hash: Mapped[str] = mapped_column(String(96), nullable=False)  # sha256:<64 hex>
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    producer: Mapped[str] = mapped_column(String(128), nullable=False, default="synapse")
    produced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    ordering_domain_key: Mapped[str] = mapped_column(Text, nullable=False)
    body_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    body_object_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    body_byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    compression: Mapped[str] = mapped_column(String(32), nullable=False, default="none")
    knowledge_access_epoch: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    meta_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="received")


class KnowledgeReceiptRow(Base):
    __tablename__ = "knowledge_receipts"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "snapshot_id", "body_hash", name="uq_knowledge_receipts_idempotent"
        ),
    )

    receipt_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[str] = mapped_column(String(64), ForeignKey("companies.id"), nullable=False)
    snapshot_ref_id: Mapped[Any] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_snapshots.snapshot_ref_id"), nullable=False, unique=True
    )
    snapshot_id: Mapped[str] = mapped_column(String(128), nullable=False)
    body_hash: Mapped[str] = mapped_column(String(96), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    ordering_domain_key: Mapped[str] = mapped_column(Text, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class KnowledgeApplyRow(Base):
    __tablename__ = "knowledge_applies"
    __table_args__ = (
        UniqueConstraint("company_id", "snapshot_id", "body_hash", name="uq_knowledge_applies_idempotent"),
        ForeignKeyConstraint(
            ["snapshot_ref_id"],
            ["knowledge_snapshots.snapshot_ref_id"],
            name="fk_knowledge_applies_snapshot_ref",
        ),
    )

    apply_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[str] = mapped_column(String(64), ForeignKey("companies.id"), nullable=False)
    snapshot_ref_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(128), nullable=False)
    body_hash: Mapped[str] = mapped_column(String(96), nullable=False)
    knowledge_access_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class KnowledgeCursorRow(Base):
    __tablename__ = "knowledge_cursors"
    __table_args__ = (
        ForeignKeyConstraint(
            ["last_applied_snapshot_ref_id"],
            ["knowledge_snapshots.snapshot_ref_id"],
            name="fk_knowledge_cursors_snapshot_ref",
        ),
        CheckConstraint(
            "(last_applied_sequence IS NULL AND last_applied_snapshot_ref_id IS NULL) OR "
            "(last_applied_sequence IS NOT NULL AND last_applied_snapshot_ref_id IS NOT NULL)",
            name="ck_knowledge_cursors_seq_ref_pair",
        ),
        Index("ix_knowledge_cursors_company", "company_id"),
    )

    company_id: Mapped[str] = mapped_column(String(64), ForeignKey("companies.id"), primary_key=True)
    ordering_domain_key: Mapped[str] = mapped_column(Text, primary_key=True)
    last_applied_snapshot_ref_id: Mapped[Any | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    last_applied_snapshot_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_applied_body_hash: Mapped[str | None] = mapped_column(String(96), nullable=True)
    last_applied_sequence: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class KnowledgeProjectionRow(Base):
    __tablename__ = "knowledge_projections"
    __table_args__ = (
        UniqueConstraint("company_id", "projection_name", name="uq_knowledge_projections_company_name"),
        CheckConstraint(
            f"octet_length(payload_json::text) <= {INLINE_JSONB_MAX_BYTES}",
            name="ck_knowledge_projections_payload_size",
        ),
        ForeignKeyConstraint(
            ["source_snapshot_ref_id"],
            ["knowledge_snapshots.snapshot_ref_id"],
            name="fk_knowledge_projections_snapshot_ref",
        ),
        Index("ix_knowledge_projections_company_status_epoch", "company_id", "status", "access_epoch"),
    )

    projection_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[str] = mapped_column(String(64), ForeignKey("companies.id"), nullable=False)
    projection_name: Mapped[str] = mapped_column(String(160), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    source_snapshot_ref_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_snapshot_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_body_hash: Mapped[str] = mapped_column(String(96), nullable=False)
    ordering_domain_key: Mapped[str] = mapped_column(Text, nullable=False)
    access_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class KnowledgeLeaseRow(Base):
    __tablename__ = "knowledge_leases"
    __table_args__ = (UniqueConstraint("company_id", "lease_name", name="uq_knowledge_leases_company_name"),)

    lease_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[str] = mapped_column(String(64), ForeignKey("companies.id"), nullable=False)
    lease_name: Mapped[str] = mapped_column(Text, nullable=False)
    owner_id: Mapped[str] = mapped_column(String(128), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)


class KnowledgeRevocationEventRow(Base):
    __tablename__ = "knowledge_revocation_events"
    __table_args__ = (
        UniqueConstraint(
            "issuer", "synapse_tenant_id", "event_id", name="uq_knowledge_revocation_replay"
        ),
        Index("ix_knowledge_revocation_company_at", "company_id", "recorded_at"),
    )

    event_pk: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[str] = mapped_column(String(64), ForeignKey("companies.id"), nullable=False)
    issuer: Mapped[str] = mapped_column(String(128), nullable=False, default="synapse")
    synapse_tenant_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    event_occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    previous_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    new_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    raw_event_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class KnowledgeDeadLetterRow(Base):
    __tablename__ = "knowledge_dead_letters"

    dead_letter_id: Mapped[Any] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    company_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("companies.id"), nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    payload_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    error_code: Mapped[str] = mapped_column(String(64), nullable=False)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
