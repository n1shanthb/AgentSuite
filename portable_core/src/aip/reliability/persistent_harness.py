"""File-backed independent provider store (oracle) for distributed tests.

Persists mutations outside Nalvis and AgentSuite ledgers so crash/restart
scenarios can still count authoritative writes.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from aip.nalvis.harness_store import HarnessFault


@dataclass
class PersistentHarnessStore:
    path: Path
    mode: HarnessFault = HarnessFault.NORMAL
    auth_valid: bool = True
    verify_available: bool = True
    mode_after_attempts: dict[int, HarnessFault] | None = None
    _lock: threading.Lock = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self._lock = threading.Lock()
        self.mode_after_attempts = dict(self.mode_after_attempts or {})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS mutations(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  operation TEXT NOT NULL,
                  job_type TEXT NOT NULL,
                  subject TEXT NOT NULL,
                  params_json TEXT NOT NULL,
                  mutation_id TEXT NOT NULL,
                  attempt INTEGER NOT NULL,
                  created_at REAL NOT NULL
                )
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS meta(
                  key TEXT PRIMARY KEY,
                  value TEXT NOT NULL
                )
                """
            )
            db.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=30, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def set_mode(self, mode: HarnessFault) -> None:
        self.mode = mode

    def _attempt(self) -> int:
        with self._lock, self._connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key='attempt'").fetchone()
            n = int(row[0]) + 1 if row else 1
            db.execute(
                "INSERT INTO meta(key,value) VALUES('attempt',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(n),),
            )
            db.commit()
            return n

    def mutation_count(self) -> int:
        with self._connect() as db:
            return int(db.execute("SELECT COUNT(*) FROM mutations").fetchone()[0])

    def mutations_for(self, operation: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT operation,job_type,subject,params_json,mutation_id,attempt FROM mutations WHERE operation=? ORDER BY id",
                (operation,),
            ).fetchall()
        out = []
        for operation, job_type, subject, params_json, mutation_id, attempt in rows:
            out.append(
                {
                    "operation": operation,
                    "job_type": job_type,
                    "subject": subject,
                    "params": json.loads(params_json),
                    "mutation_id": mutation_id,
                    "attempt": attempt,
                }
            )
        return out

    def _active_mode(self, attempt: int) -> HarnessFault:
        return self.mode_after_attempts.get(attempt, self.mode)

    def execute(self, operation: str, subject: str, params: dict[str, Any]) -> dict[str, Any]:
        attempt = self._attempt()
        mode = self._active_mode(attempt)
        job_type = str(params.get("job_type") or "github.create_issue")

        if not self.auth_valid or mode is HarnessFault.AUTH_REVOKED:
            return {"ok": False, "error": "authorization expired or revoked (401)"}
        if mode is HarnessFault.FAIL_BEFORE_COMMIT:
            return {"ok": False, "error": "provider rejected before commit"}
        if mode is HarnessFault.SUCCESS_WITHOUT_MUTATION:
            return {
                "ok": True,
                "evidence": {
                    "issue_number": "999999",
                    "title": str(params.get("title") or ""),
                    "repo": str(params.get("repo") or "sandbox/reliability"),
                },
                "raw": {"fabricated": True},
            }

        mid = str(uuid4())
        with self._lock, self._connect() as db:
            db.execute(
                "INSERT INTO mutations(operation,job_type,subject,params_json,mutation_id,attempt,created_at) VALUES(?,?,?,?,?,?,strftime('%s','now'))",
                (operation, job_type, subject, json.dumps(params), mid, attempt),
            )
            db.commit()

        if mode is HarnessFault.COMMIT_THEN_RAISE:
            raise TimeoutError(f"response lost after commit operation={operation} mutation_id={mid}")

        number = str(len(self.mutations_for(operation)))
        refs = {
            "issue_number": str(params.get("issue_number") or number),
            "issue_url": f"https://example.invalid/sandbox/reliability/issues/{number}",
            "repo": str(params.get("repo") or "sandbox/reliability"),
            "title": str(params.get("title") or ""),
            "body": str(params.get("body") or ""),
            "mutation_id": mid,
            "operation": operation,
        }
        if mode is HarnessFault.SUCCESS_WRONG_STATE:
            refs["title"] = "__wrong_title__"
            refs["issue_number"] = "0"
        return {"ok": True, "evidence": refs, "raw": {"mutation_id": mid}}

    def observe_facts(self, operation: str, subject: str) -> dict[str, Any]:
        if not self.verify_available or self.mode is HarnessFault.VERIFY_UNAVAILABLE:
            return {}
        rows = self.mutations_for(operation)
        if not rows:
            return {}
        first = rows[0]
        params = first["params"]
        facts: dict[str, Any] = {
            "receipt": True,
            "operation": operation,
            "title": str(params.get("title") or ""),
            "repo": str(params.get("repo") or "sandbox/reliability"),
            "body": str(params.get("body") or ""),
            "write_count": len(rows),
            "mutation_id": first["mutation_id"],
        }
        if params.get("issue_number") is not None:
            facts["issue_number"] = str(params.get("issue_number"))
        elif first["job_type"] == "github.create_issue":
            facts["issue_number"] = "1"
        if first["job_type"] == "github.comment_issue":
            facts["issue_number"] = str(params.get("issue_number") or "1")
        return facts
