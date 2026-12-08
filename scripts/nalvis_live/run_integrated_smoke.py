#!/usr/bin/env python3
"""Credential-free + optional live smoke for Nalvis boundary before full benchmark."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

from scripts.nalvis_live.config import NALVIS_A10_WHEEL, RAW_DIR, apply_nalvis_env, ensure_report_dirs


def _run_pytest() -> dict:
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "portable_core/tests/test_nalvis_integrated.py",
        "-q",
        "--tb=no",
    ]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    return {"exit_code": proc.returncode, "stdout": proc.stdout[-2000:], "stderr": proc.stderr[-2000:]}


def _run_sqlite_characterization() -> dict:
    apply_nalvis_env()
    import os

    os.environ["NALVIS_BACKEND"] = "sqlite"
    from aip.nalvis import integrated_scenarios as sc

    return sc.run_integrated_scenarios(repetitions=1)


def main() -> None:
    ensure_report_dirs()
    wheel_ok = NALVIS_A10_WHEEL.is_file()
    record = {
        "at": datetime.now(timezone.utc).isoformat(),
        "wheel_present": wheel_ok,
        "pytest": _run_pytest(),
        "sqlite_characterization": _run_sqlite_characterization() if wheel_ok else {"skipped": True},
    }
    out = RAW_DIR / "integrated_metrics.json"
    out.write_text(json.dumps(record, indent=2), encoding="utf-8")
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()