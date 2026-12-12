# Qwen 3.5 9B (reference model)

EchoSpeak's reference model for evaluations (`docs/engineering-prompt.md`). Ollama `qwen3.5:9b` (Q4_K_M, 9.0B,
vision, tools, thinking on/off). Settings → Models → provider **Ollama**, model `qwen3.5:9b`.

## Served window

Ollama's OpenAI endpoint ignores a per-request size, so EchoSpeak creates a variant with the window from Settings
(`echospeak/qwen3.5-9b:32k` for 32,768) on first use; that first call took 80 s, later loads 6–18 s. `ollama ps` shows
`CONTEXT 32768`. With the shared local context set to 16,384, the 16K variant is used instead.

## KV cache (measured 11 Dec 2026, same 1,748-token prompt, 600 generated tokens)

| `OLLAMA_KV_CACHE_TYPE` | GPU share | Size | Prompt | Generation |
|---|---|---|---|---|
| q8_0 (installed service) | 71% | 7.0 GB | 1,244 tok/s | 16.7 tok/s |
| q4_0 | 75% | 6.6 GB | 1,291 tok/s | 17.7 tok/s |

q4_0 is about 6% faster; q8_0 keeps the cache more precise. The installed service keeps q8_0. The service also sets
flash attention, one loaded model, one parallel slot and a 10-minute keep-alive.

Before a call to Ollama, EchoSpeak unloads the llama-server routers (Bonsai, Qwen4); before a call to either router
it asks Ollama to unload (`agent/lean/gpu_handoff.py`).
