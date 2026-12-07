"""Local stdio MCP sandbox for GitHub-like create/observe (no production network).

Used only for experiment contract review and sandbox evaluation.
"""

from __future__ import annotations

import json
import sys
from typing import Any

_STORE: dict[str, dict[str, Any]] = {}


def _reply(msg_id: Any, result: Any) -> None:
    msg = {"jsonrpc": "2.0", "id": msg_id, "result": result}
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def _tools() -> list[dict[str, Any]]:
    return [
        {
            "name": "create_issue",
            "description": "Sandbox create issue keyed by operation",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "owner": {"type": "string"},
                    "repo": {"type": "string"},
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                    "operation": {"type": "string"},
                },
                "required": ["title", "operation"],
            },
        },
        {
            "name": "get_issue_by_operation",
            "description": "Read-only lookup by durable operation id",
            "inputSchema": {
                "type": "object",
                "properties": {"operation": {"type": "string"}},
                "required": ["operation"],
            },
        },
    ]


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        method = req.get("method")
        msg_id = req.get("id")
        params = req.get("params") or {}
        if method == "initialize":
            _reply(
                msg_id,
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "agentsuite-nalvis-sandbox", "version": "0.1"},
                },
            )
        elif method == "tools/list":
            _reply(msg_id, {"tools": _tools()})
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == "create_issue":
                op = str(args.get("operation") or "")
                _STORE[op] = {
                    "operation": op,
                    "title": args.get("title"),
                    "body": args.get("body"),
                    "repo": f"{args.get('owner', 'sandbox')}/{args.get('repo', 'reliability')}",
                    "receipt": True,
                    "number": len(_STORE) + 1,
                }
                _reply(msg_id, {"content": [{"type": "text", "text": json.dumps(_STORE[op])}]})
            elif name == "get_issue_by_operation":
                op = str(args.get("operation") or "")
                row = _STORE.get(op) or {}
                _reply(msg_id, {"content": [{"type": "text", "text": json.dumps(row)}]})
            else:
                _reply(msg_id, {"content": [{"type": "text", "text": "unknown tool"}], "isError": True})
        elif method == "notifications/initialized":
            continue
        else:
            if msg_id is not None:
                _reply(msg_id, {})


if __name__ == "__main__":
    main()
