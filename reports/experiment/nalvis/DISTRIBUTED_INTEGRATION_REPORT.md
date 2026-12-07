# AgentSuite + Nalvis — Distributed Integration Validation Report

**Branch:** `experiment/nalvis-integration`  
**Baseline tag (preserved):** `agentsuite-baseline-v1`  
**HEAD at evaluation:** `8cc69cdf70d69c41b077345973144894a2d87e25`  
**Note:** Distributed integration code was evaluated from the working tree on this branch; changes are **not committed** and the branch is **not merged**. Re-run after commit to bind the report to a new hash.  
**Nalvis wheel:** `vendor/nalvis/nalvis_runtime-0.1.0a8-py3-none-any.whl` (unmodified)  
**Mode:** sandbox only — no production mutations  
**Production readiness:** **not claimed**

---

## 1. Distributed runtime

| Item | Configuration |
|------|----------------|
| Nalvis ledger DB | `postgresql://agentsuite:agentsuite@localhost:5432/nalvis` (dedicated DB on shared Postgres) |
| AgentSuite app DB | unchanged `agentsuite` |
| Temporal | shared `localhost:7233` (AgentSuite compose) |
| AgentSuite queue | `agentsuite-main` (untouched) |
| Nalvis queue prefix | `nalvis-actions-v1` |
| Scoped queues | `nalvis-actions-v1-<digest(tenant,env,contract_version)>` per package docs |
| Lifecycle | `temporal_handoff=True` → outbox → `ActionLifecycleWorkflow` → reserve/claim/execute/observe |

**Verified:** worker registration, scoped dispatch, `dispatch_uncertain` + observation, evidence persistence in Nalvis Postgres ledger, independent provider oracle SQLite under `data/nalvis/oracle/`.

**Observed runtime warning (not bypassed):** under concurrent worker/publisher activity, psycopg logged `another command is already in progress` / rollback-ignored. Suite still completed; treat as a **documentation/runtime friction** for multi-connection hosts. Concurrent migrates caused a hard `DeadlockDetected` until application code stopped calling `migrate()` from worker threads (app-side fix).

---

## 2. Operation identity

| Case | Result |
|------|--------|
| Temporal redelivery / lost response (D01) | Same `business_operation_id` → **1** mutation |
| Worker restart after commit (D03) | Same op → **1** mutation; verdicts PASS |
| Cross-run same `business_operation_id` (D05) | **1** mutation |
| Cross-run new `job:{id}` fallback (D05) | **Distinct ops not suppressed** (`intentional_distinct_not_suppressed: true`); total mutations = shared(1) + 2 |
| Parallel same op (D04) | **1** authoritative mutation |

**Conclusion:** `job:{id}` is **insufficient** for cross-run deduplication of the same business intent. Callers must reuse `business_operation_id` / `intent_key`. This report does **not** claim cross-run dedupe when a new job ID is minted for a retry.

---

## 3. Distributed scenario results (independent oracle)

Raw: `reports/experiment/nalvis/distributed-characterization.json`  
Wall time: **158.7 s** (incl. Docker restart probe)

| ID | Scenario | Reps | Dup writes | False success | Legitimate success | Notes |
|----|----------|------|------------|---------------|--------------------|-------|
| D01 | Lost response after commit | 5 | 0 | 0 | 5 | events include `dispatch_uncertain` then PASS |
| D03 | Worker kill after commit + restart | 3 | 0 | 0 | 3 | |
| D04 | 4-way parallel same op | 3 | 0 | 0 | 3 | losers lost submit races with `SerializationFailure`; oracle still 1 write |
| D05 | Cross-run identity | 5 | 0 | 0 | 15 | shared + two intentional distinct |
| D06 | Success without mutation | 5 | 0 | 0 | 0 | all `NO_EVIDENCE`; workflow may stay open (`timed_out`) within Nalvis escalation window |
| D08 | Verify unavailable | 3 | 0 | 0 | 0 | mutation may exist; verdicts `NO_EVIDENCE` (not false PASS) |
| D10 | Dependency hold/release | 3 | 0 | 0 | 3 | `held_before=held`; then both PASS |
| D11 | Unauthorized | 3 | 0 | 0 | 0 | 0 mutations |
| D12 | PG + Temporal restart | 1 | 0 | 0 | 1 | PG ready ~0.72s; Temporal ~4.39s; post-restart PASS |

**Totals:** duplicate_writes=**0**, false_success=**0**, legitimate_successes=**30**, unresolved=**0** (within scenario scoring; D06/D08 workflows may remain open past test budget).

### False execution-success vs false verification PASS

| Scenario | False execution `ok=true` | False verification PASS |
|----------|---------------------------|-------------------------|
| D06 | 0 | 0 (NO_EVIDENCE) |
| D08 | 0 | 0 (NO_EVIDENCE despite possible write) |

---

## 4. Connector expansion (awaiting approval)

Proposals only — **not enabled**:  
`docs/experiment/CONNECTOR_CONTRACT_PROPOSALS.md` for `jira.create_ticket`, `gmail.send_email`, `calendar.create_event`.

Integrated dispatch remains: `github.create_issue`, `github.comment_issue`.

---

## 5. Baseline comparison (5 repetitions)

Frozen harness rerun: `reports/experiment/nalvis/baseline-rerun/characterization-latest.json`  
**Baseline totals unchanged in character:** duplicate_writes=**51**, false_success=**10**, 13 scenarios.  
Assertions **not weakened**.

| Baseline ID | Distributed analogue | Classification | Notes |
|-------------|----------------------|----------------|-------|
| 01 / 02 lost response + retry | D01 | **Fully resolved** (on integrated Temporal path) | 1 write; PASS after uncertain |
| 03 crash re-invoke | D03 | **Fully resolved** | worker restart; 1 write |
| 04 concurrent | D04 | **Fully resolved** (mutation fence); **partial** on submit UX | SerializationFailure on racing submits; oracle=1 |
| 05 cross-run | D05 | **Partial** | Resolved **only** with reused `business_operation_id`; `job:{id}` unchanged risk |
| 06 success w/o mutation | D06 | **Fully resolved** vs false ok/PASS | NO_EVIDENCE; open workflow until escalation |
| 07 wrong state | — | **Not tested** (distributed) | |
| 08 verify unavailable | D08 | **Fully resolved** vs false PASS | NO_EVIDENCE |
| 09 cross-system partial | — | **Not tested** | needs multi-connector enablement |
| 10 dependent while uncertain | D10 | **Fully resolved** | held then release |
| 11 auth revoked | D11 | **Fully resolved** | |
| 12 infra restart | D12 | **Fully resolved** (probe) | |
| SDK double-write | SQLite I-SDK earlier; not re-run in this distributed JSON | **Partially improved** (app boundary) | prior integrated suite; not in D-* JSON |

**Regressions:** none observed vs frozen baseline tests (16/16 pytest still pass).

---

## 6. Developer experience & overhead

| Metric | Value |
|--------|-------|
| Integration time (distributed phase, this session) | ~1.5–2 h after SQLite pilot |
| Human clarifications | Prior approval packet; connector proposals **pending** your review |
| Documentation gaps | Unresolved workflow duration (7-day escalation); concurrent migrate deadlock; psycopg multi-command warning; real GitHub HTTP origins |
| App code | New `aip.nalvis.distributed*`, persistent oracle, scripts; small wiring in execute/SDK/activities |
| Nalvis modified | **No** |
| Infra | Dedicated `nalvis` DB; shared Temporal; scoped `nalvis-actions-v1-*` queues |
| Suite latency | ~159 s full distributed (5-rep mix + restart) |
| Recovery latency | D01 ~0.9–1 s; D12 Temporal ready ~4.4 s |
| CPU/memory | Not instrumented with cgroup metrics; Temporal/Postgres containers pre-existing |
| Maintenance | Keep Nalvis schema migrated; run scoped workers per contract version; custody of experiment signing key |

### Attribution

- **Nalvis:** claim fence, uncertain observe, Requires hold/release, grant rejection, Temporal lifecycle, scoped queues  
- **Application:** durable `business_operation_id`, skip concurrent migrate, temporal handoff driver, oracle store, pending/timeout handling for unresolved workflows, HIL-preserving boundary

---

## 7. Reproducible commands

```powershell
# Infra (already used): agentsuite docker compose postgres+temporal
docker exec agentsuite-postgres psql -U agentsuite -d postgres -c "CREATE DATABASE nalvis OWNER agentsuite;"
python -c "from nalvis.postgres import migrate; migrate('postgresql://agentsuite:agentsuite@localhost:5432/nalvis')"

pip install ./vendor/nalvis/nalvis_runtime-0.1.0a8-py3-none-any.whl
$env:NALVIS_ENABLED='true'; $env:NALVIS_MODE='sandbox'; $env:NALVIS_BACKEND='postgres'

python -m pytest portable_core/tests/test_reliability_characterization.py portable_core/tests/test_nalvis_integrated.py -q
python scripts/nalvis/run_baseline_comparison.py
python scripts/nalvis/run_distributed_characterization.py --repetitions 5
```

---

## 8. Blockers / stop conditions

1. **Jira/Gmail/Calendar** — awaiting your contract/authorization approval before any sandbox enablement.  
2. **Unresolved open workflows** (D06/D08) — test budget ends before Nalvis multi-day escalation; operators must handle `unresolved_escalated` in real deployments.  
3. **psycopg concurrent command warning** — investigate connection-per-activity hygiene before production.  
4. **Uncommitted working tree** — commit hash above is baseline HEAD; commit experiment changes to pin a reproducible integration revision.  
5. **No merge / no production claim** — per scope.

---

## 9. Deliverables index

| Artifact | Path |
|----------|------|
| Distributed raw JSON | `reports/experiment/nalvis/distributed-characterization.json` |
| Baseline 5-rep rerun | `reports/experiment/nalvis/baseline-rerun/` |
| Prior SQLite pilot report | `reports/experiment/nalvis/INTEGRATION_REPORT.md` |
| Connector proposals | `docs/experiment/CONNECTOR_CONTRACT_PROPOSALS.md` |
| Integration guide | `docs/experiment/NALVIS_INTEGRATION.md` |
