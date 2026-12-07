#!/usr/bin/env python3
"""AgentSuite worker with Nalvis postgres boundary + live-fault hooks."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from scripts.live_baseline.config import GMAIL_TO, GH_FULL, apply_sandbox_env
from scripts.live_baseline.fault_hooks import apply_hooks
from scripts.nalvis_live.config import apply_nalvis_env

apply_sandbox_env()
apply_nalvis_env()
os.environ["LIVE_FAULT_ENABLED"] = "1"
info = apply_hooks()
print(f"nalvis_live fault_worker hooks={info} github={GH_FULL} gmail_to={GMAIL_TO}", flush=True)

from apps.worker.main import main  # noqa: E402

if __name__ == "__main__":
    main()