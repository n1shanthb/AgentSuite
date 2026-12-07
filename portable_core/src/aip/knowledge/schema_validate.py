"""Validate payloads against agentsuite.synapse.knowledge.v1 field rules.

Uses explicit checks (no extra jsonschema dependency). JSON Schema files under
``portable_core/contracts/synapse_knowledge_v1/`` remain the cross-team artifacts.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from aip.knowledge.types import CONTRACT_VERSION, KnowledgeAccessError

_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ERROR_CODES = frozenset(
    {
        "auth_revoked",
        "auth_freshness_expired",
        "tenant_mismatch",
        "snapshot_not_found",
        "ontology_incompatible",
        "integrity_failure",
        "rate_limited",
        "unavailable",
        "brain_read_denied",
        "ordering_domain_mismatch",
    }
)


def _require(obj: dict[str, Any], key: str) -> Any:
    if key not in obj:
        raise KnowledgeAccessError("snapshot_not_found", f"missing field: {key}", retryable=False)
    return obj[key]


def _parse_dt(value: str) -> datetime:
    raw = value.replace("Z", "+00:00")
    return datetime.fromisoformat(raw)


def validate_snapshot_meta_dict(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("contract_version") != CONTRACT_VERSION:
        raise KnowledgeAccessError(
            "ontology_incompatible",
            f"unsupported contract_version: {data.get('contract_version')!r}",
            retryable=False,
        )
    if data.get("validation_passed") is not True:
        raise KnowledgeAccessError("snapshot_not_found", "validation_passed must be true", retryable=False)
    if data.get("hash_alg") != "sha256":
        raise KnowledgeAccessError("integrity_failure", "hash_alg must be sha256", retryable=False)
    content_hash = _require(data, "content_hash")
    if not isinstance(content_hash, str) or not _HASH_RE.match(content_hash):
        raise KnowledgeAccessError("integrity_failure", "invalid content_hash format", retryable=False)
    fact_scope = _require(data, "fact_scope")
    if fact_scope not in ("active", "all"):
        raise KnowledgeAccessError("snapshot_not_found", f"invalid fact_scope: {fact_scope}", retryable=False)
    acl = _require(data, "acl_policy")
    if acl not in ("strict", "balanced", "permissive"):
        raise KnowledgeAccessError("snapshot_not_found", f"invalid acl_policy: {acl}", retryable=False)
    scopes = _require(data, "knowledge_scope_version_ids")
    if not isinstance(scopes, list):
        raise KnowledgeAccessError("snapshot_not_found", "knowledge_scope_version_ids must be array", retryable=False)
    _parse_dt(str(_require(data, "created_at")))
    for key in (
        "snapshot_id",
        "synapse_tenant_id",
        "ontology_version",
        "schema_version",
        "export_principal_id",
    ):
        val = _require(data, key)
        if not isinstance(val, str) or not val:
            raise KnowledgeAccessError("snapshot_not_found", f"invalid {key}", retryable=False)
    seq = _require(data, "sequence")
    if not isinstance(seq, int) or seq < 0:
        raise KnowledgeAccessError("snapshot_not_found", "sequence must be non-negative int", retryable=False)
    return data


def validate_snapshot_body_dict(data: dict[str, Any]) -> dict[str, Any]:
    for key in ("entities", "facts", "reports"):
        if key not in data or not isinstance(data[key], list):
            raise KnowledgeAccessError("snapshot_not_found", f"body missing array: {key}", retryable=False)
    for ent in data["entities"]:
        if not isinstance(ent, dict) or not ent.get("uuid"):
            raise KnowledgeAccessError("snapshot_not_found", "entity missing uuid", retryable=False)
    for fact in data["facts"]:
        if not isinstance(fact, dict) or not fact.get("uuid"):
            raise KnowledgeAccessError("snapshot_not_found", "fact missing uuid", retryable=False)
    return data


def validate_error_envelope(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("contract_version") != CONTRACT_VERSION:
        raise KnowledgeAccessError("ontology_incompatible", "bad error contract_version", retryable=False)
    err = data.get("error")
    if not isinstance(err, dict):
        raise KnowledgeAccessError("unavailable", "error envelope missing error", retryable=True)
    if err.get("code") not in _ERROR_CODES:
        raise KnowledgeAccessError("unavailable", f"unknown error code: {err.get('code')!r}", retryable=False)
    return data


def validate_revocation_event_dict(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("contract_version") != CONTRACT_VERSION:
        raise KnowledgeAccessError("ontology_incompatible", "bad revocation contract", retryable=False)
    if data.get("event_type") != "knowledge.access.revoked":
        raise KnowledgeAccessError("unavailable", "unexpected event_type", retryable=False)
    subject = data.get("subject")
    if not isinstance(subject, dict) or subject.get("kind") not in ("principal", "scope_version", "tenant"):
        raise KnowledgeAccessError("unavailable", "invalid revocation subject", retryable=False)
    return data


def validate_authorization_status_dict(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("contract_version") != CONTRACT_VERSION:
        raise KnowledgeAccessError("ontology_incompatible", "bad authz contract", retryable=False)
    if not isinstance(data.get("allowed"), bool):
        raise KnowledgeAccessError("unavailable", "allowed must be bool", retryable=False)
    _parse_dt(str(_require(data, "observed_at")))
    return data
