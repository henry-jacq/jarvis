"""One configuration for every part of Jarvis.

Sources, highest priority first: environment variables, the repo's `.env`
(development), `<JARVIS_HOME>/jarvis.toml` (the user's config), then the
defaults below. Secrets such as API keys are not settings: they come from
`jarvis.kernel.secrets` (OS keyring first).
"""

import os
import sys
from pathlib import Path
from typing import Dict, Optional

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict, TomlConfigSettingsSource

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENV_FILE = os.path.join(BASE_DIR, ".env")

HOME_ENV = "JARVIS_HOME"
CONFIG_FILE = "jarvis.toml"
DATABASE_FILE = "jarvis.db"


def jarvis_home() -> Path:
    """The per-user app-data folder: database, jarvis.toml, desktop settings and logs.

    `JARVIS_HOME` overrides it (tests, portable installs). Otherwise:
    Windows `%LOCALAPPDATA%\\Jarvis`, macOS `~/Library/Application Support/Jarvis`,
    elsewhere `$XDG_DATA_HOME/jarvis` (default `~/.local/share/jarvis`).
    """
    if override := os.environ.get(HOME_ENV):
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Jarvis"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Jarvis"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "jarvis"

class Settings(BaseSettings):
    PROJECT_NAME: str = "Jarvis Runtime Platform"
    VERSION: str = "0.2.0"
    API_V1_STR: str = "/api/v1"
    
    # Database: SQLite in JARVIS_HOME unless set (e.g. mysql+pymysql://user:pass@host:3306/jarvis)
    DATABASE_URL: Optional[str] = None
    
    # Models / LLM providers (see app/runtime/llm and llm_providers.example.json)
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    DEFAULT_OLLAMA_MODEL: str = "llama3.2"
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    DEFAULT_OPENAI_MODEL: Optional[str] = None
    ANTHROPIC_BASE_URL: Optional[str] = None
    DEFAULT_ANTHROPIC_MODEL: str = "claude-opus-5-5"
    GEMINI_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta"
    DEFAULT_GEMINI_MODEL: Optional[str] = None
    LLM_TIMEOUT_SECONDS: float = 60.0
    # Provider used when the requested one fails ("" = fail the execution instead).
    # Set to "mock" for offline demos; never silently fake results by default.
    LLM_FALLBACK_PROVIDER: str = ""
    # Custom provider definitions: JSON file path and/or inline JSON
    LLM_PROVIDERS_FILE: Optional[str] = "llm_providers.json"
    LLM_PROVIDERS_JSON: Optional[str] = None
    
    # Assistant (Phase 3): understands utterances and answers in the persona's voice.
    # Primary provider and model (None = the provider's default model; for Gemini without
    # DEFAULT_GEMINI_MODEL, gemini-2.5-flash), then the fallback provider ("" = none).
    ASSISTANT_PROVIDER: str = "gemini"
    ASSISTANT_MODEL: Optional[str] = None
    ASSISTANT_FALLBACK_PROVIDER: str = "ollama"
    # Monthly spend cap in rupees for the primary provider. At the cap the assistant uses the
    # fallback and says so. 0, a negative number or an empty value turns the cap off.
    ASSISTANT_MONTHLY_CAP_INR: Optional[float] = 1000.0

    # LLM prices in rupees per million tokens, by provider name or "provider:model" (the more
    # specific key wins). Usage records turn tokens into an estimated cost with this table.
    # Gemini defaults are estimates for gemini-2.5-flash (USD 0.30 in / 2.50 out at ~Rs 87):
    # check current prices and edit them in jarvis.toml ([LLM_PRICES_INR.gemini] input/output).
    # Unlisted providers (ollama, mock) cost 0.
    LLM_PRICES_INR: Dict[str, Dict[str, float]] = {
        "gemini": {"input": 26.0, "output": 218.0},
        "ollama": {"input": 0.0, "output": 0.0},
        "mock": {"input": 0.0, "output": 0.0},
    }

    # Server
    HOST: str = "127.0.0.1"  # localhost only; every client also needs the service token
    PORT: int = 8000

    # Queue & Worker Settings
    REDIS_URL: Optional[str] = None
    WORKER_CONCURRENCY: int = 4
    DEFAULT_MAX_ATTEMPTS: int = 3

    # Workflow & Execution Limits
    MAX_WORKFLOW_DEPTH: int = 3
    MAX_NODES: int = 20
    MAX_PARALLEL_BRANCHES: int = 5
    # Max node visits per workflow run (bounds conditional loops); exceeding it fails the run
    MAX_WORKFLOW_STEPS: int = 50
    # Max LLM -> tool -> LLM round trips in a single agent execution
    MAX_TOOL_ROUNDS: int = 3

    # Tool sandbox: filesystem roots built-in tools may touch (os.pathsep- or comma-separated).
    # Empty = the Jarvis project directory. A project's local `repository` path is always allowed.
    TOOL_WORKSPACE_ROOTS: Optional[str] = None

    # Queue: a CLAIMED message whose lock is older than this is assumed orphaned
    # (worker crashed) and becomes claimable again.
    QUEUE_VISIBILITY_TIMEOUT_SECONDS: int = 900

    # Memory: items below MIN_IMPORTANCE are left out of agent context;
    # decay deletes items that fall below EVICTION_THRESHOLD.
    MEMORY_MIN_IMPORTANCE: float = 0.1
    MEMORY_EVICTION_THRESHOLD: float = 0.05

    # Platform
    LOG_LEVEL: str = "INFO"
    DEFAULT_TOKEN_BUDGET: int = 4096
    DEFAULT_EXECUTION_TIMEOUT: int = 300

    model_config = SettingsConfigDict(
        env_file=(ENV_FILE, ".env"),
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        toml = TomlConfigSettingsSource(settings_cls, toml_file=jarvis_home() / CONFIG_FILE)
        return init_settings, env_settings, dotenv_settings, toml

    @field_validator("ASSISTANT_MONTHLY_CAP_INR", mode="before")
    @classmethod
    def _cap_off(cls, value: object) -> object:
        """An empty value, 0 or a negative cap means no cap."""
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if float(value) <= 0:  # type: ignore[arg-type]
            return None
        return value

    @model_validator(mode="after")
    def _default_database(self) -> "Settings":
        if not self.DATABASE_URL:
            self.DATABASE_URL = "sqlite:///" + (jarvis_home() / DATABASE_FILE).as_posix()
        return self

    @property
    def home(self) -> Path:
        return jarvis_home()


settings = Settings()
