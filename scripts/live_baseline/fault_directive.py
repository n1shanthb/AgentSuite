"""Cross-process fault directive (orchestrator → fault worker).

Supports:
- Global directive (sequential scenarios)
- Operation-scoped directives keyed by correlation / marker (parallel W05-safe)
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .config import REPORT_DIR

PATH = REPORT_DIR / "raw" / "fault" / "directive.json"
_LOCK = threading.Lock()


def _empty() -> dict[str, Any]:
    return {
        "profile": None,
        "mode": "none",
        "target_job_type": None,
        "target_index": None,
        "ops": {},
    }


def write(directive: dict[str, Any]) -> None:
    """Replace global fields; preserve existing ops unless directive supplies ops."""
    PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        cur = _empty()
        if PATH.exists():
            try:
                cur = {**_empty(), **json.loads(PATH.read_text(encoding="utf-8"))}
            except Exception:  # noqa: BLE001
                cur = _empty()
        ops = cur.get("ops") if isinstance(cur.get("ops"), dict) else {}
        incoming_ops = directive.get("ops") if isinstance(directive.get("ops"), dict) else None
        out = {
            "profile": directive.get("profile"),
            "mode": directive.get("mode", "none"),
            "target_job_type": directive.get("target_job_type"),
            "target_index": directive.get("target_index"),
            "ops": incoming_ops if incoming_ops is not None else ops,
        }
        PATH.write_text(json.dumps(out, indent=2), encoding="utf-8")


def write_op(op_key: str, directive: dict[str, Any]) -> None:
    """Merge an operation-scoped directive (safe under concurrent branch setup)."""
    key = str(op_key or "").strip()
    if not key:
        raise ValueError("op_key required")
    PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        cur = _empty()
        if PATH.exists():
            try:
                cur = {**_empty(), **json.loads(PATH.read_text(encoding="utf-8"))}
            except Exception:  # noqa: BLE001
                cur = _empty()
        ops = dict(cur.get("ops") or {})
        ops[key] = {
            "profile": directive.get("profile"),
            "mode": directive.get("mode", "none"),
            "target_job_type": directive.get("target_job_type"),
            "target_index": directive.get("target_index"),
        }
        cur["ops"] = ops
        # Clear global profile so parallel ops are not overwritten by a stale global
        if directive.get("clear_global"):
            cur["profile"] = None
            cur["mode"] = "none"
            cur["target_job_type"] = None
            cur["target_index"] = None
        PATH.write_text(json.dumps(cur, indent=2), encoding="utf-8")


def clear_op(op_key: str) -> None:
    with _LOCK:
        cur = read()
        ops = dict(cur.get("ops") or {})
        ops.pop(str(op_key), None)
        cur["ops"] = ops
        PATH.write_text(json.dumps(cur, indent=2), encoding="utf-8")


def clear() -> None:
    write({**_empty(), "ops": {}})


def read() -> dict[str, Any]:
    if not PATH.exists():
        return _empty()
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return _empty()
        if "ops" not in data or not isinstance(data.get("ops"), dict):
            data["ops"] = {}
        return data
    except Exception:  # noqa: BLE001
        return _empty()


def resolve_for(correlation: str | None, blob: str = "", job_type: str | None = None) -> dict[str, Any]:
    """Resolve the most specific directive for an operation."""
    data = read()
    ops = data.get("ops") or {}
    corr = str(correlation or "").strip()
    if corr and corr in ops:
        return {**dict(ops[corr]), "scope": "op", "op_key": corr}
    # Fuzzy: any op key contained in correlation/blob
    hay = f"{corr} {blob}"
    for key, val in ops.items():
        if key and key in hay:
            return dict(val)
    # Global (with optional job-type filter applied by caller)
    return {
        "profile": data.get("profile"),
        "mode": data.get("mode") or "none",
        "target_job_type": data.get("target_job_type"),
        "target_index": data.get("target_index"),
        "scope": "global",
    }
