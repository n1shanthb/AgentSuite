"""Feature-flag-controlled KnowledgeAccess construction."""

from __future__ import annotations

from typing import Any, Literal

from aip.config import settings
from aip.db.session import get_session_factory
from aip.knowledge.access import InMemoryKnowledgeAccess, PostgresKnowledgeAccess, SynapseKnowledgeClient
from aip.knowledge.bounds import DEFAULT_INLINE_JSONB_MAX_BYTES
from aip.knowledge.pg_store import PostgresKnowledgeStore
from aip.knowledge.readiness import IntegrationReadiness
from aip.knowledge.store import InMemoryKnowledgeStore

StoreBackend = Literal["memory", "postgres"]
AuthzBackend = Literal["memory", "postgres", "inherit"]


def resolve_store_backend(explicit: str | None = None) -> StoreBackend:
    raw = (explicit or settings.knowledge_store or "memory").strip().lower()
    if raw not in ("memory", "postgres"):
        raise ValueError(f"invalid KNOWLEDGE_STORE={raw!r}; expected memory|postgres")
    return raw  # type: ignore[return-value]


def resolve_authz_backend(store_backend: StoreBackend, explicit: str | None = None) -> AuthzBackend:
    raw = (explicit or settings.knowledge_authz_backend or "inherit").strip().lower()
    if raw not in ("memory", "postgres", "inherit"):
        raise ValueError(f"invalid KNOWLEDGE_AUTHZ_BACKEND={raw!r}")
    return raw  # type: ignore[return-value]


def create_knowledge_access(
    *,
    store_backend: str | None = None,
    authz_backend: str | None = None,
    client: SynapseKnowledgeClient | None = None,
    readiness: IntegrationReadiness | None = None,
    session_factory: Any | None = None,
) -> InMemoryKnowledgeAccess | PostgresKnowledgeAccess:
    """Build KnowledgeAccess according to feature flags.

    Defaults:
    - ``KNOWLEDGE_STORE=memory`` — in-process store (safe default; no Postgres cutover).
    - ``KNOWLEDGE_AUTHZ_BACKEND=inherit`` — authz follows store backend.
    - Emergency rollback: ``KNOWLEDGE_STORE=memory`` + ``KNOWLEDGE_AUTHZ_BACKEND=postgres``
      keeps revocation/epoch decisions durable while snapshot path is memory-only.
    """
    backend = resolve_store_backend(store_backend)
    authz = resolve_authz_backend(backend, authz_backend)
    readiness = readiness or IntegrationReadiness.FIXTURE_ONLY
    object_store = bool((settings.knowledge_object_store_uri or "").strip())
    inline_max = int(settings.knowledge_inline_jsonb_max_bytes or DEFAULT_INLINE_JSONB_MAX_BYTES)

    if backend == "postgres":
        factory = session_factory or get_session_factory()
        store = PostgresKnowledgeStore(
            factory,
            inline_jsonb_max_bytes=inline_max,
            object_store_configured=object_store,
        )
        return PostgresKnowledgeAccess(store, client=client, readiness=readiness)

    memory = InMemoryKnowledgeStore()
    durable_authz = None
    effective_authz = backend if authz == "inherit" else authz
    if effective_authz == "postgres":
        factory = session_factory or get_session_factory()
        durable_authz = PostgresKnowledgeStore(
            factory,
            inline_jsonb_max_bytes=inline_max,
            object_store_configured=object_store,
        )
    return InMemoryKnowledgeAccess(
        memory,
        client=client,
        readiness=readiness,
        authz_store=durable_authz,
    )
