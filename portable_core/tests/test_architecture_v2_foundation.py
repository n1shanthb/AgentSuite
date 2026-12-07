"""Phase 0 — architecture boundary tests (legacy isolation)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from aip.architecture.ingest_stages import (
    extract_inventory,
    provision_workspaces_from_inventory,
    run_legacy_catalog_synthesis,
)
from aip.architecture.synthesis import (
    FutureOrganizationalBrainSynthesizer,
    LegacyCatalogAgentSynthesizer,
    SynthesisMode,
    get_synthesis_strategy,
)
from aip.evidence.contracts import EXECUTABLE_SYSTEMS
from aip.kg.inventory import CompanyInventory, ConnectorAvailability, InventoryResource
from aip.kg.synthesizer import SPECIALIZATION_CATALOG
from aip.orchestration import get_workflows


SAMPLE_KG = {
    "company": "Acme",
    "products": [
        {
            "name": "Analytics",
            "repos": ["n1shanthb/analytics-resume"],
            "jira": ["ENG"],
            "calendars": ["primary"],
            "email_groups": ["user@example.com"],
            "systems": ["slack", "github", "gmail"],
        }
    ],
    "systems": ["notion", "aws"],
}


def test_legacy_synthesizer_still_stamps_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "aip.kg.inventory.probe_connector_availability",
        lambda: ConnectorAvailability(available={"github", "gmail", "calendar"}, details={}),
    )
    monkeypatch.setattr("aip.kg.synthesizer.llm_configured", lambda: False)
    inv = extract_inventory(json.dumps(SAMPLE_KG))
    audit = run_legacy_catalog_synthesis(inv)
    roles = {p.role for p in audit.accepted}
    assert "GitHubIssueManagerAgent" in roles or "GitHubPRReviewerAgent" in roles
    for p in audit.accepted:
        if p.status == "unsupported":
            assert p.tool_scope == []
            assert p.activation == "blocked_missing_connector"


def test_future_brain_does_not_call_catalog() -> None:
    inv = CompanyInventory(
        company_name="x",
        products=["x"],
        availability=ConnectorAvailability(available={"github"}, details={}),
        resources=[],
    )
    brain = FutureOrganizationalBrainSynthesizer()
    with pytest.raises(NotImplementedError, match="Organizational Brain"):
        brain.propose_and_audit(inv)
    # Catalog still exists for legacy but was not used as fallback
    assert len(SPECIALIZATION_CATALOG) >= 1


def test_get_synthesis_strategy_no_silent_catalog_for_future() -> None:
    strat = get_synthesis_strategy(SynthesisMode.FUTURE_BRAIN)
    assert strat.mode is SynthesisMode.FUTURE_BRAIN
    with pytest.raises(NotImplementedError):
        strat.propose(
            CompanyInventory(
                company_name="",
                products=[],
                availability=ConnectorAvailability(available=set(), details={}),
                resources=[],
            )
        )


def test_provision_workspaces_without_demo_injection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "aip.kg.inventory.probe_connector_availability",
        lambda: ConnectorAvailability(
            available={"github", "gmail", "calendar"},
            details={},
        ),
    )
    monkeypatch.setattr("aip.architecture.ingest_stages.settings.smoke_github_owner", "smoke-owner")
    monkeypatch.setattr("aip.architecture.ingest_stages.settings.smoke_github_repo", "smoke-repo")
    monkeypatch.setattr("aip.architecture.ingest_stages.settings.gmail_user", "demo@example.com")
    monkeypatch.setattr("aip.architecture.ingest_stages.seed_workspace_policies", lambda *_a, **_k: None)
    monkeypatch.setattr("aip.architecture.ingest_stages.ensure_company", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "aip.architecture.ingest_stages.workspace_to_api",
        lambda row: {"id": getattr(row, "id", "ws"), "name": getattr(row, "name", "")},
    )

    raw = {
        "company": "NoScopeCo",
        "products": [{"name": "EmptyProduct", "systems": ["github", "gmail", "calendar"]}],
    }
    inv = extract_inventory(json.dumps(raw))

    session = MagicMock()
    session.get.return_value = None

    added: list[object] = []
    session.add.side_effect = lambda row: added.append(row)

    result = provision_workspaces_from_inventory(session, inv, inject_demo_defaults=False)
    assert result.demo_defaults_injected is False
    assert added, "expected a workspace row"
    ws = added[0]
    assert ws.repo_scope == []
    assert "demo@example.com" not in (ws.comms_scope or [])
    assert "primary" not in (ws.calendar_scope or [])
    assert "smoke-owner/smoke-repo" not in (ws.repo_scope or [])


def test_provision_workspaces_legacy_demo_injection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "aip.kg.inventory.probe_connector_availability",
        lambda: ConnectorAvailability(
            available={"github", "gmail", "calendar"},
            details={},
        ),
    )
    monkeypatch.setattr("aip.architecture.ingest_stages.settings.smoke_github_owner", "smoke-owner")
    monkeypatch.setattr("aip.architecture.ingest_stages.settings.smoke_github_repo", "smoke-repo")
    monkeypatch.setattr("aip.architecture.ingest_stages.settings.gmail_user", "demo@example.com")
    monkeypatch.setattr("aip.architecture.ingest_stages.seed_workspace_policies", lambda *_a, **_k: None)
    monkeypatch.setattr("aip.architecture.ingest_stages.ensure_company", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "aip.architecture.ingest_stages.workspace_to_api",
        lambda row: {"id": getattr(row, "id", "ws"), "name": getattr(row, "name", "")},
    )

    raw = {
        "company": "DemoCo",
        "products": [{"name": "EmptyProduct", "systems": ["github", "gmail", "calendar"]}],
    }
    inv = extract_inventory(json.dumps(raw))
    session = MagicMock()
    session.get.return_value = None
    added: list[object] = []
    session.add.side_effect = lambda row: added.append(row)

    result = provision_workspaces_from_inventory(session, inv, inject_demo_defaults=True)
    assert result.demo_defaults_injected is True
    ws = added[0]
    assert "smoke-owner/smoke-repo" in ws.repo_scope
    assert "primary" in ws.calendar_scope
    assert "demo@example.com" in ws.comms_scope


def test_unsupported_connector_not_executable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aip.kg.synthesizer.llm_configured", lambda: False)
    inv = CompanyInventory(
        company_name="c",
        products=["c"],
        availability=ConnectorAvailability(available={"github"}, details={}),
        resources=[
            InventoryResource(kind="product", name="c", owner_product="c", evidence_path="$.p"),
            InventoryResource(kind="system", name="slack", owner_product="c", evidence_path="$.s"),
            InventoryResource(
                kind="repo",
                name="acme/app",
                owner_product="c",
                evidence_path="$.r",
            ),
        ],
    )
    audit = LegacyCatalogAgentSynthesizer().propose_and_audit(inv)
    slack = [p for p in audit.accepted if p.system_key == "slack"]
    assert slack
    assert all(p.tool_scope == [] for p in slack)
    assert "slack" not in EXECUTABLE_SYSTEMS


def test_stable_agent_id_shape_unchanged() -> None:
    from aip.architecture.ingest_stages import slug_name

    assert slug_name("GitHubPRReviewerAgent") == "githubprrevieweragent"
    agent_id = f"agt-{slug_name('GitHubPRReviewerAgent')}-{slug_name('Analytics')}"
    assert agent_id == "agt-githubprrevieweragent-analytics"


def test_temporal_workflows_still_registered() -> None:
    names = {getattr(w, "__name__", str(w)) for w in get_workflows()}
    # Workflow classes registered
    assert "CompanyRunWorkflow" in names or any("CompanyRun" in n for n in names)
    assert "ProductRunWorkflow" in names or any("ProductRun" in n for n in names)


def test_ingest_context_future_brain_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "aip.kg.inventory.probe_connector_availability",
        lambda: ConnectorAvailability(available={"github"}, details={}),
    )
    monkeypatch.setattr("aip.architecture.ingest_stages.seed_workspace_policies", lambda *_a, **_k: None)
    monkeypatch.setattr("aip.architecture.ingest_stages.ensure_company", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "aip.architecture.ingest_stages.workspace_to_api",
        lambda row: {"id": getattr(row, "id", "ws"), "name": getattr(row, "name", "")},
    )
    monkeypatch.setattr(
        "aip.architecture.ingest_stages.context_to_api",
        lambda doc: {"id": getattr(doc, "id", "ctx")},
    )
    from aip.kg.persist import ingest_context

    session = MagicMock()
    session.get.return_value = None
    session.add = MagicMock()
    session.flush = MagicMock()
    session.scalars = MagicMock(return_value=MagicMock(all=lambda: []))

    with pytest.raises(NotImplementedError, match="Organizational Brain"):
        ingest_context(
            session,
            raw=json.dumps(SAMPLE_KG),
            synthesis_mode=SynthesisMode.FUTURE_BRAIN,
            inject_demo_defaults=False,
        )


def test_legacy_catalog_path_rejects_future_strategy() -> None:
    inv = CompanyInventory(
        company_name="",
        products=[],
        availability=ConnectorAvailability(available=set(), details={}),
        resources=[],
    )
    with pytest.raises(ValueError, match="LEGACY_CATALOG"):
        run_legacy_catalog_synthesis(inv, FutureOrganizationalBrainSynthesizer())
