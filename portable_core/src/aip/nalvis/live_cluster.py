"""Process-wide Nalvis Postgres+Temporal cluster for live AgentSuite worker."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from aip.nalvis.distributed import DistributedCluster, await_run_with_workers, execute_distributed, start_cluster
from aip.nalvis.registry import configured_job_types
from aip.nalvis.settings import nalvis_settings

_LOCK = threading.Lock()
_CLUSTER: DistributedCluster | None = None
_LOOP: asyncio.AbstractEventLoop | None = None
_THREAD: threading.Thread | None = None


def _loop_thread(loop: asyncio.AbstractEventLoop) -> None:
    asyncio.set_event_loop(loop)
    loop.run_forever()


def _ensure_loop() -> asyncio.AbstractEventLoop:
    global _LOOP, _THREAD
    if _LOOP and _LOOP.is_running():
        return _LOOP
    with _LOCK:
        if _LOOP and _LOOP.is_running():
            return _LOOP
        _LOOP = asyncio.new_event_loop()
        _THREAD = threading.Thread(target=_loop_thread, args=(_LOOP,), daemon=True, name="nalvis-live-loop")
        _THREAD.start()
        return _LOOP


async def _hold_workers(cluster: DistributedCluster) -> None:
    from contextlib import AsyncExitStack

    async with AsyncExitStack() as stack:
        for w in cluster.workers:
            await stack.enter_async_context(w)
        await asyncio.Event().wait()


async def _get_cluster_async() -> DistributedCluster:
    global _CLUSTER
    if _CLUSTER is not None:
        return _CLUSTER
    cluster = await start_cluster(
        tenant=nalvis_settings.nalvis_tenant,
        environment=nalvis_settings.nalvis_environment,
        job_types=sorted(configured_job_types()),
    )
    asyncio.create_task(_hold_workers(cluster))
    await asyncio.sleep(0.2)
    _CLUSTER = cluster
    return cluster


def get_live_cluster() -> DistributedCluster:
    loop = _ensure_loop()
    fut = asyncio.run_coroutine_threadsafe(_get_cluster_async(), loop)
    return fut.result(timeout=120)


def run_distributed_sync(
    job_type: str,
    action: dict[str, Any],
    *,
    job_id: str | None = None,
    timeout: float = 90,
) -> dict[str, Any]:
    loop = _ensure_loop()
    cluster = get_live_cluster()

    async def _run() -> dict[str, Any]:
        return await execute_distributed(
            job_type,
            action,
            cluster=cluster,
            job_id=job_id,
            timeout=timeout,
        )

    fut = asyncio.run_coroutine_threadsafe(_run(), loop)
    return fut.result(timeout=timeout + 30)


def shutdown_live_cluster() -> None:
    global _CLUSTER, _LOOP, _THREAD
    if _CLUSTER is not None:
        try:
            _CLUSTER.close()
        except Exception:  # noqa: BLE001
            pass
        _CLUSTER = None
    if _LOOP and _LOOP.is_running():
        _LOOP.call_soon_threadsafe(_LOOP.stop)
    _LOOP = None
    _THREAD = None