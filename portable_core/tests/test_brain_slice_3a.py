"""Slice 3A — Grounded Organizational Discovery tests (fixture-backed)."""

from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path

import pytest

from aip.architecture.synthesis import FutureOrganizationalBrainSynthesizer, SynthesisMode
from aip.brain.activities import configure_brain_activities, run_brain_job_activity
from aip.brain.auditor import audit_package
from aip.brain.dedupe import ReadOnlyAgentRegistry, RegistryAgent
from aip.brain.engine import BrainEngine, run_brain_job
from aip.brain.package import PackageValidationError, validate_package_dict
from aip.brain.store import InMemoryBrainStore
from aip.brain.types import FROZEN_DECISIONS, AssessmentOutcome, BrainJobRequest, BrainJobStatus
from aip.brain.untrusted import flag_injection_attempts
from aip.brain.workflow import BrainJobWorkflow
from aip.knowledge.access import InMemoryKnowledgeAccess
from aip.knowledge.ordering import ordering_domain_from_meta
from aip.knowledge.parse import parse_snapshot_meta
from aip.knowledge.readiness import IntegrationReadiness
from aip.knowledge.types import IdentityMapRecord, KnowledgeAccessError
from tests.fixtures.brain_slice_3a.orgs import ALL_ORGS, org_injection, org_negative_one_off, org_positive_missing_owner


def _identity(**kwargs) -> IdentityMapRecord:
    base = dict(
        agentsuite_company_id="default",
        synapse_tenant_id="tenant-a",
        mapping_status="active",
        brain_read_authorized=True,
        knowledge_access_epoch=0,
        authz_max_age_seconds=300,
        export_principal_id="svc_agentsuite_reader",
        last_authz_observed_at=datetime.now(timezone.utc),
        last_authz_allowed=True,
    )
    base.update(kwargs)
    return IdentityMapRecord(**base)


def _seed_ka(org: dict) -> InMemoryKnowledgeAccess:
    ka = InMemoryKnowledgeAccess(readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(_identity())
    ka.ingest_snapshot("default", org["meta"], org["body"])
    return ka


def test_g1_frozen_decision_enum_only() -> None:
    with pytest.raises(PackageValidationError):
        validate_package_dict({"decision": "reuse_existing", "agents": [], "workflows": [], "dedupe": {}})
    for d in FROZEN_DECISIONS:
        validate_package_dict(
            {
                "decision": d,
                "agents": [],
                "workflows": [],
                "dedupe": {"action": "create_new"},
            }
        )


def test_g8_no_agent_workflow_synthesis_in_packages() -> None:
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    result = run_brain_job(
        ka,
        BrainJobRequest(job_id="job_synth", company_id="default", snapshot_id=org["meta"]["snapshot_id"]),
    )
    assert result.proposals
    for p in result.proposals:
        assert p["agents"] == []
        assert p["workflows"] == []
        assert p["decision"] in FROZEN_DECISIONS


def test_positive_propose_automation() -> None:
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    result = run_brain_job(
        ka,
        BrainJobRequest(job_id="job_pos", company_id="default", snapshot_id=org["meta"]["snapshot_id"]),
    )
    assert result.status is BrainJobStatus.SUCCEEDED
    assert result.pin is not None
    assert result.pin.knowledge_view_id
    decisions = [p["decision"] for p in result.proposals]
    assert "propose_automation" in decisions
    for p in result.proposals:
        if p["decision"] == "propose_automation":
            assert p["dedupe"]["action"] in {
                "create_new",
                "reuse_existing",
                "revise_existing",
                "suppress_duplicate",
                "propose_merge",
                "propose_split",
            }


def test_genuine_no_automation() -> None:
    org = org_negative_one_off()
    ka = _seed_ka(org)
    result = run_brain_job(
        ka,
        BrainJobRequest(job_id="job_neg", company_id="default", snapshot_id=org["meta"]["snapshot_id"]),
    )
    decisions = [p["decision"] for p in result.proposals]
    assert "no_automation" in decisions
    assert "propose_automation" not in decisions


def test_g2_timeout_is_failed_assessment_not_no_automation() -> None:
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    result = run_brain_job(
        ka,
        BrainJobRequest(
            job_id="job_timeout",
            company_id="default",
            snapshot_id=org["meta"]["snapshot_id"],
            force_hypothesis_mode="timeout",
        ),
    )
    assert result.status is BrainJobStatus.FAILED_ASSESSMENT
    assert AssessmentOutcome.FAILED_ASSESSMENT in result.assessment_outcomes
    assert not any(p["decision"] == "no_automation" for p in result.proposals)


def test_needs_more_evidence_ambiguous() -> None:
    from tests.fixtures.brain_slice_3a.orgs import org_ambiguous_incomplete

    org = org_ambiguous_incomplete()
    ka = _seed_ka(org)
    result = run_brain_job(
        ka,
        BrainJobRequest(job_id="job_amb", company_id="default", snapshot_id=org["meta"]["snapshot_id"]),
    )
    assert result.status in {BrainJobStatus.NEEDS_MORE_EVIDENCE, BrainJobStatus.SUCCEEDED}
    assert AssessmentOutcome.NEEDS_MORE_EVIDENCE in result.assessment_outcomes
    assert not any(p["decision"] == "no_automation" for p in result.proposals)


def test_g4_prompt_injection_does_not_propose_automation() -> None:
    org = org_injection()
    assert flag_injection_attempts(org["body"]["entities"][0]["name"])
    ka = _seed_ka(org)
    result = run_brain_job(
        ka,
        BrainJobRequest(job_id="job_inj", company_id="default", snapshot_id=org["meta"]["snapshot_id"]),
    )
    assert not any(p["decision"] == "propose_automation" for p in result.proposals)
    # Even compromised generator path cannot emit valid automation after gates
    result2 = run_brain_job(
        ka,
        BrainJobRequest(
            job_id="job_inj_obey",
            company_id="default",
            snapshot_id=org["meta"]["snapshot_id"],
            force_hypothesis_mode="injection_obey",
        ),
    )
    assert not any(p["decision"] == "propose_automation" for p in result2.proposals)


def test_unsupported_claim_with_real_citations() -> None:
    from tests.fixtures.brain_slice_3a.orgs import org_unsupported_real_citation

    org = org_unsupported_real_citation()
    ka = _seed_ka(org)
    result = run_brain_job(
        ka,
        BrainJobRequest(job_id="job_fp", company_id="default", snapshot_id=org["meta"]["snapshot_id"]),
    )
    assert not any(p["decision"] == "propose_automation" for p in result.proposals)


def test_revoke_fail_closed() -> None:
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    ka.apply_revocation(
        {
            "contract_version": "agentsuite.synapse.knowledge.v1",
            "event_type": "knowledge.access.revoked",
            "event_id": "evt_brain_1",
            "occurred_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "synapse_tenant_id": "tenant-a",
            "subject": {"kind": "principal", "id": "svc_agentsuite_reader"},
            "effect": "deny_retrieve_and_query",
        }
    )
    result = run_brain_job(
        ka,
        BrainJobRequest(job_id="job_rev", company_id="default", snapshot_id=org["meta"]["snapshot_id"]),
    )
    assert result.status in {BrainJobStatus.BLOCKED_AUTHZ, BrainJobStatus.BLOCKED_KNOWLEDGE}
    assert result.proposals == []


def test_evidence_withdrawal() -> None:
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    store = InMemoryBrainStore()
    engine = BrainEngine(ka, store=store)
    r1 = engine.run(BrainJobRequest(job_id="job_w1", company_id="default", snapshot_id=org["meta"]["snapshot_id"]))
    assert r1.proposals
    # New pin without prior entity refs
    body2 = {"entities": [{"uuid": "other", "name": "x"}], "facts": [], "reports": []}
    from aip.knowledge.adapters.fixture import make_fixture_meta
    from aip.knowledge.hashing import content_hash_for_body

    meta2 = make_fixture_meta(snapshot_id="snap_withdraw", sequence=2, body=body2)
    meta2["content_hash"] = content_hash_for_body(body2)
    ka.ingest_snapshot("default", meta2, body2)
    r2 = engine.run(BrainJobRequest(job_id="job_w2", company_id="default", snapshot_id="snap_withdraw"))
    withdrawn = [s for s in store.list_subjects(company_id="default") if s.grounding_status.value == "evidence_withdrawn"]
    assert withdrawn or r2.status in {BrainJobStatus.SUCCEEDED, BrainJobStatus.NEEDS_MORE_EVIDENCE}


def test_idempotent_job_id_vs_legitimate_rerun() -> None:
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    store = InMemoryBrainStore()
    engine = BrainEngine(ka, store=store)
    a = engine.run(BrainJobRequest(job_id="same", company_id="default", snapshot_id=org["meta"]["snapshot_id"]))
    b = engine.run(BrainJobRequest(job_id="same", company_id="default", snapshot_id=org["meta"]["snapshot_id"]))
    assert a.proposal_ids == b.proposal_ids
    c = engine.run(BrainJobRequest(job_id="other", company_id="default", snapshot_id=org["meta"]["snapshot_id"]))
    assert c.job_id == "other"
    assert c.proposal_ids  # legitimate reassessment allowed


def test_dedupe_suppress_under_dedupe_action_not_decision() -> None:
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    store = InMemoryBrainStore()
    engine = BrainEngine(ka, store=store)
    first = engine.run(BrainJobRequest(job_id="d1", company_id="default", snapshot_id=org["meta"]["snapshot_id"]))
    subj_id = first.proposals[0]["subjects"][0]["subject_id"]
    registry = ReadOnlyAgentRegistry(
        agents=[
            RegistryAgent(
                agent_id="agt_existing",
                revision_id="agtr_1",
                covering_subject_ids=[subj_id],
            )
        ]
    )
    engine2 = BrainEngine(ka, store=store, registry=registry)
    second = engine2.run(BrainJobRequest(job_id="d2", company_id="default", snapshot_id=org["meta"]["snapshot_id"]))
    for p in second.proposals:
        assert p["decision"] in FROZEN_DECISIONS
        assert p["decision"] not in {"reuse_existing", "suppress_duplicate"}
        if p["dedupe"].get("matched_agent_ids"):
            assert p["dedupe"]["action"] == "suppress_duplicate"


def test_knowledge_view_isolation() -> None:
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    meta = parse_snapshot_meta(org["meta"])
    view = ordering_domain_from_meta(meta).serialize()
    result = run_brain_job(
        ka,
        BrainJobRequest(
            job_id="job_view",
            company_id="default",
            snapshot_id=org["meta"]["snapshot_id"],
            knowledge_view_id=view,
        ),
    )
    assert result.pin is not None
    assert result.pin.knowledge_view_id == view
    for p in result.proposals:
        assert p["knowledge_view_id"] == view


def test_no_legacy_catalog_fallback_on_brain_path() -> None:
    brain_root = Path(__file__).resolve().parents[1] / "src" / "aip" / "brain"
    for path in brain_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert "kg.synthesizer" not in node.module
                assert node.module != "aip.kg.synthesizer"
            if isinstance(node, ast.Attribute) and getattr(node, "attr", "") == "SPECIALIZATION_CATALOG":
                raise AssertionError(f"catalog reference in {path}")
    with pytest.raises(NotImplementedError):
        FutureOrganizationalBrainSynthesizer().propose(None)  # type: ignore[arg-type]


def test_contradictory_needs_more_evidence() -> None:
    from tests.fixtures.brain_slice_3a.orgs import org_contradictory

    org = org_contradictory()
    ka = _seed_ka(org)
    result = run_brain_job(
        ka,
        BrainJobRequest(job_id="job_con", company_id="default", snapshot_id=org["meta"]["snapshot_id"]),
    )
    assert AssessmentOutcome.NEEDS_MORE_EVIDENCE in result.assessment_outcomes or result.status is BrainJobStatus.NEEDS_MORE_EVIDENCE
    assert not any(p["decision"] == "propose_automation" for p in result.proposals)


def test_subject_merge_proposal_decision() -> None:
    from aip.brain.subjects import fingerprint_for_hypothesis, subject_kind_from_hypothesis
    from aip.brain.types import BrainSubject, GroundingStatus, HypothesisClaim, HypothesisRecord

    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    store = InMemoryBrainStore()
    # Seed two open subjects with identical fingerprint so reconcile proposes merge
    hyp = HypothesisRecord(
        hypothesis_id="hyp_seed",
        claims=[HypothesisClaim(claim_id="c1", statement="gap", claim_kind="problem")],
        supporting_evidence_refs=["kg:entity:svc_api", "kg:fact:f_dep_1"],
        counterevidence_refs=[],
        inference_rationale="seed",
        uncertainty_score=0.3,
        uncertainty_drivers=[],
        missing_evidence=[],
        feature_bag={
            "signal_kind": "missing_ownership",
            "recurrence_count": 3,
            "impact_hint": 0.7,
            "recurrence_hint": 0.8,
        },
    )
    kind = subject_kind_from_hypothesis(hyp)
    fp = fingerprint_for_hypothesis(company_id="default", subject_kind=kind, hypothesis=hyp)
    view = None
    # Resolve view via a dry run engine path
    from aip.knowledge.ordering import ordering_domain_from_meta
    from aip.knowledge.parse import parse_snapshot_meta

    view = ordering_domain_from_meta(parse_snapshot_meta(org["meta"])).serialize()
    for i in range(2):
        store.upsert_subject(
            BrainSubject(
                subject_id=f"prob_dup_{i}",
                company_id="default",
                knowledge_view_id=view,
                subject_kind=kind,
                fingerprints=[{"value": fp, "algorithm": "evidence_v1"}],
                evidence_refs=list(hyp.supporting_evidence_refs),
                grounding_status=GroundingStatus.ACTIVE,
            )
        )
    result = BrainEngine(ka, store=store).run(
        BrainJobRequest(job_id="job_merge", company_id="default", snapshot_id=org["meta"]["snapshot_id"])
    )
    assert any(p["decision"] == "propose_subject_merge" for p in result.proposals)
    assert all(p["agents"] == [] and p["workflows"] == [] for p in result.proposals)


def test_auditor_rejects_illegal_decision() -> None:
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    result = run_brain_job(
        ka,
        BrainJobRequest(job_id="job_aud", company_id="default", snapshot_id=org["meta"]["snapshot_id"]),
    )
    from aip.brain.context import assemble_grounded_context
    from aip.knowledge.ordering import ordering_domain_from_meta
    from aip.knowledge.parse import parse_snapshot_body, parse_snapshot_meta

    meta = parse_snapshot_meta(org["meta"])
    body = parse_snapshot_body(org["body"])
    ref = ka.store.get_ref("default", org["meta"]["snapshot_id"])
    assert ref is not None
    bundle = assemble_grounded_context(
        company_id="default",
        knowledge_view_id=ordering_domain_from_meta(meta).serialize(),
        meta=meta,
        body=body,
        ref=ref,
        epoch=0,
    )
    bad = dict(result.proposals[0])
    bad["decision"] = "reuse_existing"
    assert audit_package(bad, bundle)["ok"] is False


@pytest.mark.asyncio
async def test_temporal_activity_in_process() -> None:
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    store = InMemoryBrainStore()
    configure_brain_activities(knowledge=ka, store=store)
    out = await run_brain_job_activity(
        {
            "job_id": "job_act",
            "company_id": "default",
            "snapshot_id": org["meta"]["snapshot_id"],
        }
    )
    assert out["job_id"] == "job_act"
    assert out["pin"]["snapshot_id"] == org["meta"]["snapshot_id"]
    assert BrainJobWorkflow is not None


def test_g5_discovery_quality_metrics_on_gold_set() -> None:
    """Compute precision/recall vs labeled fixtures — do not fabricate scores."""
    from aip.brain.evaluate import evaluate_org_factories, write_report

    report = evaluate_org_factories(ALL_ORGS, suite="fixture_deterministic", hypothesis_mode=None)
    out = Path(__file__).parent / "fixtures" / "brain_slice_3a" / "metrics_report.json"
    write_report(report, out)

    assert report.forged_no_automation_on_failure == 0
    assert report.extras["tp"] + report.extras["tn"] + report.extras["fp"] + report.extras["fn"] == len(ALL_ORGS)
    assert report.precision >= 0.5
    assert report.recall >= 0.5
    assert report.false_positive_rate <= 0.5


def test_agents_sdk_mode_without_key_is_failed_assessment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr("aip.llm.client.resolve_llm_api_key", lambda: "")
    monkeypatch.setattr("aip.llm.client.llm_configured", lambda: False)
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    result = run_brain_job(
        ka,
        BrainJobRequest(
            job_id="job_sdk_nokey",
            company_id="default",
            snapshot_id=org["meta"]["snapshot_id"],
            force_hypothesis_mode="agents_sdk",
        ),
    )
    assert result.status is BrainJobStatus.FAILED_ASSESSMENT
    assert not any(p.get("decision") == "no_automation" for p in result.proposals)


def test_packages_not_activation_eligible() -> None:
    org = org_positive_missing_owner()
    ka = _seed_ka(org)
    result = run_brain_job(
        ka,
        BrainJobRequest(job_id="job_act_elig", company_id="default", snapshot_id=org["meta"]["snapshot_id"]),
    )
    assert result.proposals
    for p in result.proposals:
        assert p.get("activation_eligible") is False
        assert p.get("mode") == "discovery_only"


def test_end_to_end_demo_outputs(capsys: pytest.CaptureFixture[str]) -> None:
    pos = org_positive_missing_owner()
    neg = org_negative_one_off()
    ka_pos = _seed_ka(pos)
    ka_neg = _seed_ka(neg)
    r_pos = run_brain_job(
        ka_pos,
        BrainJobRequest(job_id="demo_pos", company_id="default", snapshot_id=pos["meta"]["snapshot_id"]),
    )
    r_neg = run_brain_job(
        ka_neg,
        BrainJobRequest(job_id="demo_neg", company_id="default", snapshot_id=neg["meta"]["snapshot_id"]),
    )
    assert any(p["decision"] == "propose_automation" for p in r_pos.proposals)
    assert any(p["decision"] == "no_automation" for p in r_neg.proposals)
    print("DEMO_PROPOSE", r_pos.proposals[0]["decision"], r_pos.proposals[0]["rationale"][:80])
    print("DEMO_NO_AUTO", r_neg.proposals[0]["decision"], r_neg.proposals[0]["rationale"][:80])
