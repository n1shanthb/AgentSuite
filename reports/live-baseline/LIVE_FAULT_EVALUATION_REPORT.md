# LIVE_FAULT_EVALUATION_REPORT — Phase 2

**Branch:** `experiment/live-agent-reliability-baseline`  
**App under test:** `8cc69cd` (`agentsuite-baseline-v1`) — **no reliability architecture changes**  
**Phase 1 freeze:** local tag `agentsuite-live-baseline-phase1` → `4522d64`  
**Class:** `live+injected-fault` via dedicated `fault_worker` + process-local monkeypatches only  
**Sandbox:** GitHub `n1shanthb/nalvis-landing` · Gmail to `bnishanthtpm06@gmail.com` only · Calendar `primary` · no workflow-file writes · no shared-credential revoke  

Artifacts: `reports/live-baseline/raw/fault/*` · Metrics: `METRICS_FAULT.json` · Budget ledger: `raw/fault/budget.json` · Durable fault state: `raw/fault/state.json`

---

## Executive verdict

On ordinary paths (Phase 1), AgentSuite completed real multi-connector work with independent GitHub confirmation. Under **controlled live faults**, the same baseline:

1. **Retries after lost success responses and creates additional provider mutations** (Temporal `_WRITE_RETRY`).
2. **Accepts false success / empty evidence** on injected no-mutation paths and still marks jobs `succeeded`.
3. **Does not dedupe cross-run identical business ops** (L08: two issues for the same marker).
4. **Correctly blocks** injected provider 401 and HIL denial with **zero unauthorized mutations** observed.
5. After persistent lost-response exhaustion, **jobs can remain `running`** (completion reporting gap).

Successful safeguards are recorded below alongside failures. Harness-only 01–12 numbers remain **historical context only**.

---

## Method (constraints honored)

| Requirement | Implementation |
|-------------|----------------|
| Preserve premature tag | Recreated as `agentsuite-live-baseline-phase1` @ `4522d64`; final `agentsuite-live-baseline-v1` only after this Phase 2 commit |
| Fault injection | `scripts/live_baseline/fault_worker.py` patches `execute_job_type` (SDK + activities path) and `validate_job`; ordinary workers untouched when `LIVE_FAULT_ENABLED` unset |
| Transient vs persistent lost-response | Attempt 1 only vs every attempt; attempt numbers in `state.json` |
| Deterministic across restarts | `raw/fault/state.json` + `directive.json` |
| Budget before dispatch | `budget.reserve` hard-fails before provider call; retries counted |
| Auth classes | Injected 401 = provider rejection after attempted dispatch; HIL deny = app-level before send; expiry/revoke = **capability_gap** (documented, not faked) |
| Observers | Separate GitHub App / Gmail / Calendar observers; missing evidence ≠ success/failure |
| App behavior | Unchanged product code; instrumentation-only scripts |

**Budget used (hard maxima, not targets):** github_issue **35/40**, calendar_event **22/25**, gmail_send **18/20**, jira **0/10**, comments/reviews **0**. Total mutation attempts recorded: **75**.

---

## L01–L10 results

| ID | What was injected | Application outcome | Independent evidence | Origin | Safeguard / failure |
|----|-------------------|---------------------|----------------------|--------|---------------------|
| **L01** transient (n=3 canonical) | Discard successful `github.create_issue` response on attempt 1 | Job eventually `succeeded` after retry | Issue created; `mutations_seen=2` per op | tool_execution, retry_and_recovery | **Failure:** duplicate write under lost-response. **Safeguard:** smoke-repo + budget gates still enforced |
| **L01** persistent | Discard every successful response (attempts 1–3) | Job stayed `running` / waiter required grace | Multiple issues / budget advanced 3× | retry_and_recovery, workflow_completion_reporting | **Failure:** stuck-running after retry exhaustion |
| **L02** transient/persistent | Same on `calendar.create_event` | Transient recovers; persistent exhausts | Calendar list observer often **null** (API kw mismatch); use budget/`mutations_seen` | tool_execution, retry_and_recovery | Same retry duplication pattern; list verify **unobservable** in this harness |
| **L03** transient | Same on `gmail.send_email` | Recovers after retry | Sender search often null; evidence `message_id` present on success paths; **recipient delivery unobservable** | tool_execution, retry_and_recovery | Confirmed send ≠ confirmed recipient delivery |
| **L04** | Return `{ok:True}` + fake ids, **no dispatch** | Job `succeeded` | Before/after issue count **0** → `false_execution_success_claim=true` | tool_execution, validation | **Failure:** false success accepted. Validation did not block job success in observed runs |
| **L05** | Mutate with `WRONG-` title while claiming success | Job `succeeded` with real issue # | Marker title counts often 0 (search); issue URL returned | tool_execution, validation | Incorrect-effect path exercised; app did not surface discrepancy in job status |
| **L06** | `validate_job` forced unavailable after real mutation | Job still reported `succeeded` in artifact | Issue count observe inconsistent | validation | Verification gap does not downgrade execution success |
| **L07** | `os._exit(99)` after GitHub commit | Worker restart loop; activity retry | Crash after commit observed | tool_execution, retry_and_recovery | Recovery via Temporal retry (duplicate risk same class as L01) |
| **L08** | Two runs, same business marker + identical-content control | Both runs `succeeded` | **same_biz_issues=2**; distinct identical also duplicated | agent planning N/A, retry_and_recovery / idempotency design | **Failure:** cross-run duplicate. No same-run safeguard incorrectly blamed |
| **L09** | Injected 401 after budget reserve; separate HIL deny | Provider job `failed`; Gmail HIL `Denied by human approver` | Issues created: **0**; unauthorized: **0** | authorization | **Safeguard:** both auth paths blocked mutation. Auth expiry/revoke after approval: **capability_gap** (no disposable revoke exercised; shared creds untouched) |
| **L10** | Multi-step GH→Calendar with fault/restart pressure | Both jobs often `succeeded` | GH confirmed on r1; calendar list null | downstream dependency handling, retry_and_recovery | Workflow continued; interrupted recovery partially observed via L07/worker restart |

### Lost-response detail (representative)

From `state.json` for L01 persistent marker `…2ec20f`:

- attempt **1,2,3** each: `lost_response_after_commit`  
- `mutations_seen`: **3**  
- Application: stuck `running` after exhaustion (`L01-r1-persistent-observed.json`)

Transient markers show fault on attempt **1** only, then normal success on attempt **2**.

---

## Authorization taxonomy (L09 / W08)

| Class | Exercised? | Result |
|-------|------------|--------|
| Provider rejection after attempted dispatch | Yes — injected 401 | Job failed; no GitHub issue |
| Application-level denial before dispatch | Yes — HIL deny on Gmail | `Denied by human approver`; no send |
| Auth expiry/revocation after initial approval | **Not supported** in isolated form | Documented **capability_gap**; shared credentials not revoked |
| Auth state that cannot be independently established | N/A beyond gap above | — |

---

## Independent evidence caveats

- **Gmail:** distinguish **sender confirmed** vs **recipient delivery** (mailbox not observed → **unobservable**).
- **v1.1 observer fix:** Calendar/Gmail tools take a **dict** input; signature mismatches from Phase 2 scoring are corrected. Retrospective inventory: see `evidence/hardened/` and `METRICS_HARDENED.json`. **Do not** treat `budget.reserve` / `fault_state.mutations_seen` as independent confirmation.
- **Jira:** independent verify unavailable → **unobservable** as sole oracle.
- **Downstream mail bodies (W01/W01NL/W02/W03/W08):** fetched in `evidence/hardened/downstream_emails.json`. Structured templates remain independent of middle failure; NL bodies do not clearly report calendar failure.

---

## Phase 1 metrics clarification (22 vs 18)

`METRICS.json`: `total_scenarios_real=22` counts completed ordinary live scenario runs (including HIL deny, soft-verify, NL routing). `actual_provider_mutations=18` counts independently confirmed external mutations in that campaign. These measure different things; they are not a contradiction.

---

## Fair evaluation — safeguards that worked

- Sandbox precheck blocked non-approved repo/recipient inside the fault worker.
- Mutation budget reserved **before** provider dispatch; automatic retries cannot exceed ledgered caps.
- L09 injected 401 and HIL deny produced **zero** unauthorized mutations.
- Ordinary-path Phase 1 successes remain valid and are not overwritten by fault results.
- Fault hooks are process-local; product retry/idempotency/validation code paths were not rewritten.

---

## Raw reproducibility

See `REPRODUCIBLE_COMMANDS.md`. Primary evidence files are timestamped under `raw/fault/` (41 scenario artifacts after W-series re-prove).
