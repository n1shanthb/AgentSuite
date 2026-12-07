# Reliability characterization — reproduction commands

```powershell
cd e:\agentsuite
git checkout fix/agentsuite-runtime-restoration

# Deps (locked transitive set + editables)
pip install -r requirements/ci-lock.txt
pip install -e "./portable_core[dev]"
pip install -e ".[dev,agents]"

# CI-safe tests (no credentials)
python -m pytest portable_core/tests/test_reliability_characterization.py -q
python -m pytest portable_core/tests/test_portable_core.py portable_core/tests/test_domain_models.py portable_core/tests/test_agents_sdk_runtime.py portable_core/tests/test_auditor_smoke_repos.py portable_core/tests/test_job_draft.py portable_core/tests/test_approval_preview.py apps/api/tests/test_api.py -q

# Full characterization (writes reports/baseline/reliability/)
python scripts/reliability/run_characterization.py --repetitions 5

# Optional: restart postgres+temporal and measure recovery
python scripts/reliability/run_characterization.py --repetitions 1 --live-infra

# Frontend CI-equivalent
cd frontend
npm ci
npm test
npm run typecheck
```

Evidence paths:

- `reports/baseline/reliability/RELIABILITY_CHARACTERIZATION.md`
- `reports/baseline/reliability/characterization-published.json`
- `reports/baseline/reliability/raw/`
