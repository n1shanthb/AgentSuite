#!/usr/bin/env python3
"""Budget-aware priority Phase-2 runner with short waits."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.live_baseline import run_fault_eval as R
from scripts.live_baseline.budget import snapshot as budget_snapshot
from scripts.live_baseline.fault_directive import clear as clear_directive

R.apply_sandbox_env()


def main() -> int:
    R.wait_api()
    ws = R.ingest()
    results = []
    errors = []

    def safe(fn, *a, **k):
        try:
            used = budget_snapshot().get("used") or {}
            if int(used.get("github_issue") or 0) >= 38 or int(used.get("gmail_send") or 0) >= 18:
                print(json.dumps({"budget_stop": used}), flush=True)
                return None
            out = fn(*a, **k)
            if out.get("class_override"):
                out["class"] = out.pop("class_override")
            results.append(out)
            return out
        except Exception as exc:  # noqa: BLE001
            errors.append({"fn": getattr(fn, "__name__", str(fn)), "error": str(exc)})
            print(json.dumps({"error": str(exc)}), flush=True)
            return None

    # Patch wait timeouts inside L* by wrapping calls that already use wait_jobs
    # Prefer transient-only for speed; one persistent GitHub already observed.

    clear_directive()
    safe(R.L03, ws, 1, "transient")
    safe(R.L03, ws, 2, "transient")
    safe(R.L04, ws, 1)
    safe(R.L04, ws, 2)
    safe(R.L05, ws, 1)
    safe(R.L05, ws, 2)
    safe(R.L06, ws, 1)
    safe(R.L07, ws, 1)
    time.sleep(4)
    safe(R.L08, ws, 1)
    safe(R.L08, ws, 2)
    safe(R.L09, ws, 1)
    safe(R.L10, ws, 1)

    safe(R.W_seq, ws, "W01", "L09", 1)
    safe(R.W_seq, ws, "W01", "L09", 2)
    safe(R.W_seq, ws, "W02", "L04", 1)
    safe(R.W_seq, ws, "W02", "L04", 2)
    safe(R.W_seq, ws, "W03", "W03", 1)
    safe(R.W_seq, ws, "W04", "L05", 1)
    safe(R.W05, ws, 1)
    safe(R.W_seq, ws, "W06", "L05", 1)
    safe(R.L10, ws, 2)  # W07-like
    safe(R.W_seq, ws, "W08", "W08", 1)
    safe(R.W_seq, ws, "W01NL", "L09", 1, nl=True)
    safe(R.W_seq, ws, "W02NL", "L04", 1, nl=True)

    out = {
        "kind": "phase2_priority",
        "results": results,
        "errors": errors,
        "budget": budget_snapshot(),
    }
    path = R.FAULT_RAW / f"priority-{R._stamp()}.json"
    R._write(path, out)
    # Merge metrics
    metrics_path = R.REPORT_DIR / "METRICS_FAULT.json"
    metrics = {
        "generated_at": R._now(),
        "runner": "run_fault_priority",
        "budget": budget_snapshot(),
        "scenario_rows": len(results),
        "errors": errors,
        "results_index": [
            {
                "id": r.get("scenario_id"),
                "rep": r.get("rep"),
                "mode": r.get("mode"),
                "summary": r.get("summary"),
                "independently_confirmed_mutations": r.get("independently_confirmed_mutations"),
                "unintended_duplicate_writes": r.get("unintended_duplicate_writes"),
                "false_execution_success_claim": r.get("false_execution_success_claim"),
                "job_stuck_running_after_retry_exhaustion": r.get("job_stuck_running_after_retry_exhaustion"),
            }
            for r in results
        ],
        "groups": {
            "ordinary_live_phase1": "reports/live-baseline/METRICS.json",
            "live_injected_fault_phase2": {
                "scenario_rows": len(results),
                "note": "Plus earlier L01/L02 raw artifacts under raw/fault/",
            },
            "harness_only_historical": "not substituted",
        },
    }
    R._write(metrics_path, metrics)
    print(json.dumps({"out": str(metrics_path), "scenarios": len(results), "errors": len(errors)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
