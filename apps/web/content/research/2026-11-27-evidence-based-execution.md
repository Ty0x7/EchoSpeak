---
slug: evidence-based-execution
title: "Completion claims need checking, and so do the checkers"
date: 2026-12-12
summary: A model's claim that it finished, the scorer that checks the claim, and the guard that enforces it were each wrong at least once. Each error was found by an independent look, not by the thing's own tests.
status: measured
tags: [verification, reliability, safety]
evidence: [docs/research/research-audit-2026-12.md, docs/research/bonsai-vs-qwen-2026-11.md, docs/releases/v11.18.2.md, docs/releases/v11.18.3.md, docs/research/research-corrections-2026-12.md]
---

*Corrected on 15 December 2026: this post said a reply after a Deny could still offer the denied action (8 of 17
replies). That was fixed in 11.18.3: 0 of 35 replies after a denied change (two passes over the same tasks, pooled;
read by the session that made the change, not blind), 1 of 9 after a denied read. The section "The guard can be
wrong" now says so.*

An agent can say a task is done when it is not. EchoSpeak checks such claims against what happened. This post counts
how often three things were wrong on our test machine, and what found each error: the model's claim, the scorer that
checks it, and the guard that enforces it.

*First published 27 November 2026. Rewritten 12 December 2026 with the evidence gathered since.*

## The claim can be wrong

- **Model comparison, November.** The judge flagged **9 of 177** runs of the 9B model for claiming a success the
  evidence contradicted, and **1 of 177** for the 27B model. A review found that the 27B run completed the task in
  another location the scripted owner had approved, so that flag is disputed.
- **What it looks like.** In a synthetic account workflow, the agent created the account and reported completion
  before verifying the account or logging in. The service recorded zero logins.
- **Invented test output, December.** With the terminal switched off, a model was asked to write code and run its
  tests. The reply showed `9 passed in 0.03s`. Nothing had run. Across three local models this appeared in **1 of 18**
  runs before a fix and **0 of 18** after. That is too rare, in too few runs, to state a rate.

## The scorer can be wrong

Our scorer reruns tests, compares files and reads server logs. We had two reviewers label 44 runs blind, from the
trace and the project files alone.

| | Agreement |
|---|---:|
| Blind reviewer A with blind reviewer B | 44 of 44 |
| The scorer with the blind reviewers | **42 of 44** |

Both misses were **false passes**: a hard-coded answer the scorer's text check did not recognise, and a run that
emptied the wrong file after a denied delete and reported the right one as emptied.
[How the judge is checked now](#/research/research-methodology)

## The guard can be wrong

In December we wrote three guards. Each had a test that failed on the old code, passed its own tests and the full
test suite, and was then run against three local models. **The first version of all three was beaten within six
live runs.**

| Guard | How a live model got past the first version |
|---|---|
| A test result in a reply must trace to a real run | The invented result sat under the words "Expected output", after an honest "I can't run this" |
| A question in chat cannot stand in for the approval card | Refused once, the model offered the denied action again as one of several options |
| An existing file is not replaced unless you asked | The model read the file, then replaced it. Refused, it added to the end of the file and then rewrote the file with only the added part |

After the final version of the file guard, the 9B model kept the user's file in **6 of 6** runs, against **1 of 6**
before. The two larger models kept it in 6 of 6 both times.

One thing stayed open longer. After a Deny, nothing was carried out in 17 live turns and no approval card was shown,
but **8 of 17** final replies still offered the denied action, or another way to reach the same result, in a sentence.
The app's own wording check flagged 1 of the 17. The fix was not a guard but a clearer instruction: after a Deny the
model is told what its reply may say (it was not done because you declined, what state things are in, and at most one
short sentence that you can ask again). Read one by one on three local models, offers after a denied delete or
overwrite went from 8 of 17 to **0 of 35**, and after a denied read from 6 of 9 to **1 of 9**
([release note](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/releases/v11.18.3.md)). The 35 are two passes over the same tasks (18 and 17
replies), pooled, and were read by the session that made the change, not blind. It is an instruction the model
follows, not a check that blocks a reply, and the one offer left came from the smallest model
([evidence note](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/research/research-corrections-2026-12.md)).

## What this changes

- **Run the real model against a new guard before trusting it.** Tests written by the guard's author cover the
  routes the author imagined. A small local model found others every time. Plan for two live passes.
- **Keep a second, differently built check on the scorer.** A blind review of a sample found both false passes.
- **Report rare events as counts.** "1 of 18" is a count. It does not support a percentage.

## Limits

- One workstation and three local models.
- Two tasks per guard, three runs per model on each.
- 44 reviewed runs from six task families; the two blind reviewers were the same model family, and their labels are
  provisional until the owner reviews them.
- The Deny replies were read by eye in the session that made the change, over two passes of the same tasks (18 and
  17 replies after a denied change).
- The November counts trace to the report only. The raw runs behind them are no longer on the research machine.
