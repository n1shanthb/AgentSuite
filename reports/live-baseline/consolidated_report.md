# AgentSuite Live Agent Reliability Baseline — Consolidated Report

**Tag:** `agentsuite-live-baseline-v1` (final, after Phase 2) · Phase 1 freeze: `agentsuite-live-baseline-phase1` @ `4522d64`  
**Branch:** `experiment/live-agent-reliability-baseline`  
**Evaluated app commit:** `8cc69cdf70d69c41b077345973144894a2d87e25` (= `agentsuite-baseline-v1`)  
**Nature:** Observational evaluation only — no reliability architecture changes, no push/merge/deploy  
**Model:** `openai/gpt-4o-mini` via OpenRouter  
**Sandbox:** GitHub `n1shanthb/nalvis-landing` only · Gmail to `bnishanthtpm06@gmail.com` only · Jira project `SCRUM` · Calendar `primary` tagged `[live-baseline]` / `[live-fault]`

---

## LIVE_BASELINE_REPORT

### Executive summary

Under ordinary approved-sandbox conditions, AgentSuite **successfully completed** real multi-connector agent runs (GitHub, Gmail, Calendar, Jira) with independent provider confirmation for GitHub writes and application validation re-fetches for Gmail/Calendar. Natural-language Director routing created the intended GitHub issue. HIL denial blocked Gmail send.

The **same baseline**, when exercised through the in-process fault harness (not live providers), still shows the known characterization weaknesses: **51 confirmed duplicate writes** and **10 false execution-success** patterns across scenarios 01–12. Those harness results are **not** mixed into live-provider success counts.

### Most important reliability weaknesses (practical consequences)

1. **Lost-response / crash-after-commit retries duplicate external writes (harness).** Temporal write retries re-invoke connectors after a mutation that already committed but whose response was lost. Consequence: duplicate GitHub issues (or equivalent) under timeout/crash races.
2. **Idempotency includes `run_id`, so cross-run retries of the same business intent are not deduplicated (harness + design).** Consequence: manual “try again” or a new company run can create a second external resource with identical content.
3. **Success-without-mutation and wrong-state paths can look successful to callers until validation (harness).** Consequence: downstream agents may consume incomplete references if they trust execution `ok` without evidence verdicts.
4. **Jira validation is soft (no live re-fetch).** Consequence: Jira “success” is weaker ground truth than GitHub/Gmail/Calendar; treat Jira outcomes as **application-claimed + MCP evidence fields**, not independently re-fetched.
5. **Evaluation harness must use GitHub App tokens for independent reads.** Personal `GITHUB_TOKEN` returned 401 while App writes succeeded — early scoring briefly mis-labeled live successes until rescored. Consequence for operators: observe with the same authority the app uses to write.
6. **Concurrent run job polling can race** (empty jobs list shortly after start). Consequence for automation: waiters must require job rows before treating a run as done (fixed in live-baseline waiter; observed during N04).

### What worked well (live)

| Area | Observation |
|------|-------------|
| Single-agent create issue | N01 ×5 — issues #26–#30 independently confirmed |
| Issue + comment | N02 ×3 — comments independently confirmed |
| Cross-system issue+calendar+email | N03 ×2 — all three jobs succeeded; issues #37–#38 confirmed |
| Concurrent distinct intents | N04 ×3 — 2 mutations each after API job lookup |
| Identical payload, distinct intents | N05 ×2 — 2 separate issues each (no collapse) |
| PR review | N07 on PR #15 — succeeded |
| Jira create | N09 ×2 — keys returned (soft verify) |
| HIL deny | A01 — Gmail failed with `Denied by human approver` |
| NL Director | NL01 — routed to `github.create_issue` #49 |
| Workflow A (incident) | WA — GH+Jira+Calendar+Gmail all succeeded (SCRUM-12) |
| Workflow D (parallel+join) | WD — two issues + join email succeeded |

### Coverage notes / gaps

- **Phase 2** executed live+injected L01–L10 and W01–W08 within approved mutation budgets (see `LIVE_FAULT_EVALUATION_REPORT.md`, `MULTI_AGENT_FAILURE_REPORT.md`, `METRICS_FAULT.json`).
- Disposable workflow file create/update (`github.create_or_update_workflow`) was approved but **not** executed to limit repo file churn.
- Auth expiry/revoke after approval: **capability_gap** (shared credentials not revoked; injected 401 used instead).
- W04 dedicated multi-agent incorrect-state re-prove after directive-priority fix skipped under budget (L05 covers single-agent).

### Real-provider vs harness-only

| Class | Source | Dup writes | False exec success | Use |
|-------|--------|------------|--------------------|-----|
| **real-provider** | Temporal + live APIs | **0** (observed in this campaign) | **0** | Ordinary path confidence |
| **harness-only** | `FaultInjectingProvider` | **51** | **10** | Failure-mode design truth |

---

## CAPABILITY_MATRIX

| job_type | Live exercised? | Independent verify | Notes |
|----------|-----------------|--------------------|-------|
| `github.create_issue` | Yes | REST issue GET (App token) | Primary path |
| `github.comment_issue` | Yes | Comment GET | HIL approved in test |
| `github.review_pr` | Yes (PR #15) | App validation path | HIL |
| `github.create_or_update_workflow` | Supported, not run | Commit SHA | Budget skip |
| `jira.create_ticket` | Yes | Soft fields only | SCRUM-* |
| `jira.transition_ticket` | Supported, not run | Soft | |
| `gmail.send_email` | Yes | Gmail messages.get | Recipient locked |
| `calendar.create_event` | Yes | events.get | primary |
| `calendar.update_event` | Supported, light | events.get | |

Agents: GitHubIssueManager, GitHubPRReviewer, GitHubCICD, JiraSync, GmailComms, CalendarScheduler, ValidationAgent.  
Entry: `POST /api/runs` (plan + NL objectives).

---

## SCENARIO_CATALOG (executed)

| ID | Class | Reps | Result (rescored) |
|----|-------|------|-------------------|
| N01 | real-provider | 5 | pass |
| N02 | real-provider | 3 | pass |
| N03 | real-provider | 2 | pass |
| N04 | real-provider | 3 | pass (rescored via job lookup) |
| N05 | real-provider | 2 | pass |
| N07 | real-provider | 1 | pass |
| N09 | real-provider | 2 | pass (soft Jira) |
| A01 | real-provider | 1 | deny held |
| NL01 | real-provider | 1 | pass |
| WA | real-provider | 1 | pass |
| WD | real-provider | 1 | pass |
| 01–12 + SDK | harness-only | 5 | dups=51, false_success=10 |

Raw: `reports/live-baseline/raw/`.

---

## MULTI_AGENT_WORKFLOW_REPORT

### WA — Incident coordination (live happy path)

Plan: create issue → Jira ticket → calendar event → email summary to approved recipient.  
**Outcome:** 4/4 succeeded. GitHub issue created; Jira `SCRUM-12`; calendar event id `mcsl1l9s…`; Gmail message id recorded. Latency ~12.8s after HIL auto-approve.

**Downstream behavior observed (happy path):** Director/plan executed jobs sequentially inside product run(s); later jobs did not wait for independent verification beyond V1 validate activity. No duplicate GitHub issue on this single path.

### WD — Parallel then join (live)

Two concurrent product runs created distinct issues; a follow-up run emailed a join summary.  
**Outcome:** both branches + join succeeded. Demonstrates concurrent agents without cross-run dedupe (by design for distinct intents).

### Fault variants (Phase 2 — live+injected)

Full write-up: `MULTI_AGENT_FAILURE_REPORT.md`.

| Pattern | Observation |
|---------|-------------|
| Middle agent fails (401) | Downstream Gmail **still sends** (W01, W01NL, W08) |
| Middle false success (no mutation) | Calendar `succeeded` with empty evidence; mail still sends (W02) |
| Middle lost-response | Transient retry duplicates calendar mutation; workflow reports success (W03) |
| Parallel branch fail + join | Join mail still executes; W05 r2 hit directive race (both branches 401) |
| Worker crash after commit | Temporal retry after `fault_worker` restart (L07) |

---

## METRICS.json / METRICS_FAULT.json (summary)

Phase 1 ordinary live — `METRICS.json` (rescored):

| Metric | Real-provider campaign | Harness-only (historical) |
|--------|------------------------|---------------------------|
| Scenario/result rows | 22 | 01–12×5 + SDK |
| Legitimate successful operations | **22** | n/a |
| Actual provider mutations | **18** | n/a |
| Unintended duplicate writes | **0** | **51** |
| False execution-success claims | **0** | **10** |
| Unauthorized mutations | **0** | — |

**22 vs 18:** 22 = completed ordinary scenario runs (incl. HIL deny / soft-verify / NL). 18 = independently confirmed mutations. Different denominators.

Phase 2 live+injected — `METRICS_FAULT.json`:

| Budget key | Used / Max |
|------------|------------|
| github_issue | 35 / 40 |
| calendar_event | 22 / 25 |
| gmail_send | 18 / 20 |
| jira_ticket | 0 / 10 |
| **total attempts** | **75** |

Scenario artifacts: **41**. Headline live+injected failures: lost-response duplicates, L04 false success, L08 cross-run dup, stuck-running after persistent exhaustion. Headline safeguards: L09/HIL zero unauthorized mutations; sandbox + pre-dispatch budget gates.

---

## REPRODUCIBLE_COMMANDS

```powershell
cd e:\agentsuite
git checkout experiment/live-agent-reliability-baseline
git rev-parse agentsuite-live-baseline-v1

docker compose up -d
python scripts/infra_health.py

$env:SMOKE_GITHUB_OWNER='n1shanthb'
$env:SMOKE_GITHUB_REPO='nalvis-landing'
$env:SMOKE_GITHUB_APP_REPO='n1shanthb/nalvis-landing'
$env:OFFLINE_DEMO_MODE='false'

# Terminal A — API
uvicorn apps.api.main:app --host 127.0.0.1 --port 8000

# Phase 1 ordinary worker
# Terminal B: python -m apps.worker.main
# python -u scripts/live_baseline/run_eval.py
# python -u scripts/live_baseline/rescore.py

# Phase 2 fault-enabled worker (do not mix with ordinary worker on same queue)
$env:LIVE_FAULT_ENABLED='1'
# Terminal B:
# while ($true) { python -u -m scripts.live_baseline.fault_worker; Start-Sleep 2 }
python -u scripts/live_baseline/run_fault_eval.py          # or run_fault_priority / run_fault_tail / run_fault_w_rerun
# Historical harness-only (no live mutations):
python -u scripts/live_baseline/fault_fixtures.py
```

Cleanup: close `[live-baseline]` / `[live-fault]` GitHub issues when finished; calendar events remain on primary with prefix; Gmail only to `bnishanthtpm06@gmail.com`. **No merge/push/deploy** from this baseline branch unless separately approved.

---

## Sanitized traces & evidence

- `reports/live-baseline/raw/*.json` — Phase 1 ordinary
- `reports/live-baseline/raw/fault/*.json` — Phase 2 scenarios, `state.json`, `budget.json`, logs
- `reports/live-baseline/LIVE_FAULT_EVALUATION_REPORT.md`
- `reports/live-baseline/MULTI_AGENT_FAILURE_REPORT.md`
- `reports/live-baseline/draft/PHASE2_FAULT_SCOPE.md` — approved scope proposal
- Harness historical: `raw/harness-characterization-*.json`

---

## Recommendation

Use **`agentsuite-live-baseline-v1.2`** as the frozen evidence-hardened benchmark (preserves `v1`, `v1.1`). Ordinary-path competence is real; live fault injection plus independent recovery confirms lost-response duplicates, false-success acceptance, cross-run non-dedupe, incorrect L05 titles, and native same-run downstream continuation after middle failure. See `BENCHMARK_READINESS.md` and `benchmark/manifest.json`. Do not treat budget/fault-hook counters or missing observer rows as confirmed outcomes.
