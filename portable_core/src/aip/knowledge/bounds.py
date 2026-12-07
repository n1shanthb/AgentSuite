"""Bounded projection / inline JSONB thresholds (Phase 2A)."""

from __future__ import annotations

import json
from typing import Any

from aip.knowledge.types import KnowledgeAccessError

# Initial configurable threshold — fail closed without object-store backend.
DEFAULT_INLINE_JSONB_MAX_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_ENTITIES = 50_000
DEFAULT_MAX_FACTS = 200_000


def utf8_json_size(payload: dict[str, Any] | list[Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def assert_inline_body_allowed(
    body_dict: dict[str, Any],
    *,
    max_bytes: int = DEFAULT_INLINE_JSONB_MAX_BYTES,
    object_store_configured: bool = False,
) -> int:
    size = utf8_json_size(body_dict)
    if size <= max_bytes:
        return size
    if not object_store_configured:
        raise KnowledgeAccessError(
            "unavailable",
            f"snapshot body {size} bytes exceeds inline JSONB max {max_bytes} and no object store is configured",
            retryable=False,
            details={"byte_size": size, "max_inline_bytes": max_bytes},
        )
    raise KnowledgeAccessError(
        "unavailable",
        "oversized snapshot requires object-store persistence path (not enabled in this apply)",
        retryable=False,
        details={"byte_size": size, "max_inline_bytes": max_bytes},
    )


def assert_projection_payload_allowed(
    payload: dict[str, Any],
    *,
    max_bytes: int = DEFAULT_INLINE_JSONB_MAX_BYTES,
) -> int:
    size = utf8_json_size(payload)
    if size > max_bytes:
        raise KnowledgeAccessError(
            "unavailable",
            f"projection payload {size} bytes exceeds bound {max_bytes}",
            retryable=False,
            details={"byte_size": size, "max_inline_bytes": max_bytes},
        )
    return size
