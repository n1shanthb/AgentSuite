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
API = os.environ.get("AGENTS_API", "http://127.0.0.1:8000")

NALVIS_A9_WHEEL = ROOT / "vendor" / "nalvis" / "nalvis_runtime-0.1.0a9-py3-none-any.whl"
NALVIS_A9_SHA256 = "3d6a69b36a0eee0706f4baa071f60789d8165a8b50eee13d22c0c7d925637a72"


def apply_nalvis_env() -> None:
    os.environ["NALVIS_ENABLED"] = "true"
    os.environ["NALVIS_MODE"] = "sandbox"
    os.environ["NALVIS_BACKEND"] = "postgres"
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