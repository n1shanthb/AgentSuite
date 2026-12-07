#!/usr/bin/env python3
"""Finish remaining Phase-2 scenarios after L07 observation."""

from __future__ import annotations

import json
import sys
import time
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
            used = budget_snapshot().get("used") or {}
            if int(used.get("github_issue") or 0) >= 38:
                print(json.dumps({"budget_stop": used}), flush=True)
                return None
            out = fn(*a, **k)
            if out.get("class_override"):
                out["class"] = out.pop("class_override")
            results.append(out)
            print(json.dumps({"done": out.get("scenario_id"), "summary": out.get("summary")}, default=str), flush=True)
            return out
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"error": str(exc)}), flush=True)
            return None

    clear()
    safe(R.L08, ws, 1)
    safe(R.L09, ws, 1)
    safe(R.L10, ws, 1)
    safe(R.W_seq, ws, "W01", "L09", 1)
    safe(R.W_seq, ws, "W02", "L04", 1)
    safe(R.W_seq, ws, "W03", "W03", 1)
    safe(R.W05, ws, 1)
    safe(R.W_seq, ws, "W06", "L05", 1)
    safe(R.L10, ws, 2)
    safe(R.W_seq, ws, "W08", "W08", 1)
    safe(R.W_seq, ws, "W01NL", "L09", 1, nl=True)

    # Aggregate metrics from all fault raw files
    raw = list((R.FAULT_RAW).glob("*.json"))
    index = []
    for p in raw:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(d, dict) or "scenario_id" not in d:
            continue
        index.append(
            {
                "file": p.name,
                "id": d.get("scenario_id"),
                "rep": d.get("rep"),
                "mode": d.get("mode"),
                "class": d.get("class"),
                "summary": d.get("summary"),
                "false_execution_success_claim": d.get("false_execution_success_claim"),
                "unintended_duplicate_writes": d.get("unintended_duplicate_writes"),
                "independently_confirmed_mutations": d.get("independently_confirmed_mutations"),
                "job_stuck_running_after_retry_exhaustion": d.get("job_stuck_running_after_retry_exhaustion"),
            }
        )

    metrics = {
        "generated_at": R._now(),
        "runner": "run_fault_tail+prior",
        "budget": budget_snapshot(),
        "scenario_artifact_count": len(index),
        "results_index": index,
        "tail_results": len(results),
        "groups": {
            "ordinary_live_phase1": "reports/live-baseline/METRICS.json",
            "live_injected_fault_phase2": {"artifacts": len(index), "budget": budget_snapshot().get("used")},
            "harness_only_historical": "not substituted — see raw/harness-characterization-*.json",
        },
    }
    R._write(R.REPORT_DIR / "METRICS_FAULT.json", metrics)
    R._write(R.FAULT_RAW / f"tail-{R._stamp()}.json", results)
    print(json.dumps({"out": "METRICS_FAULT.json", "artifacts": len(index), "tail": len(results)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
