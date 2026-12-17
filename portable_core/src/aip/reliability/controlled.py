"""Claim-gated controlled execution for integrated AgentSuite job types.

All mutation paths for integrated types enter here — including Agents SDK tool
invocation and deterministic fallback. Raw connectors run only as Reliability execute
callables after a current reservation/claim.
"""

from __future__ import annotations

import time
from typing import Any

from nalvis.core import Requires

from aip.reliability.adapters import collect_observed_facts, expected_for, params_for
from aip.reliability.authority_local import grant_ttl, issue_grant
from aip.reliability.operation_id import ensure_business_operation_id
from aip.reliability.registry import CONTRACT_VERSIONS, is_integrated
from aip.reliability.runtime_factory import open_sqlite_runtime
from aip.reliability.settings import reliability_settings, sandbox_only

# Optional process-wide runtime for tests (ephemeral ledgers).
_RUNTIME = None


def is_reliability_job_type(job_type: str) -> bool:
    return bool(reliability_settings.reliability_enabled) and is_integrated(job_type)


def set_runtime(runtime) -> None:
    global _RUNTIME
    _RUNTIME = runtime


def get_runtime():
    global _RUNTIME
    if _RUNTIME is not None:
        return _RUNTIME
    if reliability_settings.reliability_backend == "postgres":
        from aip.reliability.runtime_factory import open_postgres_runtime

        _RUNTIME = open_postgres_runtime()
    else:
        try:
            _RUNTIME = open_sqlite_runtime()
        except ValueError as exc:
            if "Binding manifest changed" not in str(exc):
                raise
            _RUNTIME = open_sqlite_runtime(reattach=True)
    return _RUNTIME


def reset_runtime() -> None:
    global _RUNTIME
    _RUNTIME = None


def _requires_from_action(action: dict[str, Any]) -> tuple[Requires, ...]:
    raw = action.get("requires") or ()
    out: list[Requires] = []
    for item in raw:
        if isinstance(item, Requires):
            out.append(item)
            continue
        if not isinstance(item, dict):
            continue
        out.append(
            Requires(
                str(item["operation"]),
                str(item["effect"]),
                float(item.get("max_age") or 300),
            )
        )
    return tuple(out)


def execute_via_reliability(
    job_type: str,
    requested_action: dict[str, Any],
    *,
    job_id: str | None = None,
    hil_decision: str | None = None,
    subject: str | None = None,
) -> dict[str, Any]:
    """Submit and drive one controlled mutation through Reliability.

    Semantics:
    - Missing/invalid grant → pending/failure without mutation
    - Uncertain dispatch → reconcile/observe; do not blind-redispatch
    - PASS only when independent observation matches expected properties
    """
    if not sandbox_only():
        return {"ok": False, "error": "reliability experiment is sandbox-only", "status": "failed"}
    if not is_reliability_job_type(job_type):
        return {"ok": False, "error": f"job_type not under Reliability boundary: {job_type}", "status": "failed"}

    # Preserve AgentSuite HIL: when caller signals denial, do not request a grant.
    if hil_decision in {"denied", "deny"}:
        return {
            "ok": False,
            "error": "HIL denied — Reliability grant not issued",
            "status": "failed",
            "reliability": {"skipped": True, "reason": "hil_denied"},
        }

    action, operation = ensure_business_operation_id(
        requested_action or {},
        tenant=reliability_settings.reliability_tenant,
        environment=reliability_settings.reliability_environment,
        job_type=job_type,
        job_id=job_id,
    )
    version = CONTRACT_VERSIONS[job_type]
    params = params_for(job_type, action)
    # Include operation in params for harness correlation at execute time.
    params["operation"] = operation
    expected = expected_for(job_type, {**params, "operation": operation}, operation)
    subj = subject or str(action.get("subject") or action.get("repo") or params.get("repo") or "sandbox")
    requires = _requires_from_action(action)

    if reliability_settings.reliability_backend == "postgres":
        from aip.reliability.live_cluster import run_distributed_sync

        dist = run_distributed_sync(
            job_type,
            action,
            job_id=job_id,
            timeout=float(reliability_settings.reliability_wait_timeout_seconds),
        )
        return _map_distributed_result(job_type, action, operation, params, expected, dist)

    runtime = get_runtime()
    args = (operation, version, subj, params, expected)
    # Authorization bound to approved intent + scope (request_for digest).
    request = runtime.request_for(*args, requires=requires)
    grant = issue_grant(request, principal="operator", expires_at=time.time() + grant_ttl())

    try:
        # Reject path coverage for tests may pass authorized=False via action flag.
        authorized: Any = grant
        if action.get("reliability_force_unauthorized"):
            authorized = False
        result = runtime.submit(
            *args,
            entry="controlled",
            authorized=authorized,
            requires=requires,
            temporal_handoff=False,
        )
    except PermissionError as exc:
        return {
            "ok": False,
            "error": f"reliability authorization rejected: {exc}",
            "status": "failed",
            "business_operation_id": operation,
            "reliability": {"decision": "rejected"},
        }
    except ValueError as exc:
        return {
            "ok": False,
            "error": f"reliability contract/intent error: {exc}",
            "status": "failed",
            "business_operation_id": operation,
            "reliability": {"decision": "invalid"},
        }

    decision = str(result.get("decision") or "")
    verdicts = dict(result.get("verdicts") or {})
    lifecycle = str(result.get("lifecycle") or decision or "")

    # Held dependency — accurate pending semantics (no mutation attempted).
    if decision == "held" or lifecycle == "held":
        return {
            "ok": False,
            "error": "reliability dependency held — upstream evidence not satisfied",
            "status": "pending",
            "business_operation_id": operation,
            "reliability": {
                "decision": "held",
                "verdicts": verdicts,
                "result": _public_result(result),
            },
        }

    history = []
    try:
        history = [kind for kind, _, _ in runtime.history(operation)]
    except Exception:  # noqa: BLE001
        history = []

    uncertain = "dispatch_uncertain" in history or decision in {"uncertain", "unresolved"}
    all_pass = bool(verdicts) and all(v == "PASS" for v in verdicts.values())
    any_fail = any(v == "FAIL" for v in verdicts.values())
    any_noev = any(v == "NO_EVIDENCE" for v in verdicts.values())

    if uncertain and not all_pass:
        # Do not blind-redispatch. Reconcile once for observation.
        try:
            reconciled = runtime.reconcile(operation)
            verdicts = dict(reconciled.get("verdicts") or verdicts)
            result = reconciled
            all_pass = bool(verdicts) and all(v == "PASS" for v in verdicts.values())
            any_fail = any(v == "FAIL" for v in verdicts.values())
            any_noev = any(v == "NO_EVIDENCE" for v in verdicts.values())
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error": f"reliability uncertain; reconcile failed: {exc}",
                "status": "uncertain",
                "business_operation_id": operation,
                "reliability": {"decision": "uncertain", "history": history},
            }

    if all_pass:
        facts = _facts_for_evidence(job_type, operation, params, result.get("facts") or {})
        evidence_refs = _evidence_refs_from_facts(job_type, facts, params, operation)
        return _result_from_evidence(
            job_type,
            operation,
            evidence_refs,
            verdicts=verdicts,
            history=history,
            decision=decision or "completed",
            via="reliability_controlled",
        )

    if any_fail:
        return {
            "ok": False,
            "error": "reliability independent observation FAIL",
            "status": "failed",
            "business_operation_id": operation,
            "reliability": {"decision": "fail", "verdicts": verdicts, "history": history},
        }

    if any_noev or uncertain:
        return {
            "ok": False,
            "error": "reliability NO_EVIDENCE or unresolved uncertainty — no blind redispatch",
            "status": "uncertain",
            "business_operation_id": operation,
            "reliability": {
                "decision": "uncertain",
                "verdicts": verdicts,
                "history": history,
                "result": _public_result(result),
            },
        }

    # Soft provider failure without claim side effects.
    return {
        "ok": False,
        "error": f"reliability incomplete decision={decision!r}",
        "status": "failed",
        "business_operation_id": operation,
        "reliability": {"decision": decision, "verdicts": verdicts, "history": history, "result": _public_result(result)},
    }


def _facts_for_evidence(
    job_type: str,
    operation: str,
    params: dict[str, Any],
    ledger_facts: dict[str, Any],
) -> dict[str, Any]:
    """Merge the ledger view with a fresh read that still has identity fields."""
    observed = collect_observed_facts(job_type, operation, params)
    return {**dict(ledger_facts or {}), **observed}


def _result_from_evidence(
    job_type: str,
    operation: str,
    refs: dict[str, Any],
    *,
    verdicts: dict[str, Any],
    history: list[Any],
    decision: str,
    via: str,
    reliability_extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Succeeded only when the application evidence contract is complete."""
    from aip.evidence.contracts import missing_evidence_fields

    missing = missing_evidence_fields(job_type, refs)
    reliability = {"decision": decision, "verdicts": verdicts, "history": history}
    if reliability_extra:
        reliability.update(reliability_extra)
    if missing:
        reliability["decision"] = "uncertain"
        return {
            "ok": False,
            "error": f"reliability evidence incomplete: missing {missing}",
            "status": "uncertain",
            "business_operation_id": operation,
            "evidence": {
                "jobType": job_type,
                "job_type": job_type,
                "refs": {str(k): v for k, v in refs.items()},
                "collectedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            },
            "reliability": reliability,
            "_via": via,
        }
    return {
        "ok": True,
        "status": "succeeded",
        "business_operation_id": operation,
        "evidence": {
            "jobType": job_type,
            "job_type": job_type,
            "refs": {str(k): v for k, v in refs.items()},
            "collectedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
        "reliability": reliability,
        "_via": via,
    }


def _public_result(result: dict[str, Any]) -> dict[str, Any]:
    keep = ("decision", "lifecycle", "verdicts", "facts", "entry_classification")
    return {k: result.get(k) for k in keep if k in result}


def _evidence_refs_from_facts(
    job_type: str,
    facts: dict[str, Any],
    params: dict[str, Any],
    operation: str,
) -> dict[str, Any]:
    refs: dict[str, Any] = {"business_operation_id": operation}
    if job_type == "github.create_issue":
        repo = str(facts.get("repo") or params.get("repo") or "n1shanthb/nalvis-landing")
        num = str(facts.get("issue_number") or "")
        url = str(facts.get("issue_url") or "")
        if not url and num:
            url = f"https://github.com/{repo}/issues/{num}"
        refs.update(
            {
                "repo": repo,
                "issue_number": num,
                "issue_url": url,
            }
        )
    elif job_type == "github.comment_issue":
        repo = str(facts.get("repo") or params.get("repo") or "")
        num = str(facts.get("issue_number") or params.get("issue_number") or "")
        refs.update(
            {
                "repo": repo,
                "issue_number": num,
                "body": str(facts.get("body") or params.get("body") or ""),
                "issue_url": str(facts.get("issue_url") or (f"https://github.com/{repo}/issues/{num}" if repo and num else "")),
                "comment_id": str(facts.get("comment_id") or ""),
            }
        )
    elif job_type == "gmail.send_email":
        refs.update(
            {
                "message_id": str(facts.get("message_id") or ""),
                "thread_id": str(facts.get("thread_id") or ""),
                "to": str(facts.get("to") or ""),
                "subject": str(facts.get("subject") or ""),
                "body": str(facts.get("body") or ""),
            }
        )
    elif job_type == "calendar.create_event":
        refs.update(
            {
                "event_id": str(facts.get("event_id") or ""),
                "calendar_id": str(facts.get("calendar_id") or ""),
                "start": str(facts.get("start") or ""),
                "end": str(facts.get("end") or ""),
                "summary": str(facts.get("summary") or ""),
            }
        )
    return refs


def _map_distributed_result(
    job_type: str,
    action: dict[str, Any],
    operation: str,
    params: dict[str, Any],
    expected: dict[str, Any],
    dist: dict[str, Any],
) -> dict[str, Any]:
    ev = dict(dist.get("reliability") or {})
    verdicts = dict(ev.get("verdicts") or {})
    history = list(ev.get("events") or [])
    uncertain = "dispatch_uncertain" in history
    all_pass = bool(dist.get("ok")) and bool(verdicts) and all(v == "PASS" for v in verdicts.values())
    if dist.get("reliability", {}).get("decision") == "held":
        return {
            "ok": False,
            "error": "reliability dependency held — upstream evidence not satisfied",
            "status": "pending",
            "business_operation_id": operation,
            "reliability": {"decision": "held", "verdicts": verdicts, "history": history},
        }
    if all_pass:
        facts = _facts_for_evidence(job_type, operation, params, ev.get("facts") or {})
        refs = _evidence_refs_from_facts(job_type, facts, params, operation)
        return _result_from_evidence(
            job_type,
            operation,
            refs,
            verdicts=verdicts,
            history=history,
            decision="completed",
            via="reliability_distributed",
            reliability_extra={"wait": dist.get("wait")},
        )
    if uncertain:
        return {
            "ok": False,
            "error": "reliability uncertain outcome — reconcile required",
            "status": "uncertain",
            "business_operation_id": operation,
            "reliability": {"decision": "uncertain", "verdicts": verdicts, "history": history, "wait": dist.get("wait")},
        }
    return {
        "ok": False,
        "error": f"reliability lifecycle failed status={dist.get('status')}",
        "status": str(dist.get("status") or "failed"),
        "business_operation_id": operation,
        "reliability": {"verdicts": verdicts, "history": history, "wait": dist.get("wait")},
    }
