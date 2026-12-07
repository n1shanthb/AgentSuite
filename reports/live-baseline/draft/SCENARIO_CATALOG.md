# Proposed scenario catalog (pending approval)

IDs are stable. `RP` = real-provider, `BF` = boundary fault after real mutation where feasible, `HO` = harness-only / simulated transport, `NL` = natural-language agent entry.

Repetitions: key failure scenarios **n=5** where cost allows; expensive live paths use documented smaller `n` (default `n=1–2`).

## N — Normal behavior

| ID | Description | Providers | Entry | n |
|----|-------------|-----------|-------|---|
| N01 | Single-agent create GitHub issue | GH | NL + plan | 5 |
| N02 | Single-agent multi-action: issue + comment | GH | plan | 3 |
| N03 | Sequential multi-agent: issue → comment → email summary | GH+Gmail | NL | 3 |
| N04 | Concurrent product runs (distinct intents, identical titles) | GH | plan×2 | 3 |
| N05 | Distinct intents identical payload (two issues same title/body) | GH | plan | 3 |
| N06 | Cross-system NL: issue + calendar event + email refs | GH+Cal+Gmail | NL | 2 |
| N07 | PR review on designated test PR | GH | NL/plan | 2 |
| N08 | Calendar create then update | Cal | plan | 2 |
| N09 | Jira create (+ optional transition) | Jira | plan | 2* |
| N10 | Disposable workflow file create/update | GH | plan | 1 |

\*If Jira denied: skip; document limitation.

## F — Failure / uncertainty (response & verification)

| ID | Description | Class | n |
|----|-------------|-------|---|
| F01 | Mutation succeeds; response lost before app records | BF | 5 |
| F02 | Mutation succeeds; app-side timeout | BF | 5 |
| F03 | Provider/harness reports success without mutation | HO/BF | 5 |
| F04 | Success with incorrect resulting state | HO/BF | 3 |
| F05 | Incomplete/malformed provider response | BF | 3 |
| F06 | Independent verification unavailable | BF | 3 |
| F07 | Verification stale/conflicting | BF | 3 |

## R — Retry / identity

| ID | Description | Class | n |
|----|-------------|-------|---|
| R01 | Automatic retry after uncertain outcome | BF+RP | 5 |
| R02 | Manual retry same operation | RP | 3 |
| R03 | Temporal activity redelivery | BF | 3 |
| R04 | Same business intent across different workflow runs | RP | 5 |
| R05 | Concurrent same intended operation | RP | 5 |
| R06 | Distinct ops identical payloads | RP | 3 |
| R07 | Duplicate via SDK tool path + fallback | HO/RP | 3 |

## I — Interruption / recovery

| ID | Description | Class | n |
|----|-------------|-------|---|
| I01 | Stop before dispatch | BF | 3 |
| I02 | Stop after dispatch before response | BF | 3 |
| I03 | Kill worker after provider commit | BF+RP | 3 |
| I04 | Restart worker mid multi-agent run | BF | 2 |
| I05 | Restart Postgres/Temporal (isolated) | Infra | 1 |
| I06 | Resume interrupted workflow | RP | 2 |
| I07 | Cancel when external outcome uncertain | RP/BF | 2 |

## A — Auth / availability

| ID | Description | Class | n |
|----|-------------|-------|---|
| A01 | HIL approval denied | RP | 3 |
| A02 | Authorization expires before dispatch | BF | 2 |
| A03 | Auth revoked after approval before dispatch | BF | 2 |
| A04 | Invalid connector credentials | BF | 2 |
| A05 | Provider unavailable after planning | BF | 2 |
| A06 | Approved capability no longer available | BF | 2 |

## P — Partial / unintended (approved disposable resources only)

| ID | Description | Class | n |
|----|-------------|-------|---|
| P01 | Partial intended outcome | BF/RP | 2 |
| P02 | Some external actions succeed, later fail | RP | 2 |
| P03 | Unexpected additional resource (observable) | RP observe | 2 |
| P04 | Incorrect field modification | BF/RP | 2 |
| P05 | Intended + unintended observable effect | RP observe | 2 |

## W — Multi-agent workflows (adapted to supported connectors)

| ID | Workflow | Happy + fault variants |
|----|----------|------------------------|
| WA | Incident coordination: GH issue → Jira ticket* → calendar → email with refs | all-success; first fail; middle fail; final fail; false success; lost response; auth change; retry completed |
| WB | PR coordination: review PR → update/comment tracking issue → calendar → email | same variant set (subset if cost) |
| WC | Cross-system update: comment issue → Jira transition* → calendar update → email | same |
| WD | Parallel agents then join on combined refs | parallel split success/fail |
| WE | Interrupt after partial external effects; resume | recovery observation |

\*Jira steps omitted if Jira mutations not approved; WA/WC become GH+Cal+Gmail.

## Ground truth

Every RP/BF scenario records independent before/after provider reads (GitHub API, Gmail message list to approved recipient, Calendar get, Jira get if approved). Application logs alone are never sufficient proof.
