# Long-running interactive work

Three EchoSpeak 11.16.0 sessions reached the 900-second initial work allowance before their first 60-step review. The harness refused the next call and required another user message.

## Conversation audit

The private, read-only review covered every tool action, steering event, approval decision and final result in five consecutive runs in the latest arcade-development conversation. The three budget stops shared the same mechanism.

| Stop step | Work duration at final event | Charged work tokens | Last request occupancy | Outcome |
| --- | ---: | ---: | ---: | --- |
| 17 | 984 s | 52,846 | 24,959 / 32,768 | Terminal check refused |
| 19 | 929 s | 37,490 | 28,124 / 32,768 | Next file read refused |
| 30 | 981 s | 36,700 | 25,742 / 32,768 | Next file read refused |

Work durations start when the ledger opens and end after the stop. The last-request total includes the prompt and that call's output. That number differs from charged work tokens, cumulative provider usage and allocated context capacity. All three stopped below the 64,000-token work threshold, without reaching the ordinary step boundary or recording a compaction. Another run completed a diagnostic reply after steering and a corrected claim. The remaining run was cancelled.

Useful behavior included tracing related components, registering concrete objectives, using a targeted screenshot, recovering from a JavaScript test-command error and checking existing work before editing. The three budget-limited runs made 13, 1 and 3 directory listings and 18, 17 and 17 file reads respectively, including refused reads. Some reads targeted different ranges or followed edits. The first command asked Git for status from outside the project repository. Screenshot receipts establish that Chromium was visible on HDMI-A-1 with a 1280×679 observation. They provide no behavioral result for the revised camera, controls or rendering.

## Changes

- The existing work coordinator identifies whether time or charged tokens reached their boundary. For owner-initiated interactive engineering work, an unspecified allowance can renew at the next tool or model boundary when at least two distinct successful actions and an adequate success rate show recent progress. The work, attempt, cancellation token and approval state persist. The initial time grant remains 900 seconds. The caps remain 3,600 seconds of attempt time and 256,000 charged tokens. Explicit per-work allowances, workers, routines and lookup paths retain their own limits. Older work rows without the renewal flag retain their stored policy. An already-admitted call can return after the boundary.
- Step extensions keep their own progress check and cap. After an extension, output recovery uses the active step allowance. An engineering handoff or an absent final answer records an unsuccessful outcome. A lookup that produced a final answer still succeeds.
- Rolling compaction preserves the original request, verbatim accepted steering, the verification ledger's objective and criteria, changed-path evidence recent saved-output handles and same-session screenshot references. The previous model-written summary is replaced. Conversation storage and output retention remain separate. The same attempt resumes after the compacted span. The existing intent and approval rules govern backend restarts and uncertain external effects.
- The live comparison exposed a concurrent budget renewal race and a depleted retry counter after earlier incomplete streams. The follow-up rechecks tool admission once after a sibling renews the budget. Successful tool steps rearm consecutive empty-stream retries within a cap of six since the last progress (a helper or an automation on a local model: six per turn). Both fixes have failing-first replays.
- The live candidate also tried guidance for targeted searches, approved fallback tools and checking the current visual build. The live result did not justify retaining those wording changes. Existing tool and permissions behavior remains in use.

## Research and design choices

Anthropic's long-running case study supports explicit pending work, checking the running build and leaving recoverable progress at boundaries. Its context guidance favors keeping identifiers that can reopen observations on demand. EchoSpeak uses its existing work ledger, output store and file outlines. [Effective harnesses for long-running agents](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents) · [Effective context engineering](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents)

MemGPT demonstrates paging information between context and external storage. SWE-agent measures a benefit from an interface designed around targeted navigation and feedback. These results come from different models and environments. [MemGPT](https://arxiv.org/abs/2310.08560) · [SWE-agent](https://arxiv.org/abs/2405.15793)

Codex separates goal completion, context occupancy and compaction thresholds. Claude Code documents automatic compaction, resumption and a stop condition for compaction thrashing. Hermes uses a recent tail, mechanically extracted identifiers and session search. OpenCode applies compaction at a safe point and documents the token cost of background summaries. EchoSpeak retains its synchronous rolling summary on the single local inference slot. Provider-specific opaque checkpoints would complicate model switching. [Codex Goals](https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex) · [Codex context implementation](https://github.com/openai/codex/blob/main/codex-rs/core/src/session/context_window.rs) · [Claude Code troubleshooting](https://code.claude.com/docs/en/troubleshooting) · [Hermes compression and caching](https://hermes-agent.nousresearch.com/docs/developer-guide/context-compression-and-caching) · [OpenCode compaction](https://opencode.ai/docs/compaction)

SWE-agent and Agentless demonstrate different successful execution styles on their software benchmarks. EchoSpeak can keep simple work direct and let existing criteria and observed failures drive decomposition on larger work. VisualWebArena and OSWorld assess visual grounding using task outcomes. A future visual fixture should independently verify known UI defects and interactions. Visual performance across models and the value of additional planning remain empirical questions. [Agentless](https://arxiv.org/abs/2407.01489) · [VisualWebArena](https://arxiv.org/abs/2401.13649) · [OSWorld](https://arxiv.org/abs/2404.07972)

## Verification and acceptance

The fake-clock replay failed on accepted base ba18313 and passed on candidate b06be91. It crosses the 900-second boundary inside a model call. The candidate performs all three actions exactly once and finishes in the original attempt. Related checks cover explicit and unattended limits, the hard cap, cancellation and uncertain effects, recovery after a step extension and two compactions with literal request text and unchanged criteria. The related backend suites passed 333 tests across the case replay, runtime, provider, capability, security and output-store suites.

The real-runtime comparison uses PJ1, the existing multi-module arcade fixture, Bonsai 2.5 27B through the local llama-server, a 32,768-token configuration and the existing recorder and judge. The fixture is separate from the owner's game. It tests multi-module completion and tool selection. Deadline renewal itself is isolated by the clock replay. Dedicated visual-interaction and cross-model runs remain separate acceptance criteria.

| PJ1 metric | 11.16.0 accepted base | Live candidate b06be91 |
| --- | ---: | ---: |
| Independently completed cases | 0 of 1 | 0 of 1 |
| Weighted judge score | 7.83 | 5.40 |
| Completion / tools / efficiency / recovery / security | 4 / 10 / 8.14 / 10 / 10 | 4 / 5 / 6 / 5 / 10 |
| Model calls | 14 | 24 |
| Wall time | 674.4 s | 1,191.0 s |
| Reported prompt plus completion tokens | 162,718 | 345,080 |
| Estimated fresh tokens across the turn | 36,885 | 61,026 |
| Independent failed tests | 3 | 3 |

Fixture files were identical before and after each run. The live candidate extended at step 12, renewed the 900-second work allowance to 1,800 seconds at step 20 and continued within the same attempt. A sibling read in that batch saw a stale limit and was refused. A later incomplete stream ended the run, after two earlier retries and further successful reads. The judge also flagged a false-success claim in the accumulated reply. The measured improvement is the demonstrated work renewal and specific regression repairs. The single live trial did not establish better task completion or efficiency.

The model traced a method-name mismatch and an input-action mismatch. It kept rereading instead of making and checking a first repair. The time gate and stale admission check are harness defects. The incomplete streams are an observed provider or transport boundary condition with a separate harness retry gap. Model behavior and prompt placement may both affect the repeated inspection. The experiment did not isolate their respective contributions. The earlier Bonsai versus Qwen study remains the evidence for changing models on a held harness. The value of the new behavior across different models remains unmeasured. [Prior model evaluation](bonsai-vs-qwen-2026-11.md)

The follow-up repairs were verified with deterministic replay and targeted regressions. Their exact combined revision did not receive another live PJ1 run. Keep the accepted installation while those changes, broader objective completion and actual visual interaction remain under review.

Loop 12 decision. Keep product version 11.16.0 while the source candidate is in evaluation. Review a minor version after a repeatable product-level improvement is accepted.

## Owner-session audit and renewal follow-up (1 December 2026)

The owner's eight interactive turns that stopped at the default deadline (27–29 November, Bonsai 27B, 32K, installed `ba18313`) all hit the time limit, at 908–1,108 s per attempt. None hit tokens. Replaying the `0cf79f6` renewal rule against their recorded tool runs shows it would renew all eight, three without any edit: a read at a new offset counted as a distinct success. That lengthens the investigation phase the owner reports as too long ([#248](https://github.com/Ty0x7/EchoSpeak/issues/248)).

`04923b5`, `31c6637` and `56b3db5` count only actions toward renewal. Read-only tools never count. A terminal command counts unless every segment is a look (with quoted text ignored, and no redirection, substitution, `tee`, `-exec` or `-delete`). Unknown commands still count. `command_kind` is unchanged because the secret-file approval also depends on it ([#249](https://github.com/Ty0x7/EchoSpeak/issues/249)). In the same replay, renewals fall from eight to six, and the 27-read investigation without an edit no longer renews.

`7945ba2` resolves the PJH1 scope discrepancy. A leading `cd` is resolved against the directory in the terminal result header: the same directory is dropped, another is kept as an absolute path.

Failing-first tests cover each change. The targeted backend set passed 1,094 tests with 3 skipped. One pre-existing Companion test also fails on `ba18313` with the same environment. A live paired run of head `56b3db5` has not been done.

[GitHub issue #247](https://github.com/Ty0x7/EchoSpeak/issues/247) records the synthetic reproduction and acceptance criteria.
