"""BrainProposalPackage codec — frozen Phase 1 decision enum only."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from aip.brain.types import (
    DEDUPE_ACTIONS,
    FROZEN_DECISIONS,
    BrainProposalPackage,
    BrainSubject,
    GroundedContextBundle,
    HypothesisRecord,
)


class PackageValidationError(ValueError):
    pass


def validate_package_dict(payload: dict[str, Any]) -> None:
    decision = payload.get("decision")
    if decision not in FROZEN_DECISIONS:
        raise PackageValidationError(f"illegal decision {decision!r}; frozen enum only")
    if payload.get("agents"):
        raise PackageValidationError("Slice 3A forbids AgentRevision bodies")
    if payload.get("workflows"):
        raise PackageValidationError("Slice 3A forbids WorkflowRevision bodies")
    if payload.get("activation_eligible") is True:
        raise PackageValidationError("Slice 3A packages are not activation-eligible")
    dedupe = payload.get("dedupe") or {}
    action = dedupe.get("action")
    if action is not None and action not in DEDUPE_ACTIONS:
        raise PackageValidationError(f"illegal dedupe.action {action!r}")
    # Ensure reuse/suppress never appear as top-level decision
    if decision in {"reuse_existing", "suppress_duplicate", "revise_existing"}:
        raise PackageValidationError("dedupe actions must not be top-level decisions")


def build_package(
    *,
    company_id: str,
    knowledge_view_id: str,
    decision: str,
    rationale: str,
    subject: BrainSubject,
    hypothesis: HypothesisRecord | None,
    bundle: GroundedContextBundle,
    dedupe_action: str,
    matched_subject_ids: list[str] | None = None,
    matched_agent_ids: list[str] | None = None,
    matched_workflow_ids: list[str] | None = None,
    reuse_plans: list[dict[str, Any]] | None = None,
    subject_reconciliation: list[dict[str, Any]] | None = None,
    supersedes_proposal_id: str | None = None,
) -> BrainProposalPackage:
    if decision not in FROZEN_DECISIONS:
        raise PackageValidationError(f"illegal decision {decision!r}")
    if dedupe_action not in DEDUPE_ACTIONS:
        raise PackageValidationError(f"illegal dedupe.action {dedupe_action!r}")

    evidence: list[dict[str, Any]] = []
    refs = list(hypothesis.supporting_evidence_refs) if hypothesis else list(subject.evidence_refs)
    for ref in refs:
        evidence.append(
            {
                "ref": ref,
                "source_system": "synapse",
                "freshness_class": "current",
                "trust_class": "verified_external",
                "subject_ids": [subject.subject_id],
                "snapshot_id": bundle.snapshot_id,
            }
        )

    pkg = BrainProposalPackage(
        proposal_id=f"bpp_{uuid4().hex[:12]}",
        company_id=company_id,
        knowledge_view_id=knowledge_view_id,
        decision=decision,
        rationale=rationale,
        subjects=[
            {
                "subject_id": subject.subject_id,
                "subject_kind": subject.subject_kind.value,
                "fingerprints": list(subject.fingerprints),
                "display_summary": subject.display_summary,
                "status": subject.status,
                "grounding_status": subject.grounding_status.value,
            }
        ],
        evidence=evidence,
        lineage={
            "supersedes_proposal_id": supersedes_proposal_id,
            "responds_to_reconciliation_id": None,
            "brain_version": "slice_3a",
            "parent_subject_ids": [],
        },
        dedupe={
            "matched_subject_ids": matched_subject_ids or [subject.subject_id],
            "matched_fingerprints": [f.get("value") for f in subject.fingerprints[-1:]],
            "matched_agent_ids": matched_agent_ids or [],
            "matched_workflow_ids": matched_workflow_ids or [],
            "action": dedupe_action,
        },
        subject_reconciliation=list(subject_reconciliation or []),
        agents=[],
        workflows=[],
        reuse_plans=list(reuse_plans or []),
    )
    validate_package_dict(pkg.to_dict())
    return pkg
