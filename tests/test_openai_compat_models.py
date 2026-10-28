# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

"""The generic OpenAI-compatible adapter: Bytedance (Volcano Ark) and Kimi.

Both vendors speak plain OpenAI `/chat/completions`, so the round added ONE
adapter plus two `Model.md` entries. These tests pin the wiring without any
network access or real keys: the registry entries parse, the provider picks the
right key env var and host, a missing key is a readable error rather than a
crash, the factory routes every provider name, and the streaming path folds
reasoning content exactly like the DeepSeek adapter does.
"""

import importlib.util
import os
from types import SimpleNamespace

import pytest

from yaha.config.models import ModelConfig, parse_model_md
from yaha.llm import OPENAI_COMPAT_PROVIDERS, create_provider
from yaha.llm.deepseek import DeepSeekProvider
from yaha.llm.ollama import OllamaProvider
from yaha.llm.openai_compat import OPENAI_COMPAT_PROVIDERS as ADAPTER_PROVIDERS
from yaha.llm.openai_compat import OpenAICompatProvider, _PROVIDER_SPECS

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_MODEL_MD = os.path.join(REPO_ROOT, "yaha", "templates", "Model.md")

ARK_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
KIMI_BASE_URL = "https://api.moonshot.cn/v1"


def _cfg(provider, model="some-model", **kwargs):
    return ModelConfig(name="m", provider=provider, model=model, **kwargs)


def _drop_keys(monkeypatch):
    for var in ("BD_API_KEY", "MOONSHOT_API_KEY"):
        monkeypatch.delenv(var, raising=False)


# --- registry: the two shipped entries -------------------------------------

def test_template_model_md_defines_both_new_models():
    models = parse_model_md(TEMPLATE_MODEL_MD)

    doubao = models["doubao_seed_turbo"]
    assert doubao.provider == "bytedance"
    assert doubao.model == "doubao-seed-2.1-turbo"
    assert doubao.base_url == ARK_BASE_URL

    kimi = models["kimi_k3"]
    assert kimi.provider == "kimi"
    assert kimi.model == "kimi-k3"
    assert kimi.base_url == KIMI_BASE_URL


def test_factory_set_and_adapter_table_agree():
    # Two mirrors of the same list (the factory keeps one import-free so it can
    # route without loading the OpenAI SDK); they must not drift apart.
    assert set(ADAPTER_PROVIDERS) == set(OPENAI_COMPAT_PROVIDERS)
    assert set(_PROVIDER_SPECS) == set(OPENAI_COMPAT_PROVIDERS)


# --- key + host resolution -------------------------------------------------

@pytest.mark.parametrize("provider,env_var", [
    ("bytedance", "BD_API_KEY"),
    ("ark", "BD_API_KEY"),
    ("kimi", "MOONSHOT_API_KEY"),
    ("moonshot", "MOONSHOT_API_KEY"),
])
def test_provider_uses_its_own_key_variable(monkeypatch, provider, env_var):
    _drop_keys(monkeypatch)
    monkeypatch.setenv(env_var, "test-key")

    prov = OpenAICompatProvider(_cfg(provider))

    assert prov.api_key_env == env_var
    assert prov.client is not None
    assert str(prov.client.base_url).rstrip("/") == str(prov.base_url).rstrip("/")


def test_bytedance_and_kimi_default_hosts(monkeypatch):
    _drop_keys(monkeypatch)
    monkeypatch.setenv("BD_API_KEY", "k")
    monkeypatch.setenv("MOONSHOT_API_KEY", "k")

    assert OpenAICompatProvider(_cfg("bytedance")).base_url == ARK_BASE_URL
    assert OpenAICompatProvider(_cfg("kimi")).base_url == KIMI_BASE_URL


def test_registry_base_url_overrides_the_vendor_default(monkeypatch):
    _drop_keys(monkeypatch)
    monkeypatch.setenv("MOONSHOT_API_KEY", "k")

    prov = OpenAICompatProvider(_cfg("kimi", base_url="https://api.moonshot.ai/v1"))

    assert prov.base_url == "https://api.moonshot.ai/v1"
    assert str(prov.client.base_url).rstrip("/") == "https://api.moonshot.ai/v1"


def test_missing_key_reports_the_variable_instead_of_crashing(monkeypatch):
    _drop_keys(monkeypatch)

    bytedance = OpenAICompatProvider(_cfg("bytedance"))
    assert bytedance.client is None
    assert bytedance.generate([{"role": "user", "content": "hi"}]) == (
        "Error: BD_API_KEY not set.", {}, None)

    kimi = OpenAICompatProvider(_cfg("kimi"))
    assert kimi.client is None
    assert kimi.generate([{"role": "user", "content": "hi"}]) == (
        "Error: MOONSHOT_API_KEY not set.", {}, None)


# --- streaming behaviour ---------------------------------------------------

def _chunk(content=None, reasoning=None, usage=None):
    choices = []
    if content is not None or reasoning is not None:
        choices = [SimpleNamespace(
            delta=SimpleNamespace(content=content, reasoning_content=reasoning))]
    return SimpleNamespace(choices=choices, usage=usage)


def test_generate_streams_content_and_folds_reasoning(monkeypatch):
    open_tag = "<reasoning>"
    close_tag = "</reasoning>"
    _drop_keys(monkeypatch)
    monkeypatch.setenv("MOONSHOT_API_KEY", "k")
    prov = OpenAICompatProvider(_cfg("kimi", model="kimi-k3", max_tokens="8192"))

    seen = {}

    def fake_create(**kwargs):
        seen.update(kwargs)
        return iter([
            _chunk(reasoning="thinking..."),
            _chunk(content="hel"),
            _chunk(content="lo"),
            _chunk(usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2,
                                         total_tokens=7)),
        ])

    prov.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))

    content, usage, grounding = prov.generate([{"role": "user", "content": "hi"}])

    assert seen["model"] == "kimi-k3"
    assert seen["stream"] is True
    assert seen["stream_options"] == {"include_usage": True}
    assert seen["max_tokens"] == 8192
    # The provider wraps thinking the way the DeepSeek adapter does; assert
    # the structure rather than spelling the tag literals (they are easy to
    # mangle through shell heredocs).
    assert content.startswith(open_tag)
    assert open_tag in content and close_tag in content
    assert "thinking..." in content and content.endswith("hello")
    assert content.index("thinking...") < content.index("hello")
    assert usage == {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}
    assert grounding is None


def test_generate_wraps_api_errors(monkeypatch):
    _drop_keys(monkeypatch)
    monkeypatch.setenv("BD_API_KEY", "k")
    prov = OpenAICompatProvider(_cfg("bytedance"))

    def boom(**kwargs):
        raise RuntimeError("upstream 500")

    prov.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=boom)))

    content, usage, grounding = prov.generate([{"role": "user", "content": "hi"}])

    assert content.startswith("Error calling bytedance:")
    assert "upstream 500" in content
    assert usage == {}
    assert grounding is None


# --- factory routing -------------------------------------------------------

@pytest.mark.parametrize("provider", ["bytedance", "ark", "kimi", "moonshot"])
def test_factory_builds_the_compat_adapter(monkeypatch, provider):
    _drop_keys(monkeypatch)
    prov = create_provider(_cfg(provider))
    assert isinstance(prov, OpenAICompatProvider)
    assert not isinstance(prov, OllamaProvider)


def test_factory_keeps_the_existing_backends():
    assert isinstance(create_provider(_cfg("deepseek")), DeepSeekProvider)
    assert isinstance(create_provider(_cfg("ollama")), OllamaProvider)
    # Unknown providers keep falling back to the local Ollama backend.
    assert isinstance(create_provider(_cfg("nonsense-provider")), OllamaProvider)


def test_factory_is_case_insensitive(monkeypatch):
    _drop_keys(monkeypatch)
    assert isinstance(create_provider(_cfg("Kimi")), OpenAICompatProvider)
    assert isinstance(create_provider(_cfg(" BYTEDANCE ")), OpenAICompatProvider)


@pytest.mark.skipif(importlib.util.find_spec("google.genai") is None,
                    reason="google-genai is not installed")
def test_factory_still_builds_gemini():
    from yaha.llm.gemini import GeminiProvider

    assert isinstance(create_provider(_cfg("gemini")), GeminiProvider)