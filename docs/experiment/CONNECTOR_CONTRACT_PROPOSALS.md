# Proposed Effect Contracts — Jira / Gmail / Calendar (approval required)

**Status:** proposal only — **do not enable external mutations** until approved.  
**Sandbox boundary:** no production Jira/Gmail/Calendar writes from this experiment.

These proposals expand beyond the validated GitHub Postgres+Temporal pilot. Existing connector implementations and credentials are preserved; Nalvis would wrap them as reviewed execute/observe callables (or HTTP/MCP bindings) the same way as `github.create_issue`.

---

## 1. `jira.create_ticket`

| Field | Proposal |
|-------|----------|
| Contract version | `agentsuite/jira.create_ticket/v1` |
| Execute | Existing `connectors.smoke.smoke_jira_mcp_create` / Jira MCP create |
| Observe | Read-only Jira issue GET by key **or** search by durable `business_operation_id` marker in description |
| Effects | `receipt`, `issue_key`, `operation` (and project if required) |
| Correlation | Prefer operation marker in description; do not rely solely on create-response key after lost response |
| Auth | Reuse AgentSuite HIL/policy; Nalvis grant after HIL approve; sandbox project only |
| Gap | If MCP/API cannot query by operation marker, observe may be NO_EVIDENCE — **do not invent PASS** |

**Authorization decision needed:** sandbox Jira project key allowlist; whether description markers are acceptable evidence.

## 2. `gmail.send_email`

| Field | Proposal |
|-------|----------|
| Contract version | `agentsuite/gmail.send_email/v1` |
| Execute | Existing `tools.gmail.send_email` |
| Observe | Gmail `messages.get` / thread readback correlating `business_operation_id` in headers or body |
| Effects | `receipt`, `message_id`/`thread_id` if independently observed, `operation` |
| Correlation | Custom header `X-AgentSuite-Operation` if API allows; else body marker |
| Gap | Provider may not expose custom headers on sent mail; lost-response recovery without message id is weak |

**Authorization decision needed:** sandbox recipient allowlist; approval to add operation correlation header/body; confirm independent readback is possible for the chosen mailbox.

## 3. `calendar.create_event`

| Field | Proposal |
|-------|----------|
| Contract version | `agentsuite/calendar.create_event/v1` |
| Execute | Existing `tools.calendar.create_event` |
| Observe | Calendar `events.get` or list-by-extended-property containing operation id |
| Effects | `receipt`, `event_id` (if observed), `summary`, `operation` |
| Correlation | Extended private property `agentsuiteOperation` when API supports it |
| Gap | Without extended properties, observe may only work when event_id survived — conflicts with lost-response rule |

**Authorization decision needed:** sandbox calendar id; permission to set extended properties; accept NO_EVIDENCE when correlation impossible.

---

## Explicit non-enablement

Until you approve the above bindings and sandbox targets:

- `NALVIS_JOB_TYPES` remains `github.create_issue,github.comment_issue`
- No Jira/Gmail/Calendar adapters are registered for dispatch
- Draft JSON stubs may be added under `portable_core/src/aip/nalvis/contracts/` for review only

Reply with approvals / modifications per connector (1–3) to proceed with sandbox enablement.
