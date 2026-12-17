"""Reliability experiment settings (sandbox only)."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from aip.config import ROOT


class ReliabilitySettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Master switch for the controlled mutation boundary.
    reliability_enabled: bool = False
    # sandbox | off — production mutations are never enabled by this experiment.
    reliability_mode: str = "sandbox"
    reliability_tenant: str = "agentsuite-sandbox"
    reliability_environment: str = "reliability"
    # local SQLite ledger (CI / characterization) or postgres (shared Temporal path)
    reliability_backend: str = "sqlite"  # sqlite | postgres
    reliability_sqlite_path: str = "data/reliability/ledger.sqlite"
    # Separate DB from AgentSuite app schema (never the agentsuite app DB name).
    reliability_pg_dsn: str = "postgresql://agentsuite:agentsuite@localhost:5432/reliability"
    # Shared Temporal host; isolated scoped queues derived from package prefix.
    reliability_temporal_host: str = "localhost:7233"
    reliability_signing_key_path: str = "data/reliability/experiment-signing.key"
    reliability_grant_ttl_seconds: int = Field(default=600, ge=30, le=86400)
    # Comma-separated job types initially integrated (pilot expands incrementally).
    reliability_job_types: str = (
        "github.create_issue,github.comment_issue,gmail.send_email,calendar.create_event"
    )
    reliability_wait_timeout_seconds: int = Field(default=120, ge=10, le=600)


reliability_settings = ReliabilitySettings()


def ledger_sqlite_path() -> Path:
    path = Path(reliability_settings.reliability_sqlite_path)
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def signing_key_path() -> Path:
    path = Path(reliability_settings.reliability_signing_key_path)
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def sandbox_only() -> bool:
    return (reliability_settings.reliability_mode or "").strip().lower() == "sandbox"
