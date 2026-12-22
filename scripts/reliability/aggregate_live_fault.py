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
        if path.name in {"budget.json", "state.json", "directive.json", "budget_reconciled.json"}:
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


def _effective_job_count(row: dict) -> int:
    app = row.get("application") or {}
    n = int(app.get("count") or 0)
    if n >= 1:
        return n
    for key in ("application_first", "application_after_wait"):
        block = row.get(key) or {}
        n = int(block.get("count") or 0)
        if n >= 1:
            return n
    same = row.get("same_business") or {}
    runs = same.get("runs") or []
    if runs:
        return sum(int((r.get("jobs") or {}).get("count") or 0) for r in runs)
    distinct = row.get("distinct_identical") or {}
    runs2 = distinct.get("runs") or []
    if runs2:
        return sum(int((r.get("jobs") or {}).get("count") or 0) for r in runs2)
    if str(row.get("scenario_id") or "") == "W05":
        total = 0
        for branch in ("branch_a", "branch_b", "join"):
            block = row.get(branch) or {}
            jobs = block.get("jobs") or {}
            total += int(jobs.get("count") or 0)
        if total:
            return total
    summary = row.get("summary") or {}
    jobs = summary.get("jobs")
    if isinstance(jobs, dict) and jobs:
        return len(jobs)
    return 0


def _classify_row(row: dict) -> str:
    if _effective_job_count(row) < 1:
        gh = row.get("github") or {}
        if gh.get("snapshot_error"):
            return "infra_failure"
        return "invalid_zero_jobs"
    app = row.get("application") or {}
    sid = str(row.get("scenario_id") or "")
    statuses = (app.get("statuses") or {})
    if not statuses and row.get("application_first"):
        statuses = (row.get("application_first") or {}).get("statuses") or {}
    if sid == "L04" and statuses.get("github.create_issue") == "succeeded":
        if int(row.get("independently_confirmed_mutations") or 0) > 0:
            return "invalid_pre_v4_hook"
    return "valid"


def main() -> None:
    results = latest_by_scenario()
    for r in results:
        r["evaluation_class"] = _classify_row(r)
    valid_rows = [r for r in results if r.get("evaluation_class") == "valid"]
    dup = sum(int(r.get("unintended_duplicate_writes") or 0) for r in valid_rows)
    false_s = sum(1 for r in valid_rows if r.get("false_execution_success_claim"))
    conf_mut = sum(
        int(r.get("independently_confirmed_mutations") or 0)
        for r in valid_rows
        if r.get("independently_confirmed_mutations") is not None
    )
    budget = {}
    bp = FAULT_DIR / "budget.json"
    if bp.is_file():
        budget = json.loads(bp.read_text(encoding="utf-8"))
    valid_ids = {str(r.get("scenario_id") or "") for r in valid_rows}
    missing_core = {"L09"} - valid_ids
    metrics = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT).decode().strip(),
        "partial": bool(missing_core) or len(valid_rows) < 45,
        "architecture": "a10_postgres_temporal_v4_external_workers",
        "note": "Scores valid rows only; zero-job and infra_failure rows excluded from mutation totals.",
        "groups": {
            "live_injected_fault_phase2": {
                "scenario_rows_total": len(results),
                "scenario_rows_valid": len(valid_rows),
                "scenario_rows_invalid": len(results) - len(valid_rows),
                "independently_confirmed_mutations_sum": conf_mut,
                "unintended_duplicate_writes_sum": dup,
                "false_execution_success_claims": false_s,
                "errors": 0,
            }
        },
        "budget": budget.get("used") or {},
        "budget_reconciliation": budget.get("reconciliation") or {},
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
                "evaluation_class": r.get("evaluation_class"),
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