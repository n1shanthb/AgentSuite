#!/usr/bin/env python3
"""Build METRICS_COMPARISON.json from Nalvis live raw artifacts + frozen baseline."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.nalvis_live.config import (
    BASELINE_FAULT_METRICS,
    BASELINE_MANIFEST,
    BASELINE_METRICS,
    NALVIS_A10_SHA256,
    RAW_DIR,
    REPORT_DIR,
)


def _load(path: Path) -> dict:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    integrated = _load(RAW_DIR / "integrated_metrics.json")
    distributed = _load(RAW_DIR / "distributed_postgres_a9.json")
    fault = _load(RAW_DIR / "fault_metrics.json")
    if not fault:
        fault = _load(REPORT_DIR / "METRICS_FAULT.json")
    baseline = {
        "hardened": _load(Path(BASELINE_METRICS)),
        "fault": _load(Path(BASELINE_FAULT_METRICS)),
        "manifest_path": str(BASELINE_MANIFEST),
    }
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "nalvis_runtime": {
            "version": "0.1.0a10",
            "wheel_sha256": NALVIS_A10_SHA256,
            "distribution": "vendor/nalvis/nalvis_runtime-0.1.0a10-py3-none-any.whl",
        },
        "sandbox": {
            "github": "n1shanthb/nalvis-landing",
            "gmail_to": "bnishanthtpm06@gmail.com",
            "calendar": "primary",
        },
        "baseline_reference_tag": "agentsuite-live-baseline-v1.2",
        "baseline_metrics": baseline,
        "integrated_experiment": integrated,
        "distributed_postgres_a9": distributed,
        "fault_experiment": fault,
        "coverage_limitations": [
            "jira_independent_oracle_unavailable",
            "gmail_recipient_delivery_unobservable",
            "workflow_file_writes_not_executed",
            "w05_concurrent_401_not_reproven",
        ],
    }
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    dest = REPORT_DIR / "METRICS_COMPARISON.json"
    dest.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"wrote {dest}")


if __name__ == "__main__":
    main()