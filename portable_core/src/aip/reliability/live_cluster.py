"""Reliability Postgres+Temporal: publisher in API/worker process, workers in dedicated process."""

from __future__ import annotations

import asyncio
import os
import threading
from typing import Any

from temporalio.client import Client

from aip.reliability.distributed import (
    DEFAULT_DSN,
    DEFAULT_TEMPORAL,
    DistributedCluster,
    connect_temporal,
    ensure_migrated,
    execute_distributed,
    open_publisher,
    start_cluster,
)
from aip.reliability.registry import configured_job_types
from aip.reliability.settings import reliability_settings

_PUBLISHER_LOCK = threading.Lock()
_EMBEDDED_LOCK = threading.Lock()
_EMBEDDED: DistributedCluster | None = None


def _use_external_workers() -> bool:
    return (os.environ.get("RELIABILITY_EXTERNAL_WORKERS") or "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


async def _publisher_cluster_once() -> DistributedCluster:
    """One short-lived publisher + Temporal client on this event loop (a10 embedding pattern)."""
    ensure_migrated(reliability_settings.reliability_pg_dsn or DEFAULT_DSN)
    client = await connect_temporal(reliability_settings.reliability_temporal_host or DEFAULT_TEMPORAL)
    runtime = open_publisher(
        dsn=reliability_settings.reliability_pg_dsn,
        tenant=reliability_settings.reliability_tenant,
        environment=reliability_settings.reliability_environment,
        job_types=sorted(configured_job_types()),
        reattach=True,
        migrate_schema=False,
    )
    return DistributedCluster(
        dsn=reliability_settings.reliability_pg_dsn or DEFAULT_DSN,
        temporal_address=reliability_settings.reliability_temporal_host or DEFAULT_TEMPORAL,
        tenant=runtime.scope[0],
        environment=runtime.scope[1],
        client=client,
        publisher_runtime=runtime,
    )


async def _hold_workers(cluster: DistributedCluster) -> None:
    from contextlib import AsyncExitStack

    async with AsyncExitStack() as stack:
        for w in cluster.workers:
            await stack.enter_async_context(w)
        await asyncio.Event().wait()


async def run_reliability_worker_process() -> None:
    """Entry for ``scripts/reliability/reliability_worker.py`` — polls Reliability task queues only."""
    cluster = await start_cluster(
        tenant=reliability_settings.reliability_tenant,
        environment=reliability_settings.reliability_environment,
        job_types=sorted(configured_job_types()),
    )
    print(
        f"reliability_worker tenant={cluster.tenant} queues={cluster.task_queues}",
        flush=True,
    )
    await _hold_workers(cluster)


def run_distributed_sync(
    job_type: str,
    action: dict[str, Any],
    *,
    job_id: str | None = None,
    timeout: float = 90,
) -> dict[str, Any]:
    """Submit + wait off the application's asyncio loop (activity uses ``asyncio.to_thread``)."""

    async def _run_external() -> dict[str, Any]:
        cluster = await _publisher_cluster_once()
        try:
            return await execute_distributed(
                job_type,
                action,
                cluster=cluster,
                job_id=job_id,
                timeout=timeout,
            )
        finally:
            cluster.close()

    async def _run_embedded() -> dict[str, Any]:
        cluster = await _get_cluster_embedded_async()
        return await execute_distributed(
            job_type,
            action,
            cluster=cluster,
            job_id=job_id,
            timeout=timeout,
        )

    coro = _run_external() if _use_external_workers() else _run_embedded()
    # Each call owns a fresh loop — avoids daemon-thread Future.result deadlocks.
    return asyncio.run(asyncio.wait_for(coro, timeout=timeout + 90))


# ---- embedded cluster (tests / characterization only) ----


async def _get_cluster_embedded_async() -> DistributedCluster:
    global _EMBEDDED
    if _EMBEDDED is not None:
        return _EMBEDDED
    with _EMBEDDED_LOCK:
        if _EMBEDDED is not None:
            return _EMBEDDED
        _EMBEDDED = await start_cluster(
            tenant=reliability_settings.reliability_tenant,
            environment=reliability_settings.reliability_environment,
            job_types=sorted(configured_job_types()),
        )
        asyncio.create_task(_hold_workers(_EMBEDDED))
        await asyncio.sleep(0.2)
        return _EMBEDDED


def get_publisher_cluster() -> DistributedCluster:
    """Sync helper for tests; prefer ``run_distributed_sync`` in production paths."""
    return asyncio.run(_publisher_cluster_once())


def get_live_cluster_embedded() -> DistributedCluster:
    return asyncio.run(_get_cluster_embedded_async())


def get_live_cluster() -> DistributedCluster:
    if _use_external_workers():
        return get_publisher_cluster()
    return get_live_cluster_embedded()


def shutdown_live_cluster() -> None:
    global _EMBEDDED
    if _EMBEDDED is not None:
        try:
            _EMBEDDED.close()
        except Exception:  # noqa: BLE001
            pass
        _EMBEDDED = None