"""Sandbox constants for Nalvis live integration evaluation."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORT_DIR = ROOT / "reports" / "experiment" / "nalvis-live"
RAW_DIR = REPORT_DIR / "raw"
EVIDENCE_DIR = REPORT_DIR / "evidence"
BASELINE_MANIFEST = ROOT / "reports" / "live-baseline" / "benchmark" / "manifest-v1.2.json"
BASELINE_METRICS = ROOT / "reports" / "live-baseline" / "METRICS_HARDENED.json"
BASELINE_FAULT_METRICS = ROOT / "reports" / "live-baseline" / "METRICS_FAULT.json"

GH_OWNER = "n1shanthb"
GH_REPO = "nalvis-landing"
GH_FULL = f"{GH_OWNER}/{GH_REPO}"
GMAIL_TO = "bnishanthtpm06@gmail.com"
TITLE_PREFIX = "[nalvis-live]"
FAULT_PREFIX = "[nalvis-fault]"
# Same strings used inside live-fault scenario markers
LIVE_FAULT_TITLE_PREFIX = TITLE_PREFIX
API = os.environ.get("AGENTS_API", "http://127.0.0.1:8000")

NALVIS_A9_WHEEL = ROOT / "vendor" / "nalvis" / "nalvis_runtime-0.1.0a9-py3-none-any.whl"
NALVIS_A9_SHA256 = "3d6a69b36a0eee0706f4baa071f60789d8165a8b50eee13d22c0c7d925637a72"


def apply_nalvis_env() -> None:
    os.environ["NALVIS_ENABLED"] = "true"
    os.environ["NALVIS_MODE"] = "sandbox"
    # Postgres+Temporal a9 ActionLifecycle hits continue_as_new API mismatch on temporalio 1.36–1.37.
    # Live provider path uses durable SQLite ledger + real connectors until a9 Temporal fix is available.
    # Default sqlite for live provider path: a9 Postgres ActionLifecycle fails continue_as_new on temporalio 1.36+.
    # Postgres+Temporal (requires ``scripts/nalvis_live/nalvis_worker.py``). Override with sqlite for local-only runs.
    os.environ["NALVIS_BACKEND"] = os.environ.get("NALVIS_BACKEND", "postgres")
    os.environ.setdefault("NALVIS_SQLITE_PATH", "data/nalvis/live-ledger.sqlite")
    os.environ["NALVIS_ENVIRONMENT"] = "nalvis-live"
    os.environ["NALVIS_TENANT"] = "agentsuite-sandbox"
    os.environ.setdefault(
        "NALVIS_PG_DSN",
        "postgresql://agentsuite:agentsuite@localhost:5432/nalvis",
    )
    os.environ.setdefault("NALVIS_TEMPORAL_HOST", "localhost:7233")
    os.environ["SMOKE_GITHUB_OWNER"] = GH_OWNER
    os.environ["SMOKE_GITHUB_REPO"] = GH_REPO
    os.environ["SMOKE_GITHUB_APP_REPO"] = GH_FULL
    os.environ.setdefault("OFFLINE_DEMO_MODE", "false")


def ensure_report_dirs() -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)