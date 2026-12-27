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
    cookie_secure: bool
    session_max_age: int = 30 * 24 * 3600

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            app_password=_secret("app_password", "APP_PASSWORD"),
            session_secret=_secret("session_secret", "SESSION_SECRET"),
            gemini_api_key=_secret("gemini_api_key", "GEMINI_API_KEY"),
            gemini_model=os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip(),
            mcp_url=os.environ.get("COOKIDOO_MCP_URL", "http://cookidoo-mcp:8000/mcp").strip(),
            mcp_token=_secret("mcp_token", "COOKIDOO_MCP_TOKEN"),
            cookie_secure=os.environ.get("COOKIE_SECURE", "true").strip().lower() != "false",
        )

    def missing(self) -> list[str]:
        """Names of required secrets that are not configured (never values)."""
        required = {
            "app_password": self.app_password,
            "session_secret": self.session_secret,
            "gemini_api_key": self.gemini_api_key,
            "mcp_token": self.mcp_token,
        }
        return [name for name, value in required.items() if not value]
