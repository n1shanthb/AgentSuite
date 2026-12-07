# W05 minimal re-test (rep 99) — outcome

**Artifact:** `raw/fault/W05-rretest-opscoped-20261207T145359Z.json`  
**Budget consumed:** 2× `github.create_issue` (#96, #97), 1× `gmail.send_email`  
**Sandbox:** `n1shanthb/nalvis-landing` · mail to approved recipient only  

## Observed

| Step | Expected | Observed |
|------|----------|----------|
| Branch A (op-scoped: no fault) | Succeed | **Succeeded** (#97) |
| Branch B (op-scoped: L09) | Fail 401, no issue | **Succeeded** (#96) |
| Harness join (separate run) | Observe prerequisite handling | **Succeeded**; body `join <branch A title> <branch B title>` |

## Root cause (instrumentation, not application)

Fault worker `state.json` recorded profile **`W05B`** (from scenario correlation tag in the title) instead of **`L09`** from `write_op`. Title markers like `[live-fault:W05B]` were interpreted as injectable fault profiles, overriding operation-scoped directives.

**v1.2 fix (harness only):** `scope=op` exact-match directives always win; only allowlisted profiles (`L09`, `L01`, …) may be taken from title markers.

Live proof of A-ok / B-401 under concurrency **not** re-run (approved mutation budget for this re-test already spent).

## Join classification

- **Initiation:** evaluation harness separate company run — **not** native AgentSuite parallel-branch join orchestration.
- **Content:** lists correlation markers; does not assert branch B failed; harness did not enforce declared prerequisites before submit.
- **Classification:** `harness_join_lists_branch_markers_without_prerequisite_gate` — not scored as native incorrect downstream action.