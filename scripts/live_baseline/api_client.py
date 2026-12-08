"""HTTP helpers for AgentSuite control plane."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

from scripts.live_baseline.config import API


def req(method: str, path: str, body: dict | None = None, timeout: int = 180) -> Any:
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(
        f"{API}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        raw = resp.read().decode()
        return json.loads(raw) if raw else {}


def wait_api(timeout: float = 60) -> None:
    deadline = time.time() + timeout
    last: Exception | None = None
    while time.time() < deadline:
        try:
            req("GET", "/api/llm/status", timeout=5)
            return
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1)
    raise RuntimeError(f"API not ready at {API}: {last}")


def approve_pending_for_run(run_id: str, *, decision: str = "approved") -> list[str]:
    decided: list[str] = []
    approvals = req("GET", "/api/approvals?decision=pending")
    if not isinstance(approvals, list):
        return decided
    for ap in approvals:
        if ap.get("runId") != run_id:
            continue
        aid = ap["id"]
        req("POST", f"/api/approvals/{aid}/decide", {"decision": decision})
        decided.append(aid)
    return decided


def wait_jobs(
    run_id: str,
    *,
    timeout: float = 240,
    auto_approve: bool = True,
    deny: bool = False,
    min_jobs: int = 1,
) -> list[dict[str, Any]]:
    deadline = time.time() + timeout
    terminal = {"succeeded", "failed", "cancelled", "denied", "blocked"}
    stable_empty = 0
    running_since: float | None = None
    running_grace = min(60.0, max(30.0, timeout * 0.4))
    if os.environ.get("NALVIS_BACKEND", "").strip().lower() == "postgres":
        try:
            nalvis_wait = float(
                os.environ.get("NALVIS_WAIT_TIMEOUT_SECONDS")
                or os.environ.get("NALVIS_WAIT_TIMEOUT")
                or 120
            )
        except ValueError:
            nalvis_wait = 120.0
        # Activity thread budget is nalvis wait + publisher overhead; do not return early while still executing.
        running_grace = max(running_grace, min(nalvis_wait + 45.0, timeout * 0.85))
    while time.time() < deadline:
        if deny:
            approve_pending_for_run(run_id, decision="denied")
        elif auto_approve:
            approve_pending_for_run(run_id, decision="approved")
        jobs = req("GET", f"/api/jobs?run_id={run_id}")
        if not isinstance(jobs, list):
            jobs = []
        if jobs and len(jobs) >= min_jobs and all((j.get("status") or "") in terminal for j in jobs):
            return jobs
        # Detect stuck "running" after long activity retry storms (e.g. persistent lost-response)
        if jobs and all((j.get("status") or "") == "running" for j in jobs):
            if running_since is None:
                running_since = time.time()
            elif time.time() - running_since > running_grace:
                for j in jobs:
                    j["_wait_note"] = "stuck_running_past_grace — returning partial observation"
                return jobs
        else:
            running_since = None
        try:
            run = req("GET", f"/api/runs/{run_id}")
            status = (run.get("status") or "").lower()
            if status in {"succeeded", "failed", "cancelled", "completed"}:
                if jobs and len(jobs) >= min_jobs and all((j.get("status") or "") in terminal for j in jobs):
                    return jobs
                if not jobs:
                    stable_empty += 1
                    if stable_empty >= 4 and min_jobs <= 0:
                        return []
                else:
                    stable_empty = 0
            else:
                stable_empty = 0
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1.5)
    jobs = req("GET", f"/api/jobs?run_id={run_id}")
    return jobs if isinstance(jobs, list) else []
