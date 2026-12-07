"""Identifiable KG ingest stages (Phase 0 separation).

Conceptual pipeline:

  KG input → inventory extraction → workspace/resource provisioning

and separately (legacy compatibility only):

  legacy inventory → LegacyCatalogAgentSynthesizer → agent persistence

Demo/smoke resource injection is isolated behind ``inject_demo_defaults`` so
production-oriented callers can provision workspaces without silently adopting
SMOKE_GITHUB_* / primary calendar / GMAIL_USER fixtures as organizational truth.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import select as sa_select
from sqlalchemy.orm import Session

from aip.architecture.synthesis import (
    AgentSynthesisStrategy,
    LegacyCatalogAgentSynthesizer,
    SynthesisMode,
)
from aip.config import settings
from aip.db.orm import AgentGuardrailRow, AgentRow, ContextDocumentRow, WorkspaceRow
from aip.db.repo import ensure_company
from aip.db.serializers import context_to_api, workspace_to_api
from aip.kg.inventory import CompanyInventory, build_inventory_from_kg, parse_preview_from_inventory
from aip.kg.synthesizer import synthesized_at
from aip.policy.engine import seed_workspace_policies


def slug_name(name: str) -> str:
    s = "".join(c.lower() if c.isalnum() else "-" for c in name).strip("-")
    while "--" in s:
        s = s.replace("--", "-")
    return s or f"ws-{uuid4().hex[:8]}"


@dataclass
class WorkspaceProvisionResult:
    inventory: CompanyInventory
    preview: dict[str, Any]
    workspace_ids: list[str] = field(default_factory=list)
    workspaces_out: list[dict[str, Any]] = field(default_factory=list)
    demo_defaults_injected: bool = False


def extract_inventory(raw: str) -> CompanyInventory:
    """Stage 1: deterministic KG → inventory (no agent synthesis)."""
    return build_inventory_from_kg(raw)


def provision_workspaces_from_inventory(
    session: Session,
    inv: CompanyInventory,
    *,
    inject_demo_defaults: bool = False,
) -> WorkspaceProvisionResult:
    """Stage 2: upsert workspaces + scopes from inventory.

    ``inject_demo_defaults=False`` (preferred for new production-oriented paths):
    only KG-derived scopes are written.

    ``inject_demo_defaults=True`` (V1 API compatibility): may inject configured
    smoke GitHub repo, ``primary`` calendar, and ``GMAIL_USER`` when the KG
    lacks those resources and the connector appears available.
    """
    ensure_company(session, "default")
    if inv.company_name:
        ensure_company(session, "default", inv.company_name)

    preview = parse_preview_from_inventory(inv)
    workspace_ids: list[str] = []
    workspaces_out: list[dict[str, Any]] = []
    demo_injected = False

    products = list(inv.products) or (["default"] if inv.resources else [])
    for product in products:
        ws_id = f"ws-{slug_name(product)}"
        repos = [
            r.name
            for r in inv.resources
            if r.kind == "repo" and (r.owner_product in (None, product))
        ]
        if inject_demo_defaults and not repos and "github" in inv.availability.available:
            owner = (settings.smoke_github_owner or "").strip()
            repo = (settings.smoke_github_repo or "").strip()
            if owner and repo:
                repos = [f"{owner}/{repo}"]
                demo_injected = True
                preview.setdefault("warnings", []).append(
                    f"No repos in KG for {product}; added configured smoke repo to scope "
                    "(legacy demo compatibility; not organizational truth)"
                )
        jira = [
            r.name
            for r in inv.resources
            if r.kind == "jira_project" and (r.owner_product in (None, product))
        ]
        cals = [
            r.name
            for r in inv.resources
            if r.kind == "calendar" and (r.owner_product in (None, product))
        ]
        if inject_demo_defaults and not cals and "calendar" in inv.availability.available:
            cals = ["primary"]
            demo_injected = True
            preview.setdefault("warnings", []).append(
                f"No calendars in KG for {product}; injected primary "
                "(legacy demo compatibility)"
            )
        emails = [
            r.name
            for r in inv.resources
            if r.kind == "email_group" and (r.owner_product in (None, product))
        ]
        if (
            inject_demo_defaults
            and not emails
            and "gmail" in inv.availability.available
            and settings.gmail_user
        ):
            emails = [settings.gmail_user]
            demo_injected = True
            preview.setdefault("warnings", []).append(
                f"No email groups in KG for {product}; injected GMAIL_USER "
                "(legacy demo compatibility)"
            )

        existing = session.get(WorkspaceRow, ws_id)
        if existing:
            existing.repo_scope = repos
            existing.jira_scope = jira
            existing.calendar_scope = cals
            existing.comms_scope = emails
            existing.name = product
            existing.product = product
            row = existing
        else:
            row = WorkspaceRow(
                id=ws_id,
                company_id="default",
                name=product,
                product=product,
                description=f"Workspace for {product}",
                repo_scope=repos,
                jira_scope=jira,
                calendar_scope=cals,
                comms_scope=emails,
                metadata_json={
                    "from_kg": True,
                    "demo_defaults_injected": demo_injected and inject_demo_defaults,
                },
                created_at=datetime.now(timezone.utc),
            )
            session.add(row)
        session.flush()
        seed_workspace_policies(session, ws_id)
        workspace_ids.append(ws_id)
        workspaces_out.append(workspace_to_api(row))

    return WorkspaceProvisionResult(
        inventory=inv,
        preview=preview,
        workspace_ids=workspace_ids,
        workspaces_out=workspaces_out,
        demo_defaults_injected=demo_injected,
    )


def persist_context_document(
    session: Session,
    *,
    raw: str,
    source: str,
    name: str | None,
    preview: dict[str, Any],
    workspace_ids: list[str],
) -> ContextDocumentRow:
    doc = ContextDocumentRow(
        id=f"ctx-{uuid4().hex[:12]}",
        company_id="default",
        name=name or ("uploaded-context.json" if source == "upload" else "pasted-context.txt"),
        source=source,
        raw=raw,
        parse_preview=preview,
        workspace_ids=workspace_ids,
        parsed_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
    )
    session.add(doc)
    session.flush()
    return doc


def persist_agents_from_audit(
    session: Session,
    *,
    audit: Any,
    doc: ContextDocumentRow,
    workspace_ids: list[str],
) -> int:
    """Persist audited agent proposals with stable V1 ids (re-ingest upsert)."""
    agents_created = 0
    for p in audit.accepted:
        ws_ids: list[str] = []
        if p.workspace_product:
            ws_ids = [f"ws-{slug_name(p.workspace_product)}"]
        elif p.role == "ValidationAgent":
            ws_ids = list(workspace_ids)

        agent_id = f"agt-{slug_name(p.role)}-{slug_name(p.workspace_product or 'company')}"
        existing_agent = session.get(AgentRow, agent_id)
        origin = {
            "contextDocumentId": doc.id,
            "contextDocumentName": doc.name,
            "rationale": p.rationale,
            "kgPaths": p.origin_paths,
            "signals": p.origin_signals,
            "synthesizedAt": synthesized_at(),
            "synthesisMode": SynthesisMode.LEGACY_CATALOG.value,
        }
        specs = {
            "runtime": "openai-agents",
            "modelHint": "gpt-4.1-mini",
            "maxConcurrency": 2,
            "timeoutSec": 300,
            "memoryKeys": [],
            "inputSchema": ["job_type", "requested_action"],
            "outputSchema": ["evidence", "status"],
            "leastPrivilegeNote": "Tools limited to tool_scope; unsupported agents have none.",
        }
        if existing_agent:
            existing_agent.name = p.name
            existing_agent.role = p.role
            existing_agent.mission = p.mission
            existing_agent.description = p.mission
            existing_agent.tool_scope = p.tool_scope
            existing_agent.workspace_ids = ws_ids
            existing_agent.status = p.status
            existing_agent.activation = p.activation
            existing_agent.system_key = p.system_key
            existing_agent.origin = origin
            existing_agent.specs = specs
            agent_row = existing_agent
        else:
            agent_row = AgentRow(
                id=agent_id,
                name=p.name,
                role=p.role,
                description=p.mission,
                mission=p.mission,
                tool_scope=p.tool_scope,
                workspace_ids=ws_ids,
                status=p.status,
                activation=p.activation,
                system_key=p.system_key,
                origin=origin,
                specs=specs,
                created_at=datetime.now(timezone.utc),
            )
            session.add(agent_row)
            agents_created += 1
        session.flush()

        for g in session.scalars(
            sa_select(AgentGuardrailRow).where(
                AgentGuardrailRow.agent_id == agent_row.id,
                AgentGuardrailRow.source == "synthesized",
            )
        ).all():
            session.delete(g)
        session.flush()
        for gr in p.default_guardrails:
            session.add(
                AgentGuardrailRow(
                    agent_id=agent_row.id,
                    tool=gr["tool"],
                    mode=gr.get("mode", "allow"),
                    label=gr.get("label", gr["tool"]),
                    rationale=p.rationale,
                    source="synthesized",
                    created_at=datetime.now(timezone.utc),
                )
            )
    session.flush()
    return agents_created


def run_legacy_catalog_synthesis(
    inventory: CompanyInventory,
    synthesizer: AgentSynthesisStrategy | None = None,
) -> Any:
    """Explicit legacy path — catalog propose + audit. Never used by V2 brain stubs."""
    synth = synthesizer or LegacyCatalogAgentSynthesizer()
    if synth.mode is not SynthesisMode.LEGACY_CATALOG:
        raise ValueError(
            f"run_legacy_catalog_synthesis requires LEGACY_CATALOG mode, got {synth.mode}"
        )
    return synth.propose_and_audit(inventory)
