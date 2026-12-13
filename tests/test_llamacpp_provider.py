# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 TAN Kun

'''The local llama.cpp provider: llama-server over the OpenAI wire protocol.

llama-server speaks plain OpenAI /v1/chat/completions, so the generic adapter
serves it - but two things were missing: the provider name was not in
_PROVIDER_SPECS (so `provider: llamacpp` fell through to the Ollama backend and
posted to localhost:11434), and the adapter demanded an API key that a stock
llama-server does not have. These tests pin both, plus a real streaming round
trip against a fake local server: no network, no GGUF, no key.
'''

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from yaha.config.models import ModelConfig, parse_model_md
from yaha.llm import OPENAI_COMPAT_PROVIDERS, create_provider
from yaha.llm.ollama import OllamaProvider
from yaha.llm.openai_compat import OpenAICompatProvider

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_MODEL_MD = os.path.join(REPO_ROOT, "yaha", "templates", "Model.md")

LOCAL_BASE_URL = "http://127.0.0.1:8080/v1"
NEWLINE = chr(10)


def _cfg(provider, model="local-model", **kwargs):
    return ModelConfig(name="m", provider=provider, model=model, **kwargs)


def _sse_body():
    '''A minimal llama-server style SSE stream: one text delta, then usage.'''
    first = {
        "id": "chatcmpl-local", "object": "chat.completion.chunk",
        "created": 0, "model": "local-model",
        "choices": [{"index": 0, "delta": {"content": "local reply"},
                     "finish_reason": None}],
    }
    last = {
        "id": "chatcmpl-local", "object": "chat.completion.chunk",
        "created": 0, "model": "local-model", "choices": [],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3,
                  "total_tokens": 10},
    }
    lines = ["data: " + json.dumps(first), "",
             "data: " + json.dumps(last), "",
             "data: [DONE]", ""]
    return (NEWLINE.join(lines) + NEWLINE).encode("utf-8")


class _RecordingHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, payload, content_type):
        self.send_response(200)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        self.server.seen.append({
            "path": self.path,
            "body": json.loads(raw.decode("utf-8") or "{}"),
            "authorization": self.headers.get("authorization"),
        })
        self._send(_sse_body(), "text/event-stream")

    def do_GET(self):
        listing = json.dumps({
            "object": "list",
            "data": [{"id": "local-model", "object": "model"}],
        })
        self._send(listing.encode("utf-8"), "application/json")


class _LocalLlamaServer(HTTPServer):
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.seen = []


@pytest.fixture()
def llama_server():
    server = _LocalLlamaServer(("127.0.0.1", 0), _RecordingHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def _base_url(server):
    return "http://127.0.0.1:%d/v1" % server.server_address[1]


def test_llamacpp_routes_to_the_compat_adapter(monkeypatch):
    monkeypatch.delenv("LLAMACPP_API_KEY", raising=False)
    for name in ("llamacpp", "llama.cpp"):
        assert name in OPENAI_COMPAT_PROVIDERS
        provider = create_provider(_cfg(name))
        assert isinstance(provider, OpenAICompatProvider)
        assert not isinstance(provider, OllamaProvider)


def test_default_host_is_the_local_llama_server(monkeypatch):
    monkeypatch.delenv("LLAMACPP_API_KEY", raising=False)
    assert OpenAICompatProvider(_cfg("llamacpp")).base_url == LOCAL_BASE_URL
    override = OpenAICompatProvider(
        _cfg("llamacpp", base_url="http://127.0.0.1:9090/v1"))
    assert override.base_url == "http://127.0.0.1:9090/v1"


def test_works_without_an_api_key(monkeypatch):
    monkeypatch.delenv("LLAMACPP_API_KEY", raising=False)
    provider = OpenAICompatProvider(_cfg("llamacpp"))
    assert provider.api_key_env == "LLAMACPP_API_KEY"
    assert provider.client is not None


def test_streams_a_reply_from_a_local_server(llama_server, monkeypatch):
    monkeypatch.delenv("LLAMACPP_API_KEY", raising=False)
    provider = OpenAICompatProvider(
        _cfg("llamacpp", base_url=_base_url(llama_server)))

    content, usage, reasoning = provider.generate(
        [{"role": "user", "content": "hi"}])

    assert content == "local reply"
    assert usage == {"prompt_tokens": 7, "completion_tokens": 3,
                     "total_tokens": 10}
    assert reasoning is None
    sent = llama_server.seen[0]
    assert sent["path"] == "/v1/chat/completions"
    assert sent["body"]["model"] == "local-model"
    assert sent["body"]["stream"] is True
    assert sent["body"]["stream_options"] == {"include_usage": True}


def test_api_key_still_honoured_when_set(llama_server, monkeypatch):
    '''A reverse proxy in front of llama-server may add its own auth.'''
    monkeypatch.setenv("LLAMACPP_API_KEY", "secret")
    provider = OpenAICompatProvider(
        _cfg("llamacpp", base_url=_base_url(llama_server)))

    provider.generate([{"role": "user", "content": "hi"}])

    assert llama_server.seen[0]["authorization"] == "Bearer secret"


def test_hosted_vendors_are_still_key_required(monkeypatch):
    '''The keyless rule must not leak to the hosted providers.'''
    for var in ("BD_API_KEY", "MOONSHOT_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    bytedance = OpenAICompatProvider(_cfg("bytedance"))

    assert bytedance.client is None
    assert bytedance.generate([{"role": "user", "content": "hi"}]) == (
        "Error: BD_API_KEY not set.", {}, None)


def test_template_defines_the_llamacpp_entry():
    models = parse_model_md(TEMPLATE_MODEL_MD)

    entry = models["llamacpp_local"]
    assert entry.provider == "llamacpp"
    assert entry.model == "local-model"
    assert entry.base_url == LOCAL_BASE_URL
    # The author-facing comment is stripped before parsing, so no prose leaks
    # into any field.
    for value in (entry.provider, entry.model, entry.base_url):
        assert "llama-server -m" not in str(value)
