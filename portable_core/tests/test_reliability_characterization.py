"""CI-safe reliability characterization — no credentials, no live providers."""

from __future__ import annotations

from aip.jobs.idempotency import make_idempotency_key
from aip.reliability.fault_provider import FaultInjectingProvider, FaultMode
from aip.reliability.scenarios import (
    run_all_scenarios,
    scenario_01_lost_response_after_commit,
    scenario_agents_sdk_double_write,
    scenario_05_repeated_across_runs,
    scenario_06_success_without_mutation,
)


def test_idempotency_key_includes_run_id() -> None:
    action = {"title": "same"}
    a = make_idempotency_key(
        run_id="run-1", workspace_id="ws", job_type="github.create_issue", requested_action=action
    )
    b = make_idempotency_key(
        run_id="run-2", workspace_id="ws", job_type="github.create_issue", requested_action=action
    )
    assert a != b


def test_commit_then_raise_duplicates_on_retry() -> None:
    result = scenario_01_lost_response_after_commit(repetitions=2)
    assert result.confirmed_duplicate_writes >= 2
    for obs in result.observations:
        assert obs["authoritative_mutations"] >= 2


def test_agents_sdk_fallthrough_double_write() -> None:
    result = scenario_agents_sdk_double_write(repetitions=2)
    assert result.confirmed_duplicate_writes >= 2
    for obs in result.observations:
        assert obs["execute_calls"] == 2
        assert obs["authoritative_mutations"] == 2


def test_false_success_without_mutation_fails_verify() -> None:
    result = scenario_06_success_without_mutation(repetitions=1)
    assert result.confirmed_false_success == 1
    assert result.observations[0]["verify"]["verdict"] == "FAIL"


def test_cross_run_keys_and_duplicates() -> None:
    result = scenario_05_repeated_across_runs(repetitions=1)
    assert result.observations[0]["keys_differ"] is True
    assert result.observations[0]["authoritative_mutations"] == 2


def test_auth_revoked_no_mutation() -> None:
    p = FaultInjectingProvider(mode=FaultMode.AUTH_REVOKED)
    out = p.execute_create_issue({"title": "x"})
    assert out["ok"] is False
    assert p.mutation_count() == 0


def test_run_all_scenarios_smoke() -> None:
    summary = run_all_scenarios(repetitions=1)
    assert summary["total_confirmed_duplicate_writes"] >= 1
    assert len(summary["scenarios"]) >= 12
