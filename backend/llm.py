"""Sélection du fournisseur de génération de recettes.

LLM_PROVIDER :
- ollama (défaut) : modèle local seul, aucun quota.
- gemini : Gemini seul (clé serveur).
- ollama-first : local d'abord, repli Gemini si échec/timeout.
- gemini-first : Gemini d'abord, repli local si saturation/quota/délai.

Gemini est optionnel et côté serveur uniquement (clé du serveur).
L'image de recette reste Gemini uniquement (voir app.py).
"""

from __future__ import annotations

from .gemini import GeminiClient, GeminiError
from .models import Recipe
from .ollama import OllamaClient, OllamaError

PROVIDERS = ("gemini", "ollama", "ollama-first", "gemini-first")


class GenerationError(Exception):
    """Échec de génération affichable, quel que soit le fournisseur."""


class RecipeGenerator:
    def __init__(
        self,
        gemini: GeminiClient,
        ollama: OllamaClient | None = None,
        provider: str = "ollama",
    ) -> None:
        self._gemini = gemini
        self._ollama = ollama
        self._provider = provider if provider in PROVIDERS else "ollama"

    async def generate_recipes(
        self, inventory: list[dict], craving: str, *,
        device: str = "TM7",
    ) -> list[Recipe]:
        if self._provider == "gemini" or self._ollama is None:
            try:
                return await self._gemini.generate_recipes(
                    inventory, craving, device=device
                )
            except GeminiError as exc:
                raise GenerationError(str(exc)) from exc

        if self._provider == "ollama":
            try:
                return await self._ollama.generate_recipes(
                    inventory, craving, device=device
                )
            except OllamaError as exc:
                raise GenerationError(str(exc)) from exc

        if self._provider == "ollama-first":
            try:
                return await self._ollama.generate_recipes(
                    inventory, craving, device=device
                )
            except OllamaError:
                pass  # repli Gemini ci-dessous
            try:
                return await self._gemini.generate_recipes(
                    inventory, craving, device=device
                )
            except GeminiError as exc:
                raise GenerationError(
                    f"Modèle local en échec, et Gemini aussi : {exc}"
                ) from exc

        # gemini-first : repli local uniquement sur saturation/quota/délai,
        # pas sur clé refusée ou modèle introuvable (erreur de config).
        try:
            return await self._gemini.generate_recipes(
                inventory, craving, device=device
            )
        except GeminiError as gemini_exc:
            if not gemini_exc.transient:
                raise GenerationError(str(gemini_exc)) from gemini_exc
            try:
                return await self._ollama.generate_recipes(
                    inventory, craving, device=device
                )
            except OllamaError as ollama_exc:
                raise GenerationError(
                    f"Gemini saturé, et modèle local en échec : {ollama_exc}"
                ) from ollama_exc
