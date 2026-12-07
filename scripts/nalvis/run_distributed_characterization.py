#!/usr/bin/env python3
"""Run distributed Postgres+Temporal Nalvis characterization (sandbox)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "portable_core" / "src"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--skip-infra", action="store_true")
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / "reports" / "experiment" / "nalvis" / "distributed-characterization.json",
    )
    args = parser.parse_args()

    os.environ["NALVIS_ENABLED"] = "true"
    os.environ["NALVIS_MODE"] = "sandbox"
    os.environ["NALVIS_BACKEND"] = "postgres"

    from aip.nalvis.distributed_scenarios import run_distributed_suite

    t0 = time.monotonic()
    summary = asyncio.run(
        run_distributed_suite(repetitions=args.repetitions, include_infra=not args.skip_infra)
    )
    summary["wall_seconds"] = round(time.monotonic() - t0, 3)
    summary["generated_at"] = datetime.now(timezone.utc).isoformat()
    try:
        summary["git_commit"] = (
            subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(ROOT)).decode().strip()
        )
    except Exception:  # noqa: BLE001
        summary["git_commit"] = None

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(
        json.dumps(
            {
                "out": str(args.out),
                "elapsed_seconds": summary.get("elapsed_seconds"),
                "wall_seconds": summary.get("wall_seconds"),
                "duplicate_writes": summary["total_confirmed_duplicate_writes"],
                "false_success": summary["total_confirmed_false_success"],
                "legitimate_successes": summary["total_legitimate_successes"],
                "unresolved": summary["total_unresolved"],
                "scenarios": len(summary["scenarios"]),
                "git_commit": summary.get("git_commit"),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
