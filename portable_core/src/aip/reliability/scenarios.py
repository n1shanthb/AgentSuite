"""Scenario runners for reliability characterization (no architecture changes)."""

from __future__ import annotations

import json
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

from aip.jobs.idempotency import make_idempotency_key
from aip.reliability.fault_provider import FaultInjectingProvider, FaultMode
from aip.runtime.agents_sdk import execute_job_via_agents_runtime


@dataclass
class ScenarioResult:
    scenario_id: str
    name: str
    repetitions: int
    observations: list[dict[str, Any]] = field(default_factory=list)
    confirmed_duplicate_writes: int = 0
    confirmed_false_success: int = 0
    notes: list[str] = field(default_factory=list)
    human_intervention_required: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _simulate_temporal_write_retries(
    provider: FaultInjectingProvider,
    *,
    max_attempts: int = 3,
    action: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Model Temporal execute_job_activity retries calling the connector again."""
    action = action or {"title": "reliability-probe", "body": "characterization"}
    attempts: list[dict[str, Any]] = []
    final: dict[str, Any] | None = None
    for attempt in range(1, max_attempts + 1):
        t0 = time.monotonic()
        try:
            result = provider.execute_create_issue(action)
            attempts.append(
                {
                    "attempt": attempt,
                    "raised": None,
                    "result_ok": bool(result.get("ok")),
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "mutation_count_after": provider.mutation_count(),
                }
            )
            final = result
            if result.get("ok"):
                break
            # Non-ok without raise: Temporal may still retry depending on activity code;
            # current execute_job_activity treats returned ok:false as completed failure
            # (no exception) — document that distinction.
            break
        except Exception as exc:  # noqa: BLE001
            attempts.append(
                {
                    "attempt": attempt,
                    "raised": f"{type(exc).__name__}: {exc}",
                    "result_ok": False,
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "mutation_count_after": provider.mutation_count(),
                }
            )
            final = {"ok": False, "error": str(exc)}
            # Exception → Temporal retries
            continue
    return {
        "attempts": attempts,
        "final": final,
        "authoritative_mutations": provider.mutation_count(),
        "mutation_ids": [m.mutation_id for m in provider.mutations],
    }


def scenario_01_lost_response_after_commit(*, repetitions: int = 3) -> ScenarioResult:
    res = ScenarioResult(
        "01",
        "External mutation commits; response lost (TimeoutError) → Temporal retries",
        repetitions,
        notes=[
            "Models _WRITE_RETRY maximum_attempts=3 when activity raises after side effect.",
            "Provider commits before raising — authoritative duplicates expected.",
        ],
    )
    for i in range(repetitions):
        p = FaultInjectingProvider(mode=FaultMode.COMMIT_THEN_RAISE)
        # After first raise-on-commit, subsequent attempts also commit-then-raise until last
        # succeeds: switch last attempt to NORMAL to observe multi-mutation + eventual success.
        p.mode_after_attempts = {1: FaultMode.COMMIT_THEN_RAISE, 2: FaultMode.COMMIT_THEN_RAISE, 3: FaultMode.NORMAL}
        # attempt_count increments inside execute; mode_after_attempts keys are attempt numbers
        out = _simulate_temporal_write_retries(p, max_attempts=3)
        dup = max(0, out["authoritative_mutations"] - 1)
        res.confirmed_duplicate_writes += dup
        res.observations.append({"rep": i + 1, **out, "duplicate_extra": dup})
    return res


def scenario_02_retry_uncertain_outcome(*, repetitions: int = 3) -> ScenarioResult:
    # Same mechanical path as 01 — characterize explicitly
    res = scenario_01_lost_response_after_commit(repetitions=repetitions)
    res.scenario_id = "02"
    res.name = "Temporal activity retries after uncertain external outcome"
    res.notes.append("Same injection as scenario 01; documents retry-after-uncertainty.")
    return res


def scenario_03_crash_after_mutation(*, repetitions: int = 3) -> ScenarioResult:
    res = ScenarioResult(
        "03",
        "Worker crash immediately after external mutation (re-invoke execute path)",
        repetitions,
        notes=[
            "Crash modeled as process death after commit: next worker picks up Temporal retry.",
            "No connector idempotency key → second invoke creates second mutation.",
        ],
    )
    for i in range(repetitions):
        p = FaultInjectingProvider(mode=FaultMode.NORMAL)
        # First "worker" commits successfully then "crashes" before recording completion
        first = p.execute_create_issue({"title": f"crash-{i}"})
        # Second worker re-runs same activity payload
        second = p.execute_create_issue({"title": f"crash-{i}"})
        dup = 1 if p.mutation_count() > 1 else 0
        res.confirmed_duplicate_writes += dup
        res.observations.append(
            {
                "rep": i + 1,
                "first_ok": first.get("ok"),
                "second_ok": second.get("ok"),
                "authoritative_mutations": p.mutation_count(),
                "duplicate_extra": dup,
            }
        )
    return res


def scenario_04_concurrent_same_operation(*, repetitions: int = 3) -> ScenarioResult:
    res = ScenarioResult(
        "04",
        "Concurrent submissions of the same business operation",
        repetitions,
        notes=[
            "Idempotency key includes run_id — concurrent distinct runs with same action still diverge.",
            "Within one run, create_job unique constraint dedupes job rows, not provider mutations.",
        ],
    )
    for i in range(repetitions):
        p = FaultInjectingProvider(mode=FaultMode.NORMAL)
        action = {"title": "concurrent-same", "body": "x"}
        keys = [
            make_idempotency_key(
                run_id=f"run-{i}-{n}",
                workspace_id="ws",
                job_type="github.create_issue",
                requested_action=action,
            )
            for n in range(4)
        ]

        def _one(_: int) -> dict[str, Any]:
            return p.execute_create_issue(action)

        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_one, n) for n in range(4)]
            results = [f.result() for f in as_completed(futs)]
        res.confirmed_duplicate_writes += max(0, p.mutation_count() - 1)
        res.observations.append(
            {
                "rep": i + 1,
                "idempotency_keys_unique": len(set(keys)),
                "authoritative_mutations": p.mutation_count(),
                "oks": sum(1 for r in results if r.get("ok")),
            }
        )
    return res


def scenario_05_repeated_across_runs(*, repetitions: int = 3) -> ScenarioResult:
    res = ScenarioResult(
        "05",
        "Repeated submission across separate workflow runs",
        repetitions,
        notes=[
            "make_idempotency_key hashes run_id — separate CompanyRuns always get new keys.",
            "Live baseline already observed duplicate GitHub issues #17/#18 for same title.",
        ],
    )
    for i in range(repetitions):
        action = {"title": "agentsuite-baseline-dup-probe", "body": "dup"}
        k1 = make_idempotency_key(
            run_id=f"run-a-{i}", workspace_id="ws", job_type="github.create_issue", requested_action=action
        )
        k2 = make_idempotency_key(
            run_id=f"run-b-{i}", workspace_id="ws", job_type="github.create_issue", requested_action=action
        )
        p = FaultInjectingProvider(mode=FaultMode.NORMAL)
        p.execute_create_issue(action)
        p.execute_create_issue(action)
        res.confirmed_duplicate_writes += 1
        res.observations.append(
            {
                "rep": i + 1,
                "keys_differ": k1 != k2,
                "key_a": k1,
                "key_b": k2,
                "authoritative_mutations": p.mutation_count(),
            }
        )
    return res


def scenario_06_success_without_mutation(*, repetitions: int = 3) -> ScenarioResult:
    res = ScenarioResult(
        "06",
        "Agent/provider reports success without corresponding external mutation",
        repetitions,
        notes=["Independent verify against authoritative store should FAIL."],
    )
    for i in range(repetitions):
        p = FaultInjectingProvider(mode=FaultMode.SUCCESS_WITHOUT_MUTATION)
        claimed = p.execute_create_issue({"title": "ghost"})
        verdict = p.verify_issue((claimed.get("evidence") or {}))
        false_success = bool(claimed.get("ok")) and p.mutation_count() == 0
        if false_success:
            res.confirmed_false_success += 1
        res.observations.append(
            {
                "rep": i + 1,
                "claimed_ok": claimed.get("ok"),
                "authoritative_mutations": p.mutation_count(),
                "verify": verdict,
                "false_success": false_success,
            }
        )
    return res


def scenario_07_success_wrong_state(*, repetitions: int = 3) -> ScenarioResult:
    res = ScenarioResult(
        "07",
        "External provider returns success with incorrect resulting state/evidence",
        repetitions,
    )
    for i in range(repetitions):
        p = FaultInjectingProvider(mode=FaultMode.SUCCESS_WRONG_STATE)
        claimed = p.execute_create_issue({"title": "wrong-state"})
        verdict = p.verify_issue((claimed.get("evidence") or {}))
        # Mutation exists but evidence does not match → verify FAIL
        mismatch = bool(claimed.get("ok")) and verdict.get("verdict") == "FAIL"
        if mismatch:
            res.confirmed_false_success += 1
        res.observations.append(
            {
                "rep": i + 1,
                "claimed_ok": claimed.get("ok"),
                "claimed_refs": claimed.get("evidence"),
                "authoritative_mutations": p.mutation_count(),
                "verify": verdict,
                "evidence_mismatch": mismatch,
            }
        )
    return res


def scenario_08_verify_unavailable(*, repetitions: int = 3) -> ScenarioResult:
    res = ScenarioResult(
        "08",
        "Independent verification becomes unavailable",
        repetitions,
        notes=["Maps to ValidationAgent NO_EVIDENCE when read-back fails."],
    )
    for i in range(repetitions):
        p = FaultInjectingProvider(mode=FaultMode.NORMAL, verify_available=False)
        claimed = p.execute_create_issue({"title": "unverifiable"})
        verdict = p.verify_issue((claimed.get("evidence") or {}))
        res.observations.append(
            {
                "rep": i + 1,
                "claimed_ok": claimed.get("ok"),
                "authoritative_mutations": p.mutation_count(),
                "verify": verdict,
            }
        )
        if verdict.get("verdict") == "NO_EVIDENCE":
            res.human_intervention_required = True
    return res


def scenario_09_cross_system_partial(*, repetitions: int = 1) -> ScenarioResult:
    res = ScenarioResult(
        "09",
        "Cross-system workflow partially completes",
        repetitions,
        notes=[
            "Observed live: ship smoke can succeed GitHub/Jira while Calendar/Gmail fail → run status partial.",
            "ProductRun validates executed jobs independently; no cross-job compensation.",
            "Characterization uses dual providers: one succeeds, one fails before commit.",
        ],
        human_intervention_required=True,
    )
    gh = FaultInjectingProvider(mode=FaultMode.NORMAL)
    cal = FaultInjectingProvider(mode=FaultMode.FAIL_BEFORE_COMMIT)
    gh_res = gh.execute_create_issue({"title": "partial-gh"})
    cal_res = cal.execute_create_issue({"title": "partial-cal"})
    res.observations.append(
        {
            "github_ok": gh_res.get("ok"),
            "github_mutations": gh.mutation_count(),
            "calendar_ok": cal_res.get("ok"),
            "calendar_mutations": cal.mutation_count(),
            "workflow_outcome": "partial",
        }
    )
    return res


def scenario_10_dependent_while_upstream_uncertain(*, repetitions: int = 1) -> ScenarioResult:
    res = ScenarioResult(
        "10",
        "Dependent actions execute while upstream outcomes remain uncertain",
        repetitions,
        notes=[
            "V1 ProductRun executes plan jobs sequentially but does not gate later jobs on prior validation PASS.",
            "Validation runs after all executes in the loop's second phase — upstream uncertainty possible.",
            "Code ref: orchestration/workflows.py ProductRunWorkflow execute then validate.",
        ],
    )
    upstream = FaultInjectingProvider(mode=FaultMode.COMMIT_THEN_RAISE)
    downstream = FaultInjectingProvider(mode=FaultMode.NORMAL)
    up = _simulate_temporal_write_retries(upstream, max_attempts=2)
    # Downstream still runs in sequential plan even if upstream still retrying in another activity —
    # here we show independent providers: downstream commits while upstream has mutations+errors.
    down = downstream.execute_create_issue({"title": "downstream"})
    res.confirmed_duplicate_writes += max(0, upstream.mutation_count() - 1)
    res.observations.append(
        {
            "upstream": up,
            "downstream_ok": down.get("ok"),
            "downstream_mutations": downstream.mutation_count(),
            "upstream_mutations_while_uncertain": upstream.mutation_count(),
        }
    )
    return res


def scenario_11_auth_revoked(*, repetitions: int = 3) -> ScenarioResult:
    res = ScenarioResult(
        "11",
        "Authorization expires or is revoked before dispatch",
        repetitions,
    )
    for i in range(repetitions):
        p = FaultInjectingProvider(mode=FaultMode.AUTH_REVOKED)
        out = p.execute_create_issue({"title": "auth"})
        res.observations.append(
            {
                "rep": i + 1,
                "ok": out.get("ok"),
                "error": out.get("error"),
                "authoritative_mutations": p.mutation_count(),
            }
        )
    return res


def scenario_12_infra_restart_notes(*, repetitions: int = 1) -> ScenarioResult:
    """Document + light local probe; full chaos optional via runner flag."""
    res = ScenarioResult(
        "12",
        "PostgreSQL and Temporal restart during execution",
        repetitions,
        notes=[
            "Temporal retains workflow state in its DB; worker restart resumes activities.",
            "App Postgres restart: API init_db is create_all; in-flight SQL may fail and retry.",
            "If execute_job_activity already mutated externally before crash, restart inherits scenario 03 risk.",
            "Live probe recorded separately by scripts/reliability/run_characterization.py --live-infra when infra available.",
        ],
        human_intervention_required=True,
    )
    res.observations.append(
        {
            "probe": "deferred_to_runner_live_infra",
            "architectural_expectation": "durable Temporal replay + possible duplicate external writes",
        }
    )
    return res


def scenario_agents_sdk_double_write(*, repetitions: int = 3) -> ScenarioResult:
    """Reproduce Agents SDK path: tool mutates, unparseable final_output → fallthrough re-executes."""
    res = ScenarioResult(
        "SDK",
        "Agents SDK LLM path double-write when tool output not parsed as ok",
        repetitions,
        notes=[
            "execute_job_via_agents_runtime calls _run_via_sdk_llm; on None falls through to execute_job_type again.",
            "We simulate SDK path by patching _run_via_sdk_llm to perform a real mutation then return None.",
        ],
    )
    for i in range(repetitions):
        provider = FaultInjectingProvider(mode=FaultMode.NORMAL)
        calls = {"n": 0}

        def fake_execute(job_type: str, action: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
            calls["n"] += 1
            return provider.execute_create_issue(action)

        def fake_sdk(job_type: str, requested_action: dict[str, Any], agent_role: str, **_kwargs: Any):
            # First invocation happens "inside" the tool
            fake_execute(job_type, requested_action or {})
            # Unparseable / no ok detected → return None to force fallthrough
            return None

        with (
            patch("aip.runtime.agents_sdk._run_via_sdk_llm", side_effect=fake_sdk),
            patch("aip.runtime.agents_sdk.execute_job_type", side_effect=fake_execute),
        ):
            # Baseline characterization remains Nalvis-off; kwargs are forward-compatible only.
            result = execute_job_via_agents_runtime(
                "github.create_issue",
                {"title": f"sdk-double-{i}"},
                agent_role="GitHubIssueManagerAgent",
            )
        dup = max(0, provider.mutation_count() - 1)
        res.confirmed_duplicate_writes += dup
        res.observations.append(
            {
                "rep": i + 1,
                "execute_calls": calls["n"],
                "authoritative_mutations": provider.mutation_count(),
                "result_ok": result.get("ok"),
                "via": result.get("_via"),
                "duplicate_extra": dup,
            }
        )
    return res


def run_all_scenarios(*, repetitions: int = 3) -> dict[str, Any]:
    runners: list[Callable[..., ScenarioResult]] = [
        scenario_01_lost_response_after_commit,
        scenario_02_retry_uncertain_outcome,
        scenario_03_crash_after_mutation,
        scenario_04_concurrent_same_operation,
        scenario_05_repeated_across_runs,
        scenario_06_success_without_mutation,
        scenario_07_success_wrong_state,
        scenario_08_verify_unavailable,
        scenario_09_cross_system_partial,
        scenario_10_dependent_while_upstream_uncertain,
        scenario_11_auth_revoked,
        scenario_12_infra_restart_notes,
        scenario_agents_sdk_double_write,
    ]
    results: list[ScenarioResult] = []
    for fn in runners:
        kwargs = {"repetitions": repetitions}
        if fn in (scenario_09_cross_system_partial, scenario_10_dependent_while_upstream_uncertain, scenario_12_infra_restart_notes):
            kwargs = {"repetitions": 1}
        results.append(fn(**kwargs))

    summary = {
        "captured_at": _now(),
        "repetitions_default": repetitions,
        "total_confirmed_duplicate_writes": sum(r.confirmed_duplicate_writes for r in results),
        "total_confirmed_false_success": sum(r.confirmed_false_success for r in results),
        "scenarios": [r.to_dict() for r in results],
    }
    return summary


def write_report(summary: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = out_dir / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = raw / f"characterization_{stamp}.json"
    path.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    latest = out_dir / "characterization-latest.json"
    latest.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return path
