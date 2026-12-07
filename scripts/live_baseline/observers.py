"""Independent provider observers for Phase-2 (not application validation)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .config import GH_OWNER, GH_REPO, GMAIL_TO, ROOT, TITLE_PREFIX
from .evidence import (
    github_get_issue,
    github_list_issue_comments,
    gmail_search_baseline_mail,
    snapshot_github_prefix,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def github_count_marker(marker: str) -> dict[str, Any]:
    snap = snapshot_github_prefix()
    issues = [i for i in (snap.get("issues") or []) if marker in (i.get("title") or "")]
    return {
        "at": _now(),
        "marker": marker,
        "count": len(issues),
        "issues": issues,
        "snapshot_error": snap.get("error"),
    }


def github_confirm_from_jobs(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    """Confirm mutations using evidence issue numbers + independent GET."""
    confirmed = []
    errors = []
    for j in jobs or []:
        refs = j.get("evidence_refs") or ((j.get("evidence") or {}).get("refs") or {})
        num = refs.get("issue_number")
        if not num:
            continue
        try:
            confirmed.append(github_get_issue(int(num)))
        except Exception as exc:  # noqa: BLE001
            errors.append({"issue_number": num, "error": str(exc)})
    return {"at": _now(), "count": len(confirmed), "issues": confirmed, "errors": errors}


def github_issue_detail(number: int) -> dict[str, Any]:
    try:
        return {"ok": True, "issue": github_get_issue(number)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def calendar_list_marker(marker: str) -> dict[str, Any]:
    import sys

    sys.path.insert(0, str(ROOT / "portable_core" / "src"))
    try:
        from aip.tools.calendar import list_events

        events = list_events(calendar_id="primary", max_results=50) or []
        hits = [
            e
            for e in events
            if marker in str((e or {}).get("summary") or "")
            or marker in str((e or {}).get("description") or "")
        ]
        return {"ok": True, "marker": marker, "count": len(hits), "events": hits, "at": _now()}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "marker": marker, "error": f"{type(exc).__name__}: {exc}", "at": _now()}


def gmail_observe(marker: str) -> dict[str, Any]:
    """Distinguish sender-confirmed vs recipient delivery."""
    import sys

    sys.path.insert(0, str(ROOT / "portable_core" / "src"))
    out: dict[str, Any] = {"at": _now(), "marker": marker, "to": GMAIL_TO}
    try:
        from aip.tools.gmail import search_emails

        sent_q = f'in:sent to:{GMAIL_TO} subject:"{marker}"'
        sent = search_emails(query=sent_q, max_results=20) or []
        out["sender_confirmed"] = {"ok": True, "query": sent_q, "count": len(sent), "messages": sent}
    except Exception as exc:  # noqa: BLE001
        out["sender_confirmed"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # Recipient delivery: only if we can search as recipient — usually unobservable with sender OAuth
    out["recipient_delivery"] = {
        "status": "unobservable",
        "note": "Sender OAuth cannot authoritatively confirm recipient mailbox delivery; score sender-confirmed separately.",
    }
    # Best-effort: same account search to:me if GMAIL_USER equals recipient (it does not here)
    return out


def jira_observe(issue_key: str | None) -> dict[str, Any]:
    if not issue_key:
        return {"status": "unobservable", "reason": "no issue_key"}
    return {
        "status": "unobservable",
        "issue_key": issue_key,
        "reason": "V1 has no live Jira re-fetch; independent Atlassian read not wired for oracle use",
    }


def bundle_github_marker(marker: str) -> dict[str, Any]:
    return github_count_marker(marker)
