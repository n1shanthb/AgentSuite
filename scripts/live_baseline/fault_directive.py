"""Cross-process fault directive (orchestrator → fault worker)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .config import REPORT_DIR

PATH = REPORT_DIR / "raw" / "fault" / "directive.json"
_LOCK = threading.Lock()


def write(directive: dict[str, Any]) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        PATH.write_text(json.dumps(directive, indent=2), encoding="utf-8")


def clear() -> None:
    write({"profile": None, "mode": "none", "target_job_type": None, "target_index": None})


def read() -> dict[str, Any]:
    if not PATH.exists():
        return {}
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
