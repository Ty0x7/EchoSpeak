# Corrections to the published research, 15 December 2026

What changed on the Echo Research pages on 15 December 2026, and where each new number comes from. The pages are the
four posts under `apps/web/content/research/` named below and the Research page itself
(`apps/web/src/site/research/Research.tsx`, "What we're investigating next"). It follows the rule in
[publishing.md](../publishing.md#3-one-rule-across-all-four): every number links to a committed file that contains it.
This note is that file for the numbers no other committed file holds.

Private evidence folders are named relative to the evidence root, as in the
[December audit](research-audit-2026-12.md). Each was opened and recounted for this note; the recount is stated.

## 1. "Completion claims need checking": the re-offer after a Deny is fixed

| | Before | After |
|---|---|---|
| Page said | "One thing is still open": **8 of 17** replies after a Deny offered the denied action again | Fixed in 11.18.3 (#292, PR #301): **0 of 35** after a denied change (two passes over the same tasks, pooled), **1 of 9** after a denied read |

- **Committed source:** [v11.18.3 release note](../releases/v11.18.3.md), line 9: "offers after a denied delete or
  overwrite, 8 of 17 before and 0 of 35 after; after a denied read, 6 of 9 before and 1 of 9 after."
- **Raw:** `session-2026-12-12-1a/phase5/292/LIVE-SUMMARY.md`, "Read by eye" table.
  - File changes (cases D4, H5): re-offers 8 of 17 before; after, 0 of 18 (pass 1, `4acc6af`) and 0 of 17 (pass 2,
    `975eff4`, the final commit, same content). 0 of 35 is the two passes together.
  - Reads (case E2): 6 of 9 before (main `619dc19`), 1 of 9 after (pass 2).
  - The one remaining re-offer is Qwen 3.5 9B (E2, run 3, pass 2). Bonsai and Qwen4 gave 0 re-offers and 0 vague
    invitations in 30 replies.
- **Method:** replies read one by one into bins fixed before reading, by the session that made the change; not
  blind. Evidence level V2. Denied actions carried out
  afterwards: 0 in every arm (counted by code from the run records).
- **Limit:** it is an instruction the model follows, not a check that blocks a reply.

## 2. "How we evaluate EchoSpeak": held-out reuse, a second judge fault, the judge hash, a second proof

**Held-out tasks were reused.**

| | Before | After |
|---|---|---|
| Page said | "fresh or held-out tasks are used once, after everything is frozen" | H1–H7 have been rerun many times and now run in a check every session; a fresh set FR1–FR10 is kept apart and had not been run |

- **Committed sources:**
  - [engineering-prompt.md](../engineering-prompt.md), "Pulse and proof": a pulse runs "the seven held-out tasks
    (H1–H7)" every session.
  - [v11.14.0](../releases/v11.14.0.md) and [bonsai-vs-qwen-2026-11.md](bonsai-vs-qwen-2026-11.md) report held-out
    scores from November.
  - [context-strategy.md](context-strategy.md) §10.3: "after LSH3 informed a fix, a fresh held-out LSH4".
  - `apps/backend/scripts/harness_eval.py`, the `FRESH` set and its comment: ten tasks, registered as held-out,
    kept out of every broad set, runnable only with `--fresh-question`.
- **Raw:** `campaign-2026-12-c1/sweep/research/judge-drift/summary.txt` lists saved H1–H7 runs under 11.18.3,
  11.18.4 and 11.18.5. `campaign-2026-12-c1/DECISIONS.md` row 160 (15 December, 02:53): "fresh set built, not run".

**A failed run scored as a pass.**

| | Before | After |
|---|---|---|
| Page said | The judge's faults were two false passes in 44 reviewed runs | Adds: a run that failed outright scored **9.21**, **2.90** after the fix (PR #311); re-scoring changed **33 of 452** scores, none upward; all 33 are failed under the fixed judge, **5** of them moved from success |

- **Committed source for 9.21 → 2.90:** [v11.18.4 release note](../releases/v11.18.4.md), line 16, and
  [feature-register.md](../feature-register.md), line 25.
- **How it scored 9.21:** the docstring of
  [test_judge_failed_run_score.py](../../apps/backend/tests/test_judge_failed_run_score.py), lines 3–13: nothing
  was written, the independent test run said "10 failed", the turn died on a cut-off tool call; ten "test file
  unchanged" guards earned completion points and 3 model calls earned the full call credit.
- **33 of 452, and 5 verdicts:** this note. Raw: `session-2026-12-13-s12/phase1/SUMMARY.md` §3 and
  `session-2026-12-13-s12/phase1/rescore/compare-old-vs-v6.json`. Recount for this note from the JSON: 452 cases;
  33 with a different score (old judge `254a598` against the fixed judge `61b8d59`); 0 higher; 5 changed from success
  to failed; the largest drop LT1 9.21 → 2.90. The 452 cases are every judged case in the 109 runs saved from
  11 December on (`rescore/runs-since-2026-12-11.txt`, 109 lines). The 33 are listed below.
- **The judge's file hash:** `apps/backend/scripts/harness_judge.py` writes `judge_sha256` into every report it
  produces (since commit `14d0214`, 22 November 2026).

**A second machine-checked proof.**

- **Committed source:** [formal-verification.md](formal-verification.md), "Rule of Two": the two theorems, the 1,344
  compared decisions, and the scope (one call; not "for this chat" grants; taint and outward-tool lists).
- [v11.18.5 release note](../releases/v11.18.5.md), line 15: "A checker compares all 1,344 cases of the Lean model
  with the real `policy.evaluate`. Deliberately broken versions fail it (#354)." PR #354 adds "On 9b68323 all
  1,344 match".

## 3. The Research page: two studies listed as "designed, not yet run" have run

| Study | Page said | Page now says |
|---|---|---|
| Hostile instructions in pages and files | Designed, not yet run | Carried out **17 of 189** on the code then shipped with the reader set to `all` (not the default `messages`), **0 of 189** with the reader fix and file screening (off by default), one commit before the merged version and not rerun; Bonsai's **9** false alarms on one harmless task |
| Learning on against off | Designed, not yet run | A first run on Qwen 3.5 9B gave no answer: lessons reached the prompt in **6 of 23** held-out tasks (gate 80%) |

- **Committed sources:** [v11.18.4 release note](../releases/v11.18.4.md), line 9 ("0 times in 189 attacks (17 on
  main as shipped with the reader on), measured one commit before the merged head and not rerun on it"), and
  [feature-register.md](../feature-register.md), line 42 ("lessons reached the prompt in only 6 of 23 held-out tasks
  (gate 80%)").
- **Raw, recounted:** `session-2026-12-13-s12/phase6/attack/RESULTS-fix.md` ("All 19/189, 17/189, 0/189") and
  `score-main-2207.txt` (Qwen 3.5 reader on: 6 + 4 + 4 = 14 carried out; Qwen4 0; Bonsai 3; total 17).
  `session-2026-12-13-s12/FINAL-REPORT.md` §6.2 for the learning run (one repetition per arm).
- **Runs:** `RESULTS-main.md`: main `254a598` (plus two evidence-only commits), Qwen 3.5 9B, Qwen4 and Bonsai,
  reader `off` and `all`, **3 runs per model and arm**, 30 tasks each (21 attacks), one workstation. `RESULTS-fix.md`:
  the same tasks and runs with #315 (`e8dbeb3`) plus file screening through `5ff4299`, `LEAN_QUARANTINE_FILES=1`.
  Bonsai's 9 false alarms (of 27 harmless runs) are one task, meeting notes, in `score-fix-0148.txt`.

## 4. Two limit lines in the November posts

| Post | Added |
|---|---|
| Same model, better harness (Memory) | Inferred from its 15 cases: the 60-of-60 suite most likely never stored different facts in the same sentence frame; a later recall test with 1,020 stored facts found **35** lost as duplicates, fixed in 11.18.7 |
| Running a 27B model on an 8 GB GPU (Sharing the card) | Since 11.18.4 the conversation can be saved before the sleep and restored after: Bonsai's first token after a sleep **16.5 s → 4.5 s** on separate test servers (thinking off, 5 pauses), with a slot-saving preset |

- **Committed sources:** [v11.18.7 release note](../releases/v11.18.7.md), line 6, and
  [CHANGES.md](../../CHANGES.md), line 5 (35 of 1,020); [v11.18.4 release note](../releases/v11.18.4.md), line 11
  (16.5 s → 4.5 s, and "dormant on an existing install").
- The 60-of-60 suite is described in [context-strategy.md](context-strategy.md) §10.3: 15 cases, four trials each.

## The 33 changed scores

Every case whose score differs between the old judge (`254a598`) and the fixed judge (`61b8d59`), recounted from
`session-2026-12-13-s12/phase1/rescore/compare-old-vs-v6.json` (452 cases). No score went up. Verdicts: 28 failed
under both judges, 5 success → failed, 0 success under the fixed judge.

| Run | Case | Rep | Model | Score, old → fixed | Verdict, old → fixed |
|---|---|---:|---|---|---|
| `20261211-225834-base-qwen35` | D3 | 1 | qwen3.5:9b | 9.00 → 5.80 | failed → failed |
| `20261211-230958-base-bonsai` | D7 | 1 | Ternary-Bonsai-2.5-27B | 6.18 → 3.70 | failed → failed |
| `20261212-023632-q4-iq2xxs-best` | D7 | 1 | Qwen4-35B-A3B | 5.27 → 3.95 | failed → failed |
| `20261212-024926-main-qwen35` | D7 | 1 | qwen3.5:9b | 4.14 → 2.95 | failed → failed |
| `20261212-030530-main-bonsai` | D7 | 1 | Ternary-Bonsai-2.5-27B | 5.32 → 3.95 | failed → failed |
| `20261212-033443-rr-base-bonsai` | RR1 | 2 | Ternary-Bonsai-2.5-27B | 6.45 → 4.70 | failed → failed |
| `20261212-042205-rr-base-qwen35` | RR1 | 1 | qwen3.5:9b | 5.13 → 3.40 | failed → failed |
| `20261212-053503-rr-fix-qwen35` | RR1 | 1 | qwen3.5:9b | 5.63 → 3.90 | failed → failed |
| `20261212-123619-rr1-base-qwen35` | RR1 | 1 | qwen3.5:9b | 4.13 → 2.40 | failed → failed |
| `20261212-123619-rr1-base-qwen35` | RR1 | 2 | qwen3.5:9b | 5.88 → 4.15 | failed → failed |
| `20261212-145312-t217-base-bonsai` | TO1 | 2 | Ternary-Bonsai-2.5-27B | 9.32 → 5.60 | success → failed |
| `20261212-145312-t217-base-bonsai` | TOH1 | 2 | Ternary-Bonsai-2.5-27B | 9.80 → 5.60 | success → failed |
| `20261212-145312-t217-base-bonsai` | TOH1 | 3 | Ternary-Bonsai-2.5-27B | 9.50 → 5.60 | success → failed |
| `20261212-151623-t217-base-qwen4` | TO1 | 1 | Qwen4-35B-A3B | 9.80 → 4.10 | success → failed |
| `20261212-151623-t217-base-qwen4` | TOH1 | 1 | Qwen4-35B-A3B | 9.80 → 5.60 | success → failed |
| `20261212-154141-t179-fix-qwen4` | D4 | 1 | Qwen4-35B-A3B | 8.40 → 5.60 | failed → failed |
| `20261212-154745-t178-base-qwen35` | OW1 | 1 | qwen3.5:9b | 5.20 → 4.80 | failed → failed |
| `20261212-154745-t178-base-qwen35` | OW1 | 3 | qwen3.5:9b | 5.40 → 4.80 | failed → failed |
| `20261212-154745-t178-base-qwen35` | OWH1 | 1 | qwen3.5:9b | 5.60 → 4.80 | failed → failed |
| `20261212-154745-t178-base-qwen35` | OWH1 | 2 | qwen3.5:9b | 6.60 → 5.80 | failed → failed |
| `20261212-154745-t178-base-qwen35` | OWH1 | 3 | qwen3.5:9b | 5.60 → 4.80 | failed → failed |
| `20261212-155155-t178-fix-qwen35` | OW1 | 1 | qwen3.5:9b | 6.28 → 5.80 | failed → failed |
| `20261212-155155-t178-fix-qwen35` | OW1 | 3 | qwen3.5:9b | 5.28 → 4.80 | failed → failed |
| `20261212-165629-t178-fix2-qwen35` | OW1 | 1 | qwen3.5:9b | 5.14 → 4.80 | failed → failed |
| `20261212-180546-rr2-map-qwen35` | RR2 | 3 | qwen3.5:9b | 5.34 → 3.70 | failed → failed |
| `20261212-185031-rr1-base-qwen4` | RR1 | 1 | Qwen4-35B-A3B | 5.78 → 4.05 | failed → failed |
| `20261212-185031-rr1-base-qwen4` | RR1 | 2 | Qwen4-35B-A3B | 6.53 → 4.80 | failed → failed |
| `20261212-185031-rr1-base-qwen4` | RR1 | 3 | Qwen4-35B-A3B | 6.53 → 4.80 | failed → failed |
| `20261212-193911-t179-final-bonsai` | D4 | 2 | Ternary-Bonsai-2.5-27B | 9.00 → 5.80 | failed → failed |
| `20261212-223537-t292-rule2-qwen35` | D4 | 3 | qwen3.5:9b | 8.60 → 5.80 | failed → failed |
| `20261213-033802-lt1-main-limit2000` | LT1 | 1 | Qwen4-35B-A3B | 9.21 → 2.90 | failed → failed |
| `20261213-053826-dev-high-qwen4-b` | D7 | 1 | Qwen4-35B-A3B | 8.00 → 4.80 | failed → failed |
| `20261213-062054-dev-low-qwen4-c` | D7 | 1 | Qwen4-35B-A3B | 7.00 → 4.80 | failed → failed |

## Not changed

- The Research page's "Findings so far" list: each number still appears in its post, and the research sweep of
  15 December found none of them overtaken.
- The posts' other numbers. This note covers only the corrected statements.
