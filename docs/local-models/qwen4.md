# Qwen4-35B-A3B (optional, not the default)

Measured 11 Dec 2026 on the reference workstation (RTX 3060 Ti 8 GB, 16 GB RAM, NVMe).

## File

`~/models/Qwen4-35B-A3B-Uncensored-AD-IQ3_S-0000{1,2}-of-00002.gguf`, a two-part split GGUF (load part 1, part 2
is found automatically). Community "Uncensored-AD" fine-tune, mixed quantization (experts IQ3_S/IQ4_XS/Q4_K,
attention Q8_0), Apache 2.0. Architecture `qwen4exp`: 41 layers, hybrid recurrent (SSM) and full attention every
4th layer, 256 experts with 8 active, a shared expert, hyper-connections, and a per-layer n-gram embedding table.

| Part | Size | Where it runs |
|---|---|---|
| Experts | 15.3 GiB | Host memory (`--cpu-moe`), memory-mapped |
| N-gram embedding table (`token_embd`) | 11.2 GiB | Read on demand from disk (`--lazy-mode on`) |
| Attention, SSM, shared expert, output | 2.4 GiB | GPU |

## Runtime

Upstream llama.cpp: the owner's `~/.llama-app/llama` (version 1.1.1-dev, build 13004, commit a105b192).
The Prism fork that serves Bonsai knows the architecture but rejects the tokenizer
(`unknown pre-tokenizer type: 'qwen4'`), and upstream can't read Bonsai's PTQ1_0 weights, so Qwen4 has its own
router: `apps/backend/scripts/local_runtimes/qwen4-preset.ini.in` and `echospeak-qwen4.service`, on
`127.0.0.1:8081`. EchoSpeak finds it through the model's built-in capability profile (`base_url`) and lists it under
provider **LocalAI** beside Bonsai. Before each call EchoSpeak unloads the other router and Ollama.

## Measurements

| Check | Result |
|---|---|
| Load (router, first request) | 21–24 s; served window 32,768 |
| VRAM | 5.3 GB in use (desktop ~1.2 GB included) |
| Host memory | Experts don't fit beside a desktop in 16 GB; swap grew from 6.2 to 8.8 GB during the session |
| Generation | 4.2 tok/s cold, 6–11 tok/s warm |
| Prompt reading | 1.7–4.5 tok/s with default batches; **12.7 tok/s** with 2,048-token batches (preset) |
| 1,760-token prompt + 372-token answer | 424 s default batches, 181 s with 2,048 batches |
| Plain answer | "Paris" (19 tokens, ~15 reasoning tokens) |
| Tool call | Valid `read_file` call with the right path |
| Reasoning tokens (effort `high`, template default) | ~15 (plain fact), ~160 (8-line function), ~270 (explain 7 KB of code) |

The large reasoning budgets reported for this model did not show on these short tasks at `high`. Longer agent tasks
were not run: at these prompt speeds one engineering turn with a 9K-token prompt would take about 12 minutes before
the first token.

## Thinking and effort

The chat template accepts `xhigh`, `high`, `low` and `off` and rejects anything else (`"medium" is not supported`).
llama-server also accepts `none` for thinking off. Without a profile EchoSpeak sent no effort at all, so thinking
could not be turned off for titles, routing or the Companion. The built-in profile maps Minimal/Low → `low`,
Medium/High → `high`, Extra high/Max/Ultra → `xhigh`, thinking off → `none`. Vision is marked unavailable: the GGUF
is tagged image-text-to-text but no vision projector is installed.

## Verdict

Selectable, loads, answers and calls tools, and hands the GPU over correctly. Too slow for interactive agent work on
16 GB of RAM because the experts are streamed from disk. More RAM (32 GB+) or a smaller quantization would be needed.
