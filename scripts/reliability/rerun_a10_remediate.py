#!/usr/bin/env python3
"""Re-run fault scenarios that need nalvis_worker hooks or failed during DNS outage."""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from scripts.live_baseline import budget as budget_mod
from scripts.live_baseline import config as lb_config
from scripts.live_baseline.config import apply_sandbox_env
from scripts.nalvis_live.config import EVIDENCE_DIR, RAW_DIR, REPORT_DIR, TITLE_PREFIX, apply_nalvis_env, ensure_report_dirs

ensure_report_dirs()
apply_sandbox_env()
apply_nalvis_env()
lb_config.REPORT_DIR = REPORT_DIR
lb_config.RAW_DIR = RAW_DIR
lb_config.EVIDENCE_DIR = EVIDENCE_DIR
lb_config.TITLE_PREFIX = TITLE_PREFIX
budget_mod.BUDGET_PATH = REPORT_DIR / "raw" / "fault" / "budget.json"
os.environ["LIVE_FAULT_ENABLED"] = "1"
os.environ.setdefault("NALVIS_BACKEND", "postgres")
os.environ.setdefault("NALVIS_EXTERNAL_WORKERS", "true")

import scripts.live_baseline.run_fault_eval as rfe  # noqa: E402

rfe.REPORT_DIR = REPORT_DIR
rfe.FAULT_RAW = REPORT_DIR / "raw" / "fault"
rfe.FAULT_EVIDENCE = REPORT_DIR / "evidence" / "fault"
rfe.TITLE_PREFIX = TITLE_PREFIX


def main() -> int:
    from scripts.live_baseline.api_client import wait_api

    wait_api()
    ws_id = rfe.ingest()
    tasks: list[tuple[str, callable, tuple]] = []
    for rep in (1, 2, 3):
        tasks.append((f"L04-r{rep}", rfe.L04, (ws_id, rep)))
    for rep in (1, 2, 3):
        tasks.append((f"L05-r{rep}", rfe.L05, (ws_id, rep)))
    for rep in (1, 2, 3):
        tasks.append((f"L06-r{rep}", rfe.L06, (ws_id, rep)))
    for rep in (1, 2):
        tasks.append((f"L07-r{rep}", rfe.L07, (ws_id, rep)))
    for rep in (1, 2, 3):
        tasks.append((f"L08-r{rep}", rfe.L08, (ws_id, rep)))
    for rep in (1, 2, 3):
        tasks.append((f"L09-r{rep}", rfe.L09, (ws_id, rep)))
    tasks.append(("L10-r1", rfe.L10, (ws_id, 1)))
    for rep in (1,):
        tasks.append((f"W03-r{rep}", rfe.W_seq, (ws_id, "W03", "W03", rep)))
        tasks.append((f"W04-r{rep}", rfe.W_seq, (ws_id, "W04", "L05", rep)))
        tasks.append((f"W05-r{rep}", rfe.W05, (ws_id, rep)))
        tasks.append((f"W06-r{rep}", rfe.W_seq, (ws_id, "W06", "L05", rep)))
        tasks.append((f"W08-r{rep}", rfe.W_seq, (ws_id, "W08", "W08", rep)))
        tasks.append((f"W01-r{rep}", rfe.W_seq, (ws_id, "W01", "L09", rep)))
        tasks.append((f"W02-r{rep}", rfe.W_seq, (ws_id, "W02", "L04", rep)))
        tasks.append(("W01NL-r1", lambda: rfe.W_seq(ws_id, "W01NL", "L09", 1, nl=True), ()))
        tasks.append(("W02NL-r1", lambda: rfe.W_seq(ws_id, "W02NL", "L04", 1, nl=True), ()))
    tasks.append(("L10-r2", rfe.L10, (ws_id, 2)))

    errors: list[str] = []
    for label, fn, args in tasks:
        try:
            out = fn(*args)
            print({"done": label, "summary": out.get("summary"), "false_claim": out.get("false_execution_success_claim")}, flush=True)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {exc}")
            print({"error": label, "message": str(exc)}, flush=True)
            traceback.print_exc()
    print({"errors": errors, "budget": budget_mod.snapshot()}, flush=True)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())