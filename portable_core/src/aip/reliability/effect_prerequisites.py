"""Map declared effect prerequisites to Reliability Requires (application-side, not scenario-specific)."""

from __future__ import annotations

from typing import Any, Sequence

from aip.reliability.operation_id import resolve_business_operation_id
from aip.reliability.registry import CONTRACT_FIELDS
from aip.reliability.settings import reliability_settings


def _upstream_operation_id(
    upstream_job_id: str,
    upstream_job_type: str,
    upstream_action: dict[str, Any],
) -> str:
    return resolve_business_operation_id(
        tenant=reliability_settings.reliability_tenant,
        environment=reliability_settings.reliability_environment,
        job_type=upstream_job_type,
        action=upstream_action or {},
        job_id=upstream_job_id,
    )


def enrich_effect_prerequisites(
    action: dict[str, Any],
    *,
    job_type: str,
    plan_index: int,
    planned_jobs: Sequence[Any],
    materialized_job_ids: list[str],
) -> dict[str, Any]:
    """Attach ``requires`` from declarative ``effect_prerequisites`` in the action.

    ``effect_prerequisites`` items:
      - ``plan_index``: int — upstream step in the same run plan
      - ``effects``: list[str] — contract fields that must PASS (default: all for upstream type)
      - ``max_age``: optional seconds (default 600)

    ``independent_notification``: true — skip prerequisites (failure/isolated notices).

  Co-located plan rows must already have materialized job IDs in ``materialized_job_ids``.
    """
    out = dict(action or {})
    if out.get("independent_notification") or out.get("skip_effect_prerequisites"):
        return out
    raw_prereqs = out.get("effect_prerequisites") or out.get("verified_effect_prerequisites")
    if not raw_prereqs:
        return out
    try:
        from aip.reliability.controlled import is_reliability_job_type

        if not is_reliability_job_type(job_type):
            return out
    except ImportError:
        return out

    requires: list[dict[str, Any]] = list(out.get("requires") or [])
    for item in raw_prereqs:
        if not isinstance(item, dict):
            continue
        up_idx = item.get("plan_index")
        if up_idx is None:
            continue
        up_idx = int(up_idx)
        if up_idx < 0 or up_idx >= len(planned_jobs) or up_idx >= len(materialized_job_ids):
            continue
        if up_idx >= plan_index:
            continue
        pj = planned_jobs[up_idx]
        up_type = getattr(pj, "job_type", None) or (pj.get("job_type") if isinstance(pj, dict) else None)
        up_action = getattr(pj, "requested_action", None) or (
            pj.get("requested_action") if isinstance(pj, dict) else {}
        )
        if not up_type:
            continue
        up_id = materialized_job_ids[up_idx]
        up_op = _upstream_operation_id(up_id, str(up_type), dict(up_action or {}))
        effects = list(item.get("effects") or CONTRACT_FIELDS.get(str(up_type), ["operation"]))
        max_age = float(item.get("max_age") or 600)
        for effect in effects:
            requires.append({"operation": up_op, "effect": str(effect), "max_age": max_age})
    if requires:
        out["requires"] = requires
    return out