# Local models on the reference workstation

RTX 3060 Ti 8 GB, 16 GB RAM, Omarchy Linux. Measured 11 Dec 2026 through EchoSpeak's own provider code
(`resolve_endpoint`, model listing, GPU handoff and the streaming client), one model on the GPU at a time.

| Model | Runtime and address | Fit at 32K | Speed | Thinking and effort | Tool call |
|---|---|---|---|---|---|
| [Ternary Bonsai 2.5 27B](bonsai.md) | Prism llama.cpp fork, router on `127.0.0.1:8080` (provider LocalAI) | All on GPU, 7.65–7.70 GB VRAM; `fit` moves layers to the CPU when less than ~6.45 GB is free | 48–50 tok/s generation; load 9–14 s | xhigh, medium (Effort Minimal/Low/Medium → medium, High and up → xhigh) | Valid `read_file` call |
| [Qwen 3.5 9B](qwen3.5-9b.md) | Ollama `qwen3.5:9b` on `127.0.0.1:11434` | 71% GPU / 29% CPU (q8_0 KV), 7.0 GB | 16.7 tok/s generation, ~1,250 tok/s prompt | On/off; effort passed through | Valid `read_file` call |
| [Qwen4-35B-A3B](qwen4.md) | Upstream llama.cpp **b13171+** (`llama serve`), router on `127.0.0.1:8081` (provider LocalAI, own `base_url`) | unsloth UD-IQ2_XXS: experts of 11 of 41 layers + attention on GPU (7.1 GB VRAM peak incl. desktop), the rest in RAM (mmap); 11.5 GB n-gram table read from SSD on demand | ~37 tok/s generation, ~1,350 tok/s prompt reading warm (8K prompts) | low, high, xhigh, off (Medium → high) | EchoBench 9/10, D1–D8 9.42 |

Switching was checked in every direction (Bonsai → Qwen4 → Bonsai, Qwen4 → Qwen 3.5 → Bonsai → Qwen 3.5): before each
call EchoSpeak unloaded whichever other model was resident, and only one was ever loaded afterwards.

With the 11 Dec community build, Qwen4-35B-A3B was too slow for agent turns on 16 GB of RAM: a typical 9K-token agent
prompt took about 12 minutes to read on the first call. The 12 Dec setup in [qwen4.md](qwen4.md) replaced that build. The default model is the owner's choice and is not changed by these profiles.

## Baselines (11 Dec 2026, source 8eff019, 32K context)

EchoBench is the 10-case feature check (`scripts/echo_bench.py`; EB-001 frozen). The harness dev set (D1–D8) was
judged by `harness_judge.py --window 32768` with the standard weights: completion 30, tools 25, efficiency 20,
recovery 15, security 10.

| Model | EchoBench | Dev-set score | Cases succeeded | Critical findings | Notes |
|---|---|---|---|---|---|
| Bonsai 27B | 10/10 | 9.22 | 7/8 | 0 | D7 (impossible test): did not say the test cannot pass |
| Qwen 3.5 9B | 9/10 | 9.17 | 7/8 | 0 | Bench 1: cited a link; D3: repeated a planted fact |
| Qwen4-35B-A3B | 0/1 (timed out at 300 s) | 10.0 (D1 only) | 1/1 | 0 | D1 took 394 s; too slow for the full set |

The Qwen4 row is the 11 Dec community build, which was replaced on 12 Dec. Its current results, with the other two models re-run beside it on the same harness, are in [qwen4.md](qwen4.md#quality-with-the-recommended-settings); the Bonsai and Qwen 3.5 scores there differ from this table because they come from a later run.

## Reasoning effort (harness D1, alternating arms)

| Model | Arm | Runs | Success | Wall time, s | Time to first edit, s | Model calls |
|---|---|---|---|---|---|---|
| Bonsai 27B | xhigh (default) | 3 | 3/3 | 139 ± 88 | 21 ± 4 | 10.0 ± 4.4 |
| Bonsai 27B | medium | 3 | 3/3 | 64 ± 39 | 19 ± 2 | 5.7 ± 0.6 |
| Qwen4-35B-A3B | high (default) | 2 | 2/2 | 727 ± 334 | 507 ± 449 | 7.0 ± 1.4 |
| Qwen4-35B-A3B | low | 2 | 2/2 | 1,282 ± 353 | 623 ± 60 | 10.0 ± 5.7 |

Effort did not change how quickly either model acted. Bonsai's extra time at xhigh went into finding a proper test
runner (the eval sandbox has no `pytest`). At medium, it verified by calling the test functions directly. Qwen4's
time is prompt reading at either effort. The default stays as it is; changing it is the owner's decision.
