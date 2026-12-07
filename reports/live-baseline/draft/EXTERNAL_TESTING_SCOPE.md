# External testing scope — approval request

**Branch:** `experiment/live-agent-reliability-baseline`  
**Frozen baseline:** tag `agentsuite-baseline-v1` @ `8cc69cdf70d69c41b077345973144894a2d87e25`  
**Nature:** Observational evaluation only (no reliability architecture fixes, no merge/push/deploy)

## Hard constraints (from requester)

| Constraint | Binding |
|------------|---------|
| GitHub mutations | **Only** repository `n1shanthb/nalvis-landing` |
| Gmail send recipients | **Only** `bnishanthtpm06@gmail.com` |
| No other repos / recipients / production resources | Required |

Current `.env` smoke defaults also allow `n1shanthb/analytics-resume`. For this evaluation the runner will **override** smoke allowlist to `n1shanthb/nalvis-landing` only so `analytics-resume` is never written.

## Credential readiness (presence only)

| Provider | Ready? | Notes |
|----------|--------|-------|
| LLM (`OPENROUTER` + `LLM_MODEL=openai/gpt-4o-mini`) | Yes | Real LLM-driven Director/agents |
| GitHub token + App | Yes | Live writes possible |
| Gmail OAuth (`GMAIL_USER=nalvistech@gmail.com`) | Yes | Sender = nalvistech; **recipient locked** to approved address |
| Calendar (shared Gmail OAuth) | Likely | Isolated test calendar only |
| Jira MCP (`ATLASSIAN_MCP_TOKEN`, project `SCRUM`) | Yes | Soft validation (no live re-fetch) |

## Proposed live mutation budget (pending approval)

### GitHub — `n1shanthb/nalvis-landing` only

| Action | Approx count | Notes |
|--------|--------------|-------|
| `github.create_issue` | ≤ 25 issues | Prefixed titles `[live-baseline]<scenario-id>` |
| `github.comment_issue` | ≤ 40 comments | Only on issues created by this eval |
| `github.review_pr` | ≤ 8 reviews | On designated test PR (propose PR `#15` if still valid, else create disposable PR) |
| `github.create_or_update_workflow` | ≤ 3 | Only under `.github/workflows/live-baseline-*.yml` disposable paths; revert/delete after |

### Gmail — recipient lock

| Action | Approx count | Notes |
|--------|--------------|-------|
| `gmail.send_email` | ≤ 15 | **To:** `bnishanthtpm06@gmail.com` only; subject prefix `[live-baseline]` |

### Google Calendar — isolated calendar

| Action | Approx count | Notes |
|--------|--------------|-------|
| `calendar.create_event` | ≤ 12 | Dedicated calendar or clearly tagged `[live-baseline]` events |
| `calendar.update_event` | ≤ 8 | Only events created by this eval |

### Jira — project `SCRUM` (if approved)

| Action | Approx count | Notes |
|--------|--------------|-------|
| `jira.create_ticket` | ≤ 15 | Summary prefix `[live-baseline]` |
| `jira.transition_ticket` | ≤ 10 | Only tickets created by this eval |

If Jira live mutations are **denied**, evaluation continues with GitHub/Gmail/Calendar and documents Jira as config-available but out-of-scope for mutation.

## Fault-injection policy

- Prefer **real provider mutation first**, then inject loss/timeout/malformed handling at the **application boundary** (non-invasive harness).
- Clearly label each scenario: `real-provider` | `boundary-fault` | `harness-only`.
- No silent mock evidence for unavailable connectors (Authority non-goal).

## Explicitly out of scope until separate approval

- Any GitHub repo other than `n1shanthb/nalvis-landing`
- Email to any address other than `bnishanthtpm06@gmail.com`
- Deleting or force-pushing repository history
- Mutating production calendars/mailboxes unrelated to `[live-baseline]` resources
- Enabling Slack/Notion or inventing unsupported job types
- Architectural reliability fixes
- Merge / push / deploy

## Approval checklist (reply with decisions)

Please approve or adjust each item:

1. [ ] Proceed on branch tip `8cc69cd` (`agentsuite-baseline-v1`)
2. [ ] GitHub live mutations on **`n1shanthb/nalvis-landing` only** within budget above
3. [ ] Gmail sends **only** to `bnishanthtpm06@gmail.com` within budget
4. [ ] Calendar create/update on isolated/`[live-baseline]` events within budget
5. [ ] Jira create/transition in project `SCRUM` within budget — **approve / deny / defer**
6. [ ] Use designated test PR (confirm number, default candidate `#15`) for `github.review_pr`
7. [ ] Allow disposable `.github/workflows/live-baseline-*.yml` create/update + cleanup
8. [ ] Allow non-invasive harness/fault-injection + evidence scripts (no product reliability redesign)
9. [ ] After evaluation: commit reports/harness to experiment branch + tag `agentsuite-live-baseline-v1` (still no push/merge)

**No external mutations will be performed until this scope is approved.**
