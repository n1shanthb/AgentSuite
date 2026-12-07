"""Approved live-baseline sandbox constants (no secrets)."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORT_DIR = ROOT / "reports" / "live-baseline"
RAW_DIR = REPORT_DIR / "raw"
EVIDENCE_DIR = REPORT_DIR / "evidence"

# Binding sandbox (approved)
GH_OWNER = "n1shanthb"
GH_REPO = "nalvis-landing"
GH_FULL = f"{GH_OWNER}/{GH_REPO}"
GMAIL_TO = "bnishanthtpm06@gmail.com"
JIRA_PROJECT = os.environ.get("SMOKE_JIRA_PROJECT_KEY") or "SCRUM"
PR_NUMBER = int(os.environ.get("LIVE_BASELINE_PR_NUMBER") or os.environ.get("SMOKE_GITHUB_PR_NUMBER") or "15")
TITLE_PREFIX = "[live-baseline]"
API = os.environ.get("AGENTS_API", "http://127.0.0.1:8000")


def apply_sandbox_env() -> None:
    """Force GitHub writes onto nalvis-landing only for this process tree."""
    os.environ["SMOKE_GITHUB_OWNER"] = GH_OWNER
    os.environ["SMOKE_GITHUB_REPO"] = GH_REPO
    os.environ["SMOKE_GITHUB_APP_REPO"] = GH_FULL
    os.environ.setdefault("OFFLINE_DEMO_MODE", "false")
