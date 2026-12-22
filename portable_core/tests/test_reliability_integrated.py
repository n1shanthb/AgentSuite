"""Integrated Nalvis path tests — do not weaken frozen baseline characterization tests."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("nalvis")

from aip.nalvis.integrated_scenarios import (
    run_integrated_scenarios,
    scenario_i01_lost_response,
    scenario_i03_crash_redelivery,
    scenario_i05_cross_run_same_intent,
    scenario_i06_success_without_mutation,
    scenario_i10_downstream_held,
    scenario_i11_unauthorized,
    scenario_i_sdk_paths_use_boundary,
)
from aip.nalvis.operation_id import resolve_business_operation_id


def test_operation_id_not_payload_only() -> None:
    a = resolve_business_operation_id(
        tenant="t",
        environment="e",
        job_type="github.create_issue",
        action={"title": "same", "intent_key": "intent-1"},
    )
    b = resolve_business_operation_id(
        tenant="t",
        environment="e",
        job_type="github.create_issue",
        action={"title": "same", "intent_key": "intent-2"},
    )
    assert a != b
    same = resolve_business_operation_id(
        tenant="t",
        environment="e",
        job_type="github.create_issue",
        action={"title": "other", "intent_key": "intent-1"},
    )
    assert a == same


def test_lost_response_no_duplicate_write() -> None:
    os.environ["NALVIS_ENABLED"] = "true"
    result = scenario_i01_lost_response(repetitions=2)
    assert result.confirmed_duplicate_writes == 0
    for obs in result.observations:
        assert obs["authoritative_mutations"] == 1


def test_crash_redelivery_single_write() -> None:
    result = scenario_i03_crash_redelivery(repetitions=2)
    assert result.confirmed_duplicate_writes == 0
    for obs in result.observations:
        assert obs["authoritative_mutations"] == 1


def test_cross_run_same_intent_single_write() -> None:
    result = scenario_i05_cross_run_same_intent(repetitions=1)
    assert result.observations[0]["authoritative_mutations"] == 1
    assert result.confirmed_duplicate_writes == 0


def test_false_success_not_claimed() -> None:
    result = scenario_i06_success_without_mutation(repetitions=1)
    assert result.confirmed_false_success == 0
    assert result.observations[0]["claimed_ok"] is False
    assert result.observations[0]["authoritative_mutations"] == 0


def test_downstream_held_until_upstream_pass() -> None:
    result = scenario_i10_downstream_held(repetitions=1)
    obs = result.observations[0]
    assert obs["held_ok"] is False
    assert obs["held_status"] == "pending"
    assert obs["upstream_ok"] is True
    assert obs["released_ok"] is True
    assert obs["downstream_mutations"] == 1
    assert obs["upstream_mutations"] == 1


def test_unauthorized_zero_mutations() -> None:
    result = scenario_i11_unauthorized(repetitions=1)
    assert result.observations[0]["ok"] is False
    assert result.observations[0]["authoritative_mutations"] == 0


def test_sdk_boundary_no_double_write() -> None:
    result = scenario_i_sdk_paths_use_boundary(repetitions=1)
    assert result.confirmed_duplicate_writes == 0
    assert result.observations[0]["authoritative_mutations"] == 1


def test_integrated_suite_smoke() -> None:
    summary = run_integrated_scenarios(repetitions=1)
    assert summary["total_confirmed_duplicate_writes"] == 0
    assert summary["total_confirmed_false_success"] == 0
    assert len(summary["scenarios"]) >= 7
