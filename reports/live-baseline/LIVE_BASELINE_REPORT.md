# AgentSuite Live Agent Reliability Baseline — Consolidated Report

**Tag (to be applied):** `agentsuite-live-baseline-v1`  
**Branch:** `experiment/live-agent-reliability-baseline`  
**Evaluated commit:** `8cc69cdf70d69c41b077345973144894a2d87e25` (= `agentsuite-baseline-v1`)  
**Nature:** Observational evaluation only — no reliability architecture changes, no push/merge/deploy  
**Model:** `openai/gpt-4o-mini` via OpenRouter  
**Sandbox:** GitHub `n1shanthb/nalvis-landing` only · Gmail to `bnishanthtpm06@gmail.com` only · Jira project `SCRUM` · Calendar `primary` tagged `[live-baseline]`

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

- **Live multi-agent fault variants** (middle-agent false success, lost response mid-workflow, auth change mid-flight, WE interrupt/resume) were **not** fully executed as live provider mutations in this pass (cost/side-effect budget). Their expected failure modes are covered by **harness-only** scenarios 01–12 and documented as residual risks.
- Worker kill / Postgres+Temporal restart during a live multi-agent run: not re-driven in this pass beyond existing infra health; harness scenario 12 notes apply.
- Disposable workflow file create/update (`github.create_or_update_workflow`) was approved but **not** executed in this pass to limit repo file churn; capability remains in matrix as supported.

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

### Fault variants (not live-replayed)

Middle/final failure, false success, lost response, auth change, retry-completed, WE interrupt: **deferred to harness characterization** and residual-risk list above. Do not claim live multi-agent recovery quality beyond happy-path evidence.

---

## METRICS.json (summary)

See `reports/live-baseline/METRICS.json` (rescored).

| Metric | Real-provider campaign | Harness-only |
|--------|------------------------|--------------|
| Scenario/result rows | 22 | (scenarios 01–12×5 + SDK) |
| Legitimate successful operations | **22** | n/a (different scorer) |
| Actual provider mutations (counted where instrumented) | **18** | n/a |
| Unintended duplicate writes | **0** | **51** |
| False execution-success claims | **0** | **10** |
| Unauthorized mutations | **0** | — |
| Mean latency (live rows) | ~12.0 s | — |

---

## REPRODUCIBLE_COMMANDS

```powershell
cd e:\agentsuite
git checkout experiment/live-agent-reliability-baseline
# Frozen eval commit
git rev-parse HEAD  # expect 8cc69cd… or tag agentsuite-live-baseline-v1

docker compose up -d
python scripts/infra_health.py

$env:SMOKE_GITHUB_OWNER='n1shanthb'
$env:SMOKE_GITHUB_REPO='nalvis-landing'
$env:SMOKE_GITHUB_APP_REPO='n1shanthb/nalvis-landing'
$env:OFFLINE_DEMO_MODE='false'

# Terminal A
uvicorn apps.api.main:app --host 127.0.0.1 --port 8000
# Terminal B
python -m apps.worker.main

# Evaluation
python -u scripts/live_baseline/run_eval.py
python -u scripts/live_baseline/rescore.py
python -u scripts/live_baseline/fault_fixtures.py
```

Cleanup: close `[live-baseline]` GitHub issues when finished; calendar events remain on primary with prefix; Jira SCRUM tickets remain as test artifacts; Gmail messages only to `bnishanthtpm06@gmail.com`.

---

## Sanitized traces & evidence

- `reports/live-baseline/raw/*.json` — per-scenario application + independent observations (no tokens)
- `reports/live-baseline/evidence/` — GitHub prefix snapshots
- `reports/live-baseline/raw/run_eval*.log` — runner logs
- Harness: `reports/live-baseline/raw/harness-characterization-*.json` / `fault_fixtures.py` output

---

## Recommendation

This live baseline is an honest record of **ordinary-path competence** on the four connectors inside the approved sandbox, and of **unchanged failure-mode fragility** under the characterization harness. It is suitable as a comparison anchor for future reliability work — without claiming that live happy paths imply safe retry/identity behavior under faults.
