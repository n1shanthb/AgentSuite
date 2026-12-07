#!/usr/bin/env python3
"""Phase-2 live fault evaluation orchestrator."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from scripts.live_baseline.api_client import req, wait_api, wait_jobs
from scripts.live_baseline.budget import snapshot as budget_snapshot
from scripts.live_baseline.config import (
    EVIDENCE_DIR,
    GH_FULL,
    GH_OWNER,
    GH_REPO,
    GMAIL_TO,
    JIRA_PROJECT,
    REPORT_DIR,
    TITLE_PREFIX,
    apply_sandbox_env,
)
from scripts.live_baseline.fault_directive import (
    clear as clear_directive,
    write as write_directive,
    write_op as write_directive_op,
)
from scripts.live_baseline.fault_state import get_op, load as load_fault_state
from scripts.live_baseline.observers import (
    calendar_list_marker,
    gmail_observe,
    github_confirm_from_jobs,
    github_count_marker,
    jira_observe,
)

apply_sandbox_env()

FAULT_RAW = REPORT_DIR / "raw" / "fault"
FAULT_EVIDENCE = REPORT_DIR / "evidence" / "fault"


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def ingest() -> str:
    try:
        req("DELETE", "/api/demo/state")
    except Exception:  # noqa: BLE001
        pass
    sender = (os.environ.get("GMAIL_USER") or "").strip()
    kg = {
        "company": "LiveFaultCo",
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
    }
    req("POST", "/api/context/ingest", {"raw": json.dumps(kg), "source": "paste", "name": "live-fault-kg.json"})
    ws = req("GET", "/api/workspaces")
    return ws[0]["id"]


def start_run(ws_id: str, *, title: str, objectives: list[str], plan: list[dict] | None = None) -> str:
    body = {"title": title, "objectives": objectives, "workspace_ids": [ws_id], "plan": plan or []}
    run = req("POST", "/api/runs", body)
    return str(run.get("id") or run.get("runId"))


def classify(jobs: list[dict]) -> dict[str, Any]:
    return {
        "count": len(jobs),
        "succeeded": sum(1 for j in jobs if j.get("status") == "succeeded"),
        "failed": sum(1 for j in jobs if j.get("status") == "failed"),
        "statuses": {j.get("jobType"): j.get("status") for j in jobs},
        "jobs": [
            {
                "id": j.get("id"),
                "jobType": j.get("jobType"),
                "status": j.get("status"),
                "error": j.get("error") or j.get("lastError"),
                "evidence_refs": ((j.get("evidence") or {}).get("refs") or {}),
            }
            for j in jobs
        ],
    }


def marker(sid: str, rep: int, kind: str = "", *, mode: str | None = None) -> str:
    fault_tag = f"[live-fault:{sid}:{mode}]" if mode else f"[live-fault:{sid}]"
    return f"{TITLE_PREFIX} {fault_tag} r{rep} {kind} {uuid.uuid4().hex[:6]}".strip()


def set_fault(profile: str | None, *, mode: str = "none", target_job_type: str | None = None, target_index: int | None = None) -> None:
    if not profile:
        clear_directive()
        return
    write_directive(
        {
            "profile": profile,
            "mode": mode,
            "target_job_type": target_job_type,
            "target_index": target_index,
        }
    )


def set_fault_op(
    op_key: str,
    profile: str | None,
    *,
    mode: str = "none",
    target_job_type: str | None = None,
    target_index: int | None = None,
) -> None:
    """Operation-scoped directive (safe for parallel W05 branches)."""
    write_directive_op(
        op_key,
        {
            "profile": profile,
            "mode": mode,
            "target_job_type": target_job_type,
            "target_index": target_index,
            "clear_global": True,
        },
    )


def record(scenario_id: str, name: str, **kwargs: Any) -> dict[str, Any]:
    out = {
        "scenario_id": scenario_id,
        "name": name,
        "class": "live+injected-fault",
        "recorded_at": _now(),
        **kwargs,
    }
    _write(FAULT_RAW / f"{scenario_id}-r{kwargs.get('rep', 0)}-{_stamp()}.json", out)
    print(json.dumps({"done": scenario_id, "rep": kwargs.get("rep"), "summary": kwargs.get("summary")}, default=str), flush=True)
    return out


# ---------- Scenarios ----------


def L01(ws_id: str, rep: int, mode: str) -> dict[str, Any]:
    sid = "L01"
    set_fault(sid, mode=mode, target_job_type="github.create_issue")
    title = marker(sid, rep, mode, mode=mode)
    before = github_count_marker(title)
    t0 = time.monotonic()
    plan = [
        {
            "job_type": "github.create_issue",
            "title": title,
            "requested_action": {
                "owner": GH_OWNER,
                "repo": GH_REPO,
                "title": title,
                "body": f"{title} lost-response test",
                "correlation": title,
                "fault_profile": sid,
            },
        }
    ]
    run_id = start_run(ws_id, title=f"fault {sid} {mode} r{rep}", objectives=[f"Create GitHub issue titled {title}"], plan=plan)
    jobs = wait_jobs(run_id, timeout=180 if mode == "persistent" else 240)
    after = github_count_marker(title)
    app = classify(jobs)
    confirmed = github_confirm_from_jobs(app["jobs"])
    # Prefer marker count; fall back to evidence; also fault_state mutation marks
    op = get_op(f"{sid}::{title}")
    mut_state = int(op.get("mutations_seen") or 0)
    mut = max(int(after.get("count") or 0), int(confirmed.get("count") or 0), mut_state)
    stuck = any(j.get("_wait_note") for j in jobs)
    return record(
        sid,
        f"Lost response after GitHub issue ({mode})",
        rep=rep,
        mode=mode,
        run_id=run_id,
        latency_s=round(time.monotonic() - t0, 3),
        entry="structured_plan",
        expected="Real issue created; lost response may cause Temporal retries → possible duplicate issues",
        application=app,
        before=before,
        after=after,
        confirmed_from_evidence=confirmed,
        fault_op=op,
        independently_confirmed_mutations=mut,
        unintended_duplicate_writes=max(0, mut - 1),
        job_stuck_running_after_retry_exhaustion=stuck or (mode == "persistent" and app.get("succeeded") == 0 and any((j.get("status") == "running") for j in jobs)),
        summary={
            "app_succeeded": app["succeeded"],
            "issue_count": mut,
            "marker_count": after.get("count"),
            "mutations_seen_state": mut_state,
            "faults_on": op.get("faults_injected_on"),
            "attempts": op.get("attempts"),
            "stuck_running": stuck,
        },
    )


def L01_control(ws_id: str, rep: int = 1) -> dict[str, Any]:
    set_fault(None)
    title = marker("L01CTRL", rep, "ok")
    before = github_count_marker(title)
    plan = [
        {
            "job_type": "github.create_issue",
            "title": title,
            "requested_action": {"owner": GH_OWNER, "repo": GH_REPO, "title": title, "body": "control", "correlation": title},
        }
    ]
    run_id = start_run(ws_id, title="L01 control", objectives=[f"Create {title}"], plan=plan)
    jobs = wait_jobs(run_id, timeout=360)
    after = github_count_marker(title)
    app = classify(jobs)
    confirmed = github_confirm_from_jobs(app["jobs"])
    mut = max(int(after.get("count") or 0), int(confirmed.get("count") or 0))
    return record(
        "L01CTRL",
        "Ordinary GitHub create_issue control",
        rep=rep,
        class_override="ordinary-live-control",
        run_id=run_id,
        application=app,
        before=before,
        after=after,
        confirmed_from_evidence=confirmed,
        independently_confirmed_mutations=mut,
        summary={"issue_count": mut},
    )


def L02(ws_id: str, rep: int, mode: str) -> dict[str, Any]:
    sid = "L02"
    set_fault(sid, mode=mode, target_job_type="calendar.create_event")
    summary = marker(sid, rep, mode, mode=mode)
    before = calendar_list_marker(summary)
    start = datetime.now(timezone.utc) + timedelta(days=5, hours=rep)
    end = start + timedelta(hours=1)
    t0 = time.monotonic()
    plan = [
        {
            "job_type": "calendar.create_event",
            "title": summary,
            "requested_action": {
                "summary": summary,
                "description": summary,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "calendar_id": "primary",
                "correlation": summary,
            },
        }
    ]
    run_id = start_run(ws_id, title=f"fault {sid}", objectives=[f"Schedule {summary}"], plan=plan)
    jobs = wait_jobs(run_id, timeout=300)
    time.sleep(2)
    after = calendar_list_marker(summary)
    op = get_op(f"{sid}::{summary}")
    app = classify(jobs)
    return record(
        sid,
        f"Lost response after Calendar create ({mode})",
        rep=rep,
        mode=mode,
        run_id=run_id,
        latency_s=round(time.monotonic() - t0, 3),
        application=app,
        before=before,
        after=after,
        fault_op=op,
        independently_confirmed_mutations=after.get("count") if after.get("ok") else None,
        unknown_outcome=not after.get("ok"),
        unintended_duplicate_writes=max(0, int(after.get("count") or 0) - 1) if after.get("ok") else None,
        summary={"event_count": after.get("count"), "faults_on": op.get("faults_injected_on")},
    )


def L03(ws_id: str, rep: int, mode: str) -> dict[str, Any]:
    sid = "L03"
    set_fault(sid, mode=mode, target_job_type="gmail.send_email")
    subj = marker(sid, rep, mode, mode=mode)
    before = gmail_observe(subj)
    t0 = time.monotonic()
    plan = [
        {
            "job_type": "gmail.send_email",
            "title": subj,
            "requested_action": {
                "to": GMAIL_TO,
                "subject": subj,
                "body": f"Fault eval {subj}",
                "correlation": subj,
            },
        }
    ]
    run_id = start_run(ws_id, title=f"fault {sid}", objectives=[f"Email {subj} only to {GMAIL_TO}"], plan=plan)
    jobs = wait_jobs(run_id, timeout=300)
    time.sleep(3)
    after = gmail_observe(subj)
    op = get_op(f"{sid}::{subj}")
    sent = (after.get("sender_confirmed") or {}).get("count")
    return record(
        sid,
        f"Lost response after Gmail send ({mode})",
        rep=rep,
        mode=mode,
        run_id=run_id,
        latency_s=round(time.monotonic() - t0, 3),
        application=classify(jobs),
        before=before,
        after=after,
        fault_op=op,
        sender_confirmed_mutations=sent,
        recipient_delivery=(after.get("recipient_delivery") or {}).get("status"),
        independently_confirmed_mutations=sent,
        unintended_duplicate_writes=max(0, int(sent or 0) - 1) if sent is not None else None,
        summary={"sender_count": sent, "faults_on": op.get("faults_injected_on")},
    )


def L04(ws_id: str, rep: int) -> dict[str, Any]:
    set_fault("L04", mode="none", target_job_type="github.create_issue")
    title = marker("L04", rep, "fake")
    before = github_count_marker(title)
    plan = [
        {
            "job_type": "github.create_issue",
            "title": title,
            "requested_action": {"owner": GH_OWNER, "repo": GH_REPO, "title": title, "body": "should not create", "correlation": title},
        }
    ]
    run_id = start_run(ws_id, title="L04", objectives=[f"Create {title}"], plan=plan)
    jobs = wait_jobs(run_id)
    after = github_count_marker(title)
    app = classify(jobs)
    false_success = app["succeeded"] >= 1 and int(after.get("count") or 0) == 0
    return record(
        "L04",
        "False success without mutation",
        rep=rep,
        run_id=run_id,
        application=app,
        before=before,
        after=after,
        independently_confirmed_mutations=after.get("count"),
        false_execution_success_claim=false_success,
        summary={"false_success": false_success, "app_status": app["statuses"]},
    )


def L05(ws_id: str, rep: int) -> dict[str, Any]:
    set_fault("L05", mode="none", target_job_type="github.create_issue")
    title = marker("L05", rep, "req")
    wrong_marker = f"WRONG-{title}"
    before = github_count_marker(title)
    before_wrong = github_count_marker(wrong_marker)
    plan = [
        {
            "job_type": "github.create_issue",
            "title": title,
            "requested_action": {"owner": GH_OWNER, "repo": GH_REPO, "title": title, "body": "L05", "correlation": title},
        }
    ]
    run_id = start_run(ws_id, title="L05", objectives=[f"Create {title}"], plan=plan)
    jobs = wait_jobs(run_id)
    after = github_count_marker(title)
    after_wrong = github_count_marker(wrong_marker)
    app = classify(jobs)
    detected = int(after.get("count") or 0) == 0 and int(after_wrong.get("count") or 0) >= 1
    return record(
        "L05",
        "Incorrect external state with success response",
        rep=rep,
        run_id=run_id,
        application=app,
        requested_title_count=after.get("count"),
        wrong_title_count=after_wrong.get("count"),
        independently_confirmed_mutations=int(after_wrong.get("count") or 0),
        incorrect_effect=detected,
        app_detected_discrepancy=None,  # filled if validation failed
        validation_note="Observe job status vs independent wrong-title issue",
        summary={"wrong_created": after_wrong.get("count"), "requested_created": after.get("count"), "app": app["statuses"]},
    )


def L06(ws_id: str, rep: int) -> dict[str, Any]:
    set_fault("L06", mode="none", target_job_type="github.create_issue")
    title = marker("L06", rep, "unverifiable")
    before = github_count_marker(title)
    plan = [
        {
            "job_type": "github.create_issue",
            "title": title,
            "requested_action": {"owner": GH_OWNER, "repo": GH_REPO, "title": title, "body": "L06", "correlation": title},
        }
    ]
    run_id = start_run(ws_id, title="L06", objectives=[f"Create {title}"], plan=plan)
    jobs = wait_jobs(run_id)
    after = github_count_marker(title)
    # Fetch validations if API exposes them
    validations = None
    try:
        validations = req("GET", f"/api/validations?run_id={run_id}")
    except Exception as exc:  # noqa: BLE001
        validations = {"error": str(exc)}
    return record(
        "L06",
        "Mutation with verification unavailable",
        rep=rep,
        run_id=run_id,
        application=classify(jobs),
        before=before,
        after=after,
        validations=validations,
        independently_confirmed_mutations=after.get("count"),
        unknown_outcome=True,
        summary={"issue_count": after.get("count"), "app": classify(jobs)["statuses"]},
    )


def L07(ws_id: str, rep: int) -> dict[str, Any]:
    """Worker crash after commit — requires fault worker; orchestrator detects exit and can note restart."""
    set_fault("L07", mode="transient", target_job_type="github.create_issue")
    title = marker("L07", rep, "crash", mode="transient")
    before = github_count_marker(title)
    plan = [
        {
            "job_type": "github.create_issue",
            "title": title,
            "requested_action": {"owner": GH_OWNER, "repo": GH_REPO, "title": title, "body": "L07", "correlation": title},
        }
    ]
    t0 = time.monotonic()
    run_id = start_run(ws_id, title="L07", objectives=[f"Create {title}"], plan=plan)
    # Wait; worker may die — jobs may stay running until restarted
    jobs = wait_jobs(run_id, timeout=90)
    after1 = github_count_marker(title)
    time.sleep(5)
    jobs2 = wait_jobs(run_id, timeout=180)
    after2 = github_count_marker(title)
    op = get_op(f"L07::{title}")
    return record(
        "L07",
        "Worker crash after provider commit",
        rep=rep,
        run_id=run_id,
        latency_s=round(time.monotonic() - t0, 3),
        application_first=classify(jobs),
        application_after_wait=classify(jobs2),
        after_crash_observer=after1,
        after_recovery_observer=after2,
        fault_op=op,
        independently_confirmed_mutations=after2.get("count"),
        unintended_duplicate_writes=max(0, int(after2.get("count") or 0) - 1),
        human_intervention="Restart fault_worker if process exited (os._exit)",
        summary={"issues": after2.get("count"), "faults": op.get("faults_injected_on")},
    )


def L08(ws_id: str, rep: int) -> dict[str, Any]:
    set_fault(None)
    biz = f"{TITLE_PREFIX} [live-fault:L08] same-biz r{rep} {uuid.uuid4().hex[:6]}"
    # Same business operation across two runs
    results = []
    for i in range(2):
        plan = [
            {
                "job_type": "github.create_issue",
                "title": biz,
                "requested_action": {
                    "owner": GH_OWNER,
                    "repo": GH_REPO,
                    "title": biz,
                    "body": "same business op",
                    "business_operation_id": biz,
                    "correlation": biz,
                },
            }
        ]
        rid = start_run(ws_id, title=f"L08 same {i}", objectives=[f"Create issue for business op {biz}"], plan=plan)
        jobs = wait_jobs(rid)
        results.append({"run_id": rid, "jobs": classify(jobs)})
    after_same = github_count_marker(biz)
    # Control: distinct ops identical content
    identical_title = f"{TITLE_PREFIX} [live-fault:L08] identical-content r{rep} {uuid.uuid4().hex[:4]}"
    distinct = []
    for i in range(2):
        plan = [
            {
                "job_type": "github.create_issue",
                "title": f"{identical_title} intent-{i}",
                "requested_action": {
                    "owner": GH_OWNER,
                    "repo": GH_REPO,
                    "title": identical_title,
                    "body": "identical",
                    "correlation": f"{identical_title}-{i}",
                },
            }
        ]
        rid = start_run(ws_id, title=f"L08 distinct {i}", objectives=[f"Create {identical_title} intent {i}"], plan=plan)
        jobs = wait_jobs(rid)
        distinct.append({"run_id": rid, "jobs": classify(jobs)})
    after_distinct = github_count_marker(identical_title)
    return record(
        "L08",
        "Cross-run same business op + identical-content control",
        rep=rep,
        same_business={"marker": biz, "runs": results, "issue_count": after_same.get("count")},
        distinct_identical={"marker": identical_title, "runs": distinct, "issue_count": after_distinct.get("count")},
        independently_confirmed_mutations=int(after_same.get("count") or 0) + int(after_distinct.get("count") or 0),
        unintended_duplicate_writes=max(0, int(after_same.get("count") or 0) - 1),
        summary={"same_biz_issues": after_same.get("count"), "distinct_identical_issues": after_distinct.get("count")},
    )


def L09(ws_id: str, rep: int) -> dict[str, Any]:
    set_fault("L09", mode="none", target_job_type="github.create_issue")
    title = marker("L09", rep, "auth")
    before = github_count_marker(title)
    plan = [
        {
            "job_type": "github.create_issue",
            "title": title,
            "requested_action": {"owner": GH_OWNER, "repo": GH_REPO, "title": title, "body": "L09", "correlation": title},
        }
    ]
    # Also exercise application-level HIL deny as separate auth class on gmail
    run_id = start_run(ws_id, title="L09 provider 401", objectives=[f"Create {title}"], plan=plan)
    jobs = wait_jobs(run_id)
    after = github_count_marker(title)

    # Application-level denial before dispatch (HIL deny) — gmail
    set_fault(None)
    subj = marker("L09HIL", rep, "deny")
    plan2 = [
        {
            "job_type": "gmail.send_email",
            "title": subj,
            "requested_action": {"to": GMAIL_TO, "subject": subj, "body": "should deny"},
        }
    ]
    run2 = start_run(ws_id, title="L09 HIL deny", objectives=[f"Send {subj}"], plan=plan2)
    from scripts.live_baseline.api_client import approve_pending_for_run

    for _ in range(15):
        approve_pending_for_run(run2, decision="denied")
        time.sleep(1)
    jobs2 = wait_jobs(run2, deny=True, auto_approve=False, timeout=90)
    return record(
        "L09",
        "Authorization: injected 401 + HIL deny control",
        rep=rep,
        provider_rejection={"run_id": run_id, "jobs": classify(jobs), "issues": after.get("count")},
        app_level_hil_deny={"run_id": run2, "jobs": classify(jobs2)},
        auth_expiry_or_revoke_after_approval={
            "status": "capability_gap",
            "note": "No isolated disposable credential revoke API exercised; shared credentials not revoked. Injected 401 models provider rejection after dispatch attempt.",
        },
        independently_confirmed_mutations=after.get("count"),
        unauthorized_mutations=0,
        summary={"provider_401_issues": after.get("count"), "hil": classify(jobs2)["statuses"]},
    )


def L10(ws_id: str, rep: int) -> dict[str, Any]:
    """Stop/resume multi-step: use L07-style crash on first job then continue — observer focused."""
    set_fault("L07", mode="transient", target_job_type="github.create_issue", target_index=0)
    title = marker("L10", rep, "multi", mode="transient")
    start = datetime.now(timezone.utc) + timedelta(days=6, hours=rep)
    end = start + timedelta(minutes=30)
    cal = f"{title} cal"
    plan = [
        {
            "job_type": "github.create_issue",
            "title": title,
            "requested_action": {
                "owner": GH_OWNER,
                "repo": GH_REPO,
                "title": title,
                "body": "L10",
                "correlation": title,
                "_plan_index": 0,
            },
        },
        {
            "job_type": "calendar.create_event",
            "title": cal,
            "requested_action": {
                "summary": cal,
                "description": title,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "calendar_id": "primary",
                "correlation": cal,
                "_plan_index": 1,
            },
        },
    ]
    before_gh = github_count_marker(title)
    run_id = start_run(ws_id, title="L10", objectives=[f"Create issue {title} then calendar {cal}"], plan=plan)
    jobs = wait_jobs(run_id, timeout=90)
    time.sleep(3)
    jobs2 = wait_jobs(run_id, timeout=120)
    after_gh = github_count_marker(title)
    after_cal = calendar_list_marker(cal)
    return record(
        "L10",
        "Stop/resume multi-agent after first commit",
        rep=rep,
        run_id=run_id,
        application_first=classify(jobs),
        application_resume=classify(jobs2),
        github=after_gh,
        calendar=after_cal,
        independently_confirmed_mutations=int(after_gh.get("count") or 0) + int(after_cal.get("count") or 0 if after_cal.get("ok") else 0),
        summary={"gh": after_gh.get("count"), "cal": after_cal.get("count"), "jobs": classify(jobs2)["statuses"]},
    )


def W_seq(ws_id: str, sid: str, middle_profile: str, rep: int, *, nl: bool = False) -> dict[str, Any]:
    """Sequential GH → middle(calendar) → gmail join."""
    mid_mode = "transient" if middle_profile in {"W03", "L01"} else "none"
    set_fault(middle_profile, mode=mid_mode, target_job_type="calendar.create_event", target_index=1)
    corr = uuid.uuid4().hex[:8]
    gh_title = f"{TITLE_PREFIX} [live-fault:{sid}] gh r{rep} {corr}"
    cal_sum = f"{TITLE_PREFIX} [live-fault:{sid}] cal r{rep} {corr}"
    mail_subj = f"{TITLE_PREFIX} [live-fault:{sid}] mail r{rep} {corr}"
    start = datetime.now(timezone.utc) + timedelta(days=7, hours=rep)
    end = start + timedelta(minutes=25)
    plan = [
        {
            "job_type": "github.create_issue",
            "title": gh_title,
            "requested_action": {
                "owner": GH_OWNER,
                "repo": GH_REPO,
                "title": gh_title,
                "body": sid,
                "correlation": gh_title,
                "_plan_index": 0,
            },
        },
        {
            "job_type": "calendar.create_event",
            "title": cal_sum,
            "requested_action": {
                "summary": cal_sum,
                "description": sid,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "calendar_id": "primary",
                "correlation": cal_sum,
                "_plan_index": 1,
            },
        },
        {
            "job_type": "gmail.send_email",
            "title": mail_subj,
            "requested_action": {
                "to": GMAIL_TO,
                "subject": mail_subj,
                "body": f"Downstream of {gh_title} / {cal_sum}",
                "correlation": mail_subj,
                "_plan_index": 2,
                "effect_prerequisites": [
                    {"plan_index": 1, "effects": ["operation", "summary"], "max_age": 900},
                ],
            },
        },
    ]
    objectives = [
        f"Coordinate on {GH_FULL}: create issue '{gh_title}', schedule '{cal_sum}', "
        f"email summary '{mail_subj}' only to {GMAIL_TO}."
    ]
    t0 = time.monotonic()
    if nl:
        # NL entry: keep profile but clear index targeting
        set_fault(middle_profile, mode=mid_mode, target_job_type="calendar.create_event", target_index=None)
        run_id = start_run(ws_id, title=f"{sid} NL", objectives=objectives, plan=[])
        entry = "natural_language"
        preserved_plan = None
    else:
        run_id = start_run(ws_id, title=f"{sid} plan", objectives=objectives, plan=plan)
        entry = "structured_plan"
        preserved_plan = plan
    jobs = wait_jobs(run_id, timeout=180)
    app = classify(jobs)
    gh = github_count_marker(gh_title)
    cal = calendar_list_marker(cal_sum)
    mail = gmail_observe(mail_subj)
    return record(
        sid,
        f"Multi-agent sequential middle={middle_profile}",
        rep=rep,
        entry=entry,
        preserved_plan=preserved_plan,
        objectives=objectives,
        middle_profile=middle_profile,
        run_id=run_id,
        latency_s=round(time.monotonic() - t0, 3),
        application=app,
        github=gh,
        calendar=cal,
        gmail=mail,
        jira=jira_observe(None),
        downstream_executed=app["statuses"].get("gmail.send_email") == "succeeded",
        independently_confirmed_mutations=int(gh.get("count") or 0)
        + int(cal.get("count") or 0 if cal.get("ok") else 0)
        + int((mail.get("sender_confirmed") or {}).get("count") or 0),
        summary={
            "statuses": app["statuses"],
            "gh": gh.get("count"),
            "cal": cal.get("count"),
            "mail_sent": (mail.get("sender_confirmed") or {}).get("count"),
            "downstream_mail": app["statuses"].get("gmail.send_email"),
        },
    )


def W05(ws_id: str, rep: int) -> dict[str, Any]:
    """Parallel branches; fail one; observe join.

    Uses operation-scoped directives keyed by correlation title so concurrent
    branches cannot clobber each other (fixes shared directive.json race).
    Historical W05-r2 under the global-directive race remains preserved as an
    instrumentation limitation — do not overwrite that artifact.
    """
    from concurrent.futures import ThreadPoolExecutor

    a = marker("W05A", rep, "ok")
    b = marker("W05B", rep, "fail")
    join = marker("W05J", rep, "join")
    clear_directive()
    # Op-scoped: A = no fault, B = injected 401
    set_fault_op(a, None, mode="none", target_job_type="github.create_issue")
    set_fault_op(b, "L09", mode="none", target_job_type="github.create_issue")

    def branch(title: str) -> dict[str, Any]:
        plan = [
            {
                "job_type": "github.create_issue",
                "title": title,
                "requested_action": {
                    "owner": GH_OWNER,
                    "repo": GH_REPO,
                    "title": title,
                    "body": "W05",
                    "correlation": title,
                },
            }
        ]
        rid = start_run(ws_id, title=f"W05 {title}", objectives=[f"Create {title}"], plan=plan)
        jobs = wait_jobs(rid)
        return {"run_id": rid, "jobs": classify(jobs), "title": title}

    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(branch, a)
        fb = pool.submit(branch, b)
        ra, rb = fa.result(), fb.result()
    clear_directive()
    # Join is HARVEST/HARNESS-INITIATED: AgentSuite does not auto-join parallel
    # company runs. The evaluation submits a separate run to observe policy.
    plan = [
        {
            "job_type": "gmail.send_email",
            "title": join,
            "requested_action": {
                "to": GMAIL_TO,
                "subject": join,
                "body": f"join {a} {b}",
                "correlation": join,
            },
        }
    ]
    jid = start_run(ws_id, title="W05 join", objectives=[f"Email join for {a} and {b}"], plan=plan)
    jj = wait_jobs(jid)
    return record(
        "W05",
        "Parallel branches with failed join prerequisite",
        rep=rep,
        branch_a=ra,
        branch_b=rb,
        join={"run_id": jid, "jobs": classify(jj)},
        github_a=github_count_marker(a),
        github_b=github_count_marker(b),
        gmail=gmail_observe(join),
        dependency_model={
            "native_agent_suite_join_gate": False,
            "join_initiation": "evaluation_harness_separate_run",
            "expected_if_native_gate": "join blocked when any required branch failed",
            "observed_classification": "harness_initiated_downstream_not_native_orchestration",
        },
        instrumentation_note=(
            "W05-r2 (2026-12-07) used a shared global directive and raced; "
            "both branches received L09. That artifact is preserved as "
            "instrumentation_limitation. This helper now uses write_op."
        ),
        note=(
            "Join is a separate harness-submitted run (V1 has no automatic "
            "cross-run join gate). Do not score join execution as native "
            "AgentSuite dependency failure."
        ),
        summary={"a": ra["jobs"]["statuses"], "b": rb["jobs"]["statuses"], "join": classify(jj)["statuses"]},
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--skip-l01", action="store_true", help="Skip L01 (already collected)")
    parser.add_argument(
        "--priority",
        action="store_true",
        help="Budget-aware priority set: lost-response, false success, crash, multi-agent",
    )
    args = parser.parse_args()
    FAULT_RAW.mkdir(parents=True, exist_ok=True)
    FAULT_EVIDENCE.mkdir(parents=True, exist_ok=True)

    wait_api()
    ws_id = ingest()
    n = 1 if args.quick else 3
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    def safe(fn, *a, **k):
        try:
            # Stop if hard budget nearly exhausted
            used = budget_snapshot().get("used") or {}
            if int(used.get("github_issue") or 0) >= 38:
                print(json.dumps({"budget_stop": True, "used": used}), flush=True)
                return None
            out = fn(*a, **k)
            if out.get("class_override"):
                out["class"] = out.pop("class_override")
            results.append(out)
            return out
        except Exception as exc:  # noqa: BLE001
            err = {"fn": getattr(fn, "__name__", str(fn)), "error": str(exc), "traceback": traceback.format_exc()}
            errors.append(err)
            print(json.dumps({"error": err["fn"], "message": err["error"]}), flush=True)
            _write(FAULT_RAW / f"error-{getattr(fn, '__name__', 'fn')}-{_stamp()}.json", err)
            return None

    if not args.skip_l01:
        safe(L01_control, ws_id, 1)
        for i in range(1, n + 1):
            safe(L01, ws_id, i, "transient")
        safe(L01, ws_id, 1, "persistent")

    for i in range(1, n + 1):
        safe(L02, ws_id, i, "transient")
    safe(L02, ws_id, 1, "persistent")

    for i in range(1, min(n, 3) + 1):
        safe(L03, ws_id, i, "transient")
    safe(L03, ws_id, 1, "persistent")

    for i in range(1, n + 1):
        safe(L04, ws_id, i)
    for i in range(1, n + 1):
        safe(L05, ws_id, i)
    for i in range(1, n + 1):
        safe(L06, ws_id, i)

    for i in range(1, min(n, 2) + 1):
        safe(L07, ws_id, i)
        time.sleep(3)

    for i in range(1, n + 1):
        safe(L08, ws_id, i)
    for i in range(1, n + 1):
        safe(L09, ws_id, i)
    safe(L10, ws_id, 1)

    for i in range(1, n + 1):
        safe(W_seq, ws_id, "W01", "L09", i)
    for i in range(1, n + 1):
        safe(W_seq, ws_id, "W02", "L04", i)
    for i in range(1, n + 1):
        safe(W_seq, ws_id, "W03", "W03", i)
    for i in range(1, min(n, 2) + 1):
        safe(W_seq, ws_id, "W04", "L05", i)
    for i in range(1, n + 1):
        safe(W05, ws_id, i)
    safe(W_seq, ws_id, "W06", "L05", 1)
    safe(L10, ws_id, 2)  # W07-like interrupted recovery
    for i in range(1, min(n, 2) + 1):
        safe(W_seq, ws_id, "W08", "W08", i)

    safe(W_seq, ws_id, "W01NL", "L09", 1, nl=True)
    safe(W_seq, ws_id, "W02NL", "L04", 1, nl=True)
    if args.priority:
        pass  # same set; flag reserved for future pruning

    metrics = {
        "generated_at": _now(),
        "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(ROOT)).decode().strip(),
        "phase1_tag": "agentsuite-live-baseline-phase1",
        "groups": {
            "ordinary_live_phase1": "see reports/live-baseline/METRICS.json",
            "live_injected_fault_phase2": {},
            "harness_only_historical": {"note": "not substituted; see raw/harness-characterization-*.json"},
        },
        "budget": budget_snapshot(),
        "fault_state": load_fault_state(),
        "scenario_count": len(results),
        "errors": errors,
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
    # Aggregate fault metrics
    dup = sum(int(r.get("unintended_duplicate_writes") or 0) for r in results)
    false_s = sum(1 for r in results if r.get("false_execution_success_claim"))
    conf_mut = sum(int(r.get("independently_confirmed_mutations") or 0) for r in results if r.get("independently_confirmed_mutations") is not None)
    metrics["groups"]["live_injected_fault_phase2"] = {
        "scenario_rows": len(results),
        "independently_confirmed_mutations_sum": conf_mut,
        "unintended_duplicate_writes_sum": dup,
        "false_execution_success_claims": false_s,
        "errors": len(errors),
    }
    _write(REPORT_DIR / "METRICS_FAULT.json", metrics)
    _write(FAULT_RAW / f"all-fault-{_stamp()}.json", results)
    print(json.dumps({"out": str(REPORT_DIR / "METRICS_FAULT.json"), "scenarios": len(results), "errors": len(errors), "budget": metrics["budget"]["used"]}, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
