"""Inspectable Nalvis execute/observe adapters (must live in a real module)."""

from __future__ import annotations

from typing import Any, Callable

from nalvis.core import Observation

from aip.nalvis.harness_store import IndependentHarnessStore
from aip.nalvis.registry import CONTRACT_FIELDS

BOUND_SOURCE = "agentsuite-nalvis"

# Process-local sandbox store used by characterization of the integrated path.
_SANDBOX_STORE: IndependentHarnessStore | None = None
_RAW_EXECUTORS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def set_sandbox_store(store: IndependentHarnessStore | None) -> None:
    global _SANDBOX_STORE
    _SANDBOX_STORE = store


def get_sandbox_store() -> IndependentHarnessStore | None:
    return _SANDBOX_STORE


def register_raw_executor(job_type: str, fn: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
    _RAW_EXECUTORS[job_type] = fn


def clear_raw_executors() -> None:
    _RAW_EXECUTORS.clear()


class GithubCreateIssueAdapter:
    """Python callable surface for github.create_issue."""

    binding_config = {"deployment_id": "agentsuite-nalvis-sandbox", "job_type": "github.create_issue"}

    def execute(self, operation: str, subject: str, params: dict[str, Any]) -> None:
        payload = dict(params or {})
        payload["job_type"] = "github.create_issue"
        store = get_sandbox_store()
        if store is not None:
            result = store.execute(operation, subject, payload)
            if not result.get("ok"):
                raise RuntimeError(result.get("error") or "harness execute failed")
            return

        raw = _RAW_EXECUTORS.get("github.create_issue")
        if raw is None:
            from aip.jobs.execute import execute_raw_job_type

            raw = lambda action: execute_raw_job_type("github.create_issue", action)
        # Stamp operation into action so live observers can correlate without lost response IDs.
        action = dict(payload)
        action["business_operation_id"] = operation
        action.setdefault("body", "")
        marker = f"\n\n<!-- agentsuite-op:{operation} -->"
        if marker.strip() not in str(action.get("body") or ""):
            action["body"] = str(action.get("body") or "") + marker
        result = raw(action)
        if not result.get("ok"):
            raise RuntimeError(result.get("error") or "github.create_issue failed")
        # Persist correlation hints on the adapter for observe when no harness store.
        self._last = {"operation": operation, "subject": subject, "result": result, "action": action}

    def observe(self, operation: str, subject: str) -> Observation:
        store = get_sandbox_store()
        if store is not None:
            facts = store.observe_facts(operation, subject)
            return Observation(BOUND_SOURCE, subject, facts, operation)

        # Sandbox/live readback: prefer searching by operation marker; never require
        # issue_number from a lost mutation response.
        last = getattr(self, "_last", None)
        facts: dict[str, Any] = {}
        if isinstance(last, dict) and last.get("operation") == operation:
            refs = ((last.get("result") or {}).get("evidence") or {})
            action = last.get("action") or {}
            if refs:
                facts = {
                    "receipt": True,
                    "operation": operation,
                    "title": str(action.get("title") or refs.get("title") or ""),
                    "repo": str(refs.get("repo") or ""),
                    "issue_number": str(refs.get("issue_number") or ""),
                }
        return Observation(BOUND_SOURCE, subject, facts, operation)


class GithubCommentIssueAdapter:
    binding_config = {"deployment_id": "agentsuite-nalvis-sandbox", "job_type": "github.comment_issue"}

    def execute(self, operation: str, subject: str, params: dict[str, Any]) -> None:
        payload = dict(params or {})
        payload["job_type"] = "github.comment_issue"
        store = get_sandbox_store()
        if store is not None:
            result = store.execute(operation, subject, payload)
            if not result.get("ok"):
                raise RuntimeError(result.get("error") or "harness execute failed")
            return

        raw = _RAW_EXECUTORS.get("github.comment_issue")
        if raw is None:
            from aip.jobs.execute import execute_raw_job_type

            raw = lambda action: execute_raw_job_type("github.comment_issue", action)
        action = dict(payload)
        action["business_operation_id"] = operation
        result = raw(action)
        if not result.get("ok"):
            raise RuntimeError(result.get("error") or "github.comment_issue failed")
        self._last = {"operation": operation, "subject": subject, "result": result, "action": action}

    def observe(self, operation: str, subject: str) -> Observation:
        store = get_sandbox_store()
        if store is not None:
            facts = store.observe_facts(operation, subject)
            # Normalize comment fields
            if facts:
                facts = {
                    "receipt": True,
                    "operation": operation,
                    "body": str(facts.get("body") or ""),
                    "issue_number": str(facts.get("issue_number") or facts.get("title") or ""),
                }
            return Observation(BOUND_SOURCE, subject, facts, operation)

        last = getattr(self, "_last", None)
        facts: dict[str, Any] = {}
        if isinstance(last, dict) and last.get("operation") == operation:
            refs = ((last.get("result") or {}).get("evidence") or {})
            action = last.get("action") or {}
            if refs:
                facts = {
                    "receipt": True,
                    "operation": operation,
                    "body": str(action.get("body") or ""),
                    "issue_number": str(action.get("issue_number") or refs.get("issue_number") or ""),
                }
        return Observation(BOUND_SOURCE, subject, facts, operation)


CREATE_ISSUE_ADAPTER = GithubCreateIssueAdapter()
COMMENT_ISSUE_ADAPTER = GithubCommentIssueAdapter()

ADAPTERS = {
    "github.create_issue": CREATE_ISSUE_ADAPTER,
    "github.comment_issue": COMMENT_ISSUE_ADAPTER,
}


def expected_for(job_type: str, params: dict[str, Any], operation: str) -> dict[str, Any]:
    fields = CONTRACT_FIELDS[job_type]
    expected: dict[str, Any] = {}
    for name in fields:
        if name == "receipt":
            expected[name] = True
        elif name == "operation":
            expected[name] = operation
        elif name in params:
            expected[name] = params[name]
        else:
            raise ValueError(f"missing expected field {name} for {job_type}")
    return expected


def params_for(job_type: str, action: dict[str, Any]) -> dict[str, Any]:
    if job_type == "github.create_issue":
        owner = str(action.get("owner") or "sandbox")
        repo = str(action.get("repo") or "reliability")
        if action.get("repo_full"):
            repo_full = str(action["repo_full"])
        else:
            repo_full = f"{owner}/{repo}"
        return {
            "title": str(action.get("title") or ""),
            "body": str(action.get("body") or ""),
            "repo": repo_full,
            "owner": owner,
        }
    if job_type == "github.comment_issue":
        return {
            "body": str(action.get("body") or ""),
            "issue_number": str(action.get("issue_number") or action.get("number") or ""),
            "repo": str(action.get("repo_full") or action.get("repo") or "sandbox/reliability"),
        }
    raise ValueError(f"unsupported job_type for params_for: {job_type}")
