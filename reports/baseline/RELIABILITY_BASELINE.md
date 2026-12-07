# Reliability baseline (observed)

Scope: measure existing behavior; do not add major new reliability mechanisms this milestone.

## Environment / workload

- Host: Windows 10 (build 26300), Docker Desktop
- Infra: compose Postgres 16, Redis 7, Temporal 1.27.2
- Workload: `scripts/ship_smoke.py` structured multi-connector plan + additional CI/CD HIL + duplicate issue probe + HIL deny
- Sandbox resources: `n1shanthb/analytics-resume`, `n1shanthb/nalvis-landing`, Jira `SCRUM`
- Sample sizes: small (n=1–3 per probe) — directional, not statistically powered

## Measurements

| Metric | Observed | Method / notes |
|--------|----------|----------------|
| Infra health check | ~1825 ms | `python scripts/infra_health.py` (`timings.txt`) |
| Ship smoke wall time | ~25.8 s | Includes ingest + multi-job run (`ship-smoke.txt`) |
| HelloWorkflow | success | Requires worker listening |
| External mutations (ship smoke) | GitHub issue #16, PR review on #15, Jira `SCRUM-8` | Provider HTTP 201/200 in worker logs |
| Duplicate issue titles | **2 mutations** (#17, #18) | Two CompanyRuns, same title `agentsuite-baseline-dup-probe` |
| Incorrect success verdicts | **0 observed** in sampled GitHub/Jira validations | Calendar correctly FAIL |
| HIL approve → execute | Success; workflow commit `0e5307a…` | `cicd-job-after-approve.json` |
| HIL deny | Job `failed` / `Denied by human approver` | `hil-reject-probe.json` |
| Worker crash recovery | Not injected this run | Gap recorded |
| Provider timeout injection | Not injected | Gap recorded |
| Misleading provider success | Not injected | Gap recorded |
| Lost response after commit | Not injected | Gap recorded |
| Temporal/Postgres restart under load | Not fully exercised | Compose restart path exists; gap recorded |
| Docker memory (idle-ish) | Postgres ~183 MiB, Temporal ~180 MiB, Redis ~8 MiB, UI ~7 MiB | `docker-stats.txt` |
| CPU (sample) | Temporal ~2%, others &lt;1% | Single sample |

## Observed behaviors / limitations

1. **Idempotency is per job key, not per human-visible title.** Duplicate runs create duplicate GitHub issues.
2. **Refuse-closed Director** when LLM 401: no invented jobs (good); free-text routing unavailable until key fixed.
3. **Calendar false-healthy** previously possible; fixed to degraded when Gmail OAuth fails.
4. **Validation Agent** performed independent GETs for GitHub issue/PR/review/commit evidence (worker logs).
5. **Partial run status** when mixed success/failure (`ship_smoke` run `partial` with calendar fail).

## Gaps deferred (not implemented this milestone)

- Systematic failure injection harness at provider boundary
- Compensating transactions / saga beyond Temporal retries
- Cross-run dedupe for create_issue
- Connector-level idempotency for Temporal write-activity retries (up to 3 attempts)
- Agents SDK path: avoid second `execute_job_type` when the Runner tool already mutated
- Automated worker-kill chaos script
- Authoritative provider-side mutation counting dashboard (manual inspection used)

## Effort to add a new agent tool + validation (estimate from code structure)

Observed implementation surface for an existing job type:

- Catalog entry in `SPECIALIZATION_CATALOG` (legacy)
- Executor in `aip.jobs.execute`
- Evidence contract in `aip.evidence.contracts`
- Validator path under `aip.validation`
- Optional Agents SDK wrap already generic

**Rough effort:** 0.5–2 engineering days for a same-connector tool with clear evidence; more if new OAuth/MCP surface. Not measured as a timed experiment in this run.
