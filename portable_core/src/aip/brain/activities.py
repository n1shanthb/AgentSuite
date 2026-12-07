"""Temporal activities for BrainJob — LLM/IO only here; workflow stays deterministic."""

from __future__ import annotations

import asyncio
from typing import Any

from temporalio import activity

from aip.brain.engine import BrainEngine
from aip.brain.factory import create_brain_store
from aip.brain.store import BrainStore
from aip.brain.types import BrainJobRequest


# Process-local wiring for worker registration / tests. Production would inject factories.
_ENGINE_HOLDER: dict[str, Any] = {}


def configure_brain_activities(*, knowledge: Any, store: BrainStore | None = None) -> None:
    _ENGINE_HOLDER["knowledge"] = knowledge
    _ENGINE_HOLDER["store"] = store if store is not None else create_brain_store()


@activity.defn(name="run_brain_job_activity")
async def run_brain_job_activity(payload: dict[str, Any]) -> dict[str, Any]:
    knowledge = _ENGINE_HOLDER.get("knowledge")
    store = _ENGINE_HOLDER.get("store")
    if knowledge is None:
        raise RuntimeError("brain activities not configured")

    hang = float(payload.get("force_activity_hang_seconds") or 0)
    if hang > 0:
        activity.heartbeat("hanging_for_timeout_test")
        await asyncio.sleep(hang)

    req = BrainJobRequest(
        job_id=str(payload["job_id"]),
        company_id=str(payload["company_id"]),
        trigger=str(payload.get("trigger") or "manual_request"),
        pin_policy=str(payload.get("pin_policy") or "latest_authorized"),
        subject_focus=payload.get("subject_focus"),
        token_budget=int(payload.get("token_budget", 8_000)),
        snapshot_id=payload.get("snapshot_id"),
        knowledge_view_id=payload.get("knowledge_view_id"),
        force_timeout=bool(payload.get("force_timeout") or False),
        force_hypothesis_mode=payload.get("force_hypothesis_mode"),
        mode=str(payload.get("mode") or "discovery_only"),
    )
    engine = BrainEngine(knowledge, store=store)
    # Database/model calls are synchronous. Keep Temporal's event loop available
    # for cancellation, task polling and worker shutdown.
    result = await asyncio.to_thread(engine.run, req)
    return result.to_dict()
