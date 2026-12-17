"""Experiment signing key + GrantVerifier (trusted worker only)."""

from __future__ import annotations

import os
from functools import lru_cache

from nalvis.authority import GrantVerifier, issue

from aip.reliability.settings import reliability_settings, signing_key_path


def load_or_create_experiment_key() -> bytes:
    path = signing_key_path()
    if path.exists():
        data = path.read_bytes()
        if len(data) < 32:
            raise ValueError(f"Reliability signing key too short: {path}")
        return data
    key = os.urandom(32)
    path.write_bytes(key)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return key


@lru_cache(maxsize=1)
def experiment_verifier() -> GrantVerifier:
    return GrantVerifier(load_or_create_experiment_key())


def issue_grant(request, *, principal: str, expires_at: float) -> dict:
    return issue(load_or_create_experiment_key(), request, principal, expires_at)


def grant_ttl() -> float:
    return float(reliability_settings.reliability_grant_ttl_seconds)
