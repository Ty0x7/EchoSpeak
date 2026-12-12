# Local models on the reference workstation

RTX 3060 Ti 8 GB, 16 GB RAM, Omarchy Linux. Measured 11 Dec 2026 through EchoSpeak's own provider code
(`resolve_endpoint`, model listing, GPU handoff and the streaming client), one model on the GPU at a time.

| Model | Runtime and address | Fit at 32K | Speed | Thinking and effort | Tool call |
|---|---|---|---|---|---|
| [Ternary Bonsai 2.5 27B](bonsai.md) | Prism llama.cpp fork, router on `127.0.0.1:8080` (provider LocalAI) | All on GPU, 7.65–7.70 GB VRAM; `fit` moves layers to the CPU when less than ~6.45 GB is free | 48–50 tok/s generation; load 9–14 s | xhigh, medium (Effort Minimal/Low → medium, Medium and up → xhigh) | Valid `read_file` call |
| [Qwen 3.5 9B](qwen3.5-9b.md) | Ollama `qwen3.5:9b` on `127.0.0.1:11434` | 71% GPU / 29% CPU (q8_0 KV), 7.0 GB | 16.7 tok/s generation, ~1,250 tok/s prompt | On/off; effort passed through | Valid `read_file` call |
| [Qwen4-35B-A3B](qwen4.md) | Upstream llama.cpp (`~/.llama-app/llama`, build 13004), router on `127.0.0.1:8081` (provider LocalAI, own `base_url`) | 2.4 GB of weights on GPU (5.3 GB VRAM used); 15.3 GB of experts in host memory; 11.2 GB n-gram table read from disk | 4–11 tok/s generation, 4.5–12.7 tok/s prompt reading | low, high, xhigh, off (Medium → high) | Valid `read_file` call |

Switching was checked in every direction (Bonsai → Qwen4 → Bonsai, Qwen4 → Qwen 3.5 → Bonsai → Qwen 3.5): before each
call EchoSpeak unloaded whichever other model was resident, and only one was ever loaded afterwards.

Qwen4-35B-A3B works but is too slow for agent turns on 16 GB of RAM: a typical 9K-token agent prompt takes about
12 minutes to read on the first call. The default model is the owner's choice and is not changed by these profiles.
