"""The owner's switch for sending saved memories to a model (Settings in the HUD; on by default)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from jarvis.engine.llm import LLMProviderError, get_provider
from jarvis.engine.settings.settings_service import SettingsService

SETTING = "assistant.send_memories"
#: The only stored values that mean on, whatever the setting's data type. The HUD's switch reads
#: it the same way, so it can't say Off while memories are still sent.
_ON = frozenset({"true", "1", "yes"})
#: Provider types that run on this machine, so nothing leaves it.
_LOCAL_TYPES = frozenset({"ollama", "mock"})


def memories_may_be_sent(db: Session, provider: str | None = None) -> bool:
    """False when the switch is off, unless `provider` runs locally."""
    saved = SettingsService(db).get_setting(SETTING)
    if saved is None or saved.value.strip().lower() in _ON:
        return True
    if provider is None:
        return False
    try:
        return get_provider(provider).type_name in _LOCAL_TYPES
    except LLMProviderError:
        return False
