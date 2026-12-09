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
    # Hyphenated, never the dotted marketing spelling: Ark 404s on dots even
    # when the model is activated (round ark-not-found-hint).
    # The verified id: Ark build 2026-06-28 of doubao-seed-2.1-turbo.
    assert doubao.model == "doubao-seed-2-1-turbo-260628"
    assert "." not in doubao.model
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

# --- model-not-found diagnosis (round ark-not-found-hint) --------------------

def _not_found_error(model):
    """Mirror the payload Ark returns for an unknown model or endpoint id."""
    exc = RuntimeError(
        "Error code: 404 - {'error': {'code': 'InvalidEndpointOrModel.NotFound', "
        "'message': 'The model or endpoint %s does not exist.'}}" % model)
    exc.status_code = 404
    return exc


class _Models:
    """Stub for client.models: records calls, optionally raises."""

    def __init__(self, ids=(), explode=False):
        self.ids = list(ids)
        self.explode = explode
        self.calls = 0

    def list(self):
        self.calls += 1
        if self.explode:
            raise RuntimeError("models endpoint unavailable")
        return SimpleNamespace(data=[SimpleNamespace(id=mid) for mid in self.ids])


def _client(create, models=None):
    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
        models=models if models is not None else _Models(),
    )


def _failing_provider(monkeypatch, provider, model, models):
    env = "BD_API_KEY" if provider in ("bytedance", "ark") else "MOONSHOT_API_KEY"
    _drop_keys(monkeypatch)
    monkeypatch.setenv(env, "k")
    prov = OpenAICompatProvider(_cfg(provider, model=model))

    def create(**kwargs):
        raise _not_found_error(model)

    prov.client = _client(create, models)
    return prov


def test_model_not_found_lists_the_ids_the_key_can_see(monkeypatch):
    models = _Models(["doubao-seed-2-1-turbo-260628", "kimi-k3", "deepseek-chat"])
    prov = _failing_provider(monkeypatch, "bytedance", "doubao-seed-2.1-turbo", models)

    content, usage, grounding = prov.generate([{"role": "user", "content": "hi"}])

    assert content.startswith("Error calling bytedance:")
    assert "InvalidEndpointOrModel.NotFound" in content
    assert "doubao-seed-2.1-turbo" in content
    # The real candidate is offered, unrelated families are filtered out.
    assert "doubao-seed-2-1-turbo-260628" in content
    assert "deepseek-chat" not in content
    assert "ep-" in content
    assert "Model.md" in content
    assert models.calls == 1
    assert usage == {}
    assert grounding is None


def test_model_not_found_without_discovery_still_explains(monkeypatch):
    models = _Models(explode=True)
    prov = _failing_provider(monkeypatch, "bytedance", "doubao-seed-2.1-turbo", models)

    content, _, _ = prov.generate([{"role": "user", "content": "hi"}])

    # Discovery failed, but the guidance and the id-form note survive.
    assert content.startswith("Error calling bytedance:")
    assert "doubao-seed-2-1-turbo-260628" in content
    assert "ep-" in content
    assert "Model.md" in content
    assert models.calls == 1


def test_model_not_found_for_kimi(monkeypatch):
    models = _Models(["kimi-k3", "kimi-k3.1-pro", "deepseek-chat"])
    # A typo'd version segment must still surface the vendor's family.
    prov = _failing_provider(monkeypatch, "kimi", "kimi-k9", models)

    content, _, _ = prov.generate([{"role": "user", "content": "hi"}])

    assert content.startswith("Error calling kimi:")
    assert "kimi-k3" in content
    assert "deepseek-chat" not in content
    assert models.calls == 1


def test_plain_errors_do_not_trigger_discovery(monkeypatch):
    _drop_keys(monkeypatch)
    monkeypatch.setenv("BD_API_KEY", "k")
    prov = OpenAICompatProvider(_cfg("bytedance"))
    models = _Models(["should-not-be-listed"])

    def boom(**kwargs):
        raise RuntimeError("upstream 500")

    prov.client = _client(boom, models)
    content, usage, _ = prov.generate([{"role": "user", "content": "hi"}])

    # Transient failures stay a single line and cost no extra API call.
    assert content == "Error calling bytedance: upstream 500"
    assert models.calls == 0
    assert usage == {}


def test_stream_delta_without_content_attribute_is_safe(monkeypatch):
    _drop_keys(monkeypatch)
    monkeypatch.setenv("MOONSHOT_API_KEY", "k")
    prov = OpenAICompatProvider(_cfg("kimi", model="kimi-k3"))

    def fake_create(**kwargs):
        return iter([
            SimpleNamespace(choices=[SimpleNamespace(
                delta=SimpleNamespace(reasoning_content="thinking"))], usage=None),
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace())],
                            usage=None),
        ])

    prov.client = _client(fake_create)
    content, _, _ = prov.generate([{"role": "user", "content": "hi"}])

    assert not content.startswith("Error calling")
    assert "thinking" in content


def test_new_source_files_end_with_a_newline():
    for relative in ("yaha/llm/openai_compat.py", "tests/test_openai_compat_models.py"):
        with open(os.path.join(REPO_ROOT, relative), "rb") as handle:
            assert handle.read().endswith(b"\n"), relative


# --- hint robustness (round ark-default-id-and-hardening) -------------------

class _BadItem:
    """An item whose id property raises, like an odd /models payload."""

    @property
    def id(self):
        raise RuntimeError("id exploded")


def test_malformed_listing_still_returns_the_static_hint(monkeypatch):
    # data is not iterable at all: the discovery half must degrade quietly and
    # the network-free diagnosis must still reach the user.
    class _OddModels:
        def __init__(self):
            self.calls = 0

        def list(self):
            self.calls += 1
            return SimpleNamespace(data=5)

    models = _OddModels()
    prov = _failing_provider(monkeypatch, "bytedance", "doubao-seed-2.1-turbo", models)

    content, _, _ = prov.generate([{"role": "user", "content": "hi"}])

    assert content.startswith("Error calling bytedance:")
    assert "doubao-seed-2.1-turbo" in content
    assert "260628" in content
    assert "ep-" in content
    assert "Model.md" in content
    assert "ids this key can see" not in content


def test_item_id_property_raising_does_not_silence_the_hint(monkeypatch):
    class _OneItem:
        def list(self):
            return SimpleNamespace(data=[_BadItem()])

    prov = _failing_provider(monkeypatch, "bytedance", "doubao-seed-2.1-turbo", _OneItem())

    content, _, _ = prov.generate([{"role": "user", "content": "hi"}])

    assert "doubao-seed-2.1-turbo" in content
    assert "Model.md" in content


def test_discovery_is_memoised_across_retries(monkeypatch):
    models = _Models(["doubao-seed-2-1-turbo-260628"])
    prov = _failing_provider(monkeypatch, "bytedance", "doubao-seed-2.1-turbo", models)

    prov.generate([{"role": "user", "content": "hi"}])
    prov.generate([{"role": "user", "content": "hi"}])

    # Two failed calls, one catalogue fetch.
    assert models.calls == 1


def test_listing_failure_is_not_cached(monkeypatch):
    class _FlakyModels:
        def __init__(self):
            self.calls = 0

        def list(self):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("transient")
            return SimpleNamespace(
                data=[SimpleNamespace(id="doubao-seed-2-1-turbo-260628")])

    models = _FlakyModels()
    prov = _failing_provider(monkeypatch, "bytedance", "doubao-seed-2.1-turbo", models)

    first, _, _ = prov.generate([{"role": "user", "content": "hi"}])
    second, _, _ = prov.generate([{"role": "user", "content": "hi"}])

    assert "ids this key can see" not in first
    assert "doubao-seed-2-1-turbo-260628" in second
    assert models.calls == 2


def test_marker_tightness_ignores_unrelated_does_not_exist():
    from yaha.llm.openai_compat import _looks_like_model_not_found

    # A wrong base_url path also says "does not exist" - it is not a bad model.
    assert not _looks_like_model_not_found(RuntimeError("upstream 500"))
    assert not _looks_like_model_not_found(
        RuntimeError("path /api/v3x does not exist"))
    # The live Ark wording still matches (a model word near the phrase).
    assert _looks_like_model_not_found(
        RuntimeError("The model or endpoint doubao-seed-2.1-turbo does not exist."))
    # Structured signals win regardless of wording.
    not_found = RuntimeError("nope")
    not_found.status_code = 404
    assert _looks_like_model_not_found(not_found)


def test_unrelated_error_makes_no_discovery_call(monkeypatch):
    _drop_keys(monkeypatch)
    monkeypatch.setenv("BD_API_KEY", "k")
    prov = OpenAICompatProvider(_cfg("bytedance"))
    models = _Models(["should-not-be-listed"])

    def wrong_path(**kwargs):
        raise RuntimeError("path /api/v3x does not exist")

    prov.client = _client(wrong_path, models)
    content, _, _ = prov.generate([{"role": "user", "content": "hi"}])

    assert models.calls == 0
    assert "hint:" not in content
