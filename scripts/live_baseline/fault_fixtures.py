"""Non-invasive fault-injection fixtures for live-baseline (harness-only path).

These wrap the existing characterization FaultInjectingProvider. They do not
patch production connectors. Live boundary faults after real mutations are
documented separately when exercised.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def run_and_write(out: Path, repetitions: int = 5) -> dict:
    import sys

    sys.path.insert(0, str(ROOT / "portable_core" / "src"))
    from aip.reliability.scenarios import run_all_scenarios

    summary = run_all_scenarios(repetitions=repetitions)
    summary["class"] = "harness-only"
    summary["generated_at"] = datetime.now(timezone.utc).isoformat()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return summary


if __name__ == "__main__":
    target = ROOT / "reports" / "live-baseline" / "raw" / "harness-characterization-fixture.json"
    print(json.dumps({"out": str(target), **{k: run_and_write(target).get(k) for k in (
        "total_confirmed_duplicate_writes",
        "total_confirmed_false_success",
    )}}, indent=2))
