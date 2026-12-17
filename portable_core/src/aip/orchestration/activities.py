"""Temporal activities — DB + connectors (never long writes in FastAPI handlers)."""

from __future__ import annotations

from typing import Any

from temporalio import activity

from aip.db.repo import (
    append_audit,
    create_approval,
    create_job,
    create_validation,
    decide_approval,
    list_agents_api,
    transition_job,
    update_run_status,
)
from aip.db.schema import init_db
from aip.db.serializers import agent_to_api, approval_to_api, job_to_api, workspace_to_api
from aip.db.session import session_scope
from aip.director.auditor import audit_routing
from aip.director.router import route
from aip.jobs.idempotency import make_idempotency_key
from aip.jobs.validate import validate_job
from aip.kg.persist import ingest_context
from aip.policy.engine import evaluate_job_policy
from aip.runtime.agents_sdk import execute_job_via_agents_runtime


@activity.defn(name="ensure_schema")
async def ensure_schema() -> dict[str, Any]:
    init_db()
    return {"ok": True}


@activity.defn(name="ingest_kg_activity")
async def ingest_kg_activity(payload: dict[str, Any]) -> dict[str, Any]:
    init_db()
    with session_scope() as session:
        result = ingest_context(
            session,
            raw=payload["raw"],
            source=payload.get("source") or "paste",
            name=payload.get("name"),
        )
        return result


@activity.defn(name="director_route_activity")
async def director_route_activity(payload: dict[str, Any]) -> dict[str, Any]:
    """General catalog routing + routing auditor."""
    init_db()
    with session_scope() as session:
        from aip.db.orm import AgentRow, WorkspaceRow
        from sqlalchemy.orm import selectinload
        from sqlalchemy import select

        ws = session.get(WorkspaceRow, payload["workspace_id"])
        if not ws:
            return {"ok": False, "error": "workspace not found", "accepted": [], "rejected": [], "notes": []}
        agents = list_agents_api(session)
        # Filter to agents that include this workspace (or Validation)
        agents_ws = [
            a
            for a in agents
            if payload["workspace_id"] in (a.get("workspaceIds") or [])
            or a.get("role") == "ValidationAgent"
        ]
        workspace = workspace_to_api(ws)
        decision = route(
            agents=agents_ws,
            workspace=workspace,
            objectives=list(payload.get("objectives") or []),
            plan=list(payload.get("plan") or []),
            signal=dict(payload.get("signal") or {}),
        )
        audited = audit_routing(decision, agents=agents_ws, workspace=workspace)

        materialized = []
        run_id = payload["run_id"]
        materialized_ids: list[str] = []
        accepted = list(audited.accepted)
        for idx, pj in enumerate(accepted):
            requested = dict(pj.requested_action or {})
            try:
                from aip.reliability.effect_prerequisites import enrich_effect_prerequisites

                requested = enrich_effect_prerequisites(
                    requested,
                    job_type=pj.job_type,
                    plan_index=idx,
                    planned_jobs=accepted,
                    materialized_job_ids=materialized_ids,
                )
            except ImportError:
                pass
            key = make_idempotency_key(
                run_id=run_id,
                workspace_id=payload["workspace_id"],
                job_type=pj.job_type,
                requested_action=requested,
            )
            job = create_job(
                session,
                run_id=run_id,
                workspace_id=payload["workspace_id"],
                job_type=pj.job_type,
                agent_id=pj.agent_id,
                requested_action=requested,
                idempotency_key=key,
                title=pj.title or pj.job_type,
            )
            materialized_ids.append(job.id)
            materialized.append(job_to_api(job))

        append_audit(
            session,
            run_id=run_id,
            kind="started",
            label=f"Director routed {len(materialized)} jobs "
            f"(rejected {len(audited.rejected)})",
            meta={"notes": decision.notes[:20]},
        )
        return {
            "ok": True,
            "jobs": materialized,
            "rejected": [
                {"job_type": j.job_type, "reason": reason, "agent_id": j.agent_id}
                for j, reason in audited.rejected
            ],
            "notes": decision.notes,
        }


@activity.defn(name="evaluate_policy_activity")
async def evaluate_policy_activity(payload: dict[str, Any]) -> dict[str, Any]:
    init_db()
    with session_scope() as session:
        from aip.db.orm import JobRow

        job = session.get(JobRow, payload["job_id"])
        if not job:
            return {"decision": "deny", "reason": "job not found"}
        ev = evaluate_job_policy(
            session,
            workspace_id=job.workspace_id,
            agent_id=job.agent_id,
            job_type=job.job_type,
        )
        return {"decision": ev.decision, "reason": ev.reason, "job_id": job.id}


@activity.defn(name="draft_job_content_activity")
async def draft_job_content_activity(payload: dict[str, Any]) -> dict[str, Any]:
    """Fill missing review/comment/reply bodies from PR/issue/mail facts + LLM."""
    from aip.db.orm import JobRow, RunRow
    from aip.jobs.draft import draft_job_action, needs_content_draft

    init_db()
    job_id = str(payload.get("job_id") or "")
    with session_scope() as session:
        job = session.get(JobRow, job_id)
        if not job:
            return {"ok": False, "error": "job not found"}
        action = dict(job.requested_action or {})
        if not needs_content_draft(job.job_type, action):
            return {"ok": True, "skipped": True, "job_id": job_id}
        run = session.get(RunRow, job.run_id)
        signal = dict(payload.get("signal") or {})
        if run and isinstance(run.signal, dict):
            signal = {**run.signal, **signal}
        drafted = draft_job_action(job.job_type, action, signal=signal)
        job.requested_action = drafted
        session.add(job)
        session.flush()
        return {
            "ok": True,
            "job_id": job_id,
            "drafted": True,
            "body_preview": str(drafted.get("body") or "")[:500],
        }


@activity.defn(name="create_hil_approval_activity")
async def create_hil_approval_activity(payload: dict[str, Any]) -> dict[str, Any]:
    init_db()
    with session_scope() as session:
        from aip.db.orm import AgentRow, JobRow, RunRow
        from aip.approvals.preview import build_approval_preview

        job = session.get(JobRow, payload["job_id"])
        if not job:
            return {"ok": False, "error": "job not found"}
        run = session.get(RunRow, job.run_id)
        signal = run.signal if run and isinstance(run.signal, dict) else {}
        agent = session.get(AgentRow, job.agent_id) if job.agent_id else None
        agent_name = str(agent.name or "") if agent else ""
        preview = build_approval_preview(
            job_type=job.job_type,
            requested_action=dict(job.requested_action or {}),
            job_title=str(job.title or ""),
            policy_reason=str(payload.get("intent_summary") or ""),
            run_signal=signal,
            agent_name=agent_name,
        )
        appr = create_approval(
            session,
            job=job,
            temporal_workflow_id=payload.get("temporal_workflow_id") or "",
            intent_summary=payload.get("intent_summary")
            or preview.get("context", {}).get("summary")
            or f"Approve {job.job_type}",
            diff_preview=preview,
        )
        return {"ok": True, "approval": approval_to_api(appr)}


@activity.defn(name="execute_job_activity")
async def execute_job_activity(payload: dict[str, Any]) -> dict[str, Any]:
    """Real connector writes — GitHub / Gmail / Calendar / optional Jira."""
    init_db()
    job_id = payload["job_id"]
    with session_scope() as session:
        from aip.db.orm import JobRow

        job = session.get(JobRow, job_id)
        if not job:
            return {"ok": False, "error": "job not found"}
        job_type = job.job_type
        agent_id = job.agent_id
        action = dict(job.requested_action or {})
        if payload.get("edited_action") and isinstance(payload["edited_action"], dict):
            action.update(payload["edited_action"])
        transition_job(session, job_id, "running")

    from aip.db.rate_limit import check_rate_limit
    from aip.evidence.contracts import JOB_TYPE_SYSTEM
    import time

    system = JOB_TYPE_SYSTEM.get(job_type, "unknown")
    rl = check_rate_limit(key=f"integration:{system}", limit=20, window_sec=60)
    if not rl.get("ok"):
        with session_scope() as session:
            transition_job(session, job_id, "failed", error=str(rl.get("error")))
            from aip.db.repo import record_integration_call

            if system != "unknown":
                record_integration_call(
                    session, system=system, ok=False, error=str(rl.get("error"))
                )
        return {"ok": False, "error": rl.get("error")}

    t0 = time.monotonic()
    # Stamp durable business operation id before dispatch (stable across Temporal retries).
    try:
        from aip.reliability.controlled import is_reliability_job_type
        from aip.reliability.operation_id import ensure_business_operation_id
        from aip.reliability.settings import reliability_settings

        if is_reliability_job_type(job_type):
            action, _op = ensure_business_operation_id(
                action,
                tenant=reliability_settings.reliability_tenant,
                environment=reliability_settings.reliability_environment,
                job_type=job_type,
                job_id=job_id,
            )
    except ImportError:
        pass

    import asyncio

    from aip.reliability.controlled import is_reliability_job_type
    from aip.reliability.settings import reliability_settings as _reliability_settings

    exec_kwargs = {
        "agent_role": str(payload.get("agent_role") or "SpecialistAgent"),
        "job_id": job_id,
        "hil_decision": str(payload.get("hil_decision") or "") or None,
    }
    if is_reliability_job_type(job_type) and _reliability_settings.reliability_backend == "postgres":
        from aip.jobs.execute import execute_job_type

        # Deterministic Reliability path only — LLM final_output must not bypass oracle verdicts.
        result = await asyncio.to_thread(
            execute_job_type,
            job_type,
            action,
            job_id=job_id,
            hil_decision=exec_kwargs["hil_decision"],
        )
        result = dict(result)
        result["_via"] = result.get("_via") or "reliability_postgres_activity"
    else:
        result = execute_job_via_agents_runtime(job_type, action, **exec_kwargs)
    latency_ms = int((time.monotonic() - t0) * 1000)

    if is_reliability_job_type(job_type) and result.get("ok"):
        from aip.evidence.contracts import missing_evidence_fields

        refs = ((result.get("evidence") or {}).get("refs") or {})
        verdicts = ((result.get("reliability") or {}).get("verdicts") or {})
        missing = missing_evidence_fields(job_type, refs)
        non_pass = sorted(name for name, verdict in verdicts.items() if verdict != "PASS")
        if missing or non_pass:
            detail = f"missing {missing}" if missing else f"verdicts {non_pass}"
            result = {
                **result,
                "ok": False,
                "status": "uncertain",
                "error": f"reliability evidence incomplete: {detail}",
            }

    # Preserve pending/uncertain semantics for claim-gated jobs (do not raise → no blind retry).
    if result.get("status") in {"pending", "uncertain"} and not result.get("ok"):
        with session_scope() as session:
            from aip.db.orm import JobRow
            from aip.db.repo import record_integration_call

            job_row = session.get(JobRow, job_id)
            run_id = job_row.run_id if job_row else ""
            if system != "unknown":
                record_integration_call(
                    session,
                    system=system,
                    ok=False,
                    error=str(result.get("error"))[:500],
                    latency_ms=latency_ms,
                )
            # pending = dependency held; uncertain = observed without blind redispatch.
            state = "blocked_for_approval" if result.get("status") == "pending" else "failed"
            transition_job(
                session,
                job_id,
                state,
                error=str(result.get("error"))[:500],
                evidence={
                    "reliability_status": result.get("status"),
                    "business_operation_id": result.get("business_operation_id"),
                    "reliability": result.get("reliability"),
                },
            )
            if run_id:
                append_audit(
                    session,
                    run_id=run_id,
                    job_id=job_id,
                    kind=f"reliability_{result.get('status')}",
                    label=f"Reliability {result.get('status')}: {job_type}",
                    meta={
                        "status": result.get("status"),
                        "error": result.get("error"),
                        "business_operation_id": result.get("business_operation_id"),
                    },
                )
        return {
            "ok": False,
            "status": result.get("status"),
            "error": result.get("error"),
            "job_id": job_id,
            "reliability": result.get("reliability"),
            "business_operation_id": result.get("business_operation_id"),
        }

    with session_scope() as session:
        from datetime import datetime, timezone

        from aip.db.orm import AgentRow, JobRow
        from aip.db.repo import record_integration_call

        if system != "unknown":
            record_integration_call(
                session,
                system=system,
                ok=bool(result.get("ok")),
                error=str(result.get("error"))[:500] if not result.get("ok") else None,
                latency_ms=latency_ms,
            )

        if result.get("ok"):
            transition_job(
                session,
                job_id,
                "succeeded",
                evidence=result.get("evidence"),
            )
            agent = session.get(AgentRow, agent_id)
            if agent:
                agent.last_active_at = datetime.now(timezone.utc)
                agent.status = "active"
        else:
            transition_job(
                session,
                job_id,
                "failed",
                error=str(result.get("error"))[:1000],
                evidence=result.get("evidence"),
            )
        job_row = session.get(JobRow, job_id)
        return {
            "ok": bool(result.get("ok")),
            "job": job_to_api(job_row) if job_row else None,
            "error": result.get("error"),
            "evidence": result.get("evidence"),
        }


@activity.defn(name="validate_job_activity")
async def validate_job_activity(payload: dict[str, Any]) -> dict[str, Any]:
    init_db()
    with session_scope() as session:
        from aip.db.orm import JobRow

        job = session.get(JobRow, payload["job_id"])
        if not job:
            return {"ok": False, "error": "job not found"}
        execution_error = None
        if job.status == "failed" and job.error:
            execution_error = str(job.error)
        outcome = validate_job(
            job_type=job.job_type,
            evidence=job.evidence,
            requested_action=job.requested_action,
            execution_error=execution_error,
        )
        row = create_validation(
            session,
            job=job,
            verdict=outcome["verdict"],
            message=outcome["message"],
            reasoning=outcome["reasoning"],
            checks=outcome["checks"],
            confidence=float(outcome.get("confidence") or 0),
            evidence=outcome.get("evidence"),
        )
        from aip.db.serializers import validation_to_api

        return {"ok": True, "validation": validation_to_api(row)}


@activity.defn(name="mark_run_status_activity")
async def mark_run_status_activity(payload: dict[str, Any]) -> dict[str, Any]:
    init_db()
    with session_scope() as session:
        update_run_status(session, payload["run_id"], payload["status"])
        return {"ok": True}


@activity.defn(name="fail_job_activity")
async def fail_job_activity(payload: dict[str, Any]) -> dict[str, Any]:
    init_db()
    with session_scope() as session:
        transition_job(session, payload["job_id"], "failed", error=payload.get("error") or "denied")
        return {"ok": True}


@activity.defn(name="fetch_gmail_inbound_signal_activity")
async def fetch_gmail_inbound_signal_activity(payload: dict[str, Any]) -> dict[str, Any]:
    """Resolve Pub/Sub history → structured Director signal (facts only)."""
    from aip.tools.gmail import fetch_email, list_message_ids_since_history

    history_id = str(payload.get("history_id") or "").strip()
    message_id = str(payload.get("message_id") or "").strip()
    delivery_id = str(payload.get("delivery_id") or "").strip()

    # Explicit message (simulate / already known)
    if message_id:
        mail, signal = _fetch_gmail_signal_for_message(
            message_id, delivery_id=delivery_id, history_id=history_id
        )
        if mail is None:
            return signal  # type: ignore[return-value]
        if signal.get("skip_reply_reason"):
            return {
                "ok": True,
                "skipped": True,
                "reason": signal["skip_reply_reason"],
                "signal": signal,
                "message_ids": [message_id],
            }
        return {"ok": True, "signal": signal, "message_ids": [message_id]}

    if not history_id:
        return {"ok": False, "error": "history_id or message_id required", "signal": {}}

    # Gmail history API needs a *start* history id (previous). Callers often send the
    # notification's new historyId — try listing with it; on empty, fall back to recent inbox.
    try:
        ids, _newest = list_message_ids_since_history(history_id)
    except Exception as exc:  # noqa: BLE001
        # historyId may be too new / expired — soft-fail to recent messages
        ids = []
        hist_err = str(exc)[:300]
    else:
        hist_err = None

    if not ids:
        from aip.tools.gmail import search_emails

        recent = search_emails({"query": "in:inbox -from:me newer_than:1d", "max_results": 5})
        if recent.get("error"):
            return {
                "ok": False,
                "error": hist_err or recent.get("error"),
                "signal": {},
            }
        for row in recent.get("messages") or recent.get("results") or []:
            if isinstance(row, dict) and row.get("message_id"):
                ids.append(str(row["message_id"]))

    if not ids:
        return {
            "ok": True,
            "signal": {
                "channel": "gmail",
                "history_id": history_id,
                "delivery_id": delivery_id,
                "note": "no new messages resolved",
            },
            "message_ids": [],
            "skipped": True,
        }

    # Debounce: prefer newest *replyable* human message (skip bounces/daemons)
    chosen_signal: dict[str, Any] | None = None
    chosen_id: str | None = None
    for mid in reversed(ids):
        mail, signal = _fetch_gmail_signal_for_message(
            mid, delivery_id=delivery_id, history_id=history_id
        )
        if mail is None:
            continue
        if signal.get("skip_reply_reason"):
            continue
        if signal.get("requested_jobs"):
            chosen_signal = signal
            chosen_id = mid
            break

    if not chosen_signal:
        return {
            "ok": True,
            "skipped": True,
            "reason": "no replyable human messages in batch (bounces/system mail ignored)",
            "signal": {"channel": "gmail", "history_id": history_id, "delivery_id": delivery_id},
            "message_ids": ids,
        }

    return {"ok": True, "signal": chosen_signal, "message_ids": ids, "message_id": chosen_id}


def _gmail_signal_from_mail(
    mail: dict[str, Any], *, delivery_id: str = "", history_id: str = ""
) -> dict[str, Any]:
    from aip.config import settings
    from aip.director.router import (
        _gmail_jobs_from_signal,
        _parse_email_address,
        gmail_inbound_skip_reply_reason,
    )

    body = str(mail.get("body") or "")
    snippet = str(mail.get("snippet") or body[:500])
    from_raw = str(mail.get("from") or "")
    signal: dict[str, Any] = {
        "channel": "gmail",
        "subject": mail.get("subject") or "",
        "from": from_raw,
        "to": mail.get("to") or "",
        "snippet": snippet,
        "body_summary": body[:1500] if body else snippet,
        "thread_id": mail.get("thread_id") or "",
        "message_id": mail.get("message_id") or "",
        "delivery_id": delivery_id,
        "history_id": history_id,
        "auto_submitted": mail.get("auto_submitted") or "",
        "label_ids": list(mail.get("label_ids") or []),
    }
    reply_to = _parse_email_address(from_raw)
    if reply_to:
        signal["reply_to"] = reply_to
    skip = gmail_inbound_skip_reply_reason(
        from_raw=from_raw,
        subject=str(signal.get("subject") or ""),
        auto_submitted=str(signal.get("auto_submitted") or ""),
        label_ids=list(signal.get("label_ids") or []),
        gmail_user=settings.gmail_user or "",
    )
    if skip:
        signal["skip_reply_reason"] = skip
    else:
        requested = _gmail_jobs_from_signal(signal)
        if requested:
            signal["requested_jobs"] = requested
    return signal


def _fetch_gmail_signal_for_message(
    message_id: str, *, delivery_id: str = "", history_id: str = ""
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Fetch mail + signal; returns (mail, signal) or (None, error dict)."""
    from aip.tools.gmail import fetch_email

    mail = fetch_email({"message_id": message_id})
    if mail.get("error"):
        return None, {"ok": False, "error": mail.get("error"), "signal": {}}
    signal = _gmail_signal_from_mail(mail, delivery_id=delivery_id, history_id=history_id)
    return mail, signal


@activity.defn(name="start_company_run_from_signal_activity")
async def start_company_run_from_signal_activity(payload: dict[str, Any]) -> dict[str, Any]:
    """Persist run + start CompanyRunWorkflow with Director signal (no long Google I/O here)."""
    from aip.config import settings
    from aip.db.orm import RunRow
    from aip.db.repo import create_run, list_workspaces_api, set_run_workflow
    from aip.orchestration.workflows import CompanyRunWorkflow
    from sqlalchemy import select
    from temporalio.client import Client

    init_db()
    signal = dict(payload.get("signal") or {})
    if signal.get("skip_reply_reason"):
        return {
            "ok": True,
            "skipped": True,
            "reason": signal["skip_reply_reason"],
            "signal": signal,
        }
    objectives = list(payload.get("objectives") or [])
    if not objectives and signal.get("subject"):
        objectives = [
            f"Inbound {signal.get('channel') or 'signal'}: {signal.get('subject')}"
        ]

    delivery_id = str(signal.get("delivery_id") or "").strip()
    thread_id = str(signal.get("thread_id") or "").strip()

    with session_scope() as session:
        # Idempotent / debounce: same Pub/Sub delivery_id or recent same thread
        if delivery_id:
            recent = session.scalars(
                select(RunRow).order_by(RunRow.created_at.desc()).limit(40)
            ).all()
            for row in recent:
                sig = row.signal if isinstance(row.signal, dict) else {}
                if str(sig.get("delivery_id") or "") == delivery_id and row.temporal_workflow_id:
                    return {
                        "ok": True,
                        "deduped": True,
                        "run_id": row.id,
                        "temporal_workflow_id": row.temporal_workflow_id,
                        "signal": signal,
                    }
        if thread_id:
            recent = session.scalars(
                select(RunRow).order_by(RunRow.created_at.desc()).limit(20)
            ).all()
            from datetime import datetime, timedelta, timezone

            cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
            for row in recent:
                if row.created_at and row.created_at.replace(tzinfo=timezone.utc) < cutoff:
                    continue
                sig = row.signal if isinstance(row.signal, dict) else {}
                if (
                    str(sig.get("thread_id") or "") == thread_id
                    and str(sig.get("channel") or "") == "gmail"
                    and row.status in ("queued", "running", "succeeded", "partial")
                    and row.temporal_workflow_id
                ):
                    return {
                        "ok": True,
                        "deduped": True,
                        "reason": "thread_debounce",
                        "run_id": row.id,
                        "temporal_workflow_id": row.temporal_workflow_id,
                        "signal": signal,
                    }

        ws_ids = list(payload.get("workspace_ids") or [])
        if not ws_ids:
            from aip.director.auditor import extra_github_repos_outside_kg

            all_ws = list_workspaces_api(session)
            repo = str(signal.get("repo") or "").strip().lower()
            if repo:
                matched = [
                    w["id"]
                    for w in all_ws
                    if repo
                    in [str(r).lower() for r in ((w.get("scope") or {}).get("repos") or [])]
                ]
                if matched:
                    ws_ids = matched
                elif repo in extra_github_repos_outside_kg():
                    # Outside-KG smoke/app repo: bind to one workspace only.
                    # Fan-out to every product caused duplicate HIL + duplicate PR reviews.
                    ws_ids = [all_ws[0]["id"]] if all_ws else []
                else:
                    # Unscoped github repo with no allowlist — fail closed (no cross-product writes).
                    ws_ids = []
            else:
                ws_ids = [w["id"] for w in all_ws]
        if not ws_ids:
            if str(signal.get("repo") or "").strip():
                return {
                    "ok": False,
                    "error": (
                        f"No workspace scope matches repo {signal.get('repo')!r} "
                        "(and not on smoke/app allowlist)"
                    ),
                }
            return {"ok": False, "error": "No workspaces — ingest KG first"}
        title = str(
            payload.get("title")
            or (objectives[0] if objectives else "Inbound signal run")
        )
        run = create_run(
            session,
            title=title[:500],
            objectives=objectives,
            workspace_ids=ws_ids,
            plan=list(payload.get("plan") or []),
            signal=signal,
        )
        run_id = run.id

    workflow_id = f"company-run-{run_id}"
    try:
        client = await Client.connect(settings.temporal_host, namespace=settings.temporal_namespace)
        await client.start_workflow(
            CompanyRunWorkflow.run,
            {
                "run_id": run_id,
                "workspace_ids": ws_ids,
                "objectives": objectives,
                "plan": list(payload.get("plan") or []),
                "signal": signal,
            },
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
        )
    except Exception as exc:  # noqa: BLE001
        with session_scope() as session:
            r = session.get(RunRow, run_id)
            if r:
                r.status = "failed"
        return {"ok": False, "error": str(exc), "run_id": run_id}

    with session_scope() as session:
        set_run_workflow(session, run_id, workflow_id)
    return {"ok": True, "run_id": run_id, "temporal_workflow_id": workflow_id, "signal": signal}


@activity.defn(name="normalize_github_webhook_signal_activity")
async def normalize_github_webhook_signal_activity(payload: dict[str, Any]) -> dict[str, Any]:
    """Turn a GitHub webhook envelope into a Director signal (facts only)."""
    event = str(payload.get("event") or "").strip().lower()
    action = str(payload.get("action") or "").strip().lower()
    body = payload.get("payload") if isinstance(payload.get("payload"), dict) else {}
    delivery_id = str(payload.get("delivery_id") or "").strip()

    repo = ""
    if isinstance(body.get("repository"), dict):
        repo = str(body["repository"].get("full_name") or "").strip()

    pr = body.get("pull_request") if isinstance(body.get("pull_request"), dict) else {}
    issue = body.get("issue") if isinstance(body.get("issue"), dict) else {}

    pr_number = pr.get("number")
    issue_number = issue.get("number") if not pr else None
    title = str(pr.get("title") or issue.get("title") or "").strip()
    html_url = str(pr.get("html_url") or issue.get("html_url") or "").strip()
    sender = ""
    if isinstance(body.get("sender"), dict):
        sender = str(body["sender"].get("login") or "").strip()

    subject = f"GitHub {event}.{action or 'event'}"
    if repo:
        subject += f" on {repo}"
    if pr_number is not None:
        subject += f" PR #{pr_number}"
    elif issue_number is not None:
        subject += f" issue #{issue_number}"
    if title:
        subject += f": {title[:120]}"

    snippet_parts = [
        f"event={event}",
        f"action={action}",
        f"repo={repo}",
    ]
    if pr_number is not None:
        snippet_parts.append(f"pull_number={pr_number}")
    if issue_number is not None:
        snippet_parts.append(f"issue_number={issue_number}")
    if html_url:
        snippet_parts.append(f"url={html_url}")
    if sender:
        snippet_parts.append(f"sender={sender}")

    signal: dict[str, Any] = {
        "channel": "github",
        "event": event,
        "action": action,
        "repo": repo,
        "pull_number": pr_number,
        "issue_number": issue_number,
        "title": title,
        "html_url": html_url,
        "sender": sender,
        "subject": subject,
        "snippet": "; ".join(snippet_parts),
        "body_summary": str(pr.get("body") or issue.get("body") or "")[:1500],
        "delivery_id": delivery_id,
        "thread_id": html_url or f"{repo}:{event}:{pr_number or issue_number or action}",
    }

    # Event-family → catalog job from webhook facts (not scenario trees).
    # Pin owner/repo/pull_number so Director scope enrichment cannot overwrite
    # with a different workspace repo list.
    if event == "pull_request" and pr_number is not None and repo:
        owner = ""
        repo_name = ""
        if isinstance(body.get("repository"), dict):
            repo_obj = body["repository"]
            if isinstance(repo_obj.get("owner"), dict):
                owner = str(repo_obj["owner"].get("login") or "").strip()
            repo_name = str(repo_obj.get("name") or "").strip()
        if (not owner or not repo_name) and "/" in repo:
            owner, repo_name = repo.split("/", 1)
        requested_action: dict[str, Any] = {
            "owner": owner,
            "repo": repo_name,
            "repo_full": repo,
            "pull_number": pr_number,
        }
        if title:
            requested_action["title"] = title
        if html_url:
            requested_action["pr_url"] = html_url
        signal["requested_jobs"] = [
            {
                "job_type": "github.review_pr",
                "requested_action": requested_action,
                "rationale": "GitHub pull_request webhook facts",
                "title": title or f"Review PR #{pr_number}",
            }
        ]

    elif event == "issues" and issue_number is not None and repo:
        owner = ""
        repo_name = ""
        if isinstance(body.get("repository"), dict):
            repo_obj = body["repository"]
            if isinstance(repo_obj.get("owner"), dict):
                owner = str(repo_obj["owner"].get("login") or "").strip()
            repo_name = str(repo_obj.get("name") or "").strip()
        if (not owner or not repo_name) and "/" in repo:
            owner, repo_name = repo.split("/", 1)
        issue_action: dict[str, Any] = {
            "owner": owner,
            "repo": repo_name,
            "repo_full": repo,
            "issue_number": issue_number,
        }
        if title:
            issue_action["title"] = title
        if html_url:
            issue_action["issue_url"] = html_url
        signal["requested_jobs"] = [
            {
                "job_type": "github.comment_issue",
                "requested_action": issue_action,
                "rationale": "GitHub issues webhook facts (ack/triage comment, not duplicate create)",
                "title": title or f"Comment on issue #{issue_number}",
            }
        ]

    return {"ok": True, "signal": signal, "objectives": [subject]}

