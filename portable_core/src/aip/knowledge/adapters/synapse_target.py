"""HTTP client for agentsuite.synapse.knowledge.v1 (target contract).

Paths follow the Phase 2 study logical names. Upstream may not implement them yet;
callers must treat failures as unavailable/blocked — never invent knowledge.
"""

from __future__ import annotations

from typing import Any

import httpx

from aip.knowledge.types import CONTRACT_VERSION, KnowledgeAccessError


class SynapseTargetClient:
    """Authenticated pull client for the target Synapse integration API."""

    def __init__(
        self,
        base_url: str,
        *,
        bearer_token: str,
        timeout_sec: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.bearer_token = bearer_token
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout_sec, transport=transport)

    def close(self) -> None:
        self._client.close()

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.bearer_token}",
            "X-Contract-Version": CONTRACT_VERSION,
            "Accept": "application/json",
        }

    def _raise_for_error(self, resp: httpx.Response) -> None:
        if resp.status_code < 400:
            return
        try:
            data = resp.json()
            err = (data or {}).get("error") or {}
            code = str(err.get("code") or "unavailable")
            message = str(err.get("message") or resp.text)
            retryable = bool(err.get("retryable", resp.status_code >= 500))
        except Exception:
            code, message, retryable = "unavailable", resp.text[:200], True
        raise KnowledgeAccessError(code, message, retryable=retryable, details={"http_status": resp.status_code})

    def list_snapshots(self, tenant_id: str, *, after_sequence: int | None = None) -> list[dict]:
        params: dict[str, Any] = {"limit": 50}
        if after_sequence is not None:
            params["after_sequence"] = after_sequence
        resp = self._client.get(
            f"/integration/v1/tenants/{tenant_id}/snapshots",
            headers=self._headers(),
            params=params,
        )
        self._raise_for_error(resp)
        data = resp.json()
        return list(data.get("items") or [])

    def get_snapshot(self, tenant_id: str, snapshot_id: str) -> tuple[dict, dict]:
        resp = self._client.get(
            f"/integration/v1/tenants/{tenant_id}/snapshots/{snapshot_id}",
            headers=self._headers(),
        )
        self._raise_for_error(resp)
        data = resp.json()
        meta = data.get("meta")
        body = data.get("body")
        if not isinstance(meta, dict) or not isinstance(body, dict):
            raise KnowledgeAccessError(
                "unavailable",
                "snapshot response missing meta/body",
                retryable=False,
            )
        return meta, body

    def authorization_status(self, tenant_id: str, principal_id: str) -> dict:
        resp = self._client.get(
            f"/integration/v1/tenants/{tenant_id}/authorization/status",
            headers=self._headers(),
            params={"principal_id": principal_id},
        )
        self._raise_for_error(resp)
        return resp.json()
