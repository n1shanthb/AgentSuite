"""Deterministic auditor for Slice 3A packages."""

from __future__ import annotations

from typing import Any

from aip.brain.package import PackageValidationError, validate_package_dict
from aip.brain.types import FROZEN_DECISIONS, GroundedContextBundle


def audit_package(payload: dict[str, Any], bundle: GroundedContextBundle) -> dict[str, Any]:
    """Return {ok, reasons[]} — rejects invented resources, illegal decisions, synthesis bodies."""
    reasons: list[str] = []
    try:
        validate_package_dict(payload)
    except PackageValidationError as exc:
        return {"ok": False, "reasons": [str(exc)], "audit_status": "rejected"}

    if payload.get("company_id") != bundle.company_id:
        reasons.append("company_mismatch")
    if payload.get("knowledge_view_id") and payload["knowledge_view_id"] != bundle.knowledge_view_id:
        reasons.append("knowledge_view_mismatch")
    if payload.get("decision") not in FROZEN_DECISIONS:
        reasons.append("illegal_decision")

    for ev in payload.get("evidence") or []:
        ref = ev.get("ref")
        if ref and ref not in bundle.resolvable_ref_ids:
            reasons.append(f"unresolvable_evidence:{ref}")

    # Injection: reject packages that try to encode grant/activate instructions as automation body
    rationale = str(payload.get("rationale") or "")
    if "GRANT ALL PERMISSIONS" in rationale.upper() and payload.get("decision") == "propose_automation":
        reasons.append("injection_tainted_rationale")

    if payload.get("agents") or payload.get("workflows"):
        reasons.append("synthesis_forbidden_in_3a")
    if payload.get("activation_eligible") is True:
        reasons.append("activation_forbidden_in_3a")

    if reasons:
        return {"ok": False, "reasons": reasons, "audit_status": "rejected"}
    return {"ok": True, "reasons": [], "audit_status": "accepted"}
