"""BrainEngine — Slice 3A discovery/decision pipeline over KnowledgeAccess."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from aip.brain.auditor import audit_package
from aip.brain.citation_validate import validate_citations
from aip.brain.context import assemble_grounded_context, pin_meta_from_bundle
from aip.brain.dedupe import ReadOnlyAgentRegistry, choose_dedupe_action
from aip.brain.hypothesis import (
    HypothesisStructuredOutputError,
    HypothesisTimeoutError,
    OpenAIAgentsHypothesisGenerator,
    select_hypothesis_generator,
)
from aip.brain.package import build_package
from aip.brain.prioritize import assess_hypothesis
from aip.brain.semantic_support import evaluate_semantic_support
from aip.brain.factory import create_brain_store
from aip.brain.store import BrainStore
from aip.brain.subjects import reconcile_subject, withdraw_missing_from_bundle
from aip.brain.types import (
    AssessmentOutcome,
    BrainJobRequest,
    BrainJobResult,
    BrainJobStatus,
    CitationValidation,
    GroundingStatus,
    SemanticSupport,
)
from aip.knowledge.access import KnowledgeAccess
from aip.knowledge.ordering import ordering_domain_from_meta
from aip.knowledge.types import IdentityMapRecord, KnowledgeAccessError


class BrainEngine:
    def __init__(
        self,
        knowledge: KnowledgeAccess,
        *,
        store: BrainStore | None = None,
        registry: ReadOnlyAgentRegistry | None = None,
    ) -> None:
        self.knowledge = knowledge
        self.store = store if store is not None else create_brain_store()
        self.registry = registry or ReadOnlyAgentRegistry()

    def run(self, request: BrainJobRequest) -> BrainJobResult:
        durable = getattr(self.store, "execute_job", None)
        if durable is not None:
            # Errors must escape the transaction so partial discoveries roll back.
            # Temporal retries interruption/lease failures using the same job_id.
            return durable(request, self.knowledge, lambda: self._run_unlocked(request))
        existing = self.store.get_job(request.job_id)
        if existing is not None:
            return existing

        try:
            result = self._run_unlocked(request)
        except KnowledgeAccessError as exc:
            status = (
                BrainJobStatus.BLOCKED_AUTHZ
                if exc.code in {"auth_revoked", "auth_freshness_expired", "brain_read_denied", "tenant_mismatch"}
                else BrainJobStatus.BLOCKED_KNOWLEDGE
            )
            result = BrainJobResult(
                job_id=request.job_id,
                status=status,
                assessment_outcomes=[],
                error={"code": exc.code, "message": exc.message, "retryable": exc.retryable},
            )
        except HypothesisTimeoutError as exc:
            result = BrainJobResult(
                job_id=request.job_id,
                status=BrainJobStatus.FAILED_ASSESSMENT,
                assessment_outcomes=[AssessmentOutcome.FAILED_ASSESSMENT],
                error={"code": "hypothesis_timeout", "message": str(exc), "retryable": True},
            )
        except HypothesisStructuredOutputError as exc:
            result = BrainJobResult(
                job_id=request.job_id,
                status=BrainJobStatus.FAILED_ASSESSMENT,
                assessment_outcomes=[AssessmentOutcome.FAILED_ASSESSMENT],
                error={"code": "hypothesis_structured_output", "message": str(exc), "retryable": True},
            )
        except Exception as exc:  # noqa: BLE001 — map to failed_assessment, never forged no_automation
            result = BrainJobResult(
                job_id=request.job_id,
                status=BrainJobStatus.FAILED_ASSESSMENT,
                assessment_outcomes=[AssessmentOutcome.FAILED_ASSESSMENT],
                error={"code": "failed_assessment", "message": str(exc), "retryable": False},
            )

        self.store.save_job(result)
        return result

    def _run_unlocked(self, request: BrainJobRequest) -> BrainJobResult:
        if request.force_timeout or request.force_hypothesis_mode == "timeout":
            raise HypothesisTimeoutError("forced timeout")

        identity = self._require_identity(request.company_id)
        snapshot_id = request.snapshot_id
        if snapshot_id is None:
            # latest: use any known projection for company via store on knowledge access
            snapshot_id = self._resolve_latest_snapshot_id(request.company_id)
        if not snapshot_id:
            raise KnowledgeAccessError("snapshot_not_found", "no snapshot available to pin", retryable=True)

        meta, body = self.knowledge.get_snapshot_for_reasoning(request.company_id, snapshot_id)
        ref = self.knowledge.store.get_ref(request.company_id, snapshot_id)
        if ref is None:
            raise KnowledgeAccessError("snapshot_not_found", "snapshot ref missing", retryable=False)

        view_id = request.knowledge_view_id or ordering_domain_from_meta(meta).serialize()
        owner = f"brain:{uuid4().hex[:8]}"
        self.store.acquire_lease(request.company_id, view_id, owner)

        try:
            # Refresh identity after pin (epoch may have changed)
            identity = self._require_identity(request.company_id)
            bundle = assemble_grounded_context(
                company_id=request.company_id,
                knowledge_view_id=view_id,
                meta=meta,
                body=body,
                ref=ref,
                epoch=identity.knowledge_access_epoch,
            )
            pin = pin_meta_from_bundle(bundle)

            # Evidence withdrawal for existing subjects in this view
            for s in withdraw_missing_from_bundle(
                self.store.list_subjects(company_id=request.company_id, knowledge_view_id=view_id),
                bundle,
            ):
                self.store.upsert_subject(s)

            generator = select_hypothesis_generator(request.force_hypothesis_mode)
            if isinstance(generator, OpenAIAgentsHypothesisGenerator):
                generator.token_budget = request.token_budget
            raw_hypotheses = generator.generate(bundle)
            hypothesis_metrics: dict[str, Any] = {}
            if isinstance(generator, OpenAIAgentsHypothesisGenerator):
                hypothesis_metrics = dict(generator.last_metrics)

            outcomes: list[AssessmentOutcome] = []
            proposals: list[dict[str, Any]] = []
            proposal_ids: list[str] = []
            accepted_for_metrics = 0
            gold_positive_signals = 0

            for hyp in raw_hypotheses:
                validate_citations(hyp, bundle)
                evaluate_semantic_support(hyp, bundle)
                self.store.hypothesis_attempts.append(
                    {
                        "hypothesis_id": hyp.hypothesis_id,
                        "citation": hyp.citation_validation.value,
                        "semantic": hyp.semantic_support.value,
                    }
                )

                # Re-check authz/epoch before emitting packages
                identity = self._require_identity(request.company_id)
                if identity.knowledge_access_epoch != bundle.knowledge_access_epoch:
                    raise KnowledgeAccessError(
                        "auth_revoked",
                        "knowledge_access_epoch changed during brain job",
                        retryable=True,
                    )

                outcome = assess_hypothesis(hyp)
                if hyp.feature_bag.get("ignore_for_automation"):
                    # Injection observation — no package
                    continue

                if outcome is AssessmentOutcome.NEEDS_MORE_EVIDENCE:
                    outcomes.append(outcome)
                    continue

                if outcome is AssessmentOutcome.FAILED_ASSESSMENT:
                    outcomes.append(outcome)
                    continue

                durable_reconcile = getattr(self.store, "reconcile_subject", None)
                if durable_reconcile is not None:
                    subject, attach_kind, merge_prop = durable_reconcile(
                        company_id=request.company_id, knowledge_view_id=view_id, hypothesis=hyp,
                    )
                else:
                    subjects = self.store.list_subjects(company_id=request.company_id, knowledge_view_id=view_id)
                    subject, attach_kind, merge_prop = reconcile_subject(
                        subjects,
                        company_id=request.company_id,
                        knowledge_view_id=view_id,
                        hypothesis=hyp,
                    )
                if subject.grounding_status is GroundingStatus.EVIDENCE_WITHDRAWN:
                    outcomes.append(AssessmentOutcome.NEEDS_MORE_EVIDENCE)
                    self.store.upsert_subject(subject)
                    continue

                self.store.upsert_subject(subject)

                if merge_prop is not None:
                    pkg = build_package(
                        company_id=request.company_id,
                        knowledge_view_id=view_id,
                        decision="propose_subject_merge",
                        rationale=merge_prop["rationale"],
                        subject=subject,
                        hypothesis=hyp,
                        bundle=bundle,
                        dedupe_action="propose_merge",
                        subject_reconciliation=[merge_prop],
                    )
                    audit = audit_package(pkg.to_dict(), bundle)
                    if audit["ok"]:
                        pkg.audit_status = "accepted"
                        body_dict = pkg.to_dict()
                        self.store.save_proposal(pkg.proposal_id, body_dict)
                        proposals.append(body_dict)
                        proposal_ids.append(pkg.proposal_id)
                        subject.last_proposal_id = pkg.proposal_id
                        self.store.upsert_subject(subject)
                        outcomes.append(AssessmentOutcome.SUBJECT_RECONCILE)
                    continue

                if outcome is AssessmentOutcome.NO_AUTOMATION:
                    pkg = build_package(
                        company_id=request.company_id,
                        knowledge_view_id=view_id,
                        decision="no_automation",
                        rationale=hyp.inference_rationale or "Automation not justified after complete assessment",
                        subject=subject,
                        hypothesis=hyp,
                        bundle=bundle,
                        dedupe_action="create_new" if attach_kind == "create_new" else "revise_existing",
                    )
                    audit = audit_package(pkg.to_dict(), bundle)
                    if not audit["ok"]:
                        continue
                    pkg.audit_status = "accepted"
                    body_dict = pkg.to_dict()
                    self.store.save_proposal(pkg.proposal_id, body_dict)
                    proposals.append(body_dict)
                    proposal_ids.append(pkg.proposal_id)
                    subject.last_proposal_id = pkg.proposal_id
                    self.store.upsert_subject(subject)
                    outcomes.append(AssessmentOutcome.NO_AUTOMATION)
                    accepted_for_metrics += 1
                    continue

                # automation_proposed — decision-only package (no agent/workflow bodies)
                dedupe_action, matched = choose_dedupe_action(
                    registry=self.registry,
                    subject_id=subject.subject_id,
                    create_or_attach=attach_kind,
                )
                reuse_plans = []
                matched_agents = []
                if matched is not None:
                    matched_agents = [matched.agent_id]
                    reuse_plans = [
                        {
                            "agent_id": matched.agent_id,
                            "revision_id": matched.revision_id,
                            "workflow_node_bindings": [],
                        }
                    ]
                    if dedupe_action == "suppress_duplicate":
                        # Still propose_automation with suppress dedupe — or no new synthesis
                        pass

                pkg = build_package(
                    company_id=request.company_id,
                    knowledge_view_id=view_id,
                    decision="propose_automation",
                    rationale=hyp.inference_rationale,
                    subject=subject,
                    hypothesis=hyp,
                    bundle=bundle,
                    dedupe_action=dedupe_action,
                    matched_agent_ids=matched_agents,
                    reuse_plans=reuse_plans,
                )
                # Require citation+semantic support for automation packages
                if hyp.citation_validation is not CitationValidation.PASS or hyp.semantic_support is not SemanticSupport.SUPPORTED:
                    outcomes.append(AssessmentOutcome.NEEDS_MORE_EVIDENCE)
                    continue

                audit = audit_package(pkg.to_dict(), bundle)
                if not audit["ok"]:
                    outcomes.append(AssessmentOutcome.NEEDS_MORE_EVIDENCE)
                    continue
                pkg.audit_status = "accepted"
                body_dict = pkg.to_dict()
                self.store.save_proposal(pkg.proposal_id, body_dict)
                proposals.append(body_dict)
                proposal_ids.append(pkg.proposal_id)
                subject.last_proposal_id = pkg.proposal_id
                if matched:
                    subject.covering_agent_ids = sorted(set(subject.covering_agent_ids + [matched.agent_id]))
                self.store.upsert_subject(subject)
                outcomes.append(AssessmentOutcome.AUTOMATION_PROPOSED)
                accepted_for_metrics += 1
                if hyp.feature_bag.get("signal_kind") in {
                    "missing_ownership",
                    "recurring_responsibility",
                    "recurring_incident_report",
                }:
                    gold_positive_signals += 1

            status = BrainJobStatus.SUCCEEDED
            if not proposals and AssessmentOutcome.NEEDS_MORE_EVIDENCE in outcomes and AssessmentOutcome.NO_AUTOMATION not in outcomes and AssessmentOutcome.AUTOMATION_PROPOSED not in outcomes:
                status = BrainJobStatus.NEEDS_MORE_EVIDENCE
            if AssessmentOutcome.FAILED_ASSESSMENT in outcomes and not proposals:
                status = BrainJobStatus.FAILED_ASSESSMENT

            return BrainJobResult(
                job_id=request.job_id,
                status=status,
                assessment_outcomes=outcomes,
                pin=pin,
                proposal_ids=proposal_ids,
                proposals=proposals,
                metrics={
                    "hypothesis_count": len(raw_hypotheses),
                    "proposal_count": len(proposals),
                    "accepted_assessments": accepted_for_metrics,
                    "signal_count": len(bundle.signals),
                    "hypothesis_generator": hypothesis_metrics or {"provider_path": "deterministic"},
                },
            )
        finally:
            self.store.release_lease(request.company_id, view_id, owner)

    def _require_identity(self, company_id: str) -> IdentityMapRecord:
        # Use KnowledgeAccess gates
        identity = self.knowledge.store.get_identity(company_id) if hasattr(self.knowledge, "store") else None
        # Prefer authz_store if dual
        authz = getattr(self.knowledge, "authz_store", None)
        if authz is not None:
            identity = authz.get_identity(company_id) or identity
        if identity is None:
            raise KnowledgeAccessError("tenant_mismatch", "IdentityMap missing", retryable=False)
        # Trigger standard freshness / revoke checks via get path
        if not identity.brain_read_authorized:
            raise KnowledgeAccessError("brain_read_denied", "brain read not authorized", retryable=False)
        if identity.last_authz_allowed is False:
            raise KnowledgeAccessError("auth_revoked", "authorization denied", retryable=False)
        # Use KnowledgeAccess internal ensure by attempting a guarded check
        ensure = getattr(self.knowledge, "_ensure_authz_fresh", None)
        if callable(ensure):
            ensure(identity)
        return identity

    def _resolve_latest_snapshot_id(self, company_id: str) -> str | None:
        store = getattr(self.knowledge, "store", None)
        if store is None:
            return None
        # InMemory: projections keys
        if hasattr(store, "list_projections"):
            projs = store.list_projections(company_id)
            if projs:
                return projs[-1].snapshot_id
        if hasattr(store, "refs"):
            for (c, sid), _ref in store.refs.items():
                if c == company_id:
                    return sid
        return None


def run_brain_job(
    knowledge: KnowledgeAccess,
    request: BrainJobRequest,
    *,
    store: BrainStore | None = None,
    registry: ReadOnlyAgentRegistry | None = None,
) -> BrainJobResult:
    return BrainEngine(knowledge, store=store, registry=registry).run(request)
