"""Independent provider observers for Phase-2 (not application validation)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from .config import GMAIL_TO, ROOT, TITLE_PREFIX
from .evidence import github_get_issue, snapshot_github_prefix


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def github_count_marker(marker: str) -> dict[str, Any]:
    snap = snapshot_github_prefix(limit=100)
    issues = [i for i in (snap.get("issues") or []) if marker in (i.get("title") or "")]
    return {
        "at": _now(),
        "marker": marker,
        "count": len(issues),
        "issues": issues,
        "snapshot_error": snap.get("error"),
        "confirmation_source": "github_rest_list",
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
    return {
        "at": _now(),
        "count": len(confirmed),
        "issues": confirmed,
        "errors": errors,
        "confirmation_source": "github_rest_get",
    }


def github_issue_detail(number: int) -> dict[str, Any]:
    try:
        return {"ok": True, "issue": github_get_issue(number), "confirmation_source": "github_rest_get"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def calendar_list_marker(marker: str, *, days_back: int = 14, days_forward: int = 30) -> dict[str, Any]:
    """Independent Calendar list filtered by marker (dict-input tool API)."""
    import sys

    sys.path.insert(0, str(ROOT / "portable_core" / "src"))
    try:
        from aip.tools.calendar import list_events

        now = datetime.now(timezone.utc)
        payload = {
            "calendar_id": "primary",
            "max_results": 50,
            "query": marker,
            "time_min": (now - timedelta(days=days_back)).isoformat(),
            "time_max": (now + timedelta(days=days_forward)).isoformat(),
        }
        raw = list_events(payload)
        if isinstance(raw, dict) and raw.get("error"):
            return {
                "ok": False,
                "marker": marker,
                "error": raw.get("error"),
                "detail": raw.get("detail"),
                "at": _now(),
                "confirmation_source": "calendar_list_events",
            }
        events = (raw or {}).get("events") if isinstance(raw, dict) else []
        if not isinstance(events, list):
            events = []
        hits = [
            e
            for e in events
            if marker in str((e or {}).get("summary") or "")
            or marker in str((e or {}).get("description") or "")
        ]
        # If query already filtered, still keep exact marker hits; if empty, fall back to all returned
        if not hits and events and marker:
            hits = [
                e
                for e in events
                if TITLE_PREFIX in str((e or {}).get("summary") or "")
                and any(tok in str((e or {}).get("summary") or "") for tok in marker.split() if len(tok) > 6)
            ]
        return {
            "ok": True,
            "marker": marker,
            "count": len(hits),
            "events": hits,
            "query_used": payload.get("query"),
            "at": _now(),
            "confirmation_source": "calendar_list_events",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "marker": marker,
            "error": f"{type(exc).__name__}: {exc}",
            "at": _now(),
            "confirmation_source": "calendar_list_events",
        }


def calendar_get_by_id(event_id: str, calendar_id: str = "primary") -> dict[str, Any]:
    import sys

    sys.path.insert(0, str(ROOT / "portable_core" / "src"))
    try:
        from aip.tools.calendar import get_event

        raw = get_event({"calendar_id": calendar_id, "event_id": event_id})
        if isinstance(raw, dict) and raw.get("error"):
            return {"ok": False, "error": raw.get("error"), "detail": raw.get("detail"), "event_id": event_id}
        return {"ok": True, "event": raw.get("event") if isinstance(raw, dict) else raw, "event_id": event_id}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "event_id": event_id}


def gmail_observe(marker: str) -> dict[str, Any]:
    """Distinguish sender-confirmed vs recipient delivery (dict-input tool API)."""
    import sys

    sys.path.insert(0, str(ROOT / "portable_core" / "src"))
    out: dict[str, Any] = {
        "at": _now(),
        "marker": marker,
        "to": GMAIL_TO,
        "confirmation_source": "gmail_search_emails",
    }
    try:
        from aip.tools.gmail import search_emails

        sent_q = f'in:sent to:{GMAIL_TO} subject:"{marker}"'
        raw = search_emails({"query": sent_q, "max_results": 20})
        if isinstance(raw, dict) and raw.get("error"):
            out["sender_confirmed"] = {"ok": False, "query": sent_q, "error": raw.get("error"), "detail": raw.get("detail")}
        else:
            messages = (raw or {}).get("messages") if isinstance(raw, dict) else []
            count = int((raw or {}).get("count") or len(messages or []))
            out["sender_confirmed"] = {
                "ok": True,
                "query": sent_q,
                "count": count,
                "messages": messages or [],
            }
    except Exception as exc:  # noqa: BLE001
        out["sender_confirmed"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    out["recipient_delivery"] = {
        "status": "unobservable",
        "note": "Sender OAuth cannot authoritatively confirm recipient mailbox delivery; score sender-confirmed separately.",
    }
    return out


def gmail_fetch_message(message_id: str) -> dict[str, Any]:
    """Read-only full message fetch for downstream content inspection."""
    import sys

    sys.path.insert(0, str(ROOT / "portable_core" / "src"))
    try:
        from aip.tools.gmail import fetch_email

        raw = fetch_email({"message_id": message_id})
        if isinstance(raw, dict) and raw.get("error"):
            return {"ok": False, "message_id": message_id, "error": raw.get("error"), "detail": raw.get("detail")}
        return {
            "ok": True,
            "message_id": message_id,
            "subject": (raw or {}).get("subject"),
            "to": (raw or {}).get("to"),
            "from": (raw or {}).get("from"),
            "date": (raw or {}).get("date"),
            "snippet": (raw or {}).get("snippet"),
            "body": (raw or {}).get("body"),
            "confirmation_source": "gmail_fetch_email",
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message_id": message_id, "error": f"{type(exc).__name__}: {exc}"}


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
