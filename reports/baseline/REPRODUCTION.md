# Reproduction commands — restored baseline

Do **not** commit secrets. Copy `.env.example` → `.env` and fill credentials.

## 1. Branch / packages

```powershell
cd e:\agentsuite
git checkout fix/agentsuite-runtime-restoration
pip install -e "./portable_core[dev]"
pip install -e ".[dev,agents]"
cd frontend; npm install; cd ..
```

Confirm `aip` resolves to this repo:

```powershell
python -c "import aip; print(aip.__file__)"
# expect: ...\agentsuite\portable_core\src\aip\__init__.py
```

If another project’s editable `aip` wins, uninstall it or ensure `agentsuite-portable-core` is installed last.

## 2. Environment (no secrets)

Critical non-secret settings:

```
DATABASE_URL=postgresql+asyncpg://agentsuite:agentsuite@localhost:5432/agentsuite
DATABASE_URL_SYNC=postgresql://agentsuite:agentsuite@localhost:5432/agentsuite
REDIS_URL=redis://localhost:6379/0
TEMPORAL_HOST=localhost:7233
TEMPORAL_NAMESPACE=default
TEMPORAL_TASK_QUEUE=agentsuite-main
OFFLINE_DEMO_MODE=false
# Prefer localhost over 127.0.0.1 for Postgres on Windows/Docker Desktop
# Live LLM = valid OPENAI_API_KEY or OPENROUTER_API_KEY (LLM_MODE is unused)
```

Frontend:

```
# frontend/.env
VITE_API_MODE=http
```

## 3. Infrastructure

```powershell
docker compose up -d
python scripts/infra_health.py
# expect OK for postgres, redis, temporal
```

Shutdown:

```powershell
docker compose down          # keep volumes
docker compose down -v       # DESTRUCTIVE — wipe DB volumes (ask before using)
```

## 4. Application processes (3 terminals)

```powershell
uvicorn apps.api.main:app --host 127.0.0.1 --port 8000
python -m apps.worker.main
cd frontend; npm run dev
```

Smoke Temporal:

```powershell
python -m apps.worker.hello_runner
```

## 5. Automated checks

```powershell
python -m pytest portable_core/tests/test_portable_core.py portable_core/tests/test_domain_models.py portable_core/tests/test_agents_sdk_runtime.py portable_core/tests/test_auditor_smoke_repos.py portable_core/tests/test_job_draft.py portable_core/tests/test_approval_preview.py apps/api/tests -q
npm test --prefix frontend -- src/test/app.test.tsx
python scripts/smoke_connectors.py --health
python scripts/ship_smoke.py
```

## 6. Manual HIL

1. Start a plan that requires HIL (e.g. `github.create_or_update_workflow` or `github.review_pr`).
2. `GET /api/approvals` → pending item.
3. `POST /api/approvals/{id}/decide` with `{"decision":"approved"}` or `"denied"`.
4. Confirm job status + validation via `/api/jobs` and `/api/validations`.
5. Ops console: http://localhost:5173 (Live API badge).

## 7. Troubleshooting

| Symptom | Action |
|---------|--------|
| Postgres password auth failed | Use `localhost` not `127.0.0.1`; check competing Postgres |
| Runs stuck queued | Start worker |
| LLM free-text routes empty | Fix OpenRouter/OpenAI key (`/api/llm/status` only shows configured, not valid) |
| Gmail/Calendar fail | `python scripts/google_oauth_consent.py` |
| Console stuck loading | Ensure API up; frontend now shows hydrate error + Retry |

## 8. Isolation reminder

Use only sandbox repos/accounts configured in `SMOKE_*` variables. Proof artifacts land under `data/smoke_proof/` and `reports/baseline/`.
