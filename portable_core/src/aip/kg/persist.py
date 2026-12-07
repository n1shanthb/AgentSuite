"""Persist KG ingest → workspaces + agents.

Phase 0: stages are separated in ``aip.architecture.ingest_stages``.
``ingest_context`` remains the V1 API-compatible entrypoint and **explicitly**
selects ``LegacyCatalogAgentSynthesizer`` for agent creation.

V2 modules must not call this function as the Organizational Brain path.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from aip.architecture.ingest_stages import (
    extract_inventory,
    persist_agents_from_audit,
    persist_context_document,
    provision_workspaces_from_inventory,
    run_legacy_catalog_synthesis,
)
from aip.architecture.synthesis import LegacyCatalogAgentSynthesizer, SynthesisMode
from aip.db.serializers import context_to_api


def ingest_context(
    session: Session,
    *,
    raw: str,
    source: str = "paste",
    name: str | None = None,
    inject_demo_defaults: bool = True,
    synthesis_mode: SynthesisMode | str = SynthesisMode.LEGACY_CATALOG,
) -> dict[str, Any]:
    """V1-compatible full ingest: inventory → workspaces → legacy catalog agents.

    ``synthesis_mode`` defaults to ``legacy_catalog`` for product compatibility.
    ``future_brain`` raises NotImplementedError (no silent catalog fallback).
    """
    if isinstance(synthesis_mode, str):
        synthesis_mode = SynthesisMode(synthesis_mode)

    inv = extract_inventory(raw)
    provisioned = provision_workspaces_from_inventory(
        session,
        inv,
        inject_demo_defaults=inject_demo_defaults,
    )

    doc = persist_context_document(
        session,
        raw=raw,
        source=source,
        name=name,
        preview=provisioned.preview,
        workspace_ids=provisioned.workspace_ids,
    )

    if synthesis_mode is SynthesisMode.FUTURE_BRAIN:
        # Explicit boundary: do not fall back to catalog.
        from aip.architecture.synthesis import FutureOrganizationalBrainSynthesizer

        FutureOrganizationalBrainSynthesizer().propose_and_audit(inv)

    # Explicit legacy compatibility selection (not an implicit global default for V2).
    audit = run_legacy_catalog_synthesis(inv, LegacyCatalogAgentSynthesizer())
    agents_created = persist_agents_from_audit(
        session,
        audit=audit,
        doc=doc,
        workspace_ids=provisioned.workspace_ids,
    )

    return {
        "document": context_to_api(doc),
        "workspaces": provisioned.workspaces_out,
        "agents_accepted": len(audit.accepted),
        "agents_rejected": [{"role": p.role, "reason": reason} for p, reason in audit.rejected],
        "agents_created": agents_created,
        "inventory": {
            "products": inv.products,
            "availableConnectors": sorted(inv.availability.available),
            "warnings": inv.warnings,
        },
        "synthesisMode": synthesis_mode.value,
        "demoDefaultsInjected": provisioned.demo_defaults_injected,
    }
