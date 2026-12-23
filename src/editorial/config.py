"""Provider settings and per-machine configuration.

Precedence: saved settings -> environment variables. The API never returns the
raw key; the UI only ever sees a hint. Credentials live in
`~/.editorial/settings.json` with owner-only permissions (override the
directory with `EDITORIAL_CONFIG_DIR`).

This is not a secrets vault. For a shared machine or a production deployment,
use environment variables sourced from your secret manager; M1 in PLAN.md calls
for proper secrets handling.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Literal

from urllib.parse import urlparse, urlunparse

from pydantic import BaseModel, ConfigDict, Field

from .agents.llm import LLMConfigError, OpenAICompatibleClient

MISSING_HINT = (
    "Set the base URL, model, and API key in Settings "
    "(or export EDITORIAL_BASE_URL, EDITORIAL_MODEL, EDITORIAL_API_KEY)."
)
DEFAULT_TIMEOUT = 180.0


def config_dir() -> Path:
    override = os.environ.get("EDITORIAL_CONFIG_DIR")
    return Path(override).expanduser() if override else Path.home() / ".editorial"


def settings_path() -> Path:
    return config_dir() / "settings.json"


class DatabaseSettings(BaseModel):
    url: str = ""
    path: str = ""


class ProviderSettings(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    temperature: float = Field(default=0.2, ge=0.0, le=1.5)
    # Reasoning models spend this budget on hidden reasoning before answering.
    max_tokens: int = Field(default=8000, ge=256, le=64000)

    # -- persistence -------------------------------------------------------
    @classmethod
    def load(cls) -> "ProviderSettings":
        path = settings_path()
        if not path.exists():
            return cls()
        try:
            settings = cls.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:
            return cls()
        try:
            os.chmod(path, 0o600)  # repair a file created by hand
        except OSError:
            pass
        return settings

    def save(self) -> None:
        directory = config_dir()
        directory.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        payload = self.model_dump_json(indent=2)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".settings-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.chmod(tmp, 0o600)
            os.replace(tmp, settings_path())
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def redact_dsn(dsn: str) -> str:
    if not dsn.startswith(("postgres://", "postgresql://")):
        return dsn
    parsed = urlparse(dsn)
    if not parsed.password:
        return dsn
    user = parsed.username or ""
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    netloc = f"{user}:***@{host}{port}" if user else f"***@{host}{port}"
    return urlunparse((parsed.scheme, netloc, parsed.path, parsed.params, parsed.query, parsed.fragment))


def database_dsn() -> str:
    env = os.environ.get("EDITORIAL_DB")
    if env:
        return env
    saved = ProviderSettings.load().database
    if saved.url.strip():
        return saved.url.strip()
    if saved.path.strip():
        return saved.path.strip()
    return "editorial.db"


def database_source() -> str:
    if os.environ.get("EDITORIAL_DB"):
        return "environment"
    saved = ProviderSettings.load().database
    if saved.url.strip() or saved.path.strip():
        return "config"
    return "default"


def database_info() -> dict:
    dsn = database_dsn()
    if dsn.startswith(("postgres://", "postgresql://")):
        parsed = urlparse(dsn)
        name = (parsed.path or "/").lstrip("/") or "postgres"
    else:
        name = Path(dsn).name
    return {
        "name": name,
        "dsn": redact_dsn(dsn),
        "source": database_source(),
        "config_path": str(settings_path()),
    }


def _env(name: str, fallback: str) -> str:
    return os.environ.get(name) or os.environ.get(fallback) or ""


class ResolvedProvider(BaseModel):
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    temperature: float = 0.2
    max_tokens: int = 8000
    source: Literal["saved", "env", "mixed", "none"] = "none"
    missing: list[str] = Field(default_factory=list)

    @property
    def ready(self) -> bool:
        return not self.missing

    def masked(self) -> dict:
        """Safe to send to a browser."""
        return {
            "base_url": self.base_url,
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "api_key_set": bool(self.api_key),
            "api_key_hint": key_hint(self.api_key),
            "source": self.source,
            "missing": self.missing,
            "ready": self.ready,
        }


def key_hint(key: str) -> str:
    if not key:
        return ""
    if len(key) < 10:
        return "set"
    return "…" + key[-4:]


def resolve(settings: ProviderSettings | None = None) -> ResolvedProvider:
    saved = settings if settings is not None else ProviderSettings.load()
    env_base = _env("EDITORIAL_BASE_URL", "OPENAI_BASE_URL")
    env_model = _env("EDITORIAL_MODEL", "OPENAI_MODEL")
    env_key = _env("EDITORIAL_API_KEY", "OPENAI_API_KEY")

    base_url = saved.base_url.strip() or env_base
    model = saved.model.strip() or env_model
    api_key = saved.api_key.strip() or env_key
    temperature = saved.temperature

    saved_complete = bool(saved.base_url.strip() and saved.model.strip() and saved.api_key.strip())
    env_complete = bool(env_base and env_model and env_key)
    saved_any = bool(saved.base_url.strip() or saved.model.strip() or saved.api_key.strip())

    if saved_complete:
        source: Literal["saved", "env", "mixed", "none"] = "saved"
    elif env_complete and not saved_any:
        source = "env"
    elif base_url or model or api_key:
        source = "mixed"
    else:
        source = "none"

    missing = [
        label
        for label, value in (("base URL", base_url), ("model", model), ("API key", api_key))
        if not value
    ]
    return ResolvedProvider(
        base_url=base_url,
        model=model,
        api_key=api_key,
        temperature=temperature,
        max_tokens=saved.max_tokens,
        source=source,
        missing=missing,
    )


def build_client(
    settings: ProviderSettings | None = None, *, timeout: float = DEFAULT_TIMEOUT
) -> OpenAICompatibleClient:
    resolved = resolve(settings)
    if not resolved.ready:
        raise LLMConfigError("Missing " + ", ".join(resolved.missing) + ". " + MISSING_HINT)
    return OpenAICompatibleClient(
        base_url=resolved.base_url,
        api_key=resolved.api_key,
        default_model=resolved.model,
        timeout=timeout,
    )


def update_settings(
    *,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    clear_api_key: bool = False,
    database_url: str | None = None,
    database_path: str | None = None,
    clear_database: bool = False,
) -> ProviderSettings:
    """Apply a partial update.

    `None` means "leave unchanged". An empty string for base_url/model clears
    the saved value so the environment can take over. An empty `api_key` also
    means unchanged, because password fields submit empty when untouched.
    """
    settings = ProviderSettings.load()
    if base_url is not None:
        settings.base_url = base_url.strip()
    if model is not None:
        settings.model = model.strip()
    if api_key:
        settings.api_key = api_key.strip()
    if clear_api_key:
        settings.api_key = ""
    if temperature is not None:
        settings.temperature = temperature
    if max_tokens is not None:
        settings.max_tokens = max_tokens
    if clear_database:
        settings.database = DatabaseSettings()
    if database_url is not None and database_url.strip():
        settings.database = DatabaseSettings(url=database_url.strip())
    if database_path is not None and database_path.strip():
        settings.database = DatabaseSettings(path=database_path.strip())
    settings.save()
    return settings


def public_settings() -> dict:
    resolved = resolve()
    env_present = {
        "base_url": bool(_env("EDITORIAL_BASE_URL", "OPENAI_BASE_URL")),
        "model": bool(_env("EDITORIAL_MODEL", "OPENAI_MODEL")),
        "api_key": bool(_env("EDITORIAL_API_KEY", "OPENAI_API_KEY")),
    }
    return {
        **resolved.masked(),
        "env": env_present,
        "path": str(settings_path()),
        "database": database_info(),
        "hint": MISSING_HINT if not resolved.ready else "",
    }
