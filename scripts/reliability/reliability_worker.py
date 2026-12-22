#!/usr/bin/env python3
"""Dedicated Nalvis Temporal worker (nalvis-actions queues only)."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from scripts.live_baseline.config import apply_sandbox_env
from scripts.nalvis_live.config import RAW_DIR, REPORT_DIR, apply_nalvis_env

apply_sandbox_env()
apply_nalvis_env()

if (os.environ.get("NALVIS_ENVIRONMENT") or "").strip() == "nalvis-live":
    os.environ.setdefault("LIVE_FAULT_ENABLED", "1")

# Provider faults are injected on execute_raw_job_type; Nalvis activities run in this process.
if (os.environ.get("LIVE_FAULT_ENABLED") or "").strip().lower() in {"1", "true", "yes"}:
    from scripts.live_baseline import budget as budget_mod
    from scripts.live_baseline import config as lb_config
    from scripts.live_baseline.fault_hooks import apply_hooks

    lb_config.REPORT_DIR = REPORT_DIR
    lb_config.RAW_DIR = RAW_DIR / "fault"
    budget_mod.BUDGET_PATH = RAW_DIR / "fault" / "budget.json"
    hooks = apply_hooks()
    print(f"nalvis_worker fault_hooks={hooks}", flush=True)


async def _main() -> None:
    from aip.nalvis.live_cluster import run_nalvis_worker_process

    await run_nalvis_worker_process()


if __name__ == "__main__":
    asyncio.run(_main())