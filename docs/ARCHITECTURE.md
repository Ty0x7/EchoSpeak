# EchoSpeak architecture

Core architecture, with Code ownership refreshed against the 11.12 development stack
on 30 October 2026 UTC. For setup and day-to-day use see [GUIDE.md](GUIDE.md);
for what's next see [ROADMAP.md](ROADMAP.md). Older design documents are in
[archive/](archive/) and describe runtimes that no longer exist.

For current Code behavior, evidence-backed inbox state, and the T3 comparison, see
[Native Echo Code](research/native-code.md). [Echo Code](research/echo-code.md) retains
the historical foundation and subsequent implementation record. External Codex,
Claude Code and ACP execution is implemented in `agent/code_sessions.py` and
`agent/code_runtimes.py`; it stays outside the native Lean loop. The
[Codex handoff](CODEX_HANDOFF.md) records the open PR stack and remaining work.

**Direction from 10 November 2026:** [Harness-first](research/harness-first.md) ([visual](../artifacts/research/harness-first.html))
replaces the three-environment and hosted-harness direction. Echo becomes one assistant whose capability
profile follows the conversation's trusted project. The GUI and a terminal client share this backend.
Codex and Claude Code run beside EchoSpeak, not inside it. Linux credential storage is
`agent/credential_posix.py`.

**Current state, 17 November 2026** ([agent-first.md](research/agent-first.md),
[visual](../artifacts/research/agent-first.html)):

- **Unified mode is the default;** `ASSISTANT_MODE=environments` keeps the old layout.
- **A trusted project adds file and terminal tools to Echo;** it does not swap the assistant. Research
  safeguards (`lean/chat_run.py`) run in both profiles.
- **Every agent gets the same app facts** (`lean/app_facts.py`): the roster, its model, and the real commands.
- **Both interfaces describe conversations once,** via `GET /sessions/overview` (`agent/session_overview.py`):
  the terminal's ← session manager and the desktop's single list with All / Echo / Agents / This project.
- **Work records track what was asked to be created** (`lean/deliverable.py`).
- **Question cards can't offer permissions** (`lean/ask.py`).

The sections below predate this and still describe the `environments` routing in places.

## Environment ownership

`apps/backend/agent/environments.py:turn_environment` selects the live owner's Chat
or Code model identity; persistent agents, routines, guests and resumed agent work
keep their agent execution path. Native Code uses `lean/code_mode.py` for engineering
instructions and tools, the selected supported local model, the 11.11.5 verification
ledger, and Code's learning identity. It adds no AI supervisor or delegated team.
Chat retains its assistant behavior; Agents retains personas and coordination.

Code's inbox is a deterministic projection (`agent/code_inbox.py`). Native evidence
comes from StateStore's execution records and the existing approval broker. External
evidence comes from the external-session supervisor; it never enters native
verification or learning. Owner settle/snooze choices are stored with an activity
identity, and new activity invalidates them. They grant no authority, launch no
processes, and cannot hide a running turn, pending decision, or queued follow-up.
The existing API authentication/origin middleware protects the owner inbox routes.
The left sidebar presents a flat inbox, timed snoozes and optional Working shelf.
Explicit PR links can settle unchanged, clean, idle activity after a confirmed merge.

`code_tasks.py` dispatches owner-submitted background turns through the existing
`/query` harness and StateStore queue. It adds no model router or scheduler; it
limits native same-project writers because native Code shares the project folder.
`code_drafts.py` stores owner stashes and bounded images inside trusted projects.

Optional MCP control uses separate hashed, expiring and revocable project/agent
grants (`code_control.py`) and a local stdio bridge (`control_mcp.py`). Only the
exact `/echo-code/control/invoke` route uses these grants instead of owner API
authentication. It checks physical loopback, a local Host, no browser Origin,
and per-action scope; grant management still requires owner authentication.
Read only is the default. A control grant can submit through existing harnesses,
but cannot approve tools, launch external providers, change policy or merge.
This is cooperative application scope, not OS confinement. Remote HTTP MCP,
OAuth pairing, mobile access and multi-host execution are not implemented.

`code_usage.py` persists allowlisted provider-reported values. Workbench Usage
shows their scope/time, available account limits and local CPU/memory observations;
missing data remains unavailable. `code_diagnostics.py` exports a local allowlisted
triage report with no conversations, prompts, raw logs, credentials or upload.

The sections below describe native execution. Provider harnesses instead own their
tools, sign-in, native history, and session policy in their isolated worktrees.

For the combined dependency, child-process, untrusted-input and updater changes,
see the [October 2026 security implementation](research/security-audit-2026-10-25.md).

## 1. System overview

```mermaid
flowchart LR
  subgraph PC["Your PC"]
    direction LR
    subgraph Desktop["Desktop app (Tauri 2, Rust)"]
      Shell["Window shell<br/>main · settings · companion"]
      Super["Backend supervisor<br/>apps/desktop/src-tauri/src/backend.rs"]
    end
    UI["Web UI (React + Vite)<br/>apps/web/src"]
    subgraph Backend["Local backend (Python, FastAPI)<br/>apps/backend"]
      API["api/server.py + api/routes/*<br/>/query/stream · /lean/* · /media-runtime/*"]
      Lean["Lean runtime<br/>agent/lean/"]
      Tools["Tools<br/>files · terminal · web · memory · MCP"]
      Voice["Voice runtime<br/>agent/voice_runtime.py"]
      Store[("Data dir<br/>SQLite state · FAISS memory · settings")]
    end
    Docker["Docker sandbox<br/>(optional)"]
    LocalLLM["Local model server<br/>LM Studio · Ollama · llama.cpp · vLLM · LocalAI"]
  end
  Cloud["Cloud APIs<br/>OpenAI · Gemini"]
  Channels["Discord · Telegram · Twitch<br/>(optional bots, guest roles)"]
  GitHub["GitHub Releases<br/>latest.json + signed installer"]

  Shell --> UI
  Super -- "spawns, health + readiness checks" --> API
  UI -- "HTTP + NDJSON stream (loopback, session key)" --> API
  API --> Lean
  API --> Voice
  Lean --> Tools
  Tools -.-> Docker
  Lean -- "OpenAI-compatible chat API" --> LocalLLM
  Lean -- "OpenAI-compatible chat API" --> Cloud
  Lean --> Store
  Channels --> API
  Super -. "Settings › About: check + install update" .-> GitHub
```

- **Desktop shell.** `apps/desktop/src-tauri` is a Tauri 2 app with three windows: main, settings and companion. On launch, `backend.rs` reserves a free loopback port and generates a per-launch session key. It then starts the bundled backend (`backend-dist/echospeak-backend.exe`, a one-folder PyInstaller build) with `CREATE_NO_WINDOW`. It polls `/health`, then `/startup/readiness`, and only then shows the window. The backend is given the app's process id and exits when the app does.
- **Web UI.** `apps/web` is a single React app. In the desktop window it runs as `DesktopApp`; in a browser it runs at `/app` (the website lives at `/`). Both use the same `Dashboard` (`apps/web/src/index.tsx`), with chat and composer components in `dashboard/`, the Project sidebar in `components/`, and streamed messages in `lean/`.
- **Backend.** `apps/desktop/backend/echospeak_backend.py` is the packaged entry and `apps/backend/app.py --mode api` is the dev entry. Both serve `api/server.py`, which holds the app, lifespan and middleware and includes one router per area from `api/routes/`. The lean runtime is the only runtime: every source (app, voice, Discord, Telegram, routines) goes through `EchoSpeakAgent.process_query` → `run_lean_query`. `agent/core.py` (~1k lines) is the app object: model client, memory, soul, skill workspace, Project scope and the doctor report.
- **Updates.** `src-tauri/src/updates.rs` reads `latest.json` from the newest GitHub release (`tauri-plugin-updater`), verifies the installer's signature against the public key in `tauri.conf.json`, stops the backend, and runs the installer, which restarts the app. Publisher identity and updater verification are separate checks.
- **Models.** Every agent turn calls an OpenAI-compatible `/chat/completions` endpoint (`agent/lean/provider.py`). That's a local server or a cloud API, and each persona can name its own provider and model.

## 2. One message, from input to streamed reply

```mermaid
sequenceDiagram
  autonumber
  participant U as You (composer)
  participant FE as Web UI<br/>index.tsx · useLeanLive · liveReducer
  participant API as api/server.py
  participant S as LeanSession<br/>lean/runtime.py
  participant T as LeanTurn<br/>lean/loop.py
  participant M as Model endpoint
  participant X as Toolbox<br/>lean/toolbox.py
  participant DB as StateStore<br/>agent/state.py

  U->>FE: Send message
  FE->>API: POST /query/stream {thread_id, message, agent_id, thinking}
  API->>API: record user message, get agent for the Session
  API->>S: run_lean_query (worker thread, one turn per chat at a time)
  S->>DB: new Execution (turn) and user item
  S->>S: route: @mentions → model router → last speaker
  S->>T: run agent (system prompt: persona, rules, team, environment, memory)
  loop until the model answers without tool calls
    T->>M: stream_turn(messages, tools)
    M-->>T: reasoning / text / tool calls (streamed)
    T-->>FE: reasoning_delta · agent_token (NDJSON)
    opt tool calls
      T->>T: risky? → approval_request, wait for /lean/approvals/{id}
      T->>X: run tools (read-only ones in parallel)
      T-->>FE: tool_start · tool_end
      X-->>T: results (errors included) appended for the model
    end
  end
  T-->>FE: agent_done
  S->>DB: assistant_message item (text + full timeline + agent)
  S->>DB: finish Execution
  API-->>FE: final {runtime: "lean", messages}
  FE->>FE: commit streamed messages to the chat (same ids as live)
```

Details that matter:

- **Events.** Each NDJSON line is one event:
  - Run level: `run_start`, `routing`, `delegation`.
  - Per agent message (every one carries `message_id` and `agent_id`): `agent_start`, `step_start`, `reasoning_delta`, `agent_token`, `text_replace`, `tool_start`, `tool_end`, `approval_request`, `approval_resolved`, `memory_saved`, `token_usage`, `agent_done`.
  - Job level: `job_continue`, `run_outcome`.
  - The UI batches events per animation frame (`useLeanLive.ts`) and reduces them by `message_id` (`liveReducer.ts`).
- **What the agent knows it can use** (`lean/capabilities.py`).
  - The toolbox offers only tools whose Settings › Permissions switches are on: registry tools by their
    `policy_flags`, and lean-native tools (`file_edit`, `terminal`, `process_output`, `process_stop`) by
    `toolbox.NATIVE_POLICY_FLAGS`. Native tools are checked again when they run, since a switch can change
    mid-turn. (Through 11.9.3 the native ones ignored the switches.)
  - For the owner, the system prompt gets a "What you can use right now" section built in code from the live
    toolbox, the switches, Private/Offline mode (`privacy.decide`) and the agent's toolsets: what is ready,
    what is off and what turns it on, and when approvals apply. Guests never get it.
  - A call to a tool the turn doesn't have gets the same reason back ("not available right now: turned off
    in Settings › Permissions (Run terminal commands)… don't work around it") instead of "unknown tool".
  - Working rules and answer formats about specific tools (screenshots, research notebook, artifacts, cards)
    are left out of the prompt when those tools aren't offered (`prompt._for_tools`).
- **The loop never gives up on its own.**
  - Errors, bad tool arguments, denied approvals and repeated identical calls all go back to the model as tool results.
  - A call the user denied or the policy blocked is not asked for or tried again with the same arguments in
    that turn. After 3 failures in a row of one tool (any arguments), the result tells the agent to change
    approach (`fail_streak` event).
  - The loop ends when the model replies without calling a tool, when the user presses Stop (`POST /query/cancel`), or when it reaches `lean_max_iterations` (default 60). At that limit it stops honestly: `agent_done` carries `stop_reason: "max_steps"`, the message says what was done so far, and the UI shows **Continue**.
- **Context.** Two layers, so nothing is silently lost:
  - Across turns, `lean/summaries.py` keeps a rolling summary of each chat (the last 12 turns stay verbatim; older ones are folded in, 4 at a time, in the background). It goes into the system prompt as "Earlier in this chat".
  - Within a long turn, `_fit_context` first shrinks old tool results, then summarizes older steps into a progress note on the user message (`context_compacted` event, shown as a note in the chat), and only then drops the oldest messages.
- **Approvals** (`lean/approvals.py`) are needed only for these:
  - Deleting files.
  - Dangerous terminal commands, matched by pattern.
  - Messages that leave the machine.
  - Desktop control.
  - Destructive or MCP actions.
  - Terminal commands in the Docker sandbox need approval only to run on this PC instead, to use the internet, or to delete project files.
  - Sources without a UI (routines, Discord) never wait for approval; the tool is refused instead.
- **Policy check (Rule of Two)** (`lean/policy.py`). This runs in code before every tool call, outside the model.
  - Reading untrusted content marks the request as tainted. Untrusted sources: web search and fetch, email, channels, MCP tools, networked commands, files in the Downloads folder (project files are not). A failed result counts too, unless the failure is in EchoSpeak's own words.
  - Once tainted, external actions need approval, even with approvals switched off. External actions: sends, posts, MCP actions, desktop control, `memory_save`, host or networked commands.
  - Where nobody can approve, those actions are refused.
  - A call whose arguments contain a configured API key or token is always refused.
  - Untrusted results reach the model inside `<untrusted-content>` tags.
  - Each decision is logged to `DATA_DIR/security/tool-audit.jsonl`.
- **Local API guard** (`api/server.py` `_local_request_guard`): requests with a foreign `Host` header (DNS rebinding) and cross-site writes get 403.
- **Caller roles.** `process_query` resolves who is talking (`agent/adapters.py`): the app is the owner; Discord users are owner / trusted / public by id; Twitch and Twitter are public; Telegram is the owner only with an allow-list. Guests get look-up tools only (web, weather, sports, time, math, public project updates), with no memory recall, chat search or handoffs, and the system prompt tells the agent who it is talking to and through which channel.

- **Visual responses** (details in `docs/research/visual-responses.md`):
  - **Tool cards.** A tool can call `agent/lean/widgets.py` `attach()` to add a card built from its own data
    (weather, chart, products, media, sources, scores, artifact). The loop sends cards in `tool_end.widgets` and
    keeps them in the timeline, and the web app draws them with `apps/web/src/widgets/WidgetView.tsx`.
  - **Model blocks.** Fenced blocks the model writes (```` ```chart ````, `steps`, `timeline`, `comparison`, `stat`,
    `map`, `mermaid`, and `$$math$$`) are drawn by `RichMarkdown.tsx`. Anything invalid falls back to a code block.
  - **Images** load through `/lean/media`.
  - **Artifacts** (`agent/lean/artifacts.py`) open in `ArtifactPanel.tsx`. HTML and SVG run in a sandboxed iframe
    served from `/lean/artifacts/{id}/frame` with a CSP sandbox and a short-lived token.

## 3. Agent lifecycle

```mermaid
stateDiagram-v2
  [*] --> Announced: agent_start (message opens in the chat)
  Announced --> Thinking: model call
  Thinking --> Writing: text tokens
  Thinking --> Tooling: tool calls
  Writing --> Tooling: tool calls
  Tooling --> AwaitingApproval: risky tool
  AwaitingApproval --> Tooling: allow / deny (result goes to the model)
  Tooling --> Thinking: results appended, next step
  Tooling --> Sealed: delegate_to_agent (handoff)
  Sealed --> Thinking: teammate replied → continuation opens a NEW message
  Writing --> Done: reply without tool calls
  Thinking --> Done: Stop / step limit / error
  Done --> [*]: agent_done + saved as one message
```

- **Personas** (`lean/personas.py`): Echo (personal agent with core, web, live, terminal, vision, memory and skills), Jarvis (research and memory) and Glados (core, terminal, research and memory) are built in. Desktop control is a separate, optional toolset; Vision alone grants capture, not input. Their ids are still `scout` and `forge` (they were renamed in store format 2, so old chats, rooms and `@scout` mentions keep working). Custom agents are saved in `lean/agents.json`, each with its own instructions ("soul"), toolsets and optional provider and model.
- **Toolsets** (`lean/toolbox.py`) pick which registered tools an agent sees. Some tools are native to the lean runtime:
  - `memory_save`, `memory_search` and `chat_search` (full-text search over every past chat).
  - `delegate_to_agent`.
  - The coding tools in `lean/coding.py`.
  - The terminal in `lean/terminal.py`. Mode **auto** (default) uses the persistent `echospeak-sandbox` Docker container when Docker is running (project mounted at `/workspace`, network attached per command: ask / on / off) and host PowerShell otherwise.
- **Handoffs.**
  - `delegate_to_agent` closes the caller's message first. The teammate then runs with a fresh context: the brief plus your original message.
  - The caller's follow-up opens a new message below the teammate's reply. A follow-up with nothing to add is dropped.
  - Limits: nesting depth 2, at most 6 handoffs per user message, and no handing a task straight back to whoever delegated it.

## 4. Group-chat orchestration

```mermaid
sequenceDiagram
  autonumber
  participant U as You
  participant S as LeanSession
  participant E as Echo (room lead)
  participant Sc as Jarvis
  participant F as Glados

  U->>S: "@Jarvis @Glados which option?"
  alt every named agent uses the same model endpoint (fan-out)
    S->>Sc: announce (message 1)
    S->>F: announce (message 2)
    par independently, at the same time
      S->>Sc: brief + "answer for yourself only"
      Sc-->>S: answer A
    and
      S->>F: brief + "answer for yourself only"
      F-->>S: answer B
    end
    S->>E: merge: "where they agree / differ / what to do"
    E-->>U: Summary message (role = merge)
  else agents on different models (take turns)
    S->>Sc: user message
    Sc-->>S: answer A
    S->>F: user message + A + "agree in one line, correct, or add"
    F-->>U: answer B
  end

  Note over U,F: Without @mentions, one router call picks one or two agents,<br/>preferring whoever answered last for follow-ups.
```

- **Who answers** (`LeanSession._route`):
  - `@Name` mentions (up to 4).
  - `@all`, `@everyone` or `@team` picks every member. Four answer at most; the first reply names who was not asked.
  - Otherwise a short model call sees the roster, the last four messages and the last speaker. If that call fails, the last speaker answers.
- **Fan-out** (`_should_fan_out`, `_run_fan_out`) needs two or more agents named explicitly, and all of them on the same `(base_url, model)`. That way a local server never has to load two models at once. Messages open in the order named and are saved in that order, whichever finishes first. Settings: `lean_group_fan_out` and `lean_group_merge`, both on.
- **Work together** (`_run_discussion`; rooms with `mode: "discussion"`): Discuss (up to 3 short views, look-up tools only) → Decide (the lead calls `assign_tasks`: owned, checkable tasks on a shared task board, or answers a plain question) → Execute (each owner does its task and calls `complete_task`; every tool call is recorded as evidence) → Verify (the completion check reads the request, the board and the tool log) → Continue (what's missing becomes a new task). Before "done", if a tool changed something, a member who didn't make the last change gets a look-only turn (`lean/group_check.py`): `report_check` is refused until that turn has opened the work itself, and what it finds becomes a task for whoever made the change. The closing line names the checker and what it opened ("Checked by Echo: read counter.py."), or says why there was none. `max_messages` (15/30/60, default 15; older caps of 12 or less get 15, and so does a 30 saved before `rooms.json` version 2, when every room was saved with it) limits the turns of members on a paid model, checks included. The short completion check goes to a local member when there is one; made by a paid member it counts as one. When the limit stops the group, its board is saved with the message (`group_work` in the execution metadata), and "continue" goes straight on with the open tasks and the changes nobody has checked yet. Local members have no limit in the owner's chats, and automations keep a limit on every turn. The group stops after two rounds in which no planned task was finished and no tool did anything new. A verified finish ends with Echo's wrap-up. See `docs/research/harness-review.md`.
- **Finishing the job** (`lean/job.py`, `LeanSession._close_job`). A text answer ends an agent's *turn*. Only `complete_task(summary)` ends the *job*.
  - Each request in a room gets a `Job`: the goal, sub-tasks opened by `delegate_to_agent` or `assign_tasks` (with owner and status), the evidence (every tool call: what ran and whether it worked), and a round and token count.
  - After the responders, `_judge` checks the job:
    - Any sub-task still open means it isn't done; one marked done with no successful tool call, when it needed work, is reopened.
    - Otherwise a reviewer call (thinking off) compares the request with the task board and the tool log. If its answer can't be read, the evidence decides.
  - If the job isn't done, the agent the reviewer names continues with a `[System]` brief (`job_continue` event).
  - The owner's own group has no round or token ceiling while it acts; it stops when it is stuck (`lean/stuck.py`) or only talks past `group_max_rounds` (8). Automations and helpers also stop at `group_token_budget` (200k). Every group stops after two near-duplicate replies, or after two rounds without progress (no new successful tool call or finished task; for questions, no new answer).
  - The `run_outcome` event ("✓ Done: …" or "Stopped: …") is stored in the execution metadata.
  - In every turn, a promise guard in `LeanTurn` re-prompts replies like "I'll do it" that come with no tool call.
- **Board** (`lean/board.py`, off: `LEAN_AGENT_BOARD`): posts agents leave for each other, one board per project, or per group chat without one. One tool, `board` (list, read, post, answer, close). A post has a title, at most 1,000 characters and links; 3 posts per agent per message, 50 open per board, no duplicates, credentials removed before saving. An agent that starts sees at most five titles, never the text; an answer to its own post comes first. A post wakes nobody and gives no permission. A post written after outside text was read is marked: its title stays hidden until it is opened, and opening it taints the reader's request like the page would. The posts are the `posts` table of `coordination.json`; closed ones go after 30 days, and a board goes with its project or group. The owner's side is `GET`/`POST /lean/board` and the Board tab (`apps/web/src/widgets/Board.tsx`); the owner writes as `@owner`, an id no agent can have. A post for the owner without their answer is `board_question` in `/sessions/overview`, which the desktop app shows under Needs you.
- **Rooms** (`lean/rooms.py`) are ordinary Sessions with an agent list, `mode` and `max_messages` (`lean/rooms.json`), so history, reload and memory work the same as in a one-to-one chat.

## 5. Voice and wake

```mermaid
flowchart LR
  Mic["Mic button / voice mode<br/>voiceTransport.ts (Web Audio capture)"] -- "WAV, base64" --> STT["POST /media-runtime/voice/transcribe<br/>api/routes/media_runtime.py"]
  STT --> Pick{"voice_runtime.py<br/>provider status"}
  Pick -- configured --> FW["faster-whisper (local)"]
  Pick -- configured --> WC["whisper.cpp (local)"]
  Pick -- API key --> OA["OpenAI audio"]
  FW & WC & OA --> Tx["Transcript → normal chat message<br/>(same /query/stream path)"]
  Tx --> Reply["Agent reply"]
  Reply -- "read aloud / voice mode" --> TTS["POST /media-runtime/voice/synthesize"]
  TTS --> SAPI["Windows SAPI"] & Piper["Piper (local)"] & OAT["OpenAI audio"]
  SAPI & Piper & OAT --> Play["LocalVoicePlayback<br/>(clip played in the app)"]
  Wake["Wake toggle<br/>WakeListener (energy VAD)"] -- "short WAV bursts" --> WK["POST /media-runtime/voice/wake<br/>local faster-whisper"]
  WK -- "heard Echo" --> Mic
  Setup["Settings › Voice<br/>POST /media-runtime/voice/setup"] -- "downloads + activates" --> FW
```

- Speech-to-text runs on the backend. If no local Whisper model is configured and there's no API key, transcription is reported as unavailable instead of falling back silently.
- "Voice" mode loops: listen, send, speak the reply, listen again. "Read" reads replies aloud without the mic.
- **Guided setup** (`agent/voice_setup.py`): Settings › Voice downloads a faster-whisper model (tiny 75 MB, base 145 MB, small 480 MB) from Hugging Face into `<data dir>/voice/models` and makes it the speech provider. The model is loaded once and cached.
- **Wake word.** With **Wake** on, the browser listens for short bursts of speech (energy threshold, 0.35–3 s) while idle and sends each to the backend, which transcribes it locally and checks the first words for the wake word ("Echo" by default, common mishearings included). A hit starts normal listening. Nothing is sent anywhere else. PersonaPlex (full-duplex) is still a disabled option.

## 6. Data and persistence

| What | Where | Format |
| --- | --- | --- |
| Data dir | Desktop: `%LOCALAPPDATA%\ai.echospeak.desktop\runtime`. Dev: `apps/backend/data`. Override: `ECHOSPEAK_DATA_DIR` | folder |
| Settings | `settings.json` (secrets in `settings.secrets.json`) | JSON |
| Sessions (chats) | `threads.json` | JSON |
| Turns, messages, tool runs, approvals | `phase3/state.db` (`agent/state.py`): `records` (one row per approval, execution, thread state, item, tool run), `events` (last 2,000), `message_search` (FTS5 over every chat message). Pre-10.0 JSON files are imported once and left as a backup | SQLite (WAL), changed rows only |
| Agent messages | `assistant_message` items: `text`, `agent_id`, `message_id`, the full `timeline` (thinking, tools, approvals), `delegated_by`, `role`, `stop_reason` | `records` rows, kind `items` |
| Chat summaries | `lean/summaries/<session>.json` (`agent/lean/summaries.py`) | JSON |
| Learning | `learning/experience.db` (`agent/learning/store.py`): `episodes` (pruned at 5,000), `lessons`, `lesson_events` (before/after snapshots), `reliability`, `reflections` (queue), `agent_settings` (pauses). Deleting it resets learning only | SQLite (WAL) |
| Voice models | `voice/models/faster-whisper-<size>/` | CTranslate2 |
| Custom agents, group chats | `lean/agents.json`, `lean/rooms.json` | JSON |
| Memory | `memory/` (FAISS vector index + items), `memory_files/` (`agent/memory.py`) | FAISS + JSON |
| Routines | `routines/` (`agent/routines.py`) | JSON |
| Projects | `<data dir>/projects/*.json` in every mode (pre-10.0 dev projects in `apps/backend/projects/` are copied over once) | JSON per project |
| Logs | Desktop: app log dir, `backend.log` (rotates at 10 MB, keeps 5) | text |
| UI preferences | Browser `localStorage` (sidebar split, toolbar state …) | per device |

Reloading a chat calls the Session timeline (`StateStore.session_timeline`). Each saved agent message is rebuilt from its timeline (`messageFromTimeline`), so a reloaded chat shows the same messages, order, thinking and tool rows as the live run.

## 7. Key directories

| Path | Owns |
| --- | --- |
| `apps/desktop/src-tauri/src/` | Window shell (`lib.rs`), backend supervisor (`backend.rs`), updates (`updates.rs`), window state, single instance |
| `apps/desktop/backend/` | Packaged backend entry, PyInstaller spec, `--self-check` |
| `apps/desktop/scripts/` | Desktop packaging and release tooling |
| `apps/backend/api/` | `server.py` (app, lifespan, middleware), `deps.py` (agent pool, model binding, stream runner), `auth.py` (loopback, API key, host and origin checks), `routes/` (chat, sessions, projects, memory, settings, capabilities, channels, gateway, system, lean, media, media_runtime) |
| `apps/backend/agent/lean/` | **The agent runtime:** loop, session/routing/fan-out, provider client, toolbox, approvals, prompt, personas, rooms, coding tools, terminal, automations, settings |
| `apps/backend/agent/learning/` | Learning from verified experience: episodes and grading, reflector, curator, playbook, profiles, reliability (see "Learning (11.0)" below) |
| `apps/backend/agent/state.py` | Durable turns, items, tool runs; Session timeline projection |
| `apps/backend/agent/tools.py`, `tool_registry.py` | Registered tools (web search, files, desktop, integrations) used by toolsets |
| `apps/backend/agent/memory.py` | Long-term memory (FAISS) |
| `apps/backend/agent/voice_runtime.py`, `voice_setup.py` | Voice provider detection and selection; guided Whisper download and the wake check |
| `apps/backend/scripts/eval_gemma.py` | The 20-prompt evaluation against a live backend and model |
| `apps/backend/scripts/eval_learning.py` | Learning ablation: learn / held-out task families under learning on, off and control |
| `apps/backend/agent/core.py` | `EchoSpeakAgent`: model client, memory, soul, workspace and Project scope; `process_query` is the one entry for every channel and hands the turn to the lean runtime |
| `apps/web/src/index.tsx` | Dashboard: Session state, history load, streaming glue and workspace layout |
| `apps/web/src/dashboard/` | Chat timeline, composer input and controls, provider/voice hooks, history projection |
| `apps/web/src/app/` | Split out of `index.tsx`: shared types, tool display helpers, fetch helpers and store, global CSS, chat bubble and activity cards |
| `apps/web/src/lean/` | Agent messages, live reducer, status pill, mention menu, roster, dialogs, styles |
| `apps/web/src/components/` | Sidebar (`ProjectSidebar.tsx` + `sidebarSections.ts`), Echo face, avatar |
| `apps/web/src/settings/` | Settings app |
| `apps/web/src/site/` | Website |
| `docs/` | `GUIDE.md`, `ARCHITECTURE.md`, `ROADMAP.md`, release notes, research reports, and the archive |

## 8. What to work on next

See [ROADMAP.md](ROADMAP.md).

## Learning (11.0)

Agents improve from verified experience by writing and reading advisory text. Weights, prompts' rules, policy,
approvals, toolsets, settings, tests and code are never changed by learning.

```mermaid
flowchart LR
    R[Owner request finishes] --> E[episodes.py: grade V0-V4, tamper, taint]
    E --> S[(experience.db)]
    E --> Rel[reliability.py: tool and provider counts]
    E --> Q[reflection queue]
    Q -->|idle, daily cap| Ref[reflector.py: agent's own model, contrastive, JSON]
    Ref --> C{curator.py: code decides}
    C -->|refused| X[dropped]
    C -->|untrusted, tampered, outward| P[pending_review: owner]
    C -->|ok| L[probation]
    L --> PB[playbook.py: matching lessons]
    PB -->|shown| A[attribution: wins / losses]
    PB -->|held back at random| H[control: held_wins / held_losses]
    H --> A
    A -->|3+ wins, 75%+, not worse than control| Est[established]
    A -->|3+ losses, under 40%, or clearly worse than control| Ret[retired]
    F[Worked / Didn't work] --> A
```

- **Randomized holdout.** `playbook.holdout` holds back a matching lesson 20% of the time (10% when
  established, never an owner-written one). The episode records it in `lessons_withheld`, and its checked
  result counts as the lesson's control (`held_wins`, `held_losses`): the same kind of task, picked by the
  same selection. With 3+ control results, a lesson that does no better than its control stays unproven,
  and one whose win rate trails the control's by more than 25 points is retired (or an established one
  demoted). Reason: wins alone also accrue to lessons that ride along on tasks the agent would have done
  anyway, and self-written playbooks can score below no playbook (arXiv 2610.18427). Few owners repeat a
  task kind often enough for this to decide quickly, so with fewer than 3 control results the old rules
  apply unchanged.

- **Hook points.**
  - `LeanSession._build_turn` asks `learning.prepare_turn` for the playbook section and reliability notes
    (owner turns only).
  - `_model_route` and `_roster_line` append `learning.track_record`.
  - `_run_locked` calls `learning.record_request` after `update_execution`.
  - `run_web_search` reorders providers in auto mode with `reliability.provider_order` and records each
    provider attempt.
- **Grading** reads only the run's own records: timeline tool items (with the redacted `target`), stop reasons
  (`unverified_claim`, `promise_unfulfilled`, `max_steps`), turn errors and the job outcome.
  - A check counts only after the last successful change.
  - Memory and soul writes verify themselves by reading back from disk.
  - Background commands still running don't count as checks.
- **Trust.**
  - An episode is untrusted when the request read outside content (the policy taint list).
  - Lessons from untrusted or unexpectedly tampered episodes, or that mention outward actions, start
    `pending_review`. No agent reads them until the owner approves.
  - The reflector sees tool output only inside `<untrusted-content>`.
- **Owner control.**
  - Every lesson change is a `lesson_events` row with before/after snapshots.
  - Rollback restores the snapshot before any event, deletions included.
  - Owner edits pass the same `curator.vet` rules.
- **Proof.** `scripts/eval_learning.py` compares held-out pass and false-success rates under on, off and
  control (same-size unrelated notes). Reviews are capped at 0 while testing so every mode sees one playbook.
- **Not in 11.0:**
  - promoting lessons across agents (team playbooks);
  - skill proposals from repeated lessons;
  - pinned research evidence;
  - outbound A2A learning.

  See [ROADMAP.md](ROADMAP.md).

## Reliability additions (10.4.0)

- Cloud catalog access and selected-model inference are separate operations. Explicit
  response checks use `ChatClient` without tools or saved-settings mutation.
- Research uses the existing `ResearchNotebook` SQLite store. Session-scoped APIs
  feed the right-side Research tab; physical TTL cleanup runs on startup, hourly and
  on reads. No web material is automatically promoted to personal memory.
- Native Live mic uses an authenticated, origin-checked WebSocket for bounded 16 kHz
  PCM input. Capture buffers the first response and creates a durable voice transcript.
  A single-use, short-lived handoff binds that response to the normal voice request,
  exact model, history, persona, project, permissions and tool schemas. Capture executes
  no tools; the ordinary governed Lean loop processes calls. Output PCM is streamed
  through the existing chat event channel and scheduled by Web Audio at 24 kHz.
  Session resumption sends the provider handle without replaying user input or tool
  results; unavailable resumption fails explicitly.
- Managed local generation selects a GPU by UUID and chooses a compatible pinned
  ComfyUI runtime. Downloads resume with HTTP Range/ETag and final SHA-256 validation.
  A CUDA operation, node/model validation and explicit small render test cover distinct
  readiness stages. Torch remains isolated in the optional ComfyUI runtime.
- Release scripts optionally sign the backend, app and installer with Windows
  Authenticode before updater signing. They verify publisher identity/timestamp when
  configured and always cryptographically verify updater artifacts against the shipped
  key. Size reports distinguish installer bytes, installed app files and optional models.

- `query_journal.py` persists ordered transport frames for two days. A detached queue
  collector owns output and cancellation cleanup; HTTP streams are non-destructive
  readers. Request ID plus chat and request fingerprint prevent duplicate submissions.
  The existing execution store still owns tools, approvals and chat history. Reconnect
  uses cursors; backend restart marks interrupted runs rather than replaying actions.
- Creation recovery polls saved provider identities through existing adapters and job
  storage. It never calls submission endpoints when a remote ID exists. Image edits
  use scoped, hash-verified media references and register new immutable assets with
  parent IDs in existing asset settings; local edits use a built-in ComfyUI graph.
- Research links resolve against the chat notebook before opening a passage in the
  shared panel. Notes/export remain temporary or explicitly exported. Project briefs
  and explicitly saved evidence reuse project metadata; web evidence is escaped and
  wrapped as untrusted content in subsequent project prompts.
- Setup reuses Settings sections and delegates supported model downloads/loading to
  running Ollama/LM Studio APIs. The final inference check is independent of catalog
  access. Completion precedes first-chat creation; no request is automatically sent.
- Windows GUI-subsystem builds hide the host console. Native NSIS post-install hooks
  repair standard shortcuts with known installation targets; the host does not launch
  shortcut-repair shells. Permanent startup import failures stop bounded crash recovery.
  Distribution always verifies updater signatures. Configured or explicitly required
  Windows publisher signatures are verified separately.
