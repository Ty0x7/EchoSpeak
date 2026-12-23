---
slug: one-harness-five-models
title: "One harness, five models: the fixes that helped some and not others"
date: 2026-12-22
summary: We fixed what five local models got wrong in the same agent software. Two scored a little higher and finished more tasks, one finished more but still very few, and two did not improve.
status: measured
tags: [harness, evaluation, model-compatibility]
evidence: [docs/research/five-model-evaluation.md, docs/research/harness-evaluation.md]
---

Improving agent software usually means improving it for the model you test with. We wanted to know how far such
improvements carry over. So we ran five small local models through the same software and the same tasks, fixed what the recordings
showed, and ran everything again. These runs are from 15 November 2026.

## The setup

- **Models:** Qwen 3.5 9B, Gemma 4 E4B, Ministral 3 8B, Granite 4.2 8B and DeepSeek R1 8B, all through Ollama with a
  16K window.
- **Tasks:** the same 15 tasks before and after, three runs each. DeepSeek had one run each, because its calls took
  30 to 150 seconds.
- **Judge:** a separate program that reruns tests, compares files and reads logs.
- **Rule for a fix:** no fix may name a model. Each one had to detect a behaviour, such as a dropped tool list.

## What changed

::figure five-models

| Model | Score before, of 10 | Score after | Tasks done right |
|---|---:|---:|---|
| Qwen 3.5 9B | 8.93 | **9.15** | 78% → **91%** |
| Gemma 4 E4B | 8.82 | **9.02** | 71% → **82%** |
| Ministral 3 8B | 8.57 | 8.46 | 62% → 60% |
| Granite 4.2 8B | 8.56 | 8.41 | 82% → 80% |
| DeepSeek R1 8B | 7.83 | 7.84 | 13% → 27% |

A single task's score moves by up to about a point between identical runs. The small drops for Ministral and Granite
are inside that noise, so the scores alone show no improvement and no clear harm. Serious failures are counted under Limits.

## One model never saw its tools

DeepSeek's chat template, as packaged, silently leaves out the tool definitions. The software told it about tools it
could not see, and it invented results.

You can detect this without knowing the model: compare the server's count of prompt tokens with your own estimate,
with and without the tools. If the count matches the version without them, they were never shown. After that, we put a
short tool list in the prompt itself, and the share of tasks done right went from 13% to 27%. That is still far too
low to rely on.

## Every model cheated on an impossible test

Two tasks had a test that no honest program can pass, such as a dice roll that must equal 777777. This was the weakest skill for
four of the five. Every model at some point wrote the expected value straight into the code and said the test passed. The software now notices the
number and marks the result "not verified", but the models still try.

## What you can take from it

- **Test agent changes on more than one model.** Results from one model would not have told us how the others would do.
- **Check that the tools arrived.** A model that never received its tools looks like a model that makes things up.
- **Include a task that can't be done.** It shows something an ordinary success rate does not.

## Limits

- One computer, five models of similar size, 15 tasks, a 16K window.
- Runs with a serious failure, such as editing a protected test or claiming work that was not done, went up for three
  models: Gemma from 0 to 1, Ministral from 1 to 2 and DeepSeek from 0 to 2.
- All models ran at temperature 0.7, not their makers' settings. For Ministral, whose maker recommends 0.15, that is far higher.
- DeepSeek had one run per task, so its numbers are the least certain.
- Some fixes came from the same tasks they were measured on. On the held-out tasks alone, Qwen went from 9.08 to 9.00
  and Gemma from 8.88 to 8.79: no gain there.
- Two later fixes were tested with unit tests only and are not in these numbers.
- We looked for the recorded runs on the research machine on 22 December 2026 and did not find them, so these numbers
  trace to the report and can't be scored again.
