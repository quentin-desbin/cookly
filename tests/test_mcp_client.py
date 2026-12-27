import asyncio
import json

import httpx
import pytest

from backend.mcp_client import CookidooMcpClient, McpError, extract_recipe_json

TOKEN = "jeton-test-0123456789-0123456789-ab"


def make_client(handler) -> CookidooMcpClient:
    return CookidooMcpClient(
        "http://cookidoo-mcp:8000/mcp",
        TOKEN,
        transport=httpx.MockTransport(handler),
    )


def jsonrpc(request: httpx.Request, result) -> httpx.Response:
    body = json.loads(request.content)
    return httpx.Response(
        200,
        json={"jsonrpc": "2.0", "id": body.get("id"), "result": result},
        headers={"mcp-session-id": "session-test"},
    )


def test_call_tool_initializes_then_calls():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        body = json.loads(request.content)
        seen.append(body["method"])
        if body["method"] == "initialize":
            return jsonrpc(request, {"protocolVersion": "2025-03-26"})
        if body["method"] == "notifications/initialized":
            return httpx.Response(202)
        assert body["params"]["name"] == "search_recipes"
        return jsonrpc(
            request,
            {"content": [{"type": "text", "text": "r123 Risotto"}], "isError": False},
        )

    client = make_client(handler)
    result = asyncio.run(client.call_tool("search_recipes", {"query": "risotto"}))
    assert seen == ["initialize", "notifications/initialized", "tools/call"]
    assert result["content"][0]["text"] == "r123 Risotto"


def test_sse_response_parsed():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["method"] == "initialize":
            return jsonrpc(request, {})
        if body["method"] == "notifications/initialized":
            return httpx.Response(202)
        payload = {
            "jsonrpc": "2.0",
            "id": body["id"],
            "result": {"content": [{"type": "text", "text": "ok"}], "isError": False},
        }
        return httpx.Response(
            200,
            text=f"event: message\ndata: {json.dumps(payload)}\n\n",
            headers={"content-type": "text/event-stream"},
        )

    result = asyncio.run(make_client(handler).call_tool("search_recipes", {}))
    assert result["content"][0]["text"] == "ok"


def test_tool_error_becomes_french_mcp_error():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["method"] == "initialize":
            return jsonrpc(request, {})
        if body["method"] == "notifications/initialized":
            return httpx.Response(202)
        return jsonrpc(
            request,
            {
                "content": [{"type": "text", "text": "settings not supported on TM7"}],
                "isError": True,
            },
        )

    with pytest.raises(McpError, match="Cookidoo"):
        asyncio.run(make_client(handler).call_tool("generate_recipe_structure", {}))


def test_bad_token_message():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    with pytest.raises(McpError, match="Jeton MCP refusé"):
        asyncio.run(make_client(handler).call_tool("search_recipes", {}))


def test_extract_recipe_json_from_text():
    result = {
        "content": [
            {"type": "text", "text": 'Recette validée :\n{"name": "Risotto", "steps": []}'}
        ]
    }
    assert json.loads(extract_recipe_json(result))["name"] == "Risotto"


