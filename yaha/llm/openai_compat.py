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
import re

from openai import OpenAI

from ._sdk_http import request_timeout
from .base import LLMProvider

# Same explicit request timeouts as the DeepSeek provider: the OpenAI SDK
# default read timeout is 600s, so a silently stalled stream freezes a run for
# ten minutes per attempt. With streaming the read timeout applies per socket
# read (per chunk), so a model that keeps emitting tokens never trips it while
# a dead connection fails fast enough for yaha's own retry loop to take over.
_REQUEST_TIMEOUT = request_timeout()

# provider name -> (API-key environment variable, default base URL).
# Both spellings of each vendor are accepted so a Model.md entry may say either
# `bytedance` or `ark`, `kimi` or `moonshot`.
_PROVIDER_SPECS = {
    "bytedance": ("BD_API_KEY", "https://ark.cn-beijing.volces.com/api/v3"),
    "ark": ("BD_API_KEY", "https://ark.cn-beijing.volces.com/api/v3"),
    "kimi": ("MOONSHOT_API_KEY", "https://api.moonshot.cn/v1"),
    "moonshot": ("MOONSHOT_API_KEY", "https://api.moonshot.cn/v1"),
    "llamacpp": ("LLAMACPP_API_KEY", "http://127.0.0.1:8080/v1"),
    "llama.cpp": ("LLAMACPP_API_KEY", "http://127.0.0.1:8080/v1"),
}

# Local servers that happily serve WITHOUT authentication. A missing key is
# NORMAL here (a stock llama-server has no auth), so the SDK gets a placeholder:
# the OpenAI SDK rejects an empty api_key, and llama-server ignores the value.
# Every hosted vendor stays key-required - see the constructor below.
_KEYLESS_PROVIDERS = frozenset({"llamacpp", "llama.cpp"})
_KEYLESS_PLACEHOLDER = "local-no-key"

# Provider names this module can serve (kept in sync with _PROVIDER_SPECS; the
# factory in yaha/llm/__init__.py mirrors the set so it can route without
# importing the OpenAI SDK).
OPENAI_COMPAT_PROVIDERS = frozenset(_PROVIDER_SPECS)

# Conventional OpenAI host, used when an unknown provider somehow reaches here
# without a `base_url` of its own.
_FALLBACK_SPEC = ("OPENAI_API_KEY", "https://api.openai.com/v1")

# Ark answers an unknown model or endpoint with HTTP 404 and this code; the
# same permanent configuration slip is what a bogus model name produces on
# any OpenAI-compatible host. Transient failures carry none of the markers.
_MODEL_NOT_FOUND_MARKERS = (
    "InvalidEndpointOrModel",
    "model_not_found",
)

# Prose fallback for an error that carries no status or code: the word "model"
# must appear shortly before "does not exist", so a wrong base_url path (whose
# own message also says "does not exist") is NOT read as a bad model id.
_MODEL_NOT_FOUND_TEXT_RE = re.compile(r"model.{0,60}does not exist", re.IGNORECASE)

# Vendor-specific spelling of a model id, quoted verbatim in the hint.
_ID_FORM_NOTES = {
    "bytedance": (
        "Ark ids are hyphenated and usually carry a date, for example "
        "doubao-seed-2-1-turbo-260628, or they are a dedicated ep-... "
        "endpoint id; a dotted version such as 2.1 never matches."),
    "kimi": (
        "Moonshot ids are plain hyphenated names such as kimi-k3 or "
        "kimi-k3.1-pro."),
}
_ID_FORM_NOTES["ark"] = _ID_FORM_NOTES["bytedance"]
_ID_FORM_NOTES["moonshot"] = _ID_FORM_NOTES["kimi"]

# Never print a whole account catalogue into the TUI.
_HINT_MODEL_LIMIT = 8


def _looks_like_model_not_found(exc):
    """True when exc says this account has no such model/endpoint."""
    if getattr(exc, "status_code", None) == 404:
        return True
    text = str(exc)
    if any(marker in text for marker in _MODEL_NOT_FOUND_MARKERS):
        return True
    return bool(_MODEL_NOT_FOUND_TEXT_RE.search(text))


def _model_family_prefix(model):
    """First two dash segments, so doubao-seed-2.1-x matches doubao-seed*."""
    parts = [part for part in str(model or "").replace(".", "-").split("-") if part]
    return "-".join(parts[:2])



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
        if not api_key and provider in _KEYLESS_PROVIDERS:
            # A local llama-server has no auth; the SDK still insists on a
            # non-empty string, and the server ignores whatever we send.
            api_key = _KEYLESS_PLACEHOLDER
        if api_key:
            # max_retries=0: yaha's own retry loop (with backoff and user
            # wait/break) handles failures; SDK-level retries would retry
            # timed-out requests invisibly behind the spinner.
            self.client = OpenAI(api_key=api_key, base_url=self.base_url,
                                 max_retries=0, timeout=_REQUEST_TIMEOUT)
        else:
            self.client = None
        # Memoised family -> candidate ids, so the agent's retries of a
        # permanent 404 do not refetch the catalogue.
        self._model_cache = {}

    def _discovered_model_ids(self):
        """Ids this API key can see, narrowed to the configured family.

        Never raises and never caches a failure: the hint's static half must
        survive a malformed listing, while a transient listing error may still
        be retried on the next attempt.
        """
        family = _model_family_prefix(self.config.model)
        if family in self._model_cache:
            return self._model_cache[family]
        ids = []
        try:
            listing = self.client.models.list()
            # A 200 with an unexpected shape (data not iterable, an id property
            # raising) must degrade to "no candidates", never to silence, so the
            # whole body lives inside this guard.
            for item in getattr(listing, "data", None) or []:
                model_id = getattr(item, "id", None)
                if model_id:
                    ids.append(str(model_id))
        except Exception:
            return []
        if family:
            narrowed = [model_id for model_id in ids if model_id.startswith(family)]
            if narrowed:
                ids = narrowed
            else:
                # A typo usually breaks the version segment too ('kimi-k9'), so
                # fall back to the vendor root and let the human pick from it.
                root = family.split("-")[0]
                ids = [model_id for model_id in ids if model_id.startswith(root)]
        self._model_cache[family] = ids
        return ids

    def _model_not_found_hint(self):
        """One paragraph of diagnosis for a model-not-found failure."""
        provider = (self.config.provider or "").strip().lower()
        parts = ["model %r is not a valid model or endpoint id on this account"
                 % str(self.config.model or "")]
        note = _ID_FORM_NOTES.get(provider)
        if note:
            parts.append(note)
        candidates = self._discovered_model_ids()
        if candidates:
            shown = candidates[:_HINT_MODEL_LIMIT]
            listing = ", ".join(shown)
            more = len(candidates) - len(shown)
            if more > 0:
                listing += " (+%d more)" % more
            parts.append("ids this key can see: " + listing)
        else:
            parts.append("list the exact id in the vendor console, or call "
                         "GET /models on this base URL to see what the key may use")
        parts.append("then put it in the model field of .yaha/Model.md")
        return "hint: " + " ".join(parts)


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
                    delta_content = getattr(delta, "content", None)
                    if delta_content:
                        content_parts.append(delta_content)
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
            message = "Error calling %s: %s" % (self.config.provider, str(e))
            # A permanent model-not-found 404 is a configuration slip, not a
            # transient outage: name the fix instead of repeating a vendor dump.
            # The "Error calling" prefix is load-bearing (agent retry + logging).
            if _looks_like_model_not_found(e):
                try:
                    message += "\n" + self._model_not_found_hint()
                except Exception:
                    pass
            return message, {}, None
