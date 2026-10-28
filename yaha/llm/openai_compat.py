# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""OpenAI-compatible chat providers.

Several vendors expose a plain OpenAI ``/chat/completions`` endpoint with a
vendor-specific host and API key. Bytedance's Volcano Ark (Doubao) and Kimi /
Moonshot are both like that, so ONE adapter serves them: the only per-vendor
facts are the key's environment variable and the default host, both held in
``_PROVIDER_SPECS`` below. A vendor added later is a table row, and any vendor
whose host differs from the default can pin it with ``- **base_url:**`` in
``Model.md`` - no code change either way.
"""

import os

import httpx
from openai import OpenAI

from .base import LLMProvider

# Same explicit request timeouts as the DeepSeek provider: the OpenAI SDK
# default read timeout is 600s, so a silently stalled stream freezes a run for
# ten minutes per attempt. With streaming the read timeout applies per socket
# read (per chunk), so a model that keeps emitting tokens never trips it while
# a dead connection fails fast enough for yaha's own retry loop to take over.
_REQUEST_TIMEOUT = httpx.Timeout(connect=10.0, read=120.0, write=60.0, pool=10.0)

# provider name -> (API-key environment variable, default base URL).
# Both spellings of each vendor are accepted so a Model.md entry may say either
# `bytedance` or `ark`, `kimi` or `moonshot`.
_PROVIDER_SPECS = {
    "bytedance": ("BD_API_KEY", "https://ark.cn-beijing.volces.com/api/v3"),
    "ark": ("BD_API_KEY", "https://ark.cn-beijing.volces.com/api/v3"),
    "kimi": ("MOONSHOT_API_KEY", "https://api.moonshot.cn/v1"),
    "moonshot": ("MOONSHOT_API_KEY", "https://api.moonshot.cn/v1"),
}

# Provider names this module can serve (kept in sync with _PROVIDER_SPECS; the
# factory in yaha/llm/__init__.py mirrors the set so it can route without
# importing the OpenAI SDK).
OPENAI_COMPAT_PROVIDERS = frozenset(_PROVIDER_SPECS)

# Conventional OpenAI host, used when an unknown provider somehow reaches here
# without a `base_url` of its own.
_FALLBACK_SPEC = ("OPENAI_API_KEY", "https://api.openai.com/v1")


class OpenAICompatProvider(LLMProvider):
    """Chat via any OpenAI-compatible endpoint (Ark/Doubao, Kimi/Moonshot)."""

    def __init__(self, model_config):
        super().__init__(model_config)
        provider = (model_config.provider or "").strip().lower()
        env_var, default_base_url = _PROVIDER_SPECS.get(provider, _FALLBACK_SPEC)
        # Remembered so the missing-key error names the variable to export.
        self.api_key_env = env_var
        self.base_url = (model_config.base_url or default_base_url).strip()
        api_key = os.environ.get(env_var)
        if api_key:
            # max_retries=0: yaha's own retry loop (with backoff and user
            # wait/break) handles failures; SDK-level retries would retry
            # timed-out requests invisibly behind the spinner.
            self.client = OpenAI(api_key=api_key, base_url=self.base_url,
                                 max_retries=0, timeout=_REQUEST_TIMEOUT)
        else:
            self.client = None

    def generate(self, messages, temperature=0.1, context_size=128000):
        if not self.client:
            return "Error: %s not set." % self.api_key_env, {}, None

        try:
            # Streaming keeps the per-chunk read timeout meaningful: reasoning
            # models (Kimi K3 thinks by default) can have a long time to first
            # token, which a non-streaming request would see as a dead socket.
            stream = self.client.chat.completions.create(
                model=self.config.model,
                messages=messages,
                temperature=temperature,
                max_tokens=self.config.max_tokens or 4096,
                stream=True,
                stream_options={"include_usage": True},
            )

            content_parts = []
            reasoning_parts = []
            usage = {}
            for chunk in stream:
                if chunk.choices:
                    delta = chunk.choices[0].delta
                    if getattr(delta, "reasoning_content", None):
                        reasoning_parts.append(delta.reasoning_content)
                    if delta.content:
                        content_parts.append(delta.content)
                if chunk.usage:
                    usage = {
                        "prompt_tokens": chunk.usage.prompt_tokens,
                        "completion_tokens": chunk.usage.completion_tokens,
                        "total_tokens": chunk.usage.total_tokens,
                    }

            content = "".join(content_parts)

            # Surface thinking the same way the DeepSeek adapter does, so the
            # TUI/compression steps treat both providers identically.
            if reasoning_parts:
                content = "<reasoning>\n%s\n</reasoning>\n\n%s" % (
                    "".join(reasoning_parts), content)

            return content, usage, None
        except Exception as e:
            return "Error calling %s: %s" % (self.config.provider, str(e)), {}, None