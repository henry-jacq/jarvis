import os
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENV_FILE = os.path.join(BASE_DIR, ".env")

class Settings(BaseSettings):
    PROJECT_NAME: str = "Jarvis Runtime Platform"
    VERSION: str = "0.2.0"
    API_V1_STR: str = "/api/v1"
    
    # Database
    DATABASE_URL: str = "mysql+pymysql://root:root@localhost:3306/jarvis"
    
    # Models / LLM providers (see app/runtime/llm and llm_providers.example.json)
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    DEFAULT_OLLAMA_MODEL: str = "llama3.2"
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    DEFAULT_OPENAI_MODEL: Optional[str] = None
    ANTHROPIC_API_KEY: Optional[str] = None
    ANTHROPIC_BASE_URL: Optional[str] = None
    DEFAULT_ANTHROPIC_MODEL: str = "claude-opus-5-5"
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta"
    DEFAULT_GEMINI_MODEL: Optional[str] = None
    LLM_TIMEOUT_SECONDS: float = 60.0
    # Provider used when the requested one fails ("" = fail the execution instead).
    # Set to "mock" for offline demos; never silently fake results by default.
    LLM_FALLBACK_PROVIDER: str = ""
    # Custom provider definitions: JSON file path and/or inline JSON
    LLM_PROVIDERS_FILE: Optional[str] = "llm_providers.json"
    LLM_PROVIDERS_JSON: Optional[str] = None
    
    # Server
    HOST: str = "0.0.0.0"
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


settings = Settings()
