# Frozen a8 evaluation manifest

Do not overwrite these paths when upgrading to a9. Write a9 results under `reports/experiment/nalvis/a9/`.

| File | Role |
|------|------|
| `distributed-characterization.json` | a8 Postgres+Temporal suite raw |
| `DISTRIBUTED_INTEGRATION_REPORT.md` | a8 distributed report |
| `INTEGRATION_REPORT.md` | a8 SQLite pilot report |
| `baseline-rerun/` | frozen baseline 5-rep rerun during a8 eval |
| `handoff/a8-concurrency-failure-evidence.md` | maintainer concurrency evidence |
| `integrated-characterization.json` | SQLite integrated scenarios (if present) |

Wheel: `vendor/nalvis/nalvis_runtime-0.1.0a8-py3-none-any.whl`
