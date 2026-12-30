"""Client Ollama local pour la génération de recettes.

Même prompt, même schéma et même validation Pydantic que Gemini
(voir backend/gemini.py) : seul le transport change. Ollama tourne en
local (conteneur du profile compose « ollama », aucun port publié),
donc aucun secret, aucun quota, mais une latence CPU à assumer.
"""

from __future__ import annotations

import httpx
from pydantic import ValidationError

from .gemini import DEVICE_RULES, PROMPT_TEMPLATE, _parse_recipes, _response_schema
from .models import DEVICE_MODES, Recipe


class OllamaError(Exception):
    """Échec Ollama affichable à l'utilisateur (message sans secret)."""


def _json_schema(device: str) -> dict:
    """Convertit le schéma Gemini (types en majuscules, nullable) en
    JSON Schema standard attendu par les structured outputs d'Ollama."""
    def convert(node):
        if isinstance(node, dict):
            out = {}
            nullable = node.get("nullable") is True
            for key, value in node.items():
                if key == "nullable":
                    continue
                if key == "type" and isinstance(value, str):
                    lowered = value.lower()
                    out[key] = [lowered, "null"] if nullable else lowered
                else:
                    out[key] = convert(value)
            return out
        if isinstance(node, list):
            return [convert(item) for item in node]
        return node

    return convert(_response_schema(device))


class OllamaClient:
    def __init__(
        self,
        base_url: str = "http://ollama:11434",
        model: str = "qwen3:14b",
        *,
        timeout: float = 600.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout
        self._transport = transport

    async def generate_recipes(
        self, inventory: list[dict], craving: str, *,
        device: str = "TM7",
    ) -> list[Recipe]:
        if device not in DEVICE_MODES:
            raise OllamaError(f"Modèle Thermomix inconnu : {device}")
        priority = [f"{i['name']} ({i.get('zone', '')})" for i in inventory if i.get("priority")]
        normal = [f"{i['name']} ({i.get('zone', '')})" for i in inventory if not i.get("priority")]
        prompt = PROMPT_TEMPLATE.format(
            device=device,
            modes=", ".join(sorted(DEVICE_MODES[device])),
            device_rules=DEVICE_RULES[device],
            priority=", ".join(priority) or "Aucun",
            normal=", ".join(normal) or "Aucun",
            craving=craving or "Aucune contrainte particulière, surprends-moi",
        )
        raw = await self._call(prompt, device)
        try:
            return _parse_recipes(raw, device)
        except (ValueError, ValidationError) as first_error:
            repair = (
                f"{prompt}\n\nTa réponse précédente était invalide : {first_error}\n"
                "Corrige-la et réponds uniquement avec le JSON corrigé, complet."
            )
            raw = await self._call(repair, device)
            try:
                return _parse_recipes(raw, device)
            except (ValueError, ValidationError):
                raise OllamaError(
                    "Le modèle local a produit des recettes invalides deux "
                    "fois de suite. Réessaie, ou bascule sur Gemini."
                )

    async def _call(self, prompt: str, device: str) -> str:
        payload = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            # qwen3 raisonne par défaut : désactivé, sinon latence CPU
            # multipliée pour un bénéfice faible sur une tâche cadrée.
            "think": False,
            "format": _json_schema(device),
            "options": {"temperature": 0.4, "num_ctx": 8192},
        }
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
                resp = await client.post(f"{self._base_url}/api/chat", json=payload)
        except httpx.TimeoutException:
            raise OllamaError(
                "Le modèle local ne répond pas (délai dépassé). "
                "Sur CPU, une génération peut prendre plusieurs minutes : "
                "réessaie ou augmente OLLAMA_TIMEOUT."
            )
        except httpx.HTTPError:
            raise OllamaError(
                "Ollama injoignable depuis le serveur. Vérifie que le "
                "conteneur ollama tourne (profile « ollama »)."
            )
        if resp.status_code == 404:
            raise OllamaError(
                f"Modèle Ollama introuvable ({self._model}). "
                f"Télécharge-le : ollama pull {self._model}"
            )
        if resp.status_code >= 400:
            raise OllamaError(f"Erreur Ollama (HTTP {resp.status_code}).")
        try:
            content = resp.json()["message"]["content"]
        except (ValueError, KeyError, TypeError):
            raise OllamaError("Réponse du modèle local vide ou illisible.")
        if not isinstance(content, str) or not content.strip():
            raise OllamaError("Réponse du modèle local vide ou illisible.")
        return content
