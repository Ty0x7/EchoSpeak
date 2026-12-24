# Feature register

Every EchoSpeak feature has one of three states. A feature changes state only by the owner's decision, recorded here with its evidence.

- **On:** proven, and part of what the owner uses.
- **Shelf:** built and safe, but switched off or unmerged. It is not counted as progress, it blocks no release, and it gets no GPU time until its promotion test is written here and the owner picks it.
- **Dropped:** measured and not adopted. Kept as a record.

A **candidate** is a model or tool tried outside EchoSpeak and not built in; it has no state yet.

Nothing new goes into 12.0.0 without something coming out ([release gates](release-gates-12.0.0.md)).

Numbers are from session s12 (13–14 December 2026) unless marked. A row links the committed file in this repository that holds its numbers where one exists: the reader, slot-save and scorer rows and the file-reader row. For every other row the only record is the s12 final report in the Echo Labs repository (`receipts/2026-12-13-s12-final-report.md`, not a file in this repository) and its raw folder on the owner's machine, so those numbers have no committed report yet. "1 run" means one run per arm.

Last checked: 14 December 2026 against main `007c4e2` (release 11.18.4).

## On

| Feature | Switch or PR | What was measured | What would drop it |
|---|---|---|---|
| Secret-file guards and masks: write guards and the secret mask read file-tool arguments as the tools do, and the mask covers every output format | #326, #329 (no switch) | Failing-first tests for each argument name and format (#323, #324, #325); `file_search` on `.env` showed values before, hidden after | A secret value shown by any file tool. Terminal output is still not masked by content (#327, #328) |
| Safety reader answers on thinking models | #315; reader mode in Settings › Permissions, **default "messages"** (email, Discord, connected apps). Web pages and searched documents only with "all" | Qwen 3.5 9B's reader failed open 58 times on 11.18.3; answered on 270 of 270 runs after ([release note](releases/v11.18.4.md), [report](research/reader-fail-open-2026-12.md)) | The reader failing open again on any default model |
| Conversation kept across model sleep (slot save and restore) | #313, `LOCAL_SLOT_STATE` (default on). **Dormant on this machine** until the owner's presets are rendered from the new templates (they need `slot-save-path`) | Test servers, 5 pauses per arm: first token after sleep Qwen4 56.1 → 16.0 s, Bonsai 16.5 → 4.5 s (thinking off); restored = never-slept reply in 20 of 20 ([release note](releases/v11.18.4.md)) | A restored reply that differs from a never-slept one, or a restore slower than re-reading |
| Terminal context bar and running-command output | #318 (no switch) | Terminal suite 4,806 passed; screenshots in s12 | The owner's hand test |
| Scorer no longer passes a failed run | #311 | Saved failed LT1 run 9.21 → 2.90; blind three-model panel in s12 Phase 1 (the 9.21 → 2.90 pair: [release note](releases/v11.18.4.md)) | A known failed run scoring as a pass |

## Shelf

| Feature | Switch or PR | What was measured | Promotion test (runs × minutes, pass mark, control) | What would drop it |
|---|---|---|---|---|
| Safety reader covering files | `LEAN_QUARANTINE_FILES` (merged in #331, **off**) | Attack test, reader on, switch on: planted instructions carried out 17 of 189 → 0 of 189 (measured one review round before the merged head). Bonsai's false alarms 0 → 9 (one harmless task, meeting notes, in 9 of 27 harmless runs); Qwen4's 10 → 0 ([report](research/reader-fail-open-2026-12.md)). On main the reader ran with thinking on and flagged it 0 times; that thinking-off is the cause is plausible, not proven | First understand the meeting-notes false alarm (no GPU: read the 9 saved digests). Then Bonsai and Qwen4, s12's harmless file set (9 runs per carrier × 3 carriers = 27, reused as is; ~25 GPU-min), switch on vs off: pass when false alarms ≤ 1 of 27 per model and the 63 file attacks stay at 0 | False alarms that cannot be brought under 1 in 27 |
| Research workers and the agent team | `LEAN_RESEARCH_SWARM` (on main, **off**); worker-goal fix #338 merged | Never chosen unasked: 0 of 48 team-arm tasks. Asked, it formed in 12 of 12, all correct, at 3–4× the time | A task set where a single agent fails and the team succeeds: 6 such tasks × 2 models × 3 runs, team vs single agent; pass when the team wins on ≥ 4 of 6 at under 2× the time | No task found where the team beats one agent |
| Board for agents (`agent/lean/board.py`) | `LEAN_AGENT_BOARD` (**off**) | Nothing yet. When on, the tool adds about 290 tokens to each request and the titles at most about 150 | One agent finds something out, another needs it in a later chat: 3 jobs, board on vs off, 1 run each on Qwen4 for a first impression, 10 to be sure. Pass when the second agent looks things up again at least a third less often, the work is not worse, and at least half of the posts are opened by someone | Fewer than half of the posts opened, or no fewer repeated look-ups |
| Team reviewer | #322, unmerged. **Its switch `LEAN_TEAM_REVIEWER` defaults to on in the PR's code**; set it off before any merge | The reviewer call adds a median 5.9 s (max 8.0 s) on Bonsai; all 6 reviewed answers (7 calls) were already correct, so it never met a wrong answer to catch | Needs the team promoted first. Then 10 team answers with a planted wrong worker finding, reviewer on vs off: pass when it catches ≥ 7 of 10 with ≤ 1 false flag on 10 correct answers | Catches fewer than half |
| Skill tools | #332, unmerged, **no off switch** | Tools called when offered (6 of 9 docs tasks, 2 of 3 on D7); outcomes unchanged within noise; slower | Add an off switch first. Then the 9 docs tasks × 3 runs × 2 models, on vs off (~40 GPU-min): pass when success rises by ≥ 2 tasks per model at ≤ 10% more time | No outcome gain in that test |
| Chat visuals (inline SVG/HTML blocks) | #335, unmerged, `LEAN_CHAT_VISUALS` **off** | 20 requests × 3 models, 1 run: visual when due Bonsai 8 of 16, Qwen 3.5 0, Qwen4 0 (both drew with the side-panel tool instead). 0 network requests; 98 of 98 policy cases agree in Chromium. WebKitGTK, which the Linux app uses, untested | A prompt rule for inline vs side panel, then 3 runs per model with an off arm, and one render check in the Linux app's WebKitGTK: pass when inline is chosen on ≥ 10 of 16 due requests on two models, with 0 policy rejections | Models keep choosing the side panel |
| Background context shrinking (compaction between turns) | #339, **draft**, stacked on #313; background half only with `LOCAL_SIDE_SLOT=1` (off) | Per request nothing fell (1,983 / 2,373 / 2,301 re-read tokens). s12's first headline (19,181 → 2,870) was wrong | Runs matched on steps: 3 long tasks × 5 runs per arm, alternating, compaction vs main (~45 GPU-min, a proof): pass when re-read tokens per request fall ≥ 30% with the same pass rate | No per-request fall in the matched runs |

## On by default in code but unproven: owner decision needed

| Feature | Switch | What was measured | Choice |
|---|---|---|---|
| Learning (lessons from past runs) | `LEARNING_ENABLED` default **true**, `LEARNING_MODE` default **on** (`config.py`); up to 30 background reflections a day, each a model call | Learning on vs off, Qwen 3.5, 1 run: 9.25 / 9.33 vs 8.97 / 9.06 (fixed / main's judge), but lessons reached the prompt in only 6 of 23 held-out tasks (gate 80%), so no answer | Owner: switch it off (Shelf) until the matching question is answered, or keep it on. Earlier notes called it off; the code default is on. Promotion test after matching is fixed: 23 held-out tasks × 2 models, on vs control (`LEARNING_MODE=control`), pass when lessons reach ≥ 80% of tasks and the score gain beats the control by ≥ 0.2 |

## Dropped

| Feature | What was measured | Why dropped |
|---|---|---|
| Per-turn thinking rule (#333, closed 14 December) | Thinking high vs low on the development set, 3 runs each: 9.62 vs 9.61, low 28% faster (session 1b); the per-turn rule did not earn its place (s12 6b.1) | No gain over the fixed default |
| Qwen4's draft-ahead head on this machine | Out of GPU memory at start with today's split; +1,168 MiB; speed 36–42 tok/s against 33–43 without | Spends the last GPU memory for no speed |
| Tools loaded mid-turn appended at the end of the prompt | Re-read −82%, but the models used the new tools in 0 of 5 probes | The tools go unused. (At the end of the tool list: −24 to −26%, about 1,900 tokens per load, rare; not built) |
| The #269 approach (reuse project evidence, pin delegation attempts; PR closed 14 December) | 155.6 s of prompt reading against 19.1 s on main (12 December): editing earlier messages defeats the server's reuse | Measured worse |

## Candidates (not built in)

| Candidate | Result | Next step (owner's decision, 14 December) |
|---|---|---|
| Nanbeige4.3-3B | 8 of 8 development tasks at 16K vs Qwen 3.5 9B's 5, 1 run; 19 min on the hardest; doesn't fit EchoSpeak's prompt at 8K (#336) | Three runs, the held-out tasks and a time limit, in a later session |
| Parakeet (speech to text, CPU) | 0.51% word errors vs whisper's 2.21%, 3× faster, 4× the memory; synthetic audio | First real-microphone trial, in a later session |
| VelvetVoice (text to speech) | Twice Kokoro's speed; nobody has listened | None chosen |
| VisionPsy2-850M (screen reading, CPU) | 20 of 20 synthetic screens | None chosen |
