#!/usr/bin/env python3
"""Validate HTTP/MCP contract drafts for AgentSuite surfaces (no production mutations)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = ROOT / "portable_core" / "src" / "aip" / "nalvis" / "contracts"


def main() -> int:
    from nalvis.authority import digest
    from nalvis.http_v2 import validate as http_validate
    from nalvis.mcp_session import Session
    from nalvis.mcp_session import validate as mcp_validate

    http_path = CONTRACTS / "github_create_issue.http.json"
    mcp_path = CONTRACTS / "github_create_issue.mcp.json"
    http_contract = json.loads(http_path.read_text(encoding="utf-8"))
    mcp_contract = json.loads(mcp_path.read_text(encoding="utf-8"))

    http_issues = list(http_validate(http_contract) or [])
    print(json.dumps({"http_contract": str(http_path), "issues": http_issues}, indent=2, default=str))

    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH", "PYTHONPATH") if k in os.environ}
    env["PYTHONPATH"] = str(ROOT / "portable_core" / "src") + os.pathsep + env.get("PYTHONPATH", "")
    argv = [sys.executable, "-u", "-m", "aip.nalvis.mcp_sandbox_server"]
    session = Session(argv, env=env)
    try:
        tools = {t["name"]: t for t in session.tools()}
    finally:
        session.close()
    mcp_contract["argv"] = argv
    mcp_contract["execute"]["fingerprint"] = digest(tools["create_issue"])
    mcp_contract["observe"]["fingerprint"] = digest(tools["get_issue_by_operation"])
    mcp_path.write_text(json.dumps(mcp_contract, indent=2) + "\n", encoding="utf-8")
    mcp_issues = list(mcp_validate(mcp_contract) or [])
    print(
        json.dumps(
            {"mcp_contract": str(mcp_path), "issues": mcp_issues, "tools": sorted(tools)},
            indent=2,
            default=str,
        )
    )

    # Treat string diagnostics as documentation gaps unless empty.
    ok = (not http_issues) and (not mcp_issues)
    print(json.dumps({"ok": ok}, indent=2))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
