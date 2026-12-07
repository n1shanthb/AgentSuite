"""Construct scoped Nalvis runtimes (SQLite local or Postgres+Temporal)."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path
from typing import Any

from nalvis.authority import GrantVerifier
from nalvis.bindings import manifest
from nalvis.core import Runtime, encode

from aip.nalvis.adapters import ADAPTERS, BOUND_SOURCE
from aip.nalvis.authority_local import experiment_verifier, issue_grant
from aip.nalvis.registry import CONTRACT_FIELDS, CONTRACT_VERSIONS
from aip.nalvis.settings import ledger_sqlite_path, nalvis_settings, sandbox_only


def _bind_job(runtime: Runtime, job_type: str, *, reattach: bool = False) -> None:
    adapter = ADAPTERS[job_type]
    version = CONTRACT_VERSIONS[job_type]
    # Must match Runtime.bind's sorted(set(fields)) before manifest digest.
    fields = sorted(set(CONTRACT_FIELDS[job_type]))
    config = dict(adapter.binding_config)
    policy = encode([0, []])
    _, identity = manifest(
        adapter.execute,
        adapter.observe,
        config,
        fields,
        BOUND_SOURCE,
        300,
        1,
        policy,
    )
    if reattach:
        try:
            runtime.bind(
                version,
                fields,
                BOUND_SOURCE,
                adapter.execute,
                adapter.observe,
                approved=None,
                binding_config=config,
                reattach=True,
            )
            return
        except (PermissionError, ValueError):
            pass
    review = issue_grant(
        ["bind", *runtime.scope, version, identity],
        principal="reviewer",
        expires_at=time.time() + 3600,
    )
    runtime.bind(
        version,
        fields,
        BOUND_SOURCE,
        adapter.execute,
        adapter.observe,
        approved=review,
        binding_config=config,
    )


def bind_integrated_contracts(runtime: Runtime, *, reattach: bool = False) -> None:
    for job_type in ADAPTERS:
        _bind_job(runtime, job_type, reattach=reattach)


def open_sqlite_runtime(
    *,
    path: str | Path | None = None,
    tenant: str | None = None,
    environment: str | None = None,
    ephemeral: bool = False,
    reattach: bool | None = None,
) -> Runtime:
    if not sandbox_only():
        raise RuntimeError("Nalvis experiment permits sandbox mode only")
    if ephemeral:
        tmp = tempfile.NamedTemporaryFile(prefix="nalvis-", suffix=".sqlite", delete=False)
        tmp.close()
        ledger = tmp.name
    else:
        ledger = str(path or ledger_sqlite_path())
    runtime = Runtime(
        ledger,
        tenant or nalvis_settings.nalvis_tenant,
        environment or nalvis_settings.nalvis_environment,
        authority=experiment_verifier(),
    )
    if reattach is None:
        import os

        reattach = os.environ.get("NALVIS_REATTACH_BINDINGS", "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
    bind_integrated_contracts(runtime, reattach=reattach)
    return runtime


def open_postgres_runtime(
    *,
    dsn: str | None = None,
    tenant: str | None = None,
    environment: str | None = None,
    reattach: bool = False,
) -> Any:
    """PostgresRuntime for shared Temporal host + isolated ``nalvis-actions`` queue."""
    if not sandbox_only():
        raise RuntimeError("Nalvis experiment permits sandbox mode only")
    from nalvis.postgres import PostgresRuntime, migrate

    dsn = dsn or nalvis_settings.nalvis_pg_dsn
    migrate(dsn)
    scope = (
        tenant or nalvis_settings.nalvis_tenant,
        environment or nalvis_settings.nalvis_environment,
    )
    runtime = PostgresRuntime(dsn, *scope, authority=experiment_verifier())
    bind_integrated_contracts(runtime, reattach=reattach)
    return runtime


def verifier() -> GrantVerifier:
    return experiment_verifier()
