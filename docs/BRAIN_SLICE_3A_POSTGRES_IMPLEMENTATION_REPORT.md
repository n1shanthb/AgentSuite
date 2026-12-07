# Brain Slice 3A PostgreSQL durability â€” implementation report

Date: 2026-11-25. Branch: `architecture/v2-foundation`.

**GO for explicitly enabled, deterministic V2 development durability. NO-GO for shared/staging/production migration or rollout. Slice 3B is not authorized by this result.**

The approved implementation attachment supersedes the schema proposal's earlier authoring hold. The proposal itself was not revised. `AUTHORITY.md` was not changed. No commit, push, connector write, agent/workflow synthesis, activation, inference purchase, or live model evaluation was performed.

## Implemented behavior and authority alignment

- **Organizational Brain â†’ Deterministic responsibilities:** grounded discovery persists through `PostgresBrainStore`; Synapse/Phase 2A remain authoritative for organizational knowledge. The memory store remains available for isolated tests.
- **End-result goals â†’ Reliable by design / Canonical architecture â†’ Temporal:** Brain workflow registration is opt-in; PostgreSQL stores jobs, subject identity, proposals, leases, and minimized attempts. Activity retries use the same job ID and cannot republish a completed job. Changed scope, pin policy, or reasoning mode under an existing job ID is rejected.
- **Security and execution invariants / Observability & audit:** publication and Phase 2A revocation serialize on `knowledge_identities FOR UPDATE`. Proposal bodies are immutable, audit history is append-only, and every initial audit status and legal status transition requires its exact same-transaction audit event.
- **Automatic discovery and policy-controlled activation:** this implementation stays discovery-only. Database checks require JSON boolean `activation_eligible=false`, `mode=discovery_only`, and exactly empty agents/workflows arrays. Missing fields, JSON nulls, strings in place of booleans, and executable definitions fail. Future executable artifacts require separate tables.

Publication locks the Brain lease, job, knowledge identity, then the pin and fingerprint/subject records. Fingerprint advisory locking occurs **before** candidate resolution. The view lease and identity lock additionally serialize concurrent writers. A multi-subject fingerprint match creates a merge proposal without changing any subject identity.

Pin validation includes company, snapshot reference, snapshot ID, body hash, ordering domain, applied state, and the identity's current access epoch. Epoch is an authorization observation, not a comparison against the snapshot's historical epoch. The assessment's final pin must match the locked job pin in full.

Freshness and lease validity use PostgreSQL `clock_timestamp()` after lock acquisition and again at publication/terminalization. Authorization requires active mapping, Brain read authorization, an allowed observation, a nonfuture observation timestamp, and freshness bounded by the smaller of 300 seconds and the identity's configured maximum age. Withdrawn grounding cannot publish.

Subject updates, fingerprints, proposal insertion, companion audit insertion, latest-proposal reference, attempts, and exactly-one-row job terminalization commit in one transaction. Exceptions roll everything back, retaining only the separately committed running-job marker and lease acquisition for recovery. Structured-output/time-limit hypothesis failures are recorded in a separate fenced failure transaction after rollback; they never generate `no_automation` as fabricated success. Authorization/database/lease errors propagate to orchestration and leave interrupted work recoverable.

## Migration and installed objects

Alembic revision **`20261125_0002`**, parent `20261117_0001`.

Installed seven tables in the disposable database:

- `brain_jobs`
- `brain_subjects`
- `brain_subject_fingerprints`
- `brain_proposals`
- `brain_proposal_audit_events`
- `brain_leases`
- `brain_hypothesis_attempts`

The captured catalog contains **48 constraints**, including the additive knowledge snapshot composite unique, and **7 application triggers**. The complete constraint, index, and trigger definitions are in [persisted-evidence.json](validation/brain_slice_3a_postgres/persisted-evidence.json).

Important enforcement:

- Composite company/view FKs connect jobs, subject origins, proposals, fingerprints, attempts, and latest subject proposals. Jobs reference `(company_id, snapshot_ref_id)`; a trigger verifies the remaining pin fields.
- `UNIQUE(company_id, snapshot_ref_id)` is added to `knowledge_snapshots` only when an equivalent two-column unique/primary constraint is absent. Downgrade retains this additive prerequisite because it could have predated this revision. The Phase 2A ORM declares the same unique.
- Fingerprints have a **non-unique** lookup index and uniqueness only for `(company_id, knowledge_view_id, fingerprint_value, subject_id)`.
- Proposal hashing is explicitly `sha256:` plus SHA-256 of UTF-8 **PostgreSQL JSONB text**. Insertions compute and independently verify this canonical representation on the server; hash-shaped but incorrect values fail. This is a separate hash contract from Synapse snapshot hashing.
- Proposal immutability covers the complete envelope/body/hash/fencing/creation fields. Proposal deletion is also blocked. Audit UPDATE/DELETE are blocked.
- The server binds audit versions and `xid8` transaction identities. The deferred trigger matches proposal ID, exact audit version, from/to status, and current transaction. No timestamp heuristic is used. Proposal insertion precedes audit insertion, respecting the immediate FK.
- Hypothesis attempts store opaque IDs and validation labels; prompts, raw claims, and evidence bodies are not stored by the adapter. Redaction and expiry deletion methods are available.

## Executed verification

PostgreSQL **16.16**, dedicated localhost container `agentsuite-brain3a-pg16`, port **55432**, database **`brain_slice3a_disposable`**. Temporal CLI **1.10.1**, development server **1.32.2**, dedicated localhost port **57233**. No migration was applied to the existing app database.

- **68 PostgreSQL/Temporal tests passed; 0 failures, 0 errors, 0 skips.** [JUnit results](validation/brain_slice_3a_postgres/postgres-results.xml).
- **76 existing Brain, Phase 2A, Temporal, and architecture tests passed; 0 failures, 0 errors, 0 skips.** [JUnit results](validation/brain_slice_3a_postgres/regression-results.xml).
- Ruff checks and Python compilation passed for the new implementation and touched Brain/worker modules.

The new suite executes migration downgrade/upgrade, durable retries, changed-job-scope rejection, SQL NULL/activation checks, invalid hashes, immutable bodies, append-only/exact-transition audits, composite scope and pin checks, authorization denial/staleness/epoch checks, complete transaction rollback, lease renewal/expiry/takeover/stale fencing, terminal row-count failure, fingerprint collisions and concurrent first create, withdrawn/rejected grounding, attempt minimization/redaction/retention, workflow replay, activity timeout recovery, and actual worker process termination/restart.

Development verification found and corrected FK declaration ordering, an ambiguous PostgreSQL optional parameter type, and proposal ordering based on transaction time. The final results above contain no failures.

### Temporal interruption and exactly-once evidence

The subprocess worker test reaches `save_job` after proposal/audit insertion and job terminalization, then pauses **before transaction commit**. The test kills that OS process. A new connection observes zero proposals and zero subjects, proving rollback on connection loss. The committed running marker remains discoverable.

The test waits for **natural server-clock lease expiry**, starts a fresh worker process with a fresh store, and lets Temporal retry the same workflow/activity/job. It verifies a succeeded durable result, exactly one set of proposals, and matching results read through another store instance. The recovered example has fencing token `2`; the first worker's token did not publish.

The test lease is one second against a two-second activity timeout. The development defaults are 120 seconds against the normal workflow's five-minute activity timeout. No manual lease-expiry write is used in the subprocess restart test. Separate negative tests intentionally manipulate expiry/token state to verify fencing.

Additional tests execute duplicate submissions, replay the actual completed workflow history through Temporal's `Replayer`, and exhaust activity timeouts before successfully recovering the same job through a subsequent workflow.

### Authorization/revocation races

- **Publication first:** publication pauses while holding the identity lock. The actual Phase 2A `apply_revocation` call waits. Publication commits, revoke then advances the epoch/revokes projections, and a later job is denied without an additional proposal.
- **Revocation first:** an independent transaction holds the identity lock and performs the Phase 2A deny/epoch state change. Publication waits, observes the committed denial, and rolls back without a subject or proposal.
- **Freshness after waiting:** an observation near 300 seconds ages out while publication waits for the identity lock. The server-clock check rejects publication after the wait.
- Lease renewal similarly waits behind a row lock until its lease naturally expires, then refuses renewal.

## Persisted synthetic example

The final test leaves a real PostgreSQL row set from the recovered worker. [persisted-evidence.json](validation/brain_slice_3a_postgres/persisted-evidence.json) contains the full job, stable subject, proposal body/hash, audit event ID/version/transaction, plus database/catalog metadata. This is synthetic deterministic test evidence, not tenant history or real LLM performance.

Example IDs: job `pg_f88592e9f6304745a2f19039d4ec64d7`, subject `prob_a2be4fcae922`, proposal `bpp_9dd2f28edb96`, audit event `732c0850-4eb7-4245-8a9f-ebe398d37391` (version `0`, transaction `3300`).

## Files created or modified by this task

Created:

- `portable_core/migrations/versions/20261125_0002_brain_discovery.py`
- `portable_core/src/aip/brain/pg_store.py`
- `portable_core/src/aip/brain/factory.py`
- `portable_core/scripts/verify_brain_postgres.py`
- `portable_core/tests/test_brain_postgres_slice_3a.py`
- `portable_core/tests/fixtures/brain_slice_3a/pg_worker.py`
- This report and `docs/validation/brain_slice_3a_postgres/{postgres-results.xml,regression-results.xml,persisted-evidence.json}`

Modified existing working-tree files:

- `apps/worker/main.py`: explicit development workflow/activity registration.
- `portable_core/src/aip/config.py`: `BRAIN_STORE` and `BRAIN_V2_WORKER_ENABLED` flags.
- `portable_core/src/aip/brain/{store.py,engine.py,activities.py}`: shared store protocol, transactional execution/reconciliation, configured backend, complete activity request forwarding, IO off the Temporal event loop, latest merge proposal references.
- `portable_core/src/aip/knowledge/orm.py`: additive composite unique declaration only.
- `portable_core/scripts/eval_brain_live_hypothesis.py`: report the deferred provider failure as `blocked_provider_auth_or_billing`.

Other pre-existing uncommitted files were preserved. The branch was not committed or pushed.

## Reproduction and development flags

Use only an explicitly selected disposable local database for this gate. The new test fixture refuses any host other than localhost or a database name without the `_disposable` suffix.

```powershell
$env:DATABASE_URL_SYNC='postgresql+psycopg://brain_test:brain_test@127.0.0.1:55432/brain_slice3a_disposable'
$env:BRAIN_TEST_DATABASE_URL=$env:DATABASE_URL_SYNC
$env:BRAIN_TEST_TEMPORAL_ADDRESS='127.0.0.1:57233'
$env:PYTHONPATH='portable_core/src;portable_core'
python -m pytest portable_core/tests/test_brain_postgres_slice_3a.py -q
```

For V2 development worker registration set `BRAIN_V2_WORKER_ENABLED=true`, `BRAIN_STORE=postgres`, and `KNOWLEDGE_STORE=postgres`, with an explicitly chosen migrated development database. Worker startup does not auto-apply the Brain migration. The default backend remains memory; invalid selections fail explicitly.

## Limitations and remaining gates

- This proves deterministic synthetic-fixture PostgreSQL durability and Temporal recovery. Live OpenRouter inference remains **`blocked_provider_auth_or_billing`**; no live model calls or credit purchases were made. The Agents SDK integration remains intact, and explicitly selecting it never falls back to deterministic generation.
- The initial adapter holds the lease/job/identity transaction through reasoning. This serializes work per company and can delay revocation until that transaction finishes. Work exceeding the lease/freshness bounds fails closed. Separate-session renewal cannot extend a lease while its row is held by the publication transaction. This needs throughput/latency evaluation before operational rollout, especially before live-model reasoning.
- Tests use a real local PostgreSQL server and a real Temporal development server, not a production Temporal cluster. They do not establish HA, backup/restore, sustained-load, network-partition, or production-role provisioning readiness.
- Retention/redaction operations are implemented and tested; scheduling/admin delivery and production DB role grants are deployment gates. Revocation prevents new publication; it does not mutate immutable historical proposals or automatically run attempt redaction.
- Authorization/infrastructure failures remain explicit orchestration failures with recoverable running records. A terminal failed assessment is idempotent; a new assessment requires a new job ID. Recovery enumeration does not itself run a separate scheduler; existing Temporal retries drive recovery within the configured retry policy.
- Before Slice 3B: separately approve its scope/contracts; pass authorized live-model and live Synapse end-to-end gates; review operational rollout and database privileges; preserve all discovery-only constraints and use separate executable-artifact tables when separately authorized.

The plan-versus-implementation audit found the requested seven-table durable discovery path, atomic publication, constrained auditing, explicit flags, real PostgreSQL tests, Temporal replay/restart evidence, and persisted example present. No structural Authority change was needed for this separately approved discovery-only slice.
