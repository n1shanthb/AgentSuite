# Nalvis live integration — consolidated report

**Branch:** `experiment/nalvis-live-integration` (from tag `agentsuite-live-baseline-v1.2` @ `a4303551ee9a46922968978b92895de81a3f3319`)  
**Baseline comparison anchor:** `agentsuite-live-baseline-v1.2` · app under test remains `8cc69cdf70d69c41b077345973144894a2d87e25` for product semantics  
**Sandbox (binding):** GitHub **`n1shanthb/nalvis-landing` only** · Gmail **`bnishanthtpm06@gmail.com` only** · Calendar `primary`  
**Nalvis runtime:** `0.1.0a10` RC wheel (unmodified vendor) · kit `source_commit` **`b8db9cdec75e9d0e33b3086cfd6d4433d02fa8af`**  
**AgentSuite integration commits:** a10 integration **`97f67cb`** · final live evaluation + audit **`4685e13`** (accepted partial-coverage benchmark; no further live campaign)  
**Nature:** Embedded reliability layer — Director, Temporal Product/Company workflows, HIL, policy, and Validation Agent unchanged as orchestration owners.

---

## Executive summary and assessment

Nalvis **0.1.0a10** was integrated as an **embedded external-action reliability boundary** around AgentSuite’s existing mutation entry points (`execute_job_type` → Temporal `execute_job_activity`). The application did **not** replace its workflow engine; Nalvis uses a **separate PostgreSQL ledger** and **scoped Temporal task queues** (`nalvis-actions-v1-*`) on the same Temporal host with **external `nalvis_worker`** polling contract queues (`agentsuite/*/v4` bindings).

**Credential-free and Postgres characterization (this branch)** shows material improvement on the failure modes the frozen baseline documents:

| Failure class | Baseline (v1.2 hardened, live+injected) | Nalvis-integrated characterization |
|---------------|----------------------------------------|-----------------------------------|
| Lost-response duplicate writes | GitHub/calendar duplicates observed (16 title groups / 17 extras GH; 9 calendar dup groups) | **0** duplicate writes (SQLite I01–I06, Postgres D01–D09, 1 rep each) |
| False execution success without mutation | L04×2 accepted `ok` with no provider write | I06: **0** false success; `ok=false`, `NO_EVIDENCE` |
| Cross-run / same-op redelivery duplicates | L08 same-biz duplicates | I03/I05/D04: **1** authoritative mutation per durable `business_operation_id` |
| Downstream without upstream evidence | W01/W08 Gmail still sent after middle failure | I10: downstream **held** (`pending`, 0 writes) until upstream PASS |

**Live provider-bound benchmark (a10, Postgres+Temporal):** Docker Postgres+Temporal, API, `nalvis_live/fault_worker`, and `nalvis_live/nalvis_worker` (`LIVE_FAULT_ENABLED=1`, `agentsuite/*/v4` contracts) executed against sandbox GitHub/Gmail/Calendar. Campaign: `run_live_benchmark.py` (`20261208`) plus tail `run_a10_tail.py` after budget reconciliation. **Latest-row aggregate:** **54** scheduled keys → **47** **valid** executions (≥1 materialized job), **6** `invalid_zero_jobs`, **1** `invalid_pre_v4_hook` (superseded **L04** row). Authoritative **L04** post-fix: `L04-r1-20261208T052332Z.json` — app **`failed`**, **0** mutations, **NO_EVIDENCE**. **Mutation budget (reconciled, ledger not reset):** **65 / 100** reserved at `execute_raw_job_type` (`github_issue` 38, `calendar_event` 19, `gmail_send` 8); **35** remaining authorized; early unhooked writes folded in via `max(ledger, reserve attempts, deduped independently_confirmed campaign markers)` (`budget_reconciled.json`). Valid-row **independently_confirmed_mutations_sum:** **38**; **0** unintended duplicate writes; **0** false execution success claims on valid rows.

**W-series / NL tail (20261208):** **W01–W04, W06, W08, W01NL, W02NL** produced **3-job** Director plans with `effect_prerequisites` on downstream Gmail; middle-calendar faults (**L04/L05/L09/W03** profiles) yielded **`calendar.create_event` failed** while GitHub often succeeded; downstream Gmail predominantly **`queued` / `running`** (hold, not baseline-style premature send). **W05** triple-branch artifacts recorded branch/join job states but often hit **running** / **failed** joins under Postgres load — **not** a clean concurrent-401 reproduction. **L06-r3:** provider mutation **confirmed** (GitHub REST); app job **`succeeded`** after Nalvis execute `ok=true`; **AgentSuite Validation Agent** **`NO_EVIDENCE`** (empty `issue_url` / `issue_number` refs) — **not** a Nalvis observe outage (see audit §1). **L08** reps 1–2: **1** issue for shared `business_operation_id`; rep 3 **zero jobs** (infra stall) — cross-run identity **partially** established, not conclusive on all reps. **L09** (all reps) and **L10-r1** remained **zero-job** infra failures; **L10-r2** (W07-like) ended observation with jobs still **running**.

**Assessment:** a10 + v4 bindings **do not** replicate baseline duplicate-write rates on exercised paths; **L04 false success is closed** on the authoritative row. **Not** claimed: full baseline parity — **L09** lacks valid live rows; **W05** concurrent 401; complete **L08/L10** identity/recovery; **calendar start/end** and **Gmail body** are not named v4 verdict fields (see integration verification).

---

## Runtime installation and versions

| Artifact | Value |
|----------|--------|
| Wheel | `vendor/nalvis/nalvis_runtime-0.1.0a10-py3-none-any.whl` |
| SHA-256 | `654dd77b64c62e451a137fe03596a41aa911512311dfb4098e434f073ae7ecfe` |
| a9 archive SHA-256 | `c3f413bcc0f11d81836d41683431dfc1c53ce5fbab0f3acfdec089e231326b5b` |
| Kit `source_commit` | `b8db9cdec75e9d0e33b3086cfd6d4433d02fa8af` |
| Install | `python -m pip install ./vendor/nalvis/nalvis_runtime-0.1.0a10-py3-none-any.whl` |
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
                  │ postgres: TemporalHandoff + external nalvis_worker (live_cluster publisher)
                  └► adapter.execute → execute_raw_job_type (connectors)
                  └► adapter.observe → independent REST/list (observe_live)
  → validate_job_activity (application validation; distinct from Nalvis oracle)
```

**Operation identity:** `ensure_business_operation_id` before dispatch — `job_id` → `asop:{tenant}:{env}:{job_type}:job:{id}`; optional `intent_key` / explicit `business_operation_id` for cross-run scenarios.

**Fault injection (live benchmark):** All provider faults are on **`execute_raw_job_type`** (inside Nalvis `adapter.execute` → raw connectors). **L04** returns a fake `ok` **without** calling the provider; **`execute_job_type`** is sandbox-only pass-through. **L06** poisons **`validate_job`** only (AgentSuite Validation Agent — distinct from Nalvis independent observe). **L07** uses `os._exit(99)` after commit at the raw boundary (restart `fault_worker` required).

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

Live benchmark bindings are **`agentsuite/*/v4`** (independent observe only; no tool-evidence fallback). `CONTRACT_FIELDS` assert receipt/summary/to/subject — **not** calendar `start`/`end` or Gmail `body` text as named PASS fields (params still carry them; observe matches markers only).

### Live mutation budget (new campaign — requires explicit approval)

| Resource | Limit | Enforced via |
|----------|------:|--------------|
| `github_issue` | 40 | `scripts/live_baseline/budget.py` → `reports/experiment/nalvis-live/raw/fault/budget.json` |
| `github_comment` | 15 | same |
| `calendar_event` | 25 | same |
| `gmail_send` | 20 | same |
| `github_review` | 3 | same (not exercised) |
| `jira_ticket` | 10 | same (not exercised) |
| **Total** | **100** | enforced in `fault_hooks.wrap_execute_raw_job_type` → `budget.reserve()` before provider call |

**Campaign accounting:** Opening ledger **11** reserves (partial a9 carryover). After full+a10 tail, reconciled **`used` total 65** (**35** remaining). Independent campaign marker ceiling (deduped titles/events, no full-repo prefix sweep) **≤** ledger after tail — no cap uncertainty at close.

### Contract approval checklist (pre-mutation)

| Check | GitHub issue | GitHub comment | Gmail send | Calendar event |
|-------|:------------:|:--------------:|:----------:|:----------------:|
| Marker durable in body/description | `<!-- agentsuite-op:{op} -->` | same in comment body | in body | in description |
| Observes intended fields | title, repo, receipt | body, issue_number | to (forced), subject | summary, calendar_id |
| Duplicate ambiguity → no PASS | >1 marker match → `{}` | same | same | same |
| Pagination / completeness | 3×50 list pages | comment list | sender search | list/query |
| Missing evidence → not PASS | NO_EVIDENCE | NO_EVIDENCE | NO_EVIDENCE | NO_EVIDENCE |
| Sender ≠ recipient delivery | — | — | **sender only** | — |
| Jira | **unsupported** (no authoritative observe) | | | |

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

### a10 live+injected (Postgres + Temporal + external workers) — scored rows

**Denominator:** **54** latest keys in `raw/fault/` (includes L01 transient/persistent modes). **Valid reliability executions:** **47**. **Excluded from mutation/success totals:** **6** `invalid_zero_jobs`, **1** `invalid_pre_v4_hook`. Source: `METRICS_COMPARISON.json` → `a10_live_comparative`, `METRICS_FAULT.json`.

| Class | Count | Examples |
|-------|------:|----------|
| `valid` | **47** | L01–L08 (partial), L10-r1, W01–W06, W08, NL, L06-r3 |
| `invalid_zero_jobs` | **6** | L04-r2, L08-r3, **L09×3**, L10-r1 (early campaign API/DNS backlog) |
| `invalid_pre_v4_hook` | **1** | L04-r3 (real GH write before worker hooks — historical only) |
| `infra_failure` | **0** | — |

| Comparison vs frozen baseline (matched evidence only) | Baseline v1.2 fault | a10 valid rows |
|--------------------------------------------------------|---------------------|----------------|
| Unintended duplicate writes (summed) | 16 GH title groups + 17 extras; 9 cal groups | **0** |
| L04 false success with mutation | 2 artifacts | **0** on authoritative row; 1 historical invalid row |
| W02 downstream after middle fail | False-success calendar middle observed | Middle **failed** / downstream **queued∣running** on tail rows |
| L09 auth denial | Executed in baseline | **No valid a10 row** (zero jobs ×3) |

**Historical (not scored as a10 live results):** SQLite integrated characterization (`integrated_metrics.json`), Postgres a9 distributed JSON (`distributed_postgres_a9.json`), and pre-v4 **L04** artifacts — preserved under `METRICS_COMPARISON.json` → `historical_characterization`.

### Postgres + Temporal (a10 production-shaped path)

| Item | Result |
|------|--------|
| `temporal_compat` shim | **Removed** — native a10 runtime |
| External `nalvis_worker` + scoped queues | **Required** for postgres handoff |
| Per-call `asyncio.run` publisher handoff | **In use** (`live_cluster.py`) |
| Activity execution | Postgres jobs call **`execute_job_type` directly** (deterministic connector path; **not** Agents SDK LLM `ok` shortcut) |

---

## Multi-agent / dependency results

- **I10 (SQLite characterization):** `nalvis_requires` — downstream **held** until upstream PASS.
- **W01–W08 tail (a10):** Director plans include `effect_prerequisites` → `nalvis_requires` on Gmail (`run_fault_eval.W_seq`). Observed: on middle **calendar** fault, Gmail stays **`queued` / `running`** with **`mail_sent`: 0** in harness snapshots — **no** baseline-style completed send in the same observation window. **Caveat:** many W rows exited `wait_jobs` with Gmail still **running** (Postgres activity timeout / approval backlog); treat hold behavior as **supported but latency-incomplete**, not full baseline W-series PASS/FAIL parity.

## Integration verification (Director + contracts + routing)

| Check | Finding |
|-------|---------|
| Dependency propagation | `enrich_effect_prerequisites` / `nalvis_requires` present on materialized W-series Gmail jobs in artifacts (`preserved_plan` / job payloads). |
| Contract observable fields | v4 **PASS** fields omit calendar **start/end** and Gmail **body**; markers + summary/to/subject only. |
| Unresolved operations in AgentSuite | Jobs left **`running` / `queued` / `blocked_for_approval`** appear in API snapshots when Nalvis/activity budget exhausted — not silently promoted to succeeded. |
| `execute_job_type` routing (Postgres) | Intentional bypass of Agents SDK LLM executor for integrated types; connectors still run via Nalvis adapter — agent LLM path remains for non-integrated job types. |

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

**a10 integration** (`97f67cb`): Nalvis module, vendor a10 wheel, postgres/temporal glue, v4 contracts, live scripts (see that commit). **Final evaluation delta** (`97f67cb..4685e13`): **37 files**, **+7986 / −683** lines (tail evidence, budget reconciliation, aggregate/comparison, report). Cumulative branch scope vs baseline tag remains larger (includes a8/a9 characterization assets); external reviewers should anchor on **`4685e13`** for live fault evidence.

| Class | Examples |
|-------|----------|
| Runtime installation | a10 wheel in `vendor/nalvis/`, `pyproject.toml` extra `nalvis-runtime==0.1.0a10` |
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

1. **L09** — no valid a10 live row (zero jobs ×3); auth-denial path **not** re-characterized on providers.
2. **L08 / L10** — partial reps (`L08-r3`, `L10-r2`) incomplete; cross-run / recovery **not** conclusive.
3. **W05** — branch/join states recorded but **not** clean concurrent-401 evidence.
4. **Gmail recipient** delivery unobserved; many downstream jobs still **running** at harness timeout.
5. **Contract field gap** — calendar times and mail body not asserted in v4 PASS facts.
6. **API 503 / approval backlog** during tail — mitigated via retries; adds observational skew.

---

## Reproducible commands

```powershell
cd e:\agentsuite
git checkout experiment/nalvis-live-integration
git rev-parse agentsuite-live-baseline-v1.2

python -m pip install ./vendor/nalvis/nalvis_runtime-0.1.0a10-py3-none-any.whl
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
# Terminal C (Postgres scheduler only): python -u scripts/nalvis_live/nalvis_worker.py
$env:NALVIS_BACKEND='postgres'
$env:NALVIS_EXTERNAL_WORKERS='true'
$env:LIVE_FAULT_ENABLED='1'
python -u scripts/nalvis_live/run_live_benchmark.py
python scripts/nalvis_live/reconcile_budget.py
python -u scripts/nalvis_live/run_a10_tail.py
python scripts/nalvis_live/aggregate_live_fault.py
python scripts/nalvis_live/build_comparison.py
```

---

## Final source audit (existing evidence only)

### 1. L06-r3 — application `succeeded` vs “observer unavailable”

| Layer | L06-r3 (`L06-r3-20261208T065424Z.json`) |
|-------|------------------------------------------|
| **Harness fault (`L06`)** | Injects **`validate_job` only** (`fault_hooks.wrap_validate_job`); comment states **Nalvis independent observers remain active**. Does **not** disable `observe_live` / GitHub REST. |
| **Nalvis / provider execute** | `github.create_issue` completes; **`after.count = 1`**; `independently_confirmed_mutations = 1`. |
| **Application job row** | **`succeeded`** — `execute_job_activity` transitions to succeeded when `result.ok` is true (`activities.py`), **without** requiring Validation Agent PASS. |
| **Validation Agent** | Verdict **`NO_EVIDENCE`**: `Missing required evidence fields: issue_number, issue_url` on `evidence_refs` (connector did not populate URLs). **Not** the injected string `Injected verification unavailable…`, so the L06 validate hook may not have been active on the validation activity path for this row. |
| **Harness classification** | `unknown_outcome: true` — mutation + app-level verification gap. |

**Conclusion:** The scenario demonstrates **execute success + independent GitHub confirmation + application validation not PASS**, not “Nalvis observer unavailable.” Treat as **application integration / status-mapping** (job terminal state decoupled from validation), plus **evidence_refs population** gap.

### 2. v4 Effect Contracts — calendar times and Gmail body

| Item | Finding | Minimal correction (AgentSuite side) | Nalvis wheel |
|------|---------|----------------------------------------|--------------|
| `CONTRACT_FIELDS` | `calendar.create_event`: `receipt, summary, calendar_id, operation` only | Add **`start`, `end`** to `registry.CONTRACT_FIELDS`; extend `observe_calendar_event` return facts with ISO times from listed events; bind **v5** or bump v4 manifest | No change required in vendor wheel for customer bindings |
| | `gmail.send_email`: `receipt, to, subject, operation` only | Add **`body`** (or hashed body) to fields; assert in `observe_gmail_sent` after fetch | Same |
| `params_for` | Already passes **`start`/`end`** (calendar) and **`body`** (Gmail) | Wire fields into observe + verdict comparison in `distributed.py` | — |

**Conclusion:** Missing assertions are **customer-side v4 contract / observe_live completeness**, not a demonstrated Nalvis runtime defect.

### 3. W-series — explicit holds vs infrastructure delay

Evidence: latest **20261208** tail artifacts; job snapshots at `wait_jobs` exit.

| Pattern | Interpretation | Examples |
|---------|----------------|----------|
| Gmail **`queued`/`running`**, **`sender_confirmed.count = 0`**, middle calendar **`failed`** | Consistent with **dependency not satisfied** + **no premature send** in observation window | **W01–W03, W06** (most reps) |
| Gmail **`running`**, calendar **`failed`**, still **0** sends | **Ambiguous**: may be hold **or** Temporal/Nalvis handoff still in flight when harness returned | W01 r2–r3, W02 all reps |
| Validation API snapshots (`decision: held`, `nalvis_status: pending`, `gate_decision` history) | **Explicit Nalvis hold** on Gmail jobs (workspace validation records bundled in L06 artifact poll) | Present on held Gmail validations; **not** attached to every W-series job JSON |
| Calendar **`failed`** + `nalvis lifecycle failed status=uncertain` | **Integration/lifecycle mapping**, not a documented hold | W01 r2 job row |
| API **503** / jobs stuck **`running`** past grace | **Infrastructure / timeout** | Tail log; L10-r2, W05 branch B |

**Conclusion:** **No baseline-style completed Gmail send** on W01–W04/W06/W08 tail rows when middle failed (**0** sender confirms). **`running`** at exit **must not** be scored as proven Nalvis hold without `pending`/`decision:held` on the same job.

### 4. Branch continuation and downstream release

| Scenario | Demonstrated? | Evidence |
|----------|---------------|----------|
| **W05** parallel branches | **Partial** — branch A often **succeeded**; branch B frequently **`running`** at snapshot | `W05-r*-20261208*.json` |
| **Join / downstream release** | **Not** as native AgentSuite gate — harness **separate join run** (`dependency_model.native_agent_suite_join_gate: false`) | All W05 artifacts |
| **Join Gmail with both branches failed** | **W05-r1/r2**: join job **`failed`** but **sender confirmed 1 message** (join body cites both branch markers) — downstream **did send** via harness-initiated join | **Not** evidence of safe hold |
| **W01–W04 downstream after middle fail** | **No sender-confirmed release** in tail | 0 `mail_sent` in harness summaries |
| **L10-r2** stop/resume (W07 analogue) | **Not demonstrated** — jobs still **`running`/`queued`**, **0** provider mutations | `L10-r2-20261208T065804Z.json` |

### 5. Confirmed Nalvis runtime defects vs application integration issues

**No confirmed Nalvis 0.1.0a10 wheel defect** was isolated in this audit (no vendor changes; behavior read from existing artifacts + glue source).

| Class | Issue | Severity |
|-------|-------|----------|
| **Application integration** | Job **`succeeded`** when execute returns `ok=true` despite Validation **`NO_EVIDENCE`** (L06) | Correctness / semantics |
| **Application integration** | **`evidence_refs`** missing `issue_url` / `issue_number` after successful GH create | Drives validation false negatives |
| **Application integration** | v4 **`CONTRACT_FIELDS`** omit calendar **start/end** and Gmail **body** | Oracle gap vs intended observables |
| **Application integration** | **`uncertain`** Nalvis lifecycle surfaced as calendar **`failed`** | UX / triage |
| **Harness / ops** | W05 join model; API 503; `wait_jobs` exit with **`running`** | Skews W/L timing evidence |
| **Not shown** | Full **L09** auth denial on providers; clean **W05** 401; conclusive **L08/L10** recovery | Coverage gaps |

---

## Final assessment (external technical evaluation)

**Confirmed on live providers (partial denominator):** Postgres+Temporal + external workers; **0** unintended duplicate writes on valid rows; **L04** false-success closed on authoritative artifact; lost-response **L01–L03** exercised; **W01–W04/W06/W08/NL** Director plans with prerequisites materialized; **65/100** mutation budget reconciled.

**Unresolved correctness (do not over-claim):** **L09** absent; **L08/L10** incomplete; **L06** app/validation split; **W05** join sends under failed branches; **running** vs **`held`** ambiguity on Gmail; v4 field assertions incomplete.

**Readiness:** Suitable for **external technical evaluation** of Nalvis embedded integration **with explicit partial-coverage and semantics caveats** — package **`4685e13`**, `METRICS_COMPARISON.json` (`a10_live_comparative` + `final_audit`), and raw `reports/experiment/nalvis-live/raw/fault/`.

---

## Recommendations

**For Nalvis runtime:** a10 native `continue_as_new` and session advisory locks validated in credential-free repro; monitor activity timeout vs observe latency under live GitHub list pagination.

**For external evaluation:** Remaining gap is primarily **L09** and conclusive **L08/L10** recovery under stable API (budget **35** attempts remain). Final comparison artifact: `METRICS_COMPARISON.json` (`a10_live_comparative`).

**No push / merge / deploy** from this branch unless separately approved.