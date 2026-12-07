"""Canonical snapshot body hashing (ADR Decision 2)."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def _sort_keys(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _sort_keys(obj[k]) for k in sorted(obj.keys())}
    if isinstance(obj, list):
        return [_sort_keys(x) for x in obj]
    return obj


def canonical_snapshot_body(body: dict[str, Any]) -> dict[str, Any]:
    """Return body dict in canonical form for hashing.

    Hashed object is only entities/facts/reports. Arrays are sorted by id fields.
    """
    entities = list(body.get("entities") or [])
    facts = list(body.get("facts") or [])
    reports = list(body.get("reports") or [])

    entities_sorted = sorted(entities, key=lambda e: str(e.get("uuid", "")))
    facts_sorted = sorted(facts, key=lambda f: str(f.get("uuid", "")))

    def _report_key(r: dict[str, Any]) -> str:
        if "id" in r:
            return str(r["id"])
        return json.dumps(_sort_keys(r), ensure_ascii=False, separators=(",", ":"))

    reports_sorted = sorted(reports, key=_report_key)
    return _sort_keys(
        {
            "entities": entities_sorted,
            "facts": facts_sorted,
            "reports": reports_sorted,
        }
    )


def canonical_json_bytes(body: dict[str, Any]) -> bytes:
    canonical = canonical_snapshot_body(body)
    text = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"))
    return text.encode("utf-8")


def content_hash_for_body(body: dict[str, Any]) -> str:
    digest = hashlib.sha256(canonical_json_bytes(body)).hexdigest()
    return f"sha256:{digest}"


def scope_fingerprint(scope_version_ids: list[str] | tuple[str, ...]) -> str:
    normalized = sorted({str(s) for s in scope_version_ids})
    payload = json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
