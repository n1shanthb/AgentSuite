# Nalvis runtime maintainer handoff — Postgres + Temporal integration (AgentSuite)

**Date:** 2026-12-07  
**AgentSuite branch:** `experiment/nalvis-live-integration` (integration commits include `5527868`, `47cc976`)  
**Nalvis wheel (unmodified):** `vendor/nalvis/nalvis_runtime-0.1.0a9-py3-none-any.whl`  
**SHA-256:** `3d6a69b36a0eee0706f4baa071f60789d8165a8b50eee13d22c0c7d925637a72`  
**Kit `source_commit` (per wheel metadata):** `b8db9cdec75e9d0e33b3086cfd6d4433d02fa8af`  

**Scope of this document:** Diagnosis only. **Live provider mutations and comparative benchmark are paused.** No vendor wheel changes. Prior experiment artifacts and commits are preserved.

**Audience:** Nalvis runtime maintainers — reproduce integration failures, classify Nalvis vs host-app responsibility, advise on a9 + `temporalio` 1.36.x compatibility.

---

## 1. Executive summary

| Issue | Likely owner | Severity |
|-------|--------------|----------|
| `workflow.continue_as_new(ref, rounds+N)` incompatible with `temporalio` 1.36+ | **Nalvis a9** (SDK contract) | **Blocker** without shim or SDK downgrade |
| `ActionLifecycle` workflows stuck / worker task failures without shim | **Nalvis a9** | **Blocker** |
| `open_publisher` / `start_cluster` `ValueError: Binding manifest changed` after adapter code change (same contract version key) | **Nalvis ledger rules** + **AgentSuite** release process | **Blocker** for worker restarts |
| `open_publisher` used random tenant UUID (fixed in AgentSuite) → workflows on wrong scoped task queue | **AgentSuite** (fixed `47cc976`) | Was **blocker** |
| AgentSuite `execute_job_activity` + `run_distributed_sync` leaves jobs `running` | **Mostly AgentSuite integration** (threading, timeouts, publisher/worker split) | **Blocker** for E2E |
| L08 harness hang (cross-run same `business_operation_id`) | **Mixed** (harness timing + Nalvis same-op semantics) | Benchmark gate, not core runtime |
| L04 app `succeeded` on injected false success (pre-fix) | **Mixed** (Nalvis observe vs AgentSuite job status) | Correctness |

**What works today (credential-free, Postgres + Temporal):**

- **Embedded cluster** (`NALVIS_EXTERNAL_WORKERS=false`): `start_cluster` + in-process Nalvis workers + `PersistentHarnessStore` oracle — D01-style paths complete in seconds; two submits with the same `business_operation_id` both returned `ok` in a smoke test (idempotency semantics need maintainer confirmation).
- **Publisher + external worker** (correct tenant/env, v2 bindings, shim applied): isolated `submit_operation` + `flush_and_wait` → workflow result `"evaluated"`, verdicts `PASS` in ~7s (observed earlier session with live GitHub execute).

**What fails for AgentSuite production shape:**

- **Temporal activity** on `agentsuite-main` calling `execute_via_nalvis` → `run_distributed_sync` → external `nalvis_worker`: jobs often remain **`running`** in AgentSuite DB for minutes; harness `wait_jobs` returns early with `_wait_note` stuck_running while activity may still be blocked.

---

## 2. Reference architecture (intended)

```
ProductRunWorkflow (AgentSuite, queue agentsuite-main)
  → execute_job_activity [async]
       → asyncio.to_thread (postgres only)
            → execute_job_via_agents_runtime
                 → execute_via_nalvis
                      → run_distributed_sync  [sync; blocks thread]
                           → daemon thread event loop
                                → execute_distributed
                                     → PostgresRuntime.submit(..., temporal_handoff=True)
                                     → TemporalHandoff.flush → ActionLifecycle.v1
  → [separate process] nalvis_worker polls nalvis-actions-v1-<digest(scope,contract_version)>
```

**Isolation:** Nalvis ledger DB `postgresql://…/nalvis` (not AgentSuite app DB). Shared Temporal host `localhost:7233`. Scoped queues per `(tenant, environment, contract_version)`.

**AgentSuite glue (not Nalvis):** `portable_core/src/aip/nalvis/live_cluster.py`, `distributed.py`, `controlled.py`, `activities.py` (`asyncio.to_thread` when `nalvis_backend=postgres`).

---

## 3. `temporal_compat.py` — exact reason for the shim

### Nalvis a9 code (installed package)

File: `nalvis/temporal_runtime.py` (wheel `0.1.0a9`), workflow `nalvis.ActionLifecycle.v1`:

```python
async def run(self, ref: str, rounds: int = 0) -> str:
    ...
    workflow.continue_as_new(ref, rounds+40)
```

### temporalio 1.36.1 (AgentSuite environment)

```text
continue_as_new(arg=..., *, args: Sequence[Any] = [], workflow=..., ...)
```

Only **one** positional `arg` is allowed unless multi-arg continuation uses **`args=[...]`**.

### Observed failure (without shim)

Worker logs (earlier session):

```text
TypeError: continue_as_new() takes from 0 to 1 positional arguments but 2 were given
  at nalvis/temporal_runtime.py line 228: workflow.continue_as_new(ref, rounds+40)
```

With **temporalio 1.36.1** and **1.37.0** (both tried). Pinning `temporalio<1.37` does **not** remove the error.

### AgentSuite shim (host-side only)

`portable_core/src/aip/nalvis/temporal_compat.py` — applied in `nalvis_worker.py`, `fault_worker.py`, and `distributed.start_cluster` before workers load:

```python
# continue_as_new(ref, rounds+N)  →  continue_as_new(args=[ref, rounds+N])
```

**Classification:** **Nalvis a9** should call `workflow.continue_as_new(args=[ref, rounds + 40])` (or single-arg workflow redesign). Shim is **not** a substitute for a wheel fix; it only unblocks integration testing.

---

## 4. Jobs stuck `running` — reproduction and diagnosis

### 4.1 Symptom (live + injected harness)

- API creates job → `transition_job(..., "running")` at activity start.
- `github.create_issue` under `NALVIS_BACKEND=postgres`, `NALVIS_EXTERNAL_WORKERS=true`.
- Job row stays **`running`** with `finishedAt=null`, `evidence=null` for **minutes**.
- Harness `wait_jobs` (default 240s, **60s grace** for all-`running`) returns partial state → `issue_count: 0` even when GitHub eventually has writes (sqlite path succeeded).

Example run ids from paused campaign (artifacts under `reports/experiment/nalvis-live/raw/fault/`): e.g. `L01CTRL` job `d3200811-…` / `b7d777c4-…` — `status: running`, no evidence.

### 4.2 Call stack and blocking points

| Step | Blocking? | Notes |
|------|-----------|-------|
| `execute_job_activity` | Sets `running` immediately | `activities.py` ~235 |
| `asyncio.to_thread(execute_job_via_agents_runtime, …)` | Offloads sync work | Added to avoid blocking Temporal activity loop |
| `run_distributed_sync` | **`fut.result(timeout=timeout+60)`** default **180s** | `live_cluster.py` |
| `get_publisher_cluster` → `_publisher_cluster_dict` | Can block up to **120s** on `Client.connect` | Holds `_PUBLISHER_LOCK` during setup |
| `execute_distributed` → `flush_and_wait` | **`asyncio.wait_for(workflow.result(), timeout=90)`** | `distributed.py` |
| Job terminal state | Only when activity **returns** | `transition_job(succeeded|failed)` ~359–376 |

If `run_distributed_sync` **never returns** (deadlock, repeated Temporal activity retry without timeout propagation), AgentSuite job stays **`running`** until workflow/activity cancellation.

### 4.3 Task queue routing defect (fixed in AgentSuite)

**Bug:** `open_publisher()` once defaulted `tenant = f"as-{uuid.uuid4().hex[:10]}"` when omitted (`distributed.py`).

**Effect:** `TemporalHandoff` started `ActionLifecycle` on `nalvis-actions-v1-<digest([random_tenant, env, version])>` while `nalvis_worker` listened on `agentsuite-sandbox` queues — **workflow never drained**.

**Fix (commit `47cc976`):** default tenant `NALVIS_TENANT` (`agentsuite-sandbox`).

**Verification:** Workflow `nalvis-action-…` on queue `nalvis-actions-v1-156dd187…` vs worker on `…-c216801ca…` before fix; after align + v2 bind, isolated flush returned `evaluated` in ~7s.

### 4.4 External worker not running / shim missing

Without `nalvis_worker` **or** without `temporal_compat`:

- Outbox rows `status='started'` pile up (`temporal_outbox` query showed multiple pending refs).
- `flush_and_wait` → `TimeoutError: workflow still open` at 60–90s.
- Activity may still return `uncertain`/`failed` **if** `run_distributed_sync` completes; hang suggests **non-returning** wait or publisher init deadlock, not only slow Nalvis.

### 4.5 Event-loop / threading model (AgentSuite)

`live_cluster` uses a **daemon thread** with a **dedicated** `asyncio` loop:

- `run_coroutine_threadsafe(execute_distributed, publisher_loop)`
- AgentSuite Temporal worker thread: `asyncio.to_thread` → same process, **different** thread calling into publisher loop

**Risk:** re-entrancy / lock ordering on `_PUBLISHER_LOCK` + Temporal client connect from publisher thread while activity thread waits. Observed **no stdout for 90–180s** on `get_publisher_cluster()`-only scripts in some killed-process states.

**Classification:** **AgentSuite integration** should move to:

- async-native handoff from activities (`await execute_distributed(...)` with shared client), or
- `nalvis-temporal serve`-style long-lived publisher process, not per-process daemon loop + sync bridge.

Nalvis may still need clearer guidance for **embedding** Postgres handoff in host Temporal workers.

### 4.6 Stack traces

No unhandled Python traceback in steady-state hang — activity **blocked**, not crashed. Stale noise:

```text
KeyError: <run_id> in mark_run_status_activity  # orphaned CompanyRun workflows, unrelated DB rows
```

Primary blocked path is **`execute_job_activity`** not reaching `transition_job(succeeded|failed)`.

### 4.7 Workflow history

Inspect via Temporal CLI/UI: workflow id `nalvis-action-<64-hex-ref>`, type `nalvis.ActionLifecycle.v1`, task queue `nalvis-actions-v1-<digest>`.

**Without shim:** workflow task failures repeat `TypeError` on `continue_as_new`.  
**With shim + worker up:** history progresses to close with label `"evaluated"` in isolated tests.

---

## 5. Credential-free minimal reproduction

### 5.1 Prerequisites

- Docker: Postgres + Temporal (AgentSuite `docker compose up -d`).
- `pip install` a9 wheel + AgentSuite `portable_core` deps.
- **No GitHub/Gmail/Calendar credentials.**

### 5.2 A — Embedded Postgres + Temporal (proves Nalvis path)

Uses `PersistentHarnessStore` (local SQLite oracle) via `set_sandbox_store` — adapters never call network.

```powershell
cd e:\agentsuite
$env:NALVIS_ENABLED='true'
$env:NALVIS_MODE='sandbox'
$env:NALVIS_BACKEND='postgres'
$env:NALVIS_EXTERNAL_WORKERS='false'
$env:NALVIS_ENVIRONMENT='nalvis-repro-embed'
python -u scripts/nalvis/run_distributed_characterization.py --repetitions 1 --skip-infra
```

**Note:** On shared `(tenant, environment)` with **stale binding manifest** for contract v2, `open_publisher(reattach=False)` in `start_cluster` may raise `ValueError: Binding manifest changed`. Use a **fresh** `NALVIS_ENVIRONMENT` or bind with `reattach=True` after manifest bump.

**Smoke (inline, succeeded 2026-12-07):** two `execute_distributed` calls, same `business_operation_id`, embedded workers — both `ok=True`, `timed_out=False` in ~6s.

### 5.3 B — External worker + activity-shaped thread (AgentSuite topology)

1. Apply shim (import `apply_nalvis_temporal_continue_as_new_compat` before workers start).
2. Terminal A — worker (**must match publisher tenant/env**):

   ```powershell
   $env:NALVIS_BACKEND='postgres'
   $env:NALVIS_TENANT='agentsuite-sandbox'
   $env:NALVIS_ENVIRONMENT='nalvis-repro-ext-<unique>'
   python -u scripts/nalvis_live/nalvis_worker.py
   ```

3. Terminal B — publisher thread (after `apply_nalvis_env`, override env to match A):

   ```powershell
   $env:NALVIS_ENVIRONMENT='nalvis-repro-ext-<same>'
   $env:NALVIS_EXTERNAL_WORKERS='true'
   python -u scripts/nalvis_live/repro_pg_external_worker_thread.py
   ```

Script: `scripts/nalvis_live/repro_pg_external_worker_thread.py` — mirrors `asyncio.to_thread` → `execute_via_nalvis` with harness store only.

**Current friction:** `apply_nalvis_env()` forces `NALVIS_ENVIRONMENT=nalvis-live` (benchmark default); worker/publisher **must** share an environment with consistent v2 bindings. Fresh env + `open_publisher(reattach=True)` succeeds; `start_cluster` uses `reattach=False` and fails after any adapter edit that changes manifest digest for an existing version row.

### 5.4 C — `continue_as_new` only

On worker startup without shim, Nalvis `ActionLifecycle` fails as in §3. No credential-free host process required beyond Temporal worker registration.

---

## 6. Binding manifest / contract v2 (`start_cluster` worker start failure)

After AgentSuite bumped bindings to `agentsuite/*/v2` (adapter observe + repo normalization), **restarting** `nalvis_worker` on existing scope `agentsuite-sandbox` / `nalvis-live` often fails:

```text
ValueError: Binding manifest changed; review a new version
  at nalvis/core.py:121 in bind()
```

**Mechanism (Nalvis):** `INSERT OR IGNORE` into `binding_manifests`; if stored `digest !=` new `identity` for same `(tenant, env, version)`, raise.

**AgentSuite:** `_bind_version` reattaches on `PermissionError` only, not on manifest drift during fresh grant bind. `start_cluster` calls `open_publisher(..., reattach=False)`.

**Fresh environment smoke:**

```python
open_publisher(job_types=..., reattach=True)  # on new NALVIS_ENVIRONMENT uuid → OK
```

**Ask for Nalvis:** supported workflow to rotate binding manifest (new version string vs migration vs `reattach` + reviewer grant) when execute/observe callables change.

---

## 7. L08 cross-run blocking (harness, paused)

**Scenario:** `L08` in `scripts/live_baseline/run_fault_eval.py` — two **sequential API runs** sharing the same explicit `business_operation_id` string, then control runs with distinct ops.

**Observed:** Quick benchmark logged through `L07`; **no** `L08-*.json` artifact; log idle after `L07`.

**Hypotheses (consistent with evidence):**

1. **Postgres activity hang** on first L08 run → `wait_jobs` blocks up to 240s (or 60s stuck grace) while `execute_job_activity` never completes.
2. **Same-op serialization:** Nalvis ledger treats second submit while first lifecycle unresolved as **hold** / open workflow — benchmark does not separate Nalvis `pending` from AgentSuite `running`.
3. **D05 characterization** (credential-free): two `execute_distributed` with same `business_operation_id` in one embedded session both returned `ok` — suggests idempotent re-entry may succeed when the first lifecycle **completed**; L08 may differ when first run never reaches terminal state.

**Classification:** Benchmark orchestration + AgentSuite job state mapping; validate with Nalvis whether cross-run same `business_operation_id` should block until prior `ActionLifecycle` is `evaluated`.

---

## 8. L04 false-success — adapter fix review

### Intended semantics

- Fault at **raw connector** (`fault_hooks.wrap_execute_raw_job_type`): L04 returns `_false_success_payload` with **`ok: true`**, **no provider call**.
- Nalvis **observe** must remain real (no PASS without mutation).

### What went wrong (live run artifact `L04-r1-20261207T160947Z.json`)

- Job **`succeeded`** in AgentSuite.
- Evidence used placeholder `issue_url: https://example.invalid/...` and `issue_number: "1"` from `_map_distributed_result` / defaults — **not** independent GitHub observe.
- Root cause: `GithubCreateIssueAdapter.execute` treated fake `ok` as successful dispatch (no `raise`); Nalvis/sqlite path then reported PASS or AgentSuite mapped weak evidence to success.

### Current AgentSuite fix (`adapters.py`)

```python
injected = (result.get("fault_meta") or {}).get("injected")
if injected == "false_success":
    raise RuntimeError("provider returned success without mutation (fault injection)")
```

### Benchmark-specific?

| Source | Mechanism |
|--------|-----------|
| Live benchmark | `fault_meta.injected == "false_success"` from `scripts/live_baseline/fault_hooks.py` |
| Credential-free | `HarnessFault.SUCCESS_WITHOUT_MUTATION` / `IntegratedHarnessStore` — **no** `fault_meta` |

**Conclusion:** The fix is **benchmark-coupled**. Proper layering:

- **Nalvis:** uncertain dispatch + observe `NO_EVIDENCE` / `FAIL` when mutation response disagrees with oracle (D06).
- **AgentSuite:** should not mark Temporal job `succeeded` unless Nalvis verdict all `PASS` **and** evidence refs are from observe facts, not tool payload defaults.

Recommend **replacing** `fault_meta` check with verdict-driven mapping only (integration), and keep fault injection confined to hooks (already raw-boundary).

---

## 9. Issue attribution matrix

| # | Issue | Nalvis | AgentSuite |
|---|--------|:------:|:----------:|
| 1 | `continue_as_new` arity on temporalio 1.36+ | **Primary** | Shim only |
| 2 | ActionLifecycle long-run / continue rounds | **Primary** | — |
| 3 | Binding manifest immutability per version key | **Primary** | Version bump + bind policy |
| 4 | Random tenant in `open_publisher` | — | **Fixed** |
| 5 | Sync `run_distributed_sync` + daemon loop in Temporal activity | — | **Primary** |
| 6 | `wait_jobs` shorter than Nalvis handoff timeout | — | Harness |
| 7 | Job `succeeded` without observe PASS (L04) | Observe rules | **Mapping** + benchmark hooks |
| 8 | L08 cross-run hold | **Semantics** | Harness + job states |

---

## 10. Runtime API surface touched (AgentSuite)

| API / component | Usage |
|-----------------|--------|
| `PostgresRuntime.submit(..., temporal_handoff=True)` | Queue outbox ref |
| `TemporalHandoff.flush` | Start/pump `ActionLifecycle` workflows |
| `scoped_queue(scope, contract_version)` | Worker queue subscription |
| `workflow_id(ref)` → `nalvis-action-{ref}` | Temporal workflow id |
| `execute_distributed` / `flush_and_wait` | Wait `workflow.result()` |
| `PostgresRuntime._latest` / `evidence_for` | Verdicts after handoff |
| Contract versions | `agentsuite/github.create_issue/v2`, etc. |

---

## 11. Environment versions (frozen for handoff)

| Component | Version |
|-----------|---------|
| Python | 3.11.x |
| temporalio | **1.36.1** (also seen 1.37.0) |
| Temporal server image | `temporalio/auto-setup:1.27.2` |
| PostgreSQL | 16 (Alpine) |
| nalvis-runtime | **0.1.0a9** |

---

## 12. Recommended Nalvis actions

1. **Ship `continue_as_new(args=[ref, rounds+40])`** (or equivalent) for `temporalio` ≥ 1.36.
2. **Document embedding pattern** for hosts that already run Temporal workers (publisher vs worker process; async handoff).
3. **Clarify binding rotation** when Python execute/observe callables change but contract version string unchanged.
4. **Confirm** expected behavior when two `submit` calls share `business_operation_id` while first `ActionLifecycle` is still open (L08 / D05).

## 13. Recommended AgentSuite actions (post-Nalvis / parallel)

1. **`start_cluster` / `open_publisher`:** use `reattach=True` or new environment on manifest bumps; avoid `reattach=False` on existing scopes.
2. **Replace `run_distributed_sync` bridge** with async activity path or sidecar publisher service.
3. **Align timeouts:** `wait_jobs` ≥ `nalvis_wait_timeout` + flush + activity schedule; surface Nalvis `pending`/`uncertain` explicitly on job rows.
4. **Remove L04 `fault_meta` special case**; gate `succeeded` on Nalvis verdicts only.
5. **Resume live benchmark** only after external-worker Postgres path passes credential-free repro **B** and one E2E activity test without live mutations (harness store).

---

## 14. AgentSuite pointers (for maintainers reading our tree)

| Path | Role |
|------|------|
| `portable_core/src/aip/nalvis/live_cluster.py` | Publisher loop + `run_distributed_sync` |
| `portable_core/src/aip/nalvis/distributed.py` | `open_publisher`, `start_cluster`, `flush_and_wait` |
| `portable_core/src/aip/nalvis/temporal_compat.py` | `continue_as_new` shim |
| `portable_core/src/aip/nalvis/controlled.py` | Postgres branch → `run_distributed_sync` |
| `portable_core/src/aip/orchestration/activities.py` | `execute_job_activity`, `to_thread` |
| `scripts/nalvis_live/nalvis_worker.py` | External Nalvis worker entry |
| `scripts/nalvis_live/repro_pg_external_worker_thread.py` | Credential-free activity-shaped repro |
| `portable_core/src/aip/nalvis/distributed_scenarios.py` | D01–D08 credential-free suite |
| `reports/experiment/nalvis/handoff/a8-concurrency-failure-evidence.md` | Prior concurrency/migrate handoff |

---

## 15. Live benchmark status (intentionally paused)

- Partial results **L01CTRL–L07** remain in `reports/experiment/nalvis-live/raw/fault/` and commit `47cc976`.
- **No further mutations** until Postgres+Temporal E2E is validated.
- SQLite ledger was used only as a **harness scheduler** during diagnosis; **not** the deployment target.

---

*End of handoff.*