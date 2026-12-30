"""Client d'écriture Cookidoo maison : transport httpx mocké, aucun réseau réel."""

import asyncio
import copy
import json

import httpx
import pytest

from backend.cookidoo_web import (
    CookidooWebClient,
    CookidooWebError,
    partial_payloads,
)
from backend.models import Recipe
from tests.conftest import VALID_RECIPE

RECIPE_ID = "01TESTRECIPE00000000000001"
LOGIN_HTML = '<form><input type="hidden" name="requestId" value="req-123"></form>'


class FakeCookidoo:
    """Simule login web + création + PATCH partiels, en enregistrant les appels."""

    def __init__(self, *, fail_patch=None, fail_first_patch_401=False):
        self.calls = []  # (méthode, chemin, payload|None, en-têtes)
        self.logins = 0
        self.fail_patch = fail_patch  # clé du payload à faire échouer en 400
        self.fail_first_patch_401 = fail_first_patch_401
        self._patch_count = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.url.host == "ciam.prod.cookidoo.vorwerk-digital.com":
            payload = dict(httpx.QueryParams(request.content.decode()))
        else:
            payload = json.loads(request.content) if request.content else None
        self.calls.append((request.method, path, payload, dict(request.headers)))

        if path == "/profile/fr-FR/login":
            return httpx.Response(200, text=LOGIN_HTML)
        if path == "/login-srv/login":
            self.logins += 1
            assert payload["requestId"] == "req-123"
            assert payload["username"] == "quentin@example.fr"
            assert payload["password"] == "mot-de-passe-cookidoo-test"
            # Comme en réel : redirection vers cookidoo.fr, qui pose les cookies.
            return httpx.Response(
                302,
                headers={"location": "https://cookidoo.fr/foundation/fr-FR/for-you"},
            )
        if path == "/foundation/fr-FR/for-you":
            return httpx.Response(
                200,
                text="ok",
                headers=[
                    ("set-cookie", "_oauth2_proxy=session-test; Domain=cookidoo.fr; Path=/"),
                    ("set-cookie", "XSRF-TOKEN=xsrf-test; Domain=cookidoo.fr; Path=/"),
                ],
            )
        if request.method == "POST" and path == "/created-recipes/fr-FR":
            assert request.headers["x-xsrf-token"] == "xsrf-test"
            return httpx.Response(200, json={"recipeId": RECIPE_ID})
        if request.method == "PATCH" and path == f"/created-recipes/fr-FR/{RECIPE_ID}":
            assert request.headers["x-xsrf-token"] == "xsrf-test"
            assert request.headers["content-type"] == "application/json"
            self._patch_count += 1
            if self.fail_first_patch_401 and self._patch_count == 1:
                return httpx.Response(401, json={"statusCode": 401})
            if self.fail_patch and self.fail_patch in payload:
                return httpx.Response(400, json={"statusCode": 400})
            return httpx.Response(200, json={"recipeId": RECIPE_ID})
        raise AssertionError(f"appel inattendu : {request.method} {request.url}")

    def patches(self):
        return [payload for method, _, payload, _ in self.calls if method == "PATCH"]


def make_client(fake: FakeCookidoo) -> CookidooWebClient:
    client = CookidooWebClient(
        "quentin@example.fr",
        "mot-de-passe-cookidoo-test",
        transport=httpx.MockTransport(fake.handler),
    )
    client._retry_delays = (0, 0, 0, 0)
    return client


def test_creation_complete_ordre_et_contenu(recipe):
    fake = FakeCookidoo()
    created = asyncio.run(make_client(fake).create_recipe(recipe))

    assert created.id == RECIPE_ID
    assert created.url == f"https://cookidoo.fr/created-recipes/fr-FR/{RECIPE_ID}"
    assert created.warnings == []
    assert fake.logins == 1

    patches = fake.patches()
    # Ordre de l'éditeur : ingrédients, étapes, appareil, temps+portions, hints.
    assert [list(p) for p in patches] == [
        ["ingredients"],
        ["instructions"],
        ["tools"],
        ["totalTime", "prepTime", "yield"],
        ["hints"],
    ]
    assert patches[0]["ingredients"][0] == {
        "type": "INGREDIENT",
        "text": "1 oignon, coupé en deux",
    }
    assert patches[2] == {"tools": ["TM7"]}
    assert patches[3] == {
        "totalTime": 35 * 60,
        "prepTime": 10 * 60,
        "yield": {"value": 4, "unitText": "portion"},
    }
    assert patches[4] == {"hints": "Servir aussitôt."}


def test_annotations_ingredients_et_reglages(recipe):
    instructions = dict(partial_payloads(recipe))["étapes"]["instructions"]

    # Étape 1 : fragments remplacés par les lignes complètes, comme l'éditeur.
    step1 = instructions[0]
    assert step1["text"] == (
        "Mettre 1 oignon, coupé en deux et 20 g huile d'olive dans le bol, "
        "hacher. 5 sec/vitesse 5."
    )
    annotations = step1["annotations"]
    assert [a["type"] for a in annotations] == ["INGREDIENT", "INGREDIENT", "TTS"]
    first = annotations[0]
    assert first["data"] == {
        "description": {"text": "1 oignon, coupé en deux", "annotations": []}
    }
    start = step1["text"].index("1 oignon")
    assert first["position"] == {
        "offset": len(step1["text"][:start].encode("utf-16-le")) // 2,
        "length": len("1 oignon, coupé en deux".encode("utf-16-le")) // 2,
    }
    tts = annotations[2]
    assert tts["data"] == {"time": 5, "speed": "5"}
    label_start = step1["text"].index("5 sec/vitesse 5")
    assert tts["position"]["offset"] == len(
        step1["text"][:label_start].encode("utf-16-le")
    ) // 2

    # Étape 2 : mode Rissolage (MODE), étape 3 : manual chauffé sens inverse.
    mode = instructions[1]["annotations"][-1]
    assert mode["type"] == "MODE" and mode["name"] == "browning"
    assert mode["data"] == {
        "time": 300,
        "temperature": {"value": "160", "unit": "C"},
        "power": "Intense",
    }
    assert "Rissolage/5 min/160°C/intense" in instructions[1]["text"]

    tts3 = instructions[2]["annotations"][-1]
    assert tts3["type"] == "TTS"
    assert tts3["data"] == {
        "time": 1080,
        "temperature": {"value": "100", "unit": "C"},
        "speed": "1",
        "direction": "CCW",
    }
    assert "18 min/100°C/sens inverse/vitesse 1" in instructions[2]["text"]


def test_offsets_utf16_accents_et_hors_bmp():
    data = copy.deepcopy(VALID_RECIPE)
    data["ingredients"] = [{"name": "crème fraîche", "quantity": "200 g", "inFridge": True}]
    data["steps"] = [
        {
            "instruction": "🧀 Ajouter la crème, mélanger.",
            "settings": {"mode": "manual", "time": 30, "speed": "2", "reverse": False},
            "ingredientLinks": [{"text": "la crème", "ingredient": "200 g crème fraîche"}],
        }
    ]
    data["chefTip"] = ""
    recipe = Recipe.model_validate(data)
    step = dict(partial_payloads(recipe))["étapes"]["instructions"][0]

    assert step["text"] == "🧀 Ajouter 200 g crème fraîche, mélanger. 30 sec/vitesse 2."
    ingredient_ann, tts_ann = step["annotations"]
    # 🧀 = 2 unités UTF-16, puis « Ajouter » : offset 2 + 1 + 7 + 1 = 11.
    assert ingredient_ann["position"] == {
        "offset": 11,
        "length": len("200 g crème fraîche".encode("utf-16-le")) // 2,
    }
    label = "30 sec/vitesse 2"
    assert tts_ann["position"] == {
        "offset": len(step["text"][: step["text"].index(label)].encode("utf-16-le")) // 2,
        "length": len(label),
    }
    # Pas de chefTip : pas de PATCH hints.
    assert [label_ for label_, _ in partial_payloads(recipe)] == [
        "ingrédients",
        "étapes",
        "appareil",
        "temps et portions",
    ]


def test_echec_hints_non_bloquant(recipe):
    fake = FakeCookidoo(fail_patch="hints")
    created = asyncio.run(make_client(fake).create_recipe(recipe))
    assert created.id == RECIPE_ID
    assert len(created.warnings) == 1
    assert "conseil du chef" in created.warnings[0]


def test_relogin_sur_401(recipe):
    fake = FakeCookidoo(fail_first_patch_401=True)
    created = asyncio.run(make_client(fake).create_recipe(recipe))
    assert created.id == RECIPE_ID
    assert fake.logins == 2
    # Le PATCH refusé a été rejoué après relogin, puis la séquence continue.
    assert [list(p) for p in fake.patches()] == [
        ["ingredients"],
        ["ingredients"],
        ["instructions"],
        ["tools"],
        ["totalTime", "prepTime", "yield"],
        ["hints"],
    ]


def test_patch_en_echec_mentionne_id_brouillon(recipe):
    fake = FakeCookidoo(fail_patch="instructions")
    with pytest.raises(CookidooWebError) as excinfo:
        asyncio.run(make_client(fake).create_recipe(recipe))
    message = str(excinfo.value)
    assert RECIPE_ID in message
    assert "étapes" in message
    assert "doublon" in message
    # Aucun secret dans le message.
    assert "mot-de-passe-cookidoo-test" not in message
    assert "xsrf-test" not in message


def test_partial_payloads_tools_par_modele(recipe):
    for device in ("TM7", "TM6", "TM31"):
        payloads = dict(partial_payloads(recipe, device))
        assert payloads["appareil"] == {"tools": [device]}


def test_tm31_etapes_sans_annotation_reglage(recipe):
    instructions = dict(partial_payloads(recipe, "TM31"))["étapes"]["instructions"]
    for step in instructions:
        for ann in step.get("annotations", []):
            assert ann["type"] == "INGREDIENT"  # liens conservés, pas de TTS/MODE
    # Le réglage reste écrit en texte.
    assert "Rissolage" in instructions[1]["text"] or "min" in instructions[1]["text"]
    plain = dict(partial_payloads(recipe, "TM31", annotate=False))["étapes"]["instructions"]
    assert all("annotations" not in step for step in plain)


# --- Recherche maison (remplace l'ancien service externe) -------------------

SEARCH_JSON = {
    "recipes": [
        {"id": "r1", "title": "Risotto courgettes", "totalTime": 2100},
        {"id": "r2", "title": "Soupe longue", "totalTime": 7200},
        {"title": "Sans id", "url": "https://cookidoo.fr/recipes/recipe/fr-FR/r3"},
    ]
}


class FakeSearch(FakeCookidoo):
    def __init__(self, payload=None, status=200):
        super().__init__()
        self.payload = SEARCH_JSON if payload is None else payload
        self.status = status
        self.search_params = None

    def handler(self, request):
        if request.url.path == "/search/fr-FR":
            self.search_params = dict(request.url.params)
            if self.status >= 400:
                return httpx.Response(self.status, json={"statusCode": self.status})
            return httpx.Response(200, json=self.payload)
        return super().handler(request)


def test_recherche_maison_format_texte_et_filtre_temps():
    fake = FakeSearch()
    client = make_client(fake)
    result = asyncio.run(client.search_recipes(
        query="risotto", ingredients=["courgettes"], max_total_time=40, max_results=10))
    assert fake.search_params["query"] == "risotto courgettes"
    assert fake.search_params["context"] == "recipes"
    assert "Risotto courgettes — 35 min — https://cookidoo.fr/recipes/recipe/fr-FR/r1" in result
    assert "Soupe longue" not in result  # > 40 min filtrée
    assert "Sans id" in result


def test_recherche_formes_alternatives_et_vide():
    fake = FakeSearch(payload={"_embedded": {"recipes": [{"name": "Tarte", "id": "r9"}]}})
    result = asyncio.run(make_client(fake).search_recipes(query="tarte"))
    assert "Tarte" in result and "r9" in result
    fake = FakeSearch(payload={"recipes": []})
    result = asyncio.run(make_client(fake).search_recipes(query="zzz"))
    assert "Aucun résultat" in result


def test_recherche_erreurs_francaises():
    with pytest.raises(CookidooWebError, match="Recherche Cookidoo refusée"):
        asyncio.run(make_client(FakeSearch(status=503)).search_recipes(query="x"))
    with pytest.raises(CookidooWebError, match="illisible"):
        asyncio.run(make_client(FakeSearch(payload={"inconnu": 1})).search_recipes(query="x"))


def test_health_sans_appel_reseau():
    fake = FakeSearch()
    assert asyncio.run(make_client(fake).health()) is True
    assert fake.calls == []
