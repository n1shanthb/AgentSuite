#!/usr/bin/env python3
"""Reliability worker.

Polls the installed engine's scoped queues on the existing Temporal server.
Company and Product workflows stay on ``agentsuite-main``.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "portable_core" / "src"))


async def _main() -> None:
    from aip.reliability.live_cluster import run_reliability_worker_process

    await run_reliability_worker_process()


if __name__ == "__main__":
    asyncio.run(_main())
