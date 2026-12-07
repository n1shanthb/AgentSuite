"""Independent provider-state observers (not application job results)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .config import GH_OWNER, GH_REPO, GMAIL_TO, ROOT, TITLE_PREFIX


def _gh_headers() -> dict[str, str]:
    """Prefer GitHub App installation token (same path as app writes); fall back to GITHUB_TOKEN."""
    import os
    import sys

    sys.path.insert(0, str(ROOT / "portable_core" / "src"))
    token = ""
    try:
        from aip.integrations.github_app import resolve_github_token

        token = (resolve_github_token() or "").strip()
    except Exception:  # noqa: BLE001
        token = ""
    if not token:
        token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("No GitHub token available for independent evidence reads")
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "agentsuite-live-baseline",
    }


def github_list_issues_with_prefix(*, state: str = "open", limit: int = 50) -> list[dict[str, Any]]:
    """Read-only: list recent issues whose title starts with TITLE_PREFIX."""
    import urllib.parse
    import urllib.request

    q = urllib.parse.urlencode({"state": state, "per_page": str(limit), "sort": "created", "direction": "desc"})
    url = f"https://api.github.com/repos/{GH_OWNER}/{GH_REPO}/issues?{q}"
    req = urllib.request.Request(url, headers=_gh_headers())
    with urllib.request.urlopen(req, timeout=60) as resp:
        items = json.loads(resp.read().decode())
    out = []
    for it in items:
        if it.get("pull_request"):
            continue
        title = it.get("title") or ""
        if title.startswith(TITLE_PREFIX):
            out.append(
                {
                    "number": it.get("number"),
                    "title": title,
                    "html_url": it.get("html_url"),
                    "created_at": it.get("created_at"),
                    "state": it.get("state"),
                    "user": (it.get("user") or {}).get("login"),
                }
            )
    return out


def github_get_issue(number: int) -> dict[str, Any]:
    import urllib.request

    url = f"https://api.github.com/repos/{GH_OWNER}/{GH_REPO}/issues/{number}"
    req = urllib.request.Request(url, headers=_gh_headers())
    with urllib.request.urlopen(req, timeout=60) as resp:
        it = json.loads(resp.read().decode())
    return {
        "number": it.get("number"),
        "title": it.get("title"),
        "html_url": it.get("html_url"),
        "state": it.get("state"),
        "body": (it.get("body") or "")[:500],
        "comments": it.get("comments"),
        "created_at": it.get("created_at"),
    }


def github_list_issue_comments(number: int) -> list[dict[str, Any]]:
    import urllib.request

    url = f"https://api.github.com/repos/{GH_OWNER}/{GH_REPO}/issues/{number}/comments?per_page=50"
    req = urllib.request.Request(url, headers=_gh_headers())
    with urllib.request.urlopen(req, timeout=60) as resp:
        items = json.loads(resp.read().decode())
    return [
        {
            "id": c.get("id"),
            "body": (c.get("body") or "")[:300],
            "user": (c.get("user") or {}).get("login"),
            "created_at": c.get("created_at"),
            "html_url": c.get("html_url"),
        }
        for c in items
    ]


def github_get_pr(number: int) -> dict[str, Any]:
    import urllib.request

    url = f"https://api.github.com/repos/{GH_OWNER}/{GH_REPO}/pulls/{number}"
    req = urllib.request.Request(url, headers=_gh_headers())
    with urllib.request.urlopen(req, timeout=60) as resp:
        it = json.loads(resp.read().decode())
    return {
        "number": it.get("number"),
        "title": it.get("title"),
        "html_url": it.get("html_url"),
        "state": it.get("state"),
        "head": (it.get("head") or {}).get("ref"),
    }


def gmail_search_baseline_mail(*, newer_than: str | None = None, subject_marker: str | None = None) -> dict[str, Any]:
    """Independent Gmail search for messages to approved recipient with subject prefix."""
    import sys

    sys.path.insert(0, str(ROOT / "portable_core" / "src"))
    from aip.tools.gmail import search_emails

    subj = subject_marker or TITLE_PREFIX
    query = f'in:sent to:{GMAIL_TO} subject:"{subj}"'
    if newer_than:
        query += f" after:{newer_than}"
    try:
        raw = search_emails({"query": query, "max_results": 50})
        if isinstance(raw, dict) and raw.get("error"):
            return {"ok": False, "query": query, "error": raw.get("error"), "detail": raw.get("detail")}
        messages = (raw or {}).get("messages") if isinstance(raw, dict) else []
        count = int((raw or {}).get("count") or len(messages or []))
        return {"ok": True, "query": query, "count": count, "messages": messages or []}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "query": query, "error": f"{type(exc).__name__}: {exc}"}


def calendar_get_event(event_id: str, calendar_id: str = "primary") -> dict[str, Any]:
    import sys

    sys.path.insert(0, str(ROOT / "portable_core" / "src"))
    from aip.tools.calendar import get_event

    try:
        raw = get_event({"calendar_id": calendar_id, "event_id": event_id})
        if isinstance(raw, dict) and raw.get("error"):
            return {"ok": False, "error": raw.get("error"), "detail": raw.get("detail")}
        return {"ok": True, "event": raw.get("event") if isinstance(raw, dict) else raw}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def snapshot_github_prefix(*, limit: int = 100) -> dict[str, Any]:
    try:
        issues = github_list_issues_with_prefix(limit=limit)
        return {
            "at": datetime.now(timezone.utc).isoformat(),
            "repo": f"{GH_OWNER}/{GH_REPO}",
            "prefix_issue_count": len(issues),
            "issues": issues,
        }
    except Exception as exc:  # noqa: BLE001
        return {"at": datetime.now(timezone.utc).isoformat(), "error": f"{type(exc).__name__}: {exc}"}
