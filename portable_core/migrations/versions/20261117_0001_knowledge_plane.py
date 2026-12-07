"""Additive knowledge-plane tables for Phase 2A PostgresKnowledgeStore.

Revision ID: 20261117_0001
Revises:
Create Date: 2026-11-17

Safeguards:
- one AgentSuite company per Synapse tenant (unique synapse_tenant_id)
- snapshot identity (company_id, snapshot_id); hash immutable; no overwrite
- cursors/applies/projections reference snapshot_ref_id; company+domain trigger
- 8 MiB JSONB body/projection checks; object URI required when body not inline
- revocation replay uniqueness (issuer, tenant, event_id)
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261117_0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INLINE_JSONB_MAX = 8 * 1024 * 1024


def upgrade() -> None:
    op.create_table(
        "knowledge_identities",
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("synapse_tenant_id", sa.String(length=128), nullable=False),
        sa.Column("knowledge_access_epoch", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("last_authz_allowed", sa.Boolean(), nullable=True),
        sa.Column("last_authz_observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_authz_reason", sa.Text(), nullable=True),
        sa.Column("mapping_status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("brain_read_authorized", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("export_principal_id", sa.String(length=128), nullable=True),
        sa.Column("authz_max_age_seconds", sa.Integer(), nullable=False, server_default="300"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("knowledge_access_epoch >= 0", name="ck_knowledge_identities_epoch_nonneg"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("company_id"),
        sa.UniqueConstraint("synapse_tenant_id", name="uq_knowledge_identities_tenant"),
    )
    op.create_index("ix_knowledge_identities_company", "knowledge_identities", ["company_id"])

    op.create_table(
        "knowledge_snapshots",
        sa.Column("snapshot_ref_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("synapse_tenant_id", sa.String(length=128), nullable=False),
        sa.Column("body_hash", sa.String(length=96), nullable=False),  # sha256:<64 hex>
        sa.Column("schema_version", sa.String(length=64), nullable=False),
        sa.Column("producer", sa.String(length=128), nullable=False, server_default="synapse"),
        sa.Column("produced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("ordering_domain_key", sa.Text(), nullable=False),
        sa.Column("body_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("body_object_uri", sa.Text(), nullable=True),
        sa.Column("body_byte_size", sa.Integer(), nullable=False),
        sa.Column("compression", sa.String(length=32), nullable=False, server_default="none"),
        sa.Column("knowledge_access_epoch", sa.BigInteger(), nullable=True),
        sa.Column("meta_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="received"),
        sa.CheckConstraint(
            f"(body_json IS NULL) OR (octet_length(body_json::text) <= {INLINE_JSONB_MAX})",
            name="ck_knowledge_snapshots_body_size",
        ),
        sa.CheckConstraint(
            "(body_json IS NOT NULL) OR (body_object_uri IS NOT NULL)",
            name="ck_knowledge_snapshots_body_present",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("snapshot_ref_id"),
        sa.UniqueConstraint("company_id", "snapshot_id", name="uq_knowledge_snapshots_company_snapshot"),
    )
    op.create_index(
        "ix_knowledge_snapshots_company_received",
        "knowledge_snapshots",
        ["company_id", "received_at"],
    )
    op.create_index(
        "ix_knowledge_snapshots_domain_seq",
        "knowledge_snapshots",
        ["company_id", "ordering_domain_key", "sequence"],
    )

    op.create_table(
        "knowledge_receipts",
        sa.Column("receipt_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("snapshot_ref_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("body_hash", sa.String(length=96), nullable=False),
        sa.Column("schema_version", sa.String(length=64), nullable=False),
        sa.Column("ordering_domain_key", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.ForeignKeyConstraint(["snapshot_ref_id"], ["knowledge_snapshots.snapshot_ref_id"]),
        sa.PrimaryKeyConstraint("receipt_id"),
        sa.UniqueConstraint("snapshot_ref_id"),
        sa.UniqueConstraint(
            "company_id", "snapshot_id", "body_hash", name="uq_knowledge_receipts_idempotent"
        ),
    )

    op.create_table(
        "knowledge_applies",
        sa.Column("apply_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("snapshot_ref_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("body_hash", sa.String(length=96), nullable=False),
        sa.Column("knowledge_access_epoch", sa.BigInteger(), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.ForeignKeyConstraint(
            ["snapshot_ref_id"],
            ["knowledge_snapshots.snapshot_ref_id"],
            name="fk_knowledge_applies_snapshot_ref",
        ),
        sa.PrimaryKeyConstraint("apply_id"),
        sa.UniqueConstraint("company_id", "snapshot_id", "body_hash", name="uq_knowledge_applies_idempotent"),
    )

    op.create_table(
        "knowledge_cursors",
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("ordering_domain_key", sa.Text(), nullable=False),
        sa.Column("last_applied_snapshot_ref_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("last_applied_snapshot_id", sa.String(length=128), nullable=True),
        sa.Column("last_applied_body_hash", sa.String(length=96), nullable=True),
        sa.Column("last_applied_sequence", sa.BigInteger(), nullable=True),
        sa.Column("last_applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "(last_applied_sequence IS NULL AND last_applied_snapshot_ref_id IS NULL) OR "
            "(last_applied_sequence IS NOT NULL AND last_applied_snapshot_ref_id IS NOT NULL)",
            name="ck_knowledge_cursors_seq_ref_pair",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.ForeignKeyConstraint(
            ["last_applied_snapshot_ref_id"],
            ["knowledge_snapshots.snapshot_ref_id"],
            name="fk_knowledge_cursors_snapshot_ref",
        ),
        sa.PrimaryKeyConstraint("company_id", "ordering_domain_key"),
    )
    op.create_index("ix_knowledge_cursors_company", "knowledge_cursors", ["company_id"])

    op.create_table(
        "knowledge_projections",
        sa.Column("projection_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("projection_name", sa.String(length=160), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_snapshot_ref_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("source_body_hash", sa.String(length=96), nullable=False),
        sa.Column("ordering_domain_key", sa.Text(), nullable=False),
        sa.Column("access_epoch", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            f"octet_length(payload_json::text) <= {INLINE_JSONB_MAX}",
            name="ck_knowledge_projections_payload_size",
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.ForeignKeyConstraint(
            ["source_snapshot_ref_id"],
            ["knowledge_snapshots.snapshot_ref_id"],
            name="fk_knowledge_projections_snapshot_ref",
        ),
        sa.PrimaryKeyConstraint("projection_id"),
        sa.UniqueConstraint("company_id", "projection_name", name="uq_knowledge_projections_company_name"),
    )
    op.create_index(
        "ix_knowledge_projections_company_status_epoch",
        "knowledge_projections",
        ["company_id", "status", "access_epoch"],
    )

    op.create_table(
        "knowledge_leases",
        sa.Column("lease_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("lease_name", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fencing_token", sa.BigInteger(), nullable=False, server_default="1"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("lease_id"),
        sa.UniqueConstraint("company_id", "lease_name", name="uq_knowledge_leases_company_name"),
    )

    op.create_table(
        "knowledge_revocation_events",
        sa.Column("event_pk", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("issuer", sa.String(length=128), nullable=False, server_default="synapse"),
        sa.Column("synapse_tenant_id", sa.String(length=128), nullable=False),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("event_occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("previous_epoch", sa.BigInteger(), nullable=False),
        sa.Column("new_epoch", sa.BigInteger(), nullable=False),
        sa.Column("raw_event_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("event_pk"),
        sa.UniqueConstraint(
            "issuer", "synapse_tenant_id", "event_id", name="uq_knowledge_revocation_replay"
        ),
    )
    op.create_index(
        "ix_knowledge_revocation_company_at",
        "knowledge_revocation_events",
        ["company_id", "recorded_at"],
    )

    op.create_table(
        "knowledge_dead_letters",
        sa.Column("dead_letter_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=True),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload_bytes", sa.LargeBinary(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=False),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"]),
        sa.PrimaryKeyConstraint("dead_letter_id"),
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION knowledge_cursor_snapshot_company_check()
        RETURNS trigger AS $$
        DECLARE
          snap_company text;
          snap_id text;
          snap_hash text;
          snap_domain text;
        BEGIN
          IF NEW.last_applied_snapshot_ref_id IS NULL THEN
            RETURN NEW;
          END IF;
          SELECT company_id, snapshot_id, body_hash, ordering_domain_key
            INTO snap_company, snap_id, snap_hash, snap_domain
            FROM knowledge_snapshots
           WHERE snapshot_ref_id = NEW.last_applied_snapshot_ref_id;
          IF snap_company IS NULL THEN
            RAISE EXCEPTION 'cursor snapshot_ref_id % does not exist', NEW.last_applied_snapshot_ref_id;
          END IF;
          IF snap_company <> NEW.company_id THEN
            RAISE EXCEPTION 'cursor company % cannot reference snapshot owned by %',
              NEW.company_id, snap_company;
          END IF;
          IF snap_domain <> NEW.ordering_domain_key THEN
            RAISE EXCEPTION 'cursor ordering_domain % cannot reference snapshot domain %',
              NEW.ordering_domain_key, snap_domain;
          END IF;
          IF NEW.last_applied_snapshot_id IS NOT NULL AND NEW.last_applied_snapshot_id <> snap_id THEN
            RAISE EXCEPTION 'cursor snapshot_id mismatch for snapshot_ref_id %', NEW.last_applied_snapshot_ref_id;
          END IF;
          IF NEW.last_applied_body_hash IS NOT NULL AND NEW.last_applied_body_hash <> snap_hash THEN
            RAISE EXCEPTION 'cursor body_hash mismatch for snapshot_ref_id %', NEW.last_applied_snapshot_ref_id;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_knowledge_cursors_snapshot_company
        BEFORE INSERT OR UPDATE ON knowledge_cursors
        FOR EACH ROW EXECUTE PROCEDURE knowledge_cursor_snapshot_company_check();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION knowledge_snapshot_hash_immutable()
        RETURNS trigger AS $$
        BEGIN
          IF NEW.snapshot_id = OLD.snapshot_id AND NEW.company_id = OLD.company_id
             AND NEW.body_hash <> OLD.body_hash THEN
            RAISE EXCEPTION 'snapshot hash immutable: refusing overwrite of %/%',
              NEW.company_id, NEW.snapshot_id;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_knowledge_snapshots_hash_immutable
        BEFORE UPDATE ON knowledge_snapshots
        FOR EACH ROW EXECUTE PROCEDURE knowledge_snapshot_hash_immutable();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_knowledge_snapshots_hash_immutable ON knowledge_snapshots")
    op.execute("DROP FUNCTION IF EXISTS knowledge_snapshot_hash_immutable()")
    op.execute("DROP TRIGGER IF EXISTS trg_knowledge_cursors_snapshot_company ON knowledge_cursors")
    op.execute("DROP FUNCTION IF EXISTS knowledge_cursor_snapshot_company_check()")
    op.drop_table("knowledge_dead_letters")
    op.drop_index("ix_knowledge_revocation_company_at", table_name="knowledge_revocation_events")
    op.drop_table("knowledge_revocation_events")
    op.drop_table("knowledge_leases")
    op.drop_index("ix_knowledge_projections_company_status_epoch", table_name="knowledge_projections")
    op.drop_table("knowledge_projections")
    op.drop_index("ix_knowledge_cursors_company", table_name="knowledge_cursors")
    op.drop_table("knowledge_cursors")
    op.drop_table("knowledge_applies")
    op.drop_table("knowledge_receipts")
    op.drop_index("ix_knowledge_snapshots_domain_seq", table_name="knowledge_snapshots")
    op.drop_index("ix_knowledge_snapshots_company_received", table_name="knowledge_snapshots")
    op.drop_table("knowledge_snapshots")
    op.drop_index("ix_knowledge_identities_company", table_name="knowledge_identities")
    op.drop_table("knowledge_identities")
