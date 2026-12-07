"""Agent synthesis strategies — Phase 0 isolation boundary.

Legacy catalog synthesis remains available for V1 product compatibility.
Future Organizational Brain synthesis is an explicit NotImplemented boundary
so new modules cannot silently fall back to SPECIALIZATION_CATALOG.
"""

from __future__ import annotations

from enum import Enum
from typing import Protocol, runtime_checkable

from aip.kg.auditor import AuditResult, audit_agent_proposals
from aip.kg.inventory import CompanyInventory
from aip.kg.synthesizer import AgentProposal, propose_agents_from_inventory


class SynthesisMode(str, Enum):
    """How ingest / callers select an agent synthesis path."""

    LEGACY_CATALOG = "legacy_catalog"
    FUTURE_BRAIN = "future_brain"


@runtime_checkable
class AgentSynthesisStrategy(Protocol):
    """Boundary for proposing + auditing agent definitions from inventory.

    Implementations must not assume one-repo-per-agent, must not treat
    workspace membership as unrestricted resource access, and must not
    invent executable tools for unavailable connectors.
    """

    mode: SynthesisMode

    def propose(self, inventory: CompanyInventory) -> list[AgentProposal]:
        """Propose agent definitions grounded in inventory (may be empty)."""

    def audit(self, inventory: CompanyInventory, proposals: list[AgentProposal]) -> AuditResult:
        """Deterministic groundedness gate over proposals."""

    def propose_and_audit(self, inventory: CompanyInventory) -> AuditResult:
        """Convenience: propose then audit."""


class LegacyCatalogAgentSynthesizer:
    """V1 compatibility: SPECIALIZATION_CATALOG inventory-gated stamping.

    **Legacy-only.** Do not import this as the canonical V2 agent-generation API.
    New architecture modules must use FutureOrganizationalBrainSynthesizer (or a
    future real brain implementation) — never silently call this class.
    """

    mode = SynthesisMode.LEGACY_CATALOG

    def propose(self, inventory: CompanyInventory) -> list[AgentProposal]:
        return propose_agents_from_inventory(inventory)

    def audit(self, inventory: CompanyInventory, proposals: list[AgentProposal]) -> AuditResult:
        return audit_agent_proposals(inventory, proposals)

    def propose_and_audit(self, inventory: CompanyInventory) -> AuditResult:
        return self.audit(inventory, self.propose(inventory))


class FutureOrganizationalBrainSynthesizer:
    """V2 boundary stub — Organizational Brain synthesis is not implemented in Phase 0.

    Calling this raises NotImplementedError so future code cannot accidentally
    fall through to catalog stamping.
    """

    mode = SynthesisMode.FUTURE_BRAIN

    def propose(self, inventory: CompanyInventory) -> list[AgentProposal]:
        raise NotImplementedError(
            "Organizational Brain agent synthesis is not implemented (Phase 0). "
            "Do not fall back to LegacyCatalogAgentSynthesizer from V2 modules. "
            "Use SynthesisMode.LEGACY_CATALOG only for explicit V1 compatibility."
        )

    def audit(self, inventory: CompanyInventory, proposals: list[AgentProposal]) -> AuditResult:
        raise NotImplementedError(
            "Organizational Brain audit path is not implemented (Phase 0)."
        )

    def propose_and_audit(self, inventory: CompanyInventory) -> AuditResult:
        raise NotImplementedError(
            "Organizational Brain propose_and_audit is not implemented (Phase 0)."
        )


def get_synthesis_strategy(mode: SynthesisMode | str) -> AgentSynthesisStrategy:
    """Resolve a synthesis strategy by mode. No implicit catalog default for unknown modes."""
    if isinstance(mode, str):
        mode = SynthesisMode(mode)
    if mode is SynthesisMode.LEGACY_CATALOG:
        return LegacyCatalogAgentSynthesizer()
    if mode is SynthesisMode.FUTURE_BRAIN:
        return FutureOrganizationalBrainSynthesizer()
    raise ValueError(f"Unknown synthesis mode: {mode!r}")
