"""Durable business operation identifiers.

Operation identity is established before dispatch and reused on redelivery.
It is not derived solely from mutable action payload fields.

- Explicit ``business_operation_id`` / ``operation_id``: caller-owned durable intent.
- ``intent_key``: stable business intent across retries/runs without embedding run_id.
- Else ``job:{job_id}``: AgentSuite job row identity (stable across Temporal retries).

Intentional identical work must mint a new identifier; redelivery of the same
authorized intent must reuse the existing one.
"""

from __future__ import annotations

from typing import Any


def resolve_business_operation_id(
    *,
    tenant: str,
    environment: str,
    job_type: str,
    action: dict[str, Any] | None,
    job_id: str | None = None,
) -> str:
    action = action or {}
    explicit = action.get("business_operation_id") or action.get("operation_id")
    if explicit is not None and str(explicit).strip():
        return str(explicit).strip()

    intent_key = action.get("intent_key")
    if intent_key is not None and str(intent_key).strip():
        return f"asop:{tenant}:{environment}:{job_type}:intent:{str(intent_key).strip()}"

    if job_id is not None and str(job_id).strip():
        return f"asop:{tenant}:{environment}:{job_type}:job:{str(job_id).strip()}"

    raise ValueError(
        "durable business_operation_id required before dispatch "
        "(provide business_operation_id, intent_key, or job_id)"
    )


def ensure_business_operation_id(
    action: dict[str, Any],
    *,
    tenant: str,
    environment: str,
    job_type: str,
    job_id: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Return (action_with_id, operation_id), stamping the action when missing."""
    out = dict(action or {})
    op_id = resolve_business_operation_id(
        tenant=tenant,
        environment=environment,
        job_type=job_type,
        action=out,
        job_id=job_id,
    )
    out["business_operation_id"] = op_id
    return out, op_id
