# Nalvis runtime (vendored)

## Active experiment wheel (a9 RC)

| Field | Value |
|--------|--------|
| Version | `0.1.0a9` |
| File | `nalvis_runtime-0.1.0a9-py3-none-any.whl` |
| SHA-256 | `3d6a69b36a0eee0706f4baa071f60789d8165a8b50eee13d22c0c7d925637a72` |
| Kit manifest | `manifest-a9.json` |
| Checksums | `checksums-a9.sha256` |
| Source commit (kit) | `b8db9cdec75e9d0e33b3086cfd6d4433d02fa8af` |

```powershell
python -m pip install ./vendor/nalvis/nalvis_runtime-0.1.0a9-py3-none-any.whl
python -c "from nalvis.postgres import migrate; migrate('postgresql://agentsuite:agentsuite@localhost:5432/nalvis')"
```

## Legacy a8 wheel

`nalvis_runtime-0.1.0a8-py3-none-any.whl` remains for historical `experiment/nalvis-integration` reports only.

Do not modify wheel contents. Integrate via AgentSuite `portable_core/src/aip/nalvis/` and documented Effect Contracts.