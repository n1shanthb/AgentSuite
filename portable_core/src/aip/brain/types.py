"""Slice 3A Brain types — assessment outcomes vs frozen Phase 1 package decisions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


FROZEN_DECISIONS = frozenset(
    {
        "propose_automation",
        "no_automation",
        "propose_subject_merge",
        "propose_subject_split",
    }
)

DEDUPE_ACTIONS = frozenset(
    {
        "create_new",
        "reuse_existing",
        "revise_existing",
        "suppress_duplicate",
        "propose_merge",
        "propose_split",
    }
)


class BrainJobStatus(str, Enum):
    SUCCEEDED = "succeeded"
    FAILED_ASSESSMENT = "failed_assessment"
    BLOCKED_KNOWLEDGE = "blocked_knowledge"
    BLOCKED_AUTHZ = "blocked_authz"
    BLOCKED_POLICY = "blocked_policy"
    NEEDS_MORE_EVIDENCE = "needs_more_evidence"


class AssessmentOutcome(str, Enum):
    AUTOMATION_PROPOSED = "automation_proposed"
    NO_AUTOMATION = "no_automation"
    NEEDS_MORE_EVIDENCE = "needs_more_evidence"
    SUBJECT_RECONCILE = "subject_reconcile"
    FAILED_ASSESSMENT = "failed_assessment"


class SemanticSupport(str, Enum):
    SUPPORTED = "supported"
    WEAKLY_SUPPORTED = "weakly_supported"
    UNSUPPORTED = "unsupported"
    CONTRADICTED = "contradicted"


class CitationValidation(str, Enum):
    PASS = "pass"
    FAIL = "fail"


class GroundingStatus(str, Enum):
    ACTIVE = "active"
    EVIDENCE_WITHDRAWN = "evidence_withdrawn"
    KNOWLEDGE_STALE = "knowledge_stale"


class SubjectKind(str, Enum):
    PROBLEM = "problem"
    RESPONSIBILITY = "responsibility"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class BrainJobRequest:
    job_id: str
    company_id: str
    trigger: str = "manual_request"  # initial_scan | incremental_change | periodic_reassess | manual_request
    pin_policy: str = "latest_authorized"
    snapshot_id: str | None = None
    subject_focus: list[str] | None = None
    token_budget: int = 8_000
    mode: str = "discovery_only"
    knowledge_view_id: str | None = None
    force_timeout: bool = False  # test hook → failed_assessment
    force_hypothesis_mode: str | None = None  # deterministic | timeout | injection_obey | agents_sdk


@dataclass
class PinMeta:
    snapshot_id: str
    snapshot_ref_id: str
    content_hash: str
    knowledge_access_epoch: int
    knowledge_view_id: str


@dataclass
class BrainJobResult:
    job_id: str
    status: BrainJobStatus
    assessment_outcomes: list[AssessmentOutcome] = field(default_factory=list)
    pin: PinMeta | None = None
    proposal_ids: list[str] = field(default_factory=list)
    proposals: list[dict[str, Any]] = field(default_factory=list)
    error: dict[str, Any] | None = None
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "status": self.status.value,
            "assessment_outcomes": [o.value for o in self.assessment_outcomes],
            "pin": None
            if self.pin is None
            else {
                "snapshot_id": self.pin.snapshot_id,
                "snapshot_ref_id": self.pin.snapshot_ref_id,
                "content_hash": self.pin.content_hash,
                "knowledge_access_epoch": self.pin.knowledge_access_epoch,
                "knowledge_view_id": self.pin.knowledge_view_id,
            },
            "proposal_ids": list(self.proposal_ids),
            "proposals": list(self.proposals),
            "error": self.error,
            "metrics": dict(self.metrics),
        }


@dataclass
class HypothesisClaim:
    claim_id: str
    statement: str
    claim_kind: str  # problem | responsibility | relationship | pattern


@dataclass
class HypothesisRecord:
    hypothesis_id: str
    claims: list[HypothesisClaim]
    supporting_evidence_refs: list[str]
    counterevidence_refs: list[str]
    inference_rationale: str
    uncertainty_score: float
    uncertainty_drivers: list[str]
    missing_evidence: list[str]
    citation_validation: CitationValidation = CitationValidation.FAIL
    semantic_support: SemanticSupport = SemanticSupport.UNSUPPORTED
    signal_ids: list[str] = field(default_factory=list)
    feature_bag: dict[str, Any] = field(default_factory=dict)


@dataclass
class SignalEvent:
    signal_id: str
    signal_kind: str
    signal_source: str  # synapse_pin | agentsuite_ops | derived
    evidence_refs: list[str]
    summary: str
    features: dict[str, Any] = field(default_factory=dict)
    impact_hint: float = 0.5
    recurrence_hint: float = 0.5


@dataclass
class GroundedContextBundle:
    company_id: str
    knowledge_view_id: str
    snapshot_id: str
    snapshot_ref_id: str
    content_hash: str
    knowledge_access_epoch: int
    facts_from_pin: list[dict[str, Any]]
    entities_from_pin: list[dict[str, Any]]
    reports_from_pin: list[dict[str, Any]]
    untrusted_texts: list[dict[str, str]]
    resolvable_ref_ids: set[str]
    signals: list[SignalEvent] = field(default_factory=list)
    enrichment: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class BrainSubject:
    subject_id: str
    company_id: str
    knowledge_view_id: str
    subject_kind: SubjectKind
    status: str = "open"
    grounding_status: GroundingStatus = GroundingStatus.ACTIVE
    fingerprints: list[dict[str, Any]] = field(default_factory=list)
    display_summary: str = ""
    last_proposal_id: str | None = None
    covering_agent_ids: list[str] = field(default_factory=list)
    covering_workflow_ids: list[str] = field(default_factory=list)
    evidence_refs: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=_utcnow)
    updated_at: datetime = field(default_factory=_utcnow)


@dataclass
class BrainProposalPackage:
    """Phase 1 BrainProposalPackage subset for Slice 3A (decision-only payloads)."""

    proposal_id: str
    company_id: str
    decision: str
    rationale: str
    subjects: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    lineage: dict[str, Any]
    dedupe: dict[str, Any]
    subject_reconciliation: list[dict[str, Any]] = field(default_factory=list)
    agents: list[dict[str, Any]] = field(default_factory=list)
    workflows: list[dict[str, Any]] = field(default_factory=list)
    reuse_plans: list[dict[str, Any]] = field(default_factory=list)
    knowledge_view_id: str = ""
    created_at: datetime = field(default_factory=_utcnow)
    audit_status: str = "pending"
    activation_eligible: bool = False  # Slice 3A discovery-only — never activatable

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "company_id": self.company_id,
            "knowledge_view_id": self.knowledge_view_id,
            "created_at": self.created_at.isoformat().replace("+00:00", "Z"),
            "decision": self.decision,
            "rationale": self.rationale,
            "subjects": list(self.subjects),
            "evidence": list(self.evidence),
            "lineage": dict(self.lineage),
            "dedupe": dict(self.dedupe),
            "subject_reconciliation": list(self.subject_reconciliation),
            "agents": list(self.agents),
            "workflows": list(self.workflows),
            "reuse_plans": list(self.reuse_plans),
            "audit_status": self.audit_status,
            "activation_eligible": False,
            "mode": "discovery_only",
            "reconciliation": {"mode": "none", "instructions": ""},
            "audit_expectations": {
                "require_grounded_resources": True,
                "require_known_capabilities": False,
                "allow_non_executable_capabilities": True,
                "forbid_activation": True,
            },
        }
