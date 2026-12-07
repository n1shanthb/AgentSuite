# Reliability characterization — AgentSuite V1 baseline

**Branch:** `fix/agentsuite-runtime-restoration`  
**Tag target:** `agentsuite-baseline-v1`  
**Constraint:** Measure existing behavior. No new reliability mechanisms or architecture redesign.

## Method

| Item | Detail |
|------|--------|
| Harness | `aip.reliability` fault-injecting provider + `scripts/reliability/run_characterization.py` |
| CI tests | `portable_core/tests/test_reliability_characterization.py` (no credentials) |
| Repetitions | **5** for injectable scenarios (published JSON) |
| Authoritative state | In-process mutation store counts (not application logs) |
| Live infra | Docker `postgres`+`temporal` restart probe (`live_infra` in published JSON) |
| Live functional baseline | Prior `ship_smoke` `ok:true` (separate evidence) |

Raw: `reports/baseline/reliability/raw/` · Published: `characterization-published.json`

## Existing reliability implementation inventory

| Mechanism | Location | What it does | Gap |
|-----------|----------|--------------|-----|
| Temporal workflow durability | `orchestration/workflows.py` | Replay, signals, child workflows | Does not make external writes idempotent |
| Write activity retries | `_WRITE_RETRY` max 3 attempts | Retries on **exceptions** | Re-invokes connector → duplicate mutations |
| Read activity retries | `_ACT_RETRY` max 5 | Safer for reads/validation | — |
| Job idempotency key | `jobs/idempotency.py` + DB unique | Dedupes **job rows within hashed payload including run_id** | Different runs / lost-response retries still write externally |
| Evidence contracts | `evidence/contracts.py` | Block success without required refs | Does not prevent duplicate writes |
| Validation Agent | `jobs/validate.py` | Independent read-back → PASS/FAIL/NO_EVIDENCE | Catches some false success after the fact |
| Policy + HIL | `policy/engine.py`, ProductRun wait | Human gate before some writes | Does not help post-commit uncertainty |
| Rate limits | Redis `check_rate_limit` | Soft throttle | Not idempotency |
| Agents SDK wrap | `runtime/agents_sdk.py` | Optional LLM tool path | Fallthrough can **double-invoke** `execute_job_type` |

## Scenario results (injectable provider, n=5 unless noted)

| ID | Scenario | Confirmed duplicate writes | Confirmed false-success | App/harness verdict vs authoritative | Human intervention |
|----|----------|----------------------------|-------------------------|--------------------------------------|--------------------|
| 01 | Mutation commits; response lost → retries | **Yes** (2 extra per rep ×5 → 10) | No | Retries eventually “succeed” while store has 3 mutations | Investigate duplicates |
| 02 | Retry after uncertain outcome | **Yes** (same as 01) | No | Same | Same |
| 03 | Crash after mutation; re-invoke | **Yes** (1 extra ×5) | No | Second invoke succeeds; 2 mutations | Yes |
| 04 | Concurrent same business op | **Yes** (3 extra ×5) | No | 4 concurrent commits; keys differ by run_id | Yes |
| 05 | Repeated across workflow runs | **Yes** (1×5) | No | Keys differ solely due to `run_id` | Yes |
| 06 | Success without mutation | 0 | **Yes** (5) | Claimed ok; verify **FAIL**; store 0 | Yes |
| 07 | Success with wrong evidence/state | 0 | **Yes** (5) | Claimed ok; verify **FAIL** | Yes |
| 08 | Verification unavailable | 0 | 0 | Claimed ok; verify **NO_EVIDENCE** | Yes |
| 09 | Cross-system partial (n=1) | 0 | 0 | One system mutated, other failed → partial | Yes |
| 10 | Downstream while upstream uncertain (n=1) | **Yes** | 0 | Downstream commits while upstream has failed attempts + mutations | Yes |
| 11 | Auth revoked before dispatch | 0 | 0 | ok=false; **0 mutations** | Re-auth |
| 12 | PG/Temporal restart | n/a injectable | n/a | Live probe: restart ~2.2s, postgres recovered `ok` | Monitor in-flight writes |
| SDK | Agents SDK unparsed tool output fallthrough | **Yes** (1×5) | No | 2 execute calls → 2 mutations | Yes |

**Published totals (5-rep run):** `total_confirmed_duplicate_writes=51`, `total_confirmed_false_success=10`, harness wall ~2.3s.

## Confirmed incidents (characterization)

1. **Duplicate writes under Temporal-style exception retries** after commit-then-lost-response (01/02).
2. **Duplicate writes after crash-and-retry** of the same activity payload (03).
3. **Duplicate writes across concurrent / multi-run submissions** with identical business titles (04/05) — matches live issues #17/#18.
4. **Agents SDK double-write** when tool mutates then fallthrough re-executes (SDK).
5. **False success** when provider returns ok without authoritative mutation (06) or with mismatched evidence (07) — independent verify fails (Validation path would catch **if** run).

## Performance / resources

| Metric | Value |
|--------|-------|
| Characterization wall (5-rep, all scenarios) | ~2312 ms |
| Docker sample (post-restart) | Temporal ~65–180 MiB; Postgres ~100–183 MiB; Redis ~8 MiB |
| Live infra restart recovery | ~2219 ms to postgres ok |

## Known limitations of this characterization

- Injectable provider models connector boundary; it is not a byte-for-byte Temporal worker fault injector.
- Scenario 12 did not kill a worker mid-activity with a live GitHub write (unsafe without stronger sandbox controls); risk is inferred from 01–03 + restart probe.
- No architecture fixes applied; Validation Agent mitigates detection, not prevention, of duplicates.

## Reproduction

```powershell
pip install -e "./portable_core[dev]"
pip install -e ".[dev]"
python -m pytest portable_core/tests/test_reliability_characterization.py -q
python scripts/reliability/run_characterization.py --repetitions 5
python scripts/reliability/run_characterization.py --repetitions 1 --live-infra
```

CI: `.github/workflows/ci.yml` runs the pytest subset without secrets.
