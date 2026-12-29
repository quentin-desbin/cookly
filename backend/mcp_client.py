"""Minimal streamable-HTTP MCP client for the internal cookidoo-mcp service.

Implements just enough of the MCP protocol (initialize, tools/call) over
JSON-RPC, with bearer-token auth, serialized calls (single Cookidoo account)
and French, stack-trace-free errors.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import httpx

PROTOCOL_VERSION = "2025-03-26"


class McpError(Exception):
    """User-facing MCP failure (message is safe to display)."""


class CookidooMcpClient:
    def __init__(
        self,
        url: str,
        token: str,
        *,
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = url
        self._token = token
        self._timeout = timeout
        self._transport = transport
        self._lock = asyncio.Lock()
        self._session_id: str | None = None
        self._next_id = 0

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        """Call one MCP tool, serialized; returns the parsed result payload."""
        async with self._lock:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
                if self._session_id is None:
                    await self._initialize(client)
                try:
                    return await self._call(client, name, arguments)
                except McpError as exc:
                    if "session" in str(exc).lower():
                        # Stale session after an MCP restart: re-init once.
                        self._session_id = None
                        await self._initialize(client)
                        return await self._call(client, name, arguments)
                    raise

    async def health(self) -> bool:
        """Best-effort reachability check of the MCP HTTP endpoint."""
        base = re.sub(r"/mcp/?$", "", self._url)
        try:
            async with httpx.AsyncClient(
                timeout=5.0, transport=self._transport
            ) as client:
                resp = await client.get(f"{base}/health")
                return resp.status_code == 200
        except httpx.HTTPError:
            return False

    # -- protocol ----------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    async def _post(self, client: httpx.AsyncClient, payload: dict) -> httpx.Response:
        try:
            return await client.post(self._url, json=payload, headers=self._headers())
        except httpx.TimeoutException:
            raise McpError("Cookidoo ne répond pas (délai dépassé). Réessaie dans un instant.")
        except httpx.HTTPError:
            raise McpError("Service Cookidoo injoignable. Vérifie que le conteneur cookidoo-mcp tourne sur q1.")

    async def _initialize(self, client: httpx.AsyncClient) -> None:
        self._next_id += 1
        resp = await self._post(
            client,
            {
                "jsonrpc": "2.0",
                "id": self._next_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "thermo-frigo", "version": "1.0.0"},
                },
            },
        )
        if resp.status_code in (401, 403):
            raise McpError("Jeton MCP refusé. Vérifie le secret mcp_token sur q1.")
        if resp.status_code >= 400:
            raise McpError(f"Initialisation Cookidoo impossible (HTTP {resp.status_code}).")
        self._session_id = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
        _parse_jsonrpc(resp)  # validates the envelope
        await self._post(
            client, {"jsonrpc": "2.0", "method": "notifications/initialized"}
        )

    async def _call(self, client: httpx.AsyncClient, name: str, arguments: dict) -> Any:
        self._next_id += 1
        resp = await self._post(
            client,
            {
                "jsonrpc": "2.0",
                "id": self._next_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        if resp.status_code in (401, 403):
            raise McpError("Jeton MCP refusé. Vérifie le secret mcp_token sur q1.")
        if resp.status_code == 404 and self._session_id:
            raise McpError("session expirée")
        if resp.status_code >= 400:
            raise McpError(f"Appel Cookidoo refusé (HTTP {resp.status_code}).")
        result = _parse_jsonrpc(resp)
        if isinstance(result, dict) and result.get("isError"):
            raise McpError(_tool_error_text(result))
        return result


def _parse_jsonrpc(resp: httpx.Response) -> Any:
    """Parse a JSON or SSE JSON-RPC response, returning the `result`."""
    content_type = resp.headers.get("content-type", "")
    payload: Any = None
    if "text/event-stream" in content_type:
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                try:
                    candidate = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                if isinstance(candidate, dict) and ("result" in candidate or "error" in candidate):
                    payload = candidate
    else:
        try:
            payload = resp.json()
        except ValueError:
            raise McpError("Réponse Cookidoo illisible.")
    if not isinstance(payload, dict):
        raise McpError("Réponse Cookidoo illisible.")
    if "error" in payload and payload["error"]:
        message = str(payload["error"].get("message", "erreur inconnue"))
        raise McpError(f"Cookidoo a refusé la demande : {message}")
    return payload.get("result")


def _tool_error_text(result: dict) -> str:
    texts = [
        block.get("text", "")
        for block in result.get("content", [])
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    message = " ".join(t for t in texts if t).strip()
    return f"Cookidoo : {message}" if message else "Cookidoo a refusé la demande."


def extract_text(result: Any) -> str:
    """Concatenate text content blocks of a tool result."""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        structured = result.get("structuredContent")
        if isinstance(structured, dict) and structured:
            return json.dumps(structured, ensure_ascii=False)
        texts = [
            block.get("text", "")
            for block in result.get("content", [])
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        return "\n".join(t for t in texts if t).strip()
    return ""


def extract_recipe_json(result: Any) -> str:
    """Extract the validated recipe JSON string returned by generate_recipe_structure."""
    if isinstance(result, dict):
        structured = result.get("structuredContent")
        if isinstance(structured, dict) and structured:
            # Some servers wrap the recipe under a single key.
            for key in ("recipe", "recipe_json", "result"):
                inner = structured.get(key)
                if isinstance(inner, dict):
                    return json.dumps(inner, ensure_ascii=False)
                if isinstance(inner, str) and inner.strip().startswith("{"):
                    return inner
            return json.dumps(structured, ensure_ascii=False)
    text = extract_text(result)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise McpError("Validation Cookidoo illisible : aucun JSON de recette retourné.")
    candidate = text[start : end + 1]
    try:
        json.loads(candidate)
    except json.JSONDecodeError:
        raise McpError("Validation Cookidoo illisible : JSON de recette invalide.")
    return candidate
