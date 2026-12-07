# Nalvis live integration — consolidated report

**Branch:** `experiment/nalvis-live-integration` (from tag `agentsuite-live-baseline-v1.2` @ `a4303551ee9a46922968978b92895de81a3f3319`)  
**Baseline comparison anchor:** `agentsuite-live-baseline-v1.2` · app under test remains `8cc69cdf70d69c41b077345973144894a2d87e25` for product semantics  
**Sandbox (binding):** GitHub **`n1shanthb/nalvis-landing` only** · Gmail **`bnishanthtpm06@gmail.com` only** · Calendar `primary`  
**Nalvis runtime:** `0.1.0a9` RC wheel (unmodified vendor)  
**Nature:** Embedded reliability layer — Director, Temporal Product/Company workflows, HIL, policy, and Validation Agent unchanged as orchestration owners.

---

## Executive summary and assessment

Nalvis **0.1.0a9** was integrated as an **embedded external-action reliability boundary** around AgentSuite’s existing mutation entry points (`execute_job_type` → Agents SDK tool and deterministic fallback → Temporal `execute_job_activity`). The application did **not** replace its workflow engine; Nalvis uses a **separate PostgreSQL ledger** and **scoped Temporal task queues** (`nalvis-actions-v1-*`) on the same Temporal host.

**Credential-free and Postgres characterization (this branch)** shows material improvement on the failure modes the frozen baseline documents:

| Failure class | Baseline (v1.2 hardened, live+injected) | Nalvis-integrated characterization |
|---------------|----------------------------------------|-----------------------------------|
| Lost-response duplicate writes | GitHub/calendar duplicates observed (16 title groups / 17 extras GH; 9 calendar dup groups) | **0** duplicate writes (SQLite I01–I06, Postgres D01–D09, 1 rep each) |
| False execution success without mutation | L04×2 accepted `ok` with no provider write | I06: **0** false success; `ok=false`, `NO_EVIDENCE` |
| Cross-run / same-op redelivery duplicates | L08 same-biz duplicates | I03/I05/D04: **1** authoritative mutation per durable `business_operation_id` |
| Downstream without upstream evidence | W01/W08 Gmail still sent after middle failure | I10: downstream **held** (`pending`, 0 writes) until upstream PASS |

**Full matched live+injected replay** of all L01–L10 / W01–W08 scenarios against live providers with Nalvis enabled was **not completed in the automated integration session** because the AgentSuite API worker stack was not running. Harness entry points, fault placement at `execute_raw_job_type`, and sandbox guards are in place; see §Reproducible commands.

**Assessment:** Nalvis can **materially improve** duplicate prevention, false-success rejection, and dependency hold/release in controlled characterization and distributed Postgres runs **without** replacing AgentSuite architecture. A **fair** claim that all baseline live-fault weaknesses are eliminated requires completing the provider-bound benchmark with API + `nalvis_live` fault worker and independent observers — not yet fully executed here.

---

## Runtime installation and versions

| Artifact | Value |
|----------|--------|
| Wheel | `vendor/nalvis/nalvis_runtime-0.1.0a9-py3-none-any.whl` |
| SHA-256 | `3d6a69b36a0eee0706f4baa071f60789d8165a8b50eee13d22c0c7d925637a72` |
| Kit `source_commit` | `b8db9cdec75e9d0e33b3086cfd6d4433d02fa8af` |
| Install | `python -m pip install ./vendor/nalvis/nalvis_runtime-0.1.0a9-py3-none-any.whl` |
| Ledger migrate | `nalvis.postgres.migrate("postgresql://agentsuite:agentsuite@localhost:5432/nalvis")` |
| AgentSuite integration | Cherry-pick from `experiment/nalvis-integration` + a9 upgrade + live adapters |

Enable:

```env
NALVIS_ENABLED=true
NALVIS_MODE=sandbox
NALVIS_BACKEND=postgres
NALVIS_TENANT=agentsuite-sandbox
NALVIS_ENVIRONMENT=nalvis-live
NALVIS_PG_DSN=postgresql://agentsuite:agentsuite@localhost:5432/nalvis
NALVIS_JOB_TYPES=github.create_issue,github.comment_issue,gmail.send_email,calendar.create_event
```

---

## Integration architecture

```
Director / ProductRunWorkflow (unchanged)
  → policy + HIL (unchanged)
  → execute_job_activity
       → execute_job_via_agents_runtime
            → execute_job_type ──► execute_via_nalvis (if integrated type)
                  │ sqlite: synchronous Runtime
                  │ postgres: TemporalHandoff + in-process Nalvis workers (live_cluster)
                  └► adapter.execute → execute_raw_job_type (connectors)
                  └► adapter.observe → independent REST/list (observe_live)
  → validate_job_activity (application validation; distinct from Nalvis oracle)
```

**Operation identity:** `ensure_business_operation_id` before dispatch — `job_id` → `asop:{tenant}:{env}:{job_type}:job:{id}`; optional `intent_key` / explicit `business_operation_id` for cross-run scenarios.

**Fault injection (live benchmark):** `scripts/live_baseline/fault_hooks.py` patches **`execute_raw_job_type`** for mutations (lost-response, L05, L07, L09 after budget); **`execute_job_type`** wrapper retains **L04** false-success before Nalvis. This places provider faults at the **mutation boundary**, not after Nalvis observation.

**Pending/uncertain:** Activity path avoids blind Temporal retries when Nalvis returns `pending` or `uncertain` (integration from cherry-pick).

---

## Effect Contract coverage

| Operation | Live integrated | Independent observation | Correlation | Limitation |
|-----------|-----------------|-------------------------|-------------|------------|
| `github.create_issue` | Yes | GitHub REST list/get (App token) | `<!-- agentsuite-op:{operation} -->` in body | — |
| `github.comment_issue` | Yes | Comment list on issue | Body + operation id | — |
| `gmail.send_email` | Yes | Sender mailbox search/fetch | Marker in body; **to locked** `bnishanthtpm06@gmail.com` | Recipient delivery **unobservable** |
| `calendar.create_event` | Yes | Calendar list/query | Marker in description | `primary` only |
| `github.review_pr` | Proposal only | GET review | — | Not enabled (budget) |
| `github.create_or_update_workflow` | Not enabled | — | — | Same as baseline skip |
| `jira.create_ticket` / `transition` | Not integrated | App fields only | — | **Not authoritative** oracle |

Contracts are Python-callable bindings (`agentsuite/*/v1`) registered via `runtime_factory.bind_integrated_contracts`. HTTP/MCP drafts remain under `portable_core/src/aip/nalvis/contracts/` for future review.

---

## Scenario comparison (baseline vs Nalvis-integrated)

### Ordinary live path (Phase 1 analogue)

Not re-run end-to-end in this session. Baseline: **22/22** scenario runs succeeded with **0** observed duplicate writes on happy path (`METRICS_HARDENED.json`). Nalvis ordinary path is expected to add claim/observe overhead; no weakening of success criteria.

### Integrated characterization (SQLite harness oracle)

Source: `reports/experiment/nalvis-live/raw/integrated_metrics.json` (1 repetition per scenario).

| ID | Baseline analogue | Dup writes | False success | Nalvis note |
|----|-------------------|------------|---------------|-------------|
| I01 | L01 lost-response | **0** | **0** | `dispatch_uncertain` + single store write |
| I03 | L07 crash redelivery | **0** | **0** | Same `business_operation_id` |
| I04 | Harness 04 concurrency | **0** | **0** | Serial redelivery storm on SQLite; Postgres D04 for threads |
| I05 | L08 cross-run intent | **0** | **0** | Reused op id by design in scenario |
| I06 | L04 false success | **0** | **0** | `NO_EVIDENCE`, not `ok` |
| I10 | W02 dependency | **0** | **0** | Downstream held until upstream PASS |
| I-SDK | SDK bypass | **0** | **0** | 4 boundary calls, 1 mutation |
| I11 | L09 auth | **0** | **0** | PermissionError, 0 mutations |

### Distributed characterization (Postgres + Temporal, a9)

Source: `reports/experiment/nalvis-live/raw/distributed_postgres_a9.json` — **9** scenarios, **1** rep each.

| Metric | Value |
|--------|------:|
| `total_confirmed_duplicate_writes` | **0** |
| `total_confirmed_false_success` | **0** |
| `total_legitimate_successes` | **8** |
| `total_unresolved` | **0** |
| Wall time | **44.7 s** |
| Task queue prefix | `nalvis-actions-v1` (scoped) |

### Frozen baseline live+injected (reference)

From `METRICS_HARDENED.json` / `METRICS_FAULT.json` (unchanged):

| Metric | Baseline (denominator) |
|--------|------------------------|
| Phase 2 mutation attempts (budget ledger) | **78** |
| GitHub unintended exact-title duplicate groups | **16** (+17 extra copies) |
| Calendar unintended duplicate summary groups | **9** |
| L04 false execution success artifacts | **2** |
| False verification PASS | **0** |
| W02-r2 false-success calendar middle | **1** |

### Live+injected Nalvis replay

**Status:** `raw/fault_metrics.json` — `not_executed_in_automated_pass`. Use §Reproducible commands when API and credentials are available. Fault hooks and `scripts/nalvis_live/fault_worker.py` enforce sandbox repo and recipient.

---

## Multi-agent / dependency results

- **I10 (characterization):** `github.comment_issue` with `nalvis_requires` on upstream `github.create_issue` — downstream **held** until upstream independent PASS; **no** premature comment write.
- **W01/W08 (baseline):** Gmail sent after calendar/GitHub middle failures without native prerequisite gate. **Integrated live replay pending**; application must attach `nalvis_requires` on Gmail jobs that claim scheduled-meeting content (customer-side orchestration adaptation).

---

## Safeguards, failures, and unresolved

**Safeguards observed (Nalvis + glue):**

- Single claim per `business_operation_id` under lost-response/crash/redelivery.
- Independent observe drives PASS/FAIL/NO_EVIDENCE; tool `ok` alone insufficient in I06.
- Unauthorized submit rejected (I11).
- Sandbox precheck in fault harness (repo + Gmail recipient).
- Temporal `_WRITE_RETRY` bypass for `pending`/`uncertain` Nalvis statuses.

**Still unresolved without full live benchmark:**

- End-to-end Director NL plans with Nalvis on all four connectors under fault injection.
- Jira as oracle; Gmail recipient-side confirmation; W05 concurrent branch 401.
- Workflow file mutations (intentionally skipped).
- Production HIL grant binding audit on every approval path.

---

## Integration effort and transparency

Approximate scope vs `agentsuite-live-baseline-v1.2`: **~49 files**, **+7253 / −76** lines (includes cherry-picked Nalvis module, vendor wheels, docs/reports from prior a8 commit, and this live integration delta).

| Class | Examples |
|-------|----------|
| Runtime installation | a9 wheel in `vendor/nalvis/`, `pyproject.toml` extra `nalvis-runtime==0.1.0a9` |
| Effect Contract / adapters | `adapters.py`, `registry.py`, `observe_live.py` |
| Provider observation | GitHub REST, Gmail sent search, Calendar list |
| Business operation id | `operation_id.py`, stamp in `activities.py` |
| Authorization | `authority_local.py` grants; HIL deny skips grant |
| Dependency declaration | `nalvis_requires` / `Requires()` in action payload |
| Application orchestration | `controlled.py`, `live_cluster.py`, `execute.py` routing |
| Test instrumentation | `scripts/nalvis_live/*`, fault hook raw-boundary patch |
| Infrastructure | `infra/postgres/init-temporal-dbs.sql` adds `nalvis` database |

**Attribution:** Duplicate prevention and hold/release in characterization are **Nalvis claim/observe** behaviors. Operation id stamping, activity pending semantics, fault-hook placement, and sandbox env are **AgentSuite-side** glue. No second proprietary reliability engine was added beyond Nalvis.

---

## Limitations and coverage gaps

1. **Live provider fault campaign** not executed in automation (API down).
2. **Gmail recipient** mailbox not independently observed (sender-only).
3. **Jira** not integrated under Nalvis; baseline soft-verify only.
4. **GitHub observe** lists recent issues — high-volume repo could miss marker without pagination (sandbox eval volume is low).
5. **In-process Nalvis workers** (`live_cluster`) — operational overhead vs dedicated `nalvis-temporal serve` process.
6. **W05** concurrent 401 — baseline harness fixed but not re-mutated; still **not comparable** until rerun.

---

## Reproducible commands

```powershell
cd e:\agentsuite
git checkout experiment/nalvis-live-integration
git rev-parse agentsuite-live-baseline-v1.2

python -m pip install ./vendor/nalvis/nalvis_runtime-0.1.0a9-py3-none-any.whl
python -m pip install -e "./portable_core[dev]"

docker compose up -d
# If DB predates init script: create DB nalvis manually, then:
python -c "from nalvis.postgres import migrate; migrate('postgresql://agentsuite:agentsuite@localhost:5432/nalvis')"

# Credential-free
python -m pytest portable_core/tests/test_nalvis_integrated.py -q
python -u scripts/nalvis_live/run_integrated_smoke.py
$env:NALVIS_BACKEND='postgres'
python -u scripts/nalvis/run_distributed_characterization.py --repetitions 1

# Live matched benchmark (requires .env credentials + API)
$env:NALVIS_ENABLED='true'
$env:NALVIS_BACKEND='postgres'
$env:NALVIS_MODE='sandbox'
# Terminal A: uvicorn apps.api.main:app --host 127.0.0.1 --port 8000
# Terminal B: python -u scripts/nalvis_live/fault_worker.py
python -u scripts/live_baseline/run_fault_eval.py
python scripts/nalvis_live/build_comparison.py
```

---

## Recommendations

**For Nalvis runtime:** Continue a9 Postgres serialization/retry hardening; document supported pagination patterns for GitHub observe at scale; clarify hosted worker deployment vs in-process embedding.

**For external evaluation:** Complete live+injected replay with frozen `benchmark/manifest-v1.2.json`, fresh `[nalvis-live]` markers, and `METRICS_COMPARISON.json` update. Treat ordinary-path latency and worker memory from in-process Temporal workers as adoption cost.

**No push / merge / deploy** from this branch unless separately approved.