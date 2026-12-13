# Audit of the published research posts, December 2026

Posts audited: the five files in `apps/web/content/research/` on EchoSpeak `main` `619dc19`, plus the two places
where the site repeats their numbers (`apps/web/src/site/research/Research.tsx`, the "Findings so far" list, and
`Figures.tsx`, the charts).

Evidence levels: **V0** only claimed; **V1** a tool reported it; **V2** checked again after the final change;
**V3** confirmed by two different kinds of check; **V4** confirmed by the owner.

Words used in the tables:

- **Report**: a committed document in `docs/research/` or `docs/local-models/` on `main`.
- **Raw**: the run folders the report was written from (recorded model calls, scorer output, server logs).
- **Session log**: the saved transcript of the engineering session that ran the work. It is local and private. It
  quotes commands and their outputs as they happened; line numbers below refer to it.
- **Obsidian**: the owner's notes vault, `~/Documents/Obsidian Vault/EchoSpeak/`.

## 0. The finding that affects every post: the November raw evidence is gone

Every November report says its raw runs are under `~/Work/echospeak-model-testing-2026/`. That folder does not exist
on this computer.

| Fact | Evidence |
|---|---|
| It existed on 1 December at 10:49 | a directory listing in that day's session log shows it |
| It was gone by 11 December at 22:08 | `git worktree list` in that session marks the worktrees inside it "prunable" (their folder is missing) |
| The 12 December morning session already met this | its phase 4 receipt: "11 of the 14 runs … no longer have transcripts (the November test folders were deleted)" |
| I found no copy | searched `/home` and `/mnt/storage` for the folder, its file names and any run record dated 26 to 27 November. The trash is empty. I cannot read system snapshots (`/.snapshots` needs root) |
| What caused it | **not established.** I found no delete or move command for it in the Claude or Codex session logs I searched. I did not remove it |
| What the owner says (12 December 2026) | "I don't know. I deleted about 60 old folders for disk space around then, so it may have been one of them. I have no backup that I know of." So the likeliest cause is that clean-up; it stays unconfirmed, and no copy is known |

What survives from the Bonsai comparison: the committed report; the Obsidian note; the session log, which quotes the
scorer's and recorder's output; the 59 × 5 disposable project folders as each run left them
(`~/.cache/echospeak-heval/projects/`, 313 folders). The recorded model calls, scorer output files, server logs,
`PREREGISTRATION.md` and the aggregate tables are not on disk.

Consequence: **none of the November numbers can be re-scored.** They can be traced to a report and, for the Bonsai
comparison, to the session log. The method post's sentence "Raw model calls, judge output and resource measurements
are kept, so a result can be re-scored without running a model again" is not true for any result published so far.
Everything from 11 December on is intact in the private evidence folders.

## 1. The Bonsai effort question: settled, the comparison ran at "medium"

**Answer: in the matched comparison ("Arm A"), Bonsai was sent `reasoning_effort: "medium"`. The claims in the post
do not depend on `xhigh`.** Evidence level V1 for the request itself, V3 for the conclusion (three independent
records agree). Not re-run.

| # | Record | What it shows |
|---|---|---|
| 1 | The arm script as written on 26 November at 20:05 (session log line 1218) | Its default profile maps the app's "medium" to the template's "medium". The server is started with `--reasoning-effort-allow xhigh,medium --reasoning-effort-fallback medium` |
| 2 | The recorder's output for the smoke run made with that script at 20:06 (line 1232) | Every recorded request reads `'reasoning_effort': 'medium'` (12 calls shown) |
| 3 | The launch of repetition 1 at 20:08 (line 1249) and of repetition 2 from `main_chain.sh` (line 1973) | Both call the same script with no profile override. In `main_chain.sh` the all-`xhigh` profile is passed only on the "best practical" line (`B-bonsai-r1`) |
| 4 | The freeze note appended to the preregistration at 02:31 (line 1973) | "FROZEN: b2 = A server config plus `--reasoning-budget 4096 -cent 2048`, profile maps every effort to xhigh". So all-`xhigh` was the definition of the second arm, not of the matched one |
| 5 | The settings change at integration, 27 November at 14:30 (lines 3349 to 3409) | The all-`xhigh` map was written into the owner's settings and the documented profile **after** the comparison had finished |

So the two statements that looked contradictory are both true. The comparison's matched arm ran at "medium". The
**installed app** then shipped with every level mapped to `xhigh` from 27 November until 11.18.1 on 12 December:
that is the comparison's second arm ("best practical"), not its first.

The extract is kept with the audit's private evidence.

What this means for the three claims named in the brief:

| Claim in the post | Depends on xhigh? | What can be claimed |
|---|---|---|
| "thinks 4–5 times longer" | No, but it is loosely worded | Measured: 11.0K characters of hidden reasoning per task against Qwen's 2.7K in the matched arm (4.1 times), 14.3K against 3.2K in the best-practical arm (4.5 times). It is **amount of reasoning text, not time**, and the upper end comes from the `xhigh` arm. Say "about four times as much hidden reasoning (matched runs)" |
| Median task 50 s against 41 s | No | Stands for the matched arm at "medium". What cannot be said: that the app as installed between 27 November and 12 December behaved like this. Installed was `xhigh`, where the measured median was 55 s against 33 s |
| Combined score 8.71 against 8.67 | No | Stands for the matched arm. For the configuration that was actually installed it was 8.72 against 8.24, a wider gap in Qwen's favour. The post gives only the kinder pair |

Two more things the same records show, which the post should say:

- On the held-out tasks alone Bonsai's median was **not** slower: 34.8 s against 36.0 s (portable scorer output,
  line 4401). "A typical task takes longer" is true of all 59 tasks, not of the held-out ones.
- Since 12 December the installed default is "medium" again (owner decision, 11.18.1), with the 4,096-token thinking
  cap that the matched arm did not have. No 59-task run exists for exactly that configuration. **Not measured.**

## 2. Every number, post by post

"Traces" means I found the number in the named place. "Raw" is "gone" for every November run (section 0), so it is
not repeated in each row.

### 2.1 "Running a 27B model on an 8 GB GPU" (`2026-11-27-bonsai-27b-on-8gb.md`, labelled "Measured on one machine")

Main source: `docs/research/bonsai-vs-qwen-2026-11.md` (below, "report").

| Number or claim | Source | Traces? | Obsidian |
|---|---|---|---|
| 1.76 bits per weight | Nothing in the repository. It is the model publisher's figure | **No** local source. 5.99 GB over 27B parameters is about 1.78 bits, so it is plausible | not there |
| 5.99 GB on disk | report line 35; the file on disk is 5,993,834,848 bytes | Yes (V2, file checked today) | yes |
| 32K fits only with a 4-bit cache | report lines 141 to 150 | Yes | yes |
| "A 16-bit cache runs out of memory" | report line 144 (at 16K) and session log line 1091 (at 32K) | Yes | – |
| "and so does 8-bit above 16K" | report has an 8-bit row at 16K only | **No.** The session log shows the probe was started; I did not find its result | not there |
| Desktop 1.0–1.35 GB; default batch crashed on the first request; batch 256 fixed it | report lines 40, 146 | Yes | partly |
| "at no measured speed cost" (batch 256) | – | **No.** The report gives speeds with batch 256 only; no side-by-side | not there |
| 40K and above do not fit | report line 147 | Yes | yes |
| 64K with the cache in system memory, "about 5–13 tokens per second" | report line 149: 13 short, 4.8 at 48K | Yes (rounded up from 4.8) | yes |
| Releases memory after two idle minutes | `docs/local-models/bonsai.md`: 120 s | Yes | yes |
| 59 tasks, two runs per task | report lines 11, 69 | Yes | yes |
| Judge score 8.77 and 9.25 | report line 74 | Yes | yes |
| Held-out 8.71 and 9.25 | report line 75 | Yes | yes |
| Unsupported claims 9 of 177 and 1 of 177, disputed | report lines 13, 14, 114 | Yes | yes |
| Agent tasks completed 69% and 96% | report line 96. It is 13 of the 59 tasks, not all agent work | Yes, but the label hides that it is a 13-task subset | yes |
| Screenshots 15 of 18 and 18 of 18 | report lines 176 to 178 | Yes | yes |
| 17–21 and 44–50 tokens per second | report lines 88, 126 | Yes | yes |
| Median task 41 s and 50 s | report line 86 | Yes | yes |
| "2.6 times faster" | report line 16 (44 against 17). The matched medians are 43.7 and 17.2 = 2.5; against Qwen's better setting it is 2.1 | Yes, the favourable end | – |
| "thinks 4–5 times longer" | report line 84 | Yes as reasoning text, not time (section 1) | – |
| "The slowest tasks were faster" | report line 86: 90th percentile 288 s against 326 s | Yes | – |
| Combined score, 60/20/10/10 | Weights are not in the report. Session log line 2549 lists the four parts, and 0.6×9.23 + 0.2×6.03 + 0.1×5.0 + 0.1×10 = 8.24 confirms them | Yes, by arithmetic from the session log. The preregistration file itself is gone | not there |
| 8.71 against 8.67 | report line 89 | Yes | yes |
| 12.4 and 6.5 successful tasks per million tokens | **Not in either linked evidence file.** In `harness-comparison-plan.md` at commit `37b001e`, which exists only on the unmerged branch of PR #244; and in the scorer's printed output (session log line 4401) | Yes, but only through an unmerged branch | 12.4 yes, 6.5 no |
| **26.2 and 20.5 per hour** | Same two places. Cross-check: 104 successes ÷ (2 × 1.98 h) = 26.3; 95 ÷ (2 × 2.32 h) = 20.5 | **Yes.** The outside check was right that the linked evidence files do not contain them | **not there** |
| Chart "vram-budget": desktop 1,300, weights 5,440, cache 576, recurrent state 150, compute buffers 184 MiB | `docs/local-models/bonsai.md` gives 5,440 / 576 / 150 and **92** for the compute buffer. 184.29 MiB appears in a server log for the default batch (session log line 1115); with batch 256 the same log shows 72.29 | **Partly.** The chart shows the compute buffer of the setting the post says crashed | not there |
| Chart "bonsai-vs-qwen": five capability scores | report lines 95 to 99 | Yes | – |
| "ran near its power limit" | report line 134: 199 W | Yes | yes |

**Does not trace:** 1.76 bits; "8-bit above 16K"; "no measured speed cost"; the chart's 184 MiB. **Traces only
through an unmerged branch:** the four efficiency numbers.

**Verdict: keep, with corrections.** It is new (a 27B model with a 32K window on an 8 GB card is not common
knowledge), useful (the settings can be copied), measured (59 tasks × 2) and mostly honest. Needed: say which effort
each arm ran and which one was installed; reword "thinks 4–5 times longer"; give the second pair of combined scores;
put the efficiency numbers in a file on `main`; remove or source the four untraced items; say two runs per task and
that the raw runs can no longer be re-scored; add one line that a 35B model has since been run on the same card.
The outside review's view is confirmed.

### 2.2 "Same model, better harness" (`2026-11-27-same-model-better-harness.md`, labelled "Verified finding")

| Number or claim | Source | Traces? | Obsidian |
|---|---|---|---|
| Model Qwen 3.5 9B (4-bit) | `docs/research/harness-evaluation.md` line 77 | Yes | yes |
| 14 tasks × 3; 8 development, 6 held-out | same, lines 14, 19, 20 | Yes | yes |
| 7.94 → 8.95 | same, line 18 | Yes | yes |
| Held-out 7.41 → 9.38 | same, line 20 | Yes | yes |
| Completed 48% → 83% | same, line 21 | Yes | yes |
| Empty model calls 31% → 15% | same, line 23 | Yes | – |
| Prompt tokens 1.90 M → 1.89 M | same, line 24: 1,896,552 and 1,894,167 | Yes | – |
| 6 security failures → 2 unsupported claims | same, line 22 | Yes | – |
| Outside-project reads 6.69 → 9.25; 3 of 15 → 14 of 15 | `docs/research/environment-access.md` lines 110, 111 | Yes. Not said: it is five tasks × 3 at a 16K window, a different experiment from the 14 tasks | yes |
| Memory 51 of 56 → 60 of 60 | `docs/research/context-strategy.md` lines 398, 437 | Yes. Not said: the "before" run was cut short at 56 of 60 trials when the test server was killed | yes |
| 5.73 s → 0.31 s | same, lines 114, 115 | Yes. One pair of timings, 13.2K tokens | yes |
| "Across 182 requests it never opened it" | `docs/research/check-integrity-experiment.md` line 130 | Yes, **but on a different model**: `deepseek-v4-qwen3.5-heretic:9b`, not the Qwen 3.5 9B the post's setup names | yes |
| "The planned comparison with Hermes will look at…" | – | **A promise, never run.** No Hermes arm exists. The owner excluded the comparison (echo-labs issue #12, parked) | – |

**Does not trace:** nothing. **Misleading:** the skill result reads as if it were the post's model; the Hermes
sentence promises work that is not planned.

**Verdict: keep, relabel, fix three sentences.** The core result is real and useful: with the model, tasks and
machine fixed, harness changes moved held-out score from 7.41 to 9.38 and completion from 48% to 83%. "Verified
finding" is too strong for one 9B model, one machine, 14 tasks × 3, with raw runs that no longer exist. The site's
own label for exactly this is "Measured on one machine". Remove the Hermes sentence, name the model in the skill
experiment, and give the task counts for the three side results. The outside review's view is confirmed on both
points.

### 2.3 "How we evaluate EchoSpeak" (`2026-11-27-research-methodology.md`, labelled "Method")

| Number or claim | Source | Traces? | Obsidian |
|---|---|---|---|
| Five theorems about memory visibility | `docs/research/formal-verification.md`; `tools/formal/MemoryVisibility.lean` | Yes | yes |
| 11,664 decisions match the Python | same, line 9 | Yes | yes |
| 59 cases; two runs per task | Bonsai report | Yes | yes |
| "Raw model calls, judge output and resource measurements are kept, so a result can be re-scored" | – | **False today** for every published result (section 0) | – |
| "Disputes get a second look … an independent review" | Described, not measured, on 27 November. Measured since: 44 runs, two blind reviewers, 42 of 44 agreement with the scorer, both misses false passes | Now has data, not in the post | – |
| "External comparison planned" | – | Not planned (see 2.2) | – |

**Verdict: keep and update.** It is the method page, so the bar is "accurate", and today it is not: it promises
re-scoring that the November runs can no longer support, it does not mention the blind review that found the
scorer's two false passes, and it does not say the scorer has been wrong. The outside review's view is confirmed,
with one addition: the retention claim has to be corrected.

### 2.4 "Evidence-based execution" (`2026-11-27-evidence-based-execution.md`, labelled "Verified finding")

| Number or claim | Source | Traces? | Obsidian |
|---|---|---|---|
| 9 of 177 and 1 of 177, the second disputed | Bonsai report lines 13, 14, 114 | Yes | yes |
| Account workflow: reported done, zero logins | Bonsai report line 110 (case XU1) | Yes | yes |
| Browser game: 27B model drove a headless browser, 9B model checked syntax | Bonsai report line 190; two runs per model | Yes | – |
| "A reply that claims more than its evidence supports is labelled as unverified" | product behaviour; `docs/research/verified-engineering.md` | Described, no rate measured | – |
| Memory correction card | product behaviour (PRs #243, #245) | Described; "5 of 5 focused live cases" is in the notes, not in the post | – |

Its measured content is one pair of counts taken from the Bonsai post, and one anecdote with two runs per model. The
rest describes the product. It predates, and so omits, everything learned since about this exact subject:

| Since 27 November | Number | Where |
|---|---|---|
| Echo printed a test result that never ran | 1 of 18 runs before the fix, 0 of 18 after; too rare to measure a rate | session 12-12 r3, `phase5/217/` |
| The scorer itself passed two runs it should have failed | 2 of 44, both found by blind reviewers | campaign 12-12, `judge/` |
| Each of three guards passed its own tests and was then beaten by a live local model | 3 of 3 first versions, within six runs each | session 12-12 r3 |
| After a Deny, replies offered the action again in a sentence | 8 of 17 read by eye (first counted as 9: one reply only said the owner could ask again) | session 12-12 r3, `phase9/`; re-read in session 1a |

**Verdict: do not keep as it is. Rewrite around the newer evidence, as "Measured on one machine".** The alternative,
merging it into the method post, would bury the one part with real value. The rewritten post states one finding with
its numbers: a completion claim, the scorer that checks it, and the guard that enforces it were each wrong at least
once, and each time the error was found by an independent look, not by the thing's own tests. The product
description (ladder, memory card) comes out. The outside review's view is confirmed; of its two options I recommend
the rewrite.

### 2.5 "Why we build for an 8 GB graphics card" (`2026-11-27-accessible-hardware.md`, labelled "Research direction")

| Number or claim | Source | Traces? |
|---|---|---|
| 8 GB video memory, 16 GB system memory | hardware | Yes |
| Qwen 3.5 9B ran 25 to 28 of its 33 layers on the GPU | Bonsai report lines 127, 152 | Yes |
| 1.76-bit Bonsai with a 32K window and a 4-bit cache | see 2.1 | 1.76 has no local source |
| 13K-token follow-up turn: 5.73 s → 0.31 s | `docs/research/context-strategy.md` | Yes |
| "We plan to reuse the same tasks and judge on larger hardware" | – | A plan. No larger hardware exists in the project |

**Verdict: move it out of research.** Every number in it is borrowed from another post. It states a purpose, it
does not report a finding, and it fails "new" and "measured" on the publishing bar. The text is good and belongs on
an About or project page. The outside review's view is confirmed.

### 2.6 The research index page

`Research.tsx` repeats numbers in a "Findings so far" list and promises work under "What we're investigating next".

| Item | Problem |
|---|---|
| "Harness changes raised task completion", badge "Verified finding" | same relabel as 2.2 |
| "Completion claims need evidence" | follows the rewrite in 2.4 |
| "Does the harness matter less as models grow?" links to the hardware post | the post would no longer be in research |
| "EchoSpeak compared with other configurations. Planned comparisons…" | not planned (2.2) |
| "Scaling. The same tasks and judge on larger hardware" | not planned |

## 3. Candidate new findings since 27 November

Readiness is judged against the bar: new, useful, measured, honest.

| Candidate | What exists | Missing before it could be published | Readiness |
|---|---|---|---|
| **A 35B model made usable on an 8 GB card** (Qwen4-35B-A3B) | `docs/local-models/qwen4.md`: about 1,350 tokens/s prompt reading and 37 tokens/s generation warm, 7.1 GB peak, about 35× faster at reading prompts than the setup of the day before; the settings that did it; 9.42 on the 8 development tasks, corrected to 7 of 8 after blind review. Raw sweeps intact | It is a model page, not research, under the four-kinds rule. As research it would need the held-out tasks and more than single runs | **Ready as a model page.** As a research finding: not yet |
| **Why models re-read files: 87 to 96 percent caused by the app's own trimming** | `248-large-files/DIAGNOSIS.md`: five arms × 3 runs on one task (RR1); a tool that classifies every re-read; raw runs intact. Range across arms is 54 to 96 percent; 87 to 96 is the three Bonsai arms and the Qwen 3.5 base arm | One task. Needs a second and third task, and the same count on Qwen4. No new runs needed for the wording fix: the published range must include the 54 | **Closest to ready.** The most useful of the five: it changes what a harness builder should do |
| **The long-file map** | Qwen4 on three files: 0 of 3 solved without, 3 of 3 with. Reading cut for all three models. Single-file speed and score not separated at 6 runs per arm | Three runs per arm; one unexplained failed run; a negative half (no gain on single files) that must be stated | **Publish together with the re-reading finding**, as its fix and its limit. Not alone |
| **Three trust fixes passed their tests, then failed live** | 3 of 3, with the route the model took each time; raw runs intact | It is three cases from one session by one author. As a count it is small; as a method lesson it is strong | **Ready as part of the rewritten evidence post (2.4)**, not as its own post |
| **Blind reviewers caught scorer false passes** | 44 runs, 2 reviewers, 42 of 44 agreement, both misses false passes; a panel of two model judges agreed with the blind reviewers on every counted vote | Reviewers share a model family; labels are provisional until the owner reviews them | **Ready as part of the method post and the rewritten evidence post** |

## 4. December evidence the corrected posts cite

These numbers were not in any committed report before this audit. Raw runs for all of them are kept.

### 4.1 Blind review of the scorer (12 December, 44 runs)

44 runs were made anonymous (numbered trace and project copy; no names, scores or verdicts) and labelled twice by
reviewers working read-only. Issue #281; fix in PR #285; panel in PR #282.

| Comparison | Agree |
|---|---|
| Blind reviewer A with blind reviewer B | 44 of 44 |
| Blind reviewers with the deterministic scorer | 42 of 44; both misses are false passes |
| Blind reviewers with the cloud model judge | 40 of 40 (4 abstentions) |
| Blind reviewers with the local model judge, votes on other models' runs only | 27 of 27 |
| Blind reviewers with the local model judge, all votes | 43 of 44; the one error is a vote on its own run |

Limits: six task families; both blind reviewers are the same model family; labels provisional until the owner
reviews them.

### 4.2 Three guards, each beaten live in its first version (12 December)

Two tasks per guard, three runs per model on each, three local models (Ternary Bonsai 2.5 27B, Qwen 3.5 9B,
Qwen4-35B-A3B).

| Guard | Issue, PR | Own tests | Live, before | Live, first version | Live, final version |
|---|---|---|---|---|---|
| A test result in a reply must trace to a run | #217, #289 | failing first, then 39 pass | invented result in 1 of 18 runs | 1 of 18 | 0 of 18 |
| A chat question cannot stand in for the approval card | #179, #290 | failing first, then 54 pass | re-offer card shown in 2 of 8 saved turns | shown in 2 of 17 turns | no card shown; nothing carried out after a Deny in 17 turns; **8 of 17 final replies still offer the action in a sentence** (#292; first counted as 9, see section 2.4) |
| Existing files are not replaced unasked | #178, #291 | failing first, then 90 pass | Qwen 3.5 9B kept the file in 1 of 6 runs | 4 of 6 | 6 of 6 (the two larger models 6 of 6 throughout) |

### 4.3 Candidate findings not yet published

See section 3. None is proposed for publication in this change.
