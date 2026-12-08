# Nalvis runtime (vendored)

## Active experiment wheel (a10 RC)

| Field | Value |
|--------|--------|
| Version | `0.1.0a10` |
| File | `nalvis_runtime-0.1.0a10-py3-none-any.whl` |
| SHA-256 | `654dd77b64c62e451a137fe03596a41aa911512311dfb4098e434f073ae7ecfe` |
| Kit manifest | `manifest-a10.json` |
| Checksums | `checksums-a10.sha256` |
| Source commit (kit) | `b8db9cdec75e9d0e33b3086cfd6d4433d02fa8af` |
| a9 archive SHA-256 | `c3f413bcc0f11d81836d41683431dfc1c53ce5fbab0f3acfdec089e231326b5b` |

```powershell
python -m pip install ./vendor/nalvis/nalvis_runtime-0.1.0a10-py3-none-any.whl
python -c "from nalvis.postgres import migrate; migrate('postgresql://agentsuite:agentsuite@localhost:5432/nalvis')"
```

## Previous wheels

- `nalvis_runtime-0.1.0a9-py3-none-any.whl` — a9 live integration baseline on this branch.
- `nalvis_runtime-0.1.0a8-py3-none-any.whl` — historical `experiment/nalvis-integration` reports only.

Do not modify wheel contents. Integrate via AgentSuite `portable_core/src/aip/nalvis/` and documented Effect Contracts.