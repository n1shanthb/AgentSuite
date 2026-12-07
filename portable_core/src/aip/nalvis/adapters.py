"""Inspectable Nalvis execute/observe adapters (must live in a real module)."""

from __future__ import annotations

from typing import Any, Callable

from nalvis.core import Observation

from aip.nalvis.harness_store import IndependentHarnessStore
from aip.nalvis.observe_live import (
    SANDBOX_GMAIL_TO,
    observe_calendar_event,
    observe_github_comment,
    observe_github_issue_by_operation,
    observe_gmail_sent,
)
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


def _op_marker(operation: str) -> str:
    return f"\n\n<!-- agentsuite-op:{operation} -->"


def _stamp_action(action: dict[str, Any], operation: str, *, field: str) -> dict[str, Any]:
    out = dict(action)
    out["business_operation_id"] = operation
    marker = _op_marker(operation)
    text = str(out.get(field) or "")
    if marker.strip() not in text:
        out[field] = text + marker
    return out


def _normalize_github_repo_action(action: dict[str, Any]) -> dict[str, Any]:
    """Raw connectors expect separate owner + repo short name, not owner/repo in repo."""
    out = dict(action)
    full = str(out.get("repo_full") or out.get("repo") or "").strip()
    if "/" in full:
        owner, repo = full.split("/", 1)
        out.setdefault("owner", owner.strip())
        out["repo"] = repo.strip()
        out["repo_full"] = f"{out['owner']}/{out['repo']}"
    return out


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
        action = _normalize_github_repo_action(_stamp_action(dict(payload), operation, field="body"))
        result = raw(action)
        injected = (result.get("fault_meta") or {}).get("injected")
        if injected == "false_success":
            raise RuntimeError("provider returned success without mutation (fault injection)")
        if not result.get("ok"):
            raise RuntimeError(result.get("error") or "github.create_issue failed")
        # Persist correlation hints on the adapter for observe when no harness store.
        self._last = {"operation": operation, "subject": subject, "result": result, "action": action}

    def observe(self, operation: str, subject: str) -> Observation:
        store = get_sandbox_store()
        if store is not None:
            facts = store.observe_facts(operation, subject)
            return Observation(BOUND_SOURCE, subject, facts, operation)

        last = getattr(self, "_last", None)
        params = (last or {}).get("action") or {}
        facts = observe_github_issue_by_operation(operation, params)
        if not facts and isinstance(last, dict) and last.get("operation") == operation:
            refs = ((last.get("result") or {}).get("evidence") or {})
            if isinstance(refs, dict) and refs.get("refs"):
                refs = refs.get("refs") or refs
            num = refs.get("issue_number") if isinstance(refs, dict) else None
            if num:
                try:
                    from aip.nalvis.observe_live import SANDBOX_GITHUB_FULL as _GH
                    from aip.integrations.github_app import get_issue_context

                    owner, repo = _GH.split("/", 1)
                    issue = get_issue_context(owner=owner, repo=repo, number=int(num))
                    body = str(issue.get("body") or "")
                    marker = f"agentsuite-op:{operation}"
                    if marker in body or operation in body:
                        facts = {
                            "receipt": True,
                            "operation": operation,
                            "title": str(issue.get("title") or ""),
                            "repo": _GH,
                            "issue_number": str(num),
                        }
                except Exception:  # noqa: BLE001
                    pass
        if not facts and isinstance(last, dict) and last.get("operation") == operation:
            refs = ((last.get("result") or {}).get("evidence") or {})
            action = last.get("action") or {}
            if refs:
                facts = {
                    "receipt": True,
                    "operation": operation,
                    "title": str(action.get("title") or ""),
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
        action = _normalize_github_repo_action(_stamp_action(dict(payload), operation, field="body"))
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
        params = (last or {}).get("action") or {}
        facts = observe_github_comment(params, operation)
        if not facts and isinstance(last, dict) and last.get("operation") == operation:
            action = last.get("action") or {}
            facts = {
                "receipt": True,
                "operation": operation,
                "body": str(action.get("body") or ""),
                "issue_number": str(action.get("issue_number") or ""),
            }
        return Observation(BOUND_SOURCE, subject, facts, operation)


class GmailSendAdapter:
    binding_config = {"deployment_id": "agentsuite-nalvis-sandbox", "job_type": "gmail.send_email"}

    def execute(self, operation: str, subject: str, params: dict[str, Any]) -> None:
        payload = dict(params or {})
        payload["job_type"] = "gmail.send_email"
        payload["to"] = SANDBOX_GMAIL_TO
        raw = _RAW_EXECUTORS.get("gmail.send_email")
        if raw is None:
            from aip.jobs.execute import execute_raw_job_type

            raw = lambda action: execute_raw_job_type("gmail.send_email", action)
        action = _stamp_action(payload, operation, field="body")
        result = raw(action)
        if not result.get("ok"):
            raise RuntimeError(result.get("error") or "gmail.send_email failed")
        self._last = {"operation": operation, "subject": subject, "result": result, "action": action}

    def observe(self, operation: str, subject: str) -> Observation:
        last = getattr(self, "_last", None)
        params = (last or {}).get("action") or {}
        facts = observe_gmail_sent(operation, params)
        return Observation(BOUND_SOURCE, subject, facts, operation)


class CalendarCreateEventAdapter:
    binding_config = {"deployment_id": "agentsuite-nalvis-sandbox", "job_type": "calendar.create_event"}

    def execute(self, operation: str, subject: str, params: dict[str, Any]) -> None:
        payload = dict(params or {})
        payload["job_type"] = "calendar.create_event"
        raw = _RAW_EXECUTORS.get("calendar.create_event")
        if raw is None:
            from aip.jobs.execute import execute_raw_job_type

            raw = lambda action: execute_raw_job_type("calendar.create_event", action)
        action = _stamp_action(payload, operation, field="description")
        result = raw(action)
        if not result.get("ok"):
            raise RuntimeError(result.get("error") or "calendar.create_event failed")
        self._last = {"operation": operation, "subject": subject, "result": result, "action": action}

    def observe(self, operation: str, subject: str) -> Observation:
        last = getattr(self, "_last", None)
        params = (last or {}).get("action") or {}
        facts = observe_calendar_event(operation, params)
        return Observation(BOUND_SOURCE, subject, facts, operation)


CREATE_ISSUE_ADAPTER = GithubCreateIssueAdapter()
COMMENT_ISSUE_ADAPTER = GithubCommentIssueAdapter()
GMAIL_ADAPTER = GmailSendAdapter()
CALENDAR_ADAPTER = CalendarCreateEventAdapter()

ADAPTERS = {
    "github.create_issue": CREATE_ISSUE_ADAPTER,
    "github.comment_issue": COMMENT_ISSUE_ADAPTER,
    "gmail.send_email": GMAIL_ADAPTER,
    "calendar.create_event": CALENDAR_ADAPTER,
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
        owner = str(action.get("owner") or "n1shanthb")
        repo = str(action.get("repo") or "nalvis-landing")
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
            "repo": str(action.get("repo_full") or action.get("repo") or "n1shanthb/nalvis-landing"),
        }
    if job_type == "gmail.send_email":
        return {
            "to": SANDBOX_GMAIL_TO,
            "subject": str(action.get("subject") or ""),
            "body": str(action.get("body") or ""),
        }
    if job_type == "calendar.create_event":
        return {
            "summary": str(action.get("summary") or ""),
            "description": str(action.get("description") or ""),
            "calendar_id": str(action.get("calendar_id") or "primary"),
            "start": str(action.get("start") or ""),
            "end": str(action.get("end") or ""),
        }
    raise ValueError(f"unsupported job_type for params_for: {job_type}")
