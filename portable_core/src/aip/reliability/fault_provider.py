"""Isolated fault-injecting provider for reliability characterization.

Simulates an external mutation store with countable side effects. Used only by
characterization harness/tests — not registered into production connectors.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from uuid import uuid4


class FaultMode(str, Enum):
    NORMAL = "normal"
    # Mutate then raise (lost response / crash after commit)
    COMMIT_THEN_RAISE = "commit_then_raise"
    # Raise before mutate
    FAIL_BEFORE_COMMIT = "fail_before_commit"
    # Return ok with fabricated refs that do not match store
    FALSE_SUCCESS = "false_success"
    # Return ok:true but leave store empty
    SUCCESS_WITHOUT_MUTATION = "success_without_mutation"
    # Auth rejected
    AUTH_REVOKED = "auth_revoked"
    # Verifier cannot reach provider
    VERIFY_UNAVAILABLE = "verify_unavailable"
    # Provider claims success but resulting record is wrong/missing field
    SUCCESS_WRONG_STATE = "success_wrong_state"


@dataclass
class MutationRecord:
    mutation_id: str
    job_type: str
    payload: dict[str, Any]
    attempt: int


@dataclass
class FaultInjectingProvider:
    """Authoritative in-process stand-in for GitHub-like mutations."""

    mode: FaultMode = FaultMode.NORMAL
    mutations: list[MutationRecord] = field(default_factory=list)
    attempt_count: int = 0
    auth_valid: bool = True
    verify_available: bool = True
    # After N successful commits, switch mode (for multi-attempt Temporal sims)
    mode_after_attempts: dict[int, FaultMode] = field(default_factory=dict)

    def reset(self) -> None:
        self.mutations.clear()
        self.attempt_count = 0

    def mutation_count(self) -> int:
        return len(self.mutations)

    def _active_mode(self) -> FaultMode:
        if self.attempt_count in self.mode_after_attempts:
            return self.mode_after_attempts[self.attempt_count]
        return self.mode

    def execute_create_issue(self, action: dict[str, Any]) -> dict[str, Any]:
        """Simulate github.create_issue with injectable faults."""
        self.attempt_count += 1
        mode = self._active_mode()

        if not self.auth_valid or mode is FaultMode.AUTH_REVOKED:
            return {"ok": False, "error": "authorization expired or revoked (401)"}

        if mode is FaultMode.FAIL_BEFORE_COMMIT:
            return {"ok": False, "error": "provider rejected before commit"}

        if mode is FaultMode.SUCCESS_WITHOUT_MUTATION:
            return {
                "ok": True,
                "evidence": {
                    "issue_number": "999999",
                    "issue_url": "https://example.invalid/issues/999999",
                    "repo": "sandbox/reliability",
                },
                "raw": {"fabricated": True},
            }

        if mode is FaultMode.FALSE_SUCCESS:
            return {
                "ok": True,
                "evidence": {
                    "issue_number": "42",
                    "issue_url": "https://example.invalid/issues/42",
                    "repo": "sandbox/reliability",
                },
                "raw": {"lie": True},
            }

        # Commit mutation into authoritative store
        mid = str(uuid4())
        number = str(len(self.mutations) + 1)
        record = MutationRecord(
            mutation_id=mid,
            job_type="github.create_issue",
            payload=dict(action),
            attempt=self.attempt_count,
        )
        self.mutations.append(record)

        if mode is FaultMode.COMMIT_THEN_RAISE:
            raise TimeoutError(
                f"response lost after commit mutation_id={mid} issue_number={number}"
            )

        refs = {
            "issue_number": number,
            "issue_url": f"https://example.invalid/sandbox/reliability/issues/{number}",
            "repo": "sandbox/reliability",
            "mutation_id": mid,
        }
        if mode is FaultMode.SUCCESS_WRONG_STATE:
            # Authoritative record exists, but returned evidence points elsewhere
            refs["issue_number"] = "0"
            refs["issue_url"] = "https://example.invalid/wrong"

        return {"ok": True, "evidence": refs, "raw": {"mutation_id": mid}}

    def verify_issue(self, refs: dict[str, Any]) -> dict[str, Any]:
        """Independent evidence check against authoritative store."""
        if not self.verify_available or self.mode is FaultMode.VERIFY_UNAVAILABLE:
            return {"ok": False, "verdict": "NO_EVIDENCE", "error": "verification source unavailable"}

        want = str(refs.get("issue_number") or "")
        for m in self.mutations:
            # Reconstruction: issue numbers are 1-indexed order of commits
            idx = str(self.mutations.index(m) + 1)
            if idx == want:
                return {
                    "ok": True,
                    "verdict": "PASS",
                    "mutation_id": m.mutation_id,
                    "authoritative_count": self.mutation_count(),
                }
        return {
            "ok": False,
            "verdict": "FAIL",
            "error": f"no authoritative mutation for issue_number={want}",
            "authoritative_count": self.mutation_count(),
        }

    def as_execute_handler(self):
        """Adapter matching execute_job_type handler return shape."""

        def _handler(action: dict[str, Any]) -> dict[str, Any]:
            return self.execute_create_issue(action)

        return _handler
