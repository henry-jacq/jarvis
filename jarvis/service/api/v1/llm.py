from fastapi import APIRouter

from jarvis.engine.llm import list_provider_types, list_providers, reload_providers

router = APIRouter(prefix="/llm", tags=["LLM Providers"])


@router.get("/providers")
def get_llm_providers():
    """Configured LLM provider instances (API keys redacted) and available provider types."""
    return {"types": list_provider_types(), "providers": list_providers()}


@router.post("/providers/reload")
def reload_llm_providers():
    """Re-read provider configuration from env, .env and llm_providers.json."""
    reload_providers()
    return {"status": "reloaded", "providers": [p["name"] for p in list_providers()]}
