#!/usr/bin/env python3
"""Run remaining a10 live scenarios (invalid/zero-job rows and W04–W08 / NL tail)."""

from __future__ import annotations

import json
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

FAULT_DIR = REPORT_DIR / "raw" / "fault"
SKIP_NAMES = {"budget.json", "state.json", "directive.json", "budget_reconciled.json"}


def latest_row(sid: str, rep: int, mode: str | None = None) -> tuple[str | None, dict]:
    best_name: str | None = None
    best: dict = {}
    for path in FAULT_DIR.glob(f"{sid}-r{rep}-*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if mode and row.get("mode") != mode:
            continue
        if best_name is None or path.name > best_name:
            best_name = path.name
            best = row
    return best_name, best


def is_valid_a10(row: dict, *, sid: str) -> bool:
    app = row.get("application") or {}
    if int(app.get("count") or 0) < 1:
        return False
    gh = row.get("github") or {}
    if gh.get("snapshot_error"):
        return False
    if sid == "L04":
        if (app.get("statuses") or {}).get("github.create_issue") == "succeeded":
            if int((row.get("independently_confirmed_mutations") or 0)) == 0:
                return True
            return False
        return True
    return True


def need_w(sid: str, rep: int) -> bool:
    name, row = latest_row(sid, rep)
    if not row:
        return True
    if not name or "20261208" not in name:
        return True
    return not is_valid_a10(row, sid=sid)


def main() -> int:
    from scripts.live_baseline.api_client import wait_api

    wait_api(timeout=120)
    ws_id = rfe.ingest()
    tasks: list[tuple[str, callable, tuple]] = []

    for rep in (1, 2, 3):
        if need_w("W01", rep):
            tasks.append((f"W01-r{rep}", rfe.W_seq, (ws_id, "W01", "L09", rep)))
    for rep in (1, 2, 3):
        if need_w("W02", rep):
            tasks.append((f"W02-r{rep}", rfe.W_seq, (ws_id, "W02", "L04", rep)))
    for rep in (1, 2, 3):
        if need_w("W03", rep):
            tasks.append((f"W03-r{rep}", rfe.W_seq, (ws_id, "W03", "W03", rep)))
    for rep in (1, 2, 3):
        if need_w("W04", rep):
            tasks.append((f"W04-r{rep}", rfe.W_seq, (ws_id, "W04", "L05", rep)))
    for rep in (1, 2, 3):
        if need_w("W05", rep):
            tasks.append((f"W05-r{rep}", rfe.W05, (ws_id, rep)))
    for rep in (1, 2, 3):
        if need_w("W06", rep):
            tasks.append((f"W06-r{rep}", rfe.W_seq, (ws_id, "W06", "L05", rep)))
    for rep in (1, 2):
        if need_w("W08", rep):
            tasks.append((f"W08-r{rep}", rfe.W_seq, (ws_id, "W08", "W08", rep)))
    _, w01nl = latest_row("W01NL", 1)
    if not w01nl or not is_valid_a10(w01nl, sid="W01NL"):
        tasks.append(("W01NL-r1", lambda: rfe.W_seq(ws_id, "W01NL", "L09", 1, nl=True), ()))
    _, w02nl = latest_row("W02NL", 1)
    if not w02nl or not is_valid_a10(w02nl, sid="W02NL"):
        tasks.append(("W02NL-r1", lambda: rfe.W_seq(ws_id, "W02NL", "L04", 1, nl=True), ()))

    _, l06r3 = latest_row("L06", 3)
    if not l06r3 or (l06r3.get("application") or {}).get("statuses", {}).get("github.create_issue") == "running":
        tasks.append(("L06-r3", rfe.L06, (ws_id, 3)))
    _, l10r2 = latest_row("L10", 2)
    if not l10r2:
        tasks.append(("L10-r2", rfe.L10, (ws_id, 2)))

    print({"scheduled": [t[0] for t in tasks], "count": len(tasks)}, flush=True)
    if not tasks:
        return 0

    errors: list[str] = []
    for label, fn, args in tasks:
        snap = budget_mod.snapshot()
        if int(snap.get("total_used") or 0) >= int((snap.get("limits") or {}).get("total", 100)) - 2:
            print({"budget_stop": True, "used": snap.get("used")}, flush=True)
            break
        try:
            out = None
            for attempt in range(1, 4):
                try:
                    out = fn(*args) if args else fn()
                    break
                except Exception as exc:  # noqa: BLE001
                    msg = str(exc)
                    if attempt < 3 and ("503" in msg or "502" in msg or "timed out" in msg.lower()):
                        import time

                        from scripts.live_baseline.api_client import wait_api

                        print({"retry": label, "attempt": attempt, "message": msg}, flush=True)
                        wait_api(timeout=90)
                        time.sleep(5 * attempt)
                        continue
                    raise
            if out is None:
                raise RuntimeError(f"{label}: no result after retries")
            valid = is_valid_a10(out, sid=str(out.get("scenario_id") or label.split("-")[0]))
            print(
                {
                    "done": label,
                    "valid": valid,
                    "jobs": (out.get("application") or {}).get("count"),
                    "summary": out.get("summary"),
                },
                flush=True,
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {exc}")
            print({"error": label, "message": str(exc)}, flush=True)
            traceback.print_exc()
    print({"errors": errors, "budget": budget_mod.snapshot()}, flush=True)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())