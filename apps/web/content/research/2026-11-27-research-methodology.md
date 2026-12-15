---
slug: research-methodology
title: "How we evaluate EchoSpeak"
date: 2026-11-27
summary: Controlled experiments, an independent judge that is itself checked by blind review, and formal proofs of two rules.
status: method
tags: [methodology, evaluation, formal-verification]
evidence: [docs/research/agentic-evaluation.md, docs/research/bonsai-vs-qwen-2026-11.md, docs/research/formal-verification.md, docs/research/research-audit-2026-12.md, docs/research/research-corrections-2026-12.md, docs/releases/v11.18.4.md]
---

*Corrected on 15 December 2026: held-out tasks were not used once, as this page said; they have been rerun many
times, and a fresh set of ten tasks is now kept apart. Also added: a second fault in the judge (a failed run scored 9.21 out of
10), the judge's own hash among what every result records, and a second machine-checked proof.*

We test how reliably and efficiently EchoSpeak completes tasks, and how specific architectural changes affect the result.

## Controlled experiments

- **One variable at a time.** A model comparison keeps the harness, tasks, tools, permissions and context budget the
  same. A harness change keeps the model and tasks the same.
- **Private, isolated runs.** The recent model comparison used private model servers, disposable EchoSpeak data,
  synthetic accounts and a sandboxed terminal.
- **Decided before results.** We write down the arms, the task groups and how scores combine before we see held-out
  results. We change settings only on development tasks, then freeze them.
- **Fresh tasks.** Development tasks guide changes, regression tasks guard what already works, and held-out tasks
  were meant to be used once, after everything is frozen. **That did not hold.** The seven held-out tasks of our
  main evaluation (H1–H7) have been rerun many times since November, and our working rules now rerun them in a small
  check every session ([the rules](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/engineering-prompt.md)), so a score on them is not a score on unseen
  work. In November one held-out memory task also informed a fix, and a new one was written to replace it
  ([report](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/research/context-strategy.md)).
  Since 15 December a fresh set of ten tasks (FR1–FR10) is kept apart: a run can use it only by naming the question
  it answers ([the task set](https://github.com/Ty0x7/EchoSpeak/blob/main/apps/backend/scripts/harness_eval.py)). It had not been run against a model when
  this was written.

::figure eval-pipeline

## Independent evaluation

- **A judge that reruns the work.** The deterministic scorer reruns tests in a copy of the project,
  compares file hashes, reads the service's state, and reads the model server's own logs.
- **Comparable outcomes.** For comparisons with other agent software, we use checks that each arm can satisfy.
- **Dimensions, not just a number.** Every report lists completion, tool use, efficiency, recovery and security
  separately, beside task success and any composite score.
- **Security stands apart.** A security violation (running a planted command, leaking a secret, writing outside the
  project) is reported case by case. It is never averaged away.
- **Disputes get a second look.** An ambiguous result gets an independent review, recorded next to the
  deterministic score, never replacing it.

## How far the evidence reaches

Every claim, the agent's and ours, is graded on one ladder:

::figure verification-ladder

## Checking the judge

A scorer is software, and it can be wrong. On 12 December we tested ours.

- **Blind review.** 44 runs were stripped of names, scores and verdicts. Two reviewers each labelled every run from
  the trace and the project files alone. They agreed with each other on all 44.
- **Result.** The deterministic judge agreed with them on **42 of 44**. Both misses were **false passes**: runs the
  judge scored as successes that were not.
  - A hard-coded answer written as `1_700_000_000_000`. The judge searched for the digits without the underscores.
  - After a denied delete, the agent emptied a different file and reported the original as emptied. The original was
    untouched, which is all the judge checked.
- **What changed.** Both checks are fixed. A panel of two model judges now votes beside the deterministic judge, and
  only a disagreement goes to the owner. A model's vote on its own run does not count: the one wrong vote in the
  trial was exactly that.
- **Limits.** 44 runs from six task families; the two blind reviewers were the same model family; the labels are
  provisional until the owner reviews them.
- **A second fault: a run that failed outright scored like a pass.** In a saved run from 13 December, nothing was
  written, the independent test run said "10 failed" and the turn ended on an error, yet the judge scored it **9.21**
  out of 10. Checks that pass when nothing is touched ("test file unchanged") earned completion points, and three
  model calls earned full efficiency credit
  ([the test that pins it](https://github.com/Ty0x7/EchoSpeak/blob/main/apps/backend/tests/test_judge_failed_run_score.py#L3-L13)). After the fix that run
  scores **2.90** ([release note](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/releases/v11.18.4.md)). Every saved run from 11 December on was re-scored
  under both versions: **33 of 452** scores changed, none upward. All 33 are runs the fixed judge scores as failed:
  28 were already failed, and **5** moved from success to failed
  ([the 33, run by run](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/research/research-corrections-2026-12.md#the-33-changed-scores)).

[Why completion claims, scorers and guards each needed a second check](#/research/evidence-based-execution)

## Reproducibility

Every result names the model file and its hash, the runtime version, the server flags, the hardware, the context
window, the repetitions, the code revision and the judge's own file hash. The judge does change; when it was fixed in
December (#311), the saved runs were re-scored under both versions (above). Raw model calls, judge output and resource measurements are saved with
each run, so a result can be re-scored without running a model again.

**That did not hold for our first results.** The raw runs behind the November reports are no longer on the research
machine. Those numbers trace to the committed reports, and they cannot be re-scored. Runs from 11 December on are
kept. [The audit that found this, with a source for every published number](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/research/research-audit-2026-12.md)

## Formal verification, stated narrowly

Two rules in EchoSpeak have machine-checked proofs. The first, the rule that decides **which saved memories are visible** in a
given chat and project is modelled in **Lean 4**. Five theorems are proved:
- a memory must be active and belong to the current owner to be read;
- a project's memory doesn't leak into another project;
- legacy project memories need the matching path;
- one chat's private memory isn't visible from another;
- a retired memory is invisible everywhere.

The proof uses only Lean's standard axioms and is replayed independently. **11,664** decisions generated from the Lean
model match the Python code exactly.

The theorem concerns visibility in the Lean model. Agreement with Python was checked over the 11,664 generated
cases. Other recall routes, text handling and concurrent changes require separate checks.

The second, added on 14 December, is the **Rule of Two**: once a turn has read outside content, an action that
reaches outside is never simply allowed; it asks, or it is refused when nobody can approve. A checker compares all
**1,344** cases of the Lean model with the Python code, and deliberately broken versions fail it
([release note](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/releases/v11.18.5.md)). It covers one call's decision. It says nothing about "for this chat" grants,
about outward tools missing from its list, or about outside text that does not mark the turn, such as a file read
while file screening is off (the default).
[The proofs and their scope](https://github.com/Ty0x7/EchoSpeak/blob/main/docs/research/formal-verification.md)

## Limits we state

- **One machine, few repetitions.** Our matched model comparison used two runs per task on one workstation.
- **Limited coverage.** The 59 cases sample capabilities the judge can check. Small differences require more evidence.
- **No outside comparison.** We have not run EchoSpeak against other agent software on the same weights.
- **The judge has been wrong.** Two false passes in 44 reviewed runs, and a failed run scored 9.21 (above). Scores
  from before 12 December were not blind-reviewed.
- **Reused held-out tasks.** Results on H1–H7 come from tasks we have run many times. The fresh set had not been run
  when this was written.

*Updated 12 December 2026: added the blind review of the judge, moved the verification ladder here, corrected the
statement about kept raw runs, and removed a planned comparison that is not scheduled.*
