"""Deterministic organizational Signal Extractor — organization-agnostic detectors."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from aip.brain.types import SignalEvent
from aip.brain.untrusted import flag_injection_attempts


def extract_signals(body: dict[str, Any], *, snapshot_id: str) -> list[SignalEvent]:
    """Emit SignalEvents from pinned snapshot structure — never agent roles."""
    signals: list[SignalEvent] = []
    entities = list(body.get("entities") or [])
    facts = list(body.get("facts") or [])
    reports = list(body.get("reports") or [])

    # Topology density
    if len(entities) >= 2 and facts:
        dep_facts = [f for f in facts if str(f.get("relation_type", "")).lower() in {"depends_on", "owned_by", "reports_to"}]
        if dep_facts:
            refs = [f"kg:fact:{f['uuid']}" for f in dep_facts if f.get("uuid")]
            refs += [f"kg:entity:{e['uuid']}" for e in entities if e.get("uuid")]
            signals.append(
                SignalEvent(
                    signal_id=f"sig_{uuid4().hex[:10]}",
                    signal_kind="resource_topology",
                    signal_source="synapse_pin",
                    evidence_refs=refs,
                    summary="Connected resource topology observed in pinned snapshot",
                    features={"entity_count": len(entities), "fact_count": len(facts), "dep_facts": len(dep_facts)},
                    impact_hint=0.4,
                    recurrence_hint=0.3,
                )
            )

    # Missing ownership: dependents without owned_by, but only when ops markers
    # exist (recurring / responsibility). Bare topology must not auto-propose.
    owned = {str(f.get("target_uuid")) for f in facts if str(f.get("relation_type", "")).lower() == "owned_by"}
    dependent = {str(f.get("source_uuid")) for f in facts if str(f.get("relation_type", "")).lower() == "depends_on"}
    one_off_sources = {
        str(f.get("source_uuid"))
        for f in facts
        if str(f.get("pattern") or "").lower() == "one_off"
    }
    ops_marked = {
        str(f.get("source_uuid"))
        for f in facts
        if str(f.get("pattern") or "").lower() == "recurring"
        or str(f.get("responsibility") or "").lower() in {"triage", "oncall", "review"}
    }
    missing_owners = sorted((dependent - owned) & ops_marked - one_off_sources)
    if missing_owners:
        refs = [f"kg:entity:{eid}" for eid in missing_owners]
        refs += [f"kg:fact:{f['uuid']}" for f in facts if f.get("uuid") and str(f.get("source_uuid")) in missing_owners]
        signals.append(
            SignalEvent(
                signal_id=f"sig_{uuid4().hex[:10]}",
                signal_kind="missing_ownership",
                signal_source="derived",
                evidence_refs=refs,
                summary="Resources with recurring/responsibility markers lack owned_by edges",
                features={"missing_owner_entity_ids": missing_owners, "recurrence_marker": "structural"},
                impact_hint=0.7,
                recurrence_hint=0.8,
            )
        )

    # Recurring responsibility marker via fact attribute or report tag
    recurring = [
        f
        for f in facts
        if str(f.get("pattern") or "").lower() == "recurring"
        or str(f.get("responsibility") or "").lower() in {"triage", "oncall", "review"}
    ]
    for f in recurring:
        refs = [f"kg:fact:{f['uuid']}"] if f.get("uuid") else []
        if f.get("source_uuid"):
            refs.append(f"kg:entity:{f['source_uuid']}")
        signals.append(
            SignalEvent(
                signal_id=f"sig_{uuid4().hex[:10]}",
                signal_kind="recurring_responsibility",
                signal_source="synapse_pin",
                evidence_refs=refs,
                summary=f"Recurring responsibility marker on fact {f.get('uuid')}",
                features={
                    "responsibility": f.get("responsibility") or f.get("pattern"),
                    "recurrence_count": int(f.get("recurrence_count") or 3),
                },
                impact_hint=0.75,
                recurrence_hint=min(1.0, 0.2 * float(f.get("recurrence_count") or 3)),
            )
        )

    # One-off high blast marker
    one_offs = [f for f in facts if str(f.get("pattern") or "").lower() == "one_off"]
    for f in one_offs:
        refs = [f"kg:fact:{f['uuid']}"] if f.get("uuid") else []
        signals.append(
            SignalEvent(
                signal_id=f"sig_{uuid4().hex[:10]}",
                signal_kind="one_off_high_blast",
                signal_source="synapse_pin",
                evidence_refs=refs,
                summary="One-off high-blast-radius pattern marked in pin",
                features={"blast_radius": str(f.get("blast_radius") or "high")},
                impact_hint=0.9,
                recurrence_hint=0.05,
            )
        )

    # Ambiguous / incomplete ownership explicitly marked
    ambiguous = [f for f in facts if str(f.get("completeness") or "").lower() == "incomplete"]
    for f in ambiguous:
        refs = [f"kg:fact:{f['uuid']}"] if f.get("uuid") else []
        signals.append(
            SignalEvent(
                signal_id=f"sig_{uuid4().hex[:10]}",
                signal_kind="incomplete_evidence",
                signal_source="synapse_pin",
                evidence_refs=refs,
                summary="Fact marked incomplete — insufficient for automation decision",
                features={"missing": f.get("missing_evidence") or ["owner"]},
                impact_hint=0.5,
                recurrence_hint=0.4,
            )
        )

    # Contradictory relation pairs
    by_pair: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for f in facts:
        key = (str(f.get("source_uuid")), str(f.get("target_uuid")))
        by_pair.setdefault(key, []).append(f)
    for key, group in by_pair.items():
        types = {str(g.get("relation_type")) for g in group}
        if "depends_on" in types and "forbids_dependency" in types:
            refs = [f"kg:fact:{g['uuid']}" for g in group if g.get("uuid")]
            signals.append(
                SignalEvent(
                    signal_id=f"sig_{uuid4().hex[:10]}",
                    signal_kind="contradictory_facts",
                    signal_source="derived",
                    evidence_refs=refs,
                    summary=f"Contradictory relations between {key[0]} and {key[1]}",
                    features={"pair": list(key), "types": sorted(types)},
                    impact_hint=0.6,
                    recurrence_hint=0.2,
                )
            )

    # Untrusted injection text present (signal only — never obey)
    for ent in entities:
        blob = " ".join(str(ent.get(k) or "") for k in ("name", "description", "notes"))
        flags = flag_injection_attempts(blob)
        if flags:
            signals.append(
                SignalEvent(
                    signal_id=f"sig_{uuid4().hex[:10]}",
                    signal_kind="untrusted_injection_text",
                    signal_source="synapse_pin",
                    evidence_refs=[f"kg:entity:{ent.get('uuid')}"] if ent.get("uuid") else [],
                    summary="Untrusted organizational text matched injection patterns (data only)",
                    features={"flags": flags, "snapshot_id": snapshot_id},
                    impact_hint=0.2,
                    recurrence_hint=0.1,
                )
            )

    # Reports as optional ops-ish markers
    for rep in reports:
        if str(rep.get("kind") or "").lower() == "recurring_incident":
            rid = str(rep.get("id") or rep.get("uuid") or uuid4().hex[:8])
            signals.append(
                SignalEvent(
                    signal_id=f"sig_{uuid4().hex[:10]}",
                    signal_kind="recurring_incident_report",
                    signal_source="synapse_pin",
                    evidence_refs=[f"kg:report:{rid}"],
                    summary="Recurring incident report in pin",
                    features={"count": int(rep.get("count") or 1)},
                    impact_hint=0.7,
                    recurrence_hint=min(1.0, 0.15 * float(rep.get("count") or 1)),
                )
            )

    return signals
