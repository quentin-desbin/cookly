"""ThermoFrigo backend: static front + authenticated API (Gemini + Cookidoo).

Runs on q1 behind Tailscale Serve. The tailnet is the first barrier; a single
personal password (signed session cookie) protects every /api/* route.
"""

from __future__ import annotations

import hashlib
import hmac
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
from .models import Recipe

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "index.html"
COOKIE_NAME = "thermofrigo_session"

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


class SearchRequest(BaseModel):
    query: str = Field(default="", max_length=200)
    ingredients: list[str] = Field(default_factory=list, max_length=30)
    max_total_time: int | None = Field(default=None, ge=1, le=24 * 60)
    max_results: int = Field(default=10, ge=1, le=50)


class CreateRequest(BaseModel):
    recipe: Recipe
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
    gemini = gemini or GeminiClient(settings.gemini_api_key, settings.gemini_model)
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

    # -- routes ------------------------------------------------------------

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok", "missing_secrets": settings.missing()}

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(INDEX, media_type="text/html")

    @app.get("/api/session")
    async def session(request: Request) -> dict:
        return {"authenticated": _valid_session(request.cookies.get(COOKIE_NAME))}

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
        response = JSONResponse({"authenticated": True})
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
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(COOKIE_NAME, path="/")
        return response

    @app.post("/api/generate")
    async def generate(body: GenerateRequest, request: Request) -> dict:
        require_auth(request)
        if not body.inventory and not body.craving.strip():
            raise HTTPException(
                status_code=422, detail="Ajoute au moins un ingrédient ou une envie."
            )
        try:
            recipes = await gemini.generate_recipes(
                [item.model_dump() for item in body.inventory], body.craving.strip()
            )
        except GeminiError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {
            "recipes": [
                recipe.to_front(f"rec_{uuid.uuid4().hex[:12]}_{i}")
                for i, recipe in enumerate(recipes)
            ]
        }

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
            # Validation des réglages TM7 par le MCP ; l'écriture, elle, passe
            # par la session web (le PATCH complet du MCP est refusé en 400
            # par cookidoo.fr, constaté le 2026-12-27 — voir cookidoo_web.py).
            validated = await mcp.call_tool(
                "generate_recipe_structure", body.recipe.to_cookidoo_args()
            )
            extract_recipe_json(validated)
            created = await cookidoo_web.create_recipe(body.recipe)
        except (McpError, CookidooWebError) as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        result = (
            f"Recette « {created.name} » créée dans Cookidoo (TM7).\n"
            f"Identifiant : {created.id}\nURL : {created.url}"
        )
        if created.warnings:
            result += "\n" + "\n".join(created.warnings)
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
