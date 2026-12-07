"""Temporal BrainJobWorkflow — durable outer loop; work in activities.

This module must only import Temporal SDK symbols so the workflow sandbox
does not pull KnowledgeAccess / pathlib config.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy


_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=3,
)


@workflow.defn(name="BrainJobWorkflow")
class BrainJobWorkflow:
    @workflow.run
    async def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        # Single activity keeps workflow history small; LLM lives inside activity.
        return await workflow.execute_activity(
            "run_brain_job_activity",
            payload,
            start_to_close_timeout=timedelta(minutes=5),
            retry_policy=_RETRY,
        )


@workflow.defn(name="BrainJobWorkflowShortTimeout")
class BrainJobWorkflowShortTimeout:
    """Disposable short-timeout workflow for Temporal retry verification only."""

    @workflow.run
    async def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await workflow.execute_activity(
            "run_brain_job_activity",
            payload,
            start_to_close_timeout=timedelta(seconds=2),
            retry_policy=RetryPolicy(
                initial_interval=timedelta(milliseconds=200),
                maximum_attempts=2,
                backoff_coefficient=1.0,
            ),
        )
