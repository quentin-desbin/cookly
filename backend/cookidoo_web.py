"""Écriture Cookidoo maison, en session web cookie, façon éditeur cookidoo.fr.

Constat du 2026-12-27 (compte fr-FR, tests réels) : le PATCH complet sur
``/created-recipes/fr-FR/{id}`` est refusé en 400 générique par Cookidoo,
ce qui laisse des recettes vides dans « Mes créations ». L'éditeur web,
lui, enregistre par PATCH partiels, un champ à la fois, en session cookie
(``_oauth2_proxy`` + ``X-XSRF-TOKEN``) : ``{ingredients}``,
``{instructions}``, ``{tools}``, ``{totalTime, prepTime, yield}`` passent
en 200. Ce client réplique ce comportement, et assure aussi la recherche
de recettes dans la même session web : aucun service externe.
Aucun mot de passe, cookie ou jeton n'est journalisé.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field

import httpx

from .models import Recipe, RecipeStep, StepSettings

BASE_URL = "https://cookidoo.fr"
LOGIN_PAGE = f"{BASE_URL}/profile/fr-FR/login"
CIAM_LOGIN = "https://ciam.prod.cookidoo.vorwerk-digital.com/login-srv/login"
CREATED_RECIPES = f"{BASE_URL}/created-recipes/fr-FR"
SEARCH_URL = f"{BASE_URL}/search/fr-FR"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_REQUEST_ID_RE = re.compile(r'name="requestId"[^>]*value="([^"]+)"')
_REQUEST_ID_URL_RE = re.compile(r"requestId=([0-9a-fA-F-]{36})")


class CookidooWebError(Exception):
    """Erreur d'écriture Cookidoo, message français sans secret."""


@dataclass
class CreatedRecipe:
    id: str
    name: str
    url: str
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Conversion Recipe -> payloads partiels de l'éditeur
# ---------------------------------------------------------------------------


def _utf16_len(text: str) -> int:
    """Longueur en unités UTF-16 : l'unité des positions d'annotations Cookidoo."""
    return len(text.encode("utf-16-le")) // 2


def _fmt_time(seconds: float) -> str:
    if seconds < 1:
        return f"{seconds:g} sec"
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    parts = [(hours, "h"), (minutes, "min"), (secs, "sec")]
    return " ".join(f"{value} {unit}" for value, unit in parts if value)


def _speed_label(speed: str) -> str:
    return "vitesse mijotage" if speed == "soft" else f"vitesse {speed}"


_ACCESSORY_LABELS = {
    "varoma": "Varoma",
    "simmering_basket": "panier cuisson",
    "varoma_and_simmering_basket": "Varoma et panier cuisson",
}
_ACCESSORY_WIRE = {
    "varoma": "Varoma",
    "simmering_basket": "SimmeringBasket",
    "varoma_and_simmering_basket": "VaromaAndSimmeringBasket",
}


def render_settings(settings: StepSettings) -> str:
    """Réglages écrits dans le texte de l'étape, ex. « 3 min/120°C/sens inverse/vitesse 1 »."""
    mode = settings.mode
    if mode == "manual":
        parts = [_fmt_time(settings.time)]
        if settings.temperature is not None:
            parts.append(f"{settings.temperature}°C")
        if settings.reverse:
            parts.append("sens inverse")
        parts.append(_speed_label(settings.speed))
    elif mode == "dough":
        parts = ["Pétrin", _fmt_time(settings.time)]
    elif mode == "browning":
        power = "doux" if settings.power == "gentle" else "intense"
        parts = ["Rissolage", _fmt_time(settings.time), f"{settings.temperature}°C", power]
    elif mode == "steaming":
        parts = ["Cuisson vapeur", _fmt_time(settings.time), _ACCESSORY_LABELS[settings.accessory]]
        if settings.reverse:
            parts.append("sens inverse")
        parts.append(_speed_label(settings.speed))
    elif mode == "turbo":
        parts = ["Turbo", _fmt_time(settings.time)]
        if settings.pulses > 1:
            parts.append(f"{settings.pulses} fois")
    elif mode == "rice_cooker":
        parts = ["Rice cooker"]
    elif mode == "warm_up":
        parts = ["Réchauffage", f"{settings.temperature}°C", _speed_label(settings.speed)]
    else:  # blend
        parts = ["Mixage", _fmt_time(settings.time), _speed_label(settings.speed)]
    return "/".join(parts)


def _settings_annotation(settings: StepSettings, offset: int, label: str) -> dict:
    position = {"offset": offset, "length": _utf16_len(label)}
    mode = settings.mode
    if mode == "manual":
        data: dict = {"time": settings.time}
        if settings.temperature is not None:
            data["temperature"] = {"value": settings.temperature, "unit": "C"}
        data["speed"] = settings.speed
        if settings.reverse:
            data["direction"] = "CCW"
        return {"type": "TTS", "position": position, "data": data}
    if mode == "dough":
        data = {"time": settings.time}
    elif mode == "browning":
        data = {
            "time": settings.time,
            "temperature": {"value": settings.temperature, "unit": "C"},
            "power": settings.power.capitalize(),
        }
    elif mode == "steaming":
        data = {
            "time": settings.time,
            "speed": settings.speed,
            "direction": "CCW" if settings.reverse else "CW",
            "accessory": _ACCESSORY_WIRE[settings.accessory],
        }
    elif mode == "turbo":
        data = {"time": settings.time}
        if settings.pulses > 1:
            data["pulseCount"] = settings.pulses
    elif mode == "rice_cooker":
        data = {}
    elif mode == "warm_up":
        data = {
            "temperature": {"value": settings.temperature, "unit": "C"},
            "speed": settings.speed,
        }
    else:  # blend
        data = {"time": settings.time, "speed": settings.speed}
    return {"type": "MODE", "name": mode, "position": position, "data": data}


def _instruction_payload(step: RecipeStep, device: str = "TM7", *, annotate: bool = True) -> dict:
    """Étape au format éditeur : fragments liés remplacés par la ligne ingrédient
    complète (comportement vérifié sur recette réelle), réglages en libellé annoté."""
    text = step.instruction
    annotations: list[dict] = []

    # Liens ingrédients : occurrences non chevauchantes, dans l'ordre du texte.
    spans: list[tuple[int, int, str]] = []
    for link in step.ingredient_links:
        start = 0
        while True:
            index = text.find(link.text, start)
            if index < 0:
                break
            end = index + len(link.text)
            if not any(index < e and s < end for s, e, _ in spans):
                spans.append((index, end, link.ingredient))
                break
            start = index + 1
    if spans:
        rebuilt, cursor = "", 0
        for begin, end, line in sorted(spans):
            rebuilt += text[cursor:begin]
            annotations.append(
                {
                    "type": "INGREDIENT",
                    "position": {"offset": _utf16_len(rebuilt), "length": _utf16_len(line)},
                    "data": {"description": {"text": line, "annotations": []}},
                }
            )
            rebuilt += line
            cursor = end
        text = rebuilt + text[cursor:]

    if step.settings is not None:
        label = render_settings(step.settings)
        base = text.rstrip()
        separator = " " if base else ""
        offset = _utf16_len(base + separator)
        text = f"{base}{separator}{label}."
        # TM31 : pas d'annotation de réglage (pas de cuisine guidée), le
        # réglage reste écrit en texte dans l'étape.
        if annotate and device != "TM31":
            annotations.append(_settings_annotation(step.settings, offset, label))

    payload: dict = {"type": "STEP", "text": text}
    if annotations and annotate:
        payload["annotations"] = sorted(annotations, key=lambda a: a["position"]["offset"])
    return payload


def partial_payloads(recipe: Recipe, device: str = "TM7", *, annotate: bool = True) -> list[tuple[str, dict]]:
    """PATCH partiels dans l'ordre de l'éditeur ; hints en dernier, optionnel."""
    payloads: list[tuple[str, dict]] = [
        (
            "ingrédients",
            {"ingredients": [{"type": "INGREDIENT", "text": ing.line} for ing in recipe.ingredients]},
        ),
        ("étapes", {"instructions": [_instruction_payload(step, device, annotate=annotate) for step in recipe.steps]}),
        ("appareil", {"tools": [device]}),
        (
            "temps et portions",
            {
                "totalTime": recipe.total_minutes * 60,
                "prepTime": recipe.active_minutes * 60,
                "yield": {"value": recipe.servings, "unitText": "portion"},
            },
        ),
    ]
    if recipe.chef_tip.strip():
        payloads.append(("conseil du chef", {"hints": recipe.chef_tip.strip()}))
    return payloads


# ---------------------------------------------------------------------------
# Recherche : parsing tolérant de la réponse interne Cookidoo
# ---------------------------------------------------------------------------


def _search_items(data) -> list[dict] | None:
    """Liste de recettes depuis les formes de réponse connues, sinon None."""
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if not isinstance(data, dict):
        return None
    for key in ("recipes", "results", "hits", "items", "data"):
        value = data.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    embedded = data.get("_embedded")
    if isinstance(embedded, dict):
        for value in embedded.values():
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return None


def _format_search_results(data, max_total_time, max_results) -> list[str] | None:
    items = _search_items(data)
    if items is None:
        return None
    lines: list[str] = []
    for item in items:
        title = item.get("title") or item.get("name") or ""
        if not title:
            continue
        total = item.get("totalTime") or item.get("total_time") or item.get("duration")
        minutes = None
        if isinstance(total, (int, float)) and total > 0:
            minutes = int(total // 60) if total > 600 else int(total)
        if max_total_time and minutes is not None and minutes > max_total_time:
            continue
        recipe_id = item.get("id") or item.get("recipeId") or ""
        url = item.get("url") or item.get("href") or ""
        if not url and recipe_id:
            url = f"{BASE_URL}/recipes/recipe/fr-FR/{recipe_id}"
        parts = [str(title)]
        if minutes:
            parts.append(f"{minutes} min")
        if url:
            parts.append(str(url))
        lines.append(" — ".join(parts))
        if len(lines) >= max_results:
            break
    return lines


# ---------------------------------------------------------------------------
# Client session web
# ---------------------------------------------------------------------------


class CookidooWebClient:
    """Session cookie persistante en mémoire, login paresseux, un relogin sur 401/403."""

    def __init__(
        self,
        email: str,
        password: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._email = email
        self._password = password
        self._client = httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
            # Connexion directe à cookidoo.fr : ignorer les proxies de l'environnement.
            trust_env=False,
            transport=transport,
            timeout=timeout,
        )
        self._logged_in = False
        self._lock = asyncio.Lock()
        # Le brouillon fraîchement créé refuse parfois le premier PATCH
        # (400) le temps d'être prêt côté Cookidoo : réessais avec attente.
        self._retry_delays: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    def _xsrf_token(self) -> str:
        for cookie in self._client.cookies.jar:
            if cookie.name == "XSRF-TOKEN":
                return cookie.value or ""
        return ""

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-XSRF-TOKEN": self._xsrf_token(),
        }

    async def _login(self) -> None:
        if not self._email or not self._password:
            raise CookidooWebError(
                "Identifiants Cookidoo non configurés côté serveur "
                "(secrets cookidoo_email / cookidoo_password)."
            )
        try:
            page = await self._client.get(
                LOGIN_PAGE, params={"redirectAfterLogin": "/foundation/fr-FR/for-you"}
            )
            match = _REQUEST_ID_RE.search(page.text) or _REQUEST_ID_URL_RE.search(page.text)
            if match is None:
                match = _REQUEST_ID_URL_RE.search(str(page.url))
            if match is None:
                raise CookidooWebError(
                    "Connexion Cookidoo impossible : page de login illisible "
                    "(le site a peut-être changé)."
                )
            response = await self._client.post(
                CIAM_LOGIN,
                data={
                    "requestId": match.group(1),
                    "username": self._email,
                    "password": self._password,
                },
            )
        except httpx.HTTPError as exc:
            raise CookidooWebError(
                f"Connexion Cookidoo impossible : réseau injoignable ({type(exc).__name__})."
            ) from exc
        has_session = any(
            cookie.name == "_oauth2_proxy" for cookie in self._client.cookies.jar
        )
        if response.status_code >= 400 or not has_session:
            raise CookidooWebError(
                "Connexion Cookidoo refusée : vérifie l'email et le mot de passe "
                "Cookidoo configurés côté serveur."
            )
        self._logged_in = True

    async def _request(self, method: str, url: str, payload: dict | None = None, *, params: dict | None = None) -> httpx.Response:
        """Requête authentifiée ; un seul relogin + retry sur 401/403."""
        async with self._lock:
            if not self._logged_in:
                await self._login()
            try:
                response = await self._client.request(
                    method, url, json=payload, params=params, headers=self._headers()
                )
                if response.status_code in (401, 403):
                    self._logged_in = False
                    self._client.cookies.clear()
                    await self._login()
                    response = await self._client.request(
                        method, url, json=payload, params=params, headers=self._headers()
                    )
            except httpx.HTTPError as exc:
                raise CookidooWebError(
                    f"Cookidoo injoignable ({type(exc).__name__}). Réessaie dans un moment."
                ) from exc
            return response

    async def health(self) -> bool:
        """Identifiants configurés ? (aucun appel réseau : le login est paresseux)."""
        return bool(self._email and self._password)

    async def search_recipes(
        self,
        query: str = "",
        ingredients: list[str] | None = None,
        max_total_time: int | None = None,
        max_results: int = 10,
    ) -> str:
        """Recherche catalogue en session web, résultat texte pour le front.

        Endpoint interne du site Cookidoo (non documenté, peut changer) :
        GET /search/fr-FR?query=…&context=recipes. La réponse JSON est
        parsée de façon tolérante (plusieurs formes connues) ; en cas de
        forme inconnue, erreur française explicite plutôt que du vide.
        À vérifier en réel après déploiement.
        """
        terms = [query.strip()] if query.strip() else []
        terms += [i.strip() for i in (ingredients or []) if i.strip()]
        params: dict = {"context": "recipes", "limit": max_results}
        if terms:
            params["query"] = " ".join(terms)
        response = await self._request("GET", SEARCH_URL, params=params)
        if response.status_code >= 400:
            raise CookidooWebError(
                f"Recherche Cookidoo refusée (HTTP {response.status_code}). "
                "Réessaie dans un moment."
            )
        try:
            data = response.json()
        except ValueError:
            raise CookidooWebError(
                "Réponse de recherche Cookidoo illisible (le site a peut-être changé)."
            )
        lines = _format_search_results(data, max_total_time, max_results)
        if lines is None:
            raise CookidooWebError(
                "Réponse de recherche Cookidoo illisible (le site a peut-être changé)."
            )
        return "\n".join(lines) if lines else "Aucun résultat Cookidoo pour cette recherche."

    async def create_recipe(self, recipe: Recipe, device: str = "TM7") -> CreatedRecipe:
        """Crée le brouillon puis le remplit par PATCH partiels, comme l'éditeur."""
        response = await self._request("POST", CREATED_RECIPES, {"recipeName": recipe.title})
        if response.status_code >= 400:
            raise CookidooWebError(
                "Limite quotidienne de création de recettes Cookidoo atteinte "
                "(HTTP 429) : rien n'a été créé, réessaie demain."
                if response.status_code == 429
                else f"Création Cookidoo refusée (HTTP {response.status_code}) "
                "avant même le brouillon : rien n'a été créé, tu peux réessayer."
            )
        try:
            recipe_id = response.json().get("recipeId")
        except ValueError:
            recipe_id = None
        if not recipe_id:
            raise CookidooWebError(
                "Réponse Cookidoo illisible à la création : vérifie « Mes créations » "
                "avant de réessayer, pour éviter un doublon."
            )
        url = f"{CREATED_RECIPES}/{recipe_id}"
        warnings: list[str] = []
        for label, payload in partial_payloads(recipe, device):
            try:
                patched = await self._request("PATCH", url, payload)
                for delay in self._retry_delays:
                    if patched.status_code not in (400, 404, 409):
                        break
                    await asyncio.sleep(delay)
                    patched = await self._request("PATCH", url, payload)
            except CookidooWebError as exc:
                raise CookidooWebError(
                    f"{exc} Brouillon {recipe_id} créé mais remplissage interrompu "
                    f"({label}) : vérifie « Mes créations » et supprime-le avant de "
                    "réessayer, pour éviter un doublon."
                ) from exc
            if patched.status_code >= 400 and label == "étapes" and device == "TM31":
                # Hypothèse TM31 : Cookidoo peut refuser les annotations
                # ingrédients pour ce modèle. Repli texte seul, recette
                # conservée, avertissement explicite.
                plain = dict(partial_payloads(recipe, device, annotate=False))["étapes"]
                patched = await self._request("PATCH", url, plain)
                if patched.status_code < 400:
                    warnings.append(
                        "TM31 : étapes enregistrées en texte seul "
                        "(annotations refusées par Cookidoo pour ce modèle)."
                    )
                    continue
            if patched.status_code >= 400:
                if label == "conseil du chef":
                    # hints non testé en session web : ne jamais perdre la recette pour ça.
                    warnings.append(
                        "Le conseil du chef n'a pas pu être enregistré "
                        f"(HTTP {patched.status_code}) ; le reste de la recette est créé."
                    )
                    continue
                raise CookidooWebError(
                    f"Cookidoo a refusé l'enregistrement des {label} "
                    f"(HTTP {patched.status_code}). Brouillon {recipe_id} créé mais "
                    "incomplet : vérifie « Mes créations » et supprime-le avant de "
                    "réessayer, pour éviter un doublon."
                )
        return CreatedRecipe(id=recipe_id, name=recipe.title, url=url, warnings=warnings)
