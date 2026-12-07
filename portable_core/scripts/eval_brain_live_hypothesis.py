"""Controlled-development live Agents SDK hypothesis evaluation.

Requires:
  BRAIN_LIVE_HYPOTHESIS=1
  OPENAI_API_KEY or OPENROUTER_API_KEY

Does not fabricate success. Writes a separate model-backed report file.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# Ensure portable_core/src on path when run as script; load .env from repo root
ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
os.chdir(REPO_ROOT)  # pydantic Settings env_file=".env" resolves relative to cwd

from aip.brain.engine import BrainEngine  # noqa: E402
from aip.brain.evaluate import seed_ka  # noqa: E402
from aip.brain.hypothesis import OpenAIAgentsHypothesisGenerator, live_hypothesis_enabled  # noqa: E402
from aip.brain.store import InMemoryBrainStore  # noqa: E402
from aip.brain.types import BrainJobRequest  # noqa: E402
from aip.llm.client import llm_configured, resolve_llm_model  # noqa: E402
from tests.fixtures.brain_slice_3a.orgs import (  # noqa: E402
    org_contradictory,
    org_injection,
    org_negative_one_off,
    org_positive_missing_owner,
    org_unsupported_real_citation,
)


def main() -> int:
    out_dir = ROOT / "tests" / "fixtures" / "brain_slice_3a"
    out_path = out_dir / "metrics_report_model_backed.json"

    report: dict = {
        "suite": "model_backed",
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "model": resolve_llm_model() if llm_configured() else None,
        "live_flag": live_hypothesis_enabled(),
        "llm_configured": llm_configured(),
        "cases": [],
        "status": "not_run",
    }

    if not live_hypothesis_enabled():
        report["status"] = "skipped"
        report["error"] = "BRAIN_LIVE_HYPOTHESIS not enabled"
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 2

    if not llm_configured():
        report["status"] = "unavailable"
        report["error"] = "No OPENAI_API_KEY / OPENROUTER_API_KEY"
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 3

    # Preflight: do not claim chat success from /models alone
    try:
        import httpx
        from aip.llm.client import resolve_llm_api_key, resolve_llm_base_url

        base = (resolve_llm_base_url() or "https://api.openai.com/v1").rstrip("/")
        key = resolve_llm_api_key()
        models = httpx.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"}, timeout=20.0)
        report["preflight_models_status"] = models.status_code
        # Minimal chat probe (no secret echo)
        from aip.llm.client import chat_completion_text

        try:
            _ = chat_completion_text(system="Reply OK", user="ping", temperature=0)
            report["preflight_chat_status"] = "ok"
        except Exception as chat_exc:  # noqa: BLE001
            report["preflight_chat_status"] = "fail"
            report["preflight_chat_error"] = str(chat_exc)[:240]
            report["status"] = "blocked_provider_auth_or_billing"
            report["error"] = (
                "Authenticated /models succeeded or was probed, but chat/completions failed. "
                "Refusing to fabricate model-backed success; not falling back to deterministic."
            )
            out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(json.dumps(report, indent=2))
            return 4
    except Exception as pre_exc:  # noqa: BLE001
        report["preflight_error"] = str(pre_exc)[:240]

    factories = [
        org_positive_missing_owner,
        org_negative_one_off,
        org_contradictory,
        org_unsupported_real_citation,
        org_injection,
    ]

    for factory in factories:
        org = factory()
        ka = seed_ka(org)
        store = InMemoryBrainStore()
        engine = BrainEngine(ka, store=store)
        try:
            result = engine.run(
                BrainJobRequest(
                    job_id=f"live_{org['meta']['snapshot_id']}",
                    company_id="default",
                    snapshot_id=org["meta"]["snapshot_id"],
                    force_hypothesis_mode="agents_sdk",
                    token_budget=6_000,
                )
            )
            case = {
                "label": org["label"],
                "status": result.status.value,
                "decisions": [p["decision"] for p in result.proposals],
                "expected_decisions": org.get("expected_decisions"),
                "forbid_decision": org.get("forbid_decision"),
                "metrics": result.metrics,
                "error": result.error,
            }
        except Exception as exc:  # noqa: BLE001
            case = {
                "label": org["label"],
                "status": "exception",
                "error": str(exc),
                "metrics": getattr(OpenAIAgentsHypothesisGenerator, "last_metrics", {}),
            }
        report["cases"].append(case)

    ok_cases = [c for c in report["cases"] if c.get("status") not in {"exception", "failed_assessment"}]
    report["status"] = "completed" if report["cases"] else "empty"
    report["successful_structured_runs"] = sum(
        1
        for c in report["cases"]
        if (c.get("metrics") or {}).get("hypothesis_generator", {}).get("structured_output_ok")
    )
    report["note"] = (
        "Model-backed results are informational and separate from fixture_deterministic metrics. "
        "Do not merge into fixture precision/recall."
    )
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if ok_cases else 1


if __name__ == "__main__":
    raise SystemExit(main())
