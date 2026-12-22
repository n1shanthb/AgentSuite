#!/usr/bin/env python3
"""Run a minimal L01 transient live+injected scenario with Nalvis boundary."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from scripts.nalvis_live.config import FAULT_PREFIX, RAW_DIR, TITLE_PREFIX, apply_nalvis_env, ensure_report_dirs


def main() -> int:
    ensure_report_dirs()
    apply_nalvis_env()
    os.environ["LIVE_FAULT_ENABLED"] = "1"
    os.environ["LIVE_FAULT_PROFILE"] = "L01"
    os.environ["LIVE_FAULT_MODE"] = "transient"
    os.environ["NALVIS_LIVE_FAULT_SMOKE"] = "1"
    # Delegate to baseline harness (same scenarios; markers differ via env below).
    os.environ["LIVE_BASELINE_TITLE_PREFIX"] = TITLE_PREFIX
    os.environ["LIVE_BASELINE_FAULT_PREFIX"] = FAULT_PREFIX
    proc = subprocess.run(
        [sys.executable, "-u", "-m", "scripts.live_baseline.run_fault_priority", "--only", "L01", "--reps", "1"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    record = {
        "at": datetime.now(timezone.utc).isoformat(),
        "scenario": "L01-transient-r1",
        "exit_code": proc.returncode,
        "stdout_tail": proc.stdout[-4000:],
        "stderr_tail": proc.stderr[-4000:],
        "note": "Requires API + nalvis_live fault_worker running with provider credentials.",
    }
    (RAW_DIR / "fault_metrics.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    print(json.dumps(record, indent=2))
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())