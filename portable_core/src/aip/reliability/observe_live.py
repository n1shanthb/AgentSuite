"""Independent provider readback for Reliability observe adapters (sandbox live paths)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from aip.config import settings

_OP_MARKER = re.compile(r"agentsuite-op:([^\s>]+)")

SANDBOX_GITHUB_FULL = "n1shanthb/nalvis-landing"
SANDBOX_GMAIL_TO = "bnishanthtpm06@gmail.com"


def _event_time(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("dateTime") or value.get("date") or "")
    return str(value or "")


def _parse_time(value: str) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _time_fact(expected: str, observed: str) -> str:
    """Return the requested time when the independent read is the same instant."""
    if not observed:
        return ""
    if observed == expected:
        return observed
    left = _parse_time(expected)
    right = _parse_time(observed)
    if left is not None and right is not None and left == right:
        return expected
    return observed


def _text_fact(expected: str, observed: str) -> str:
    """Return the requested text when the independent read contains it."""
    if observed == expected:
        return observed
    if expected and expected in observed:
        return expected
    return observed


def _github_full_from_params(params: dict[str, Any]) -> str:
    repo = str(params.get("repo") or params.get("repo_full") or "").strip()
    if "/" in repo:
        return repo.lower()
    owner = str(params.get("owner") or settings.smoke_github_owner or "n1shanthb").strip()
    name = str(params.get("repo") or settings.smoke_github_repo or "nalvis-landing").strip()
    return f"{owner}/{name}".lower()


def observe_github_issue_by_operation(operation: str, params: dict[str, Any]) -> dict[str, Any]:
    """Match issues in the sandbox repo whose body contains the operation marker."""
    if _github_full_from_params(params) != SANDBOX_GITHUB_FULL:
        return {}
    marker = f"agentsuite-op:{operation}"
    try:
        import json
        import urllib.parse
        import urllib.request

        from aip.integrations.github_app import resolve_github_token

        token = (resolve_github_token() or "").strip()
        if not token:
            return {}
        owner, repo = SANDBOX_GITHUB_FULL.split("/", 1)
        matches: list[dict[str, Any]] = []
        page = 1
        while page <= 3:
            q = urllib.parse.urlencode(
                {
                    "state": "all",
                    "per_page": "50",
                    "page": str(page),
                    "sort": "created",
                    "direction": "desc",
                }
            )
            url = f"https://api.github.com/repos/{owner}/{repo}/issues?{q}"
            req = urllib.request.Request(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                issues = json.loads(resp.read().decode())
            if not issues:
                break
            for issue in issues:
                if issue.get("pull_request"):
                    continue
                body = str((issue or {}).get("body") or "")
                title = str((issue or {}).get("title") or "")
                if marker in body:
                    matches.append(issue)
                elif f"agentsuite-op:{operation}" in title:
                    matches.append(issue)
            if len(issues) < 50:
                break
            page += 1
        if len(matches) > 1:
            # Ambiguous — do not silently PASS on the first row.
            return {}
        if len(matches) == 1:
            issue = matches[0]
            body = str(issue.get("body") or "")
            if marker not in body and f"agentsuite-op:{operation}" not in body:
                return {}
            number = issue.get("number")
            issue_url = str(issue.get("html_url") or "")
            if not issue_url and number:
                issue_url = f"https://github.com/{SANDBOX_GITHUB_FULL}/issues/{number}"
            return {
                "receipt": True,
                "operation": operation,
                "title": str(issue.get("title") or ""),
                "repo": SANDBOX_GITHUB_FULL,
                "issue_number": str(number or ""),
                "issue_url": issue_url,
            }
    except Exception:  # noqa: BLE001
        return {}
    return {}


def observe_github_comment(params: dict[str, Any], operation: str) -> dict[str, Any]:
    num = str(params.get("issue_number") or "").strip()
    if not num:
        return {}
    try:
        from aip.integrations.github_app import github_app_configured, list_issue_comments

        if not github_app_configured():
            return {}
        owner, repo = SANDBOX_GITHUB_FULL.split("/", 1)
        comments = list_issue_comments(owner=owner, repo=repo, number=int(num))
        body_want = str(params.get("body") or "")
        for c in comments or []:
            body = str((c or {}).get("body") or "")
            if operation in body or (body_want and body_want[:40] in body):
                comment_id = str((c or {}).get("id") or "")
                return {
                    "receipt": True,
                    "operation": operation,
                    "body": _text_fact(body_want, body),
                    "issue_number": num,
                    "comment_id": comment_id,
                    "repo": SANDBOX_GITHUB_FULL,
                    "issue_url": f"https://github.com/{SANDBOX_GITHUB_FULL}/issues/{num}",
                }
    except Exception:  # noqa: BLE001
        return {}
    return {}


def observe_calendar_event(operation: str, params: dict[str, Any]) -> dict[str, Any]:
    marker = f"agentsuite-op:{operation}"
    summary_marker = str(params.get("summary") or "")[:80]
    try:
        from datetime import datetime, timedelta, timezone

        from aip.tools.calendar import list_events

        now = datetime.now(timezone.utc)
        raw = list_events(
            {
                "calendar_id": "primary",
                "max_results": 30,
                "query": operation[:32],
                "time_min": (now - timedelta(days=7)).isoformat(),
                "time_max": (now + timedelta(days=30)).isoformat(),
            }
        )
        events = (raw or {}).get("events") if isinstance(raw, dict) else []
        for ev in events or []:
            blob = f"{ev.get('summary') or ''} {ev.get('description') or ''}"
            if marker in blob or operation in blob or (summary_marker and summary_marker in blob):
                return {
                    "receipt": True,
                    "operation": operation,
                    "summary": str(ev.get("summary") or ""),
                    "event_id": str(ev.get("id") or ""),
                    "calendar_id": str(params.get("calendar_id") or "primary"),
                    "start": _time_fact(str(params.get("start") or ""), _event_time(ev.get("start"))),
                    "end": _time_fact(str(params.get("end") or ""), _event_time(ev.get("end"))),
                }
    except Exception:  # noqa: BLE001
        return {}
    return {}


def observe_gmail_sent(operation: str, params: dict[str, Any]) -> dict[str, Any]:
    to = str(params.get("to") or SANDBOX_GMAIL_TO).strip().lower()
    if to != SANDBOX_GMAIL_TO:
        return {}
    subject = str(params.get("subject") or "")
    marker = f"agentsuite-op:{operation}"
    try:
        from aip.tools.gmail import search_emails

        query = f"in:sent to:{SANDBOX_GMAIL_TO}"
        if subject:
            query += f" subject:{subject[:60]}"
        raw = search_emails({"query": query, "max_results": 15})
        messages = (raw or {}).get("messages") if isinstance(raw, dict) else []
        for msg in messages or []:
            mid = str((msg or {}).get("id") or "")
            if not mid:
                continue
            from aip.tools.gmail import fetch_email

            detail = fetch_email({"message_id": mid})
            body = str((detail or {}).get("body") or (detail or {}).get("snippet") or "")
            subj = str((detail or {}).get("subject") or "")
            thread_id = str((detail or {}).get("thread_id") or "")
            if marker in body or operation in body or (subject and subject in subj):
                return {
                    "receipt": True,
                    "operation": operation,
                    "to": SANDBOX_GMAIL_TO,
                    "subject": subj or subject,
                    "body": _text_fact(str(params.get("body") or ""), body),
                    "message_id": mid,
                    "thread_id": thread_id,
                }
    except Exception:  # noqa: BLE001
        return {}
    return {}


def extract_operation_marker(text: str) -> str | None:
    m = _OP_MARKER.search(text or "")
    return m.group(1) if m else None