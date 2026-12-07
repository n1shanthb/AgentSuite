"""V2 architecture boundaries (Phase 0 + Phase 2A KnowledgeAccess).

This package isolates legacy catalog-driven agent synthesis from future
Organizational Brain / workflow-first modules. It does **not** implement the
brain, workflow IR, or hot-install connectors.

KnowledgeAccess lives in ``aip.knowledge`` (Phase 2A). Do not route V2 knowledge
ingest through ``LegacyCatalogAgentSynthesizer``.
"""

from aip.architecture.synthesis import (
    AgentSynthesisStrategy,
    FutureOrganizationalBrainSynthesizer,
    LegacyCatalogAgentSynthesizer,
    SynthesisMode,
    get_synthesis_strategy,
)

__all__ = [
    "AgentSynthesisStrategy",
    "FutureOrganizationalBrainSynthesizer",
    "LegacyCatalogAgentSynthesizer",
    "SynthesisMode",
    "get_synthesis_strategy",
]
