"""ThermoFrigo backend: static front + authenticated API (Gemini + Cookidoo).

Runs on q1 behind Tailscale Serve. Two access modes:
- server password (signed session cookie): full access, server Gemini key
  and Quentin's Cookidoo account;
- user-supplied Gemini API key (X-Gemini-Api-Key header, per request,
  never stored or logged): recipe generation only, on the user's quota.
Cookidoo endpoints always require the server session.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets as _secrets
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .config import Settings
from .cookidoo_web import CookidooWebClient, CookidooWebError
from .gemini import GeminiClient, GeminiError
from .mcp_client import CookidooMcpClient, McpError, extract_recipe_json, extract_text
from .models import Recipe, ThermomixModel, validate_recipe_for_device

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "index.html"
ASSETS = ROOT / "assets"
COOKIE_NAME = "thermofrigo_session"
GEMINI_KEY_HEADER = "x-gemini-api-key"
# Basic shape check only; Gemini itself validates the key. Never logged.
_GEMINI_KEY_RE = re.compile(r"^[A-Za-z0-9._\-]{20,200}$")

# In-memory login throttling (single user, single instance).
_login_failures: dict[str, list[float]] = {}


class LoginRequest(BaseModel):
    password: str = Field(max_length=500)


class InventoryItem(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    zone: str = Field(default="", max_length=30)
    priority: bool = False


class GenerateRequest(BaseModel):
    inventory: list[InventoryItem] = Field(default_factory=list, max_length=100)
    craving: str = Field(default="", max_length=500)
    device: ThermomixModel = "TM7"


class RecipeImageRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    ingredients: list[str] = Field(default_factory=list, max_length=30)
    description: str = Field(default="", max_length=500)


class SearchRequest(BaseModel):
    query: str = Field(default="", max_length=200)
    ingredients: list[str] = Field(default_factory=list, max_length=30)
    max_total_time: int | None = Field(default=None, ge=1, le=24 * 60)
    max_results: int = Field(default=10, ge=1, le=50)


class CreateRequest(BaseModel):
    recipe: Recipe
    device: ThermomixModel = "TM7"
    # Creation only happens on the user's explicit click in the UI, which is
    # the only place confirm=true is sent, after a recap screen.
    confirm: Literal[True]


def create_app(
    settings: Settings | None = None,
    *,
    gemini: GeminiClient | None = None,
    mcp: CookidooMcpClient | None = None,
    cookidoo_web: CookidooWebClient | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    gemini = gemini or GeminiClient(
        settings.gemini_api_key,
        settings.gemini_model,
        fallback_model=settings.gemini_fallback_model,
        image_model=settings.gemini_image_model,
    )
    mcp = mcp or CookidooMcpClient(settings.mcp_url, settings.mcp_token)
    cookidoo_web = cookidoo_web or CookidooWebClient(
        settings.cookidoo_email, settings.cookidoo_password
    )

    app = FastAPI(title="ThermoFrigo", docs_url=None, redoc_url=None, openapi_url=None)

    # -- auth helpers ------------------------------------------------------

    def _sign(payload: str) -> str:
        return hmac.new(
            settings.session_secret.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()

    def _make_session() -> str:
        issued = str(int(time.time()))
        nonce = _secrets.token_hex(8)
        payload = f"{issued}.{nonce}"
        return f"{payload}.{_sign(payload)}"

    def _valid_session(value: str | None) -> bool:
        if not value or not settings.session_secret:
            return False
        parts = value.split(".")
        if len(parts) != 3:
            return False
        issued, nonce, signature = parts
        if not hmac.compare_digest(signature, _sign(f"{issued}.{nonce}")):
            return False
        try:
            return time.time() - int(issued) <= settings.session_max_age
        except ValueError:
            return False

    def require_auth(request: Request) -> None:
        if not _valid_session(request.cookies.get(COOKIE_NAME)):
            raise HTTPException(status_code=401, detail="Connexion requise.")

    def own_gemini_key(request: Request) -> str | None:
        """None = session serveur (clé serveur) ; sinon clé personnelle.

        Lève 401 si ni session ni clé personnelle valide. La clé n'est
        jamais stockée ni journalisée.
        """
        if _valid_session(request.cookies.get(COOKIE_NAME)):
            return None
        candidate = request.headers.get(GEMINI_KEY_HEADER, "").strip()
        if not candidate:
            raise HTTPException(status_code=401, detail="Connexion requise.")
        if not _GEMINI_KEY_RE.match(candidate):
            raise HTTPException(
                status_code=401,
                detail="Clé Gemini personnelle au format invalide.",
            )
        return candidate

    # -- routes ------------------------------------------------------------

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok", "missing_secrets": settings.missing()}

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(INDEX, media_type="text/html")

    @app.get("/assets/{name}")
    async def asset(name: str) -> FileResponse:
        # Logos/icônes Cookly, publics (page de login incluse).
        # Liste blanche stricte : aucun parcours de répertoire.
        if not re.fullmatch(r"[a-z0-9-]+\.png", name):
            raise HTTPException(status_code=404, detail="Asset introuvable.")
        path = ASSETS / name
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Asset introuvable.")
        return FileResponse(
            path, media_type="image/png",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.get("/api/session")
    async def session(request: Request) -> dict:
        authenticated = _valid_session(request.cookies.get(COOKIE_NAME))
        return {
            "authenticated": authenticated,
            "mode": "server" if authenticated else None,
        }

    @app.post("/api/login")
    async def login(body: LoginRequest, request: Request) -> JSONResponse:
        client = request.client.host if request.client else "unknown"
        now = time.time()
        failures = [t for t in _login_failures.get(client, []) if now - t < 300]
        if len(failures) >= 10:
            raise HTTPException(
                status_code=429, detail="Trop de tentatives. Réessaie dans quelques minutes."
            )
        if not settings.app_password or not hmac.compare_digest(
            body.password, settings.app_password
        ):
            failures.append(now)
            _login_failures[client] = failures
            raise HTTPException(status_code=401, detail="Mot de passe incorrect.")
        _login_failures.pop(client, None)
        response = JSONResponse({"authenticated": True, "mode": "server"})
        response.set_cookie(
            COOKIE_NAME,
            _make_session(),
            max_age=settings.session_max_age,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="lax",
            path="/",
        )
        return response

    @app.post("/api/logout")
    async def logout() -> JSONResponse:
        response = JSONResponse({"authenticated": False, "mode": None})
        response.delete_cookie(COOKIE_NAME, path="/")
        return response

    @app.post("/api/generate")
    async def generate(body: GenerateRequest, request: Request) -> dict:
        # Server session -> server Gemini key. Otherwise, a user-supplied
        # Gemini key in the header generates on the user's own quota.
        own_key = own_gemini_key(request)
        if not body.inventory and not body.craving.strip():
            raise HTTPException(
                status_code=422, detail="Ajoute au moins un ingrédient ou une envie."
            )
        try:
            recipes = await gemini.generate_recipes(
                [item.model_dump() for item in body.inventory],
                body.craving.strip(),
                api_key=own_key,
                device=body.device,
            )
        except GeminiError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {
            "recipes": [
                recipe.to_front(f"rec_{uuid.uuid4().hex[:12]}_{i}", body.device)
                for i, recipe in enumerate(recipes)
            ]
        }

    @app.post("/api/recipe-image")
    async def recipe_image(body: RecipeImageRequest, request: Request) -> dict:
        # Même auth que la génération ; image uniquement sur clic explicite
        # dans l'UI (coût d'une génération d'image sur la clé utilisée).
        own_key = own_gemini_key(request)
        try:
            image = await gemini.generate_image(
                body.title.strip(),
                [i.strip()[:120] for i in body.ingredients if i.strip()],
                body.description.strip(),
                api_key=own_key,
            )
        except GeminiError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {"image": image}

    @app.post("/api/cookidoo/search")
    async def cookidoo_search(body: SearchRequest, request: Request) -> dict:
        require_auth(request)
        arguments: dict = {"max_results": body.max_results}
        if body.query.strip():
            arguments["query"] = body.query.strip()
        ingredients = [i.strip() for i in body.ingredients if i.strip()]
        if ingredients:
            arguments["ingredients"] = ", ".join(ingredients)
        if body.max_total_time:
            arguments["max_total_time"] = body.max_total_time
        try:
            result = await mcp.call_tool("search_recipes", arguments)
        except McpError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {"result": extract_text(result)}

    @app.post("/api/cookidoo/create")
    async def cookidoo_create(body: CreateRequest, request: Request) -> dict:
        require_auth(request)
        try:
            validate_recipe_for_device(body.recipe, body.device)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        warnings: list[str] = []
        try:
            # Validation des réglages par le MCP (TM6/TM7) ; l'écriture passe
            # par la session web (le PATCH complet du MCP est refusé en 400
            # par cookidoo.fr, constaté le 2026-12-27 — voir cookidoo_web.py).
            # TM31 : device inconnu du MCP, validation locale seulement.
            if body.device in ("TM6", "TM7"):
                validated = await mcp.call_tool(
                    "generate_recipe_structure",
                    body.recipe.to_cookidoo_args(body.device),
                )
                extract_recipe_json(validated)
            else:
                warnings.append(
                    "TM31 : validation MCP sautée (modèle non géré par le "
                    "MCP), réglages classiques vérifiés localement."
                )
            created = await cookidoo_web.create_recipe(body.recipe, body.device)
        except (McpError, CookidooWebError) as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        warnings.extend(created.warnings)
        result = (
            f"Recette « {created.name} » créée dans Cookidoo ({body.device}).\n"
            f"Identifiant : {created.id}\nURL : {created.url}"
        )
        if warnings:
            result += "\n" + "\n".join(warnings)
        return {"result": result}

    @app.get("/api/cookidoo/health")
    async def cookidoo_health(request: Request) -> dict:
        require_auth(request)
        return {"reachable": await mcp.health()}

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    return app


app = create_app()
