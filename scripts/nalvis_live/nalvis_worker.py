#!/usr/bin/env python3
"""Dedicated Nalvis Temporal worker (nalvis-actions queues only)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from scripts.nalvis_live.config import apply_nalvis_env

apply_nalvis_env()

from aip.nalvis.temporal_compat import apply_nalvis_temporal_continue_as_new_compat

apply_nalvis_temporal_continue_as_new_compat()


async def _main() -> None:
    from aip.nalvis.live_cluster import run_nalvis_worker_process

    await run_nalvis_worker_process()


if __name__ == "__main__":
    asyncio.run(_main())