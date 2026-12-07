"""Hard mutation budget — counted before provider dispatch (incl. retries)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .config import REPORT_DIR

BUDGET_PATH = REPORT_DIR / "raw" / "fault" / "budget.json"
_LOCK = threading.Lock()

# Hard maxima (Phase 2 approval)
LIMITS = {
    "github_issue": 40,
    "github_comment": 15,
    "github_review": 3,
    "calendar_event": 25,
    "gmail_send": 20,
    "jira_ticket": 10,
    "total": 100,
}

JOB_BUDGET_KEY = {
    "github.create_issue": "github_issue",
    "github.comment_issue": "github_comment",
    "github.review_pr": "github_review",
    "calendar.create_event": "calendar_event",
    "calendar.update_event": "calendar_event",
    "gmail.send_email": "gmail_send",
    "jira.create_ticket": "jira_ticket",
    "jira.transition_ticket": "jira_ticket",
}


def _default() -> dict[str, Any]:
    return {
        "limits": dict(LIMITS),
        "used": {k: 0 for k in LIMITS if k != "total"},
        "total_used": 0,
        "attempts": [],
    }


def load() -> dict[str, Any]:
    BUDGET_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not BUDGET_PATH.exists():
        data = _default()
        BUDGET_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return data
    return json.loads(BUDGET_PATH.read_text(encoding="utf-8"))


def save(data: dict[str, Any]) -> None:
    BUDGET_PATH.parent.mkdir(parents=True, exist_ok=True)
    BUDGET_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def reserve(job_type: str, *, scenario: str, correlation: str, attempt: int) -> dict[str, Any]:
    """Reserve one mutation attempt. Returns {ok, error?, key, used, limit}."""
    key = JOB_BUDGET_KEY.get(job_type)
    if not key:
        return {"ok": False, "error": f"job_type {job_type} not in Phase-2 budget map — blocked"}
    with _LOCK:
        data = load()
        used = int(data["used"].get(key, 0))
        limit = int(data["limits"][key])
        total_used = int(data.get("total_used", 0))
        total_limit = int(data["limits"]["total"])
        if used >= limit or total_used >= total_limit:
            return {
                "ok": False,
                "error": f"budget exhausted for {key}: used={used}/{limit} total={total_used}/{total_limit}",
                "key": key,
                "used": used,
                "limit": limit,
            }
        data["used"][key] = used + 1
        data["total_used"] = total_used + 1
        data["attempts"].append(
            {
                "job_type": job_type,
                "key": key,
                "scenario": scenario,
                "correlation": correlation,
                "attempt": attempt,
            }
        )
        save(data)
        return {"ok": True, "key": key, "used": used + 1, "limit": limit, "total_used": total_used + 1}


def snapshot() -> dict[str, Any]:
    with _LOCK:
        return load()
