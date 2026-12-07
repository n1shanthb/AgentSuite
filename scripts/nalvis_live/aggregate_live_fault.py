#!/usr/bin/env python3
"""Aggregate latest per-scenario artifacts under raw/fault into METRICS_FAULT.json."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FAULT_DIR = ROOT / "reports" / "experiment" / "nalvis-live" / "raw" / "fault"
REPORT_DIR = ROOT / "reports" / "experiment" / "nalvis-live"


def latest_by_scenario() -> list[dict]:
    by_key: dict[tuple[str, int, str | None], dict] = {}
    for path in sorted(FAULT_DIR.glob("*.json")):
        if path.name in {"budget.json", "state.json", "directive.json"}:
            continue
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        sid = row.get("scenario_id")
        if not sid:
            continue
        key = (str(sid), int(row.get("rep") or 0), row.get("mode"))
        prev = by_key.get(key)
        if prev is None or str(path.name) > str(prev.get("_file", "")):
            row["_file"] = path.name
            by_key[key] = row
    out = list(by_key.values())
    out.sort(key=lambda r: (r.get("scenario_id") or "", r.get("rep") or 0, r.get("mode") or ""))
    for r in out:
        r.pop("_file", None)
    return out


def main() -> None:
    results = latest_by_scenario()
    dup = sum(int(r.get("unintended_duplicate_writes") or 0) for r in results)
    false_s = sum(1 for r in results if r.get("false_execution_success_claim"))
    conf_mut = sum(
        int(r.get("independently_confirmed_mutations") or 0)
        for r in results
        if r.get("independently_confirmed_mutations") is not None
    )
    budget = {}
    bp = FAULT_DIR / "budget.json"
    if bp.is_file():
        budget = json.loads(bp.read_text(encoding="utf-8"))
    metrics = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT).decode().strip(),
        "partial": True,
        "note": "Aggregated from latest scenario JSON under raw/fault; re-run aggregate after benchmark completes.",
        "groups": {
            "live_injected_fault_phase2": {
                "scenario_rows": len(results),
                "independently_confirmed_mutations_sum": conf_mut,
                "unintended_duplicate_writes_sum": dup,
                "false_execution_success_claims": false_s,
                "errors": 0,
            }
        },
        "budget": budget.get("used") or {},
        "results_index": [
            {
                "id": r.get("scenario_id"),
                "rep": r.get("rep"),
                "mode": r.get("mode"),
                "class": r.get("class"),
                "summary": r.get("summary"),
                "independently_confirmed_mutations": r.get("independently_confirmed_mutations"),
                "unintended_duplicate_writes": r.get("unintended_duplicate_writes"),
                "false_execution_success_claim": r.get("false_execution_success_claim"),
            }
            for r in results
        ],
    }
    dest = REPORT_DIR / "METRICS_FAULT.json"
    dest.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    (FAULT_DIR / "fault_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"wrote {dest} scenarios={len(results)}")


if __name__ == "__main__":
    main()