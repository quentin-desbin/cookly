"""Configuration and secret loading.

Production secrets live outside the repo on q1 and are mounted by Docker
Compose under /run/secrets/<name>. Environment variables are only a fallback
for local development and tests.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

SECRETS_DIR = Path(os.environ.get("SECRETS_DIR", "/run/secrets"))


def _secret(name: str, env_name: str) -> str:
    path = SECRETS_DIR / name
    try:
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    except OSError:
        pass
    return os.environ.get(env_name, "").strip()


@dataclass(frozen=True)
class Settings:
    app_password: str
    session_secret: str
    gemini_api_key: str
    gemini_model: str
    mcp_url: str
    mcp_token: str
    cookie_secure: bool = True
    # Écriture Cookidoo en session web (voir backend/cookidoo_web.py).
    cookidoo_email: str = ""
    cookidoo_password: str = ""
    session_max_age: int = 30 * 24 * 3600
    # Repli si le modèle principal est saturé (503/429) ; image à la demande.
    gemini_fallback_model: str = "gemini-flash-lite-latest"
    gemini_image_model: str = "gemini-2.5-flash-image"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            app_password=_secret("app_password", "APP_PASSWORD"),
            session_secret=_secret("session_secret", "SESSION_SECRET"),
            gemini_api_key=_secret("gemini_api_key", "GEMINI_API_KEY"),
            gemini_model=os.environ.get("GEMINI_MODEL", "gemini-flash-latest").strip(),
            gemini_fallback_model=os.environ.get(
                "GEMINI_FALLBACK_MODEL", "gemini-flash-lite-latest"
            ).strip(),
            gemini_image_model=os.environ.get(
                "GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image"
            ).strip(),
            mcp_url=os.environ.get("COOKIDOO_MCP_URL", "http://cookidoo-mcp:8000/mcp").strip(),
            mcp_token=_secret("mcp_token", "COOKIDOO_MCP_TOKEN"),
            cookie_secure=os.environ.get("COOKIE_SECURE", "true").strip().lower() != "false",
            cookidoo_email=_secret("cookidoo_email", "COOKIDOO_EMAIL"),
            cookidoo_password=_secret("cookidoo_password", "COOKIDOO_PASSWORD"),
        )

    def missing(self) -> list[str]:
        """Names of required secrets that are not configured (never values)."""
        required = {
            "app_password": self.app_password,
            "session_secret": self.session_secret,
            "gemini_api_key": self.gemini_api_key,
            "mcp_token": self.mcp_token,
            "cookidoo_email": self.cookidoo_email,
            "cookidoo_password": self.cookidoo_password,
        }
        return [name for name, value in required.items() if not value]
