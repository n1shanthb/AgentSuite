"""Disposable-DB migration verification helper (not for production)."""

from __future__ import annotations

from sqlalchemy import create_engine, text

from aip.db.schema import init_db
from aip.db.session import get_sync_dsn, reset_engine
from aip.knowledge.migrate import alembic_config, downgrade_knowledge_schema, upgrade_knowledge_schema
from alembic import command


def main() -> None:
    reset_engine()
    dsn = get_sync_dsn()
    print("DSN", dsn)
    upgrade_knowledge_schema(ensure_v1_tables=True)
    print("upgrade1", end=" ")
    command.current(alembic_config())
    upgrade_knowledge_schema(ensure_v1_tables=True)
    print("upgrade2_noop OK")

    engine = create_engine(dsn)
    with engine.connect() as conn:
        tables = [r[0] for r in conn.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'knowledge_%' ORDER BY 1"
        ))]
        print("tables", tables)
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        print("alembic_version", version)
        triggers = [r[0] for r in conn.execute(text(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgrelid::regclass::text LIKE 'knowledge_%' ORDER BY 1"
        ))]
        print("triggers", triggers)
        body_hash_type = conn.execute(text(
            "SELECT character_maximum_length FROM information_schema.columns "
            "WHERE table_name='knowledge_snapshots' AND column_name='body_hash'"
        )).scalar()
        lease_type = conn.execute(text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name='knowledge_leases' AND column_name='lease_name'"
        )).scalar()
        print("body_hash_maxlen", body_hash_type, "lease_name_type", lease_type)

    downgrade_knowledge_schema()
    print("downgraded")
    with engine.connect() as conn:
        tables = [r[0] for r in conn.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'knowledge_%'"
        ))]
        print("after_down_knowledge_tables", tables)
        companies = conn.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename='companies'"
        )).scalar()
        print("v1_companies_present", companies == "companies")

    # V1 init_db must not recreate knowledge_* without Alembic triggers.
    reset_engine()
    init_db()
    with engine.connect() as conn:
        tables = [r[0] for r in conn.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'knowledge_%'"
        ))]
        print("after_init_db_knowledge_tables", tables)
        assert tables == [], "init_db must not create knowledge_* tables"

    upgrade_knowledge_schema(ensure_v1_tables=True)
    print("re-upgrade OK")
    with engine.connect() as conn:
        triggers = [r[0] for r in conn.execute(text(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgrelid::regclass::text LIKE 'knowledge_%' ORDER BY 1"
        ))]
        assert "trg_knowledge_cursors_snapshot_company" in triggers
        assert "trg_knowledge_snapshots_hash_immutable" in triggers
        print("triggers_after_reupgrade", triggers)
    print("MIGRATION_VERIFY_OK")


if __name__ == "__main__":
    main()
