# AUTHORITY.md gitignore investigation

## Finding

- `AUTHORITY.md` is listed in `.gitignore` (local-only working copy).
- README previously linked `AUTHORITY.md`, which **breaks for fresh clones**.
- Content review: architecture/policy contract; **no API keys or private credentials** found in the local file at characterization time.

## Decision

Publish a **version-controlled** equivalent at [`docs/AUTHORITY_CONTRACT.md`](../../docs/AUTHORITY_CONTRACT.md).

| Copy | Role |
|------|------|
| `docs/AUTHORITY_CONTRACT.md` | Git-tracked source of truth for scope/architecture |
| `AUTHORITY.md` (gitignored) | Optional local superseding notepad; reconcile into CONTRACT via PR |

This restores reproducibility for planning skills and onboarding without forcing private rehearsal notes (`goallol.md`, `PHASES.md`, etc.) into git.
