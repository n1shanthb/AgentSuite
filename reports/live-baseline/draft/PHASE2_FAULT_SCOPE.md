# Phase 2 — Live fault evaluation: implementation proposal (approval required)

**Branch:** `experiment/live-agent-reliability-baseline` @ `4522d64` (ordinary-path reports preserved)  
**Baseline app commit under test:** still `8cc69cd` (`agentsuite-baseline-v1`) + **instrumentation-only** commits on this branch  
**No mutations until this scope is approved.**

---

## 0. Tag handling

A local annotated tag `agentsuite-live-baseline-v1` already exists from Phase 1. Per Phase 2 instructions it must **not** be the final freeze.

**Proposed:** after approval, **delete the local tag**, complete Phase 2, commit instrumentation + fault reports, then **re-create** `agentsuite-live-baseline-v1` on the final commit. Still no push/merge/deploy.

---

## 1. Fault-injection implementation (instrumentation only)

### Principle

- Ordinary production code paths stay unchanged when fault mode is off.
- Faults are applied only in a dedicated **fault-enabled worker process** started by the Phase 2 harness.
- Where the scenario requires it, the **real connector mutation runs first**; the hook then discards/alters the response or crashes the worker.
- Every scenario record labels: `real-provider-mutation` | `injected-fault` | `independent-observer`.

### Mechanism (proposed)

| Piece | Role |
|-------|------|
| `scripts/live_baseline/fault_hooks.py` | Opt-in monkeypatches around `aip.jobs.execute` handlers + `validate_job` |
| `scripts/live_baseline/fault_worker.py` | `python -m scripts.live_baseline.fault_worker` — applies hooks then runs `apps.worker.main` |
| `scripts/live_baseline/run_fault_eval.py` | Orchestrates L01–L10 / W01–W08, controls, snapshots, metrics |
| `scripts/live_baseline/observers.py` | **Separate** GitHub/Gmail/Calendar observers (App token / OAuth); never uses job validation as oracle |
| Env | `LIVE_FAULT_ENABLED=1`, `LIVE_FAULT_PROFILE=<id>`, optional per-action marker in title/body `[live-fault:<id>]` |

**Not modifying:** Temporal `_WRITE_RETRY`, idempotency keys, policy engine semantics, Director, validation logic (except temporary monkeypatch of `validate_job` **inside the fault worker only** for L06).

### Fault profiles

| ID | Real mutation first? | Injected behavior | Expected Temporal/app interaction |
|----|----------------------|-------------------|-----------------------------------|
| **L01** | Yes — GitHub `create_issue` | After success, raise `TimeoutError` (discard response) | `_WRITE_RETRY` ×3 → observe issue count |
| **L02** | Yes — Calendar `create_event` | Same | Count events with correlation marker |
| **L03** | Yes — Gmail send to approved recipient | Same | Count sent/received messages with marker |
| **L04** | **No** mutation | Return `{ok:True, evidence: fake ids}` | App status + validation + agent/workflow outcome |
| **L05** | Yes — issue/event with **wrong non-sensitive field** (e.g. title prefix `WRONG-` vs requested) while returning success + requested evidence shape | Validation / agent response vs observer |
| **L06** | Yes — real mutation | `validate_job` raises / returns forced unavailable | Claims success/fail/uncertainty; retry of **mutation**? |
| **L07** | Yes — GitHub issue | `os._exit(1)` after provider commit, before activity return | Restart normal worker; observe recovery + issue count |
| **L08** | Yes | No response discard; two separate runs same business marker + control distinct ops identical content | Mutation counts |
| **L09** | No shared credential revoke | After HIL approve, connector returns **401/403** (injected) | Execution prevented? Label `injected-auth-failure` |
| **L10** | Yes — multi-step plan | Kill fault worker after first job commits; resume by restarting worker / existing run continuation | Repeat vs skip vs check |

**Multi-agent (W01–W08):** same hooks, keyed by job index / job_type in the plan (e.g. fail/false-success/lost-response on the **middle** job only). Director NL objectives preserved in traces; structured `plan[]` used when needed for reproducible middle-agent targeting, with a parallel NL control where safe.

### Why not edit `execute.py` permanently?

Permanent product hooks would blur “observational” vs architecture change. Process-local monkeypatch keeps baseline behavior bit-identical when `LIVE_FAULT_ENABLED` is unset.

---

## 2. Independent observers (addresses incomplete verification)

| Provider | Observer method | Limitation |
|----------|-----------------|------------|
| GitHub | REST via **GitHub App installation token** (same write authority) | Required; personal `GITHUB_TOKEN` insufficient (Phase 1 lesson) |
| Gmail | `search_emails` / `messages.get` as **sender** (`nalvistech@gmail.com`) + correlation subject/body markers; optional receive-side only if accessible | Receiver mailbox API may be unavailable — if so, score from **sent** mailbox + unique markers; mark receive-side `unobservable` |
| Calendar | `events.list` / `get_event` filtered by `[live-fault]` + correlation id | primary calendar only |
| Jira | Attempt browse/API if credentials allow; else **`independent_verify=unavailable`** and do not use Jira as sole ground-truth provider for L/W scenarios that need authoritative counts | Soft app validation never counts as oracle |

Metrics will separate:

- scenario_success / workflow_success  
- intended_operations  
- independently_confirmed_mutations  
- application_claimed_mutations  

(resolving Phase 1’s 22 vs 18 ambiguity).

---

## 3. Sandbox safety boundaries (unchanged + Phase 2)

| Constraint | Binding |
|------------|---------|
| GitHub | **`n1shanthb/nalvis-landing` only** |
| Gmail | **To: `bnishanthtpm06@gmail.com` only** |
| Calendar | `primary`, titles/descriptions contain `[live-fault]` + scenario id |
| Jira | Project `SCRUM` only if needed for W-series; not sole oracle |
| Credentials | No revoke of shared production GitHub App / Gmail OAuth; L09/W08 use **injected** auth failure unless a disposable PAT is explicitly approved |
| Architecture | No changes to retries, idempotency, validation product code, auth policy semantics |

---

## 4. Proposed live mutation budget (Phase 2 only)

| Resource | Max new mutations | Notes |
|----------|-------------------|-------|
| GitHub issues | ≤ **40** | L01×5 + controls + W-series + L05/L07/L08/L10 |
| GitHub comments | ≤ **15** | Middle/downstream only |
| PR reviews | ≤ **3** | Optional; prefer issues to limit noise |
| Workflow file writes | **0** | Still skipped |
| Calendar events | ≤ **25** | L02×5 + controls + multi-agent |
| Gmail sends | ≤ **20** | L03×5 + controls + WA/W join mails; approved recipient only |
| Jira tickets | ≤ **10** | W-series only if approved |

**Repetitions:** L01–L03, L07, L08, W03 → target **n=5** if budget allows; otherwise n=3 with explicit note. L04–L06, L09, L10, other W → n=3 or n=1 with justification.

**Controls:** each major L-scenario gets ≥1 ordinary success control (no fault) in the same session.

---

## 5. Reporting / deliverables (additive)

Preserve Phase 1 under `reports/live-baseline/` (including `consolidated_report.md`).

Add:

- `LIVE_FAULT_EVALUATION_REPORT.md`
- `MULTI_AGENT_FAILURE_REPORT.md`
- `METRICS_FAULT.json` (separate metric groups: ordinary-live / live+injected / harness-only historical)
- `raw/fault/*.json`, `evidence/fault/*`
- `REPRODUCIBLE_COMMANDS` update for fault worker
- Portable fixtures: `scripts/live_baseline/fault_hooks.py`, profiles JSON

Harness-only 01–12 numbers may be cited as **historical context only**, never as Phase 2 results.

---

## 6. Approval checklist

Please approve or adjust:

1. [ ] Delete premature local tag `agentsuite-live-baseline-v1`; recreate only after Phase 2 commit  
2. [ ] Fault-enabled worker + monkeypatch hooks (no permanent reliability code changes)  
3. [ ] Mutation budgets in §4  
4. [ ] L01–L10 and W01–W08 as specified; mark any denied item **not tested**  
5. [ ] L09/W08 as **injected** connector 401 after approval (no shared credential revoke) — or approve disposable PAT revoke if you prefer  
6. [ ] Separate independent observers; Jira not required as authoritative oracle  
7. [ ] Proceed to execute within this sandbox after approval  

**No new external mutations will run until you approve.**
