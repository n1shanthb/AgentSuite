"""Helpers to apply knowledge-plane Alembic migrations on disposable DBs."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

from aip.db.schema import init_db
from aip.db.session import get_sync_dsn


def alembic_config(dsn: str | None = None) -> Config:
    root = Path(__file__).resolve().parents[3]  # portable_core/
    cfg = Config(str(root / "alembic.ini"))
    # Directory is named ``migrations`` (not ``alembic``) to avoid shadowing the
    # installed alembic package when portable_core is on sys.path / cwd.
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", dsn or get_sync_dsn())
    return cfg


def upgrade_knowledge_schema(*, ensure_v1_tables: bool = True, dsn: str | None = None) -> None:
    """Create V1 spine tables if needed, then apply Alembic knowledge revisions.

    Intended for disposable local/CI databases only — not production cutover.
    """
    if ensure_v1_tables:
        init_db()
    command.upgrade(alembic_config(dsn), "head")


def downgrade_knowledge_schema(*, dsn: str | None = None) -> None:
    command.downgrade(alembic_config(dsn), "base")
