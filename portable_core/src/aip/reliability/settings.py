"""Nalvis experiment settings (sandbox only)."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from aip.config import ROOT


class NalvisSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Master switch for the controlled mutation boundary.
    nalvis_enabled: bool = False
    # sandbox | off — production mutations are never enabled by this experiment.
    nalvis_mode: str = "sandbox"
    nalvis_tenant: str = "agentsuite-sandbox"
    nalvis_environment: str = "nalvis-live"
    # local SQLite ledger (CI / characterization) or postgres (shared Temporal path)
    nalvis_backend: str = "sqlite"  # sqlite | postgres
    nalvis_sqlite_path: str = "data/nalvis/ledger.sqlite"
    # Separate DB from AgentSuite app schema (never the agentsuite app DB name).
    nalvis_pg_dsn: str = "postgresql://agentsuite:agentsuite@localhost:5432/nalvis"
    # Shared Temporal host; isolated scoped queues derived from package prefix.
    nalvis_temporal_host: str = "localhost:7233"
    nalvis_temporal_task_queue: str = "nalvis-actions-v1"
    nalvis_signing_key_path: str = "data/nalvis/experiment-signing.key"
    nalvis_grant_ttl_seconds: int = Field(default=600, ge=30, le=86400)
    # Comma-separated job types initially integrated (pilot expands incrementally).
    nalvis_job_types: str = (
        "github.create_issue,github.comment_issue,gmail.send_email,calendar.create_event"
    )
    nalvis_wait_timeout_seconds: int = Field(default=120, ge=10, le=600)


nalvis_settings = NalvisSettings()


def ledger_sqlite_path() -> Path:
    path = Path(nalvis_settings.nalvis_sqlite_path)
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def signing_key_path() -> Path:
    path = Path(nalvis_settings.nalvis_signing_key_path)
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def sandbox_only() -> bool:
    return (nalvis_settings.nalvis_mode or "").strip().lower() == "sandbox"
