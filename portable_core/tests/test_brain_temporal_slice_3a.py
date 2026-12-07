"""Temporal worker/server integration for BrainJobWorkflow (disposable queue).

Requires Temporal at settings.temporal_host (docker-compose temporal).
Does not claim Postgres durability.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from temporalio.client import Client, WorkflowFailureError
from temporalio.worker import Worker

from aip.brain.activities import configure_brain_activities, run_brain_job_activity
from aip.brain.store import InMemoryBrainStore
from aip.brain.workflow import BrainJobWorkflow, BrainJobWorkflowShortTimeout
from aip.config import settings
from aip.knowledge.access import InMemoryKnowledgeAccess
from aip.knowledge.readiness import IntegrationReadiness
from aip.knowledge.types import IdentityMapRecord
from tests.fixtures.brain_slice_3a.orgs import org_positive_missing_owner


TASK_QUEUE = f"agentsuite-brain-slice3a-{uuid.uuid4().hex[:8]}"


def _seed() -> tuple[InMemoryKnowledgeAccess, InMemoryBrainStore, dict]:
    org = org_positive_missing_owner()
    ka = InMemoryKnowledgeAccess(readiness=IntegrationReadiness.FIXTURE_ONLY)
    ka.upsert_identity(
        IdentityMapRecord(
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
    )
    ka.ingest_snapshot("default", org["meta"], org["body"])
    store = InMemoryBrainStore()
    configure_brain_activities(knowledge=ka, store=store)
    return ka, store, org


@pytest_asyncio.fixture
async def temporal_client() -> Client:
    try:
        return await Client.connect(settings.temporal_host, namespace=settings.temporal_namespace)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Temporal unavailable at {settings.temporal_host}: {exc}")


@pytest.mark.asyncio
async def test_temporal_workflow_success_and_idempotent_job(temporal_client: Client) -> None:
    ka, store, org = _seed()
    snap = org["meta"]["snapshot_id"]
    job_id = f"tw_ok_{uuid.uuid4().hex[:8]}"
    queue = TASK_QUEUE + "-ok"

    async with Worker(
        temporal_client,
        task_queue=queue,
        workflows=[BrainJobWorkflow],
        activities=[run_brain_job_activity],
    ):
        r1 = await temporal_client.execute_workflow(
            BrainJobWorkflow.run,
            {
                "job_id": job_id,
                "company_id": "default",
                "snapshot_id": snap,
            },
            id=f"wf-{job_id}",
            task_queue=queue,
        )
        assert r1["status"] == "succeeded"
        assert r1["proposals"]
        assert all(p.get("activation_eligible") is False for p in r1["proposals"])
        assert all(p.get("agents") == [] and p.get("workflows") == [] for p in r1["proposals"])
        prop_ids = list(r1["proposal_ids"])

        r2 = await temporal_client.execute_workflow(
            BrainJobWorkflow.run,
            {
                "job_id": job_id,
                "company_id": "default",
                "snapshot_id": snap,
            },
            id=f"wf-{job_id}-retry",
            task_queue=queue,
        )
        assert r2["proposal_ids"] == prop_ids

        job2 = f"tw_re_{uuid.uuid4().hex[:8]}"
        r3 = await temporal_client.execute_workflow(
            BrainJobWorkflow.run,
            {
                "job_id": job2,
                "company_id": "default",
                "snapshot_id": snap,
            },
            id=f"wf-{job2}",
            task_queue=queue,
        )
        assert r3["job_id"] == job2
        assert r3["proposals"]


@pytest.mark.asyncio
async def test_temporal_activity_timeout_retries(temporal_client: Client) -> None:
    _seed()
    org = org_positive_missing_owner()
    queue = TASK_QUEUE + "-to"
    async with Worker(
        temporal_client,
        task_queue=queue,
        workflows=[BrainJobWorkflowShortTimeout],
        activities=[run_brain_job_activity],
    ):
        with pytest.raises(WorkflowFailureError):
            await temporal_client.execute_workflow(
                BrainJobWorkflowShortTimeout.run,
                {
                    "job_id": f"tw_hang_{uuid.uuid4().hex[:8]}",
                    "company_id": "default",
                    "snapshot_id": org["meta"]["snapshot_id"],
                    "force_activity_hang_seconds": 5,
                },
                id=f"wf-hang-{uuid.uuid4().hex[:8]}",
                task_queue=queue,
            )


@pytest.mark.asyncio
async def test_temporal_worker_interrupt_and_restart(temporal_client: Client) -> None:
    ka, store, org = _seed()
    snap = org["meta"]["snapshot_id"]
    job_id = f"tw_intr_{uuid.uuid4().hex[:8]}"
    queue = TASK_QUEUE + "-intr"

    worker1 = Worker(
        temporal_client,
        task_queue=queue,
        workflows=[BrainJobWorkflow],
        activities=[run_brain_job_activity],
    )
    run_task = asyncio.create_task(worker1.run())
    try:
        handle = await temporal_client.start_workflow(
            BrainJobWorkflow.run,
            {
                "job_id": job_id,
                "company_id": "default",
                "snapshot_id": snap,
                "force_activity_hang_seconds": 2.0,
            },
            id=f"wf-{job_id}",
            task_queue=queue,
        )
        await asyncio.sleep(0.4)
        run_task.cancel()
        try:
            await run_task
        except (asyncio.CancelledError, Exception):
            pass

        async with Worker(
            temporal_client,
            task_queue=queue,
            workflows=[BrainJobWorkflow],
            activities=[run_brain_job_activity],
        ):
            result = await asyncio.wait_for(handle.result(), timeout=60)
            assert result["job_id"] == job_id
            assert result["status"] in {"succeeded", "needs_more_evidence", "failed_assessment"}
            stored = store.get_job(job_id)
            assert stored is not None
            assert len(stored.proposal_ids) == len(set(stored.proposal_ids))
    finally:
        if not run_task.done():
            run_task.cancel()
            try:
                await run_task
            except (asyncio.CancelledError, Exception):
                pass


@pytest.mark.asyncio
async def test_temporal_authz_expiry_blocks(temporal_client: Client) -> None:
    ka, store, org = _seed()
    identity = ka.store.get_identity("default")
    assert identity is not None
    identity.last_authz_allowed = False
    identity.knowledge_access_epoch += 1
    ka.store.upsert_identity(identity)
    configure_brain_activities(knowledge=ka, store=store)
    queue = TASK_QUEUE + "-authz"

    async with Worker(
        temporal_client,
        task_queue=queue,
        workflows=[BrainJobWorkflow],
        activities=[run_brain_job_activity],
    ):
        out = await temporal_client.execute_workflow(
            BrainJobWorkflow.run,
            {
                "job_id": f"tw_authz_{uuid.uuid4().hex[:8]}",
                "company_id": "default",
                "snapshot_id": org["meta"]["snapshot_id"],
            },
            id=f"wf-authz-{uuid.uuid4().hex[:8]}",
            task_queue=queue,
        )
        assert out["status"] in {"blocked_authz", "blocked_knowledge"}
        assert out["proposals"] == []
