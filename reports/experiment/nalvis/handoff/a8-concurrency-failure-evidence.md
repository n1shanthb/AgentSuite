# Runtime-maintainer handoff — AgentSuite a8 concurrency failure evidence

**Purpose:** Establish whether Codex-fixed Nalvis runtime concurrency defects match failures observed while integrating `nalvis_runtime-0.1.0a8` into AgentSuite.

**Integration branch:** `experiment/nalvis-integration`  
**Baseline tag (unchanged):** `agentsuite-baseline-v1`  
**Nalvis under test:** `0.1.0a8` (wheel unmodified; do not patch internals)  
**Evidence freeze:** preserve files under `reports/experiment/nalvis/` as a8 evaluation artifacts  
**a9:** upgrade path documented in `docs/experiment/NALVIS_A9_UPGRADE_PLAN.md` — do not overwrite a8 JSONs

---

## Environment versions (as observed)

| Component | Version / identity |
|-----------|-------------------|
| OS | Windows 10.0.26300 (win32) |
| Python | 3.11.9 (MSC v.1938 64-bit) |
| nalvis-runtime | **0.1.0a8** |
| psycopg | **3.3.4** |
| temporalio (SDK) | **1.36.1** |
| PostgreSQL (Docker `agentsuite-postgres`) | **16.15** |
| Temporal server image | `temporalio/auto-setup:1.27.2` (`sha256:b44cbfeb…`) |
| Docker | 29.0.1 |
| Docker Compose | v2.40.3-desktop.1 |
| Nalvis ledger DSN | `postgresql://agentsuite:agentsuite@localhost:5432/nalvis` |
| Shared Temporal | `localhost:7233` |
| AgentSuite task queue | `agentsuite-main` (untouched) |
| Nalvis task queue prefix | `nalvis-actions-v1` (scoped per tenant/env/version) |
| Postgres `default_transaction_isolation` | **read committed** |
| Postgres `max_connections` | 100 |

---

## Failure A — Concurrent `migrate()` deadlock (hard fail)

### Symptom
Four parallel publisher threads each called `open_publisher(...)` which invoked `nalvis.postgres.migrate(dsn)`. PostgreSQL raised `DeadlockDetected`.

### Concurrency level
- **4** worker threads (`ThreadPoolExecutor(max_workers=4)`)
- Same DSN / database `nalvis`
- Same tenant/environment scope target
- Scenario: `scenario_d04_parallel_same_operation` (before app-side migrate skip)

### Connection ownership
- Each thread constructed its own `PostgresRuntime` / migrate connection via `migrate(dsn)`
- No shared connection object across threads for migrate
- Contended on **schema DDL / RLS enable** locks inside Nalvis migrate

### Transaction configuration
- Host Postgres default isolation: **read committed**
- Migrate performs DDL including `ALTER TABLE … ENABLE ROW LEVEL SECURITY` (AccessExclusiveLock)

### Exact reproduction (historical / diagnostic)

```powershell
# Preconditions: agentsuite postgres+temporal up; database nalvis exists; a8 wheel installed
pip install ./vendor/nalvis/nalvis_runtime-0.1.0a8-py3-none-any.whl
$env:NALVIS_ENABLED='true'
$env:NALVIS_MODE='sandbox'
$env:NALVIS_BACKEND='postgres'

# Destructive diagnostic: force migrate on every open_publisher (undo app guard)
# Temporarily set migrate_schema=True even when reattach=True in open_publisher,
# OR call migrate(dsn) from 4 threads concurrently:

python -u -c "
import threading
from nalvis.postgres import migrate
dsn='postgresql://agentsuite:agentsuite@localhost:5432/nalvis'
errs=[]
def run():
    try:
        migrate(dsn)
    except Exception as e:
        errs.append(repr(e))
ts=[threading.Thread(target=run) for _ in range(4)]
[t.start() for t in ts]
[t.join() for t in ts]
print(errs)
"
```

AgentSuite path that originally triggered it: `open_publisher` → `ensure_migrated` → `migrate` from each D04 `_submit` thread (prior to `migrate_schema=False` on reattach).

### Stack trace (captured during AgentSuite D04, pre-guard)

```
FAILED DeadlockDetected deadlock detected
DETAIL:  Process 6921 waits for AccessExclusiveLock on relation 115220 of database 115209; blocked by process 6922.
Process 6922 waits for RowExclusiveLock on relation 115294 of database 115209; blocked by process 6921.
HINT:  See server log for query details.

Traceback (most recent call last):
  File "...\distributed_scenarios.py", line ~276, in scenario_d04_parallel_same_operation
    first, parallel, wait, ev = await await_run_with_workers(cluster, body())
  File "...\distributed.py", line ~206, in await_run_with_workers
    return await coro
  File "...\distributed_scenarios.py", in body
    parallel = [f.result() for f in as_completed(futs)]
  File "...\concurrent\futures\thread.py", line 58, in run
    result = self.fn(*self.args, **self.kwargs)
  File "...\distributed_scenarios.py", in _submit
    rt = open_publisher(... reattach path that still migrated ...)
  File "...\aip\nalvis\distributed.py", in open_publisher / ensure_migrated
    migrate(dsn)
  File "...\site-packages\nalvis\postgres.py", line 70, in migrate
    conn.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
  File "...\psycopg\connection.py", line 300, in execute
    raise ex.with_traceback(None)
psycopg.errors.DeadlockDetected: deadlock detected
DETAIL:  Process 6921 waits for AccessExclusiveLock on relation 115220 of database 115209; blocked by process 6922.
Process 6922 waits for RowExclusiveLock on relation 115294 of database 115209; blocked by process 6921.
```

### Application adapter context
- File: `portable_core/src/aip/nalvis/distributed.py` — `ensure_migrated`, `open_publisher`
- File: `portable_core/src/aip/nalvis/distributed_scenarios.py` — D04 `_submit` with `ThreadPoolExecutor(max_workers=4)`
- **App mitigation (not a Nalvis patch):** skip migrate when `reattach=True` / `migrate_schema=False`; migrate once in `start_cluster`

### Note on a8 migrate implementation
Installed `nalvis.postgres.migrate` already uses `SELECT pg_advisory_lock(759117551)` then runs DDL including `ALTER TABLE … ENABLE ROW LEVEL SECURITY`. AgentSuite still observed `DeadlockDetected` when **four threads each called migrate concurrently** (Failure A). Maintainers should verify whether a9 changes lock scope, lock timing relative to other writers, or documents that migrate must be single-process.

### Match guidance for Codex a8→a9 fixes
- If the runtime fix is “migrate is not concurrency-safe / should be single-flight or idempotent without AccessExclusiveLock races,” this **matches Failure A**.

---

## Failure B — Concurrent same-operation submit `SerializationFailure`

### Symptom
After migrate guard, 4 parallel `submit_operation` calls on the **same** `business_operation_id` produced:
- Oracle mutations = **1** (claim fence OK)
- 3 threads returned: `SerializationFailure: could not serialize access due to concurrent update`

### Concurrency level
- **4** parallel threads
- 1 shared operation id
- Each thread: **dedicated** `PostgresRuntime` reattached to same `(tenant, environment)`
- Publisher cluster workers also active on Temporal (async activities using additional runtimes via `runtime_factory`)

### Connection ownership
- Thread N: owns `PostgresRuntime` connection N (create → submit → close)
- Temporal activity workers: separate `PostgresRuntime` instances from `make_worker_factory`
- No intentional sharing of one psycopg connection across threads

### Transaction configuration
- Default isolation **read committed**
- Nalvis Postgres outbox flush uses `SET TRANSACTION ISOLATION LEVEL READ COMMITTED` and `FOR UPDATE … SKIP LOCKED` (package behavior)
- Submit path uses ledger writer transactions (`BEGIN IMMEDIATE` semantics on SQLite; Postgres path uses package transactions)

### Exact reproduction

```powershell
$env:NALVIS_ENABLED='true'; $env:NALVIS_MODE='sandbox'; $env:NALVIS_BACKEND='postgres'
python -u -c "
import asyncio, json, os
from aip.nalvis.distributed_scenarios import scenario_d04_parallel_same_operation
r = asyncio.run(scenario_d04_parallel_same_operation(repetitions=1))
print(json.dumps(r.observations[0], indent=2))
"
```

### Captured observation (a8 distributed characterization, frozen)

From `reports/experiment/nalvis/distributed-characterization.json` scenario D04:

```json
"parallel_errors": [
  "SerializationFailure: could not serialize access due to concurrent update",
  "SerializationFailure: could not serialize access due to concurrent update",
  "SerializationFailure: could not serialize access due to concurrent update"
],
"mutations": 1,
"duplicate_extra": 0,
"verdicts": { "operation": "PASS", "receipt": "PASS", "repo": "PASS", "title": "PASS" }
```

Smoke terminal `406259.txt` recorded the same three SerializationFailure strings with mutations=1.

### Match guidance
- If the runtime fix hardens concurrent submit/claim of the **same operation** so callers do not see SerializationFailure (or get a clean same-origin redelivery result), this **matches Failure B**.
- Note: AgentSuite still observed **correct single mutation**; defect is concurrency UX / error surfacing under parallel publishers, not duplicate external writes.

---

## Failure C — psycopg “another command is already in progress” during suite

### Symptom (stderr warning, suite continued)

```
error ignored in rollback of <psycopg.Transaction (rolled_back_with_error) [ACTIVE]
  (host=localhost user=agentsuite database=nalvis) at 0x20035fdafd0>:
  sending query failed: another command is already in progress
```

Captured during full 5-rep run (`terminals/406261.txt` / `run_distributed_characterization.py`).

### Concurrency level
- Full distributed suite: multiple Temporal activities + publisher flush + scenario sequencing
- Not a single deterministic 4-thread microbench; appears under multi-runtime activity load

### Connection ownership (suspected)
- Temporal activity executor (`ThreadPoolExecutor` inside Nalvis `worker(...)`) may overlap use of a runtime/connection
- AgentSuite host opens publisher runtime on the asyncio thread while workers run activities on thread pool

### Exact reproduction

```powershell
$env:NALVIS_ENABLED='true'; $env:NALVIS_MODE='sandbox'; $env:NALVIS_BACKEND='postgres'
python -u scripts/nalvis/run_distributed_characterization.py --repetitions 5
# Watch stderr for the psycopg rollback / "another command is already in progress" line
```

### Match guidance
- If the runtime fix enforces one connection per activity / forbids concurrent commands on a shared connection, this **matches Failure C**.

---

## Relevant AgentSuite adapter code (pointers)

| Concern | Path |
|---------|------|
| Migrate once / reattach publishers | `portable_core/src/aip/nalvis/distributed.py` (`ensure_migrated`, `open_publisher`, `make_worker_factory`, `start_cluster`) |
| Parallel same-op scenario | `portable_core/src/aip/nalvis/distributed_scenarios.py` (`scenario_d04_parallel_same_operation`) |
| Temporal handoff + wait | `portable_core/src/aip/nalvis/distributed.py` (`submit_operation`, `flush_and_wait`) |
| Execute/observe adapters | `portable_core/src/aip/nalvis/adapters.py` |
| App execute boundary | `portable_core/src/aip/jobs/execute.py`, `runtime/agents_sdk.py` |

---

## Frozen a8 benchmark artifacts (do not modify)

| Artifact | Path |
|----------|------|
| Distributed characterization JSON | `reports/experiment/nalvis/distributed-characterization.json` |
| Distributed report | `reports/experiment/nalvis/DISTRIBUTED_INTEGRATION_REPORT.md` |
| Baseline 5-rep rerun | `reports/experiment/nalvis/baseline-rerun/` |
| SQLite pilot report | `reports/experiment/nalvis/INTEGRATION_REPORT.md` |
| This handoff | `reports/experiment/nalvis/handoff/a8-concurrency-failure-evidence.md` |

When evaluating a9, write new outputs under `reports/experiment/nalvis/a9/` only.

---

## What AgentSuite did *not* claim

- Did not patch Nalvis internals
- Did not weaken frozen baseline characterization assertions
- Did not claim Failure B prevented correct single-write outcomes (oracle remained 1)
- Concurrent migrate deadlock was avoided in-app by not migrating from worker threads; root cause may still belong in runtime migrate serialization
