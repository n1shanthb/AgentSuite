"""Subprocess-only worker used to prove connection-loss rollback and restart."""

import asyncio
import os
from pathlib import Path

from temporalio.client import Client
from temporalio.worker import Worker

from aip.brain.activities import configure_brain_activities, run_brain_job_activity
from aip.brain.pg_store import PostgresBrainStore
from aip.brain.workflow import BrainJobWorkflowShortTimeout
from aip.db.session import get_session_factory
from aip.knowledge.factory import create_knowledge_access


async def main():
    from aip.db.session import get_sync_dsn
    from sqlalchemy.engine import make_url

    url = make_url(get_sync_dsn())
    assert url.host in ("localhost", "127.0.0.1") and url.database.endswith(
        "_disposable"
    )
    # Shorter than the test workflow's two-second activity timeout; production's
    # default 120s lease is shorter than its five-minute activity timeout.
    store = PostgresBrainStore(get_session_factory(), lease_ttl_seconds=1)
    marker = os.getenv("BRAIN_TEST_CRASH_MARKER")
    if marker:
        save = store.save_job

        def crash(result):
            save(result)
            Path(marker).write_text(result.job_id)
            # The parent kills the process while its publication txn is uncommitted.
            import time

            time.sleep(60)

        store.save_job = crash
    configure_brain_activities(
        knowledge=create_knowledge_access(store_backend="postgres"), store=store
    )
    client = await Client.connect(os.environ["BRAIN_TEST_TEMPORAL_ADDRESS"])
    worker = Worker(
        client,
        task_queue=os.environ["BRAIN_TEST_QUEUE"],
        workflows=[BrainJobWorkflowShortTimeout],
        activities=[run_brain_job_activity],
    )
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
