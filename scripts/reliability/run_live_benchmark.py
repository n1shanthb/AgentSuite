#!/usr/bin/env python3
"""Execute provider-bound Nalvis live benchmark (isolated report dir)."""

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
from scripts.live_baseline.config import apply_sandbox_env
from scripts.nalvis_live.config import (
    EVIDENCE_DIR,
    RAW_DIR,
    REPORT_DIR,
    TITLE_PREFIX,
    apply_nalvis_env,
    ensure_report_dirs,
)

ensure_report_dirs()
apply_sandbox_env()
apply_nalvis_env()
lb_config.REPORT_DIR = REPORT_DIR
lb_config.RAW_DIR = RAW_DIR
lb_config.EVIDENCE_DIR = EVIDENCE_DIR
lb_config.TITLE_PREFIX = TITLE_PREFIX
budget_mod.BUDGET_PATH = REPORT_DIR / "raw" / "fault" / "budget.json"
os.environ["LIVE_FAULT_ENABLED"] = "1"

# Import after path redirection
from scripts.live_baseline import run_fault_eval as rfe  # noqa: E402

rfe.REPORT_DIR = REPORT_DIR
rfe.FAULT_RAW = REPORT_DIR / "raw" / "fault"
rfe.FAULT_EVIDENCE = REPORT_DIR / "evidence" / "fault"
rfe.TITLE_PREFIX = TITLE_PREFIX

if __name__ == "__main__":
    raise SystemExit(rfe.main())