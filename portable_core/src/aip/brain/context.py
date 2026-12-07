"""GroundedContextBundle assembler — pin-only for Slice 3A."""

from __future__ import annotations

from aip.brain.signals import extract_signals
from aip.brain.types import GroundedContextBundle, PinMeta
from aip.brain.untrusted import collect_untrusted_texts_from_body
from aip.knowledge.types import KnowledgeSnapshotMeta, KnowledgeSnapshotRef, SnapshotBody


def assemble_grounded_context(
    *,
    company_id: str,
    knowledge_view_id: str,
    meta: KnowledgeSnapshotMeta,
    body: SnapshotBody,
    ref: KnowledgeSnapshotRef,
    epoch: int,
) -> GroundedContextBundle:
    body_dict = body.to_dict()
    entities = [dict(e) for e in body.entities]
    facts = [dict(f) for f in body.facts]
    reports = [dict(r) for r in body.reports]

    resolvable: set[str] = set()
    for e in entities:
        if e.get("uuid"):
            resolvable.add(f"kg:entity:{e['uuid']}")
    for f in facts:
        if f.get("uuid"):
            resolvable.add(f"kg:fact:{f['uuid']}")
    for r in reports:
        rid = r.get("id") or r.get("uuid")
        if rid:
            resolvable.add(f"kg:report:{rid}")

    signals = extract_signals(body_dict, snapshot_id=meta.snapshot_id)
    return GroundedContextBundle(
        company_id=company_id,
        knowledge_view_id=knowledge_view_id,
        snapshot_id=meta.snapshot_id,
        snapshot_ref_id=ref.snapshot_ref_id or "",
        content_hash=meta.content_hash,
        knowledge_access_epoch=epoch,
        facts_from_pin=facts,
        entities_from_pin=entities,
        reports_from_pin=reports,
        untrusted_texts=collect_untrusted_texts_from_body(body_dict),
        resolvable_ref_ids=resolvable,
        signals=signals,
    )


def pin_meta_from_bundle(bundle: GroundedContextBundle) -> PinMeta:
    return PinMeta(
        snapshot_id=bundle.snapshot_id,
        snapshot_ref_id=bundle.snapshot_ref_id,
        content_hash=bundle.content_hash,
        knowledge_access_epoch=bundle.knowledge_access_epoch,
        knowledge_view_id=bundle.knowledge_view_id,
    )
