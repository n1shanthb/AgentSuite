"""KnowledgeAccess port and implementations (memory + postgres-backed)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

from aip.knowledge.parse import parse_authorization_status, parse_revocation_event, parse_snapshot_body, parse_snapshot_meta
from aip.knowledge.processing import apply_snapshot, revoke_company_projections
from aip.knowledge.readiness import IntegrationReadiness, allows_production_knowledge
from aip.knowledge.store import InMemoryKnowledgeStore
from aip.knowledge.types import (
    AuthorizationStatus,
    IdentityMapRecord,
    KnowledgeAccessError,
    KnowledgeProjection,
    KnowledgeSnapshotMeta,
    KnowledgeSnapshotRef,
    ProjectionStatus,
    RevocationEvent,
    SnapshotBody,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _clamp_observed_at(observed_at: datetime, *, now: datetime | None = None) -> datetime:
    now = now or _utcnow()
    if observed_at.tzinfo is None:
        observed_at = observed_at.replace(tzinfo=timezone.utc)
    if observed_at > now:
        return now
    return observed_at


@runtime_checkable
class SynapseKnowledgeClient(Protocol):
    """Upstream adapter port (target contract)."""

    def list_snapshots(self, tenant_id: str, *, after_sequence: int | None = None) -> list[dict]:
        ...

    def get_snapshot(self, tenant_id: str, snapshot_id: str) -> tuple[dict, dict]:
        """Return (meta_dict, body_dict)."""
        ...

    def authorization_status(self, tenant_id: str, principal_id: str) -> dict:
        ...


@runtime_checkable
class KnowledgeAccess(Protocol):
    readiness: IntegrationReadiness

    def upsert_identity(self, record: IdentityMapRecord) -> None:
        ...

    def refresh_authorization(self, company_id: str) -> AuthorizationStatus:
        ...

    def apply_revocation(self, event: RevocationEvent | dict) -> int:
        ...

    def ingest_snapshot(self, company_id: str, meta: dict | KnowledgeSnapshotMeta, body: dict | SnapshotBody) -> KnowledgeSnapshotRef:
        ...

    def pull_and_apply_latest(self, company_id: str) -> KnowledgeSnapshotRef | None:
        ...

    def get_active_projection(self, company_id: str, snapshot_id: str) -> KnowledgeProjection:
        ...

    def get_snapshot_for_reasoning(self, company_id: str, snapshot_id: str) -> tuple[KnowledgeSnapshotMeta, SnapshotBody]:
        ...


class InMemoryKnowledgeAccess:
    """AgentSuite-owned KnowledgeAccess.

    ``authz_store`` may be a durable backend so emergency ``KNOWLEDGE_STORE=memory``
    rollback cannot bypass persisted revocation decisions.
    """

    def __init__(
        self,
        store: InMemoryKnowledgeStore | None = None,
        *,
        client: SynapseKnowledgeClient | None = None,
        readiness: IntegrationReadiness = IntegrationReadiness.FIXTURE_ONLY,
        authz_store: Any | None = None,
    ) -> None:
        self.store = store or InMemoryKnowledgeStore()
        self.authz_store = authz_store or self.store
        self.client = client
        self.readiness = readiness

    def upsert_identity(self, record: IdentityMapRecord) -> None:
        self.authz_store.upsert_identity(record)
        if self.authz_store is not self.store:
            # Keep snapshot store identity cache aligned for apply path lookups.
            self.store.upsert_identity(record)

    def _get_identity(self, company_id: str) -> IdentityMapRecord | None:
        return self.authz_store.get_identity(company_id)

    def _require_identity(self, company_id: str) -> IdentityMapRecord:
        identity = self._get_identity(company_id)
        if identity is None or identity.mapping_status != "active":
            raise KnowledgeAccessError("tenant_mismatch", "IdentityMap missing or disabled", retryable=False)
        if not identity.brain_read_authorized:
            raise KnowledgeAccessError("brain_read_denied", "brain read not authorized", retryable=False)
        return identity

    def _ensure_authz_fresh(self, identity: IdentityMapRecord) -> None:
        now = _utcnow()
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
        age = (now - identity.last_authz_observed_at).total_seconds()
        if age > identity.authz_max_age_seconds:
            raise KnowledgeAccessError(
                "auth_freshness_expired",
                f"authorization observation age {age:.0f}s exceeds {identity.authz_max_age_seconds}s",
                retryable=True,
            )

    def refresh_authorization(self, company_id: str) -> AuthorizationStatus:
        identity = self._require_identity(company_id)
        if self.client is None:
            raise KnowledgeAccessError("unavailable", "no Synapse client configured", retryable=True)
        principal = identity.export_principal_id
        if not principal:
            raise KnowledgeAccessError("unavailable", "IdentityMap.export_principal_id required", retryable=False)
        raw = self.client.authorization_status(identity.synapse_tenant_id, principal)
        status = parse_authorization_status(raw)
        if status.synapse_tenant_id != identity.synapse_tenant_id:
            raise KnowledgeAccessError("tenant_mismatch", "authz tenant mismatch", retryable=False)

        refresh = getattr(self.authz_store, "refresh_authz_fields", None)
        if callable(refresh):
            identity = refresh(
                company_id,
                allowed=status.allowed,
                observed_at=status.observed_at,
                reason=status.deny_reason,
                bump_epoch=not status.allowed,
            )
            if self.authz_store is not self.store:
                self.store.upsert_identity(identity)
        else:
            identity.last_authz_observed_at = _clamp_observed_at(status.observed_at)
            identity.last_authz_allowed = status.allowed
            if not status.allowed:
                identity.knowledge_access_epoch += 1
                revoke_company_projections(self.store, company_id)
            self.authz_store.upsert_identity(identity)
            if self.authz_store is not self.store:
                self.store.upsert_identity(identity)

        if not status.allowed:
            raise KnowledgeAccessError(
                "auth_revoked",
                status.deny_reason or "authorization denied by Synapse",
                retryable=False,
            )
        return status

    def apply_revocation(self, event: RevocationEvent | dict) -> int:
        if isinstance(event, dict):
            event = parse_revocation_event(event)

        # Durable Postgres authz backend (emergency memory snapshot mode).
        if self.authz_store is not self.store and hasattr(self.authz_store, "apply_revocation"):
            count = self.authz_store.apply_revocation(event)
            mapped = self.authz_store.find_company_for_tenant(event.synapse_tenant_id)
            if mapped is not None:
                self.store.upsert_identity(mapped)
                revoke_company_projections(self.store, mapped.agentsuite_company_id)
            return count

        if event.event_id in getattr(self.store, "processed_event_ids", set()):
            return 0
        identity = self.authz_store.find_company_for_tenant(event.synapse_tenant_id)
        if identity is None:
            raise KnowledgeAccessError("tenant_mismatch", "no company for revocation tenant", retryable=False)
        identity.knowledge_access_epoch += 1
        identity.last_authz_allowed = False
        # Server clock — untrusted event.occurred_at must not extend freshness.
        identity.last_authz_observed_at = _utcnow()
        self.authz_store.upsert_identity(identity)
        if self.authz_store is not self.store:
            self.store.upsert_identity(identity)
        count = revoke_company_projections(self.store, identity.agentsuite_company_id)
        self.store.processed_event_ids.add(event.event_id)
        return count

    def ingest_snapshot(
        self,
        company_id: str,
        meta: dict | KnowledgeSnapshotMeta,
        body: dict | SnapshotBody,
    ) -> KnowledgeSnapshotRef:
        if allows_production_knowledge(self.readiness) is False and self.readiness not in (
            IntegrationReadiness.FIXTURE_ONLY,
            IntegrationReadiness.CONTRACT_APPROVED,
            IntegrationReadiness.LEGACY_ADAPTER,
            IntegrationReadiness.E2E_VERIFIED,
        ):
            if self.readiness in (IntegrationReadiness.BLOCKED, IntegrationReadiness.UNAVAILABLE):
                raise KnowledgeAccessError(
                    "unavailable",
                    f"integration readiness {self.readiness.value} blocks ingest",
                    retryable=True,
                )
        if isinstance(meta, dict):
            meta = parse_snapshot_meta(meta)
        if isinstance(body, dict):
            body = parse_snapshot_body(body)
        # Align identity from durable authz into snapshot store before apply.
        identity = self.authz_store.get_identity(company_id)
        if identity is not None and self.authz_store is not self.store:
            self.store.upsert_identity(identity)
        return apply_snapshot(self.store, company_id=company_id, meta=meta, body=body)

    def pull_and_apply_latest(self, company_id: str) -> KnowledgeSnapshotRef | None:
        identity = self._require_identity(company_id)
        if self.client is None:
            raise KnowledgeAccessError("unavailable", "no Synapse client configured", retryable=True)
        self.refresh_authorization(company_id)
        items = self.client.list_snapshots(identity.synapse_tenant_id)
        if not items:
            return None
        best = max(items, key=lambda m: int(m["sequence"]))
        meta_dict, body_dict = self.client.get_snapshot(identity.synapse_tenant_id, str(best["snapshot_id"]))
        return self.ingest_snapshot(company_id, meta_dict, body_dict)

    def get_active_projection(self, company_id: str, snapshot_id: str) -> KnowledgeProjection:
        identity = self._require_identity(company_id)
        self._ensure_authz_fresh(identity)
        proj = self.store.get_projection(company_id, snapshot_id)
        if proj is None:
            raise KnowledgeAccessError("snapshot_not_found", "projection not found", retryable=False)
        if proj.status is not ProjectionStatus.ACTIVE:
            raise KnowledgeAccessError("auth_revoked", "projection revoked", retryable=False)
        if proj.access_epoch != identity.knowledge_access_epoch:
            raise KnowledgeAccessError(
                "auth_revoked",
                "projection epoch stale relative to knowledge_access_epoch",
                retryable=False,
            )
        return proj

    def get_snapshot_for_reasoning(
        self, company_id: str, snapshot_id: str
    ) -> tuple[KnowledgeSnapshotMeta, SnapshotBody]:
        if self.readiness is IntegrationReadiness.BLOCKED:
            raise KnowledgeAccessError("unavailable", "integration blocked", retryable=True)
        if self.readiness is IntegrationReadiness.UNAVAILABLE:
            raise KnowledgeAccessError("unavailable", "integration unavailable", retryable=True)
        _ = allows_production_knowledge(self.readiness)
        self.get_active_projection(company_id, snapshot_id)
        meta = self.store.get_meta(snapshot_id)
        body = self.store.get_body(snapshot_id)
        ref = self.store.get_ref(company_id, snapshot_id)
        if meta is None or body is None or ref is None:
            raise KnowledgeAccessError("snapshot_not_found", "snapshot bytes missing", retryable=False)
        if ref.content_hash != meta.content_hash:
            raise KnowledgeAccessError("integrity_failure", "stored ref hash mismatch", retryable=False)
        return meta, body


class PostgresKnowledgeAccess:
    """KnowledgeAccess backed entirely by PostgresKnowledgeStore."""

    def __init__(
        self,
        store: Any,
        *,
        client: SynapseKnowledgeClient | None = None,
        readiness: IntegrationReadiness = IntegrationReadiness.FIXTURE_ONLY,
    ) -> None:
        self.store = store
        self.client = client
        self.readiness = readiness

    def upsert_identity(self, record: IdentityMapRecord) -> None:
        self.store.upsert_identity(record)

    def _require_identity(self, company_id: str) -> IdentityMapRecord:
        identity = self.store.get_identity(company_id)
        if identity is None or identity.mapping_status != "active":
            raise KnowledgeAccessError("tenant_mismatch", "IdentityMap missing or disabled", retryable=False)
        if not identity.brain_read_authorized:
            raise KnowledgeAccessError("brain_read_denied", "brain read not authorized", retryable=False)
        return identity

    def _ensure_authz_fresh(self, identity: IdentityMapRecord) -> None:
        now = _utcnow()
        if identity.last_authz_allowed is False:
            raise KnowledgeAccessError("auth_revoked", "last authorization observation denied access", retryable=False)
        if identity.last_authz_observed_at is None or identity.last_authz_allowed is not True:
            raise KnowledgeAccessError(
                "auth_freshness_expired",
                "no successful authorization observation in bound",
                retryable=True,
            )
        age = (now - identity.last_authz_observed_at).total_seconds()
        if age > identity.authz_max_age_seconds:
            raise KnowledgeAccessError(
                "auth_freshness_expired",
                f"authorization observation age {age:.0f}s exceeds {identity.authz_max_age_seconds}s",
                retryable=True,
            )

    def refresh_authorization(self, company_id: str) -> AuthorizationStatus:
        identity = self._require_identity(company_id)
        if self.client is None:
            raise KnowledgeAccessError("unavailable", "no Synapse client configured", retryable=True)
        principal = identity.export_principal_id
        if not principal:
            raise KnowledgeAccessError("unavailable", "IdentityMap.export_principal_id required", retryable=False)
        raw = self.client.authorization_status(identity.synapse_tenant_id, principal)
        status = parse_authorization_status(raw)
        if status.synapse_tenant_id != identity.synapse_tenant_id:
            raise KnowledgeAccessError("tenant_mismatch", "authz tenant mismatch", retryable=False)
        self.store.refresh_authz_fields(
            company_id,
            allowed=status.allowed,
            observed_at=status.observed_at,
            reason=status.deny_reason,
            bump_epoch=not status.allowed,
        )
        if not status.allowed:
            raise KnowledgeAccessError(
                "auth_revoked",
                status.deny_reason or "authorization denied by Synapse",
                retryable=False,
            )
        return status

    def apply_revocation(self, event: RevocationEvent | dict) -> int:
        if isinstance(event, dict):
            event = parse_revocation_event(event)
        return self.store.apply_revocation(event)

    def ingest_snapshot(
        self,
        company_id: str,
        meta: dict | KnowledgeSnapshotMeta,
        body: dict | SnapshotBody,
    ) -> KnowledgeSnapshotRef:
        if self.readiness in (IntegrationReadiness.BLOCKED, IntegrationReadiness.UNAVAILABLE):
            raise KnowledgeAccessError(
                "unavailable",
                f"integration readiness {self.readiness.value} blocks ingest",
                retryable=True,
            )
        if isinstance(meta, dict):
            meta = parse_snapshot_meta(meta)
        if isinstance(body, dict):
            body = parse_snapshot_body(body)
        return self.store.apply_snapshot_atomic(company_id=company_id, meta=meta, body=body)

    def pull_and_apply_latest(self, company_id: str) -> KnowledgeSnapshotRef | None:
        identity = self._require_identity(company_id)
        if self.client is None:
            raise KnowledgeAccessError("unavailable", "no Synapse client configured", retryable=True)
        self.refresh_authorization(company_id)
        items = self.client.list_snapshots(identity.synapse_tenant_id)
        if not items:
            return None
        best = max(items, key=lambda m: int(m["sequence"]))
        meta_dict, body_dict = self.client.get_snapshot(identity.synapse_tenant_id, str(best["snapshot_id"]))
        return self.ingest_snapshot(company_id, meta_dict, body_dict)

    def get_active_projection(self, company_id: str, snapshot_id: str) -> KnowledgeProjection:
        identity = self._require_identity(company_id)
        self._ensure_authz_fresh(identity)
        proj = self.store.get_projection(company_id, snapshot_id)
        if proj is None:
            raise KnowledgeAccessError("snapshot_not_found", "projection not found", retryable=False)
        if proj.status is not ProjectionStatus.ACTIVE:
            raise KnowledgeAccessError("auth_revoked", "projection revoked", retryable=False)
        if proj.access_epoch != identity.knowledge_access_epoch:
            raise KnowledgeAccessError(
                "auth_revoked",
                "projection epoch stale relative to knowledge_access_epoch",
                retryable=False,
            )
        return proj

    def get_snapshot_for_reasoning(
        self, company_id: str, snapshot_id: str
    ) -> tuple[KnowledgeSnapshotMeta, SnapshotBody]:
        if self.readiness is IntegrationReadiness.BLOCKED:
            raise KnowledgeAccessError("unavailable", "integration blocked", retryable=True)
        if self.readiness is IntegrationReadiness.UNAVAILABLE:
            raise KnowledgeAccessError("unavailable", "integration unavailable", retryable=True)
        self.get_active_projection(company_id, snapshot_id)
        meta = self.store.get_meta_for_company(company_id, snapshot_id)
        body = self.store.get_body_for_company(company_id, snapshot_id)
        ref = self.store.get_ref(company_id, snapshot_id)
        if meta is None or body is None or ref is None:
            raise KnowledgeAccessError("snapshot_not_found", "snapshot bytes missing", retryable=False)
        if ref.content_hash != meta.content_hash:
            raise KnowledgeAccessError("integrity_failure", "stored ref hash mismatch", retryable=False)
        return meta, body
