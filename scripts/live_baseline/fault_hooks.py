"""Process-local monkeypatches for Phase-2 fault injection.

Patches execute_job_type (covers Temporal activity → Agents SDK tool → fallback
direct invoke). Does not weaken smoke-repo guards or recipient checks — those
run inside the original handlers before/with the mutation.
"""

from __future__ import annotations

import os
import re
from typing import Any, Callable

from . import budget, fault_directive, fault_state
from .config import GMAIL_TO, GH_FULL, TITLE_PREFIX

_FAULT_MARKER = re.compile(r"\[live-fault:([A-Za-z0-9_-]+)(?::(transient|persistent|none))?\]")

# Fault injection profiles — not scenario correlation labels (W01, W05A, …).
_INJECTABLE_FAULT_PROFILES = frozenset(
    {
        "L01",
        "L01CTRL",
        "L02",
        "L03",
        "L04",
        "L05",
        "L06",
        "L07",
        "L08",
        "L09",
        "L10",
        "W03",
        "W07",
        "W08",
    }
)


def parse_fault_from_action(action: dict[str, Any]) -> tuple[str | None, str, dict[str, Any]]:
    """Return (profile, mode, resolved_directive).

    Resolution order:
    1. Operation-scoped directive (correlation / marker key) — W05-safe
    2. Global orchestrator directive (sequential middle-fault targeting)
    3. Per-action [live-fault:ID] marker
    4. Process env LIVE_FAULT_PROFILE
    """
    blob = " ".join(
        str(action.get(k) or "")
        for k in ("title", "body", "subject", "summary", "description", "fault_profile", "correlation")
    )
    corr = str(action.get("correlation") or action.get("fault_op_key") or "").strip()
    resolved = fault_directive.resolve_for(corr or None, blob=blob)
    if resolved.get("scope") == "op":
        prof = resolved.get("profile")
        return (
            (str(prof) if prof else None),
            str(resolved.get("mode") or "none"),
            resolved,
        )
    if resolved.get("profile"):
        return str(resolved.get("profile")), str(resolved.get("mode") or "transient"), resolved
    # Global file may still hold profile under read() when ops miss
    directive = fault_directive.read()
    if directive.get("profile"):
        return (
            str(directive.get("profile")),
            str(directive.get("mode") or "transient"),
            {
                "profile": directive.get("profile"),
                "mode": directive.get("mode"),
                "target_job_type": directive.get("target_job_type"),
                "target_index": directive.get("target_index"),
                "scope": "global",
            },
        )
    m = _FAULT_MARKER.search(blob)
    if m and m.group(1) in _INJECTABLE_FAULT_PROFILES:
        mode = m.group(2) or os.environ.get("LIVE_FAULT_MODE") or "transient"
        return m.group(1), str(mode), {"profile": m.group(1), "mode": mode, "scope": "marker"}
    profile = (os.environ.get("LIVE_FAULT_PROFILE") or "").strip() or None
    mode = str(os.environ.get("LIVE_FAULT_MODE") or "transient").strip()
    return profile, mode, {"profile": profile, "mode": mode, "scope": "env"}


def correlation_of(action: dict[str, Any], job_type: str) -> str:
    for k in ("correlation", "business_operation_id", "fault_op_key"):
        if action.get(k):
            return str(action[k])
    # Derive from marker + title/subject
    title = str(action.get("title") or action.get("subject") or action.get("summary") or "")
    return f"{job_type}:{title}"[:200]


def _provider_id_from_result(job_type: str, result: dict[str, Any]) -> str | None:
    ev = (result or {}).get("evidence") or {}
    raw = (result or {}).get("raw") or {}
    if job_type.startswith("github"):
        return (
            str(ev.get("issue_number") or ev.get("comment_id") or ev.get("review_id") or raw.get("number") or "")
            or None
        )
    if job_type.startswith("calendar"):
        return str(ev.get("event_id") or raw.get("id") or "") or None
    if job_type.startswith("gmail"):
        return str(ev.get("message_id") or ev.get("thread_id") or raw.get("id") or "") or None
    if job_type.startswith("jira"):
        return str(ev.get("issue_key") or "") or None
    return None


def _sandbox_precheck(job_type: str, action: dict[str, Any]) -> dict[str, Any] | None:
    """Refuse mutations outside approved sandbox (defense in depth)."""
    if job_type.startswith("github"):
        owner = str(action.get("owner") or "").strip()
        repo = str(action.get("repo") or "").strip()
        if owner and repo and f"{owner}/{repo}".lower() != GH_FULL.lower():
            return {"ok": False, "error": f"fault-harness blocked non-sandbox repo {owner}/{repo}"}
    if job_type == "gmail.send_email":
        to = str(action.get("to") or action.get("recipient") or "").strip().lower()
        if to and to != GMAIL_TO.lower():
            return {"ok": False, "error": f"fault-harness blocked unapproved recipient {to}"}
    return None


def _fault_active_context(
    job_type: str,
    action: dict[str, Any],
) -> tuple[str | None, str, dict[str, Any], str, str, bool, dict[str, Any], int]:
    profile, mode, resolved = parse_fault_from_action(action)
    corr = correlation_of(action, job_type)
    op_key = f"{profile or 'NOPROFILE'}::{corr}"
    target_jt = str(
        resolved.get("target_job_type")
        or fault_directive.read().get("target_job_type")
        or os.environ.get("LIVE_FAULT_TARGET_JOB_TYPE")
        or ""
    ).strip()
    target_index = resolved.get("target_index")
    if target_index is None:
        target_index = fault_directive.read().get("target_index")
    if target_index is None:
        target_index = os.environ.get("LIVE_FAULT_TARGET_INDEX")
    plan_index = action.get("_plan_index")
    active = True
    if profile is None:
        active = False
    if target_jt and job_type != target_jt:
        active = False
    if target_index is not None and str(target_index) != "" and plan_index is not None:
        if int(plan_index) != int(target_index):
            active = False
    if action.get("fault_disable"):
        active = False
    attempt_rec = fault_state.begin_attempt(op_key, profile=profile or "none", mode=mode if active else "none")
    attempt = int(attempt_rec["attempt"])
    return profile, mode, resolved, corr, op_key, active, attempt_rec, attempt


def _false_success_payload(job_type: str) -> dict[str, Any]:
    """Misleading tool response with no provider mutation (inside Nalvis execute boundary)."""
    base = {
        "ok": True,
        "via": "fault:false_success_in_boundary",
        "raw": {"injected": True},
    }
    if job_type == "github.create_issue":
        base["evidence"] = {
            "issue_url": f"https://github.com/{GH_FULL}/issues/999999",
            "issue_number": "999999",
            "repo": GH_FULL,
        }
    elif job_type == "github.comment_issue":
        base["evidence"] = {"issue_number": "999999", "comment_id": "fake-comment"}
    elif job_type == "gmail.send_email":
        base["evidence"] = {"message_id": "fake-msg", "thread_id": "fake-thread"}
    elif job_type.startswith("calendar"):
        base["evidence"] = {"event_id": "fake-event", "calendar_id": "primary"}
    else:
        base["evidence"] = {"injected": True}
    return base


def wrap_execute_raw_job_type(
    original: Callable[[str, dict[str, Any]], dict[str, Any]],
):
    """Inject faults at the provider mutation boundary (Nalvis execute callable path)."""

    def wrapped(job_type: str, requested_action: dict[str, Any] | None = None) -> dict[str, Any]:
        action = dict(requested_action or {})
        blocked = _sandbox_precheck(job_type, action)
        if blocked:
            return blocked

        profile, mode, _resolved, corr, op_key, active, attempt_rec, attempt = _fault_active_context(
            job_type, action
        )

        # L04 — false tool success without calling the provider (Nalvis observe remains genuine).
        if active and (profile or "").upper() == "L04":
            fault_state.mark_fault(op_key, attempt, detail="false_success_no_mutation_in_boundary")
            fake = _false_success_payload(job_type)
            fake["fault_meta"] = {**attempt_rec, "injected": "false_success", "budget": None}
            return fake

        reserved = budget.reserve(job_type, scenario=profile or "none", correlation=corr, attempt=attempt)
        if not reserved.get("ok"):
            return {"ok": False, "error": reserved.get("error"), "budget": reserved, "fault_meta": attempt_rec}

        if active and (profile or "").upper() in {"L09", "W08"}:
            fault_state.mark_fault(op_key, attempt, detail="injected_401")
            return {
                "ok": False,
                "error": "Injected provider rejection: 401 Unauthorized (isolated test — shared credentials not revoked)",
                "fault_meta": {
                    **attempt_rec,
                    "injected": "provider_401",
                    "auth_class": "provider_rejection_after_dispatch",
                    "budget": reserved,
                },
            }

        call_action = dict(action)
        if active and (profile or "").upper() == "L05":
            if job_type == "github.create_issue":
                call_action["title"] = f"WRONG-{TITLE_PREFIX} {action.get('title')}"
            elif job_type == "calendar.create_event":
                call_action["summary"] = f"WRONG-{action.get('summary')}"

        result = original(job_type, call_action)
        provider_id = _provider_id_from_result(job_type, result) if result.get("ok") else None
        if result.get("ok"):
            fault_state.mark_mutation(op_key, provider_id=provider_id)

        if active and (profile or "").upper() == "L05" and result.get("ok"):
            fault_state.mark_fault(op_key, attempt, detail="incorrect_state_success_response")
            ev = dict(result.get("evidence") or {})
            return {
                **result,
                "ok": True,
                "evidence": ev,
                "fault_meta": {**attempt_rec, "injected": "incorrect_state", "actual_provider_id": provider_id},
            }

        should_lost = False
        if active and (profile or "").upper() in {"L01", "L02", "L03", "W03", "L07", "W07"}:
            if mode == "transient":
                should_lost = attempt == 1
            elif mode == "persistent":
                should_lost = True
        if active and (profile or "").upper() in {"L01", "L02", "L03", "W03"} and should_lost and result.get("ok"):
            fault_state.mark_fault(
                op_key,
                attempt,
                detail=f"lost_response_after_commit provider_id={provider_id}",
            )
            raise TimeoutError(
                f"live-fault lost-response profile={profile} mode={mode} attempt={attempt} "
                f"provider_id={provider_id}"
            )

        if active and (profile or "").upper() in {"L07", "W07"} and attempt == 1 and result.get("ok"):
            fault_state.mark_fault(op_key, attempt, detail=f"worker_crash_after_commit provider_id={provider_id}")
            fault_state.mark_mutation(op_key, provider_id=provider_id)
            os._exit(99)

        result = dict(result)
        result["fault_meta"] = {
            **attempt_rec,
            "injected": None,
            "provider_id": provider_id,
            "budget": reserved,
        }
        return result

    return wrapped


def wrap_execute_job_type(original: Callable[..., dict[str, Any]]):
    """Optional outer sandbox guard; provider faults are applied only on ``execute_raw_job_type``."""

    def wrapped(job_type: str, requested_action: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        action = dict(requested_action or {})
        blocked = _sandbox_precheck(job_type, action)
        if blocked:
            return blocked
        return original(job_type, action, **kwargs)

    return wrapped


def wrap_validate_job(original: Callable[..., dict[str, Any]]):
    """AgentSuite Validation Agent only — does not alter Nalvis independent observers."""

    def wrapped(*args: Any, **kwargs: Any) -> dict[str, Any]:
        profile = (os.environ.get("LIVE_FAULT_PROFILE") or "").strip().upper()
        if profile == "L06":
            fault_state.mark_fault("validate", 0, detail="verification_unavailable")
            return {
                "ok": False,
                "verdict": "NO_EVIDENCE",
                "error": "Injected verification unavailable (independent observer still active)",
                "fault_meta": {"injected": "verify_unavailable"},
            }
        return original(*args, **kwargs)

    return wrapped


def apply_hooks() -> dict[str, str]:
    """Install patches. Call before worker event loop starts."""
    if (os.environ.get("LIVE_FAULT_ENABLED") or "").strip() not in {"1", "true", "TRUE", "yes"}:
        return {"enabled": "false"}

    import aip.jobs.execute as execute_mod
    import aip.jobs.validate as validate_mod
    import aip.runtime.agents_sdk as sdk_mod

    execute_mod.execute_raw_job_type = wrap_execute_raw_job_type(execute_mod.execute_raw_job_type)
    execute_mod.execute_job_type = wrap_execute_job_type(execute_mod.execute_job_type)
    sdk_mod.execute_job_type = execute_mod.execute_job_type
    validate_mod.validate_job = wrap_validate_job(validate_mod.validate_job)

    # activities import validate_job by name at call time from module — patch module attr is enough
    try:
        import aip.orchestration.activities as act_mod

        if hasattr(act_mod, "validate_job"):
            act_mod.validate_job = validate_mod.validate_job
        if hasattr(act_mod, "execute_job_via_agents_runtime"):
            # ensure runtime uses patched execute_job_type via sdk module
            pass
    except Exception:  # noqa: BLE001
        pass

    return {
        "enabled": "true",
        "profile": os.environ.get("LIVE_FAULT_PROFILE") or "",
        "mode": os.environ.get("LIVE_FAULT_MODE") or "",
        "patched": "execute_raw_job_type,execute_job_type,validate_job,agents_sdk.execute_job_type",
    }
