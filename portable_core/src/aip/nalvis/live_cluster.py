"""Nalvis Postgres+Temporal: publisher in API/worker process, workers in dedicated process."""

from __future__ import annotations

import asyncio
import os
import threading
from typing import Any

from temporalio.client import Client

from aip.nalvis.distributed import (
    DEFAULT_DSN,
    DEFAULT_TEMPORAL,
    DistributedCluster,
    await_run_with_workers,
    connect_temporal,
    ensure_migrated,
    execute_distributed,
    open_publisher,
    start_cluster,
)
from aip.nalvis.registry import configured_job_types
from aip.nalvis.settings import nalvis_settings

_PUBLISHER_LOCK = threading.Lock()
_PUBLISHER: dict[str, Any] | None = None
_CLIENT: Client | None = None
_LOOP: asyncio.AbstractEventLoop | None = None
_THREAD: threading.Thread | None = None


def _use_external_workers() -> bool:
    return (os.environ.get("NALVIS_EXTERNAL_WORKERS") or "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def _loop_thread(loop: asyncio.AbstractEventLoop) -> None:
    asyncio.set_event_loop(loop)
    loop.run_forever()


def _ensure_loop() -> asyncio.AbstractEventLoop:
    global _LOOP, _THREAD
    if _LOOP and _LOOP.is_running():
        return _LOOP
    with _PUBLISHER_LOCK:
        if _LOOP and _LOOP.is_running():
            return _LOOP
        _LOOP = asyncio.new_event_loop()
        _THREAD = threading.Thread(target=_loop_thread, args=(_LOOP,), daemon=True, name="nalvis-publisher-loop")
        _THREAD.start()
        return _LOOP


async def _client_async() -> Client:
    global _CLIENT
    if _CLIENT is not None:
        return _CLIENT
    _CLIENT = await connect_temporal(nalvis_settings.nalvis_temporal_host or DEFAULT_TEMPORAL)
    return _CLIENT


def _publisher_cluster_dict() -> dict[str, Any]:
    """Lightweight handle for submit/wait (no in-process Nalvis activity workers)."""
    global _PUBLISHER
    if _PUBLISHER is not None:
        return _PUBLISHER
    with _PUBLISHER_LOCK:
        if _PUBLISHER is not None:
            return _PUBLISHER
        ensure_migrated(nalvis_settings.nalvis_pg_dsn or DEFAULT_DSN)
        runtime = open_publisher(
            dsn=nalvis_settings.nalvis_pg_dsn,
            tenant=nalvis_settings.nalvis_tenant,
            environment=nalvis_settings.nalvis_environment,
            job_types=sorted(configured_job_types()),
            reattach=True,
        )
        loop = _ensure_loop()
        fut = asyncio.run_coroutine_threadsafe(_client_async(), loop)
        client = fut.result(timeout=120)
        _PUBLISHER = {
            "client": client,
            "publisher_runtime": runtime,
            "dsn": nalvis_settings.nalvis_pg_dsn or DEFAULT_DSN,
            "tenant": nalvis_settings.nalvis_tenant,
            "environment": nalvis_settings.nalvis_environment,
        }
        return _PUBLISHER


def get_publisher_cluster() -> DistributedCluster:
    data = _publisher_cluster_dict()
    return DistributedCluster(
        dsn=str(data["dsn"]),
        temporal_address=nalvis_settings.nalvis_temporal_host or DEFAULT_TEMPORAL,
        tenant=str(data["tenant"]),
        environment=str(data["environment"]),
        client=data["client"],
        publisher_runtime=data["publisher_runtime"],
    )


async def _hold_workers(cluster: DistributedCluster) -> None:
    from contextlib import AsyncExitStack

    async with AsyncExitStack() as stack:
        for w in cluster.workers:
            await stack.enter_async_context(w)
        await asyncio.Event().wait()


async def run_nalvis_worker_process() -> None:
    """Entry for ``scripts/nalvis_live/nalvis_worker.py`` — polls Nalvis task queues only."""
    cluster = await start_cluster(
        tenant=nalvis_settings.nalvis_tenant,
        environment=nalvis_settings.nalvis_environment,
        job_types=sorted(configured_job_types()),
    )
    print(
        f"nalvis_worker tenant={cluster.tenant} queues={cluster.task_queues}",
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
    if not _use_external_workers():
        # Legacy in-process cluster (characterization tests only).
        cluster = get_live_cluster_embedded()
    else:
        cluster = get_publisher_cluster()

    loop = _ensure_loop()

    async def _run() -> dict[str, Any]:
        return await execute_distributed(
            job_type,
            action,
            cluster=cluster,
            job_id=job_id,
            timeout=timeout,
        )

    fut = asyncio.run_coroutine_threadsafe(_run(), loop)
    return fut.result(timeout=timeout + 60)


# ---- embedded cluster (tests / sqlite path) ----

_CLUSTER: DistributedCluster | None = None


async def _get_cluster_embedded_async() -> DistributedCluster:
    global _CLUSTER
    if _CLUSTER is not None:
        return _CLUSTER
    _CLUSTER = await start_cluster(
        tenant=nalvis_settings.nalvis_tenant,
        environment=nalvis_settings.nalvis_environment,
        job_types=sorted(configured_job_types()),
    )
    asyncio.create_task(_hold_workers(_CLUSTER))
    await asyncio.sleep(0.2)
    return _CLUSTER


def get_live_cluster_embedded() -> DistributedCluster:
    loop = _ensure_loop()
    fut = asyncio.run_coroutine_threadsafe(_get_cluster_embedded_async(), loop)
    return fut.result(timeout=120)


def get_live_cluster() -> DistributedCluster:
    """Backward compatible name — publisher-only when external workers enabled."""
    return get_publisher_cluster()


def shutdown_live_cluster() -> None:
    global _CLUSTER, _PUBLISHER, _CLIENT, _LOOP, _THREAD
    if _CLUSTER is not None:
        try:
            _CLUSTER.close()
        except Exception:  # noqa: BLE001
            pass
        _CLUSTER = None
    if _PUBLISHER is not None:
        try:
            pub = _PUBLISHER.get("publisher_runtime")
            if pub is not None:
                pub.close()
        except Exception:  # noqa: BLE001
            pass
        _PUBLISHER = None
    _CLIENT = None
    if _LOOP and _LOOP.is_running():
        _LOOP.call_soon_threadsafe(_LOOP.stop)
    _LOOP = None
    _THREAD = None