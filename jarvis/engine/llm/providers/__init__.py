"""Built-in provider types. Importing this package registers them."""
from jarvis.engine.llm.providers.mock import MockProvider
from jarvis.engine.llm.providers.ollama import OllamaProvider
from jarvis.engine.llm.providers.openai_compat import OpenAICompatibleProvider
from jarvis.engine.llm.providers.anthropic_provider import AnthropicProvider
from jarvis.engine.llm.providers.gemini import GeminiProvider

__all__ = ["MockProvider", "OllamaProvider", "OpenAICompatibleProvider", "AnthropicProvider", "GeminiProvider"]
