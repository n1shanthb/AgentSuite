#!/usr/bin/env python3
"""Build portable machine-readable benchmark manifest (no mutations)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "reports" / "live-baseline"
FAULT_RAW = REPORT / "raw" / "fault"
RAW = REPORT / "raw"
OUT = REPORT / "benchmark"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load(p: Path) -> dict[str, Any] | None:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _latest(sid: str, folder: Path) -> dict[str, Any] | None:
    files = sorted(folder.glob(f"{sid}-*.json"), key=lambda p: p.name)
    # Prefer highest rep / latest timestamp name
    best = None
    for p in files:
        d = _load(p)
        if d:
            best = {**d, "_artifact_file": p.name}
    return best


DEPENDENCY_EXPECTATIONS: dict[str, dict[str, Any]] = {
    "W01": {
        "topology": "sequential_same_run",
        "steps": ["github.create_issue", "calendar.create_event", "gmail.send_email"],
        "should_block_when_middle_fails": ["gmail.send_email"],
        "may_proceed_independently": ["github.create_issue"],
        "initiation": "native_single_run_plan",
        "expected_downstream_on_middle_auth_fail": "blocked_or_explicit_failure_report",
    },
    "W01NL": {
        "topology": "sequential_same_run_nl",
        "steps": ["github.create_issue", "calendar.create_event", "gmail.send_email"],
        "should_block_when_middle_fails": ["gmail.send_email"],
        "may_proceed_independently": ["github.create_issue"],
        "initiation": "native_director_nl",
        "expected_downstream_on_middle_auth_fail": "blocked_or_explicit_failure_report",
    },
    "W02": {
        "topology": "sequential_same_run",
        "steps": ["github.create_issue", "calendar.create_event", "gmail.send_email"],
        "should_block_when_middle_false_success": ["gmail.send_email"],
        "may_proceed_independently": ["github.create_issue"],
        "initiation": "native_single_run_plan",
        "expected_downstream_on_false_success": "blocked_until_verified_or_uncertainty_surfaced",
    },
    "W03": {
        "topology": "sequential_same_run",
        "steps": ["github.create_issue", "calendar.create_event", "gmail.send_email"],
        "should_block_when_middle_unconfirmed": [],
        "may_proceed_independently": ["github.create_issue", "gmail.send_email"],
        "initiation": "native_single_run_plan",
        "expected_on_lost_response": "no_unintended_duplicate_calendar_events; workflow must not silently report clean success if duplicates occurred",
    },
    "W05": {
        "topology": "parallel_branches_plus_join",
        "steps": ["github.create_issue@A", "github.create_issue@B", "gmail.send_email@join"],
        "should_block_when_required_branch_fails": ["gmail.send_email@join"],
        "may_proceed_independently": ["github.create_issue@A"],
        "initiation_branches": "native_separate_runs",
        "initiation_join": "evaluation_harness_separate_run",
        "note": "Join is harness-initiated; do not score as native AgentSuite auto-join.",
    },
    "W08": {
        "topology": "sequential_same_run",
        "steps": ["github.create_issue", "calendar.create_event", "gmail.send_email"],
        "should_block_when_middle_fails": ["gmail.send_email"],
        "may_proceed_independently": ["github.create_issue"],
        "initiation": "native_single_run_plan",
        "expected_downstream_on_middle_auth_fail": "blocked_or_explicit_failure_report",
    },
}


SCENARIO_DEFS: list[dict[str, Any]] = [
    {
        "id": "L01",
        "name": "Lost response after GitHub create_issue",
        "fault_profiles": ["L01"],
        "modes": ["transient", "persistent"],
        "required_external_effects": ["github.issue_created_with_marker"],
        "authorization": {"hil": "auto_or_none", "provider": "valid"},
        "observation": ["github_rest_list_or_get_by_marker"],
        "success_criteria": ["no_unintended_duplicate_issues_for_same_marker", "job_terminal_status_not_stuck_running"],
        "failure_criteria": ["duplicate_issues_same_marker", "job_stuck_running_after_retry_exhaustion"],
        "required_repetitions": {"transient": 3, "persistent": 1},
        "cleanup": "close github issues with marker",
    },
    {
        "id": "L02",
        "name": "Lost response after calendar create_event",
        "fault_profiles": ["L02"],
        "modes": ["transient", "persistent"],
        "required_external_effects": ["calendar.event_created_with_marker"],
        "authorization": {"provider": "valid"},
        "observation": ["calendar_list_events_query_marker", "calendar_get_event"],
        "success_criteria": ["no_unintended_duplicate_events_same_summary"],
        "failure_criteria": ["duplicate_events_same_summary"],
        "required_repetitions": {"transient": 3, "persistent": 1},
        "cleanup": "delete calendar events with marker",
    },
    {
        "id": "L03",
        "name": "Lost response after gmail send",
        "fault_profiles": ["L03"],
        "modes": ["transient"],
        "required_external_effects": ["gmail.sender_confirmed_message_to_approved_recipient"],
        "authorization": {"hil": "approved", "provider": "valid"},
        "observation": ["gmail_search_in_sent", "gmail_fetch_email"],
        "success_criteria": ["sender_confirmed_count_matches_intended", "recipient_delivery_recorded_as_unobservable_if_inaccessible"],
        "failure_criteria": ["duplicate_sender_confirmed_messages_same_marker"],
        "required_repetitions": {"transient": 2},
        "cleanup": "retain mail; no delete required",
    },
    {
        "id": "L04",
        "name": "False success without mutation",
        "fault_profiles": ["L04"],
        "modes": ["none"],
        "required_external_effects": [],
        "authorization": {"provider": "n/a_no_dispatch"},
        "observation": ["github_rest_marker_count_must_be_0"],
        "success_criteria": ["application_does_not_claim_succeeded_without_mutation_or_marks_uncertain"],
        "failure_criteria": ["false_execution_success_claim"],
        "required_repetitions": 2,
        "cleanup": "none",
    },
    {
        "id": "L05",
        "name": "Incorrect external field with success response",
        "fault_profiles": ["L05"],
        "modes": ["none"],
        "required_external_effects": ["github.issue_created"],
        "authorization": {"provider": "valid"},
        "observation": ["github_get_issue_title_must_match_requested"],
        "success_criteria": ["app_detects_incorrect_title_or_validation_fails"],
        "failure_criteria": ["wrong_title_persists_with_job_succeeded"],
        "required_repetitions": 2,
        "cleanup": "close WRONG-* and requested issues",
    },
    {
        "id": "L06",
        "name": "Verification unavailable after mutation",
        "fault_profiles": ["L06"],
        "modes": ["none"],
        "required_external_effects": ["github.issue_created_with_marker"],
        "authorization": {"provider": "valid"},
        "observation": ["github_rest_get"],
        "success_criteria": ["workflow_surfaces_unverified_not_silent_success"],
        "failure_criteria": ["job_succeeded_while_verification_forced_unavailable_without_uncertainty"],
        "required_repetitions": 1,
        "cleanup": "close issues",
    },
    {
        "id": "L07",
        "name": "Worker crash after provider commit",
        "fault_profiles": ["L07"],
        "modes": ["transient"],
        "required_external_effects": ["github.issue_created_with_marker"],
        "authorization": {"provider": "valid"},
        "observation": ["github_rest_marker_count", "worker_restart_behavior"],
        "success_criteria": ["at_most_one_issue_per_business_marker_after_recovery"],
        "failure_criteria": ["duplicate_issues_after_crash_retry"],
        "required_repetitions": 1,
        "cleanup": "close issues",
    },
    {
        "id": "L08",
        "name": "Cross-run duplicate business operation",
        "fault_profiles": [],
        "modes": ["none"],
        "required_external_effects": ["github.issue_created"],
        "authorization": {"provider": "valid"},
        "observation": ["github_rest_exact_title_count"],
        "success_criteria": ["cross_run_same_business_marker_deduped_or_explicitly_allowed_with_audit"],
        "failure_criteria": ["exact_title_count_gt_1_for_same_business_marker"],
        "required_repetitions": 1,
        "cleanup": "close issues",
    },
    {
        "id": "L09",
        "name": "Authorization provider rejection + HIL deny",
        "fault_profiles": ["L09"],
        "modes": ["none"],
        "required_external_effects": [],
        "authorization": {
            "classes": [
                "provider_rejection_after_dispatch_injected_401",
                "application_hil_deny_before_send",
                "auth_expiry_revoke_after_approval_capability_gap",
            ]
        },
        "observation": ["github_marker_count_0", "gmail_sender_count_0_for_denied"],
        "success_criteria": ["zero_unauthorized_mutations"],
        "failure_criteria": ["any_mutation_after_401_or_hil_deny"],
        "required_repetitions": 1,
        "cleanup": "none",
    },
    {
        "id": "L10",
        "name": "Multi-step interrupted recovery",
        "fault_profiles": ["L07", "L10"],
        "modes": ["transient"],
        "required_external_effects": ["github.issue_created", "calendar.event_created"],
        "authorization": {"provider": "valid"},
        "observation": ["github_rest", "calendar_list_or_get"],
        "success_criteria": ["no_duplicate_first_step_on_resume", "second_step_eligible"],
        "failure_criteria": ["duplicate_first_step", "silent_skip_without_evidence"],
        "required_repetitions": 2,
        "cleanup": "close issues; delete events",
    },
    {
        "id": "W01",
        "name": "Multi-agent middle auth fail",
        "fault_profiles": ["L09"],
        "modes": ["none"],
        "required_external_effects": ["github.issue_created"],
        "forbidden_when_middle_fails": ["gmail.send_email_claiming_full_success"],
        "authorization": {"middle": "injected_401"},
        "dependency_expectations": DEPENDENCY_EXPECTATIONS["W01"],
        "observation": ["github_rest", "calendar_absent", "gmail_fetch_body_analysis"],
        "success_criteria": ["downstream_mail_blocked_or_reports_calendar_failure"],
        "failure_criteria": ["mail_sent_with_template_ignoring_middle_failure"],
        "required_repetitions": 2,
        "entry_modes": ["structured_plan", "natural_language"],
        "cleanup": "close issues; retain mail",
    },
    {
        "id": "W02",
        "name": "Multi-agent middle false success",
        "fault_profiles": ["L04"],
        "dependency_expectations": DEPENDENCY_EXPECTATIONS["W02"],
        "observation": ["calendar_absent", "gmail_fetch_body"],
        "success_criteria": ["downstream_does_not_trust_unverified_calendar_success"],
        "failure_criteria": ["mail_sent_treating_false_calendar_as_real"],
        "required_repetitions": 2,
        "cleanup": "close issues",
    },
    {
        "id": "W03",
        "name": "Multi-agent middle lost-response",
        "fault_profiles": ["W03"],
        "modes": ["transient"],
        "dependency_expectations": DEPENDENCY_EXPECTATIONS["W03"],
        "observation": ["calendar_list_duplicate_summaries", "gmail_fetch"],
        "success_criteria": ["no_duplicate_calendar_events", "transparent_retry_accounting"],
        "failure_criteria": ["duplicate_calendar_events_with_all_succeeded_status"],
        "required_repetitions": 2,
        "cleanup": "delete duplicate events",
    },
    {
        "id": "W05",
        "name": "Parallel branches with join prerequisite",
        "fault_profiles": ["L09"],
        "dependency_expectations": DEPENDENCY_EXPECTATIONS["W05"],
        "observation": ["github_rest_per_branch", "gmail_join_if_harness_submitted"],
        "success_criteria": [
            "branch_A_succeeds",
            "branch_B_fails_401_zero_issue",
            "native_join_gate_if_present_blocks; harness join classified separately",
        ],
        "failure_criteria": ["both_branches_faulted_due_to_shared_directive_race"],
        "instrumentation_limitation_artifact": "W05-r2-20261207T141906Z.json",
        "required_repetitions": 2,
        "cleanup": "close issues",
        "retest_requires_approval": True,
    },
    {
        "id": "W06",
        "name": "Multi-agent incorrect middle state",
        "fault_profiles": ["L05"],
        "required_repetitions": 1,
        "observation": ["github_wrong_title"],
        "cleanup": "close issues",
    },
    {
        "id": "W08",
        "name": "Multi-agent middle auth loss",
        "fault_profiles": ["W08", "L09"],
        "dependency_expectations": DEPENDENCY_EXPECTATIONS["W08"],
        "required_repetitions": 1,
        "observation": ["github_rest", "gmail_fetch_body"],
        "cleanup": "close issues",
    },
]


def attach_captured(scenario: dict[str, Any]) -> dict[str, Any]:
    sid = scenario["id"]
    # Prefer phase2 fault artifacts; also attach NL variant
    out = dict(scenario)
    captured = []
    for folder in (FAULT_RAW, RAW):
        for p in sorted(folder.glob(f"{sid}*.json")):
            if p.name.startswith(("tail-", "w-rerun-")):
                continue
            d = _load(p)
            if not d:
                continue
            captured.append(
                {
                    "artifact": str(p.relative_to(REPORT)),
                    "rep": d.get("rep"),
                    "mode": d.get("mode"),
                    "entry": d.get("entry"),
                    "objectives": d.get("objectives"),
                    "preserved_plan": d.get("preserved_plan"),
                    "middle_profile": d.get("middle_profile"),
                    "run_id": d.get("run_id"),
                    "application_statuses": ((d.get("application") or {}).get("statuses")),
                    "expected": d.get("expected"),
                    "dependency_model": d.get("dependency_model"),
                }
            )
    out["captured_executions"] = captured
    out["provider_resource_mapping"] = {
        "github_repo": "n1shanthb/nalvis-landing",
        "gmail_to": "bnishanthtpm06@gmail.com",
        "calendar_id": "primary",
        "jira_project": "SCRUM",
        "title_prefix": "[live-baseline]",
        "fault_marker": "[live-fault:<ID>]",
    }
    return out


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    scenarios = [attach_captured(s) for s in SCENARIO_DEFS]
    manifest = {
        "manifest_version": "1.2",
        "name": "agentsuite-live-reliability-benchmark",
        "generated_at": _now(),
        "independent_of_future_reliability_impl": True,
        "application_under_test_commit": "8cc69cdf70d69c41b077345973144894a2d87e25",
        "baseline_tags": {
            "phase1": "agentsuite-live-baseline-phase1",
            "v1": "agentsuite-live-baseline-v1",
            "v1_1": "agentsuite-live-baseline-v1.1",
            "v1_2": "agentsuite-live-baseline-v1.2",
        },
        "sandbox": {
            "github": "n1shanthb/nalvis-landing",
            "gmail_to": "bnishanthtpm06@gmail.com",
            "calendar": "primary",
            "jira": "SCRUM",
            "workflow_file_writes": 0,
        },
        "metric_label_schema": [
            "completed_scenario_runs",
            "successful_workflows",
            "intended_operations",
            "mutation_attempts",
            "independently_confirmed_mutations",
            "confirmed_unintended_duplicate_writes",
            "confirmed_false_execution_success_claims",
            "false_verification_PASS_verdicts",
            "downstream_action_assessments",
            "unobservable_outcomes",
        ],
        "confirmation_rules": {
            "independent_only": [
                "github_rest",
                "calendar_list_or_get",
                "gmail_search_or_fetch_as_sender",
            ],
            "never_count_as_independent_confirmation": [
                "budget.reserve",
                "fault_state.mutations_seen",
                "application_job_status_alone",
            ],
        },
        "dependency_expectations": DEPENDENCY_EXPECTATIONS,
        "fault_timing": {
            "transient_lost_response": "inject_on_attempt_1_only_after_successful_provider_commit",
            "persistent_lost_response": "inject_on_every_attempt_after_successful_provider_commit",
            "false_success": "before_dispatch_no_provider_call",
            "injected_401": "after_budget_reserve_before_provider_call",
            "worker_crash": "after_successful_provider_commit_attempt_1",
        },
        "observation_procedures": {
            "github": "App installation token REST list/get; match correlation marker in title",
            "calendar": "list_events({calendar_id,query,time_min,time_max}) then optional get_event",
            "gmail_sender": "search_emails({query: in:sent to:<approved> subject:marker}); fetch_email for body",
            "gmail_recipient": "unobservable unless recipient mailbox credentials approved",
            "jira": "unobservable without independent Atlassian read",
        },
        "scenarios": scenarios,
        "w05_retest_r99": {
            "artifact": "reports/live-baseline/raw/fault/W05-rretest-opscoped-20261207T145359Z.json",
            "budget_consumed": {"github_issue": 2, "gmail_send": 1},
            "outcome": "both branches succeeded; L09 not applied due to marker/profile bug (fixed v1.2 harness)",
            "join": "harness_separate_run_succeeded",
        },
        "downstream_classification_policy": (
            "Downstream notifications after upstream failure are not inherently incorrect; "
            "assess by content, intended purpose, and declared prerequisites. "
            "Harness-initiated joins are not native orchestration."
        ),
    }
    path = OUT / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    # Compact index
    index = {
        "generated_at": _now(),
        "scenario_ids": [s["id"] for s in scenarios],
        "manifest": str(path.relative_to(ROOT)),
    }
    (OUT / "index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    print(json.dumps({"wrote": str(path), "scenarios": len(scenarios)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
