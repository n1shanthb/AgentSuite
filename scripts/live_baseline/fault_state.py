"""Durable fault-injection state — survives worker process restarts."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import REPORT_DIR

STATE_PATH = REPORT_DIR / "raw" / "fault" / "state.json"
_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load() -> dict[str, Any]:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not STATE_PATH.exists():
        data = {"ops": {}, "events": []}
        STATE_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return data
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def save(data: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def begin_attempt(op_key: str, *, profile: str, mode: str) -> dict[str, Any]:
    """Increment attempt counter for op_key; return attempt record."""
    with _LOCK:
        data = load()
        op = data["ops"].setdefault(
            op_key,
            {"profile": profile, "mode": mode, "attempts": 0, "faults_injected_on": [], "mutations_seen": 0},
        )
        op["attempts"] = int(op.get("attempts", 0)) + 1
        attempt = int(op["attempts"])
        should_fault = False
        if mode == "transient":
            should_fault = attempt == 1
        elif mode == "persistent":
            should_fault = True
        elif mode == "none":
            should_fault = False
        else:
            # profile-specific defaults handled by hooks
            should_fault = False
        rec = {
            "op_key": op_key,
            "attempt": attempt,
            "should_fault": should_fault,
            "mode": mode,
            "profile": profile,
            "at": _now(),
        }
        data["events"].append(rec)
        save(data)
        return rec


def mark_fault(op_key: str, attempt: int, *, detail: str) -> None:
    with _LOCK:
        data = load()
        op = data["ops"].setdefault(op_key, {"faults_injected_on": []})
        faults = list(op.get("faults_injected_on") or [])
        faults.append({"attempt": attempt, "detail": detail, "at": _now()})
        op["faults_injected_on"] = faults
        data["events"].append({"op_key": op_key, "attempt": attempt, "fault": detail, "at": _now()})
        save(data)


def mark_mutation(op_key: str, *, provider_id: str | None = None) -> None:
    with _LOCK:
        data = load()
        op = data["ops"].setdefault(op_key, {"mutations_seen": 0, "provider_ids": []})
        op["mutations_seen"] = int(op.get("mutations_seen", 0)) + 1
        ids = list(op.get("provider_ids") or [])
        if provider_id:
            ids.append(provider_id)
        op["provider_ids"] = ids
        save(data)


def get_op(op_key: str) -> dict[str, Any]:
    with _LOCK:
        return dict(load().get("ops", {}).get(op_key) or {})
