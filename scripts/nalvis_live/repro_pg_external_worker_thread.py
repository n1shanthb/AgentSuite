#!/usr/bin/env python3
"""Credential-free repro: AgentSuite-shaped Postgres handoff from a worker thread.

Mirrors ``execute_job_activity`` → ``asyncio.to_thread`` → ``run_distributed_sync``
without GitHub/network: ``PersistentHarnessStore`` backs adapter.execute/observe.

Requires: docker Postgres + Temporal, ``nalvis_worker`` in another terminal:
  NALVIS_BACKEND=postgres python -u scripts/nalvis_live/nalvis_worker.py

Usage:
  NALVIS_BACKEND=postgres python -u scripts/nalvis_live/repro_pg_external_worker_thread.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

os.environ.setdefault("NALVIS_ENABLED", "true")
os.environ.setdefault("NALVIS_MODE", "sandbox")
os.environ.setdefault("NALVIS_BACKEND", "postgres")
os.environ.setdefault("NALVIS_TENANT", "agentsuite-sandbox")
os.environ.setdefault("NALVIS_ENVIRONMENT", f"nalvis-repro-{uuid.uuid4().hex[:8]}")

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from scripts.nalvis_live.config import apply_nalvis_env

apply_nalvis_env()

from aip.nalvis.adapters import set_sandbox_store
from aip.nalvis.controlled import execute_via_nalvis, reset_runtime
from aip.nalvis.live_cluster import shutdown_live_cluster
from aip.nalvis.persistent_harness import PersistentHarnessStore
def _run_in_thread(job_id: str, op: str) -> dict:
    """Same call stack shape as agents activity (sync path inside thread)."""
    store = PersistentHarnessStore(path=Path(f"data/nalvis/oracle/repro-{op[:8]}.sqlite"))
    set_sandbox_store(store)
    reset_runtime()
    shutdown_live_cluster()
    action = {
        "title": f"repro {op}",
        "body": "credential-free",
        "owner": "n1shanthb",
        "repo": "nalvis-landing",
        "business_operation_id": op,
    }
    t0 = time.monotonic()
    out = execute_via_nalvis("github.create_issue", action, job_id=job_id)
    out["_elapsed_s"] = round(time.monotonic() - t0, 3)
    set_sandbox_store(None)
    return out


async def _activity_like() -> dict:
    job_id = str(uuid.uuid4())
    op = f"repro-op-{uuid.uuid4().hex}"
    return await asyncio.to_thread(_run_in_thread, job_id, op)


def main() -> int:
    print("env", os.environ.get("NALVIS_ENVIRONMENT"), "external_workers", os.environ.get("NALVIS_EXTERNAL_WORKERS", "true"))
    print("NOTE: start nalvis_worker before running (scoped queues per contract version).", flush=True)
    t0 = time.monotonic()
    result = asyncio.run(_activity_like())
    print("result", {k: result.get(k) for k in ("ok", "status", "error", "_elapsed_s")})
    print("nalvis", (result.get("nalvis") or {}).get("verdicts"))
    print("total_s", round(time.monotonic() - t0, 3))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())