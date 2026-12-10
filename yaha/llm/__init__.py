# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""LLM provider backends.

``create_provider`` is the single place a ``ModelConfig`` becomes a client: it
maps the registry's ``- **provider:**`` value onto the backend class. Imports
are lazy, so a run only pays for the SDK it actually uses and a test can patch
a backend class on its own module.
"""

# Provider names served by the generic OpenAI-compatible adapter (Bytedance
# Ark/Doubao, Kimi/Moonshot). Mirrored here - import-free on purpose - so
# routing never drags the OpenAI SDK in when another backend is selected; a
# test asserts this set matches the adapter's own table.
OPENAI_COMPAT_PROVIDERS = frozenset({"bytedance", "ark", "kimi", "moonshot",
                                       "llamacpp", "llama.cpp"})


def create_provider(model_config):
    """Return the LLMProvider instance for a ModelConfig.

    An unknown provider still falls back to the local Ollama backend, the
    long-standing behaviour for a bare local model name typed into a class.
    """
    provider = (getattr(model_config, "provider", "") or "").strip().lower()
    if provider == "gemini":
        from .gemini import GeminiProvider
        return GeminiProvider(model_config)
    if provider == "deepseek":
        from .deepseek import DeepSeekProvider
        return DeepSeekProvider(model_config)
    if provider in OPENAI_COMPAT_PROVIDERS:
        from .openai_compat import OpenAICompatProvider
        return OpenAICompatProvider(model_config)
    from .ollama import OllamaProvider
    return OllamaProvider(model_config)
