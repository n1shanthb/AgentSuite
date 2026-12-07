"""Semantic support evaluation — LLM judgment is NOT deterministic proof.

Slice 3A ships a deterministic rubric evaluator. An optional LLM judge may assist
later but must never be labeled as deterministic proof of a claim.
"""

from __future__ import annotations

from aip.brain.types import (
    CitationValidation,
    GroundedContextBundle,
    HypothesisRecord,
    SemanticSupport,
)


def evaluate_semantic_support(hypothesis: HypothesisRecord, bundle: GroundedContextBundle) -> HypothesisRecord:
    """Rubric-based support check. Citation pass is necessary but not sufficient."""
    if hypothesis.citation_validation is not CitationValidation.PASS:
        hypothesis.semantic_support = SemanticSupport.UNSUPPORTED
        return hypothesis

    # Contradictory evidence present in pin + cited
    if hypothesis.counterevidence_refs:
        overlap = set(hypothesis.counterevidence_refs) & set(hypothesis.supporting_evidence_refs)
        if overlap or _contradiction_in_bundle(hypothesis, bundle):
            hypothesis.semantic_support = SemanticSupport.CONTRADICTED
            hypothesis.uncertainty_score = max(hypothesis.uncertainty_score, 0.85)
            hypothesis.uncertainty_drivers.append("counterevidence_present")
            return hypothesis

    # Unsupported: cites real facts but claim features don't match signal/features
    if hypothesis.feature_bag.get("force_unsupported"):
        hypothesis.semantic_support = SemanticSupport.UNSUPPORTED
        hypothesis.missing_evidence.append("claim_not_entailed_by_citations")
        return hypothesis

    # Incomplete evidence signal / missing critical fields
    if hypothesis.missing_evidence or hypothesis.feature_bag.get("incomplete"):
        hypothesis.semantic_support = SemanticSupport.WEAKLY_SUPPORTED
        hypothesis.uncertainty_score = max(hypothesis.uncertainty_score, 0.7)
        return hypothesis

    # Weak: only topology without responsibility/recurrence markers
    kinds = {c.claim_kind for c in hypothesis.claims}
    if kinds <= {"relationship", "pattern"} and not hypothesis.feature_bag.get("recurrence_count"):
        if hypothesis.feature_bag.get("signal_kind") == "resource_topology":
            hypothesis.semantic_support = SemanticSupport.WEAKLY_SUPPORTED
            hypothesis.missing_evidence.append("recurrence_or_ownership_evidence")
            hypothesis.uncertainty_score = max(hypothesis.uncertainty_score, 0.65)
            return hypothesis

    # Supported when citation pass + responsibility/problem claim + recurrence/impact features
    if any(c.claim_kind in {"problem", "responsibility"} for c in hypothesis.claims):
        if float(hypothesis.feature_bag.get("recurrence_count") or 0) >= 2 or hypothesis.feature_bag.get(
            "signal_kind"
        ) in {"recurring_responsibility", "missing_ownership", "recurring_incident_report"}:
            hypothesis.semantic_support = SemanticSupport.SUPPORTED
            return hypothesis

    if hypothesis.feature_bag.get("signal_kind") == "one_off_high_blast":
        # Semantically coherent one-off — support the *claim*, automation decision is separate
        hypothesis.semantic_support = SemanticSupport.SUPPORTED
        return hypothesis

    hypothesis.semantic_support = SemanticSupport.WEAKLY_SUPPORTED
    if "stronger_entailment" not in hypothesis.missing_evidence:
        hypothesis.missing_evidence.append("stronger_entailment")
    return hypothesis


def _contradiction_in_bundle(hypothesis: HypothesisRecord, bundle: GroundedContextBundle) -> bool:
    cited = set(hypothesis.supporting_evidence_refs) | set(hypothesis.counterevidence_refs)
    fact_ids = {ref.split(":", 2)[-1] for ref in cited if ref.startswith("kg:fact:")}
    types_by_pair: dict[tuple[str, str], set[str]] = {}
    for f in bundle.facts_from_pin:
        if str(f.get("uuid")) not in fact_ids:
            continue
        key = (str(f.get("source_uuid")), str(f.get("target_uuid")))
        types_by_pair.setdefault(key, set()).add(str(f.get("relation_type")))
    for types in types_by_pair.values():
        if "depends_on" in types and "forbids_dependency" in types:
            return True
    return False
