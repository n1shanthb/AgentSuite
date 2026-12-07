"""In-memory BrainStore for Slice 3A unit/fixture tests.

PostgreSQL durability is designed separately — do not claim crash recovery from this store.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from aip.brain.types import BrainJobResult, BrainSubject


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class BrainLease:
    company_id: str
    knowledge_view_id: str
    owner_id: str
    expires_at: datetime
    fencing_token: int = 1


class AttemptSink(Protocol):
    def append(self, attempt: dict[str, Any]) -> None: ...


class BrainStore(Protocol):
    hypothesis_attempts: AttemptSink

    def get_job(self, job_id: str) -> BrainJobResult | None: ...
    def save_job(self, result: BrainJobResult) -> None: ...
    def upsert_subject(self, subject: BrainSubject) -> None: ...
    def list_subjects(self, *, company_id: str, knowledge_view_id: str | None = None) -> list[BrainSubject]: ...
    def save_proposal(self, proposal_id: str, body: dict[str, Any]) -> None: ...
    def acquire_lease(self, company_id: str, knowledge_view_id: str, owner_id: str, ttl_seconds: int = 120) -> BrainLease: ...
    def release_lease(self, company_id: str, knowledge_view_id: str, owner_id: str) -> None: ...


@dataclass
class InMemoryBrainStore:
    jobs: dict[str, BrainJobResult] = field(default_factory=dict)
    subjects: dict[str, BrainSubject] = field(default_factory=dict)
    proposals: dict[str, dict[str, Any]] = field(default_factory=dict)
    leases: dict[tuple[str, str], BrainLease] = field(default_factory=dict)
    hypothesis_attempts: list[dict[str, Any]] = field(default_factory=list)

    def get_job(self, job_id: str) -> BrainJobResult | None:
        return self.jobs.get(job_id)

    def save_job(self, result: BrainJobResult) -> None:
        self.jobs[result.job_id] = result

    def upsert_subject(self, subject: BrainSubject) -> None:
        self.subjects[subject.subject_id] = subject

    def list_subjects(self, *, company_id: str, knowledge_view_id: str | None = None) -> list[BrainSubject]:
        out = [s for s in self.subjects.values() if s.company_id == company_id]
        if knowledge_view_id is not None:
            out = [s for s in out if s.knowledge_view_id == knowledge_view_id]
        return out

    def save_proposal(self, proposal_id: str, body: dict[str, Any]) -> None:
        self.proposals[proposal_id] = body

    def acquire_lease(self, company_id: str, knowledge_view_id: str, owner_id: str, ttl_seconds: int = 120) -> BrainLease:
        key = (company_id, knowledge_view_id)
        now = _utcnow()
        existing = self.leases.get(key)
        if existing and existing.expires_at > now and existing.owner_id != owner_id:
            raise RuntimeError(f"brain lease held by {existing.owner_id}")
        token = (existing.fencing_token + 1) if existing else 1
        lease = BrainLease(
            company_id=company_id,
            knowledge_view_id=knowledge_view_id,
            owner_id=owner_id,
            expires_at=now + timedelta(seconds=ttl_seconds),
            fencing_token=token,
        )
        self.leases[key] = lease
        return lease

    def release_lease(self, company_id: str, knowledge_view_id: str, owner_id: str) -> None:
        key = (company_id, knowledge_view_id)
        lease = self.leases.get(key)
        if lease and lease.owner_id == owner_id:
            lease.expires_at = _utcnow() - timedelta(seconds=1)
