# Repository audit report — AgentSuite runtime restoration

## Objective

Restore the existing V1 agentic automation spine to a working, reproducible baseline without redesigning architecture (Authority: Temporal + Postgres + Redis + FastAPI + OpenAI Agents SDK + ops console).

## Authority alignment

Anchored to `AUTHORITY.md`:

- V1 legacy baseline (compatibility): KG ingest, catalog synthesis, Temporal Company/Product runs, connectors, HIL, evidence validation
- V2 modules present as **opt-in WIP** (`brain_*`, `knowledge_*`) — default worker path remains V1 (`BRAIN_V2_WORKER_ENABLED=false`)
- Anti-example-coding: Director refuses free-text invention when LLM fails

## Git safety

| Item | Value |
|------|--------|
| Starting branch | `architecture/v2-foundation` @ `cb4a1a4` |
| Restoration branch | `fix/agentsuite-runtime-restoration` (created; not pushed) |
| Primary restoration commit | `3f31044` — connectivity + director/calendar/frontend fixes |
| Branch tip | `git rev-parse HEAD` (includes baseline docs + preserved V2 WIP) |
| Uncommitted WIP | Preserved on the new branch (V2 brain/knowledge + restoration fixes) |
| Original branch | Untouched (no merge/push) |

## Architecture summary

Three planes (unchanged):

1. **Control** — FastAPI (`apps/api`) + React ops console (`frontend/`)
2. **Execution** — Temporal worker (`apps/worker/main.py`) + `aip.orchestration` workflows/activities + OpenAI Agents SDK wrap (`aip.runtime.agents_sdk`)
3. **Data** — PostgreSQL source of truth (`aip.db`), Redis coordination, Temporal durability

Domain engine lives in `portable_core` (`aip.*`).

## Confirmed defects and root causes

| Sev | Defect | Root cause | Disposition |
|-----|--------|------------|-------------|
| P0 | Host Postgres auth failed with compose credentials on `127.0.0.1:5432` | On this Windows/Docker Desktop host, `127.0.0.1:5432` and `localhost:5432` reach **different** Postgres servers (SSL probe `S` vs `N`) | **Fixed** — DSNs prefer `localhost`; documented in `.env.example`, `config.py`, `docs/SETUP.md` |
| P0 | `.env` `DATABASE_URL` pointed at SQLite while sync URL was Postgres | Stale local config drift | **Fixed** locally in `.env` (gitignored) |
| P0 | OpenRouter LLM returns `401 User not found` | Invalid/expired `OPENROUTER_API_KEY`; `OPENAI_API_KEY` empty | **Blocker documented** — not fabricated as working |
| P0 | Gmail OAuth refresh fails (`400` / expired refresh token) | Stale `GMAIL_REFRESH_TOKEN` | **Blocker documented** — re-consent required |
| P1 | Director test failed when LLM configured but broken | On LLM exception, notes lacked refuse-closed language | **Fixed** — fail-closed notes in `director/router.py` |
| P1 | Calendar integration reported `healthy` while sharing failed Gmail OAuth | Smoke console payload ignored Gmail OAuth error for calendar | **Fixed** — calendar marked `degraded` when Gmail OAuth fails |
| P1 | Frontend hydrate had no error path (infinite “Loading console…”) | `hydrate()` rejection left `hydrated=false` forever | **Fixed** — error + retry UI in `App.tsx` |
| P1 | Frontend unit test expected Projects landing | App index redirects to `/ops` | **Fixed** — test asserts empty ops console |
| P2 | Conflicting editable install: pip package `aip` from `E:\cdcproj\CDC` alongside `agentsuite-portable-core` | Both put `aip` on `sys.path`; agentsuite currently wins via `.pth` order | **Documented** — reinstall portable_core; avoid CDC `aip` on same interpreter |
| P2 | `OFFLINE_DEMO_MODE` defaulted true and unset in `.env` | Config default | **Set false** locally for live restoration |
| P2 | FastAPI `@app.on_event("startup")` deprecated | Starlette/FastAPI API evolution | Noted; not changed this milestone |
| Obs | Duplicate `github.create_issue` with same title created issues **#17 and #18** | Idempotency key does not dedupe by title across runs | Documented reliability limitation (no new idempotency system added) |

## Suspected issues (not fully proven)

| Issue | Why suspected |
|-------|----------------|
| Frontend “Loading console…” flicker under Cursor browser automation | Screenshots often captured mid-hydrate; CDP later showed live content |
| Calendar “healthy” historically misled operators | Confirmed after code read; fixed above |
| V2 Alembic knowledge migrations vs `init_db()` | WIP path; schema bootstrap explicitly skips `knowledge_*` tables — correct, but easy to mis-operate if Brain worker enabled without migrations |

## Agent and connector capability matrix

| Specialization | Synthesized | Routed (structured plan) | Live mutate | Validated | Notes |
|----------------|-------------|--------------------------|-------------|-----------|-------|
| GitHub Issue Manager | Yes | Yes | **Yes** (`analytics-resume` #16/#17/#18) | PASS | Sandbox repo |
| GitHub PR Reviewer | Yes | Yes | **Yes** (PR #15 review) | PASS | App-installed `nalvis-landing` |
| GitHub CI/CD | Yes | Yes | **Yes** (workflow file commit) | PASS | Required HIL approve |
| Jira Sync | Yes | Yes | **Yes** (`SCRUM-8`) | PASS | Atlassian MCP |
| Gmail Comms | Yes | Skipped in smoke when degraded | **No** | N/A | OAuth blocker |
| Calendar Scheduler | Yes | Attempted | **Failed** | FAIL | Same OAuth |
| Validation Agent | Yes | Auto after writes | N/A (read-only) | PASS/FAIL emitted | Independent evidence reads observed in worker logs |
| Director | Routing component (not catalog stamp) | Free-text blocked by LLM 401; structured plan OK | N/A | N/A | Refuse-closed without LLM |

Unsupported stubs from richer KGs (Notion/Slack) remain non-executable when inventory mentions them.

## Complete list of fixes (this milestone)

1. Prefer `localhost` for Postgres/Redis/Temporal defaults (`.env.example`, `aip.config`)
2. Local `.env` DSN + `OFFLINE_DEMO_MODE=false` (not committed)
3. Director LLM failure notes fail closed (`aip/director/router.py`)
4. Calendar health inherits Gmail OAuth failure (`aip/connectors/smoke.py`)
5. Frontend hydrate error/retry (`frontend/src/App.tsx`)
6. Frontend empty-console test aligned to `/ops` (`frontend/src/test/app.test.tsx`)
7. Setup troubleshooting updates (`docs/SETUP.md`)
8. Reinstalled `agentsuite-portable-core` / `agentsuite` editable packages with Alembic/SQLAlchemy deps from WIP `pyproject.toml`
9. Baseline evidence under `reports/baseline/`

## Preserved but not activated

Uncommitted V2 foundation (brain, knowledge plane, Alembic migrations, architecture docs) remains on the branch. Default runtime does **not** enable `BRAIN_V2_WORKER_ENABLED`.

## Test results

| Suite | Result |
|-------|--------|
| `pytest` core portable_core + apps/api | **39 passed** |
| `vitest` `src/test/app.test.tsx` | **4 passed** |
| `scripts/infra_health.py` | **OK** |
| `python -m apps.worker.hello_runner` | **OK** |
| `scripts/ship_smoke.py` | Partial **ok=false** due to LLM/Gmail/Calendar blockers; GitHub+Jira live paths true |

## Additional findings from parallel audits

Merged from [Audit frontend tests docs](e5146247-1fa4-4373-9558-47d9d7054e98) and [Audit backend runtime](db1eddf1-7ef1-48c9-9693-73c8d57cb650):

| Sev | Finding | Status |
|-----|---------|--------|
| Critical | `AUTHORITY.md` / `PHASES.md` are gitignored — clones cannot read the linked source of truth | Unresolved (local-only by design today) |
| P1 | Write activities retry up to 3× without connector write idempotency | Reliability gap (documented; not redesigned) |
| P1 | Agents SDK LLM path can double-execute if tool output is unparseable | Reliability gap |
| P1 | Optional `.[agents]` install required for MCP GitHub/Jira | Documented in reproduction |
| P2 | `.env.example` previously advertised unused `LLM_MODE` / missing Brain knobs | Fixed in follow-up |
| P2 | Frontend README / HttpAdapter still said “future API” | Fixed in follow-up |
| P2 | No Python lockfile / no CI workflows | Unresolved reproducibility gap |
| P2 | Current V1 ingest depends on preserved `aip.architecture` package | Preserved on this branch; do not delete without restoring `kg/persist.py` |
| Info | Frontend test `/ops` vs Projects mismatch | Fixed earlier this milestone |

## Known limitations / unresolved blockers

1. Valid OpenAI or OpenRouter key required for free-text Director / LLM synthesis proof
2. Gmail refresh token must be renewed for Gmail + Calendar live writes
3. Title-level duplicate GitHub issues are not suppressed across runs
4. Do not declare Gmail/Calendar/LLM free-text routing as operational until blockers cleared
5. Competing Postgres on `127.0.0.1:5432` may still confuse tools that hardcode that host
6. `AUTHORITY.md` remains gitignored — share privately or publish a surrogate for new clones
7. No committed Python lockfile / CI to catch frontend or spine regressions automatically

## Operational verdict

**Partially operational baseline restored.** Infrastructure, control plane, worker, KG→agents, GitHub+Jira durable runs with HIL and validation work on sandbox resources. Gmail/Calendar and live LLM routing remain explicitly blocked.
