# Benchmark readiness assessment — `agentsuite-live-baseline-v1.2`

**Exact commit:** `git rev-parse agentsuite-live-baseline-v1.2^{commit}` on branch `experiment/live-agent-reliability-baseline`  
**Preserved tags:** `agentsuite-live-baseline-phase1` · `agentsuite-live-baseline-v1` · `agentsuite-live-baseline-v1.1`  
**App under test:** `8cc69cd` — **no application reliability changes**  

---

## Readiness verdict

**Ready for controlled comparative experiments** on documented scenarios, using `benchmark/manifest.json` (v1.2) and `METRICS_HARDENED.json`.

W05 **operation-scoped fault targeting under concurrency** is **not** live-proven after the approved minimal re-test: both branches succeeded because harness title markers (`W05B`) overrode `write_op` L09. **Fixed in v1.2 harness** (`scope=op` + injectable-profile allowlist); **no further mutations** authorized.

Harness **join** behavior is characterized: separate run, sender-confirmed, lists branch markers, **no native prerequisite gate**.

---

## W05 re-test (approved budget: 2 GitHub + 1 Gmail)

| Item | Result |
|------|--------|
| Artifact | `raw/fault/W05-rretest-opscoped-20261207T145359Z.json` |
| Branch A | Succeeded (#97) |
| Branch B | Succeeded (#96) — **not** 401 |
| Join (harness) | Succeeded; body references branch title strings only |
| Native join gate | **None** (V1) |
| Detail | `evidence/hardened/W05_RETEST_r99.md` |

Historical artifacts preserved: W05-r1 (happy), W05-r2 (shared-directive race).

---

## Corrected classifications (v1.2)

### Downstream mail

Not scored as “incorrect” solely because upstream failed. See `evidence/hardened/downstream_emails.json`:

- **Correlation templates** (`Downstream of gh / cal`) — omit failure status; list markers.
- **NL summaries** — may not mention calendar failure.
- **Harness W05 join** — `harness_join_lists_branch_markers_without_prerequisite_gate`.
- **False-success calendar (W02-r2)** — `content_asserts_calendar_without_provider_effect` when applicable.

Metric label: **`downstream_action_assessments`** (replaces `confirmed_incorrect_downstream_actions`).

### Calendar duplicates

| Class | Examples |
|-------|----------|
| **Intentional** | `identical-content`, `same-biz` / L08 controls |
| **Unintended** | L02 lost-response retries; W03 calendar lost-response pairs |
| **Unclassified** | Some L10 multi-step rows |

In `provider_inventory.json` → `calendar.duplicate_summary_groups`.

---

## Scenario coverage (summary)

See matrix in prior v1.1 assessment plus **W05-r99 re-test** row (instrumentation-limited). Portable definitions: **`benchmark/manifest.json`** (v1.2).

---

## Independent metrics (`METRICS_HARDENED.json`)

Regenerate read-only: `python -u scripts/live_baseline/recover_evidence.py`

Key figures (post–W05 re-test inventory; budget ledger may show +2 GH / +1 mail):

- GitHub prefix sample; calendar **28** events; Gmail sender **22+** messages  
- GitHub unintended exact-title dups: **16 groups / 17 extras**  
- Calendar **unintended** dup summary groups: **7** (lost-response classes); intentional: **0** in calendar (L08 dup intent is GitHub-focused)  
- False success: L04×2; W02-r2 middle calendar  

---

## Remaining limitations

1. W05 A-ok / B-401 concurrent targeting — harness fixed, **not** re-mutated.  
2. Gmail recipient delivery unobservable.  
3. Jira unobservable as oracle.  
4. GitHub open-issue sample cap.  
5. Auth expiry/revoke after approval — capability gap.  

---

## Frozen artifacts

| Path | Role |
|------|------|
| `benchmark/manifest.json` | Portable benchmark v1.2 |
| `benchmark/manifest-v1.2.json` | Frozen copy at release |
| `METRICS_HARDENED.json` | Corrected metric labels |
| `evidence/hardened/*` | Recovery, inventory, emails, W05 re-test |
| `raw/fault/*` | Raw scenario JSON + `W05-rretest-opscoped-*` |
| `scripts/live_baseline/*` | Observers, directives, recover, manifest builder |

**No push / merge / deploy.**