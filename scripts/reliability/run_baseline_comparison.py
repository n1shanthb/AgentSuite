#!/usr/bin/env python3
"""Rerun frozen baseline characterization (5 reps) alongside integrated summary pointers."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "portable_core" / "src"))


def main() -> int:
    from aip.reliability.scenarios import run_all_scenarios, write_report

    out_dir = ROOT / "reports" / "experiment" / "nalvis" / "baseline-rerun"
    summary = run_all_scenarios(repetitions=5)
    summary["kind"] = "frozen_baseline_rerun"
    summary["generated_at"] = datetime.now(timezone.utc).isoformat()
    try:
        summary["git_commit"] = (
            subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(ROOT)).decode().strip()
        )
    except Exception:  # noqa: BLE001
        summary["git_commit"] = None
    path = write_report(summary, out_dir)
    latest = out_dir / "characterization-latest.json"
    print(
        json.dumps(
            {
                "out": str(path),
                "latest": str(latest),
                "duplicate_writes": summary["total_confirmed_duplicate_writes"],
                "false_success": summary["total_confirmed_false_success"],
                "scenarios": len(summary["scenarios"]),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
