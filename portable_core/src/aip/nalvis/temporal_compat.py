"""Integration shims for Nalvis a9 + current temporalio SDK (no wheel edits).

Nalvis 0.1.0a9 calls ``workflow.continue_as_new(ref, rounds+N)`` with two positional
arguments for a two-parameter workflow. temporalio ≥1.36 allows at most one positional
``arg`` unless ``args=`` is supplied — restore the older call shape at the SDK boundary.
"""

from __future__ import annotations


def apply_nalvis_temporal_continue_as_new_compat() -> None:
    try:
        from temporalio import workflow
    except ImportError:
        return

    original = workflow.continue_as_new
    if getattr(original, "_nalvis_compat", False):
        return

    def patched(first, *positional, **kwargs):  # type: ignore[no-untyped-def]
        if positional and "args" not in kwargs and "workflow" not in kwargs:
            return original(args=[first, *positional], **kwargs)
        return original(first, *positional, **kwargs)

    patched._nalvis_compat = True  # type: ignore[attr-defined]
    workflow.continue_as_new = patched  # type: ignore[method-assign]