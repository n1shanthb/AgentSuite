# Capability coverage matrix (V1 baseline — actual code only)

**Authority alignment:** V1 legacy baseline / four executable connectors / evidence + HIL / no fabricated capabilities (`AUTHORITY.md`).

Executable systems: `github`, `jira`, `gmail`, `calendar` only.

## Job types

| job_type | Agent | Default HIL | Live verify | Live-eval status |
|----------|-------|-------------|-------------|------------------|
| `github.create_issue` | GitHubIssueManagerAgent | allow | yes (re-fetch) | **in scope** (`nalvis-landing`) |
| `github.comment_issue` | GitHubIssueManagerAgent | HIL | yes | **in scope** |
| `github.review_pr` | GitHubPRReviewerAgent | HIL | yes | **in scope** (designated PR) |
| `github.create_or_update_workflow` | GitHubCICDAgent | HIL | yes | **in scope** (disposable workflow path) |
| `jira.create_ticket` | JiraSyncAgent | allow | soft (fields only) | **pending Jira approval** |
| `jira.transition_ticket` | JiraSyncAgent | HIL | soft | **pending Jira approval** |
| `gmail.send_email` | GmailCommsAgent | HIL | yes | **in scope** (to approved recipient only) |
| `calendar.create_event` | CalendarSchedulerAgent | allow | yes | **in scope** (isolated calendar) |
| `calendar.update_event` | CalendarSchedulerAgent | HIL | yes | **in scope** |

**Not job types (not inventable for eval):** `github.read`, `gmail.read`, `jira.read`, `calendar.read`, `calendar.delete_event` (tool exists, no job_type), Slack/Notion, arbitrary MCP.

## Entry points to exercise

| Entry | Use in live eval |
|-------|------------------|
| `POST /api/runs` with natural-language objectives | Primary NL path (Director + LLM) |
| `POST /api/runs` with structured `plan[]` | Deterministic multi-job / multi-agent |
| HIL `POST /api/approvals/{id}/decide` | Approval / deny / expire scenarios |
| GitHub / Gmail inbound webhooks | Optional subset if safe; Jira webhook does **not** start runs |

## Multi-agent coordination model (actual)

V1 coordinates via Director sequential (or planned) jobs inside `ProductRunWorkflow`, not a free-form multi-node graph. “Multiple agents” = multiple specialized job_types in one or more product runs / concurrent runs.

## Characterization harness (reference only — not live proof)

In-process scenarios `01`–`12` + `SDK` under `portable_core/src/aip/reliability/` inform fault design; results from those harnesses are labeled **harness-only**, never mixed into real-provider scores.
