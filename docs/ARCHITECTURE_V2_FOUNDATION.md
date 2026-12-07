# Architecture V2 Foundation (Phase 0)

**Branch:** `architecture/v2-foundation`  
**Authority alignment:** Phase 0 — Foundation and legacy isolation (`AUTHORITY.md`)  
**Date:** 2026-11-16  

This document describes **what Phase 0 actually changed**. Unimplemented V2 capabilities are labeled as such — not operational.

---

## 1. Branch and baseline

- Created from `main` @ `cb4a1a4` (local tip at branch creation).
- Working tree had only untracked `docs/AGENTSUITE_ARCHITECTURE_DISCOVERY.md` (safe).
- `AUTHORITY.md` remains **gitignored** locally; not modified in this phase.
- **No commit/push** unless separately instructed.

---

## 2. Legacy paths isolated

| Path | Classification | Notes |
|------|----------------|-------|
| `aip.kg.synthesizer.SPECIALIZATION_CATALOG` | **Legacy-only** | Module docstring marked LEGACY; still used by compatibility |
| `propose_agents_from_inventory` / `_propose_via_catalog` / `_propose_via_llm` | **Compatibility** | Called only through `LegacyCatalogAgentSynthesizer` from ingest |
| `audit_agent_proposals` | **Compatibility / Future boundary** | Still groundedness gate for catalog; V2 will extend |
| `ingest_context` | **Compatibility** | Explicitly selects `LEGACY_CATALOG`; `FUTURE_BRAIN` raises |
| Demo smoke/primary/`GMAIL_USER` injection | **Compatibility** | Behind `inject_demo_defaults=True` only |

---

## 3. Compatibility paths still active

- `POST /api/context/ingest` → `ingest_context(..., inject_demo_defaults=True, synthesis_mode=legacy_catalog)`
- Temporal `ingest_kg_activity` → same `ingest_context`
- Direct imports of `propose_agents_from_inventory` in existing tests still work
- Stable agent IDs: `agt-{role}-{product}` unchanged
- Unsupported stubs still get empty `tool_scope`

---

## 4. Infrastructure preserved (untouched behavior)

- Temporal workers / `CompanyRunWorkflow` / `ProductRunWorkflow` / inbound / validation
- OpenAI Agents SDK adapter
- GitHub / Jira / Gmail / Calendar connectors + job handlers
- Evidence contracts, validation, HIL, policy engine, audit events
- Workspace scope enforcement in Routing Auditor
- Redis rate limiting
- **No LangGraph**, **no second orchestrator**, **no new DB tables/migrations**

---

## 5. New boundaries introduced

```
portable_core/src/aip/architecture/
  __init__.py
  synthesis.py      # AgentSynthesisStrategy, LegacyCatalog…, FutureOrganizationalBrain…
  ingest_stages.py  # extract_inventory, provision_workspaces…, persist_* , run_legacy_catalog_synthesis
```

| Symbol | Role |
|--------|------|
| `LegacyCatalogAgentSynthesizer` | Explicit V1 catalog propose+audit |
| `FutureOrganizationalBrainSynthesizer` | Raises `NotImplementedError` — no catalog fallback |
| `get_synthesis_strategy(mode)` | Resolve by `SynthesisMode`; unknown modes error |
| `extract_inventory` | KG → inventory only |
| `provision_workspaces_from_inventory(..., inject_demo_defaults=False\|True)` | Workspaces without/with demo injection |
| `run_legacy_catalog_synthesis` | Rejects non-legacy strategies |

---

## 6. Call sites changed

```
apps/api/routes_control.py          → ingest_context (unchanged import)
aip/orchestration/activities.py     → ingest_context (unchanged import)
aip/kg/persist.ingest_context       → stages + LegacyCatalogAgentSynthesizer (refactored)
```

New code must **not** import `SPECIALIZATION_CATALOG` as the V2 agent universe.

---

## 7. Intentionally unimplemented

- Organizational Brain
- Living KG storage / sync
- Workflow IR / compiler / first-class workflow tables
- Dynamic capability registry / hot-install connectors
- Per-agent resource ACL enforcement (interfaces do not advertise false guarantees)
- LangGraph
- Fine-grained cross-workspace grants

---

## 8. Pending architecture decisions

See `AUTHORITY.md` decision registry: KG physical store, Workflow IR, connector plugin loader, Temporal compilation pattern, workspace discovery algorithm, river UI library.

---

## 9. How future modules avoid legacy synthesis

1. Depend on `AgentSynthesisStrategy` / `FutureOrganizationalBrainSynthesizer`, not `propose_agents_from_inventory`.
2. Never catch Brain `NotImplementedError` and fall back to `LegacyCatalogAgentSynthesizer`.
3. Provision workspaces with `inject_demo_defaults=False` unless writing an explicit demo/compat path.
4. Do not treat `EXECUTABLE_SYSTEMS` or catalog roles as the closed set of agent identities.
5. Do not assume workspace membership ⇒ full resource access in new authorization designs.

---

## 10. Tests

File: `portable_core/tests/test_architecture_v2_foundation.py`

Coverage:

1. Legacy synthesizer still stamps catalog / unsupported empty tools  
2. Future brain does not call catalog  
3. Workspace provision independent of synthesis; no demo leak when `inject_demo_defaults=False`  
4. Demo injection still works when explicitly enabled  
5. Stable agent id shape  
6. Temporal workflows still registered  
7. `ingest_context(synthesis_mode=future_brain)` raises  
8. `run_legacy_catalog_synthesis` rejects future strategy  

**Executed (2026-11-16):**

```text
python -m pytest portable_core/tests/test_architecture_v2_foundation.py -q
→ 10 passed

python -m pytest portable_core/tests/test_architecture_v2_foundation.py \
  portable_core/tests/test_ship_kg_llm.py apps/api/tests/test_control_plane.py -q
→ 23 passed, 1 failed
```

Pre-existing failure (unrelated to Phase 0):  
`apps/api/tests/test_control_plane.py::test_director_refuses_example_invention`  
(asserts Director note wording `"refusing"` / `"no structured"` — not touched by this phase).

Live connectors / Temporal E2E / full UI not re-verified in Phase 0.

---

## 11. Remaining coupling / migration risks

- Director routing still selects by catalog-like roles and `job_type` (Preserve for now; not Phase 0 rewrite).
- Auditor still restores catalog tools for catalog roles.
- Many call sites still import synthesizer symbols directly (compat).
- Smoke/app repo allowlists outside KG remain in execute/auditor (demo/prod confusion risk).
- Removing catalog requires a real Brain + capability registry (Phase 1+).

---

## Compact dependency diagram

```mermaid
flowchart TB
  subgraph api [Control plane]
    IngestAPI["POST /context/ingest"]
  end

  subgraph stages [Phase 0 stages]
    Inv["extract_inventory"]
    Prov["provision_workspaces_from_inventory"]
    Legacy["LegacyCatalogAgentSynthesizer"]
    Brain["FutureOrganizationalBrainSynthesizer"]
    PersistA["persist_agents_from_audit"]
  end

  subgraph preserve [Preserved runtime]
    Temporal["Temporal workflows"]
    Jobs["job_type handlers"]
    Conn["Connectors + evidence + HIL"]
  end

  IngestAPI --> Inv --> Prov
  IngestAPI -->|"explicit legacy_catalog"| Legacy --> PersistA
  IngestAPI -->|"future_brain"| Brain
  Brain -.->|"NotImplemented — no fallback"| Legacy
  Temporal --> Jobs --> Conn
```

**Current vs future:** Today ingest always uses legacy mode by default for API compatibility. Future brain mode is a hard boundary. Runtime execution remains Temporal + connectors.
