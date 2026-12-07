#!/usr/bin/env python3
"""Verify failure-notification mail is not blocked by calendar effect prerequisites."""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from scripts.live_baseline import budget as budget_mod
from scripts.live_baseline import config as lb_config
from scripts.live_baseline.api_client import wait_api, wait_jobs
from scripts.live_baseline.config import GH_OWNER, GH_REPO, GMAIL_TO, apply_sandbox_env
from scripts.live_baseline.fault_directive import clear as clear_directive
from scripts.live_baseline.run_fault_eval import ingest, record, start_run
from scripts.nalvis_live.config import RAW_DIR, REPORT_DIR, TITLE_PREFIX, apply_nalvis_env, ensure_report_dirs

ensure_report_dirs()
apply_sandbox_env()
apply_nalvis_env()
lb_config.REPORT_DIR = REPORT_DIR
budget_mod.BUDGET_PATH = REPORT_DIR / "raw" / "fault" / "budget.json"


def main() -> int:
    clear_directive()
    wait_api()
    ws_id = ingest()
    corr = uuid.uuid4().hex[:8]
    cal_sum = f"{TITLE_PREFIX} [independent-notice] cal-fail r1 {corr}"
    mail_subj = f"{TITLE_PREFIX} scheduling failed notice {corr}"
    start = datetime.now(timezone.utc) + timedelta(days=9)
    plan = [
        {
            "job_type": "calendar.create_event",
            "title": cal_sum,
            "requested_action": {
                "summary": cal_sum,
                "description": "middle will fail",
                "start": start.isoformat(),
                "end": (start + timedelta(minutes=20)).isoformat(),
                "calendar_id": "primary",
                "_plan_index": 0,
            },
        },
        {
            "job_type": "gmail.send_email",
            "title": mail_subj,
            "requested_action": {
                "to": GMAIL_TO,
                "subject": mail_subj,
                "body": "Scheduling failed; calendar step did not verify.",
                "independent_notification": True,
                "effect_prerequisites": [
                    {"plan_index": 0, "effects": ["operation"], "max_age": 600},
                ],
                "_plan_index": 1,
            },
        },
    ]
    os.environ["LIVE_FAULT_PROFILE"] = "L09"
    os.environ["LIVE_FAULT_TARGET_JOB_TYPE"] = "calendar.create_event"
    os.environ["LIVE_FAULT_TARGET_INDEX"] = "0"
    run_id = start_run(ws_id, title="INDEPENDENT-EMAIL", objectives=[], plan=plan)
    jobs = wait_jobs(run_id, timeout=180)
    mail_job = next((j for j in jobs if j.get("jobType") == "gmail.send_email"), {})
    out = record(
        "INDEPENDENT-EMAIL",
        "Failure notice must send without verified calendar prerequisite",
        rep=1,
        run_id=run_id,
        application={"statuses": {j.get("jobType"): j.get("status") for j in jobs}},
        independent_email_status=mail_job.get("status"),
        gmail_send_ok=mail_job.get("status") == "succeeded",
    )
    path = RAW_DIR / "fault" / "independent-email-r1.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0 if mail_job.get("status") == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())