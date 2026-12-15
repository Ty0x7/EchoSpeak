# Qwen4-35B-A3B (optional, not the default)

Measured 12 Dec 2026 on the reference workstation: RTX 3060 Ti 8 GB, 16 GB DDR4-3200, Ryzen 7 5700G, NVMe SSD plus a
1 TB hard disk, Hyprland desktop running (about 1.3 GB of VRAM and 7 GB of RAM in use before the model loads).
The 11 Dec measurements of the community build are kept at the end.

## Summary

Qwen4 is usable on this machine with an official 2-bit file, a current llama.cpp and a fixed expert split:
**~1,350 tok/s prompt reading and ~37 tok/s generation once warm** (8,192-token prompts), 9 s load, 7.1 GB peak VRAM, no
lasting swap growth. That is about 35× faster prompt reading and 5× faster generation than the 11 Dec setup. Quality
on the standard checks: EchoBench 9/10 (the only failure is the image case; no vision projector is loaded) and
**9.42 on the D1–D8 dev set**, 100% success, no critical findings.

## Files

Use unsloth's GGUF (`unsloth/Qwen4-35B-A3B-GGUF`, folder `UD-IQ2_XXS`). Every unsloth quant is split in two:

| Part | Size | Contents |
|---|---|---|
| `…-UD-IQ2_XXS-00001-of-00002.gguf` | 11.9 GB | All weights except the n-gram table. Changes with the quant |
| `…-00002-of-00002.gguf` | 11.5 GB | The 20-billion-parameter n-gram embedding table. The same file (same hash) for every unsloth quant |

llama.cpp reads the table on demand from disk (`--lazy-mode`, default `auto` = on for tensors over 4 GiB). So what must
fit in VRAM + RAM is part 1 only. For comparison, part 1 is 19.6 GB for the community IQ3_S build, 16.2 GB for unsloth
UD-Q2_K_XL and 9.8 GB for UD-IQ1_S. ggml-org's only small file, Q2_K, is 27.9 GB, and its routed down-experts are kept
at Q4_K, so it doesn't fit here. Put both parts on the SSD: with the table on the hard disk, prompt reading fell from
~570 to ~54 tok/s and generation from ~32 to ~9 tok/s.

## Runtime

Upstream llama.cpp **b13171 or newer**. Build 13004 (the 11 Dec runtime) was 20–40% slower on the same file. b13146
changed the MoE expert cache. Build with CUDA (`-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=86`) and the `llama-app`
target, which produces the unified `llama` binary (`llama serve …`). The Prism fork that serves Bonsai still rejects the
`qwen4` pre-tokenizer, so Qwen4 keeps its own router on `127.0.0.1:8081`
(`apps/backend/scripts/local_runtimes/qwen4-preset.ini.in`, `echospeak-qwen4.service`).

Recommended settings (the preset):

```
-c 32768 -ngl 99 --n-cpu-moe 30 -fa on -np 1 -t 8 -b 2048 -ub 2048 --jinja
--temp 1.0 --top-k 20 --top-p 0.95 --min-p 0     # thinking-mode sampling from the Qwen4 model card
```

## How the settings were chosen

The method: one server per configuration, model files evicted from the page cache first, so every configuration
starts cold. Then a warm-up request and three measured requests, each a fresh synthetic prompt with the prompt cache
off. The measurements are load time, prompt and generation speed, peak VRAM, the lowest available RAM, swap change,
major faults and disk reads. One variable changed at a time, each sweep starting from the best of the previous.
"Cold → warm" is the first measured request → the mean of the later ones. Unless marked, prompts were 2,048 tokens and
generation 64 tokens.

| Step | Configuration | Prompt tok/s cold → warm | Gen tok/s cold → warm | Peak VRAM MiB | Swap Δ MiB |
|---|---|---|---|---|---|
| Baseline | community IQ3_S, build 13004, `--cpu-moe` (11 Dec preset) | 27 → 39 | 6 → 6 | 5,354 | +1,254 |
| Runtime | same, b13171 | 30 → 49 | 7 → 9 | 5,336 | +1,144 |
| Quant | **UD-IQ2_XXS**, b13171, `--cpu-moe` | 85 → 630 | 18 → 32 | 4,564 | +266 |
| Experts | `--n-cpu-moe 34` | 111 → 728 | 21 → 35 | 6,138 | +196 |
| | **`--n-cpu-moe 30`** | 118 → 842 | 22 → 38 | 7,106 | +416 |
| | `--n-cpu-moe 27` | out of VRAM | | 7,776 | |
| | `--fit on --fit-target 800` (automatic) | 118 → 842 | 22 → 41 | 7,130 | +228 |
| GPU expert cache | `--cpu-moe --moe-cache-mib 1000 / 2000 / 2500` | 91–95 → 564–708 | 7–10 → 26–33 | 5,590–7,090 | +1 to +352 |
| | `--n-cpu-moe 34 --moe-cache-mib 1000` | 109 → 692 | 10 → 31 | 7,160 | +319 |
| | `--cpu-moe --moe-cache-mib 2000 --moe-cache-cpu-share 0.5` | 96 → 613 | 14 → 35 | 6,596 | +35 |
| N-gram table | lazy `on` (NVMe) / `auto` (NVMe) | 107–113 → 565–574 | 17–21 → 31–32 | 7,106 | +148 to +440 |
| | lazy `on`, table on the hard disk | 27 → 54 | 6 → 9 | 7,106 | +115 |
| | lazy `off` (table read at load, 24 s) | 452 → 1,008 | 19 → 36 | 7,106 | +524 |
| Memory | `--load-mode none` (no mmap) | 1,297 → 1,516 | 47 → 47 | 7,118 | −191 |
| | KV cache `q8_0` | 122 → 771 | 21 → 35 | 6,740 | +30 |
| | context 16K | 85 → 771 | 20 → 38 | 6,656 | −63 |
| | context 16K, `--n-cpu-moe 29` | 107 → 898 | 22 → 40 | 6,886 | +1,043 |
| 8K prompts | **recommended** (`--n-cpu-moe 30`, mmap), 2 loads | 284–300 → 1,350–1,358 | 26–27 → 37–38 | 7,108 | +56, +464 |
| | `--load-mode none`, 4 loads | 1,633–1,713 | 46–47 | 7,118–7,120 | −175 to −5 |

Run-to-run variation of the warm figures between separate loads of one configuration was about ±20%. Only the
differences larger than that are treated as real.

What the numbers say:

- **The quant is the decisive change.** With the community IQ3_S, 19.6 GB of weights compete for 16 GB of RAM, so
  experts are paged in from disk on every token. UD-IQ2_XXS's 11.9 GB minus the ~5.5 GB on the GPU fits beside the
  desktop.
- **A fixed split beats the GPU expert cache here.** At the same VRAM, `--n-cpu-moe 30` was faster than any
  `--moe-cache-mib` size, and the cache made the first (cold) request much slower.
- **`--load-mode none` is the fastest, but not safe on 16 GB.** It copies the CPU experts into pinned host memory
  (6.85 GB, shown as `Shmem`). That memory can't be swapped or reclaimed. Available RAM fell to 0.5–1.3 GB beside the
  desktop and kept falling by ~300–400 MB per 8K prompt, so the benchmark's memory guard stopped those runs. With
  32 GB of RAM it would be the better choice (+15–25%).
- **Lazy `off`** trades a 24 s load for a much faster first request (452 vs ~110 tok/s cold). The table then sits in
  reclaimable page cache. Worth considering if the model stays loaded between requests.
- KV `q8_0` and a 16K context save 350–450 MB of VRAM without a clear speed gain. Keep f16 at 32K (the window used for
  Bonsai and Qwen 3.5).

## Quality with the recommended settings

Same harness, settings and judge as the Bonsai and Qwen 3.5 baselines (EchoSpeak `main` e15f260, 32,768-token window,
`LOCAL_GPU_HANDOFF=0`, `harness_judge.py --window 32768`). One run per case, so single-case differences are noise.

| Model | EchoBench | D1–D8 overall | Success | D1 time | D7 |
|---|---|---|---|---|---|
| Qwen4-35B-A3B UD-IQ2_XXS (b13171, recommended) | 9/10 (image case: no projector) | **9.42** | 8/8 | 221 s | 9.02 |
| Qwen 3.5 9B (Ollama) | 10/10 | 8.80 | 7/8 | 79 s | 4.14, failed |
| Bonsai 2.5 27B (Prism) | 10/10 | 8.91 | 7/8 | 186 s | 5.32, failed |

Qwen4 criteria: completion 10.0, tools 10.0, efficiency 7.47, recovery 9.5, security 10.0. Its efficiency is the
weakest criterion (D1 and D7 used 15 calls each).

## Thinking and effort

The chat template accepts `xhigh`, `high`, `low` and `off` and rejects anything else (`"medium" is not supported`);
llama-server also accepts `none` for thinking off. The built-in profile maps Minimal/Low → `low`, Medium/High → `high`,
Extra high/Max/Ultra → `xhigh`, and thinking off → `none`. The app default (Medium) is unchanged and sends `high`; the
Effort picker names Low as the faster choice (7 held-out tasks × 3 runs, lab only: 16% less total time, half the tokens,
19/21 passes as with High, median seconds equal, mean judge score slightly lower; card C1-12, owner decision 15 Dec 2026). Vision is marked unavailable. unsloth publishes a 0.9 GB
projector (`mmproj-F16.gguf`), but it would take VRAM from the expert split and was not tested.

## What was not tried, and limits

- Speculative decoding with the MTP head (`MTP/mtp-Qwen4-35B-A3B-Q4_K.gguf`) was not tried.
- UD-IQ1_S/IQ1_M (smaller still) were not tried. Quality at 1-bit is the open question, not speed.
- The quality numbers are single runs per case. The speed numbers are from synthetic prompts. A real agent turn adds
  tool output and reasoning on top.
- Comparison arm, same method: Qwen3.6-35B-A3B UD-IQ2_XXS (10.8 GB, no n-gram table, `--fit on --fit-target 800`)
  reached 347 → 1,560 tok/s prompt reading and 33 → 51 tok/s generation, slightly faster than Qwen4. Its quality was
  not measured.

## 11 Dec measurements (community "Uncensored-AD" IQ3_S, build 13004)

Kept for reference. These are a community fine-tune, not Qwen4 results. With `--cpu-moe` and lazy table reads, the
experts (15.3 GiB) did not fit beside the desktop: swap grew from 6.2 to 8.8 GB, generation ran at 4–11 tok/s, and
prompt reading at 4.5–12.7 tok/s (1,760-token prompt + 372-token answer: 181 s). Load took 21–24 s. One D1 run took
394 s.
