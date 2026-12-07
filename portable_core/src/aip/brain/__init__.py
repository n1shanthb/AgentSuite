"""Slice 3A — Organizational Brain: grounded discovery + decision-only packages.

Keep this __init__ lazy so Temporal workflow sandbox does not pull KnowledgeAccess /
config (pathlib) when loading ``aip.brain.workflow``.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "AssessmentOutcome",
    "BrainEngine",
    "BrainJobRequest",
    "BrainJobResult",
    "BrainJobStatus",
    "BrainProposalPackage",
    "FROZEN_DECISIONS",
    "HypothesisRecord",
    "run_brain_job",
]


def __getattr__(name: str) -> Any:
    if name in {
        "AssessmentOutcome",
        "BrainJobRequest",
        "BrainJobResult",
        "BrainJobStatus",
        "BrainProposalPackage",
        "FROZEN_DECISIONS",
        "HypothesisRecord",
    }:
        from aip.brain import types as _types

        return getattr(_types, name)
    if name in {"BrainEngine", "run_brain_job"}:
        from aip.brain import engine as _engine

        return getattr(_engine, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
