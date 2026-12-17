# Vendored claim/observe engine

Unmodified wheel used by `aip.reliability`. Do not edit the wheel.

| Field | Value |
|--------|--------|
| Version | `0.1.0a10` |
| File | `nalvis_runtime-0.1.0a10-py3-none-any.whl` |
| SHA-256 | `654dd77b64c62e451a137fe03596a41aa911512311dfb4098e434f073ae7ecfe` |

```powershell
python -m pip install ./vendor/nalvis/nalvis_runtime-0.1.0a10-py3-none-any.whl
```

The product ledger database is `reliability` on the existing Postgres instance. The worker polls this engine's queues on the existing Temporal server (`localhost:7233`). Product workflows stay on `agentsuite-main`.
