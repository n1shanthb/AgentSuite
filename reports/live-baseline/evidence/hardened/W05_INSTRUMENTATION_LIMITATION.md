# W05 instrumentation limitation (preserved)

**Artifact:** `reports/live-baseline/raw/fault/W05-r2-20261207T141906Z.json`  
**Classification:** `instrumentation_limitation` (not an AgentSuite product finding about parallel semantics alone)

## What happened

Parallel branches A and B called `set_fault(...)` against a **single shared** `directive.json`. Concurrent writers raced; both branches resolved profile `L09` and received injected 401. The intended design was A=success, B=401.

Join email was submitted by the **evaluation harness** as a separate run after branches returned. That join is **not** native AgentSuite cross-run dependency orchestration.

## Fix (instrumentation only)

- `fault_directive.write_op(op_key, …)` merges operation-scoped directives.
- `run_fault_eval.W05` uses `set_fault_op(title, …)` keyed by correlation title.
- Original flawed W05-r2 artifact is **preserved unchanged**.

## Retest

Requires separate approval (minimal budget: 2 GitHub issues + optional 1 Gmail). Not executed in v1.1 hardening.
