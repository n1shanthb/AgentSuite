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
    fault = _load(REPORT_DIR / "METRICS_FAULT.json")
    if not fault:
        fault = _load(RAW_DIR / "fault" / "fault_metrics.json")
    if not fault:
        fault = _load(RAW_DIR / "fault_metrics.json")
    baseline = {
        "hardened": _load(Path(BASELINE_METRICS)),
        "fault": _load(Path(BASELINE_FAULT_METRICS)),
        "manifest_path": str(BASELINE_MANIFEST),
    }
    manifest = _load(Path(BASELINE_MANIFEST))
    a10_source = _load(ROOT / "vendor" / "nalvis" / "manifest-a10.json")
    valid_fault = [
        r for r in (fault.get("results_index") or [])
        if (r.get("evaluation_class") or "valid") == "valid"
    ]
    phase2 = (fault.get("groups") or {}).get("live_injected_fault_phase2") or {}
    by_class: dict[str, int] = {}
    by_sid_valid: dict[str, int] = {}
    for r in fault.get("results_index") or []:
        cls = r.get("evaluation_class") or "valid"
        by_class[cls] = by_class.get(cls, 0) + 1
        if cls == "valid":
            sid = str(r.get("id") or "")
            by_sid_valid[sid] = by_sid_valid.get(sid, 0) + 1
    manifest_rows = manifest.get("scenarios") or []
    expected_rows = sum(
        int((s.get("repetitions") or s.get("reps") or 3))
        for s in manifest_rows
        if isinstance(s, dict)
    ) or 45
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "nalvis_runtime": {
            "version": "0.1.0a10",
            "wheel_sha256": NALVIS_A10_SHA256,
            "distribution": "vendor/nalvis/nalvis_runtime-0.1.0a10-py3-none-any.whl",
            "kit_source_commit": a10_source.get("source_commit"),
            "a9_archive_sha256": a10_source.get("a9_archive_sha256"),
            "contract_versions": "agentsuite/*/v4",
            "worker_architecture": "external_nalvis_worker + fault_worker + postgres_temporal",
        },
        "sandbox": {
            "github": "n1shanthb/nalvis-landing",
            "gmail_to": "bnishanthtpm06@gmail.com",
            "calendar": "primary",
        },
        "baseline_reference_tag": "agentsuite-live-baseline-v1.2",
        "baseline_metrics": baseline,
        "historical_characterization": {
            "integrated_sqlite_and_prior_runs": integrated,
            "distributed_postgres_a9": distributed,
            "note": "Historical only; final a10 live comparison uses fault_experiment rows below.",
        },
        "fault_experiment": fault,
        "a10_live_comparative": {
            "manifest_id": manifest.get("id") or "agentsuite-live-baseline-v1.2",
            "valid_scenario_rows": len(valid_fault),
            "invalid_or_infra_rows": int(phase2.get("scenario_rows_invalid") or 0),
            "independently_confirmed_mutations_sum_valid": phase2.get("independently_confirmed_mutations_sum"),
            "unintended_duplicate_writes_sum_valid": phase2.get("unintended_duplicate_writes_sum"),
            "false_execution_success_claims_valid": phase2.get("false_execution_success_claims"),
            "partial": fault.get("partial", True),
            "budget_used": fault.get("budget") or {},
            "budget_reconciliation": fault.get("budget_reconciliation") or {},
            "evaluation_class_counts": by_class,
            "valid_rows_per_scenario_id": by_sid_valid,
            "manifest_expected_rows_approx": expected_rows,
        },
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