#!/usr/bin/env python3
"""Run Nalvis-integrated reliability scenarios (sandbox only)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "portable_core" / "src"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repetitions", type=int, default=2)
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / "reports" / "experiment" / "nalvis" / "integrated-characterization.json",
    )
    args = parser.parse_args()

    os.environ.setdefault("NALVIS_ENABLED", "true")
    os.environ.setdefault("NALVIS_MODE", "sandbox")

    from aip.nalvis.integrated_scenarios import run_integrated_scenarios

    summary = run_integrated_scenarios(repetitions=args.repetitions)
    summary["generated_at"] = datetime.now(timezone.utc).isoformat()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "out": str(args.out),
        "total_confirmed_duplicate_writes": summary["total_confirmed_duplicate_writes"],
        "total_confirmed_false_success": summary["total_confirmed_false_success"],
        "scenarios": len(summary["scenarios"]),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
