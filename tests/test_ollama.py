"""Tests mockés du client Ollama local et de la sélection de fournisseur."""

import asyncio
import json

import httpx
import pytest

from backend.gemini import GeminiError
from backend.llm import GenerationError, RecipeGenerator
from backend.ollama import OllamaClient, OllamaError
from tests.conftest import VALID_RECIPE


def ollama_response(payload: dict) -> httpx.Response:
    return httpx.Response(200, json={"message": {"content": json.dumps(payload)}})


def test_ollama_succes_schema_et_payload():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return ollama_response({"recipes": [VALID_RECIPE]})

    client = OllamaClient(
        "http://ollama:11434", "qwen3:14b",
        transport=httpx.MockTransport(handler),
    )
    recipes = asyncio.run(
        client.generate_recipes([{"name": "Courgettes", "zone": "frigo"}], "")
    )
    assert recipes[0].title == VALID_RECIPE["title"]
    assert seen["url"] == "http://ollama:11434/api/chat"
    assert seen["body"]["model"] == "qwen3:14b"
    assert seen["body"]["stream"] is False
    assert seen["body"]["think"] is False
    assert seen["body"]["options"]["temperature"] <= 0.5
    # Structured outputs : JSON Schema standard, types en minuscules.
    schema = seen["body"]["format"]
    assert schema["type"] == "object"
    assert schema["properties"]["recipes"]["type"] == "array"
    settings = schema["properties"]["recipes"]["items"]["properties"]["steps"][
        "items"]["properties"]["settings"]
    assert settings["type"] == ["object", "null"]


def test_ollama_json_invalide_rejete_apres_reparation():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json={"message": {"content": "pas du json"}})

    client = OllamaClient(transport=httpx.MockTransport(handler))
    with pytest.raises(OllamaError, match="invalides deux fois"):
        asyncio.run(client.generate_recipes([{"name": "Courgettes"}], ""))
    assert len(calls) == 2  # tentative + une réparation, comme Gemini


def test_ollama_timeout_message_francais():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("trop lent", request=request)

    client = OllamaClient(transport=httpx.MockTransport(handler))
    with pytest.raises(OllamaError, match="délai dépassé"):
        asyncio.run(client.generate_recipes([{"name": "Courgettes"}], ""))


def test_ollama_modele_absent_message_pull():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model not found"})

    client = OllamaClient(
        model="qwen3:14b", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(OllamaError, match="ollama pull qwen3:14b"):
        asyncio.run(client.generate_recipes([{"name": "Courgettes"}], ""))


def test_ollama_injoignable_message_francais():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refusé", request=request)

    client = OllamaClient(transport=httpx.MockTransport(handler))
    with pytest.raises(OllamaError, match="injoignable"):
        asyncio.run(client.generate_recipes([{"name": "Courgettes"}], ""))


class FakeClient:
    def __init__(self, recipe=None, error=None):
        self._recipe = recipe
        self._error = error
        self.calls = []

    async def generate_recipes(self, inventory, craving, *, device="TM7"):
        self.calls.append(device)
        if self._error:
            raise self._error
        return [self._recipe]


def run(generator, **kwargs):
    return asyncio.run(
        generator.generate_recipes([{"name": "Courgettes"}], "", **kwargs)
    )


def test_provider_gemini_defaut_inchange(recipe):
    gemini, ollama = FakeClient(recipe), FakeClient(recipe)
    gen = RecipeGenerator(gemini, ollama, provider="gemini")
    assert run(gen)[0] is recipe
    assert ollama.calls == []


def test_provider_ollama_seul(recipe):
    gemini, ollama = FakeClient(recipe), FakeClient(recipe)
    gen = RecipeGenerator(gemini, ollama, provider="ollama")
    assert run(gen)[0] is recipe
    assert gemini.calls == []


def test_ollama_first_repli_gemini(recipe):
    gemini = FakeClient(recipe)
    ollama = FakeClient(error=OllamaError("Ollama injoignable"))
    gen = RecipeGenerator(gemini, ollama, provider="ollama-first")
    assert run(gen)[0] is recipe
    assert len(ollama.calls) == 1 and len(gemini.calls) == 1


def test_gemini_first_repli_ollama_sur_saturation(recipe):
    gemini = FakeClient(error=GeminiError("Gemini saturé", transient=True))
    ollama = FakeClient(recipe)
    gen = RecipeGenerator(gemini, ollama, provider="gemini-first")
    assert run(gen)[0] is recipe
    assert len(ollama.calls) == 1


def test_gemini_first_pas_de_repli_sur_cle_refusee(recipe):
    gemini = FakeClient(error=GeminiError("Clé Gemini refusée"))
    ollama = FakeClient(recipe)
    gen = RecipeGenerator(gemini, ollama, provider="gemini-first")
    with pytest.raises(GenerationError, match="Clé Gemini refusée"):
        run(gen)
    assert ollama.calls == []


def test_double_echec_message_combine(recipe):
    gemini = FakeClient(error=GeminiError("Quota Gemini atteint", transient=True))
    ollama = FakeClient(error=OllamaError("Ollama injoignable"))
    gen = RecipeGenerator(gemini, ollama, provider="gemini-first")
    with pytest.raises(GenerationError, match="modèle local en échec"):
        run(gen)


def test_defaut_provider_ollama_sans_cle_gemini():
    from backend.config import Settings

    settings = Settings(
        app_password="x", session_secret="y", gemini_api_key="",
        gemini_model="gemini-flash-latest",
        cookidoo_email="a@b.fr", cookidoo_password="z",
    )
    assert settings.llm_provider == "ollama"
    assert settings.ollama_model == "qwen3:14b"
    # Sans clé Gemini, rien ne manque en mode ollama pur.
    assert settings.missing() == []
