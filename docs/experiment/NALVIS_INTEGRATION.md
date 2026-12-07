# Nalvis integration experiment (`experiment/nalvis-integration`)

Sandbox-only reliability layer for consequential AgentSuite mutations. Does **not** replace agents, Temporal Product/Company workflows, connectors, policy/HIL, or Validation Agent.

## Install

```powershell
python -m pip install ./vendor/nalvis/nalvis_runtime-0.1.0a8-py3-none-any.whl
python -m pip install -e "./portable_core[dev]"
```

Wheel is unmodified vendor content. Do not patch Nalvis internals.

## Enable (sandbox)

```env
NALVIS_ENABLED=true
NALVIS_MODE=sandbox
NALVIS_BACKEND=sqlite
NALVIS_TEMPORAL_TASK_QUEUE=nalvis-actions
```

Postgres backend uses a **separate** DB (`nalvis`) on the shared Postgres instance and the shared Temporal host with queue `nalvis-actions` (never `agentsuite-main`).

## Controlled boundary

Integrated job types (`github.create_issue`, `github.comment_issue` initially) enter `execute_job_type` → `aip.nalvis.controlled.execute_via_nalvis` from:

- Temporal `execute_job_activity`
- Agents SDK tool invocation
- Agents SDK deterministic fallback

Raw connectors run only as Nalvis execute callables after a claim.

## Evaluation

```powershell
# Frozen baseline (unchanged assertions)
python -m pytest portable_core/tests/test_reliability_characterization.py -q

# SQLite integrated path
python -m pytest portable_core/tests/test_nalvis_integrated.py -q
python scripts/nalvis/run_integrated_characterization.py --repetitions 2
python scripts/nalvis/validate_transport_contracts.py

# Distributed Postgres + Temporal (dedicated nalvis DB, scoped nalvis-actions-v1 queues)
# Requires agentsuite postgres+temporal up and database `nalvis` migrated.
$env:NALVIS_BACKEND='postgres'
python scripts/nalvis/run_baseline_comparison.py
python scripts/nalvis/run_distributed_characterization.py --repetitions 5
```

Reports: `reports/experiment/nalvis/DISTRIBUTED_INTEGRATION_REPORT.md`

## HTTP / MCP expansion

Reviewed draft contracts live under `portable_core/src/aip/nalvis/contracts/`. MCP fingerprints are filled by the validation script against the local sandbox server. Production GitHub origins/credentials require a separate human review before any non-sandbox use.
