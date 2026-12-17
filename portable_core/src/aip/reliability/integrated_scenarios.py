"""Equivalent reliability scenarios through the Reliability-controlled execution path.

Frozen baseline scenarios in ``aip.reliability`` are unchanged. These runners
measure the integrated application using an independent harness store and
mutation counts. Attribution notes distinguish Reliability vs application-side changes.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Any
from unittest.mock import patch

from aip.reliability.adapters import set_sandbox_store
from aip.reliability.controlled import execute_via_reliability, reset_runtime, set_runtime
from aip.reliability.harness_store import HarnessFault, IndependentHarnessStore
from aip.reliability.runtime_factory import open_sqlite_runtime
from aip.reliability.settings import reliability_settings


@dataclass
class IntegratedScenarioResult:
    scenario_id: str
    name: str
    repetitions: int
    observations: list[dict[str, Any]] = field(default_factory=list)
    confirmed_duplicate_writes: int = 0
    confirmed_false_success: int = 0
    notes: list[str] = field(default_factory=list)
    attribution: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _enable_reliability_env() -> None:
    os.environ["RELIABILITY_ENABLED"] = "true"
    os.environ["RELIABILITY_MODE"] = "sandbox"
    os.environ["RELIABILITY_BACKEND"] = "sqlite"
    reliability_settings.reliability_enabled = True
    reliability_settings.reliability_mode = "sandbox"
    reliability_settings.reliability_backend = "sqlite"


def _with_runtime_store(store: IndependentHarnessStore):
    reset_runtime()
    set_sandbox_store(store)
    runtime = open_sqlite_runtime(ephemeral=True)
    set_runtime(runtime)
    return runtime


def _cleanup() -> None:
    set_sandbox_store(None)
    reset_runtime()


def _action_create(*, title: str, op: str | None = None, **extra: Any) -> dict[str, Any]:
    action = {
        "title": title,
        "body": "integrated-characterization",
        "owner": "sandbox",
        "repo": "reliability",
        **extra,
    }
    if op:
        action["business_operation_id"] = op
    return action


def scenario_i01_lost_response(*, repetitions: int = 3) -> IntegratedScenarioResult:
    res = IntegratedScenarioResult(
        "I01",
        "Lost response after commit — Temporal-style redelivery through Reliability",
        repetitions,
        notes=[
            "Models activity redelivery of the SAME business_operation_id after commit-then-raise.",
            "Independent observe correlates by operation id, not lost-response issue_number.",
        ],
        attribution=[
            "Reliability: single execution claim + observe-after-uncertain (no blind redispatch).",
            "App: durable business_operation_id stamped before dispatch; soft uncertain status (no raise).",
        ],
    )
    _enable_reliability_env()
    for i in range(repetitions):
        store = IndependentHarnessStore(mode=HarnessFault.COMMIT_THEN_RAISE)
        _with_runtime_store(store)
        op = f"intent-lost-{i}"
        action = _action_create(title=f"lost-{i}", op=op)
        first = execute_via_reliability("github.create_issue", action)
        # Redelivery of same authorized intent
        second = execute_via_reliability("github.create_issue", action)
        dup = max(0, store.mutation_count() - 1)
        res.confirmed_duplicate_writes += dup
        res.observations.append(
            {
                "rep": i + 1,
                "first_status": first.get("status") or ("ok" if first.get("ok") else "failed"),
                "second_status": second.get("status") or ("ok" if second.get("ok") else "failed"),
                "first_ok": first.get("ok"),
                "second_ok": second.get("ok"),
                "authoritative_mutations": store.mutation_count(),
                "duplicate_extra": dup,
                "first_reliability": first.get("reliability"),
                "second_reliability": second.get("reliability"),
            }
        )
        _cleanup()
    return res


def scenario_i03_crash_redelivery(*, repetitions: int = 3) -> IntegratedScenarioResult:
    res = IntegratedScenarioResult(
        "I03",
        "Crash after mutation — re-invoke same operation id",
        repetitions,
        attribution=[
            "Reliability: redelivery of same operation does not acquire a second write claim.",
            "App: stable business_operation_id across retries.",
        ],
    )
    _enable_reliability_env()
    for i in range(repetitions):
        store = IndependentHarnessStore(mode=HarnessFault.NORMAL)
        _with_runtime_store(store)
        op = f"intent-crash-{i}"
        action = _action_create(title=f"crash-{i}", op=op)
        first = execute_via_reliability("github.create_issue", action)
        second = execute_via_reliability("github.create_issue", action)
        dup = max(0, store.mutation_count() - 1)
        res.confirmed_duplicate_writes += dup
        res.observations.append(
            {
                "rep": i + 1,
                "first_ok": first.get("ok"),
                "second_ok": second.get("ok"),
                "authoritative_mutations": store.mutation_count(),
                "duplicate_extra": dup,
            }
        )
        _cleanup()
    return res


def scenario_i04_concurrent_same_operation(*, repetitions: int = 2) -> IntegratedScenarioResult:
    res = IntegratedScenarioResult(
        "I04",
        "Overlapping redelivery storm of the same durable business operation",
        repetitions,
        notes=[
            "Baseline scenario 04 used true multithreaded connector calls.",
            "Reliability SQLite preview ledgers are not safe for multithreaded writers; this "
            "scenario models an overlapping redelivery storm (4 rapid same-op submits).",
            "True multithreaded claim fencing belongs on the Postgres+Temporal path.",
        ],
        attribution=[
            "Reliability: operation primary key + single execution claim for one op id.",
            "App: shared business_operation_id for one intent (not run_id-derived).",
        ],
    )
    _enable_reliability_env()
    for i in range(repetitions):
        store = IndependentHarnessStore(mode=HarnessFault.NORMAL)
        _with_runtime_store(store)
        op = f"intent-concurrent-{i}"
        action = _action_create(title="concurrent-same", op=op)
        results = [execute_via_reliability("github.create_issue", action) for _ in range(4)]
        dup = max(0, store.mutation_count() - 1)
        res.confirmed_duplicate_writes += dup
        res.observations.append(
            {
                "rep": i + 1,
                "authoritative_mutations": store.mutation_count(),
                "oks": sum(1 for r in results if r.get("ok")),
                "duplicate_extra": dup,
                "mode": "serial_redelivery_storm",
            }
        )
        _cleanup()
    return res


def scenario_i05_cross_run_same_intent(*, repetitions: int = 2) -> IntegratedScenarioResult:
    res = IntegratedScenarioResult(
        "I05",
        "Repeated submission across runs with reused intent_key / business_operation_id",
        repetitions,
        notes=[
            "Intentional identical work must mint a NEW business_operation_id.",
            "This scenario reuses the same id to model duplicate execution of one intent.",
        ],
        attribution=[
            "App: durable id via intent_key/business_operation_id (not run_id).",
            "Reliability: same operation id → at most one write.",
        ],
    )
    _enable_reliability_env()
    for i in range(repetitions):
        store = IndependentHarnessStore(mode=HarnessFault.NORMAL)
        _with_runtime_store(store)
        action = _action_create(title="cross-run", op=f"shared-intent-{i}")
        a = execute_via_reliability("github.create_issue", action)
        b = execute_via_reliability("github.create_issue", action)
        dup = max(0, store.mutation_count() - 1)
        res.confirmed_duplicate_writes += dup
        res.observations.append(
            {
                "rep": i + 1,
                "authoritative_mutations": store.mutation_count(),
                "first_ok": a.get("ok"),
                "second_ok": b.get("ok"),
                "duplicate_extra": dup,
            }
        )
        _cleanup()
    return res


def scenario_i06_success_without_mutation(*, repetitions: int = 2) -> IntegratedScenarioResult:
    res = IntegratedScenarioResult(
        "I06",
        "Provider reports success without authoritative mutation",
        repetitions,
        attribution=[
            "Reliability: independent observe → NO_EVIDENCE/FAIL; mutation response is not evidence.",
            "App: maps non-PASS verdicts to ok=false (status failed/uncertain).",
        ],
    )
    _enable_reliability_env()
    for i in range(repetitions):
        store = IndependentHarnessStore(mode=HarnessFault.SUCCESS_WITHOUT_MUTATION)
        _with_runtime_store(store)
        out = execute_via_reliability(
            "github.create_issue",
            _action_create(title="ghost", op=f"ghost-{i}"),
        )
        false_success = bool(out.get("ok")) and store.mutation_count() == 0
        if false_success:
            res.confirmed_false_success += 1
        res.observations.append(
            {
                "rep": i + 1,
                "claimed_ok": out.get("ok"),
                "status": out.get("status"),
                "authoritative_mutations": store.mutation_count(),
                "reliability": out.get("reliability"),
                "false_success": false_success,
            }
        )
        _cleanup()
    return res


def scenario_i10_downstream_held(*, repetitions: int = 1) -> IntegratedScenarioResult:
    res = IntegratedScenarioResult(
        "I10",
        "Downstream comment held until upstream create_issue evidence PASSes",
        repetitions,
        notes=[
            "Upstream starts without authoritative mutation (NO_EVIDENCE).",
            "Downstream submits with requires → decision=held, status=pending, 0 writes.",
            "After independent upstream observation PASSes, resume releases downstream once.",
        ],
        attribution=[
            "Reliability: Requires() hold/release + claim-gated downstream dispatch.",
            "App: requires mapping; pending status; gate-aligned grant renew on release.",
        ],
    )
    _enable_reliability_env()
    import json
    import time

    from nalvis.core import Requires, approval_request

    from aip.reliability.adapters import expected_for, params_for
    from aip.reliability.authority_local import grant_ttl, issue_grant
    from aip.reliability.harness_store import StoredMutation
    from aip.reliability.registry import CONTRACT_VERSIONS

    for i in range(repetitions):
        store = IndependentHarnessStore(mode=HarnessFault.SUCCESS_WITHOUT_MUTATION)
        runtime = _with_runtime_store(store)
        up_op = f"upstream-issue-{i}"
        down_op = f"downstream-comment-{i}"

        up = execute_via_reliability(
            "github.create_issue",
            _action_create(title=f"up-{i}", op=up_op),
        )
        down_action = {
            "business_operation_id": down_op,
            "body": "thanks",
            "issue_number": "1",
            "repo": "sandbox/reliability",
            "requires": [
                {"operation": up_op, "effect": effect, "max_age": 120}
                for effect in ("receipt", "title", "repo", "operation")
            ],
        }
        held = execute_via_reliability("github.comment_issue", down_action)
        held_decision = runtime._decision(down_op)
        pre_down = len(store.mutations_for(down_op))

        # Establish authoritative upstream evidence independently (not from lost response IDs).
        store.mode = HarnessFault.NORMAL
        store.by_operation[up_op] = [
            StoredMutation(
                operation=up_op,
                job_type="github.create_issue",
                subject="reliability",
                params={
                    "title": f"up-{i}",
                    "body": "integrated-characterization",
                    "repo": "sandbox/reliability",
                    "job_type": "github.create_issue",
                },
                mutation_id=f"repair-{i}",
                attempt=1,
            )
        ]
        up_verdicts = (runtime.reconcile(up_op) or {}).get("verdicts") or {}

        intent, _entry = runtime._action(down_op)
        gate = runtime.db.execute(
            "SELECT declaration FROM gates WHERE tenant=? AND env=? AND op=?",
            (*runtime.scope, down_op),
        ).fetchone()
        version = CONTRACT_VERSIONS["github.comment_issue"]
        release_req = approval_request(
            runtime.scope,
            down_op,
            intent,
            json.loads(gate[0]),
            runtime.versions[version][0],
        )
        release_grant = issue_grant(
            release_req, principal="operator", expires_at=time.time() + grant_ttl()
        )
        released = runtime.resume(down_op, authorized=release_grant)
        down_verdicts = (released.get("verdicts") or (runtime._latest(down_op) or {}).get("verdicts") or {})

        res.observations.append(
            {
                "rep": i + 1,
                "held_status": held.get("status"),
                "held_ok": held.get("ok"),
                "held_decision": held_decision.get("decision"),
                "upstream_initial_status": up.get("status"),
                "pre_release_downstream_mutations": pre_down,
                "upstream_ok": bool(up_verdicts) and all(v == "PASS" for v in up_verdicts.values()),
                "upstream_mutations": len(store.mutations_for(up_op)),
                "released_ok": bool(down_verdicts) and all(v == "PASS" for v in down_verdicts.values()),
                "downstream_mutations": len(store.mutations_for(down_op)),
                "total_mutations": store.mutation_count(),
                "up_verdicts": up_verdicts,
                "down_verdicts": down_verdicts,
            }
        )
        _cleanup()
    return res


def scenario_i_sdk_paths_use_boundary(*, repetitions: int = 2) -> IntegratedScenarioResult:
    res = IntegratedScenarioResult(
        "I-SDK",
        "Agents SDK tool + fallback both enter Reliability boundary",
        repetitions,
        attribution=[
            "App: execute_job_type routes integrated types to Reliability; SDK tool and fallback both call it.",
            "Reliability: second invocation of same operation id does not double-write.",
        ],
    )
    _enable_reliability_env()
    from aip.runtime.agents_sdk import execute_job_via_agents_runtime

    for i in range(repetitions):
        store = IndependentHarnessStore(mode=HarnessFault.NORMAL)
        _with_runtime_store(store)
        action = _action_create(title=f"sdk-{i}", op=f"sdk-op-{i}")
        calls = {"n": 0}
        real = execute_via_reliability

        def counting(job_type, requested_action, **kwargs):
            calls["n"] += 1
            return real(job_type, requested_action, **kwargs)

        with patch("aip.reliability.controlled.execute_via_reliability", side_effect=counting):
            # Force fallback path (no LLM): still must hit boundary via execute_job_type.
            with patch("aip.runtime.agents_sdk.llm_configured", return_value=False):
                first = execute_job_via_agents_runtime("github.create_issue", action, job_id=f"job-{i}")
            # Simulate fallthrough double invoke of the runtime entrypoint.
            second = execute_job_via_agents_runtime("github.create_issue", action, job_id=f"job-{i}")
        dup = max(0, store.mutation_count() - 1)
        res.confirmed_duplicate_writes += dup
        res.observations.append(
            {
                "rep": i + 1,
                "boundary_calls": calls["n"],
                "authoritative_mutations": store.mutation_count(),
                "first_ok": first.get("ok"),
                "second_ok": second.get("ok"),
                "duplicate_extra": dup,
            }
        )
        _cleanup()
    return res


def scenario_i11_unauthorized(*, repetitions: int = 1) -> IntegratedScenarioResult:
    res = IntegratedScenarioResult(
        "I11",
        "Unsigned/unauthorized dispatch rejected — zero mutations",
        repetitions,
        attribution=["Reliability: GrantVerifier rejects unauthorized submit."],
    )
    _enable_reliability_env()
    store = IndependentHarnessStore(mode=HarnessFault.NORMAL)
    _with_runtime_store(store)
    out = execute_via_reliability(
        "github.create_issue",
        _action_create(title="unauth", op="unauth-1", reliability_force_unauthorized=True),
    )
    res.observations.append(
        {
            "ok": out.get("ok"),
            "error": out.get("error"),
            "authoritative_mutations": store.mutation_count(),
        }
    )
    _cleanup()
    return res


def run_integrated_scenarios(*, repetitions: int = 2) -> dict[str, Any]:
    _enable_reliability_env()
    runners = [
        scenario_i01_lost_response,
        scenario_i03_crash_redelivery,
        scenario_i04_concurrent_same_operation,
        scenario_i05_cross_run_same_intent,
        scenario_i06_success_without_mutation,
        scenario_i10_downstream_held,
        scenario_i_sdk_paths_use_boundary,
        scenario_i11_unauthorized,
    ]
    scenarios = [fn(repetitions=repetitions) for fn in runners]
    return {
        "kind": "reliability_integrated_characterization",
        "repetitions": repetitions,
        "total_confirmed_duplicate_writes": sum(s.confirmed_duplicate_writes for s in scenarios),
        "total_confirmed_false_success": sum(s.confirmed_false_success for s in scenarios),
        "scenarios": [s.to_dict() for s in scenarios],
    }
