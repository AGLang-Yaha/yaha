## ollama_default
- **provider:** ollama
- **model:** gemma4:e4b
- **context_size:** 128000

## gemini_default
- **provider:** gemini
- **model:** gemini-3-flash-preview
- **context_size:** 1000000

## gemini_search
- **provider:** gemini
- **model:** web-search
- **context_size:** 1000000

## deepseek_chat
- **provider:** deepseek
- **model:** deepseek-chat
- **max_tokens:** 8192
- **context_size:** 128000

## deepseek_reasoner
- **provider:** deepseek
- **model:** deepseek-reasoner
- **max_tokens:** 8192
- **context_size:** 128000

## deepseek_v4_flash
- **provider:** deepseek
- **model:** deepseek-v4-flash
- **max_tokens:** 8192
- **context_size:** 512000

## deepseek_v4_pro
- **provider:** deepseek
- **model:** deepseek-v4-pro
- **max_tokens:** 8192
- **context_size:** 512000

## DefaultModel
- **provider:** deepseek
- **model:** deepseek-flash
- **max_tokens:** 8192
- **context_size:** 512000

## doubao_seed_turbo
<!--comment-->
Ark model ids are hyphenated AND dated (the id below is the 2026-06-28 build of
doubao-seed-2.1-turbo), or they are a dedicated `ep-...` inference-endpoint id;
a dotted version such as `2.1` never matches. Copy the exact id from the Ark
console. An existing workspace must edit its own `.yaha/Model.md` by hand -
`--init` only seeds new workspaces.
<!--endcomment-->
- **provider:** bytedance
- **model:** doubao-seed-2-1-turbo-260628
- **base_url:** https://ark.cn-beijing.volces.com/api/v3
- **max_tokens:** 8192
- **context_size:** 256000

## kimi_k3
- **provider:** kimi
- **model:** kimi-k3
- **base_url:** https://api.moonshot.cn/v1
- **max_tokens:** 8192
- **context_size:** 1000000

## llamacpp_local
<!--comment-->
A model served locally by llama.cpp's own HTTP server. Start it first:

    llama-server -m /path/to/your-model.gguf

It listens on 127.0.0.1:8080 by default (add `--host 0.0.0.0` if yaha runs in a
container or on another machine) and needs NO API key - `LLAMACPP_API_KEY` is
only for a reverse proxy that adds its own auth. The `model:` value must match
what the server reports - check `curl http://127.0.0.1:8080/v1/models` - or the
`--alias` you launched it with; a `.gguf` file path is usually NOT the id. The
context window is whatever the server was started with (`-c`), so
`context_size:` here is only a display hint for yaha.
<!--endcomment-->
- **provider:** llamacpp
- **model:** local-model
- **base_url:** http://127.0.0.1:8080/v1
- **max_tokens:** 4096
- **context_size:** 32768
