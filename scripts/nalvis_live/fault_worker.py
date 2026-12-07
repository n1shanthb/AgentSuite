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

from scripts.live_baseline import budget as budget_mod
from scripts.live_baseline import config as lb_config
from scripts.live_baseline.config import GMAIL_TO, GH_FULL, apply_sandbox_env
from scripts.live_baseline.fault_hooks import apply_hooks
from scripts.nalvis_live.config import (
    EVIDENCE_DIR,
    FAULT_PREFIX,
    RAW_DIR,
    REPORT_DIR,
    TITLE_PREFIX,
    apply_nalvis_env,
)

apply_sandbox_env()
apply_nalvis_env()

from aip.nalvis.temporal_compat import apply_nalvis_temporal_continue_as_new_compat

apply_nalvis_temporal_continue_as_new_compat()
# Isolate benchmark artifacts from frozen live-baseline reports.
lb_config.REPORT_DIR = REPORT_DIR
lb_config.RAW_DIR = RAW_DIR
lb_config.EVIDENCE_DIR = EVIDENCE_DIR
lb_config.TITLE_PREFIX = TITLE_PREFIX
budget_mod.BUDGET_PATH = REPORT_DIR / "raw" / "fault" / "budget.json"
os.environ["LIVE_FAULT_ENABLED"] = "1"
info = apply_hooks()
print(f"nalvis_live fault_worker hooks={info} github={GH_FULL} gmail_to={GMAIL_TO}", flush=True)

os.environ.setdefault("NALVIS_EXTERNAL_WORKERS", "true")

from apps.worker.main import main  # noqa: E402

if __name__ == "__main__":
    main()