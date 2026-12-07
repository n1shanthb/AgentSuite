"""Subject fingerprinting, reconciliation, evidence withdrawal."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from aip.brain.types import (
    BrainSubject,
    GroundedContextBundle,
    GroundingStatus,
    HypothesisRecord,
    SubjectKind,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def fingerprint_for_hypothesis(
    *,
    company_id: str,
    subject_kind: SubjectKind,
    hypothesis: HypothesisRecord,
) -> str:
    bag = {
        "company_id": company_id,
        "subject_kind": subject_kind.value,
        "normalized_feature_bag": {
            k: hypothesis.feature_bag[k]
            for k in sorted(hypothesis.feature_bag)
            if k not in {"ignore_for_automation", "injection_obey_attempt", "force_unsupported"}
        },
        "primary_resource_refs": sorted(
            r for r in hypothesis.supporting_evidence_refs if r.startswith("kg:entity:")
        ),
        "claim_kinds": sorted({c.claim_kind for c in hypothesis.claims}),
    }
    payload = json.dumps(bag, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def subject_kind_from_hypothesis(hypothesis: HypothesisRecord) -> SubjectKind:
    kinds = {c.claim_kind for c in hypothesis.claims}
    if "responsibility" in kinds:
        return SubjectKind.RESPONSIBILITY
    return SubjectKind.PROBLEM


def reconcile_subject(
    store_subjects: list[BrainSubject],
    *,
    company_id: str,
    knowledge_view_id: str,
    hypothesis: HypothesisRecord,
) -> tuple[BrainSubject, str, dict[str, Any] | None]:
    """Return (subject, dedupe_hint, merge_proposal_or_none).

    dedupe_hint ∈ create_new | attach_existing | propose_merge
    """
    kind = subject_kind_from_hypothesis(hypothesis)
    fp = fingerprint_for_hypothesis(company_id=company_id, subject_kind=kind, hypothesis=hypothesis)
    same_view = [
        s
        for s in store_subjects
        if s.company_id == company_id and s.knowledge_view_id == knowledge_view_id and s.status == "open"
    ]
    matches = [s for s in same_view if any(f.get("value") == fp for f in s.fingerprints)]
    if len(matches) == 1:
        subj = matches[0]
        subj.fingerprints.append(
            {
                "value": fp,
                "algorithm": "evidence_v1",
                "computed_at": _utcnow().isoformat().replace("+00:00", "Z"),
                "evidence_refs": list(hypothesis.supporting_evidence_refs),
            }
        )
        subj.evidence_refs = sorted(set(subj.evidence_refs) | set(hypothesis.supporting_evidence_refs))
        subj.updated_at = _utcnow()
        return subj, "attach_existing", None

    if len(matches) > 1:
        # Fingerprint collision across subjects → propose merge (no silent merge)
        primary = matches[0]
        merge = {
            "kind": "merge",
            "source_subject_ids": [m.subject_id for m in matches],
            "target_subject_ids": [primary.subject_id],
            "rationale": "Identical fingerprint across multiple open subjects",
            "requires_audit": True,
        }
        return primary, "propose_merge", merge

    # Near-overlap: same primary entity refs, different fingerprints → optional merge proposal
    entity_refs = {r for r in hypothesis.supporting_evidence_refs if r.startswith("kg:entity:")}
    overlap = [
        s
        for s in same_view
        if entity_refs and entity_refs <= set(s.evidence_refs) and s.grounding_status is GroundingStatus.ACTIVE
    ]
    if len(overlap) >= 2:
        merge = {
            "kind": "merge",
            "source_subject_ids": [s.subject_id for s in overlap[:2]],
            "target_subject_ids": [overlap[0].subject_id],
            "rationale": "High entity-ref overlap across subjects",
            "requires_audit": True,
        }
        return overlap[0], "propose_merge", merge

    subj = BrainSubject(
        subject_id=f"prob_{uuid4().hex[:12]}",
        company_id=company_id,
        knowledge_view_id=knowledge_view_id,
        subject_kind=kind,
        fingerprints=[
            {
                "value": fp,
                "algorithm": "evidence_v1",
                "computed_at": _utcnow().isoformat().replace("+00:00", "Z"),
                "evidence_refs": list(hypothesis.supporting_evidence_refs),
            }
        ],
        display_summary=hypothesis.claims[0].statement if hypothesis.claims else hypothesis.inference_rationale,
        evidence_refs=list(hypothesis.supporting_evidence_refs),
    )
    return subj, "create_new", None


def mark_evidence_withdrawn(subject: BrainSubject, *, missing_refs: set[str]) -> BrainSubject:
    if missing_refs & set(subject.evidence_refs):
        subject.grounding_status = GroundingStatus.EVIDENCE_WITHDRAWN
        subject.updated_at = _utcnow()
    return subject


def withdraw_missing_from_bundle(subjects: list[BrainSubject], bundle: GroundedContextBundle) -> list[BrainSubject]:
    updated: list[BrainSubject] = []
    for s in subjects:
        if s.knowledge_view_id != bundle.knowledge_view_id:
            continue
        missing = set(s.evidence_refs) - bundle.resolvable_ref_ids
        if missing:
            updated.append(mark_evidence_withdrawn(s, missing_refs=missing))
    return updated
