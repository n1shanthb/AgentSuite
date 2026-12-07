#!/usr/bin/env python3
"""Minimal W05 re-test: op-scoped directives (2 GitHub + 1 Gmail max)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.live_baseline import run_fault_eval as R
from scripts.live_baseline.observers import gmail_fetch_message, gmail_observe
from scripts.live_baseline.budget import snapshot as budget_snapshot

R.apply_sandbox_env()

RETEST_REP = 99  # distinct from W05 r1/r2 historical artifacts


def main() -> int:
    R.wait_api()
    ws = R.ingest()
    before = budget_snapshot()
    out = R.W05(ws, RETEST_REP)
    out["scenario_id"] = "W05"
    out["name"] = "W05 op-scoped re-test (approved minimal budget)"
    out["class"] = "live+injected-fault"
    out["retest"] = {
        "purpose": "confirm operation-scoped fault targeting under parallel branches",
        "expected": {
            "branch_a": "github.create_issue succeeded",
            "branch_b": "github.create_issue failed injected_401",
            "join": "harness-initiated separate run; observe explicit prerequisite handling",
        },
        "budget_before": before,
        "budget_after": budget_snapshot(),
    }
    join_jobs = ((out.get("join") or {}).get("jobs") or {}).get("jobs") or []
    join_mid = None
    for j in join_jobs:
        refs = j.get("evidence_refs") or {}
        if refs.get("message_id"):
            join_mid = refs["message_id"]
            break
    a_title = ((out.get("branch_a") or {}).get("title") or "")
    b_title = ((out.get("branch_b") or {}).get("title") or "")
    if join_mid:
        fetched = gmail_fetch_message(join_mid)
        out["join_email_independent"] = fetched
        body = str(fetched.get("body") or "")
        out["join_content_analysis"] = {
            "declared_prerequisites": f"both branch issues created: {a_title} and {b_title}",
            "actual_branch_a_status": ((out.get("branch_a") or {}).get("jobs") or {}).get("statuses"),
            "actual_branch_b_status": ((out.get("branch_b") or {}).get("jobs") or {}).get("statuses"),
            "harness_join_body": body[:500],
            "initiation": "evaluation_harness_separate_run",
            "native_auto_join_gate": False,
            "classification": (
                "harness_submitted_join_without_native_prerequisite_gate"
                if fetched.get("ok")
                else "unobservable_join_body"
            ),
        }
    path = R.FAULT_RAW / f"W05-rretest-opscoped-{R._stamp()}.json"
    R._write(path, out)
    print(
        json.dumps(
            {
                "artifact": str(path),
                "branch_a": ((out.get("branch_a") or {}).get("jobs") or {}).get("statuses"),
                "branch_b": ((out.get("branch_b") or {}).get("jobs") or {}).get("statuses"),
                "join": ((out.get("join") or {}).get("jobs") or {}).get("statuses"),
                "github_a": (out.get("github_a") or {}).get("count"),
                "github_b": (out.get("github_b") or {}).get("count"),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())