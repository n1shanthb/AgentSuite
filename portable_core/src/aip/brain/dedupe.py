"""Read-only reuse registry — sets dedupe.action only (never top-level decision)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RegistryAgent:
    agent_id: str
    revision_id: str
    provides_intents: list[str] = field(default_factory=list)
    covering_subject_ids: list[str] = field(default_factory=list)
    definition_status: str = "active"


@dataclass
class ReadOnlyAgentRegistry:
    agents: list[RegistryAgent] = field(default_factory=list)

    def find_covering(self, subject_id: str, intents: list[str] | None = None) -> RegistryAgent | None:
        intents = intents or []
        for ag in self.agents:
            if ag.definition_status != "active":
                continue
            if subject_id in ag.covering_subject_ids:
                return ag
            if intents and set(intents) <= set(ag.provides_intents):
                return ag
        return None


def choose_dedupe_action(
    *,
    registry: ReadOnlyAgentRegistry,
    subject_id: str,
    create_or_attach: str,
    intents: list[str] | None = None,
) -> tuple[str, RegistryAgent | None]:
    """Return (dedupe.action, matched_agent)."""
    covered = registry.find_covering(subject_id, intents)
    if covered is not None:
        return "suppress_duplicate", covered
    if create_or_attach == "attach_existing":
        # Re-discovered subject; no covering agent yet
        return "revise_existing", None
    if create_or_attach == "propose_merge":
        return "propose_merge", None
    return "create_new", None
