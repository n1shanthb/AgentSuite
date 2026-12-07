#!/usr/bin/env python3
"""Start Temporal worker with Phase-2 fault hooks applied."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from scripts.live_baseline.config import apply_sandbox_env
from scripts.live_baseline.fault_hooks import apply_hooks

apply_sandbox_env()
os.environ["LIVE_FAULT_ENABLED"] = "1"
info = apply_hooks()
print(f"fault_worker hooks={info}", flush=True)

from apps.worker.main import main  # noqa: E402

if __name__ == "__main__":
    main()
