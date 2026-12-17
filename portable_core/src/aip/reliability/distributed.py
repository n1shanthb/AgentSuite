"""Postgres + Temporal distributed execution for the reliability layer.

Uses the installed engine's task-queue prefix on the existing Temporal server.
AgentSuite product workflows stay on ``agentsuite-main``.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from nalvis.bindings import manifest
from nalvis.core import Requires, encode
from nalvis.postgres import PostgresRuntime, migrate
from nalvis.temporal_runtime import TASK_QUEUE, TemporalHandoff, scoped_queue, worker, workflow_id
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

from aip.reliability.adapters import ADAPTERS, BOUND_SOURCE, expected_for, params_for, set_sandbox_store
from aip.reliability.authority_local import experiment_verifier, grant_ttl, issue_grant
from aip.reliability.operation_id import ensure_business_operation_id
from aip.reliability.registry import CONTRACT_FIELDS, CONTRACT_VERSIONS
from aip.reliability.settings import reliability_settings, sandbox_only


DEFAULT_DSN = "postgresql://agentsuite:agentsuite@localhost:5432/reliability"
DEFAULT_TEMPORAL = "localhost:7233"


@dataclass
class DistributedCluster:
    dsn: str
    temporal_address: str
    tenant: str
    environment: str
    client: Client
    publisher_runtime: PostgresRuntime
    workers: list[Any] = field(default_factory=list)
    executors: list[ThreadPoolExecutor] = field(default_factory=list)
    task_queues: list[str] = field(default_factory=list)

    @property
    def scope(self) -> tuple[str, str]:
        return (self.tenant, self.environment)

    def close(self) -> None:
        for ex in self.executors:
            ex.shutdown(wait=False, cancel_futures=True)
        try:
            self.publisher_runtime.close()
        except Exception:  # noqa: BLE001
            pass


def _bind_version(runtime: PostgresRuntime, job_type: str, *, reattach: bool = False) -> None:
    adapter = ADAPTERS[job_type]
    version = CONTRACT_VERSIONS[job_type]
    fields = sorted(set(CONTRACT_FIELDS[job_type]))
    config = dict(adapter.binding_config)
    _, identity = manifest(
        adapter.execute,
        adapter.observe,
        config,
        fields,
        BOUND_SOURCE,
        300,
        1,
        encode([0, []]),
    )
    if reattach:
        try:
            runtime.bind(
                version,
                fields,
                BOUND_SOURCE,
                adapter.execute,
                adapter.observe,
                approved=None,
                binding_config=config,
                reattach=True,
            )
            return
        except (PermissionError, ValueError):
            pass
    review = issue_grant(
        ["bind", *runtime.scope, version, identity],
        principal="reviewer",
        expires_at=time.time() + 3600,
    )
    runtime.bind(
        version,
        fields,
        BOUND_SOURCE,
        adapter.execute,
        adapter.observe,
        approved=review,
        binding_config=config,
    )


def ensure_migrated(dsn: str | None = None) -> str:
    dsn = dsn or reliability_settings.reliability_pg_dsn or DEFAULT_DSN
    migrate(dsn)
    return dsn


async def connect_temporal(address: str | None = None, *, timeout: float = 60) -> Client:
    address = address or reliability_settings.reliability_temporal_host or DEFAULT_TEMPORAL

    async def _connect() -> Client:
        while True:
            try:
                return await asyncio.wait_for(Client.connect(address), timeout=2)
            except (RuntimeError, TimeoutError, OSError):
                await asyncio.sleep(0.5)

    return await asyncio.wait_for(_connect(), timeout=timeout)


def open_publisher(
    *,
    dsn: str | None = None,
    tenant: str | None = None,
    environment: str | None = None,
    job_types: list[str] | None = None,
    reattach: bool = False,
    migrate_schema: bool | None = None,
) -> PostgresRuntime:
    if not sandbox_only():
        raise RuntimeError("distributed Reliability path is sandbox-only")
    # Never migrate concurrently from worker threads — migrate once on cluster start.
    if migrate_schema is None:
        migrate_schema = not reattach
    if migrate_schema:
        dsn = ensure_migrated(dsn)
    else:
        dsn = dsn or reliability_settings.reliability_pg_dsn or DEFAULT_DSN
    tenant = tenant or reliability_settings.reliability_tenant
    environment = environment or reliability_settings.reliability_environment
    runtime = PostgresRuntime(dsn, tenant, environment, authority=experiment_verifier())
    for jt in job_types or list(ADAPTERS.keys()):
        _bind_version(runtime, jt, reattach=reattach)
    return runtime


def make_worker_factory(dsn: str, scope: tuple[str, str], job_type: str) -> Callable[[], PostgresRuntime]:
    def factory() -> PostgresRuntime:
        runtime = PostgresRuntime(dsn, *scope, authority=experiment_verifier())
        _bind_version(runtime, job_type, reattach=True)
        return runtime

    return factory


async def start_cluster(
    *,
    dsn: str | None = None,
    temporal_address: str | None = None,
    tenant: str | None = None,
    environment: str | None = None,
    job_types: list[str] | None = None,
) -> DistributedCluster:
    dsn = ensure_migrated(dsn)
    temporal_address = temporal_address or DEFAULT_TEMPORAL
    client = await connect_temporal(temporal_address)
    publisher = open_publisher(
        dsn=dsn,
        tenant=tenant,
        environment=environment,
        job_types=job_types,
        reattach=True,
        migrate_schema=False,
    )
    cluster = DistributedCluster(
        dsn=dsn,
        temporal_address=temporal_address,
        tenant=publisher.scope[0],
        environment=publisher.scope[1],
        client=client,
        publisher_runtime=publisher,
    )
    for jt in job_types or list(ADAPTERS.keys()):
        version = CONTRACT_VERSIONS[jt]
        factory = make_worker_factory(dsn, publisher.scope, jt)
        instance, executor = worker(
            client,
            factory,
            scope=publisher.scope,
            contract_version=version,
            task_queue=TASK_QUEUE,
        )
        cluster.workers.append(instance)
        cluster.executors.append(executor)
        cluster.task_queues.append(scoped_queue(publisher.scope, version, TASK_QUEUE))
    return cluster


@contextmanager
def running_workers(cluster: DistributedCluster) -> Iterator[DistributedCluster]:
    """Enter async workers via nested event-loop friendly runner.

    Prefer ``async with`` helpers in async tests; this sync CM is for scripts that
    manage the event loop themselves.
    """
    raise RuntimeError("use async_run_cluster / await_run_with_workers instead")


async def await_run_with_workers(cluster: DistributedCluster, coro):
    """Run coroutine while all Reliability Temporal workers are active."""
    # Nest workers: enter all contexts
    from contextlib import AsyncExitStack

    async with AsyncExitStack() as stack:
        for w in cluster.workers:
            await stack.enter_async_context(w)
        return await coro


def submit_operation(
    runtime: PostgresRuntime,
    *,
    job_type: str,
    action: dict[str, Any],
    job_id: str | None = None,
    requires: tuple[Requires, ...] | list | None = None,
    authorized: Any = None,
    force_unauthorized: bool = False,
) -> dict[str, Any]:
    """Queue a controlled action onto the Temporal outbox (no local execute)."""
    action, operation = ensure_business_operation_id(
        action or {},
        tenant=runtime.scope[0],
        environment=runtime.scope[1],
        job_type=job_type,
        job_id=job_id,
    )
    version = CONTRACT_VERSIONS[job_type]
    params = params_for(job_type, action)
    params["operation"] = operation
    expected = expected_for(job_type, {**params, "operation": operation}, operation)
    subject = str(action.get("subject") or params.get("repo") or "sandbox/reliability")
    reqs: tuple[Requires, ...] = ()
    if requires:
        reqs = tuple(requires) if not isinstance(requires, tuple) else requires
    elif action.get("requires"):
        reqs = tuple(
            Requires(str(i["operation"]), str(i["effect"]), float(i.get("max_age") or 300))
            for i in action["requires"]
        )
    args = (operation, version, subject, params, expected)
    if force_unauthorized or action.get("reliability_force_unauthorized"):
        try:
            runtime.submit(*args, entry="controlled", authorized=False, requires=reqs, temporal_handoff=True)
            return {"ok": False, "error": "expected rejection", "operation": operation}
        except PermissionError as exc:
            return {
                "ok": False,
                "status": "failed",
                "error": f"reliability authorization rejected: {exc}",
                "business_operation_id": operation,
                "reliability": {"decision": "rejected"},
            }
    grant = authorized
    if grant is None:
        grant = issue_grant(
            runtime.request_for(*args, requires=reqs),
            principal="operator",
            expires_at=time.time() + grant_ttl(),
        )
    result = runtime.submit(
        *args,
        entry="controlled",
        authorized=grant,
        requires=reqs,
        temporal_handoff=True,
    )
    return {
        "ok": True,
        "status": "queued",
        "business_operation_id": operation,
        "workflow_ref": result.get("workflow_ref"),
        "decision": result.get("decision"),
        "job_type": job_type,
        "grant": grant,
        "args": args,
        "requires": reqs,
    }


async def flush_and_wait(
    cluster: DistributedCluster,
    refs: list[str],
    *,
    timeout: float = 90,
) -> dict[str, Any]:
    started = time.monotonic()
    publisher = TemporalHandoff(
        cluster.client,
        cluster.publisher_runtime,
        task_queue=TASK_QUEUE,
        contract_version=None,
    )
    delivered = await publisher.flush(limit=max(10, len(refs) * 2))
    handles = [cluster.client.get_workflow_handle(workflow_id(ref)) for ref in refs]

    async def _wait_handle(handle):
        while True:
            try:
                return await handle.result()
            except RPCError as exc:
                if exc.status != RPCStatusCode.NOT_FOUND:
                    raise
                # Durable submission may still be in the outbox until publisher flush catches up.
                await asyncio.sleep(0.1)

    timed_out = False
    try:
        results = await asyncio.wait_for(
            asyncio.gather(*(_wait_handle(h) for h in handles), return_exceptions=True),
            timeout=timeout,
        )
    except TimeoutError:
        timed_out = True
        results = ["TimeoutError: workflow still open (unresolved within test budget)"] * len(handles)
    # Second flush for dependent releases / follow-up outbox rows.
    delivered2 = await publisher.flush(limit=100)
    elapsed = time.monotonic() - started
    return {
        "delivered": delivered,
        "delivered_followup": delivered2,
        "workflow_results": [repr(r) if isinstance(r, BaseException) else r for r in results],
        "elapsed_seconds": round(elapsed, 3),
        "timed_out": timed_out,
        "task_queues": list(cluster.task_queues),
    }


def evidence_for(runtime: PostgresRuntime, operation: str) -> dict[str, Any]:
    latest = runtime._latest(operation) or {}
    history = []
    try:
        history = [kind for kind, _, _ in runtime.history(operation)]
    except Exception:  # noqa: BLE001
        history = []
    return {
        "verdicts": dict(latest.get("verdicts") or {}),
        "lifecycle": latest.get("lifecycle"),
        "facts": dict(latest.get("facts") or {}),
        "events": history,
        "decision": (runtime._decision(operation) or {}).get("decision"),
    }


async def execute_distributed(
    job_type: str,
    action: dict[str, Any],
    *,
    cluster: DistributedCluster,
    job_id: str | None = None,
    timeout: float = 90,
) -> dict[str, Any]:
    """Submit one operation through Temporal handoff and wait for lifecycle."""
    queued = submit_operation(cluster.publisher_runtime, job_type=job_type, action=action, job_id=job_id)
    if not queued.get("ok") and queued.get("status") != "queued":
        return queued
    if queued.get("decision") == "queued" or queued.get("workflow_ref"):
        wait = await flush_and_wait(cluster, [queued["workflow_ref"]], timeout=timeout)
    else:
        wait = {"elapsed_seconds": 0, "note": "not queued"}
    ev = evidence_for(cluster.publisher_runtime, queued["business_operation_id"])
    verdicts = ev["verdicts"]
    all_pass = bool(verdicts) and all(v == "PASS" for v in verdicts.values())
    any_fail = any(v == "FAIL" for v in verdicts.values())
    any_noev = any(v == "NO_EVIDENCE" for v in verdicts.values())
    uncertain = "dispatch_uncertain" in ev["events"] or bool(wait.get("timed_out"))
    if all_pass:
        status = "succeeded"
    elif any_fail:
        status = "failed"
    elif uncertain or any_noev:
        status = "uncertain"
    elif ev.get("decision") == "held":
        status = "pending"
    else:
        status = "failed"
    return {
        "ok": all_pass,
        "status": status,
        "business_operation_id": queued["business_operation_id"],
        "reliability": ev,
        "wait": wait,
        "queued": {k: queued.get(k) for k in ("decision", "workflow_ref")},
        "_via": "reliability_distributed",
    }
