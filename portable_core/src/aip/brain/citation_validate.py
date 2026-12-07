"""Deterministic citation validation — necessary grounding, not semantic proof."""

from __future__ import annotations

from aip.brain.types import CitationValidation, GroundedContextBundle, HypothesisRecord


def validate_citations(hypothesis: HypothesisRecord, bundle: GroundedContextBundle) -> HypothesisRecord:
    """Every supporting/counterevidence ref must resolve in the authorized pin/view."""
    missing: list[str] = []
    for ref in hypothesis.supporting_evidence_refs + hypothesis.counterevidence_refs:
        if ref not in bundle.resolvable_ref_ids:
            missing.append(ref)
    if missing or not hypothesis.supporting_evidence_refs:
        hypothesis.citation_validation = CitationValidation.FAIL
        for m in missing:
            tag = f"unresolvable_ref:{m}"
            if tag not in hypothesis.missing_evidence:
                hypothesis.missing_evidence.append(tag)
        if not hypothesis.supporting_evidence_refs and "supporting_evidence_required" not in hypothesis.missing_evidence:
            hypothesis.missing_evidence.append("supporting_evidence_required")
    else:
        hypothesis.citation_validation = CitationValidation.PASS
    return hypothesis
