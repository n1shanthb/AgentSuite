# AgentSuite runtime restoration baseline

**Branch:** `fix/agentsuite-runtime-restoration`  
**Restoration fix commit:** `3f31044`  
**Branch tip:** use `git rev-parse HEAD` on this branch (not pushed)  
**Date:** 2026-12-07 (local)  
**Environment:** Windows 10, Python 3.11.9, Node 22.13.0, Docker Desktop

This directory holds evidence from the restoration milestone. Measurements and outcomes below are observed, not invented.

## Quick status

| Area | Result |
|------|--------|
| Docker infra (Postgres/Redis/Temporal) | **OK** after DSN host fix |
| API + Temporal worker | **OK** |
| KG ingest → agent synthesis | **OK** |
| GitHub issue / PR review / CI workflow | **Live PASS** on sandbox repos |
| Jira create ticket | **Live PASS** |
| Gmail / Calendar writes | **Live PASS** (OAuth renewed) |
| Director free-text LLM routing | **Live OK** (OpenRouter key valid) |
| HIL approve / deny | **OK** |
| Independent validation | **PASS** observed on live mutations |
| Frontend ops console | **Loads Live API** (`VITE_API_MODE=http`) |
| Full `ship_smoke.py` | **`ok: true`** — see `ship-latest-complete.json` |
| Reliability characterization | **Complete** — see `reliability/RELIABILITY_CHARACTERIZATION.md` (duplicates & false-success reproduced; not “fixed”) |

## Reports in this folder

| File | Contents |
|------|----------|
| `AUDIT_REPORT.md` | Repository audit, defects, architecture |
| `RELIABILITY_BASELINE.md` | Reliability probes and gaps |
| `REPRODUCTION.md` | Commands to reproduce the restored baseline |
| `ship-latest.json` | Ship smoke proof (live mutations) |
| `api-health.json` / `infra-health.json` / `integrations-health.json` | Health snapshots |
| `cicd-job-after-approve.json` | CI/CD after HIL approve |
| `hil-reject-probe.json` | HIL deny path |
| `duplicate-issue-probe.json` | Duplicate mutation observation |
| `validation-verdicts.txt` | Observed validation outcomes |
| `unit-tests-final.txt` | Pytest core suite |
| `frontend-tests-final.txt` | Vitest console suite |
| `docker-stats.txt` | Container CPU/memory sample |
| `timings.txt` | Measured timings |
| `final-state-summary.json` | Post-reingest console snapshot |
| `reliability/` | Fault-injection harness results, inventory, AUTHORITY investigation |
