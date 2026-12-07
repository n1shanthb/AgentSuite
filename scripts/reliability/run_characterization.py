#!/usr/bin/env python
"""Run reliability characterization harness and write reports/baseline/reliability/.

Usage:
  python scripts/reliability/run_characterization.py
  python scripts/reliability/run_characterization.py --repetitions 5
  python scripts/reliability/run_characterization.py --live-infra
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "portable_core" / "src"))
sys.path.insert(0, str(ROOT))

OUT = ROOT / "reports" / "baseline" / "reliability"


def _live_infra_probe() -> dict:
    """Optional: bounce check connectivity; does not redesign reliability."""
    report: dict = {"started_at": datetime.now(timezone.utc).isoformat(), "steps": []}
    try:
        from aip.db.ping import check_postgres_sync
        from aip.db.redis_ping import check_redis

        before = {
            "postgres": check_postgres_sync(),
            "redis": check_redis(),
        }
        report["steps"].append({"before": before})

        # Soft restart Temporal+Postgres containers if docker available
        try:
            t0 = time.monotonic()
            subprocess.run(
                ["docker", "compose", "restart", "postgres", "temporal"],
                cwd=str(ROOT),
                check=False,
                capture_output=True,
                text=True,
                timeout=180,
            )
            # Wait for health
            deadline = time.time() + 120
            after = None
            while time.time() < deadline:
                after = {
                    "postgres": check_postgres_sync(),
                    "redis": check_redis(),
                }
                if after["postgres"].get("ok") and after["redis"].get("ok"):
                    break
                time.sleep(3)
            report["steps"].append(
                {
                    "restart": {
                        "elapsed_ms": int((time.monotonic() - t0) * 1000),
                        "after": after,
                    }
                }
            )
            report["recovery_ok"] = bool(after and after["postgres"].get("ok"))
            report["note"] = (
                "Container restart exercised. In-flight execute_job_activity that already "
                "mutated externally remains exposed to duplicate writes on Temporal retry "
                "(see scenarios 01-03). No architecture change applied."
            )
        except FileNotFoundError:
            report["error"] = "docker not available"
        except Exception as exc:  # noqa: BLE001
            report["error"] = str(exc)[:500]
    except Exception as exc:  # noqa: BLE001
        report["error"] = str(exc)[:500]
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--live-infra", action="store_true")
    args = parser.parse_args()

    from aip.reliability.scenarios import run_all_scenarios, write_report

    t0 = time.monotonic()
    summary = run_all_scenarios(repetitions=args.repetitions)
    summary["wall_ms"] = int((time.monotonic() - t0) * 1000)

    # Resource sample if docker present
    try:
        stats = subprocess.check_output(
            ["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.CPUPerc}} {{.MemUsage}}"],
            text=True,
            timeout=30,
        )
        summary["docker_stats"] = stats.strip().splitlines()
    except Exception:  # noqa: BLE001
        summary["docker_stats"] = []

    if args.live_infra:
        summary["live_infra"] = _live_infra_probe()

    path = write_report(summary, OUT)
    print(json.dumps(
        {
            "wrote": str(path),
            "duplicate_writes": summary["total_confirmed_duplicate_writes"],
            "false_success": summary["total_confirmed_false_success"],
            "wall_ms": summary["wall_ms"],
            "scenarios": len(summary["scenarios"]),
        },
        indent=2,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
