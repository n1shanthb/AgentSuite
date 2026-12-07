# Reproducible commands

Full detail lives in `consolidated_report.md` § REPRODUCIBLE_COMMANDS.

## Phase 1 — ordinary live

```powershell
$env:SMOKE_GITHUB_OWNER='n1shanthb'
$env:SMOKE_GITHUB_REPO='nalvis-landing'
$env:SMOKE_GITHUB_APP_REPO='n1shanthb/nalvis-landing'
$env:OFFLINE_DEMO_MODE='false'
# worker: python -m apps.worker.main
python -u scripts/live_baseline/run_eval.py
python -u scripts/live_baseline/rescore.py
python -u scripts/live_baseline/fault_fixtures.py   # harness-only historical
```

## Phase 2 — live + injected fault

```powershell
$env:LIVE_FAULT_ENABLED='1'
$env:SMOKE_GITHUB_OWNER='n1shanthb'
$env:SMOKE_GITHUB_REPO='nalvis-landing'
$env:SMOKE_GITHUB_APP_REPO='n1shanthb/nalvis-landing'
$env:OFFLINE_DEMO_MODE='false'
# Replace ordinary worker with:
# python -u -m scripts.live_baseline.fault_worker
python -u scripts/live_baseline/run_fault_eval.py
# Incremental helpers used in this campaign:
# python -u scripts/live_baseline/run_fault_priority.py
# python -u scripts/live_baseline/run_fault_tail.py
# python -u scripts/live_baseline/run_fault_w_rerun.py
```

Evidence: `reports/live-baseline/raw/fault/` · Metrics: `METRICS_FAULT.json` · Tags: `agentsuite-live-baseline-phase1`, `agentsuite-live-baseline-v1`.

## Evidence hardening (v1.1) — read-only

```powershell
python -u scripts/live_baseline/recover_evidence.py
python -u scripts/live_baseline/build_benchmark_manifest.py
```

Outputs: `reports/live-baseline/evidence/hardened/` · `METRICS_HARDENED.json` · `benchmark/manifest.json` · `BENCHMARK_READINESS.md`  
Tags: `agentsuite-live-baseline-v1.1`, `agentsuite-live-baseline-v1.2` (preserves `v1`).

## W05 minimal re-test (approved 2 GH + 1 mail)

```powershell
# fault worker must be running with LIVE_FAULT_ENABLED=1
python -u scripts/live_baseline/run_fault_w05_retest.py
```

See `evidence/hardened/W05_RETEST_r99.md`.
