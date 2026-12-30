"""Server-side Gemini recipe generation with schema validation and one repair."""

from __future__ import annotations

import asyncio
import json

import httpx
from pydantic import ValidationError

from .models import DEVICE_MODES, Recipe, validate_recipe_for_device

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# JSON schema handed to Gemini (responseSchema). Mirrors backend.models.Recipe.
RESPONSE_SCHEMA: dict = {
    "type": "OBJECT",
    "properties": {
        "recipes": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING"},
                    "type": {"type": "STRING"},
                    "cookidooSearchQuery": {"type": "STRING"},
                    "description": {"type": "STRING"},
                    "totalMinutes": {"type": "INTEGER"},
                    "activeMinutes": {"type": "INTEGER"},
                    "difficulty": {"type": "STRING"},
                    "servings": {"type": "INTEGER"},
                    "fridgeUsageSummary": {"type": "STRING"},
                    "ingredients": {
                        "type": "ARRAY",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "name": {"type": "STRING"},
                                "quantity": {"type": "STRING"},
                                "inFridge": {"type": "BOOLEAN"},
                            },
                            "required": ["name", "quantity", "inFridge"],
                        },
                    },
                    "steps": {
                        "type": "ARRAY",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "instruction": {"type": "STRING"},
                                "settings": {
                                    "type": "OBJECT",
                                    "nullable": True,
                                    "properties": {
                                        "mode": {
                                            "type": "STRING",
                                            "enum": [
                                                "manual", "dough", "browning", "steaming",
                                                "turbo", "rice_cooker", "warm_up", "blend",
                                            ],
                                        },
                                        "time": {"type": "INTEGER", "nullable": True},
                                        "temperature": {"type": "STRING", "nullable": True},
                                        "speed": {"type": "STRING", "nullable": True},
                                        "reverse": {"type": "BOOLEAN", "nullable": True},
                                        "power": {"type": "STRING", "nullable": True},
                                        "pulses": {"type": "INTEGER", "nullable": True},
                                        "accessory": {"type": "STRING", "nullable": True},
                                    },
                                    "required": ["mode"],
                                },
                                "ingredientLinks": {
                                    "type": "ARRAY",
                                    "items": {
                                        "type": "OBJECT",
                                        "properties": {
                                            "text": {"type": "STRING"},
                                            "ingredient": {"type": "STRING"},
                                        },
                                        "required": ["text", "ingredient"],
                                    },
                                },
                            },
                            "required": ["instruction", "ingredientLinks"],
                        },
                    },
                    "chefTip": {"type": "STRING"},
                },
                "required": [
                    "title", "type", "cookidooSearchQuery", "description",
                    "totalMinutes", "activeMinutes", "difficulty", "servings",
                    "fridgeUsageSummary", "ingredients", "steps", "chefTip",
                ],
            },
        }
    },
    "required": ["recipes"],
}

PROMPT_TEMPLATE = """Tu es un chef expert du Thermomix {device} et de l'écosystème Cookidoo.
Inventaire disponible :
- Ingrédients PRIORITAIRES à écouler en urgence : {priority}
- Autres ingrédients disponibles : {normal}
- Envie du moment / contraintes : {craving}

Génère exactement 3 recettes variées et réalistes calibrées {device} :
- Au moins 1 de type "Style Cookidoo" avec une requête pertinente dans cookidooSearchQuery.
- Les autres de type "Création sur-mesure", optimisées anti-gaspi.

Règles strictes pour chaque recette :
- ingredients : name sans quantité, quantity séparée (ex. "200 g", "1", "2 c. à soupe").
  La ligne Cookidoo d'un ingrédient est "<quantity> <name>".
- steps : instruction en français SANS écrire les réglages dans le texte (ils sont
  dans settings), settings null pour une étape manuelle sans machine.
- ingredientLinks : CHAQUE ingrédient de la liste doit être lié à au moins une étape.
  text = les mots exacts présents dans instruction (ex. "les oignons"),
  ingredient = la ligne complète exacte "<quantity> <name>".
- Toute quantité dosée dans une étape (ex. "600 g d'eau" pour le Varoma) doit
  correspondre à un ingrédient de la liste, lié à cette étape : l'eau, le sel,
  l'huile et les autres basiques comptent comme des ingrédients à part entière,
  même s'ils ne viennent pas du frigo. N'écris jamais une quantité dans une
  étape sans l'ingrédient lié correspondant.
- settings.mode parmi {modes} UNIQUEMENT (modes du {device}).
  {device_rules}
  Limites des modes :
  manual : time en secondes (1 à 5940), temperature parmi 37,40,...,95,98,100,105,110,115,120
    ou null, speed parmi soft,0.5,...,10 (max 6 si temperature), reverse booléen.
  dough : time max 1200 s. browning : time max 1800 s, temperature 140 à 160 par 5,
    power gentle ou intense. steaming : time max 5940 s, speed max 5,
    accessory varoma, simmering_basket ou varoma_and_simmering_basket.
  turbo : time 0.5, 1 ou 2, pulses 1 à 9. warm_up : temperature 37 à 90, speed.
  blend : time 10 à 300 s, speed 6 à 8. rice_cooker : aucun autre champ.
  N'inclus que les champs du mode choisi, les autres à null.
- servings entier, activeMinutes <= totalMinutes.
Réponds uniquement en JSON valide respectant le schéma."""


DEVICE_RULES = {
    "TM7": "Tous les modes sont disponibles, rissolage jusqu'à 160 °C inclus.",
    "TM6": "Pas de mode browning (rissolage libre réservé au TM7) : pour "
           "rissoler, utilise manual à 120 °C maximum.",
    "TM31": "Réglages classiques uniquement : manual (température max "
            "120 °C, Varoma pour la vapeur), dough, turbo. Aucun mode "
            "guidé récent (steaming, rice_cooker, warm_up, blend, browning).",
}


def _response_schema(device: str) -> dict:
    import copy
    schema = copy.deepcopy(RESPONSE_SCHEMA)
    enum = schema["properties"]["recipes"]["items"]["properties"]["steps"][
        "items"]["properties"]["settings"]["properties"]["mode"]["enum"]
    allowed = DEVICE_MODES[device]
    enum[:] = [m for m in enum if m in allowed]
    return schema


class GeminiError(Exception):
    """User-facing Gemini failure (message is safe to display)."""


class GeminiClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        fallback_model: str | None = "gemini-flash-lite-latest",
        image_model: str = "gemini-2.5-flash-image",
        timeout: float = 90.0,
        transport: httpx.AsyncBaseTransport | None = None,
        retry_delays: tuple[float, ...] = (2.0,),
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._fallback_model = fallback_model
        self._image_model = image_model
        self._timeout = timeout
        self._transport = transport
        self._retry_delays = retry_delays

    async def generate_recipes(
        self, inventory: list[dict], craving: str, *,
        api_key: str | None = None, device: str = "TM7",
    ) -> list[Recipe]:
        if device not in DEVICE_MODES:
            raise GeminiError(f"Modèle Thermomix inconnu : {device}")
        # api_key: clé personnelle fournie par l'utilisateur pour cette
        # requête uniquement (jamais stockée ni journalisée côté serveur).
        effective_key = api_key or self._api_key
        own_key = api_key is not None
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
        raw = await self._call(prompt, effective_key, own_key=own_key, device=device)
        try:
            return _parse_recipes(raw, device)
        except (ValueError, ValidationError) as first_error:
            # One repair attempt, feeding the validation error back.
            repair = (
                f"{prompt}\n\nTa réponse précédente était invalide : {first_error}\n"
                "Corrige-la et réponds uniquement avec le JSON corrigé, complet."
            )
            raw = await self._call(repair, effective_key, own_key=own_key, device=device)
            try:
                return _parse_recipes(raw, device)
            except (ValueError, ValidationError):
                raise GeminiError(
                    "Gemini a produit des recettes invalides deux fois de suite. Réessaie."
                )

    async def _post(self, model: str, payload: dict, api_key: str):
        """POST generateContent avec réessais sur 5xx transitoires."""
        resp = None
        for attempt in range(len(self._retry_delays) + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout, transport=self._transport
                ) as client:
                    resp = await client.post(
                        GEMINI_ENDPOINT.format(model=model),
                        json=payload,
                        headers={"x-goog-api-key": api_key},
                    )
            except httpx.TimeoutException:
                raise GeminiError("Gemini ne répond pas (délai dépassé). Réessaie.")
            except httpx.HTTPError:
                raise GeminiError(
                    "Gemini injoignable depuis le serveur. Vérifie la connexion du serveur."
                )
            if resp.status_code not in (500, 502, 503, 504):
                break
            if attempt < len(self._retry_delays):
                await asyncio.sleep(self._retry_delays[attempt])
        return resp

    async def _call(self, prompt: str, api_key: str, *, own_key: bool = False, device: str = "TM7") -> str:
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.7,
                "responseMimeType": "application/json",
                "responseSchema": _response_schema(device),
            },
        }
        # Modèle principal d'abord ; s'il reste saturé (503 après réessais,
        # ou 429 quota), bascule sur le modèle de secours avant d'échouer.
        models = [self._model]
        if self._fallback_model and self._fallback_model != self._model:
            models.append(self._fallback_model)
        resp = None
        used_model = self._model
        for used_model in models:
            resp = await self._post(used_model, payload, api_key)
            if resp.status_code not in (429, 503):
                break
        if resp.status_code in (400, 401, 403):
            if own_key:
                raise GeminiError(
                    "Ta clé Gemini personnelle a été refusée. Vérifie-la dans "
                    "la modale de connexion (elle reste dans ton navigateur)."
                )
            raise GeminiError("Clé Gemini refusée. Vérifie le secret gemini_api_key du serveur.")
        if resp.status_code == 404:
            raise GeminiError(
                f"Modèle Gemini introuvable ({used_model}). Vérifie GEMINI_MODEL."
            )
        if resp.status_code == 429:
            raise GeminiError(
                "Quota Gemini atteint sur le modèle principal"
                + (" et le modèle de secours" if len(models) > 1 else "")
                + ". Réessaie plus tard."
            )
        if resp.status_code in (500, 502, 503, 504):
            raise GeminiError(
                "Gemini est surchargé en ce moment (HTTP "
                f"{resp.status_code}, modèle principal"
                + (" et secours essayés" if len(models) > 1 else "")
                + "). Réessaie dans une minute."
            )
        if resp.status_code >= 400:
            raise GeminiError(f"Erreur Gemini (HTTP {resp.status_code}).")
        try:
            data = resp.json()
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise GeminiError("Réponse Gemini vide ou illisible.")

    async def generate_image(
        self, title: str, ingredients: list[str], description: str = "",
        *, api_key: str | None = None,
    ) -> str:
        """Image de la recette, à la demande uniquement (jamais automatique).

        Renvoie une data URL. Le coût est celui d'une génération d'image
        Gemini sur la clé utilisée (serveur ou personnelle).
        """
        effective_key = api_key or self._api_key
        own_key = api_key is not None
        main_ingredients = ", ".join(i for i in ingredients[:8] if i.strip())
        prompt = (
            f"Photographie culinaire appétissante, lumière naturelle, vue "
            f"légèrement plongeante, plat dressé dans une assiette simple : "
            f"{title}. Ingrédients principaux : {main_ingredients}. "
            f"{description} Aucun texte, aucune personne, aucun logo."
        )
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE"]},
        }
        resp = await self._post(self._image_model, payload, effective_key)
        if resp.status_code in (400, 401, 403, 404):
            if own_key:
                raise GeminiError(
                    "Le modèle image Gemini est indisponible sur ta clé "
                    "personnelle (ou la clé a été refusée)."
                )
            raise GeminiError(
                f"Modèle image Gemini indisponible ({self._image_model}). "
                "Vérifie GEMINI_IMAGE_MODEL et les droits de la clé serveur."
            )
        if resp.status_code == 429:
            raise GeminiError("Quota Gemini image atteint. Réessaie plus tard.")
        if resp.status_code >= 400:
            raise GeminiError(
                f"Génération d'image refusée par Gemini (HTTP {resp.status_code})."
            )
        try:
            parts = resp.json()["candidates"][0]["content"]["parts"]
            for part in parts:
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    mime = inline.get("mimeType") or inline.get("mime_type") or "image/png"
                    return f"data:{mime};base64,{inline['data']}"
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            pass
        raise GeminiError("Gemini n'a pas renvoyé d'image. Réessaie.")


def _parse_recipes(raw: str, device: str = "TM7") -> list[Recipe]:
    data = json.loads(raw)
    items = data.get("recipes") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError("aucune recette dans la réponse")
    recipes = []
    for item in items:
        item = _clean_settings(item)
        recipe = Recipe.model_validate(item)
        validate_recipe_for_device(recipe, device)
        recipes.append(recipe)
    return recipes


def _clean_settings(item: dict) -> dict:
    """Drop null fields Gemini emits for settings modes that don't use them."""
    if not isinstance(item, dict):
        return item
    for step in item.get("steps", []) or []:
        if isinstance(step, dict) and isinstance(step.get("settings"), dict):
            step["settings"] = {
                k: v for k, v in step["settings"].items() if v is not None
            }
            if step["settings"].get("mode") == "manual":
                step["settings"].setdefault("reverse", False)
    return item
