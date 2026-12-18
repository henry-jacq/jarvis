from fastapi import APIRouter

from jarvis.engine.facade import Jarvis

router = APIRouter(prefix="/llm", tags=["LLM Providers"])


@router.get("/providers")
def get_llm_providers():
    """Configured LLM provider instances (API keys redacted) and available provider types."""
    return Jarvis.llm_providers()


@router.post("/providers/reload")
def reload_llm_providers():
    """Re-read provider configuration (keyring, environment, .env and llm_providers.json)."""
    return {"status": "reloaded", "providers": Jarvis.reload_llm_providers()}
