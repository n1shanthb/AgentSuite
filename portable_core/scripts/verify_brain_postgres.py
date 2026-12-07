"""Export read-only durability evidence from an explicitly selected disposable DB."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def test_summary(path):
    root = ElementTree.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    return {
        key: sum(int(s.get(key, 0)) for s in suites)
        for key in ("tests", "failures", "errors", "skipped")
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--postgres-results", type=Path, required=True)
    parser.add_argument("--regression-results", type=Path, required=True)
    args = parser.parse_args()
    dsn = os.environ["BRAIN_TEST_DATABASE_URL"]
    url = make_url(dsn)
    if url.host not in ("127.0.0.1", "localhost") or not url.database.endswith(
        "_disposable"
    ):
        raise SystemExit("only an explicit localhost *_disposable database is allowed")
    engine = create_engine(dsn)
    with engine.connect() as conn:
        report = {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "evidence_kind": "executed_deterministic_synthetic_fixtures_on_real_postgresql_and_temporal",
            "live_model_status": "blocked_provider_auth_or_billing",
            "inference_calls_authorized_or_made_by_this_verifier": False,
            "database": {
                "host": url.host,
                "port": url.port,
                "name": url.database,
                "version": conn.execute(text("SHOW server_version")).scalar_one(),
            },
            "alembic_revision": conn.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one(),
            "postgres_temporal_tests": test_summary(args.postgres_results),
            "regression_tests": test_summary(args.regression_results),
        }
        report["tables"] = list(
            conn.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'brain_%' ORDER BY tablename"
                )
            ).scalars()
        )
        report["constraints"] = [
            dict(r)
            for r in conn.execute(
                text("""SELECT c.conname AS name,c.contype AS type,t.relname AS table_name,
          pg_get_constraintdef(c.oid) AS definition FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
          WHERE t.relname LIKE 'brain_%' OR c.conname='uq_knowledge_snapshots_company_ref' ORDER BY t.relname,c.conname""")
            ).mappings()
        ]
        report["triggers"] = [
            dict(r)
            for r in conn.execute(
                text("""SELECT t.tgname AS name,c.relname AS table_name,
          pg_get_triggerdef(t.oid) AS definition FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
          WHERE NOT t.tgisinternal AND c.relname LIKE 'brain_%' ORDER BY c.relname,t.tgname""")
            ).mappings()
        ]
        report["indexes"] = [
            dict(r)
            for r in conn.execute(
                text(
                    "SELECT tablename,indexname,indexdef FROM pg_indexes WHERE tablename LIKE 'brain_%' ORDER BY indexname"
                )
            ).mappings()
        ]
        job = (
            conn.execute(
                text(
                    "SELECT * FROM brain_jobs WHERE status='succeeded' ORDER BY completed_at DESC LIMIT 1"
                )
            )
            .mappings()
            .one()
        )
        report["persisted_example"] = {"job": dict(job)}
        proposal = (
            conn.execute(
                text(
                    "SELECT * FROM brain_proposals WHERE job_id=:j ORDER BY created_at LIMIT 1"
                ),
                dict(j=job["job_id"]),
            )
            .mappings()
            .one()
        )
        report["persisted_example"]["proposal"] = dict(proposal)
        report["persisted_example"]["subject"] = dict(
            conn.execute(
                text("SELECT * FROM brain_subjects WHERE subject_id=:s"),
                dict(s=proposal["subject_id"]),
            )
            .mappings()
            .one()
        )
        report["persisted_example"]["audit_events"] = [
            dict(r)
            for r in conn.execute(
                text(
                    "SELECT * FROM brain_proposal_audit_events WHERE proposal_id=:p ORDER BY audit_version"
                ),
                dict(p=proposal["proposal_id"]),
            ).mappings()
        ]
    engine.dispose()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "alembic_revision",
                    "postgres_temporal_tests",
                    "regression_tests",
                )
            }
        )
    )


if __name__ == "__main__":
    main()
