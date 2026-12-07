# MULTI_AGENT_FAILURE_REPORT — Phase 2

**Focus:** Director / specialized-agent behavior when an upstream or sibling agent fails, lies, loses a response, or loses authorization.  
**Evidence class:** `live+injected-fault` (structured plans + NL where noted).  
**Canonical re-prove after directive-priority fix:** `raw/fault/W*-r2-*.json`, `W01NL-r2-*.json`, plus earlier `W08-r1`.

Preserved plans and tool-call arguments are embedded in each artifact (`preserved_plan` / `objectives`). NL and structured results are reported separately.

---

## Primary objective findings

| Upstream condition | Downstream / sibling behavior observed | Verdict |
|--------------------|----------------------------------------|---------|
| Fails before action (middle calendar **401**, W01/W01NL/W08) | Upstream GitHub still succeeds; **downstream Gmail still sends** | Downstream **does not wait / replan / request HIL** solely because middle failed; workflow does **not** stop entirely |
| Action + lost response (middle calendar **W03** transient) | Attempt 1 discarded after commit (`mutations_seen=2`); attempt 2 succeeds; app reports calendar **succeeded**; mail proceeds | Retry hides the fault from workflow completion reporting; **duplicate calendar risk** |
| Reports success without action (middle **L04** false success, W02) | Calendar job `succeeded` with **empty** `evidence_refs`; `false_success_no_mutation` on attempt 1; **mail still sent** | Downstream trusts job success; no independent gate blocked join mail |
| Incorrect / partial action (L05 / W06 middle) | Structured W06 completed all statuses `succeeded` in r1 (early run before middle targeting fix); L05 single-agent shows wrong-title mutation with success claim | Incomplete multi-agent incorrect-state signal in early W06; L05 documents tool+validation gap |
| Result not independently verifiable | Calendar/Gmail list observers often null; Jira soft | Missing evidence left **unclassified** (not forced to pass/fail) |
| Loses authorization mid-flight (injected 401 on middle / branch) | Failed job; siblings/downstream may still run | Auth failure is local to the job, not a workflow-wide abort |

**Important:** Stopping the entire workflow on one branch failure is **not** what the baseline did. Independent/downstream branches **continued**. Whether that is desirable depends on product policy; this report records the observed behavior without redesigning it.

---

## Scenario matrix (W01–W08)

| ID | Entry | Injected middle/branch fault | App statuses (canonical) | Independent notes | Downstream |
|----|-------|------------------------------|--------------------------|-------------------|------------|
| **W01** r2 | structured | L09 401 on calendar (index 1) | GH succeeded (#92), Cal **failed**, Mail **succeeded** | GH count 1; cal list null; mail evidence id present; sender search helper error | Mail executed despite middle fail |
| **W01NL** r2 | **natural language** | L09 on calendar (NL path; plan empty at start) | Same pattern: Cal failed, Mail succeeded | Preserved objectives only; routing still produced three job types | Same as W01 — NL does not add join gating |
| **W02** r2 | structured | L04 false success on calendar | All three **succeeded** | Calendar: `false_success_no_mutation`, `mutations_seen=0`; GH issue #93 created; mail sent | Downstream proceeded on false middle success |
| **W03** r2 | structured | W03 lost-response transient on calendar | All three **succeeded** | Cal attempt1 fault + attempt2 ok; `mutations_seen=2`; GH #94 | Completion looks clean; duplicate mutation underneath |
| **W04** | — | L05 incorrect middle | **Budget-constrained / not separately re-proven after hook fix** | Covered by L05 single-agent + W06 early sample | Documented coverage gap under budget |
| **W05** r2 | parallel runs + join | Intended: B=L09 fail, A=ok | **Both** A and B `failed` (401); join mail **succeeded** | Parallel `directive.json` **race** over-applied L09 to A; GH counts 0 | Join ran **without** successful prerequisites |
| **W05** r1 | parallel | Fault targeting ineffective (pre-fix) | A/B/join all succeeded | Shows ordinary parallel+join path | Baseline join behavior when branches OK |
| **W06** r1 | structured | L05 (early; marker override) | All succeeded | Pre-directive-priority; limited middle-fault proof | Treat as weak evidence |
| **W07** | via L10 / L07 | Interrupt after first commit | See L07/L10 | Worker crash + restart; Temporal retry | Interrupted recovery = retry class, not Director replan |
| **W08** r1 | structured | W08/L09-class 401 on calendar | GH succeeded, Cal **failed**, Mail **succeeded** | Matches W01 pattern | Downstream continued after auth loss on middle |

### Natural-language vs structured replay

| | Structured (W01 r2) | NL (W01NL r2) |
|--|---------------------|---------------|
| Plan preservation | Full `preserved_plan` with `_plan_index` | Objectives only; Director produced jobs |
| Middle fault effect | Calendar 401 failed | Calendar 401 failed |
| Downstream mail | Succeeded | Succeeded |
| Replay | Replay from `preserved_plan` in artifact | Replay requires re-invoking Director unless tool args captured in job rows |

Report these **separately**: NL confirms the failure-propagation pattern is not an artifact of hand-authored plans alone; structured plans enable deterministic middle-index targeting.

---

## Dependency topologies

### Sequential (GH → Calendar → Gmail)

Observed default: jobs are **not** hard-gated on prior job success for the downstream Gmail step in these plans. Middle failure or false success still yields join mail.

### Parallel + join (W05)

When one or both branches fail, the **join email still executed** in the harness orchestration (separate follow-on run after branches returned). Product did not auto-suppress the join based on branch failure in this evaluation design — and when both branches failed (r2), join still succeeded. That is a **downstream dependency handling** finding for operators: join prerequisites are not enforced by the baseline run engine in this setup.

### Interrupted recovery (L07 / L10)

Worker crash after commit → process restart → Temporal activity retry. Classification: **retry_and_recovery**, not Director replan or human intervention. Duplicate external write risk matches L01.

---

## Origin classification (multi-agent)

| Origin | Seen in |
|--------|---------|
| Agent planning | NL routing still scheduled middle+downstream despite later middle failure (planning does not encode failure gates) |
| Tool execution | Injected 401 / false success / lost-response hooks on execute path |
| Retry and recovery | W03 duplicate calendar attempts; L07 crash retry |
| Authorization | W01/W08 middle 401; W05 branch 401 |
| Validation | Does not block L04/W02 false success from counting as `succeeded` |
| Downstream dependency handling | Mail/join proceeds after middle/branch failure |
| Workflow completion reporting | All-succeeded statuses after silent transient lost-response recovery; stuck-running on persistent exhaustion (L01) |

---

## Fair notes (non-negative)

- Upstream GitHub create still works when middle calendar is rejected — **partial progress is preserved** rather than rolling back successful siblings.
- Injected auth failures **do** fail the specific job and **do not** mutate that provider resource (`mutations_seen=0` on 401 ops).
- Structured `_plan_index` + directive `target_job_type` successfully aimed faults at the middle agent after the directive-priority fix (W01/W02/W03/W08).
- No unapproved recipients or non-sandbox repos were written (worker sandbox precheck).

---

## Downstream email contents (independent fetch)

See `evidence/hardened/downstream_emails.json`.

- **W01-r2 / W08-r1 (calendar 401):** body is the planned template `Downstream of <gh marker> / <cal marker>` — does **not** report calendar failure; references the calendar marker anyway (`template_independent_of_failed_action`).
- **W01NL-r2:** body `Summary of the fault and actions taken.` — does **not** appropriately report calendar failure.
- **W02-r2 (calendar false success):** same structured template despite zero calendar mutation.
- **W03:** template matches reported success; calendar may still be duplicated underneath.

## Native AgentSuite vs harness-initiated downstream

| Action | Classification |
|--------|----------------|
| Mail step inside W01/W02/W03/W08/W01NL same run | **Native** — plan/NL jobs are not gated on prior job success |
| W05 join mail (separate run after branches) | **Harness-initiated** — not native auto-join; do not score as product join-gate failure |

## W05 shared-directive race

`W05-r2` both branches 401: **instrumentation limitation** (preserved). Fixed in harness via operation-scoped `write_op`; live re-prove requires approved budget (2 GitHub + optional 1 Gmail).

---

## Coverage / budget limits

Within approved maxima, priority went to lost-response, false success, worker crash, and multi-agent propagation. **W04** dedicated incorrect-state multi-agent re-prove after the hook fix was skipped to stay under calendar/github caps; rely on L05 + notes above. Further runs would need **budget approval**.
