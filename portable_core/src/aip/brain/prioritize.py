"""Opportunity prioritization and assessment outcome selection."""

from __future__ import annotations

from aip.brain.types import (
    AssessmentOutcome,
    CitationValidation,
    HypothesisRecord,
    SemanticSupport,
)


def score_hypothesis(hypothesis: HypothesisRecord) -> float:
    impact = float(hypothesis.feature_bag.get("impact_hint") or 0.5)
    recurrence = float(hypothesis.feature_bag.get("recurrence_hint") or 0.0)
    if hypothesis.feature_bag.get("recurrence_count"):
        recurrence = max(recurrence, min(1.0, 0.2 * float(hypothesis.feature_bag["recurrence_count"])))
    risk = 0.8 if hypothesis.feature_bag.get("blast_radius") == "high" else 0.3
    feasibility = 0.7
    if hypothesis.semantic_support is SemanticSupport.WEAKLY_SUPPORTED:
        feasibility *= 0.5
    if hypothesis.semantic_support in {SemanticSupport.UNSUPPORTED, SemanticSupport.CONTRADICTED}:
        return 0.0
    return impact * max(recurrence, 0.05) * feasibility * (1.0 - 0.5 * risk)


def assess_hypothesis(hypothesis: HypothesisRecord) -> AssessmentOutcome:
    """Map validated hypothesis → assessment outcome (not always a package decision)."""
    if hypothesis.feature_bag.get("ignore_for_automation"):
        return AssessmentOutcome.NO_AUTOMATION  # observational only; caller may skip package

    if hypothesis.citation_validation is CitationValidation.FAIL:
        return AssessmentOutcome.NEEDS_MORE_EVIDENCE

    if hypothesis.semantic_support is SemanticSupport.CONTRADICTED:
        return AssessmentOutcome.NEEDS_MORE_EVIDENCE

    if hypothesis.semantic_support is SemanticSupport.UNSUPPORTED:
        return AssessmentOutcome.NEEDS_MORE_EVIDENCE

    if hypothesis.semantic_support is SemanticSupport.WEAKLY_SUPPORTED or hypothesis.missing_evidence:
        # Incomplete for consequential automation
        if hypothesis.feature_bag.get("incomplete") or hypothesis.missing_evidence:
            return AssessmentOutcome.NEEDS_MORE_EVIDENCE

    if hypothesis.feature_bag.get("prefer_no_automation"):
        return AssessmentOutcome.NO_AUTOMATION

    if hypothesis.semantic_support is SemanticSupport.SUPPORTED and score_hypothesis(hypothesis) >= 0.15:
        return AssessmentOutcome.AUTOMATION_PROPOSED

    if hypothesis.semantic_support is SemanticSupport.SUPPORTED and score_hypothesis(hypothesis) < 0.15:
        return AssessmentOutcome.NO_AUTOMATION

    return AssessmentOutcome.NEEDS_MORE_EVIDENCE
