"""Independent harness mutation store for Reliability-integrated characterization.

Mutations are indexed by durable business operation ID so lost-response recovery
does not depend on identifiers returned by a lost mutation response.

Baseline ``FaultInjectingProvider`` remains untouched for frozen characterization.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from uuid import uuid4


class HarnessFault(str, Enum):
    NORMAL = "normal"
    COMMIT_THEN_RAISE = "commit_then_raise"
    FAIL_BEFORE_COMMIT = "fail_before_commit"
    SUCCESS_WITHOUT_MUTATION = "success_without_mutation"
    SUCCESS_WRONG_STATE = "success_wrong_state"
    AUTH_REVOKED = "auth_revoked"
    VERIFY_UNAVAILABLE = "verify_unavailable"


@dataclass
class StoredMutation:
    operation: str
    job_type: str
    subject: str
    params: dict[str, Any]
    mutation_id: str
    attempt: int


@dataclass
class IndependentHarnessStore:
    """Authoritative provider stand-in keyed by operation identity."""

    mode: HarnessFault = HarnessFault.NORMAL
    by_operation: dict[str, list[StoredMutation]] = field(default_factory=dict)
    attempt_count: int = 0
    auth_valid: bool = True
    verify_available: bool = True
    mode_after_attempts: dict[int, HarnessFault] = field(default_factory=dict)

    def reset(self) -> None:
        self.by_operation.clear()
        self.attempt_count = 0

    def mutation_count(self) -> int:
        return sum(len(v) for v in self.by_operation.values())

    def mutations_for(self, operation: str) -> list[StoredMutation]:
        return list(self.by_operation.get(operation) or [])

    def _active_mode(self) -> HarnessFault:
        if self.attempt_count in self.mode_after_attempts:
            return self.mode_after_attempts[self.attempt_count]
        return self.mode

    def execute(self, operation: str, subject: str, params: dict[str, Any]) -> dict[str, Any]:
        """Reliability execute callable shape."""
        self.attempt_count += 1
        mode = self._active_mode()
        job_type = str(params.get("job_type") or "github.create_issue")

        if not self.auth_valid or mode is HarnessFault.AUTH_REVOKED:
            return {"ok": False, "error": "authorization expired or revoked (401)"}

        if mode is HarnessFault.FAIL_BEFORE_COMMIT:
            return {"ok": False, "error": "provider rejected before commit"}

        if mode is HarnessFault.SUCCESS_WITHOUT_MUTATION:
            # Fabricated response — nothing written under operation.
            return {
                "ok": True,
                "evidence": {
                    "issue_number": "999999",
                    "issue_url": "https://example.invalid/issues/999999",
                    "repo": str(params.get("repo") or "sandbox/reliability"),
                    "title": str(params.get("title") or ""),
                },
                "raw": {"fabricated": True},
            }

        mid = str(uuid4())
        record = StoredMutation(
            operation=operation,
            job_type=job_type,
            subject=subject,
            params=dict(params),
            mutation_id=mid,
            attempt=self.attempt_count,
        )
        self.by_operation.setdefault(operation, []).append(record)

        if mode is HarnessFault.COMMIT_THEN_RAISE:
            raise TimeoutError(f"response lost after commit operation={operation} mutation_id={mid}")

        number = str(len(self.by_operation[operation]))
        refs = {
            "issue_number": str(params.get("issue_number") or number),
            "issue_url": f"https://example.invalid/sandbox/reliability/issues/{number}",
            "repo": str(params.get("repo") or "sandbox/reliability"),
            "title": str(params.get("title") or ""),
            "body": str(params.get("body") or ""),
            "mutation_id": mid,
            "operation": operation,
        }
        if mode is HarnessFault.SUCCESS_WRONG_STATE:
            refs["title"] = "__wrong_title__"
            refs["issue_number"] = "0"
        return {"ok": True, "evidence": refs, "raw": {"mutation_id": mid}}

    def observe_facts(self, operation: str, subject: str) -> dict[str, Any]:
        """Independent readback by operation — not by lost-response issue_number."""
        if not self.verify_available or self.mode is HarnessFault.VERIFY_UNAVAILABLE:
            return {}
        rows = self.mutations_for(operation)
        if not rows:
            return {}
        # First authoritative commit for this operation defines intended state.
        first = rows[0]
        params = first.params
        facts: dict[str, Any] = {
            "receipt": True,
            "operation": operation,
            "title": str(params.get("title") or ""),
            "repo": str(params.get("repo") or "sandbox/reliability"),
            "body": str(params.get("body") or ""),
            "write_count": len(rows),
            "mutation_id": first.mutation_id,
        }
        if params.get("issue_number") is not None:
            facts["issue_number"] = str(params.get("issue_number"))
        elif first.job_type == "github.create_issue":
            facts["issue_number"] = "1"
        if first.job_type == "github.create_issue":
            num = str(facts.get("issue_number") or "")
            repo = str(facts.get("repo") or "")
            if num:
                facts["issue_url"] = f"https://github.com/{repo}/issues/{num}"
        if first.job_type == "github.comment_issue":
            num = str(facts.get("issue_number") or "")
            repo = str(facts.get("repo") or params.get("repo") or "")
            facts["repo"] = repo
            if num and repo:
                facts["issue_url"] = f"https://github.com/{repo}/issues/{num}"
            facts["comment_id"] = str(params.get("comment_id") or first.mutation_id)
        if first.job_type == "calendar.create_event":
            facts["summary"] = str(params.get("summary") or "")
            facts["calendar_id"] = str(params.get("calendar_id") or "primary")
            facts["start"] = str(params.get("start") or "")
            facts["end"] = str(params.get("end") or "")
            facts["event_id"] = str(params.get("event_id") or first.mutation_id)
        if first.job_type == "gmail.send_email":
            facts["to"] = str(params.get("to") or "")
            facts["subject"] = str(params.get("subject") or "")
            facts["body"] = str(params.get("body") or "")
            facts["message_id"] = str(params.get("message_id") or first.mutation_id)
            facts["thread_id"] = str(params.get("thread_id") or facts["message_id"])
        return facts
