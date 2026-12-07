# Nalvis a9 upgrade + equivalent regression plan

**Constraint:** Do not modify or overwrite a8 evaluation artifacts under `reports/experiment/nalvis/` (except additive handoff docs already frozen). Do not weaken baseline characterization assertions. Do not patch Nalvis internals.

## Goals

1. Install `nalvis_runtime` **a9** wheel alongside preserved a8 vendor copy.
2. Re-run equivalent distributed + baseline suites.
3. Compare concurrency failures A/B/C from `reports/experiment/nalvis/handoff/a8-concurrency-failure-evidence.md` against a9 behavior.
4. Decide whether Codex runtime fixes match AgentSuite-observed defects.

## Layout (proposed)

```
vendor/nalvis/
  nalvis_runtime-0.1.0a8-py3-none-any.whl   # keep forever for a8 bisect
  nalvis_runtime-<a9>-py3-none-any.whl      # add when provided
  README.md
reports/experiment/nalvis/                  # a8 frozen (read-only for upgrade work)
reports/experiment/nalvis/a9/               # NEW outputs only
```

## Procedure

```powershell
# 1) Install a9 (example)
python -m pip install ./vendor/nalvis/nalvis_runtime-<A9_VERSION>-py3-none-any.whl

# 2) Confirm version
python -c "import importlib.metadata as m; print(m.version('nalvis-runtime'))"

# 3) Migrate ledger once (single-threaded) against disposable or dedicated DB preferred
#    Optional: use database nalvis_a9 to avoid mixing with a8 ledger rows
python -c "from nalvis.postgres import migrate; migrate('postgresql://agentsuite:agentsuite@localhost:5432/nalvis_a9')"

# 4) Equivalent regression (write under a9/ only)
$env:NALVIS_ENABLED='true'
$env:NALVIS_MODE='sandbox'
$env:NALVIS_BACKEND='postgres'
$env:NALVIS_PG_DSN='postgresql://agentsuite:agentsuite@localhost:5432/nalvis_a9'

python -m pytest portable_core/tests/test_reliability_characterization.py portable_core/tests/test_nalvis_integrated.py -q
python scripts/nalvis/run_baseline_comparison.py
# Then copy/move baseline-rerun outputs into reports/experiment/nalvis/a9/baseline-rerun/ manually
# or extend scripts with --out pointing at a9 paths.

python scripts/nalvis/run_distributed_characterization.py --repetitions 5 --out reports/experiment/nalvis/a9/distributed-characterization.json

# 5) Concurrency-focused repros from handoff (Failures A/B/C)
```

## Comparison checklist

| ID | a8 observation | a9 expect / record |
|----|----------------|--------------------|
| A | DeadlockDetected on concurrent migrate / RLS ALTER | Still deadlocks? Single-flight? Clean error? |
| B | SerializationFailure ×3 on 4-way same-op submit; oracle writes=1 | Errors gone? Still 1 write? |
| C | psycopg “another command is already in progress” | Absent / rarer / unchanged? |
| Suite | dup=0, false_success=0, legit=30 (a8 mix) | Compare apples-to-apples JSON |

## Non-goals

- Rewriting a8 JSON/reports in place
- Changing `test_reliability_characterization.py` assertions
- Editing installed Nalvis package sources
