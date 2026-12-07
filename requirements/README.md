# Python dependency locks

| File | Purpose |
|------|---------|
| `ci-lock.txt` | `pip freeze --exclude-editable` snapshot used by GitHub Actions |

## Refresh

```powershell
pip install -e "./portable_core[dev]"
pip install -e ".[dev,agents]"
pip freeze --exclude-editable > requirements/ci-lock.txt
```

Editable packages `agentsuite` and `agentsuite-portable-core` are installed from the repo in CI after the lock install.
