# Nalvis integration report — AgentSuite experiment

**Branch:** `experiment/nalvis-integration` (from `agentsuite-baseline-v1`)  
**Nalvis:** `vendor/nalvis/nalvis_runtime-0.1.0a8-py3-none-any.whl` (unmodified)  
**Mode:** sandbox only — no production mutations  
**Merge:** not performed (per request)

## Integration effort

| Item | Estimate / measured |
|------|---------------------|
| Wall-clock implementation + evaluation (this session) | ~2–3 hours agent time |
| New Python modules (`aip.nalvis`) | ~12 files |
| Touched production paths | `jobs/execute.py`, `runtime/agents_sdk.py`, `orchestration/activities.py` |
| Baseline harness touch | `reliability/scenarios.py` fake_sdk `**kwargs` only (assertions unchanged) |
| New tests | `portable_core/tests/test_nalvis_integrated.py` (9 tests) |
| Docs / Authority | `docs/AUTHORITY_CONTRACT.md`, local `AUTHORITY.md`, `docs/experiment/NALVIS_INTEGRATION.md` |
| Infra overhead (SQLite sandbox) | ephemeral ledger files under `data/nalvis/`; no extra containers for CI path |
| Infra overhead (Postgres+Temporal path) | separate `nalvis` DB + queue `nalvis-actions` on shared Temporal; not required for CI characterization |

## Test coverage

| Suite | Result |
|-------|--------|
| Frozen baseline `test_reliability_characterization.py` | **7 passed** (assertions preserved; still documents pre-Nalvis duplicate/false-success behavior) |
| Integrated `test_nalvis_integrated.py` | **9 passed** |
| Combined | **16 passed** |
| Integrated characterization (`--repetitions 2`) | `total_confirmed_duplicate_writes=0`, `total_confirmed_false_success=0` across 8 scenarios |
| HTTP contract validate | **0 issues** (sandbox localhost draft) |
| MCP contract validate | **0 issues** after sandbox fingerprint discovery |

## Improvements vs baseline (only scenarios actually re-run)

Baseline published totals remain historical for the **unintegrated** path: 51 duplicate writes / 10 false successes (5-rep characterization). **Those totals are not claimed resolved.**

| Integrated scenario | Baseline analogue | Authoritative mutations (integrated) | Attribution |
|---------------------|-------------------|----------------------------------------|-------------|
| I01 lost-response redelivery | 01/02 | **1** (dup extra **0**) | **Nalvis** claim + observe-after-uncertain; **App** durable op id + no raise on uncertain |
| I03 crash redelivery | 03 | **1** | **Nalvis** claim fence; **App** stable op id |
| I04 redelivery storm | 04 (multithreaded) | **1** | **Nalvis** claim; note: SQLite preview not multithread-safe — serial storm only |
| I05 cross-run same intent | 05 | **1** when `business_operation_id` reused | **App** durable id (not run_id); **Nalvis** same-op fence |
| I06 success without mutation | 06 | **0** writes; `ok=false` | **Nalvis** independent observe ≠ mutation response; **App** maps non-PASS → failure/uncertain |
| I10 downstream held | 10 | held then **1** down after upstream PASS | **Nalvis** Requires; **App** `nalvis_requires` + pending status |
| I-SDK boundary | SDK | **1** despite dual runtime entry | **App** all paths → `execute_job_type` → Nalvis; **Nalvis** second submit no second write |
| I11 unauthorized | 11 | **0** | **Nalvis** GrantVerifier |

### Attribution rules used

- **Nalvis-attributable:** single execution claim, `dispatch_uncertain` + observe (no blind replay), dependency hold/release, grant rejection, independent Observation source.
- **Application-attributable:** durable `business_operation_id` / `intent_key`, routing every integrated path through `execute_job_type`, pending/uncertain job semantics without Temporal raise-retry, HIL denial short-circuit, contract drafts / sandbox MCP server.

## Regressions

- None observed in frozen baseline characterization tests.
- Default `NALVIS_ENABLED=false` keeps non-experiment behavior on the branch for non-integrated execution.
- SQLite ledger cannot host true multithreaded writers (documented gap vs baseline scenario 04 concurrency model).

## Documentation gaps / blockers

1. **Production GitHub HTTP origins/credentials** — sandbox contract validates against `127.0.0.1`; real `api.github.com` mapping needs human review of destinations, credential refs, and operation-correlation semantics.
2. **Postgres+Temporal worker process** — factory helpers exist; full `nalvis-actions` worker service + outbox publisher not productionized on this branch.
3. **Multithreaded claim fencing** — requires Postgres backend evaluation; not proven here.
4. **Remaining write job types** — Gmail/Calendar/Jira/PR review not yet under the controlled boundary (incremental expansion approved).
5. **Nalvis preview limits** — no universal exactly-once across providers; unresolved escalation still needs human recovery (per Nalvis docs).
6. **Grant renew vs `request_for` digest drift** — release-after-hold must issue grants from gate `approval_request` (documented in I10); app helper for ProductRun release loop still thin.
7. **Baseline scenarios 07/08/09/12** — not re-claimed as fixed; not all re-run through integrated paths in this report’s totals.

## Explicit non-claims

- Did **not** modify Nalvis internals.
- Did **not** weaken baseline test assertions.
- Did **not** merge the experiment branch.
- Did **not** claim all 51 duplicates / 10 false successes resolved.
