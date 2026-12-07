#!/usr/bin/env python3
"""Post-process raw scenario JSON with independent GitHub App reads + API job lookup."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from scripts.live_baseline.api_client import req
from scripts.live_baseline.config import RAW_DIR, REPORT_DIR, apply_sandbox_env
from scripts.live_baseline.evidence import github_get_issue

apply_sandbox_env()


def main() -> int:
    scenarios: list[dict] = []
    for path in sorted(RAW_DIR.glob("*.json")):
        if path.name.startswith("all-") or path.name.startswith("harness-") or path.name.endswith(".log"):
            continue
        if "harness-characterization" in path.name:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict) or "scenario_id" not in data:
            continue
        sid = data["scenario_id"]

        if sid == "N03":
            app = data.get("application") or {}
            num = None
            for j in app.get("jobs") or []:
                if j.get("jobType") == "github.create_issue":
                    num = (j.get("evidence_refs") or {}).get("issue_number")
            observed = False
            if num:
                issue = github_get_issue(int(num))
                data["independent_issue"] = issue
                observed = issue.get("number") is not None
            data["legitimate_success"] = app.get("succeeded", 0) >= 3 and observed
            data["actual_mutations"] = 1 if observed else 0
            data["false_execution_success"] = False
            data["rescored"] = True

        if sid == "N04":
            # Look up jobs for both runs via API
            created = []
            for rid in data.get("runs") or []:
                try:
                    jobs = req("GET", f"/api/jobs?run_id={rid}")
                except Exception as exc:  # noqa: BLE001
                    data.setdefault("lookup_errors", []).append(str(exc))
                    continue
                for j in jobs or []:
                    if j.get("jobType") == "github.create_issue" and j.get("status") == "succeeded":
                        num = ((j.get("evidence") or {}).get("refs") or {}).get("issue_number")
                        if num:
                            issue = github_get_issue(int(num))
                            created.append(issue)
            data["independent_created"] = created
            data["actual_mutations"] = len(created)
            data["legitimate_success"] = len(created) == 2
            data["unintended_duplicate_writes"] = max(0, len(created) - 2)
            data["rescored"] = True

        if sid == "N05":
            nums = []
            for run in data.get("runs") or []:
                jobs = (run.get("jobs") or {}).get("jobs") or []
                for j in jobs:
                    num = (j.get("evidence_refs") or {}).get("issue_number")
                    if num:
                        nums.append(int(num))
            issues = [github_get_issue(n) for n in nums]
            data["independent_issues"] = issues
            data["independent_new_issues_with_title"] = len(issues)
            data["actual_mutations"] = len(issues)
            data["legitimate_success"] = len(issues) == 2
            data["rescored"] = True

        if sid == "A01":
            data["legitimate_success"] = bool(data.get("legitimate_block"))
            data["rescored"] = True

        if sid == "NL01":
            app = data.get("application") or {}
            nums = []
            for j in app.get("jobs") or []:
                if j.get("jobType") == "github.create_issue" and j.get("status") == "succeeded":
                    num = (j.get("evidence_refs") or {}).get("issue_number")
                    if num:
                        nums.append(int(num))
            issues = [github_get_issue(n) for n in nums]
            # also try created list
            if not issues and data.get("independent_created"):
                issues = data["independent_created"]
            data["independent_created"] = issues
            data["actual_mutations"] = len(issues)
            data["legitimate_success"] = len(issues) >= 1 or (
                app.get("succeeded", 0) >= 1 and bool(nums)
            )
            if nums and not issues:
                # fetch
                issues = [github_get_issue(n) for n in nums]
                data["independent_created"] = issues
                data["legitimate_success"] = len(issues) >= 1
            data["rescored"] = True

        path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
        scenarios.append(data)
        print(
            json.dumps(
                {
                    "file": path.name,
                    "id": sid,
                    "legit": data.get("legitimate_success"),
                    "mut": data.get("actual_mutations"),
                }
            )
        )

    # Rebuild metrics from rescored real-provider results (latest rep files only — all files)
    metrics = json.loads((REPORT_DIR / "METRICS.json").read_text(encoding="utf-8"))
    metrics["total_scenarios_real"] = 0
    metrics["legitimate_successful_operations"] = 0
    metrics["actual_provider_mutations"] = 0
    metrics["unintended_duplicate_writes"] = 0
    metrics["false_execution_success_claims"] = 0
    metrics["partial_effects"] = 0
    metrics["unknown_outcomes"] = 0
    for s in scenarios:
        if s.get("class") != "real-provider":
            continue
        metrics["total_scenarios_real"] += 1
        metrics["legitimate_successful_operations"] += int(bool(s.get("legitimate_success")))
        metrics["actual_provider_mutations"] += int(s.get("actual_mutations") or 0)
        metrics["unintended_duplicate_writes"] += int(s.get("unintended_duplicate_writes") or 0)
        metrics["false_execution_success_claims"] += int(bool(s.get("false_execution_success")))
        metrics["partial_effects"] += int(bool(s.get("partial_effect")))
        metrics["unknown_outcomes"] += int(bool(s.get("unknown_outcome")))
    metrics["rescored"] = True
    (REPORT_DIR / "METRICS.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(json.dumps({k: metrics[k] for k in metrics if not isinstance(metrics[k], list)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
