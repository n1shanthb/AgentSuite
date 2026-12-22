"""Distributed Postgres+Temporal reliability scenarios (sandbox oracle)."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from nalvis.core import Requires

from aip.nalvis.adapters import set_sandbox_store
from aip.nalvis.distributed import (
    DEFAULT_DSN,
    DEFAULT_TEMPORAL,
    await_run_with_workers,
    evidence_for,
    execute_distributed,
    flush_and_wait,
    start_cluster,
    submit_operation,
)
from aip.nalvis.harness_store import HarnessFault
from aip.nalvis.persistent_harness import PersistentHarnessStore
from aip.nalvis.settings import nalvis_settings


@dataclass
class DistResult:
    scenario_id: str
    name: str
    repetitions: int
    observations: list[dict[str, Any]] = field(default_factory=list)
    confirmed_duplicate_writes: int = 0
    confirmed_false_success: int = 0
    legitimate_successes: int = 0
    unresolved: int = 0
    notes: list[str] = field(default_factory=list)
    attribution: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _enable() -> None:
    nalvis_settings.nalvis_enabled = True
    nalvis_settings.nalvis_mode = "sandbox"
    nalvis_settings.nalvis_backend = "postgres"
    nalvis_settings.nalvis_pg_dsn = DEFAULT_DSN


def _oracle_root() -> Path:
    root = Path("data/nalvis/oracle")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _store(tmp: Path | None = None, mode: HarnessFault = HarnessFault.NORMAL) -> PersistentHarnessStore:
    base = tmp or _oracle_root()
    path = Path(base) / f"provider-{uuid.uuid4().hex}.sqlite"
    return PersistentHarnessStore(path=path, mode=mode)


def _action(title: str, op: str, **extra: Any) -> dict[str, Any]:
    return {
        "title": title,
        "body": "distributed-characterization",
        "owner": "sandbox",
        "repo": "reliability",
        "business_operation_id": op,
        **extra,
    }


async def scenario_d01_lost_response(*, repetitions: int = 5) -> DistResult:
    res = DistResult(
        "D01",
        "Lost response after commit via Temporal lifecycle",
        repetitions,
        attribution=["Nalvis Temporal claim+observe", "App durable business_operation_id"],
    )
    _enable()
    for i in range(repetitions):
        store = _store(mode=HarnessFault.COMMIT_THEN_RAISE)
        set_sandbox_store(store)
        cluster = await start_cluster(job_types=["github.create_issue"])
        try:
            async def body():
                op = f"d01-lost-{uuid.uuid4().hex[:8]}"
                out = await execute_distributed(
                    "github.create_issue",
                    _action(f"lost-{i}", op),
                    cluster=cluster,
                )
                q2 = submit_operation(
                    cluster.publisher_runtime,
                    job_type="github.create_issue",
                    action=_action(f"lost-{i}", op),
                )
                if q2.get("workflow_ref"):
                    await flush_and_wait(cluster, [q2["workflow_ref"]], timeout=60)
                ev = evidence_for(cluster.publisher_runtime, op)
                return out, ev, store.mutation_count(), store.mutations_for(op)

            out, ev, muts, rows = await await_run_with_workers(cluster, body())
            dup = max(0, muts - 1)
            res.confirmed_duplicate_writes += dup
            if all(v == "PASS" for v in (ev.get("verdicts") or {}).values()) and muts == 1:
                res.legitimate_successes += 1
            elif muts == 0:
                res.unresolved += 1
            elif not all(v == "PASS" for v in (ev.get("verdicts") or {}).values()):
                res.unresolved += 1
            res.observations.append(
                {
                    "rep": i + 1,
                    "ok": out.get("ok"),
                    "status": out.get("status"),
                    "mutations": muts,
                    "duplicate_extra": dup,
                    "verdicts": ev.get("verdicts"),
                    "events": ev.get("events"),
                    "elapsed": (out.get("wait") or {}).get("elapsed_seconds"),
                    "queues": (out.get("wait") or {}).get("task_queues"),
                    "oracle": str(store.path),
                }
            )
        finally:
            cluster.close()
            set_sandbox_store(None)
    return res


async def scenario_d03_crash_after_commit(*, repetitions: int = 5) -> DistResult:
    """Worker stop after provider commit — restart worker, same operation."""
    res = DistResult(
        "D03",
        "Worker terminated after provider commit; restarted worker reconciles",
        repetitions,
        attribution=["Nalvis claim fence + observe", "Temporal workflow resume"],
    )
    _enable()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        for i in range(repetitions):
            store = _store(mode=HarnessFault.COMMIT_THEN_RAISE)
            set_sandbox_store(store)
            cluster = await start_cluster(job_types=["github.create_issue"])
            op = f"d03-crash-{uuid.uuid4().hex[:8]}"
            try:
                async def first_wave():
                    q = submit_operation(
                        cluster.publisher_runtime,
                        job_type="github.create_issue",
                        action=_action(f"crash-{i}", op),
                    )
                    wait = await flush_and_wait(cluster, [q["workflow_ref"]], timeout=60)
                    return q, wait

                q, wait1 = await await_run_with_workers(cluster, first_wave())
                # Stop workers (simulate crash) — workflows may still be open
                for ex in cluster.executors:
                    ex.shutdown(wait=False, cancel_futures=True)
                cluster.executors.clear()
                cluster.workers.clear()

                from nalvis.temporal_runtime import TASK_QUEUE as TQ
                from nalvis.temporal_runtime import worker as nalvis_worker
                from nalvis.temporal_runtime import workflow_id
                from aip.nalvis.distributed import make_worker_factory
                from aip.nalvis.registry import CONTRACT_VERSIONS as CV

                version = CV["github.create_issue"]
                factory = make_worker_factory(cluster.dsn, cluster.scope, "github.create_issue")
                instance, executor = nalvis_worker(
                    cluster.client, factory, scope=cluster.scope, contract_version=version, task_queue=TQ
                )
                cluster.workers = [instance]
                cluster.executors = [executor]

                async def second_wave():
                    handle = cluster.client.get_workflow_handle(workflow_id(q["workflow_ref"]))
                    try:
                        result = await asyncio.wait_for(handle.result(), timeout=60)
                    except Exception as exc:  # noqa: BLE001
                        result = {"error": f"{type(exc).__name__}: {exc}"}
                    q2 = submit_operation(
                        cluster.publisher_runtime,
                        job_type="github.create_issue",
                        action=_action(f"crash-{i}", op),
                    )
                    if q2.get("workflow_ref"):
                        await flush_and_wait(cluster, [q2["workflow_ref"]], timeout=45)
                    return result, evidence_for(cluster.publisher_runtime, op)

                wf_result, ev = await await_run_with_workers(cluster, second_wave())
                muts = store.mutation_count()
                dup = max(0, muts - 1)
                res.confirmed_duplicate_writes += dup
                if all(v == "PASS" for v in (ev.get("verdicts") or {}).values()):
                    res.legitimate_successes += 1
                else:
                    res.unresolved += 1
                res.observations.append(
                    {
                        "rep": i + 1,
                        "mutations": muts,
                        "duplicate_extra": dup,
                        "verdicts": ev.get("verdicts"),
                        "events": ev.get("events"),
                        "first_wait": wait1,
                        "wf_result_type": type(wf_result).__name__,
                    }
                )
            finally:
                cluster.close()
                set_sandbox_store(None)
    return res


async def scenario_d04_parallel_same_operation(*, repetitions: int = 5) -> DistResult:
    res = DistResult(
        "D04",
        "Genuine parallel submissions of the same business_operation_id",
        repetitions,
        attribution=["Nalvis Postgres action PK + claim", "App shared business_operation_id"],
    )
    _enable()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        for i in range(repetitions):
            store = _store(mode=HarnessFault.NORMAL)
            set_sandbox_store(store)
            cluster = await start_cluster(job_types=["github.create_issue"])
            op = f"d04-par-{uuid.uuid4().hex[:8]}"
            action = _action("parallel-same", op)
            try:
                async def body():
                    from aip.nalvis.distributed import open_publisher

                    def _submit(_: int) -> dict[str, Any]:
                        # Each thread: dedicated PostgresRuntime reattached to same scope.
                        rt = open_publisher(
                            dsn=cluster.dsn,
                            tenant=cluster.tenant,
                            environment=cluster.environment,
                            job_types=["github.create_issue"],
                            reattach=True,
                        )
                        try:
                            return submit_operation(rt, job_type="github.create_issue", action=action)
                        except Exception as exc:  # noqa: BLE001
                            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                        finally:
                            try:
                                rt.close()
                            except Exception:  # noqa: BLE001
                                pass

                    with ThreadPoolExecutor(max_workers=4) as pool:
                        futs = [pool.submit(_submit, n) for n in range(4)]
                        parallel = [f.result() for f in as_completed(futs)]
                    refs = list(
                        dict.fromkeys(p["workflow_ref"] for p in parallel if p.get("workflow_ref"))
                    )
                    wait = await flush_and_wait(cluster, refs, timeout=90) if refs else {}
                    ev = evidence_for(cluster.publisher_runtime, op)
                    return parallel[0] if parallel else {}, parallel, wait, ev

                first, parallel, wait, ev = await await_run_with_workers(cluster, body())
                muts = store.mutation_count()
                dup = max(0, muts - 1)
                res.confirmed_duplicate_writes += dup
                if muts == 1 and all(v == "PASS" for v in (ev.get("verdicts") or {}).values()):
                    res.legitimate_successes += 1
                elif muts == 0:
                    res.unresolved += 1
                res.observations.append(
                    {
                        "rep": i + 1,
                        "mutations": muts,
                        "duplicate_extra": dup,
                        "parallel_errors": [p.get("error") for p in parallel if p.get("error")],
                        "verdicts": ev.get("verdicts"),
                        "elapsed": wait.get("elapsed_seconds"),
                    }
                )
            finally:
                cluster.close()
                set_sandbox_store(None)
    return res


async def scenario_d05_cross_run_identity(*, repetitions: int = 5) -> DistResult:
    res = DistResult(
        "D05",
        "Cross-run identity: same business_operation_id vs new job:{id} fallback",
        repetitions,
        notes=[
            "job:{id} fallback does NOT dedupe across workflow runs with new job IDs.",
            "Cross-run dedupe requires reused business_operation_id / intent_key.",
        ],
        attribution=["App identity rules", "Nalvis same-op claim"],
    )
    _enable()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        for i in range(repetitions):
            store = _store()
            set_sandbox_store(store)
            cluster = await start_cluster(job_types=["github.create_issue"])
            try:
                async def body():
                    shared = f"shared-intent-{uuid.uuid4().hex[:8]}"
                    a = await execute_distributed(
                        "github.create_issue", _action("cross", shared), cluster=cluster
                    )
                    b = await execute_distributed(
                        "github.create_issue", _action("cross", shared), cluster=cluster
                    )
                    # Distinct intentional ops with job fallback (different job ids)
                    c = await execute_distributed(
                        "github.create_issue",
                        {"title": "same-title", "body": "x", "owner": "sandbox", "repo": "reliability"},
                        cluster=cluster,
                        job_id=f"job-a-{i}-{uuid.uuid4().hex[:6]}",
                    )
                    d = await execute_distributed(
                        "github.create_issue",
                        {"title": "same-title", "body": "x", "owner": "sandbox", "repo": "reliability"},
                        cluster=cluster,
                        job_id=f"job-b-{i}-{uuid.uuid4().hex[:6]}",
                    )
                    return a, b, c, d

                a, b, c, d = await await_run_with_workers(cluster, body())
                shared_muts = len(store.mutations_for(a["business_operation_id"]))
                distinct_muts = store.mutation_count()
                # shared should be 1; distinct intentional should add 2 more → total >= 3
                dup_shared = max(0, shared_muts - 1)
                res.confirmed_duplicate_writes += dup_shared
                if a.get("ok"):
                    res.legitimate_successes += 1
                if c.get("ok"):
                    res.legitimate_successes += 1
                if d.get("ok"):
                    res.legitimate_successes += 1
                res.observations.append(
                    {
                        "rep": i + 1,
                        "shared_op": a.get("business_operation_id"),
                        "shared_mutations": shared_muts,
                        "job_fallback_ops": [c.get("business_operation_id"), d.get("business_operation_id")],
                        "total_mutations": distinct_muts,
                        "intentional_distinct_not_suppressed": (
                            c.get("business_operation_id") != d.get("business_operation_id")
                            and distinct_muts >= shared_muts + 2
                        ),
                    }
                )
            finally:
                cluster.close()
                set_sandbox_store(None)
    return res


async def scenario_d06_false_success(*, repetitions: int = 5) -> DistResult:
    res = DistResult(
        "D06",
        "Provider success without mutation — independent observe must not PASS",
        repetitions,
        notes=[
            "Workflows may remain open while unresolved (Nalvis escalation window).",
            "Test budget waits briefly then reads ledger verdicts; does not claim workflow closed.",
        ],
        attribution=["Nalvis observation ≠ mutation response"],
    )
    _enable()
    for i in range(repetitions):
        store = _store(mode=HarnessFault.SUCCESS_WITHOUT_MUTATION)
        set_sandbox_store(store)
        cluster = await start_cluster(job_types=["github.create_issue"])
        try:
            async def body():
                # Short timeout: absence of authoritative mutation should yield non-PASS verdicts
                # without waiting for the multi-day unresolved escalation deadline.
                return await execute_distributed(
                    "github.create_issue",
                    _action("ghost", f"ghost-{uuid.uuid4().hex[:8]}"),
                    cluster=cluster,
                    timeout=12,
                )

            out = await await_run_with_workers(cluster, body())
            false_success = bool(out.get("ok")) and store.mutation_count() == 0
            if false_success:
                res.confirmed_false_success += 1
            verdicts = (out.get("nalvis") or {}).get("verdicts") or {}
            false_pass = any(v == "PASS" for v in verdicts.values()) and store.mutation_count() == 0
            if false_pass:
                res.confirmed_false_success += 1
            res.observations.append(
                {
                    "rep": i + 1,
                    "claimed_ok": out.get("ok"),
                    "mutations": store.mutation_count(),
                    "verdicts": verdicts,
                    "events": (out.get("nalvis") or {}).get("events"),
                    "timed_out": (out.get("wait") or {}).get("timed_out"),
                    "false_execution_success": false_success,
                    "false_verification_pass": false_pass,
                }
            )
        finally:
            cluster.close()
            set_sandbox_store(None)
    return res


async def scenario_d10_dependency(*, repetitions: int = 3) -> DistResult:
    res = DistResult(
        "D10",
        "Downstream held until upstream PASS on Temporal path",
        repetitions,
        attribution=["Nalvis Requires + Temporal release", "App nalvis_requires"],
    )
    _enable()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        for i in range(repetitions):
            store = _store()
            set_sandbox_store(store)
            cluster = await start_cluster(
                job_types=["github.create_issue", "github.comment_issue"]
            )
            up = f"up-{uuid.uuid4().hex[:8]}"
            down = f"down-{uuid.uuid4().hex[:8]}"
            try:
                async def body():
                    q_up = submit_operation(
                        cluster.publisher_runtime,
                        job_type="github.create_issue",
                        action=_action(f"up-{i}", up),
                    )
                    q_down = submit_operation(
                        cluster.publisher_runtime,
                        job_type="github.comment_issue",
                        action={
                            "business_operation_id": down,
                            "body": "thanks",
                            "issue_number": "1",
                            "repo": "sandbox/reliability",
                            "nalvis_requires": [
                                {"operation": up, "effect": e, "max_age": 300}
                                for e in ("receipt", "title", "repo", "operation")
                            ],
                        },
                    )
                    held = cluster.publisher_runtime._decision(down)
                    refs = [r for r in (q_up.get("workflow_ref"), q_down.get("workflow_ref")) if r]
                    wait = await flush_and_wait(cluster, refs, timeout=120)
                    # follow-up flush/wait for release
                    await asyncio.sleep(0.5)
                    await flush_and_wait(cluster, refs, timeout=60)
                    return held, evidence_for(cluster.publisher_runtime, up), evidence_for(
                        cluster.publisher_runtime, down
                    ), wait

                held, up_ev, down_ev, wait = await await_run_with_workers(cluster, body())
                up_pass = all(v == "PASS" for v in (up_ev.get("verdicts") or {}).values())
                down_pass = all(v == "PASS" for v in (down_ev.get("verdicts") or {}).values())
                if up_pass and down_pass:
                    res.legitimate_successes += 1
                else:
                    res.unresolved += 1
                res.observations.append(
                    {
                        "rep": i + 1,
                        "held_before": held.get("decision"),
                        "up_mutations": len(store.mutations_for(up)),
                        "down_mutations": len(store.mutations_for(down)),
                        "up_verdicts": up_ev.get("verdicts"),
                        "down_verdicts": down_ev.get("verdicts"),
                        "elapsed": wait.get("elapsed_seconds"),
                    }
                )
            finally:
                cluster.close()
                set_sandbox_store(None)
    return res


async def scenario_d11_unauthorized(*, repetitions: int = 3) -> DistResult:
    res = DistResult("D11", "Unauthorized dispatch rejected", repetitions)
    _enable()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        store = _store()
        set_sandbox_store(store)
        cluster = await start_cluster(job_types=["github.create_issue"])
        try:
            for i in range(repetitions):
                out = submit_operation(
                    cluster.publisher_runtime,
                    job_type="github.create_issue",
                    action=_action("unauth", f"unauth-{uuid.uuid4().hex[:8]}"),
                    force_unauthorized=True,
                )
                res.observations.append(
                    {"rep": i + 1, "ok": out.get("ok"), "mutations": store.mutation_count(), "error": out.get("error")}
                )
                if store.mutation_count() != 0:
                    res.blockers.append("unauthorized path mutated provider")
        finally:
            cluster.close()
            set_sandbox_store(None)
    return res


async def scenario_d12_infra_restart(*, repetitions: int = 1) -> DistResult:
    res = DistResult(
        "D12",
        "PostgreSQL and Temporal container restart probe",
        repetitions,
        notes=["Uses docker restart of agentsuite-postgres and agentsuite-temporal"],
    )
    _enable()
    import subprocess

    t0 = time.monotonic()
    subprocess.run(["docker", "restart", "agentsuite-postgres"], check=False, capture_output=True)
    # wait for pg
    for _ in range(60):
        probe = subprocess.run(
            ["docker", "exec", "agentsuite-postgres", "pg_isready", "-U", "agentsuite", "-d", "nalvis"],
            capture_output=True,
        )
        if probe.returncode == 0:
            break
        time.sleep(0.5)
    pg_ready = time.monotonic() - t0
    t1 = time.monotonic()
    subprocess.run(["docker", "restart", "agentsuite-temporal"], check=False, capture_output=True)
    # wait for temporal
    for _ in range(90):
        try:
            from aip.nalvis.distributed import connect_temporal

            await asyncio.wait_for(connect_temporal(DEFAULT_TEMPORAL, timeout=3), timeout=4)
            break
        except Exception:  # noqa: BLE001
            await asyncio.sleep(1)
    temporal_ready = time.monotonic() - t1
    # Post-restart functional check
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        store = _store()
        set_sandbox_store(store)
        cluster = await start_cluster(job_types=["github.create_issue"])
        try:
            async def body():
                return await execute_distributed(
                    "github.create_issue",
                    _action("post-restart", f"restart-{uuid.uuid4().hex[:8]}"),
                    cluster=cluster,
                )

            out = await await_run_with_workers(cluster, body())
            res.observations.append(
                {
                    "postgres_ready_seconds": round(pg_ready, 3),
                    "temporal_ready_seconds": round(temporal_ready, 3),
                    "post_restart_ok": out.get("ok"),
                    "mutations": store.mutation_count(),
                    "verdicts": (out.get("nalvis") or {}).get("verdicts"),
                    "elapsed": (out.get("wait") or {}).get("elapsed_seconds"),
                }
            )
            if out.get("ok"):
                res.legitimate_successes += 1
        finally:
            cluster.close()
            set_sandbox_store(None)
    return res


async def scenario_d08_verify_unavailable(*, repetitions: int = 3) -> DistResult:
    res = DistResult("D08", "Verification unavailable → NO_EVIDENCE", repetitions)
    _enable()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        for i in range(repetitions):
            store = _store(mode=HarnessFault.NORMAL)
            store.verify_available = False
            set_sandbox_store(store)
            cluster = await start_cluster(job_types=["github.create_issue"])
            try:
                async def body():
                    return await execute_distributed(
                        "github.create_issue",
                        _action("unverifiable", f"noe-{uuid.uuid4().hex[:8]}"),
                        cluster=cluster,
                        timeout=12,
                    )

                out = await await_run_with_workers(cluster, body())
                verdicts = (out.get("nalvis") or {}).get("verdicts") or {}
                res.observations.append(
                    {
                        "rep": i + 1,
                        "ok": out.get("ok"),
                        "mutations": store.mutation_count(),
                        "verdicts": verdicts,
                        "timed_out": (out.get("wait") or {}).get("timed_out"),
                        "all_no_evidence": bool(verdicts) and all(v == "NO_EVIDENCE" for v in verdicts.values()),
                    }
                )
            finally:
                cluster.close()
                set_sandbox_store(None)
    return res


async def run_distributed_suite(*, repetitions: int = 5, include_infra: bool = True) -> dict[str, Any]:
    _enable()
    t0 = time.monotonic()
    runners = [
        (scenario_d01_lost_response, repetitions),
        (scenario_d04_parallel_same_operation, min(repetitions, 3)),
        (scenario_d05_cross_run_identity, repetitions),
        (scenario_d06_false_success, repetitions),
        (scenario_d08_verify_unavailable, min(repetitions, 3)),
        (scenario_d10_dependency, min(repetitions, 3)),
        (scenario_d11_unauthorized, min(repetitions, 3)),
        (scenario_d03_crash_after_commit, min(repetitions, 3)),
    ]
    if include_infra:
        runners.append((scenario_d12_infra_restart, 1))
    scenarios: list[DistResult] = []
    for fn, reps in runners:
        scenarios.append(await fn(repetitions=reps))
    return {
        "kind": "nalvis_distributed_characterization",
        "dsn": DEFAULT_DSN,
        "temporal": DEFAULT_TEMPORAL,
        "task_queue_prefix": "nalvis-actions-v1",
        "elapsed_seconds": round(time.monotonic() - t0, 3),
        "total_confirmed_duplicate_writes": sum(s.confirmed_duplicate_writes for s in scenarios),
        "total_confirmed_false_success": sum(s.confirmed_false_success for s in scenarios),
        "total_legitimate_successes": sum(s.legitimate_successes for s in scenarios),
        "total_unresolved": sum(s.unresolved for s in scenarios),
        "scenarios": [s.to_dict() for s in scenarios],
    }
