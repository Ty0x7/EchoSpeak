# Ternary Bonsai 2.5 27B as EchoSpeak's local model (8 GB GPU)

Validated on an RTX 3060 Ti 8 GB with 16 GB RAM, 26–27 Nov 2026. Evidence and scores:
[bonsai-vs-qwen-2026-11.md](../research/bonsai-vs-qwen-2026-11.md) (#240).

## Why it needs its own server

Bonsai's `PTQ1_0` weights need the Prism ML llama.cpp fork; Ollama's bundled llama.cpp can't load them (and the stock
`Q2_0` file is 1.7 GB larger, which doesn't fit beside a desktop at 32K). EchoSpeak talks to it as an
OpenAI-compatible server (Settings → Models → provider **LocalAI**). The `llama.cpp` provider in Settings is the
in-process binding and is not used.

## Files (`~/models/bonsai`, hashes in `MANIFEST.md`)

| File | Source |
|---|---|
| `gguf/Ternary-Bonsai-2.5-27B-PTQ1_0.gguf` | huggingface.co/prism-ml/Ternary-Bonsai-2.5-27B-GGUF |
| `gguf/Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf` | same repository (vision) |
| `gguf/Ternary-Bonsai-2.5-27B-PTQ1_0-kv-bias.gguf` | built locally with the fork's `llama-kv-mean-center` on the Bonsai-demo calibration text |
| `runtime/prism-b12232-cuda12.4/` | github.com/PrismML-Eng/llama.cpp release `prism-b12232-f702476`, linux CUDA 12.4 archive |
| `runtime/cuda12-libs/` | symlinks to the NVIDIA CUDA 12.8 runtime Ollama ships (`~/.local/lib/ollama/cuda_v12`); the archive ships none |

## Service

1. `envsubst < apps/backend/scripts/local_runtimes/bonsai-preset.ini.in > ~/.config/echospeak/bonsai-preset.ini`
2. Copy `apps/backend/scripts/local_runtimes/echospeak-bonsai.service` to `~/.config/systemd/user/`, then
   `systemctl --user enable --now echospeak-bonsai`.

llama-server runs in **router mode** on `127.0.0.1:8080` with one model, `Ternary-Bonsai-2.5-27B`. The model loads on
its first request (5–12 s), can be unloaded at once with `POST /models/unload` (EchoSpeak does this before calling
Ollama), and also sleeps after 120 s idle. Its window is read from `/models` without loading it.

## EchoSpeak settings

The service uses port **8080**, LocalAI's well-known default, on purpose. EchoSpeak keeps one local base URL for all
local providers and swaps only well-known default ports when a chat selects another provider
(`agent/model_runtime.py` `resolve_local_provider_base_url`). With Bonsai on a custom port, a chat switched to Ollama
kept Bonsai's address and every request failed (found in the #243 acceptance check, 27 Nov 2026).

```json
"local": {"provider": "localai", "base_url": "http://127.0.0.1:8080", "model_name": "Ternary-Bonsai-2.5-27B",
          "context_length": 32768}
```

EchoSpeak ships Bonsai's capability profile (`BUILTIN_LOCAL_PROFILES` in `agent/lean/provider.py`); an entry for
`localai:Ternary-Bonsai-2.5-27B` in `model_capability_profiles` replaces it. The chat template accepts `xhigh`,
`medium` and `low`, and the server allows `xhigh` and `medium`. Effort **Minimal**, **Low** and **Medium** (the app
default) send `medium`; **High** and above send `xhigh`, with the server's 4,096-token thinking cap. Until 11 Dec 2026
the documented profile mapped every level to `xhigh`, so the Effort picker never reached Bonsai.

**Default changed 12 Dec 2026 (owner decision, 11.18.1).** Medium used to send `xhigh`. On the RR1 re-read case
(3 runs each, #248 evaluation) template `medium` solved 3/3, like `xhigh`, in 866 ± 106 s against 1,069 ± 440 s, and
re-opened fewer files (3.0 against 7.0). That is one case with three runs, not a general quality claim. To go back,
choose Effort **High**, or set `"medium": "xhigh"` in the Bonsai entry of `model_capability_profiles` (an owner entry
replaces the built-in profile). Thinking-off calls (titles, routing, the Companion) send `reasoning_effort: "none"`.

## Switching to Qwen 3.5 9B (or another Ollama model)

Settings → Models → provider **Ollama**, model `qwen3.5:9b`. Both runtimes stay running and switching is immediate
in both directions: before a call to Bonsai EchoSpeak asks Ollama to unload, and before a call to Ollama it unloads
Bonsai from the router (`agent/lean/gpu_handoff.py`; `LOCAL_GPU_PEERS` lists routers, `LOCAL_GPU_HANDOFF=0`
disables it). Measured: Bonsai → Qwen → Bonsai → Qwen, every reply correct, 7–12 s per switch including the load.
This runs inside EchoSpeak's one-at-a-time local inference gate; a client outside EchoSpeak using the same servers is
not coordinated. Qwen at 32K runs 71% on the GPU with the installed q8_0 KV cache (75% and ~6% faster with q4_0; see
[qwen3.5-9b.md](qwen3.5-9b.md)).

## Limits

- About 300–600 MB of VRAM headroom at 32K beside the desktop; a GPU-heavy browser or video window can make a request
  fail. Larger windows need the KV cache in system RAM (`-nkvo`, 4.8–13 tok/s); MTP doesn't fit.
- The GPU runs at its 199 W limit under load.
- Companion uses its prepared templates while the local model is unloaded or busy. Optional wording never wakes
  Bonsai or evicts another resident model.
- Loading needs about 6.45 GB of free VRAM at 32K: weights 5,440 MiB, KV cache 576 MiB, recurrent state 150 MiB,
  compute buffer 92 MiB, plus the CUDA context. With `n-gpu-layers = 99` a load with less free failed before inference
  (`cudaMalloc failed: out of memory`; the 2 Dec failure was the 92 MiB compute buffer). The preset now uses
  `fit = on` with a 128 MiB margin and the window pinned at 32,768: with normal headroom every layer stays on the GPU
  (7.67 GB, 50 tok/s, unchanged), and with 5.78 GB free it loaded and answered at 18 tok/s instead of failing
  (11 Dec 2026).
- [Qwen4-35B-A3B](qwen4.md) runs as a second router on port 8081; EchoSpeak unloads one router before calling the other.

## Rollback

`systemctl --user disable --now echospeak-bonsai`, then set the provider back to Ollama in Settings.
