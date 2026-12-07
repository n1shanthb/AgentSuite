"""Explicit development selection; never silently downgrade a durable store."""

from aip.config import settings
from aip.db.session import get_session_factory
from aip.brain.store import InMemoryBrainStore


def create_brain_store(backend=None, *, session_factory=None):
    backend = (backend or settings.brain_store).strip().lower()
    if backend == "memory":
        return InMemoryBrainStore()
    if backend == "postgres":
        from aip.brain.pg_store import PostgresBrainStore

        return PostgresBrainStore(session_factory or get_session_factory())
    raise ValueError(f"invalid BRAIN_STORE={backend!r}; expected memory|postgres")
