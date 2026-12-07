"""Schema bootstrap — create V1 spine tables if missing.

Knowledge-plane tables (`knowledge_*`) are Alembic-owned — never created here
so triggers/constraints from versioned migrations are not skipped.
"""

from __future__ import annotations

from aip.db.orm import Base
from aip.db.session import get_engine


def init_db() -> None:
    engine = get_engine()
    v1_tables = [t for t in Base.metadata.sorted_tables if not t.name.startswith("knowledge_")]
    Base.metadata.create_all(bind=engine, tables=v1_tables)
