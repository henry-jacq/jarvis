"""The owner's switch for sending saved memories to a model (Settings in the HUD; on by default)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from jarvis.engine.llm import LLMProviderError, get_provider
from jarvis.engine.settings.settings_service import SettingsService

SETTING = "assistant.send_memories"
#: Provider types that run on this machine, so nothing leaves it.
_LOCAL_TYPES = frozenset({"ollama", "mock"})


def memories_may_be_sent(db: Session, provider: str | None = None) -> bool:
    """False when the switch is off, unless `provider` runs locally."""
    if SettingsService(db).get_value(SETTING, "true") not in (False, "false", "False", "0", "no"):
        return True
    if provider is None:
        return False
    try:
        return get_provider(provider).type_name in _LOCAL_TYPES
    except LLMProviderError:
        return False
