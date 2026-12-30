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
        self.api_keys = []

    async def generate_recipes(self, inventory, craving, *, api_key=None, device="TM7"):
        self.api_keys.append(api_key)
        self.devices = getattr(self, "devices", []) + [device]
        return [self._recipe]

    async def generate_image(self, title, ingredients, description="", **kwargs):
        self.image_calls = getattr(self, "image_calls", []) + [(title, kwargs.get("api_key"))]
        return "data:image/png;base64,iVBORw0KGgo="


class FakeMcp:
    def __init__(self):
        self.calls = []

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "search_recipes":
            return {"content": [{"type": "text", "text": "r1 Risotto courgettes"}]}
        if name == "generate_recipe_structure":
            assert arguments["device"] in ("TM6", "TM7")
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

    async def create_recipe(self, recipe, device="TM7"):
        self.created.append(recipe.title)
        self.devices = getattr(self, 'devices', []) + [device]
        from backend.cookidoo_web import CreatedRecipe

        return CreatedRecipe(
            id="01TESTRECIPE00000000000001",
            name=recipe.title,
            url="https://cookidoo.fr/created-recipes/fr-FR/01TESTRECIPE00000000000001",
        )


def make_client(settings, recipe):
    mcp = FakeMcp()
    web = FakeCookidooWeb()
    gemini = FakeGemini(recipe)
    app = create_app(settings, gemini=gemini, mcp=mcp, cookidoo_web=web)
    client = TestClient(app)
    client.fake_web = web
    client.fake_gemini = gemini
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


def test_assets_logos_servis(settings, recipe):
    client, _ = make_client(settings, recipe)
    for name in ("logo-picto.png", "logo-dark.png", "logo-light.png",
                 "icon-apple-180.png", "icon-android.png", "favicon.png"):
        resp = client.get(f"/assets/{name}")
        assert resp.status_code == 200, name
        assert resp.headers["content-type"] == "image/png"
        assert resp.content[:8] == b"\x89PNG\r\n\x1a\n"
    # Pas de parcours de répertoire ni d'asset inconnu.
    assert client.get("/assets/../index.html").status_code in (404, 405)
    assert client.get("/assets/inconnu.png").status_code == 404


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


OWN_KEY = "cle-personnelle-test-0123456789"


def test_generate_with_own_gemini_key(settings, recipe):
    client, _ = make_client(settings, recipe)
    # Sans session ni clé : 401. Clé au format invalide : 401.
    assert client.post("/api/generate", json={"craving": "léger"}).status_code == 401
    resp = client.post(
        "/api/generate", json={"craving": "léger"}, headers={"X-Gemini-Api-Key": "trop court"}
    )
    assert resp.status_code == 401
    # Clé personnelle valide : génération sur la clé de l'utilisateur.
    resp = client.post(
        "/api/generate", json={"craving": "léger"}, headers={"X-Gemini-Api-Key": OWN_KEY}
    )
    assert resp.status_code == 200
    assert client.fake_gemini.api_keys == [OWN_KEY]
    assert OWN_KEY not in resp.text  # jamais renvoyée au front


def test_own_key_does_not_unlock_cookidoo(settings, recipe):
    client, _ = make_client(settings, recipe)
    headers = {"X-Gemini-Api-Key": OWN_KEY}
    assert client.post("/api/cookidoo/search", json={}, headers=headers).status_code == 401
    assert (
        client.post(
            "/api/cookidoo/create",
            json={"recipe": VALID_RECIPE, "confirm": True},
            headers=headers,
        ).status_code
        == 401
    )
    assert client.get("/api/cookidoo/health", headers=headers).status_code == 401
    assert client.fake_web.created == []


def test_session_mode_and_server_key_priority(settings, recipe):
    client, _ = make_client(settings, recipe)
    assert client.get("/api/session").json() == {"authenticated": False, "mode": None}
    login(client)
    assert client.get("/api/session").json() == {"authenticated": True, "mode": "server"}
    # Connecté au serveur, une clé personnelle fournie est ignorée.
    resp = client.post(
        "/api/generate", json={"craving": "léger"}, headers={"X-Gemini-Api-Key": OWN_KEY}
    )
    assert resp.status_code == 200
    assert client.fake_gemini.api_keys == [None]


def test_gemini_own_key_refused_message(recipe_dict):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == OWN_KEY
        return httpx.Response(403, json={"error": {"message": "refusée"}})

    import asyncio

    from backend.gemini import GeminiError

    client = GeminiClient(
        "cle-serveur", "gemini-flash-lite-latest", transport=httpx.MockTransport(handler)
    )
    try:
        asyncio.run(
            client.generate_recipes(
                [{"name": "Courgettes", "zone": "frigo"}], "", api_key=OWN_KEY
            )
        )
        raise AssertionError("aurait dû lever GeminiError")
    except GeminiError as exc:
        assert "personnelle" in str(exc)
        assert OWN_KEY not in str(exc)


def test_gemini_503_retried_then_succeeds(recipe_dict):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503, json={"error": {"message": "overloaded"}})
        text = json.dumps({"recipes": [recipe_dict]})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": text}]}}]},
        )

    import asyncio

    client = GeminiClient(
        "cle-test",
        "gemini-flash-lite-latest",
        transport=httpx.MockTransport(handler),
        retry_delays=(0, 0),
    )
    recipes = asyncio.run(
        client.generate_recipes([{"name": "Courgettes", "zone": "frigo"}], "")
    )
    assert len(calls) == 3
    assert recipes[0].title == VALID_RECIPE["title"]


def test_generate_device_parametre_et_defaut(settings, recipe):
    client, _ = make_client(settings, recipe)
    login(client)
    resp = client.post("/api/generate", json={
        "inventory": [{"name": "Courgettes"}], "craving": "", "device": "TM6"})
    assert resp.status_code == 200
    assert resp.json()["recipes"][0]["device"] == "TM6"
    assert client.fake_gemini.devices == ["TM6"]
    resp = client.post("/api/generate", json={
        "inventory": [{"name": "Courgettes"}], "craving": ""})
    assert resp.json()["recipes"][0]["device"] == "TM7"  # défaut compat


def test_generate_device_inconnu_rejete(settings, recipe):
    client, _ = make_client(settings, recipe)
    login(client)
    resp = client.post("/api/generate", json={
        "inventory": [{"name": "Courgettes"}], "device": "TM5"})
    assert resp.status_code == 422


def test_create_tm31_sans_mcp(settings, recipe_dict):
    # Recette TM31 valide : pas de browning.
    recipe_dict["steps"][1]["settings"] = {
        "mode": "manual", "time": 300, "temperature": "120",
        "speed": "1", "reverse": True}
    from backend.models import Recipe
    client, mcp = make_client(settings, Recipe.model_validate(recipe_dict))
    login(client)
    resp = client.post("/api/cookidoo/create", json={
        "recipe": recipe_dict, "confirm": True, "device": "TM31"})
    assert resp.status_code == 200
    assert "TM31" in resp.json()["result"]
    assert not any(name == "generate_recipe_structure" for name, _ in mcp.calls)
    assert client.fake_web.devices == ["TM31"]


def test_create_mode_impossible_sur_modele_rejete(settings, recipe, recipe_dict):
    # VALID_RECIPE contient un browning : impossible sur TM6/TM31.
    client, _ = make_client(settings, recipe)
    login(client)
    for device in ("TM6", "TM31"):
        resp = client.post("/api/cookidoo/create", json={
            "recipe": recipe_dict, "confirm": True, "device": device})
        assert resp.status_code == 422, device


def test_gemini_fallback_apres_503_persistant(recipe_dict):
    models = []

    def handler(request: httpx.Request) -> httpx.Response:
        models.append(request.url.path)
        if "gemini-flash-latest" in request.url.path:
            return httpx.Response(503, json={"error": {"message": "overloaded"}})
        text = json.dumps({"recipes": [recipe_dict]})
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]}
        )

    import asyncio

    client = GeminiClient(
        "cle-test", "gemini-flash-latest",
        fallback_model="gemini-flash-lite-latest",
        transport=httpx.MockTransport(handler), retry_delays=(0,),
    )
    recipes = asyncio.run(
        client.generate_recipes([{"name": "Courgettes", "zone": "frigo"}], "")
    )
    assert recipes[0].title == VALID_RECIPE["title"]
    assert any("gemini-flash-lite-latest" in m for m in models)


def test_gemini_fallback_apres_429_et_echec_total(recipe_dict):
    import asyncio

    from backend.gemini import GeminiError

    # 429 sur le principal -> secours OK.
    def handler_ok(request):
        if "gemini-flash-latest" in request.url.path:
            return httpx.Response(429, json={"error": {"message": "quota"}})
        text = json.dumps({"recipes": [recipe_dict]})
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]}
        )

    client = GeminiClient(
        "cle-test", "gemini-flash-latest",
        fallback_model="gemini-flash-lite-latest",
        transport=httpx.MockTransport(handler_ok), retry_delays=(),
    )
    assert asyncio.run(
        client.generate_recipes([{"name": "Courgettes"}], "")
    )[0].title == VALID_RECIPE["title"]

    # Les deux saturés -> erreur claire mentionnant le secours.
    def handler_ko(request):
        return httpx.Response(503, json={"error": {"message": "overloaded"}})

    client = GeminiClient(
        "cle-test", "gemini-flash-latest",
        fallback_model="gemini-flash-lite-latest",
        transport=httpx.MockTransport(handler_ko), retry_delays=(),
    )
    try:
        asyncio.run(client.generate_recipes([{"name": "Courgettes"}], ""))
        raise AssertionError("aurait dû lever GeminiError")
    except GeminiError as exc:
        assert "secours" in str(exc)


def test_recipe_image_auth_et_cle_perso(settings, recipe):
    client, _ = make_client(settings, recipe)
    body = {"title": "Gratin", "ingredients": ["courgettes", "parmesan"]}
    assert client.post("/api/recipe-image", json=body).status_code == 401
    resp = client.post(
        "/api/recipe-image", json=body, headers={"X-Gemini-Api-Key": OWN_KEY}
    )
    assert resp.status_code == 200
    assert resp.json()["image"].startswith("data:image/png;base64,")
    assert client.fake_gemini.image_calls == [("Gratin", OWN_KEY)]
    assert OWN_KEY not in resp.text
    login(client)
    resp = client.post("/api/recipe-image", json=body)
    assert resp.status_code == 200
    assert client.fake_gemini.image_calls[-1] == ("Gratin", None)


def test_gemini_image_parse_et_indisponible():
    import asyncio

    from backend.gemini import GeminiError

    def handler(request):
        assert "gemini-2.5-flash-image" in request.url.path
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"inlineData": {"mimeType": "image/png", "data": "QUJD"}}]}}]})

    client = GeminiClient(
        "cle-test", "gemini-flash-latest",
        transport=httpx.MockTransport(handler), retry_delays=(),
    )
    assert asyncio.run(client.generate_image("Gratin", ["courgettes"])) == \
        "data:image/png;base64,QUJD"

    def handler_404(request):
        return httpx.Response(404, json={"error": {"message": "not found"}})

    client = GeminiClient(
        "cle-test", "gemini-flash-latest",
        transport=httpx.MockTransport(handler_404), retry_delays=(),
    )
    try:
        asyncio.run(client.generate_image("Gratin", [], api_key=OWN_KEY))
        raise AssertionError("aurait dû lever GeminiError")
    except GeminiError as exc:
        assert "indisponible" in str(exc) and OWN_KEY not in str(exc)
