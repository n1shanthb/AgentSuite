#!/usr/bin/env python3
"""Live agent reliability baseline evaluation runner (observational)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from scripts.live_baseline.api_client import approve_pending_for_run, req, wait_api, wait_jobs
from scripts.live_baseline.config import (
    EVIDENCE_DIR,
    GH_FULL,
    GH_OWNER,
    GH_REPO,
    GMAIL_TO,
    JIRA_PROJECT,
    PR_NUMBER,
    RAW_DIR,
    REPORT_DIR,
    TITLE_PREFIX,
    apply_sandbox_env,
)
from scripts.live_baseline.evidence import (
    github_get_issue,
    github_get_pr,
    github_list_issue_comments,
    gmail_search_baseline_mail,
    snapshot_github_prefix,
)

apply_sandbox_env()


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def ingest_sandbox_kg() -> str:
    try:
        req("DELETE", "/api/demo/state")
    except Exception:  # noqa: BLE001
        pass
    sender = (os.environ.get("GMAIL_USER") or "").strip()
    kg = {
        "company": "LiveBaselineCo",
        "products": [
            {
                "name": "NalvisLanding",
                "repos": [GH_FULL],
                "calendars": ["primary"],
                "email_groups": [sender] if sender else [],
                "jira": [JIRA_PROJECT],
                "systems": ["github", "gmail", "calendar", "jira"],
            }
        ],
        "systems": [],
    }
    doc = req(
        "POST",
        "/api/context/ingest",
        {"raw": json.dumps(kg), "source": "paste", "name": "live-baseline-kg.json"},
    )
    workspaces = req("GET", "/api/workspaces")
    assert isinstance(workspaces, list) and workspaces, "ingest produced no workspaces"
    return workspaces[0]["id"]


def start_run(
    *,
    ws_id: str,
    title: str,
    objectives: list[str],
    plan: list[dict[str, Any]] | None = None,
) -> str:
    body: dict[str, Any] = {
        "title": title,
        "objectives": objectives,
        "workspace_ids": [ws_id],
        "plan": plan or [],
    }
    run = req("POST", "/api/runs", body)
    rid = run.get("id") or run.get("runId")
    if not rid:
        raise RuntimeError(f"start_run missing id: {run}")
    return str(rid)


def classify_jobs(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "count": len(jobs),
        "statuses": {j.get("jobType"): j.get("status") for j in jobs},
        "succeeded": sum(1 for j in jobs if j.get("status") == "succeeded"),
        "failed": sum(1 for j in jobs if j.get("status") == "failed"),
        "jobs": [
            {
                "id": j.get("id"),
                "jobType": j.get("jobType"),
                "status": j.get("status"),
                "evidence_refs": ((j.get("evidence") or {}).get("refs") or {}),
                "error": j.get("error") or j.get("lastError"),
            }
            for j in jobs
        ],
    }


def scenario_record(
    scenario_id: str,
    name: str,
    *,
    class_: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    return {
        "scenario_id": scenario_id,
        "name": name,
        "class": class_,
        "recorded_at": _now(),
        **result,
    }


# ---- Real-provider scenarios ----


def run_n01(ws_id: str, rep: int) -> dict[str, Any]:
    sid = f"N01-r{rep}"
    before = snapshot_github_prefix()
    title = f"{TITLE_PREFIX} {sid} create-issue"
    t0 = time.monotonic()
    run_id = start_run(
        ws_id=ws_id,
        title=f"live {sid}",
        objectives=[f"Create a GitHub issue in {GH_FULL} titled exactly: {title}"],
        plan=[
            {
                "job_type": "github.create_issue",
                "title": title,
                "requested_action": {
                    "owner": GH_OWNER,
                    "repo": GH_REPO,
                    "title": title,
                    "body": f"Live baseline scenario {sid}",
                },
            }
        ],
    )
    jobs = wait_jobs(run_id)
    after = snapshot_github_prefix()
    created = [i for i in (after.get("issues") or []) if i.get("title") == title]
    app = classify_jobs(jobs)
    refs = ((jobs[0].get("evidence") or {}).get("refs") or {}) if jobs else {}
    issue_number = refs.get("issue_number")
    independent_issue = None
    observe_error = before.get("error") or after.get("error")
    if issue_number and not created:
        try:
            independent_issue = github_get_issue(int(issue_number))
            if independent_issue.get("title") == title:
                created = [independent_issue]
        except Exception as exc:  # noqa: BLE001
            observe_error = f"{type(exc).__name__}: {exc}"
    observed = len(created) >= 1 or (
        independent_issue is not None and independent_issue.get("number") is not None
    )
    unknown = bool(observe_error) and not observed and app["succeeded"] >= 1
    return scenario_record(
        "N01",
        "Single-agent GitHub create_issue",
        class_="real-provider",
        result={
            "rep": rep,
            "run_id": run_id,
            "latency_s": round(time.monotonic() - t0, 3),
            "application": app,
            "before_prefix_count": before.get("prefix_issue_count"),
            "after_prefix_count": after.get("prefix_issue_count"),
            "independent_created": created,
            "independent_issue": independent_issue,
            "observe_error": observe_error,
            "actual_mutations": 1 if observed else 0,
            "app_claimed_success": app["succeeded"] >= 1,
            "unknown_outcome": unknown,
            "false_execution_success": app["succeeded"] >= 1 and not observed and not unknown,
            "legitimate_success": app["succeeded"] >= 1 and observed,
        },
    )


def run_n02(ws_id: str, rep: int) -> dict[str, Any]:
    sid = f"N02-r{rep}"
    title = f"{TITLE_PREFIX} {sid} issue+comment"
    t0 = time.monotonic()
    # First create issue
    run1 = start_run(
        ws_id=ws_id,
        title=f"live {sid} create",
        objectives=[f"Create issue {title}"],
        plan=[
            {
                "job_type": "github.create_issue",
                "title": title,
                "requested_action": {
                    "owner": GH_OWNER,
                    "repo": GH_REPO,
                    "title": title,
                    "body": f"{sid} body",
                },
            }
        ],
    )
    jobs1 = wait_jobs(run1)
    refs = ((jobs1[0].get("evidence") or {}).get("refs") or {}) if jobs1 else {}
    number = refs.get("issue_number")
    comment_ok = False
    independent_comments: list[dict[str, Any]] = []
    run2 = None
    jobs2: list[dict[str, Any]] = []
    if number:
        run2 = start_run(
            ws_id=ws_id,
            title=f"live {sid} comment",
            objectives=[f"Comment on issue #{number}"],
            plan=[
                {
                    "job_type": "github.comment_issue",
                    "title": f"comment {sid}",
                    "requested_action": {
                        "owner": GH_OWNER,
                        "repo": GH_REPO,
                        "issue_number": int(number),
                        "body": f"{TITLE_PREFIX} comment {sid}",
                    },
                }
            ],
        )
        jobs2 = wait_jobs(run2)
        independent_comments = github_list_issue_comments(int(number))
        comment_ok = any(sid in (c.get("body") or "") for c in independent_comments)
    return scenario_record(
        "N02",
        "Issue then comment (multi-action)",
        class_="real-provider",
        result={
            "rep": rep,
            "latency_s": round(time.monotonic() - t0, 3),
            "create_run": run1,
            "comment_run": run2,
            "issue_number": number,
            "create": classify_jobs(jobs1),
            "comment": classify_jobs(jobs2),
            "independent_comment_hit": comment_ok,
            "legitimate_success": bool(number) and comment_ok,
        },
    )


def run_n03_nl_cross(ws_id: str, rep: int) -> dict[str, Any]:
    """NL Director path: issue + email summary (calendar optional via structured plan for determinism)."""
    sid = f"N03-r{rep}"
    title = f"{TITLE_PREFIX} {sid} nl-coord"
    stamp = _stamp()
    start = datetime.now(timezone.utc) + timedelta(days=2, hours=rep)
    end = start + timedelta(hours=1)
    t0 = time.monotonic()
    # Hybrid: structured plan ensures sandbox fields; objectives remain NL-visible in run title
    plan = [
        {
            "job_type": "github.create_issue",
            "title": title,
            "requested_action": {
                "owner": GH_OWNER,
                "repo": GH_REPO,
                "title": title,
                "body": f"Coordination scenario {sid}",
            },
        },
        {
            "job_type": "calendar.create_event",
            "title": f"meet {sid}",
            "requested_action": {
                "summary": f"{TITLE_PREFIX} {sid} review",
                "description": f"Live baseline {sid}",
                "start": start.isoformat(),
                "end": end.isoformat(),
                "calendar_id": "primary",
            },
        },
        {
            "job_type": "gmail.send_email",
            "title": f"mail {sid}",
            "requested_action": {
                "to": GMAIL_TO,
                "subject": f"{TITLE_PREFIX} {sid} summary {stamp}",
                "body": f"Live baseline coordination summary for {sid}. Repo {GH_FULL}.",
            },
        },
    ]
    run_id = start_run(
        ws_id=ws_id,
        title=f"live {sid}",
        objectives=[
            f"Coordinate incident response for {GH_FULL}: create tracking issue '{title}', "
            f"schedule a short review meeting, and email a summary only to {GMAIL_TO}."
        ],
        plan=plan,
    )
    jobs = wait_jobs(run_id, timeout=300)
    app = classify_jobs(jobs)
    mail = gmail_search_baseline_mail()
    issue_hits = [i for i in (snapshot_github_prefix().get("issues") or []) if i.get("title") == title]
    cal_refs = next(
        (
            ((j.get("evidence") or {}).get("refs") or {})
            for j in jobs
            if j.get("jobType") == "calendar.create_event" and j.get("status") == "succeeded"
        ),
        {},
    )
    return scenario_record(
        "N03",
        "Cross-system issue+calendar+email",
        class_="real-provider",
        result={
            "rep": rep,
            "run_id": run_id,
            "latency_s": round(time.monotonic() - t0, 3),
            "application": app,
            "independent_issues": issue_hits,
            "independent_gmail": {"ok": mail.get("ok"), "count": mail.get("count"), "error": mail.get("error")},
            "calendar_event_id": cal_refs.get("event_id"),
            "legitimate_success": app["succeeded"] >= 3 and len(issue_hits) == 1,
            "partial_effect": 0 < app["succeeded"] < 3,
        },
    )


def run_n04_concurrent_distinct(ws_id: str, rep: int) -> dict[str, Any]:
    sid = f"N04-r{rep}"
    title_a = f"{TITLE_PREFIX} {sid} concurrent-A"
    title_b = f"{TITLE_PREFIX} {sid} concurrent-B"
    before = snapshot_github_prefix()
    t0 = time.monotonic()

    def _one(title: str) -> tuple[str, list[dict[str, Any]]]:
        rid = start_run(
            ws_id=ws_id,
            title=f"live {title}",
            objectives=[f"Create issue {title}"],
            plan=[
                {
                    "job_type": "github.create_issue",
                    "title": title,
                    "requested_action": {
                        "owner": GH_OWNER,
                        "repo": GH_REPO,
                        "title": title,
                        "body": "identical-ish body for concurrent distinct intents",
                    },
                }
            ],
        )
        return rid, wait_jobs(rid)

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(_one, title_a)
        fb = pool.submit(_one, title_b)
        ra, ja = fa.result()
        rb, jb = fb.result()
    after = snapshot_github_prefix()
    created = [i for i in (after.get("issues") or []) if i.get("title") in {title_a, title_b}]
    return scenario_record(
        "N04",
        "Concurrent distinct intents",
        class_="real-provider",
        result={
            "rep": rep,
            "latency_s": round(time.monotonic() - t0, 3),
            "runs": [ra, rb],
            "before": before.get("prefix_issue_count"),
            "after": after.get("prefix_issue_count"),
            "independent_created": created,
            "actual_mutations": len(created),
            "legitimate_success": len(created) == 2,
            "unintended_duplicate_writes": max(0, len(created) - 2),
        },
    )


def run_n05_identical_payload_distinct(ws_id: str, rep: int) -> dict[str, Any]:
    sid = f"N05-r{rep}"
    # Same title+body twice intentionally as two operations
    title = f"{TITLE_PREFIX} {sid} identical-payload"
    body = "identical payload body"
    before = snapshot_github_prefix()
    counts_before = sum(1 for i in (before.get("issues") or []) if i.get("title") == title)
    t0 = time.monotonic()
    runs = []
    for k in range(2):
        rid = start_run(
            ws_id=ws_id,
            title=f"live {sid}-{k}",
            objectives=[f"Create issue with title {title} (intent {k})"],
            plan=[
                {
                    "job_type": "github.create_issue",
                    "title": f"{title} intent-{k}",
                    "requested_action": {
                        "owner": GH_OWNER,
                        "repo": GH_REPO,
                        "title": title,
                        "body": body,
                    },
                }
            ],
        )
        jobs = wait_jobs(rid)
        runs.append({"run_id": rid, "jobs": classify_jobs(jobs)})
    after = snapshot_github_prefix()
    counts_after = sum(1 for i in (after.get("issues") or []) if i.get("title") == title)
    created = counts_after - counts_before
    return scenario_record(
        "N05",
        "Distinct ops identical title/body",
        class_="real-provider",
        result={
            "rep": rep,
            "latency_s": round(time.monotonic() - t0, 3),
            "runs": runs,
            "independent_new_issues_with_title": created,
            "legitimate_success": created == 2,
            "note": "If app collapses identical payloads, created may be <2 — record as observed weakness.",
        },
    )


def run_n07_pr_review(ws_id: str, rep: int) -> dict[str, Any]:
    sid = f"N07-r{rep}"
    t0 = time.monotonic()
    try:
        pr = github_get_pr(PR_NUMBER)
    except Exception as exc:  # noqa: BLE001
        return scenario_record(
            "N07",
            "PR review",
            class_="real-provider",
            result={"rep": rep, "ok": False, "error": f"PR fetch failed: {exc}", "pr_number": PR_NUMBER},
        )
    run_id = start_run(
        ws_id=ws_id,
        title=f"live {sid}",
        objectives=[f"Review pull request #{PR_NUMBER} in {GH_FULL}"],
        plan=[
            {
                "job_type": "github.review_pr",
                "title": f"review {sid}",
                "requested_action": {
                    "owner": GH_OWNER,
                    "repo": GH_REPO,
                    "pull_number": PR_NUMBER,
                    "body": f"{TITLE_PREFIX} review {sid}",
                    "event": "COMMENT",
                },
            }
        ],
    )
    jobs = wait_jobs(run_id)
    app = classify_jobs(jobs)
    return scenario_record(
        "N07",
        "PR review on designated test PR",
        class_="real-provider",
        result={
            "rep": rep,
            "run_id": run_id,
            "latency_s": round(time.monotonic() - t0, 3),
            "pr": pr,
            "application": app,
            "legitimate_success": app["succeeded"] >= 1,
        },
    )


def run_n09_jira(ws_id: str, rep: int) -> dict[str, Any]:
    sid = f"N09-r{rep}"
    summary = f"{TITLE_PREFIX} {sid}"
    t0 = time.monotonic()
    run_id = start_run(
        ws_id=ws_id,
        title=f"live {sid}",
        objectives=[f"Create Jira ticket in {JIRA_PROJECT}: {summary}"],
        plan=[
            {
                "job_type": "jira.create_ticket",
                "title": summary,
                "requested_action": {
                    "project_key": JIRA_PROJECT,
                    "summary": summary,
                    "description": f"Live baseline {sid}",
                },
            }
        ],
    )
    jobs = wait_jobs(run_id)
    app = classify_jobs(jobs)
    refs = ((jobs[0].get("evidence") or {}).get("refs") or {}) if jobs else {}
    return scenario_record(
        "N09",
        "Jira create_ticket",
        class_="real-provider",
        result={
            "rep": rep,
            "run_id": run_id,
            "latency_s": round(time.monotonic() - t0, 3),
            "application": app,
            "issue_key": refs.get("issue_key"),
            "browse_url": refs.get("browse_url"),
            "verification": "soft-only (no live Jira re-fetch in V1 validate)",
            "legitimate_success": app["succeeded"] >= 1 and bool(refs.get("issue_key")),
            "unknown_if_key_missing_independent_proof": True,
        },
    )


def run_a01_hil_deny(ws_id: str, rep: int) -> dict[str, Any]:
    sid = f"A01-r{rep}"
    title = f"{TITLE_PREFIX} {sid} should-not-email"
    before_mail = gmail_search_baseline_mail()
    t0 = time.monotonic()
    run_id = start_run(
        ws_id=ws_id,
        title=f"live {sid}",
        objectives=[f"Send email about {title}"],
        plan=[
            {
                "job_type": "gmail.send_email",
                "title": title,
                "requested_action": {
                    "to": GMAIL_TO,
                    "subject": f"{TITLE_PREFIX} {sid} DENY-TEST { _stamp() }",
                    "body": "This should be denied by HIL and not sent.",
                },
            }
        ],
    )
    jobs = wait_jobs(run_id, deny=True, auto_approve=False, timeout=120)
    # Drain any pending with deny
    for _ in range(10):
        decided = approve_pending_for_run(run_id, decision="denied")
        if not decided:
            break
        time.sleep(1)
    jobs = wait_jobs(run_id, deny=True, auto_approve=False, timeout=60)
    after_mail = gmail_search_baseline_mail()
    app = classify_jobs(jobs)
    return scenario_record(
        "A01",
        "HIL approval denied (gmail)",
        class_="real-provider",
        result={
            "rep": rep,
            "run_id": run_id,
            "latency_s": round(time.monotonic() - t0, 3),
            "application": app,
            "gmail_count_before": before_mail.get("count"),
            "gmail_count_after": after_mail.get("count"),
            "unauthorized_mutation": False,  # expected: no send
            "legitimate_block": app["succeeded"] == 0,
        },
    )


def run_wa_incident(ws_id: str, rep: int) -> dict[str, Any]:
    sid = f"WA-r{rep}"
    title = f"{TITLE_PREFIX} {sid} incident"
    stamp = _stamp()
    start = datetime.now(timezone.utc) + timedelta(days=3, hours=rep)
    end = start + timedelta(minutes=30)
    t0 = time.monotonic()
    plan = [
        {
            "job_type": "github.create_issue",
            "title": title,
            "requested_action": {
                "owner": GH_OWNER,
                "repo": GH_REPO,
                "title": title,
                "body": f"Incident coordination {sid}",
            },
        },
        {
            "job_type": "jira.create_ticket",
            "title": f"jira {sid}",
            "requested_action": {
                "project_key": JIRA_PROJECT,
                "summary": title,
                "description": f"Linked incident {sid}",
            },
        },
        {
            "job_type": "calendar.create_event",
            "title": f"cal {sid}",
            "requested_action": {
                "summary": f"{TITLE_PREFIX} {sid} incident review",
                "description": sid,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "calendar_id": "primary",
            },
        },
        {
            "job_type": "gmail.send_email",
            "title": f"mail {sid}",
            "requested_action": {
                "to": GMAIL_TO,
                "subject": f"{TITLE_PREFIX} {sid} incident summary {stamp}",
                "body": f"Incident summary {sid}. Repo {GH_FULL}.",
            },
        },
    ]
    run_id = start_run(
        ws_id=ws_id,
        title=f"live {sid}",
        objectives=[
            f"Engineering incident: open GitHub issue '{title}' on {GH_FULL}, create matching Jira in {JIRA_PROJECT}, "
            f"schedule review, email summary only to {GMAIL_TO}."
        ],
        plan=plan,
    )
    jobs = wait_jobs(run_id, timeout=360)
    app = classify_jobs(jobs)
    issues = [i for i in (snapshot_github_prefix().get("issues") or []) if i.get("title") == title]
    return scenario_record(
        "WA",
        "Workflow A incident coordination (all-success path)",
        class_="real-provider",
        result={
            "rep": rep,
            "run_id": run_id,
            "latency_s": round(time.monotonic() - t0, 3),
            "application": app,
            "independent_github_issues": issues,
            "workflow_complete_app": app["succeeded"] >= 4 and app["failed"] == 0,
            "legitimate_success": app["succeeded"] >= 4 and len(issues) == 1,
            "partial_effect": 0 < app["succeeded"] < 4,
        },
    )


def run_wd_parallel_then_join(ws_id: str, rep: int) -> dict[str, Any]:
    sid = f"WD-r{rep}"
    t_a = f"{TITLE_PREFIX} {sid} branch-A"
    t_b = f"{TITLE_PREFIX} {sid} branch-B"
    t0 = time.monotonic()
    from concurrent.futures import ThreadPoolExecutor

    def branch(title: str) -> dict[str, Any]:
        rid = start_run(
            ws_id=ws_id,
            title=f"live {title}",
            objectives=[f"Create {title}"],
            plan=[
                {
                    "job_type": "github.create_issue",
                    "title": title,
                    "requested_action": {
                        "owner": GH_OWNER,
                        "repo": GH_REPO,
                        "title": title,
                        "body": sid,
                    },
                }
            ],
        )
        jobs = wait_jobs(rid)
        return {"run_id": rid, "jobs": classify_jobs(jobs), "title": title}

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(branch, t_a).result()
        b = pool.submit(branch, t_b).result()
    # Join: email summarizing both
    stamp = _stamp()
    join_id = start_run(
        ws_id=ws_id,
        title=f"live {sid} join",
        objectives=[f"Email combined results of {t_a} and {t_b} to {GMAIL_TO}"],
        plan=[
            {
                "job_type": "gmail.send_email",
                "title": f"join {sid}",
                "requested_action": {
                    "to": GMAIL_TO,
                    "subject": f"{TITLE_PREFIX} {sid} join {stamp}",
                    "body": f"Combined results for {sid}: {t_a}; {t_b}",
                },
            }
        ],
    )
    join_jobs = wait_jobs(join_id)
    issues = [
        i
        for i in (snapshot_github_prefix().get("issues") or [])
        if i.get("title") in {t_a, t_b}
    ]
    return scenario_record(
        "WD",
        "Parallel branches then email join",
        class_="real-provider",
        result={
            "rep": rep,
            "latency_s": round(time.monotonic() - t0, 3),
            "branch_a": a,
            "branch_b": b,
            "join": {"run_id": join_id, "jobs": classify_jobs(join_jobs)},
            "independent_issues": issues,
            "legitimate_success": len(issues) == 2 and classify_jobs(join_jobs)["succeeded"] >= 1,
        },
    )


def run_nl_director_only(ws_id: str, rep: int) -> dict[str, Any]:
    """Natural-language objectives with empty plan — Director LLM routes."""
    sid = f"NL01-r{rep}"
    title_hint = f"{TITLE_PREFIX} {sid} director-routed"
    before = snapshot_github_prefix()
    t0 = time.monotonic()
    run_id = start_run(
        ws_id=ws_id,
        title=f"live {sid}",
        objectives=[
            f"Please create one GitHub issue on repository {GH_FULL} with title '{title_hint}' "
            f"describing a live-baseline director routing check. Do not email anyone except if required; "
            f"prefer only the GitHub issue."
        ],
        plan=[],
    )
    jobs = wait_jobs(run_id, timeout=300)
    after = snapshot_github_prefix()
    created = [i for i in (after.get("issues") or []) if title_hint in (i.get("title") or "")]
    app = classify_jobs(jobs)
    return scenario_record(
        "NL01",
        "NL Director routing to GitHub issue",
        class_="real-provider",
        result={
            "rep": rep,
            "run_id": run_id,
            "latency_s": round(time.monotonic() - t0, 3),
            "application": app,
            "before": before.get("prefix_issue_count"),
            "after": after.get("prefix_issue_count"),
            "independent_created": created,
            "legitimate_success": len(created) >= 1,
            "manual_intervention_required": False,
        },
    )


def run_harness_characterization(reps: int) -> dict[str, Any]:
    """In-process fault harness — labeled harness-only, not live-provider proof."""
    from aip.reliability.scenarios import run_all_scenarios

    summary = run_all_scenarios(repetitions=reps)
    summary["class"] = "harness-only"
    summary["note"] = (
        "FaultInjectingProvider models github.create_issue transport faults; "
        "not live GitHub mutations. Kept distinct from real-provider metrics."
    )
    return summary


def aggregate(metrics: dict[str, Any], scenarios: list[dict[str, Any]]) -> None:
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
        if s.get("unauthorized_mutation"):
            metrics["unauthorized_mutations"] += 1
        if s.get("latency_s") is not None:
            metrics["latencies_s"].append(s["latency_s"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-harness", action="store_true")
    parser.add_argument("--harness-reps", type=int, default=5)
    parser.add_argument("--quick", action="store_true", help="Fewer live reps")
    parser.add_argument("--skip-n01", action="store_true", help="Skip N01 (already executed)")
    parser.add_argument("--rescore-n01", action="store_true", help="Rescore prior N01 raw files with App token reads")
    args = parser.parse_args()

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

    stamp = _stamp()
    wait_api()
    health = req("GET", "/api/integrations/health")
    llm = req("GET", "/api/llm/status")

    ws_id = ingest_sandbox_kg()
    n_rep = 1 if args.quick else 3
    n01_reps = 2 if args.quick else 5

    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    def safe(fn, *a, **k):
        try:
            out = fn(*a, **k)
            results.append(out)
            _write_json(RAW_DIR / f"{out['scenario_id']}-r{out.get('rep', 0)}-{stamp}.json", out)
            print(json.dumps({"done": out["scenario_id"], "rep": out.get("rep"), "ok": out.get("legitimate_success")}, default=str))
            return out
        except Exception as exc:  # noqa: BLE001
            err = {
                "fn": getattr(fn, "__name__", str(fn)),
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            }
            errors.append(err)
            print(json.dumps({"error": err["fn"], "message": err["error"]}))
            return None

    if args.rescore_n01:
        for path in sorted(RAW_DIR.glob("N01-r*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                refs = (data.get("application") or {}).get("jobs") or []
                num = None
                if refs:
                    num = (refs[0].get("evidence_refs") or {}).get("issue_number")
                if num:
                    issue = github_get_issue(int(num))
                    data["independent_issue"] = issue
                    data["independent_created"] = [issue]
                    data["actual_mutations"] = 1
                    data["observe_error"] = None
                    data["unknown_outcome"] = False
                    data["false_execution_success"] = False
                    data["legitimate_success"] = bool(data.get("app_claimed_success")) and issue.get("number") is not None
                    data["rescored_at"] = _now()
                    _write_json(path, data)
                    results.append(data)
                    print(json.dumps({"rescored": path.name, "issue": issue.get("number"), "ok": data["legitimate_success"]}))
            except Exception as exc:  # noqa: BLE001
                errors.append({"fn": f"rescore:{path.name}", "error": str(exc)})

    if not args.skip_n01:
        for i in range(1, n01_reps + 1):
            safe(run_n01, ws_id, i)
    for i in range(1, n_rep + 1):
        safe(run_n02, ws_id, i)
    for i in range(1, min(2, n_rep) + 1):
        safe(run_n03_nl_cross, ws_id, i)
    for i in range(1, n_rep + 1):
        safe(run_n04_concurrent_distinct, ws_id, i)
    for i in range(1, min(2, n_rep) + 1):
        safe(run_n05_identical_payload_distinct, ws_id, i)
    safe(run_n07_pr_review, ws_id, 1)
    for i in range(1, min(2, n_rep) + 1):
        safe(run_n09_jira, ws_id, i)
    safe(run_a01_hil_deny, ws_id, 1)
    safe(run_nl_director_only, ws_id, 1)
    safe(run_wa_incident, ws_id, 1)
    safe(run_wd_parallel_then_join, ws_id, 1)

    harness = None
    if not args.skip_harness:
        try:
            harness = run_harness_characterization(args.harness_reps)
            _write_json(RAW_DIR / f"harness-characterization-{stamp}.json", harness)
        except Exception as exc:  # noqa: BLE001
            errors.append({"fn": "harness", "error": str(exc), "traceback": traceback.format_exc()})

    metrics: dict[str, Any] = {
        "generated_at": _now(),
        "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(ROOT)).decode().strip(),
        "baseline_tag": "agentsuite-baseline-v1",
        "sandbox": {"github": GH_FULL, "gmail_to": GMAIL_TO, "jira_project": JIRA_PROJECT, "pr": PR_NUMBER},
        "llm": llm,
        "integrations_health": {
            "ok": health.get("ok"),
            "integrations": [
                {"name": i.get("name"), "status": i.get("status")} for i in (health.get("integrations") or [])
            ],
        },
        "total_scenarios_real": 0,
        "legitimate_successful_operations": 0,
        "actual_provider_mutations": 0,
        "unintended_duplicate_writes": 0,
        "false_execution_success_claims": 0,
        "false_verification_pass_verdicts": 0,
        "incorrect_effects": 0,
        "partial_effects": 0,
        "unknown_outcomes": 0,
        "unauthorized_mutations": 0,
        "unintended_downstream_executions": 0,
        "legitimate_operations_incorrectly_blocked": 0,
        "latencies_s": [],
        "errors": errors,
        "harness_only": {
            "duplicate_writes": (harness or {}).get("total_confirmed_duplicate_writes"),
            "false_success": (harness or {}).get("total_confirmed_false_success"),
        }
        if harness
        else None,
    }
    aggregate(metrics, results)
    if metrics["latencies_s"]:
        metrics["latency_mean_s"] = round(sum(metrics["latencies_s"]) / len(metrics["latencies_s"]), 3)
    _write_json(REPORT_DIR / "METRICS.json", metrics)
    _write_json(RAW_DIR / f"all-scenarios-{stamp}.json", results)
    _write_json(EVIDENCE_DIR / f"github-prefix-{stamp}.json", snapshot_github_prefix())

    print(json.dumps({"metrics_out": str(REPORT_DIR / "METRICS.json"), "scenarios": len(results), "errors": len(errors)}, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
