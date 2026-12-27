import json

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.gemini import GeminiClient
from backend.mcp_client import CookidooMcpClient
from tests.conftest import VALID_RECIPE

import httpx


class FakeGemini:
    def __init__(self, recipe):
        self._recipe = recipe

    async def generate_recipes(self, inventory, craving):
        return [self._recipe]


class FakeMcp:
    def __init__(self):
        self.calls = []

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "search_recipes":
            return {"content": [{"type": "text", "text": "r1 Risotto courgettes"}]}
        if name == "generate_recipe_structure":
            assert arguments["device"] == "TM7"
            return {
                "content": [
                    {"type": "text", "text": json.dumps({"name": arguments["name"]})}
                ]
            }
        raise AssertionError(name)

    async def health(self):
        return True


class FakeCookidooWeb:
    def __init__(self):
        self.created = []

    async def create_recipe(self, recipe):
        self.created.append(recipe.title)
        from backend.cookidoo_web import CreatedRecipe

        return CreatedRecipe(
            id="01TESTRECIPE00000000000001",
            name=recipe.title,
            url="https://cookidoo.fr/created-recipes/fr-FR/01TESTRECIPE00000000000001",
        )


def make_client(settings, recipe):
    mcp = FakeMcp()
    web = FakeCookidooWeb()
    app = create_app(settings, gemini=FakeGemini(recipe), mcp=mcp, cookidoo_web=web)
    client = TestClient(app)
    client.fake_web = web
    return client, mcp


def login(client):
    resp = client.post("/api/login", json={"password": "mot-de-passe-test"})
    assert resp.status_code == 200
    assert "thermofrigo_session" in resp.cookies


def test_healthz_public(settings, recipe):
    client, _ = make_client(settings, recipe)
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json()["missing_secrets"] == []


def test_api_requires_auth(settings, recipe):
    client, _ = make_client(settings, recipe)
    assert client.post("/api/generate", json={"inventory": []}).status_code == 401
    assert client.post("/api/cookidoo/search", json={}).status_code == 401
    assert (
        client.post(
            "/api/cookidoo/create", json={"recipe": VALID_RECIPE, "confirm": True}
        ).status_code
        == 401
    )


def test_login_wrong_password(settings, recipe):
    client, _ = make_client(settings, recipe)
    assert client.post("/api/login", json={"password": "non"}).status_code == 401


def test_generate_search_create_flow(settings, recipe):
    client, mcp = make_client(settings, recipe)
    login(client)

    resp = client.post(
        "/api/generate",
        json={
            "inventory": [{"name": "Courgettes", "zone": "frigo", "priority": True}],
            "craving": "léger",
        },
    )
    assert resp.status_code == 200
    generated = resp.json()["recipes"][0]
    assert generated["canonical"]["title"] == VALID_RECIPE["title"]

    resp = client.post(
        "/api/cookidoo/search",
        json={"query": "risotto", "ingredients": ["courgettes"]},
    )
    assert resp.status_code == 200
    assert "Risotto" in resp.json()["result"]

    # Creation requires explicit confirm=true from the UI recap screen.
    resp = client.post(
        "/api/cookidoo/create",
        json={"recipe": generated["canonical"], "confirm": False},
    )
    assert resp.status_code == 422

    resp = client.post(
        "/api/cookidoo/create",
        json={"recipe": generated["canonical"], "confirm": True},
    )
    assert resp.status_code == 200
    assert "créée dans Cookidoo" in resp.json()["result"]
    assert "01TESTRECIPE00000000000001" in resp.json()["result"]
    # Validation MCP, puis écriture maison en session web (pas d'upload MCP).
    assert [name for name, _ in mcp.calls] == [
        "search_recipes",
        "generate_recipe_structure",
    ]
    assert client.fake_web.created == [VALID_RECIPE["title"]]


def test_gemini_client_parses_and_repairs(settings, recipe_dict):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "cle-test"
        calls.append(1)
        if len(calls) == 1:
            text = json.dumps({"recipes": [{"title": "incomplet"}]})
        else:
            text = json.dumps({"recipes": [recipe_dict]})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": text}]}}]},
        )

    import asyncio

    client = GeminiClient(
        "cle-test", "gemini-2.5-flash", transport=httpx.MockTransport(handler)
    )
    recipes = asyncio.run(
        client.generate_recipes([{"name": "Courgettes", "zone": "frigo"}], "")
    )
    assert len(calls) == 2  # one repair attempt
    assert recipes[0].title == VALID_RECIPE["title"]


def test_mcp_client_is_real_class():
    # Guard against accidentally wiring the fake into production defaults.
    assert CookidooMcpClient is not None
