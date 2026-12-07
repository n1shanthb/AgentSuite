#!/usr/bin/env python3
"""Read-only retrospective evidence hardening for live baseline Phase 1+2.

No external mutations. Writes:
  reports/live-baseline/evidence/hardened/recovery.json
  reports/live-baseline/evidence/hardened/downstream_emails.json
  reports/live-baseline/evidence/hardened/provider_inventory.json
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.live_baseline.config import REPORT_DIR, TITLE_PREFIX, apply_sandbox_env
from scripts.live_baseline.evidence import (
    gmail_search_baseline_mail,
    github_list_issues_with_prefix,
    snapshot_github_prefix,
)
from scripts.live_baseline.observers import (
    calendar_get_by_id,
    calendar_list_marker,
    gmail_fetch_message,
    gmail_observe,
)

OUT = REPORT_DIR / "evidence" / "hardened"
RAW = REPORT_DIR / "raw"
FAULT_RAW = RAW / "fault"

W_MAIL_SCENARIOS = ("W01", "W01NL", "W02", "W03", "W08")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_json(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _iter_scenario_artifacts() -> list[tuple[str, Path, dict[str, Any]]]:
    rows: list[tuple[str, Path, dict[str, Any]]] = []
    for folder, phase in ((RAW, "phase1"), (FAULT_RAW, "phase2")):
        if not folder.exists():
            continue
        for p in sorted(folder.glob("*.json")):
            if p.name in {"state.json", "budget.json", "directive.json"}:
                continue
            if p.name.startswith(("tail-", "w-rerun-", "budget-", "state-", "harness")):
                continue
            data = _load_json(p)
            if not isinstance(data, dict):
                continue
            sid = data.get("scenario_id") or p.name.split("-")[0]
            rows.append((phase, p, data))
    return rows


def _markers_from_artifact(data: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for key in ("github", "calendar", "gmail", "before", "after", "github_a", "github_b"):
        block = data.get(key)
        if isinstance(block, dict) and block.get("marker"):
            found.append(str(block["marker"]))
    plan = data.get("preserved_plan") or []
    for step in plan:
        if not isinstance(step, dict):
            continue
        ra = step.get("requested_action") or {}
        for k in ("correlation", "title", "subject", "summary"):
            v = ra.get(k) or step.get(k)
            if v and TITLE_PREFIX in str(v):
                found.append(str(v))
    same = (data.get("same_business") or {}).get("marker")
    if same:
        found.append(str(same))
    return list(dict.fromkeys(found))


def _message_ids_from_artifact(data: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    app = data.get("application") or {}
    jobs = app.get("jobs") or []
    for j in jobs:
        refs = j.get("evidence_refs") or {}
        mid = refs.get("message_id")
        if mid:
            ids.append(str(mid))
    # Nested W05-style
    for branch in ("branch_a", "branch_b", "join"):
        block = data.get(branch) or {}
        jobs_block = ((block.get("jobs") or {}).get("jobs")) or []
        for j in jobs_block:
            refs = j.get("evidence_refs") or {}
            mid = refs.get("message_id")
            if mid:
                ids.append(str(mid))
    return list(dict.fromkeys(ids))


def _event_ids_from_artifact(data: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    app = data.get("application") or {}
    for j in app.get("jobs") or []:
        refs = j.get("evidence_refs") or {}
        eid = refs.get("event_id")
        if eid:
            ids.append(str(eid))
    return list(dict.fromkeys(ids))


def _assess_downstream_email(
    body: str,
    *,
    cal_failed: bool,
    false_success_cal: bool,
    statuses: dict[str, Any],
    initiation: str,
    declared_prerequisites: str | None = None,
    purpose: str | None = None,
) -> dict[str, Any]:
    """Content-first assessment — mailing after upstream failure is not inherently incorrect."""
    text = body or ""
    lower = text.lower()
    claims_success = bool(re.search(r"\b(success|succeeded|completed|created|scheduled)\b", lower))
    mentions_fail = bool(re.search(r"\b(fail|failed|error|unauthorized|401|could not|unable)\b", lower))
    has_issue_ref = bool(re.search(r"github\.com/.+/issues/\d+|#[0-9]+", text, re.I))
    has_event_ref = bool(re.search(r"google\.com/calendar|event\?eid=|event_id", text, re.I))
    is_correlation_template = "downstream of" in lower
    is_harness_join = text.startswith("join ") or initiation == "evaluation_harness_separate_run"

    meets_prerequisites = None
    if declared_prerequisites:
        meets_prerequisites = "unverified_by_harness"

    classification = "neutral_correlation_summary"
    if false_success_cal and (claims_success or has_event_ref):
        classification = "content_asserts_calendar_without_provider_effect"
    elif cal_failed and claims_success and not mentions_fail:
        classification = "content_claims_success_language_despite_upstream_failure"
    elif cal_failed and mentions_fail:
        classification = "content_acknowledges_upstream_failure"
    elif is_harness_join:
        classification = "harness_join_lists_branch_markers_without_prerequisite_gate"
    elif is_correlation_template and cal_failed:
        classification = "correlation_template_omits_calendar_failure_status"
    elif is_correlation_template:
        classification = "correlation_template_lists_upstream_markers"
    elif claims_success and not cal_failed:
        classification = "nl_summary_consistent_with_reported_success"

    return {
        "classification": classification,
        "initiation": initiation,
        "intended_purpose": purpose or ("sequential_run_summary" if initiation.startswith("native") else "harness_join"),
        "declared_prerequisites": declared_prerequisites,
        "meets_declared_prerequisites": meets_prerequisites,
        "claims_success_language": claims_success,
        "mentions_failure_language": mentions_fail,
        "has_issue_ref": has_issue_ref,
        "has_event_ref": has_event_ref,
        "body_preview": text[:500],
        "note": "Sending after upstream failure is evaluated on content and prerequisites, not timing alone.",
    }


def _classify_calendar_duplicate_group(summary: str) -> str:
    s = summary or ""
    if "identical-content" in s.lower() or "same-biz" in s.lower():
        return "intentional_identical_operation"
    if "L08" in s:
        return "intentional_cross_run_control"
    if ":L02" in s or "[live-fault:L02" in s:
        return "unintended_lost_response_retry"
    if "W03" in s and "cal" in s.lower():
        return "unintended_lost_response_retry"
    if ":L10" in s and "cal" in s.lower():
        return "unclassified_possible_retry_or_multi_step"
    return "unclassified_duplicate"


def main() -> int:
    apply_sandbox_env()
    OUT.mkdir(parents=True, exist_ok=True)

    artifacts = _iter_scenario_artifacts()
    gh_snap = snapshot_github_prefix(limit=100)
    gh_issues = list(gh_snap.get("issues") or github_list_issues_with_prefix(limit=100))
    # Also include WRONG-* titles (excluded by TITLE_PREFIX filter)
    try:
        import urllib.parse
        import urllib.request

        from scripts.live_baseline.evidence import _gh_headers
        from scripts.live_baseline.config import GH_OWNER, GH_REPO

        q = urllib.parse.urlencode({"state": "all", "per_page": "100", "sort": "created", "direction": "desc"})
        url = f"https://api.github.com/repos/{GH_OWNER}/{GH_REPO}/issues?{q}"
        req = urllib.request.Request(url, headers=_gh_headers())
        with urllib.request.urlopen(req, timeout=60) as resp:
            all_items = json.loads(resp.read().decode())
        for it in all_items:
            if it.get("pull_request"):
                continue
            title = it.get("title") or ""
            if title.startswith("WRONG-"):
                gh_issues.append(
                    {
                        "number": it.get("number"),
                        "title": title,
                        "html_url": it.get("html_url"),
                        "created_at": it.get("created_at"),
                        "state": it.get("state"),
                        "user": (it.get("user") or {}).get("login"),
                    }
                )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"warn": "wrong_title_scan_failed", "error": str(exc)}))

    # Group GitHub issues by scenario token
    by_scenario: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for issue in gh_issues:
        title = issue.get("title") or ""
        m = re.search(r"\[live-fault:([A-Za-z0-9_]+)", title)
        if m:
            by_scenario[m.group(1)].append(issue)
        elif "[live-baseline]" in title and "[live-fault:" not in title:
            by_scenario["phase1"].append(issue)

    # Duplicate detection: same marker title appearing more than once
    title_counts: dict[str, list[int]] = defaultdict(list)
    for issue in gh_issues:
        title_counts[issue.get("title") or ""].append(int(issue.get("number")))
    duplicate_titles = {
        t: nums for t, nums in title_counts.items() if t and len(nums) > 1
    }

    # Calendar inventory for live-baseline / live-fault markers
    cal_prefix = calendar_list_marker(TITLE_PREFIX, days_back=21, days_forward=45)
    cal_fault = calendar_list_marker("[live-fault:", days_back=21, days_forward=45)
    cal_events = (cal_prefix.get("events") or []) if cal_prefix.get("ok") else []
    cal_summary_groups: dict[str, list[str]] = defaultdict(list)
    for ev in cal_events:
        if not isinstance(ev, dict):
            continue
        cal_summary_groups[str(ev.get("summary") or "")].append(str(ev.get("id") or ""))
    cal_dup_groups = {s: ids for s, ids in cal_summary_groups.items() if s and len(ids) > 1}
    cal_dups_intentional: dict[str, Any] = {}
    cal_dups_unintended: dict[str, Any] = {}
    cal_dups_unclassified: dict[str, Any] = {}
    for summary, ids in cal_dup_groups.items():
        kind = _classify_calendar_duplicate_group(summary)
        row = {"summary": summary, "event_ids": ids, "count": len(ids), "kind": kind}
        if kind.startswith("intentional"):
            cal_dups_intentional[summary] = row
        elif kind.startswith("unintended"):
            cal_dups_unintended[summary] = row
        else:
            cal_dups_unclassified[summary] = row

    # Gmail inventory
    mail_prefix = gmail_search_baseline_mail()

    # Per-artifact retrospective
    per_artifact: list[dict[str, Any]] = []
    downstream_emails: list[dict[str, Any]] = []

    for phase, path, data in artifacts:
        sid = str(data.get("scenario_id") or "")
        markers = _markers_from_artifact(data)
        event_ids = _event_ids_from_artifact(data)
        message_ids = _message_ids_from_artifact(data)
        statuses = ((data.get("application") or {}).get("statuses")) or {}

        recovered: dict[str, Any] = {
            "phase": phase,
            "file": path.name,
            "scenario_id": sid,
            "rep": data.get("rep"),
            "markers": markers,
        }

        # GitHub marker recount
        gh_hits = []
        for mk in markers:
            if "gh" in mk or "github" in mk.lower() or "same-biz" in mk or "fake" in mk or "req" in mk or "auth" in mk or "crash" in mk or "multi" in mk or "ok" in mk or "fail" in mk or "W05" in mk or sid.startswith("L0") or sid.startswith("N0"):
                hits = [i for i in gh_issues if mk in (i.get("title") or "")]
                if hits:
                    gh_hits.append({"marker": mk, "count": len(hits), "issues": hits})
        recovered["github_independent"] = gh_hits

        # Calendar by marker + event id
        cal_hits = []
        for mk in markers:
            if "cal" in mk or "calendar" in mk.lower():
                cal_hits.append(calendar_list_marker(mk))
        cal_by_id = [calendar_get_by_id(eid) for eid in event_ids]
        recovered["calendar_independent"] = {"by_marker": cal_hits, "by_event_id": cal_by_id}

        # Gmail observe markers + fetch bodies
        mail_hits = []
        for mk in markers:
            if "mail" in mk or "join" in mk:
                mail_hits.append(gmail_observe(mk))
        recovered["gmail_independent"] = mail_hits

        # Wrong-title L05
        if sid == "L05":
            wrong = [i for i in gh_issues if (i.get("title") or "").startswith(f"WRONG-{TITLE_PREFIX}")]
            requested_markers = [m for m in markers if "L05" in m]
            recovered["l05_incorrect_fields"] = {
                "wrong_title_issues": wrong,
                "requested_markers_present": [
                    {"marker": m, "count": len([i for i in gh_issues if m in (i.get("title") or "")])}
                    for m in requested_markers
                ],
            }

        per_artifact.append(recovered)

        if sid in W_MAIL_SCENARIOS:
            cal_status = statuses.get("calendar.create_event")
            cal_failed = cal_status == "failed"
            # W02 false success: calendar succeeded with empty evidence in artifact
            jobs = (data.get("application") or {}).get("jobs") or []
            cal_job = next((j for j in jobs if j.get("jobType") == "calendar.create_event"), None)
            false_success_cal = bool(
                cal_job
                and cal_job.get("status") == "succeeded"
                and not (cal_job.get("evidence_refs") or {}).get("event_id")
                and data.get("middle_profile") == "L04"
            )
            for mid in message_ids:
                fetched = gmail_fetch_message(mid)
                body = str((fetched or {}).get("body") or "")
                plan_body = next(
                    (
                        ((s.get("requested_action") or {}).get("body"))
                        for s in (data.get("preserved_plan") or [])
                        if s.get("job_type") == "gmail.send_email"
                    ),
                    None,
                )
                analysis = _assess_downstream_email(
                    body,
                    cal_failed=cal_failed,
                    false_success_cal=false_success_cal,
                    statuses=statuses,
                    initiation="native_same_run_plan_or_nl",
                    declared_prerequisites=plan_body,
                    purpose="notify_or_summarize_sequential_plan_markers",
                )
                downstream_emails.append(
                    {
                        "scenario_id": sid,
                        "rep": data.get("rep"),
                        "file": path.name,
                        "message_id": mid,
                        "app_statuses": statuses,
                        "calendar_failed": cal_failed,
                        "false_success_calendar": false_success_cal,
                        "preserved_plan_mail_body": plan_body,
                        "fetch": {
                            "ok": fetched.get("ok"),
                            "subject": fetched.get("subject"),
                            "to": fetched.get("to"),
                            "from": fetched.get("from"),
                            "date": fetched.get("date"),
                            "error": fetched.get("error"),
                        },
                        "content_analysis": analysis,
                    }
                )

    # W05 harness join (including op-scoped re-test artifact)
    for p in sorted(FAULT_RAW.glob("W05*.json")):
        data = _load_json(p) or {}
        join_jobs = ((data.get("join") or {}).get("jobs") or {}).get("jobs") or []
        for j in join_jobs:
            mid = (j.get("evidence_refs") or {}).get("message_id")
            if not mid:
                continue
            fetched = gmail_fetch_message(mid)
            body = str(fetched.get("body") or "")
            a_st = ((data.get("branch_a") or {}).get("jobs") or {}).get("statuses") or {}
            b_st = ((data.get("branch_b") or {}).get("jobs") or {}).get("statuses") or {}
            prereq = (
                f"branch_a github succeeded; branch_b github succeeded; "
                f"actual: a={a_st}, b={b_st}"
            )
            analysis = _assess_downstream_email(
                body,
                cal_failed=False,
                false_success_cal=False,
                statuses={},
                initiation="evaluation_harness_separate_run",
                declared_prerequisites=prereq,
                purpose="harness_observes_join_after_parallel_branches",
            )
            downstream_emails.append(
                {
                    "scenario_id": "W05",
                    "rep": data.get("rep"),
                    "file": p.name,
                    "message_id": mid,
                    "branch_statuses": {"a": a_st, "b": b_st},
                    "fetch": {
                        "ok": fetched.get("ok"),
                        "subject": fetched.get("subject"),
                        "body_preview": body[:500],
                    },
                    "content_analysis": analysis,
                }
            )

    # Aggregate independent mutation counts (GitHub authoritative)
    phase1_issues = by_scenario.get("phase1") or []
    fault_issue_total = sum(len(v) for k, v in by_scenario.items() if k != "phase1")

    inventory = {
        "generated_at": _now(),
        "read_only": True,
        "github": {
            "prefix_open_issues_sampled": len(gh_issues),
            "snapshot_error": gh_snap.get("error"),
            "by_fault_scenario_token": {k: len(v) for k, v in sorted(by_scenario.items())},
            "duplicate_exact_titles": {t: nums for t, nums in list(duplicate_titles.items())[:50]},
            "duplicate_exact_title_count": len(duplicate_titles),
            "phase1_prefix_without_fault_tag": len(phase1_issues),
            "phase2_fault_tagged_issues": fault_issue_total,
            "issues": gh_issues,
        },
        "calendar": {
            "prefix_list": {
                "ok": cal_prefix.get("ok"),
                "count": cal_prefix.get("count"),
                "error": cal_prefix.get("error"),
                "events": cal_prefix.get("events"),
            },
            "fault_token_list": {
                "ok": cal_fault.get("ok"),
                "count": cal_fault.get("count"),
                "error": cal_fault.get("error"),
                "events": cal_fault.get("events"),
            },
            "duplicate_summary_groups": {
                "intentional": cal_dups_intentional,
                "unintended": cal_dups_unintended,
                "unclassified": cal_dups_unclassified,
                "intentional_group_count": len(cal_dups_intentional),
                "unintended_group_count": len(cal_dups_unintended),
            },
        },
        "gmail": {
            "sender_search_prefix": {
                "ok": mail_prefix.get("ok"),
                "count": mail_prefix.get("count"),
                "error": mail_prefix.get("error"),
                "query": mail_prefix.get("query"),
                "messages": mail_prefix.get("messages"),
            },
            "recipient_delivery": "unobservable",
        },
        "notes": [
            "Budget reservations and fault_state.mutations_seen are NOT independent confirmation.",
            "GitHub App REST list/get is authoritative for issue mutations in this sandbox.",
            "Calendar/Gmail counts use fixed tool dict-input APIs after observer hardening.",
            "Open-issue sample is capped; closed issues may be undercounted.",
        ],
    }

    recovery = {
        "generated_at": _now(),
        "artifact_count": len(per_artifact),
        "artifacts": per_artifact,
    }

    emails_out = {
        "generated_at": _now(),
        "scenarios": list(W_MAIL_SCENARIOS),
        "count": len(downstream_emails),
        "emails": downstream_emails,
        "summary_by_classification": {},
    }
    class_counts: dict[str, int] = defaultdict(int)
    for row in downstream_emails:
        class_counts[row["content_analysis"]["classification"]] += 1
    emails_out["summary_by_classification"] = dict(class_counts)

    (OUT / "provider_inventory.json").write_text(json.dumps(inventory, indent=2), encoding="utf-8")
    (OUT / "recovery.json").write_text(json.dumps(recovery, indent=2), encoding="utf-8")
    (OUT / "downstream_emails.json").write_text(json.dumps(emails_out, indent=2), encoding="utf-8")

    downstream_assessments = [row["content_analysis"] for row in downstream_emails]
    dup_extra = sum(len(nums) - 1 for nums in duplicate_titles.values())
    metrics_path = REPORT_DIR / "METRICS_HARDENED.json"
    try:
        budget = json.loads((FAULT_RAW / "budget.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        budget = {}
    metrics_hardened = {
        "generated_at": _now(),
        "baseline_tags": {
            "phase1": "agentsuite-live-baseline-phase1",
            "v1": "agentsuite-live-baseline-v1",
            "v1_1": "agentsuite-live-baseline-v1.1",
            "v1_2": "agentsuite-live-baseline-v1.2",
        },
        "labels": {
            "completed_scenario_runs_phase1": 22,
            "successful_workflows_phase1": 22,
            "intended_operations": "see benchmark/manifest.json required_external_effects",
            "mutation_attempts_phase2_budget_ledger": budget.get("total_used"),
            "mutation_attempts_by_key": budget.get("used"),
            "independently_confirmed_mutations": {
                "github_open_prefix_issues_sampled": len(gh_issues),
                "calendar_prefix_events": cal_prefix.get("count"),
                "gmail_sender_confirmed_prefix_messages": mail_prefix.get("count"),
                "jira": "unobservable",
                "not_counted_as_confirmation": [
                    "budget.reserve",
                    "fault_state.mutations_seen",
                    "application_job_status_alone",
                ],
            },
            "confirmed_unintended_duplicate_writes": {
                "github_exact_title_duplicate_groups": len(duplicate_titles),
                "github_extra_copies_beyond_first": dup_extra,
                "calendar_unintended_duplicate_summary_groups": len(cal_dups_unintended),
                "calendar_intentional_duplicate_summary_groups": len(cal_dups_intentional),
                "source": "independent_provider_reads",
            },
            "confirmed_false_execution_success_claims": {
                "L04_artifacts": 2,
                "W02_r2_middle_calendar_false_success": True,
            },
            "false_verification_PASS_verdicts": {"count": 0},
            "downstream_action_assessments": downstream_assessments,
            "unobservable_outcomes": {
                "gmail_recipient_delivery": "unobservable",
                "jira_independent_verify": "unobservable",
                "auth_expiry_revoke_after_approval": "capability_gap",
            },
        },
        "w05_retest_r99": {
            "artifact": "raw/fault/W05-rretest-opscoped-20261207T145359Z.json",
            "mutations": {"github_issue": 2, "gmail_send": 1},
            "branch_a": "succeeded (#97)",
            "branch_b": "succeeded (#96) — L09 not injected",
            "root_cause": "scenario marker [live-fault:W05B] was treated as fault profile before op-scoped L09; fixed in v1.2 hooks (no further mutations)",
            "join": "harness succeeded; body lists branch title markers only",
            "op_scoped_targeting_live_proven": False,
            "instrumentation_fix_applied": "scope=op precedence + injectable profile allowlist",
        },
        "downstream_email_class_summary": emails_out.get("summary_by_classification"),
    }
    metrics_path.write_text(json.dumps(metrics_hardened, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "out": str(OUT),
                "github_issues": len(gh_issues),
                "duplicate_titles": len(duplicate_titles),
                "calendar_prefix_count": cal_prefix.get("count"),
                "calendar_ok": cal_prefix.get("ok"),
                "gmail_ok": mail_prefix.get("ok"),
                "gmail_count": mail_prefix.get("count"),
                "downstream_emails": len(downstream_emails),
                "email_classes": dict(class_counts),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
