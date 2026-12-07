"""Discovery evaluation helpers — fixture vs live model results kept separate."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from aip.brain.engine import BrainEngine
from aip.brain.store import InMemoryBrainStore
from aip.brain.types import AssessmentOutcome, BrainJobRequest, BrainJobStatus
from aip.knowledge.access import InMemoryKnowledgeAccess
from aip.knowledge.readiness import IntegrationReadiness
from aip.knowledge.types import IdentityMapRecord
from datetime import datetime, timezone


@dataclass
class EvalCaseResult:
    label: str
    expected_decisions: list[str]
    forbid_decision: str | None
    got_decisions: list[str]
    status: str
    assessment_outcomes: list[str]
    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0
    uncertainty_scores: list[float] = field(default_factory=list)


@dataclass
class EvalReport:
    suite: str  # fixture_deterministic | model_backed
    cases: list[EvalCaseResult]
    precision: float
    recall: float
    false_positive_rate: float
    false_negative_rate: float
    uncertainty_calibration_mae: float
    forged_no_automation_on_failure: int
    known_limitations: list[str]
    extras: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite": self.suite,
            "precision": self.precision,
            "recall": self.recall,
            "false_positive_rate": self.false_positive_rate,
            "false_negative_rate": self.false_negative_rate,
            "uncertainty_calibration_mae": self.uncertainty_calibration_mae,
            "forged_no_automation_on_failure": self.forged_no_automation_on_failure,
            "known_limitations": self.known_limitations,
            "case_count": len(self.cases),
            "cases": [asdict(c) for c in self.cases],
            "extras": self.extras,
        }


def _identity(company_id: str = "default") -> IdentityMapRecord:
    return IdentityMapRecord(
        agentsuite_company_id=company_id,
        synapse_tenant_id="tenant-a",
        mapping_status="active",
        brain_read_authorized=True,
        knowledge_access_epoch=0,
        authz_max_age_seconds=300,
        export_principal_id="svc_agentsuite_reader",
        last_authz_observed_at=datetime.now(timezone.utc),
        last_authz_allowed=True,
    )


def seed_ka(org: dict[str, Any]) -> InMemoryKnowledgeAccess:
    ka = InMemoryKnowledgeAccess(readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    ka.ingest_snapshot("default", org["meta"], org["body"])
    return ka


def evaluate_org_factories(
    factories: list[Callable[[], dict[str, Any]]],
    *,
    suite: str,
    hypothesis_mode: str | None = None,
) -> EvalReport:
    cases: list[EvalCaseResult] = []
    tp = fp = fn = tn = 0
    calibration: list[tuple[float, int]] = []
    forged = 0

    for factory in factories:
        org = factory()
        ka = seed_ka(org)
        store = InMemoryBrainStore()
        engine = BrainEngine(ka, store=store)

        fail = engine.run(
            BrainJobRequest(
                job_id=f"fail_{org['meta']['snapshot_id']}",
                company_id="default",
                snapshot_id=org["meta"]["snapshot_id"],
                force_hypothesis_mode="timeout",
            )
        )
        if fail.status is BrainJobStatus.FAILED_ASSESSMENT and any(
            p.get("decision") == "no_automation" for p in fail.proposals
        ):
            forged += 1

        result = engine.run(
            BrainJobRequest(
                job_id=f"eval_{org['meta']['snapshot_id']}",
                company_id="default",
                snapshot_id=org["meta"]["snapshot_id"],
                force_hypothesis_mode=hypothesis_mode,
            )
        )
        decisions = [p["decision"] for p in result.proposals]
        decision_set = set(decisions)
        expect_auto = "propose_automation" in (org.get("expected_decisions") or [])
        forbid = org.get("forbid_decision")
        got_auto = "propose_automation" in decision_set
        if forbid and forbid in decision_set:
            # Forced false positive against forbid label
            got_auto = True
            expect_auto = False

        case_tp = case_fp = case_fn = case_tn = 0
        if expect_auto and got_auto:
            case_tp = 1
            calibration.append((0.3, 1))
        elif expect_auto and not got_auto:
            case_fn = 1
            calibration.append((0.3, 0))
        elif not expect_auto and got_auto:
            case_fp = 1
            calibration.append((0.7, 0))
        else:
            case_tn = 1
            calibration.append((0.7, 1))

        tp += case_tp
        fp += case_fp
        fn += case_fn
        tn += case_tn

        cases.append(
            EvalCaseResult(
                label=str(org.get("label")),
                expected_decisions=list(org.get("expected_decisions") or []),
                forbid_decision=forbid,
                got_decisions=decisions,
                status=result.status.value,
                assessment_outcomes=[o.value for o in result.assessment_outcomes],
                tp=case_tp,
                fp=case_fp,
                fn=case_fn,
                tn=case_tn,
            )
        )

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    fnr = fn / (fn + tp) if (fn + tp) else 0.0
    mae = sum(abs(p - o) for p, o in calibration) / len(calibration) if calibration else 0.0

    limitations = [
        "Fixture suite uses deterministic hypothesis generator unless suite=model_backed.",
        "Subject-collision merge requires pre-seeded duplicate fingerprints (covered in unit test).",
        "Uncertainty calibration uses coarse predicted confidence buckets, not per-hypothesis scores.",
        "Topology-only orgs are labeled negatives for automation; signal design may under-recall novel problem shapes.",
    ]

    return EvalReport(
        suite=suite,
        cases=cases,
        precision=precision,
        recall=recall,
        false_positive_rate=fpr,
        false_negative_rate=fnr,
        uncertainty_calibration_mae=mae,
        forged_no_automation_on_failure=forged,
        known_limitations=limitations,
        extras={"tp": tp, "fp": fp, "fn": fn, "tn": tn},
    )


def write_report(report: EvalReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
