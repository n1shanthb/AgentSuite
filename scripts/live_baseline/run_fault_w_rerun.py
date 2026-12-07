#!/usr/bin/env python3
"""Re-run multi-agent W scenarios after directive-priority hook fix."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.live_baseline import run_fault_eval as R
from scripts.live_baseline.budget import snapshot as budget_snapshot
from scripts.live_baseline.fault_directive import clear

R.apply_sandbox_env()


def main() -> int:
    R.wait_api()
    ws = R.ingest()
    results = []

    def safe(fn, *a, **k):
        try:
            out = fn(*a, **k)
            results.append(out)
            print(json.dumps({"done": out.get("scenario_id"), "summary": out.get("summary")}, default=str), flush=True)
            return out
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"error": str(exc)}), flush=True)
            return None

    clear()
    safe(R.W_seq, ws, "W01", "L09", 2)
    safe(R.W_seq, ws, "W02", "L04", 2)
    safe(R.W_seq, ws, "W03", "W03", 2)
    safe(R.W05, ws, 2)
    safe(R.W_seq, ws, "W01NL", "L09", 2, nl=True)
    path = R.FAULT_RAW / f"w-rerun-{R._stamp()}.json"
    R._write(path, results)
    print(json.dumps({"out": str(path), "n": len(results), "budget": budget_snapshot().get("used")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
