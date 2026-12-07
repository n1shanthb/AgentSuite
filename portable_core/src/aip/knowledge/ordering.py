"""Ordering domain isolation (ADR Decision 1)."""

from __future__ import annotations

from dataclasses import dataclass

from aip.knowledge.hashing import scope_fingerprint
from aip.knowledge.types import KnowledgeSnapshotMeta


@dataclass(frozen=True)
class OrderingDomainKey:
    synapse_tenant_id: str
    export_principal_id: str
    scope_fingerprint: str
    fact_scope: str
    acl_policy: str

    def serialize(self) -> str:
        return "|".join(
            [
                self.synapse_tenant_id,
                self.export_principal_id,
                self.scope_fingerprint,
                self.fact_scope,
                self.acl_policy,
            ]
        )

    @classmethod
    def deserialize(cls, raw: str) -> OrderingDomainKey:
        parts = raw.split("|")
        if len(parts) != 5:
            raise ValueError(f"invalid OrderingDomainKey: {raw!r}")
        return cls(
            synapse_tenant_id=parts[0],
            export_principal_id=parts[1],
            scope_fingerprint=parts[2],
            fact_scope=parts[3],
            acl_policy=parts[4],
        )


def ordering_domain_from_meta(meta: KnowledgeSnapshotMeta) -> OrderingDomainKey:
    return OrderingDomainKey(
        synapse_tenant_id=meta.synapse_tenant_id,
        export_principal_id=meta.export_principal_id,
        scope_fingerprint=scope_fingerprint(meta.knowledge_scope_version_ids),
        fact_scope=meta.fact_scope,
        acl_policy=meta.acl_policy,
    )


def sequences_comparable(a: OrderingDomainKey, b: OrderingDomainKey) -> bool:
    return a == b
