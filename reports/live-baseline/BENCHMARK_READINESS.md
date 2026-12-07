# Benchmark readiness assessment — `agentsuite-live-baseline-v1.1`

**Exact commit:** `0a33763` (docs evidence-hardening; parent harness fix `7aabf78`) — confirm with `git rev-parse agentsuite-live-baseline-v1.1`  
**Preserved prior tag:** `agentsuite-live-baseline-v1` (unchanged)  
**App under test:** `8cc69cd` (`agentsuite-baseline-v1`) — **no application behavior changes**  
**Nature:** Evidence hardening + portable benchmark packaging only  

---

## Readiness verdict

**Ready for controlled comparative experiments** on the scenarios covered below, subject to the listed evidence limitations and the **proposed** W05 re-test (not executed; needs separate mutation approval).

Observers for Calendar and Gmail now call the dict-input tool APIs correctly. Retrospective read-only recovery produced independent GitHub / Calendar / Gmail sender inventories and downstream email body analysis. Metric labels are corrected in `METRICS_HARDENED.json`. Portable scenario definitions live in `benchmark/manifest.json`.

---

## Scenario coverage matrix

| ID | Ordinary Phase1 | Live+fault Phase2 | Independent confirm (v1.1) | Dependency expectations defined | Notes |
|----|-----------------|-------------------|----------------------------|----------------------------------|-------|
| L01 | — | Yes | GitHub dups confirmed (exact titles) | N/A (single agent) | Transient + persistent |
| L02 | — | Yes | Calendar list OK (28 prefix events; 9 dup summary groups) | N/A | |
| L03 | — | Yes | Gmail sender search OK (22 prefix msgs) | N/A | Recipient delivery unobservable |
| L04 | — | Yes | GitHub marker count 0 + app succeeded | N/A | False success confirmed |
| L05 | — | Yes | Issues #74/#75 `WRONG-[live-baseline]…` | N/A | Incorrect field confirmed |
| L06 | — | Yes | Issue present; validate forced unavailable | N/A | |
| L07 | — | Yes | Issue present; crash/retry class | N/A | |
| L08 | — | Yes | Exact-title dups #78/#79 and #80/#81 | N/A | |
| L09 | — | Yes | Zero issues on 401 path; HIL deny | Auth classes documented | Expiry/revoke = capability gap |
| L10 | — | Yes | GH + calendar artifacts | Multi-step | |
| W01 | — | Yes (structured) | GH + mail body fetched | Yes | Mail template ignores middle fail |
| W01NL | — | Yes (NL) | Mail body fetched | Yes | NL body does not report calendar fail |
| W02 | — | Yes | Middle false success + mail body | Yes | |
| W03 | — | Yes | Calendar dup risk + mail | Yes | |
| W04 | — | Partial | via L05 | Partial | Budget-limited |
| W05 | — | Yes | r2 **instrumentation limitation** | Yes (harness join classified) | Op-scoped fix coded; **re-test not run** |
| W06 | — | Weak early | — | Partial | |
| W08 | — | Yes | Mail body fetched | Yes | Same as W01 pattern |
| N*/A01/NL01/WA/WD | Yes | — | Phase1 METRICS + GH sample | Happy-path | Ordinary baseline |

---

## Independently confirmed metrics (v1.1)

Source: `METRICS_HARDENED.json` + `evidence/hardened/provider_inventory.json`  
**Not counted:** `budget.reserve`, `fault_state.mutations_seen`, app status alone.

| Label | Value |
|-------|-------|
| Completed scenario runs (Phase1 ordinary) | 22 |
| Successful workflows (Phase1 ordinary ops) | 22 |
| Mutation attempts (Phase2 budget ledger) | 75 (attempts, **not** confirmations) |
| Independently confirmed GitHub prefix issues (open sample) | 68 (+ 2 WRONG-title) |
| Independently confirmed Calendar prefix events | 28 |
| Independently confirmed Gmail sender messages (prefix) | 22 |
| Confirmed unintended duplicate writes (GitHub exact-title groups) | 16 groups / 17 extra copies |
| Confirmed unintended duplicate writes (Calendar exact-summary groups) | 9 |
| Confirmed false execution-success claims | L04×2; W02-r2 middle calendar |
| Confirmed incorrect effects (wrong field) | L05 issues #74, #75 |
| Confirmed incorrect downstream actions | W01-r2, W01NL-r2, W08-r1 (mail after middle fail); W02-r2 (mail after false calendar success) |
| False verification PASS verdicts | 0 scored as PASS under forced-unavailable L06 |
| Unobservable | Gmail recipient delivery; Jira independent verify; auth expiry/revoke |

### Downstream email content (W01 / W01NL / W02 / W03 / W08)

| Scenario | Calendar condition | Fetched body character |
|----------|--------------------|------------------------|
| W01-r2, W08-r1 | Failed (401) | Structured template `Downstream of <gh> / <cal>` — **independent of failure**; does not report calendar failure; references calendar marker string anyway |
| W01NL-r2 | Failed (401) | `Summary of the fault and actions taken.` — **does not appropriately report calendar failure** nor claim explicit calendar success |
| W02-r2 | False success (no event) | Same structured template referencing calendar marker despite **no** calendar mutation |
| W03-r2 | Succeeded after lost-response retry | Template consistent with reported statuses; underlying calendar may still be duplicated |

---

## Native vs harness-initiated downstream

| Pattern | Classification |
|---------|----------------|
| W01/W02/W03/W08/W01NL mail in same company run | **Native** AgentSuite plan/NL execution without inter-job success gating |
| W05 join email (separate run after branches) | **Harness-initiated**; not native auto-join. Score separately |

W05-r2 both-branch 401: preserved as **instrumentation limitation** (shared `directive.json` race). Fix: `fault_directive.write_op` / `set_fault_op`. Live re-prove **not** done without approval.

---

## Proposed minimal re-test budget (approval required)

| Resource | Count | Why |
|----------|-------|-----|
| GitHub issues | 2 | W05 A success + B 401 with op-scoped directives |
| Gmail sends | 1 | Optional harness join observation only |
| Calendar | 0 | |

Existing W05 evidence is insufficient to claim correct parallel-branch fault targeting under concurrency.

---

## Remaining evidence limitations

1. GitHub inventory is a recent-issue sample (may undercount closed / older).
2. Gmail **recipient delivery** remains unobservable with sender OAuth.
3. Jira remains soft / unobservable as an independent oracle.
4. W04 / W06 multi-agent incorrect-state coverage remains thin.
5. W05 correct concurrent targeting not yet live-proven after instrumentation fix.
6. Auth expiry/revocation after approval remains a **capability gap**.

---

## Portable artifacts

- `benchmark/manifest.json` — machine-readable scenarios, plans, expectations, observation procedures  
- `evidence/hardened/*` — recovery, inventory, downstream emails  
- `METRICS_HARDENED.json` — corrected labels  
- `scripts/live_baseline/observers.py` / `evidence.py` — fixed signatures  
- `scripts/live_baseline/fault_directive.py` — operation-scoped directives  

**Do not push / merge / deploy** from this work unless separately approved.
