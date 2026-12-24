# EchoSpeak guide

How to install EchoSpeak, set it up, and use it day to day. For how it works
inside, see [ARCHITECTURE.md](ARCHITECTURE.md). For what's next, see
[ROADMAP.md](ROADMAP.md).

## 1. Install

EchoSpeak runs on Linux today. Windows is coming later; the parts of this guide that
name Windows describe the Windows app.

### Linux desktop app

1. Build the package for your system (AppImage, DEB or RPM) and install it, following
   the [Linux guide](../apps/desktop/LINUX.md).
2. Open EchoSpeak. Setup looks at your PC (graphics card, memory, disk space, and the
   models already there) and suggests one model that fits. It says the size and licence,
   and downloads nothing until you click. Local models run in Ollama or LM Studio, which
   you install yourself. **Other ways** has the other models on your PC and your own cloud
   key, which costs money. Then you choose what Echo may do and what may leave your PC;
   the safe choices are already set. Extras can wait. **Start chatting** opens your first
   chat once the model has answered a short test.
   You can close setup half-way and go on later, or open it again in **Settings › General**.
3. Linux builds do not update themselves. The Linux guide has the steps to
   [update](../apps/desktop/LINUX.md#update) and to
   [go back to an earlier version](../apps/desktop/LINUX.md#go-back-to-an-earlier-version).
   **Settings › About** shows the version you have.
4. The `echospeak` terminal command is [installed separately](../apps/terminal/README.md#install).

### From source

You need Python 3.11 or 3.12 and Node.js 18+.

```bash
# Backend
cd apps/backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py --mode api           # http://127.0.0.1:8000

# Web app (second terminal)
cd apps/web
npm install
npm run dev                        # http://localhost:5174/app
```

On Arch or CachyOS (PEP 668), install with `./.venv/bin/python -m pip install -r requirements.txt`.

On Linux, `scripts/install.sh` does these steps for you. It needs git and a `python3` that is 3.11 or 3.12,
installs into `~/.local/share/echospeak-app` (or the folder in `INSTALL_DIR`) and writes a `start` script there.
Run it again and it moves the previous copy aside instead of deleting it. Chats and settings stay in that old
copy; they are not carried over.

## 2. Pick a model

Cloud providers have two separate checks in **Settings › Models**. **Check catalog**
loads model IDs available to the key; it does not prove the selected model responds.
**Test response** checks a small reply and a harmless two-tool round-trip through
the same adapter as chat. It never runs file, terminal, media or external tools.
The test requests may incur an API charge. Authentication, billing, quota, permissions and model
compatibility errors need different fixes; follow the displayed provider message.
Pick a model from the provider's list. For an ID the list doesn't show, choose
**Use a custom model ID…** and enter the exact API ID, not a display name. Specialized
image/video models belong in Creations. In the chat, the provider menu groups apps on
this PC and cloud providers; switching provider brings back the model you saved for it.

EchoSpeak talks to any OpenAI-compatible chat endpoint. Set it in **Settings › Models**.

| Option | What you need |
| --- | --- |
| **LM Studio** (tested default) | Install [LM Studio](https://lmstudio.ai), download a model (Gemma 4 E4B works well), start the server. EchoSpeak finds it on `localhost:1234`. |
| **Ollama** | Install Ollama and pull a model. EchoSpeak finds it on `localhost:11434`. |
| llama.cpp, vLLM, LocalAI | Point **Models** at the server's address. |
| **OpenAI** or **Gemini** | Paste an API key under **Models › Cloud**. |

On first run EchoSpeak checks which local servers are running and picks one. Each agent can
use its own model (**Settings › Agents**), so a small local model can chat while a bigger one codes.

## 3. Chat

- **New chat** in the sidebar (Ctrl+N in the desktop app) starts a Session with Echo. Before the first message, the line
  above the text box chooses who answers; after it, who answers stays the same. The project is beside **Permissions**
  under the text box, before and after the first message: click it to change it, or the cross to take the chat out. **Agents** shows each
  agent, what it is doing and all its chats: an agent can have many, and its check-ins arrive in the main one. Every Session keeps its own history,
  summary and model.
- Echo keeps working (calling tools) until the task is done. If a long task reaches the step
  limit it says what it finished and shows **Continue**.
- **Stop** ends a run at once. Messages you send while Echo is busy wait in a queue and run next.
- Search every past chat from the sidebar. Echo can search them too (`chat_search`).
- Use **Copy** beneath a prompt or reply. Replies also have **Read aloud / Stop reading**.
  Prompts have **Edit** and **Retry**: continue in a new chat from before that prompt,
  keeping the original chat and its later messages. Completed history, the selected
  model, project and group members carry forward; past tools are not run again and
  approval grants are not copied. Stop an active chat before retrying it.
- New chats get a topic title after the first reply. This uses a small additional
  request to the selected chat provider; manually renamed chats keep your name.
  Live-only models keep the cleaned-up fallback title.
- **Appearance:** New profiles start in the dark theme. Saved Light, Dark or Match system choices remain in use. Change appearance in
  **Settings › General › Appearance** (or on setup's Extras page); every window switches together.
- **Think** and effort controls follow the selected model and adapter. Unsupported
  thinking controls are disabled. Models that always think cannot turn thinking off.

### Talking to an agent while it works

- The box stays usable while an agent works. **Enter queues a follow-up**: it waits above the box
  and runs as its own message when the current reply ends. Edit or remove it before then.
- **Steer** (the button, or **Ctrl+Enter**) adds to the work in progress. The agent reads it at its
  next step (never in the middle of a command or search), keeps what it has already done, and the
  message shows "You added: …". If it had already finished, the steer is queued instead.
- **Stop** stops the reply and pauses the queue: queued messages wait for **Run next** or your next
  message instead of starting by themselves.

### Research workers (off by default)

- **Settings › General › Research workers** lets an agent send up to six read-only workers to look
  up separate questions at the same time ("compare these four laptops"), then write the answer
  itself from what they found. Workers can only search and read; they never edit files, send
  anything, appear in the chat or ask you for approval.
- A **Research workers** card under the reply shows each worker's question, status, steps, the
  sources it actually opened and its time. Open a row for its findings. Stop stops every worker.
- They share one token budget per request and run one or two at a time on a local model, up to
  four on a cloud model. They're off by default because they only pay off for broad research,
  and mostly on capable models. Run `python scripts/swarm_bench.py` with your model to see whether
  they help you.

### Agents and group chats

- Built-in agents: **Echo** (everything), **Jarvis** (research and memory) and **Glados**
  (coding and terminal). Add your own in **Settings › Agents**: name, instructions,
  which tool sets it gets, and an optional model.
- Agents hand work to each other. Mention one with `@Jarvis`; mention several, or `@all`, to
  hear from each.
- **New group chat** creates a room with chosen agents. Turn on **Work together** to have them
  plan, split the work into tasks, do it, and keep going until a check confirms it's done.
  Every task has one owner. When something was changed, another agent opens it before the group
  says done, and the closing line names who. Local models have no turn limit; the group stops
  after two rounds in which nothing moved, and says why. When a member uses a paid model you
  choose how many turns paid members get per message: 15 to start with, or 30 or 60.

### The board

- Agents can leave short notes for each other in a project or a group chat: a finding, a question or a handover. It is off
  at first. Open the side panel in such a chat, choose **Board** under the **+** and click **Turn on**.
- The **Board** tab lists every note. Click one to read, answer, close or delete it, or click **Write** for your own.
- A question for you puts its chat under **Needs you** in the left bar.
- A note starts no agent; agents see it when they next work there. It never counts as your permission.
- Closed notes go after 30 days. The board is only in the desktop app, not in the terminal.

### Learning from experience

- After each task, EchoSpeak grades what actually ran: **Claimed**, **Ran**, **Checked**,
  **Double-checked** or **You confirmed**. When no chat is running, the agent reviews checked
  work and failures with its own model and keeps up to two short lessons. It reads the relevant
  ones before similar tasks.
- Now and then a matching lesson is held back at random (one time in five for unproven lessons,
  one in ten for proven ones, never your own). Those tasks show how the agent does without it. A
  lesson is proven only when tasks go at least as well with it, and it is retired or demoted when
  tasks go clearly better without it. The lesson's line shows both: "helped 3 · without it: 1 of 3
  worked".
- Under a reply, **Worked** confirms it and **Didn't work** marks it failed, with an optional note
  the agent reads when it reviews the task. Press the button again to take it back.
- **Learning** in the sidebar opens on four short sections: **Is Echo improving?** (an honest verdict
  from the with/without comparisons), **Needs your feedback**, **What Echo learned** and **Recent
  experiences**, three items each with **View all** (paged, filterable). Click any card for its details
  and actions. **How learning works** walks through the process with links to your own records;
  agents, tool reliability and Review now sit under **Agents, tools and settings**. Approve or reject lessons waiting for your review. You can
  edit, retire, restore, delete or **Undo** any change, and pause learning for one agent.
- Lessons are advice only. They never change permissions, approvals, tools or settings. Lessons
  learned while reading the web or email, or from a task that changed tests or EchoSpeak's own
  files, wait for your approval. Guests on Discord, Telegram, Twitch or Twitter never teach and
  never see lessons.
- **Settings › General › Learning from experience** turns it off, limits reviews per day (each
  is one call to the agent's model) and sets how many lessons an agent reads.

### Projects and coding

- Selecting a project opens its visual workspace: HTML-only Work with Widgets/List views, Files, Conversations, Research and Routines. Opening a conversation restores that existing chat; browsing a project does not change the active chat's scope or stop its background work.
- Project workspaces discover HTML reports directly from the attached folder, pair their technical Markdown and refresh while visible without reloading unchanged previews. Other Markdown and earlier imported reports stay in Files. The pencil beside a project's new-chat button edits its display name and logo without moving its folder. Settings → Skills offers project-documentation for review and approval. See [Project documentation and visual workspace](PROJECT_WORKSPACE.md) for conventions and supported agent setup.
- Drop a folder on the composer (or **Projects › Attach folder**) to work inside it. File tools
  only reach the attached folder.
- Every file overwrite is checkpointed and can be undone.
- Agents read, search and edit files with exact-text edits, run commands, and start dev servers.

### Terminal

**Settings › Terminal** decides where commands run:

| Mode | Behaviour |
| --- | --- |
| **Auto** (recommended) | The Docker sandbox when Docker Desktop is running, this PC otherwise. |
| **Sandbox** | A Linux container with Node, Python and git that only sees the project. Network is off until you allow it. |
| **This PC** | PowerShell on your machine, with everything you have installed. |

Dangerous commands ask first in every mode.

## 4. Approvals and permissions

- **Settings › Permissions** turns whole abilities on or off: editing files, running commands,
  a real browser, opening apps, desktop control, email, and editing EchoSpeak itself. A switch
  that is off removes the tools from the agent, and the agent is told what is off and where to
  turn it on, so it can tell you instead of looking for a way around it.
- If you decline an action, the agent won't ask you for that exact action again in the same
  request. After three failures in a row of one tool, it is told to change approach.
- **Always allow** on an approval card stops the questions for that kind of action, in every chat:
  desktop control, ordinary commands on this PC, sandbox internet, a particular connected-app action,
  or cloud generation. Settings › Permissions › **Always allowed** lists them; remove one and it asks
  again. Deleting, dangerous commands, sending messages, identity changes, tasks for other agents
  (A2A) and anything asked because outside content was read can't be always allowed.
- **Autonomous** (Settings › General › Ask before risky actions) is for walking away from a long task.
  Desktop control and ordinary commands outside the sandbox run without asking; everything else that
  would ask (deleting, dangerous commands, sends, cloud costs, A2A) is skipped and listed as
  **Waiting for you**, so the run keeps going. The status pill shows **Autonomous**. Permissions,
  Blocked apps, Private mode, project folders and Stop all still apply, and Discord or routines never
  get approvals from it.
- **Approvals** decide what asks first: **Risky only** (recommended), **Autonomous**, **Every action**, or **Never**.
  Risky means deleting files, dangerous commands, messages that leave the PC, desktop control,
  and MCP actions. An approval shows in the chat with **Allow once**, **For this chat** and **Decline**.
  **For this chat** covers the ordinary calls of that tool. It doesn't cover the commands Echo recognizes as deleting,
  throwing away uncommitted work, deleting tags, deleting or moving branches by force, rebasing (`git pull --rebase` too),
  pushing, changing things on GitHub with the usual `gh` commands, or possibly wiping the system, nor replacing something
  with a copy or move. Those cards don't offer it, and say so when you answered **For this chat** before. Amending the
  last commit is covered, because git still keeps the old one.
  Running a saved file with a delete in it asks too, each time: a script, an npm script or a make target. The card names
  the file. Echo reads the file for this and runs nothing. It can't see everything, such as a delete in code that the
  script loads from another file, in tests or in installed programs. The answer does cover those, and a command that
  writes over a file (`> file`, `mv`). An action of
  a connected app (MCP) keeps its own answer, even when it deletes.
- When Echo can't tell whether an action worked (it timed out, or was stopped part way), it says so in the chat, and
  further changes in that project, or in that chat without a project, wait until you check. Write what you found in the
  chat's right side panel › **Activity** (or **Agents › Tasks**) and click **Save and continue**, or type `/settle` in the terminal.
- After an agent reads a web page or email, anything that would send data out asks first, even
  with approvals off. A tool call that contains one of your API keys is always refused.
- The sandbox's internet setting (Settings › Terminal) also respects outside text. With **Always on**, commands have
  internet until the request has read something from outside: a web page, an email, or what a command brought in
  (`curl`, `git pull`, `npm install`, `ssh` and the like). After that a command runs offline unless it asks for the
  internet, and asking shows the card. Local builds, tests and scripts don't count as reading something from outside,
  so a script that downloads by itself isn't recognised.
- **Separate reader for outside content** (Settings › Agent; **Email and apps** by default): an email,
  Discord or connected-app result goes first to a reader with no tools, and the agent sees only the
  facts it found. If the content tried to instruct an AI, the chat says so. Choose **Also web pages**
  to cover pages and documents too, at the cost of one extra model call per result.
- People who reach Echo through Discord, Telegram, Twitch or Twitter get look-up tools only:
  no files, terminal, memory or past chats.

### Screenshots and computer use

Ask Echo to capture a monitor or a visible window. The screenshot appears in the conversation, and a vision-capable chat model receives the actual image. Click it to open the original in the same right panel used for artifacts, research and activity, or save it. Echo can reopen a screenshot by its observation ID and crop it to inspect details. Text-only models cannot interpret pixels; OCR remains a separate fallback and requires Tesseract.

For input, enable **Allow actions on this computer** and **Control the desktop** in Settings › Permissions. Right below, **Add to Echo** gives Echo (or another agent) Desktop control and screenshots in one click; you can also do it under **Agents** in the left sidebar with the agent's **Edit** button. **Screen & images** (Vision) provides screenshots; **Desktop control** provides input. Echo reports which is available instead of treating a screenshot as permission to click. Desktop control is optional and is not enabled on agents automatically.

To launch an app, also enable **Open apps**. Echo can then open any installed app by its Start-menu name (for example, **Minecraft Launcher**), the name of a shortcut on your desktop (for example, **26.2** for `26.2.lnk`, or a Steam game's `.url` shortcut) or an executable path. **Blocked apps** in Settings › Permissions lists what it may never open; new installs start with Windows' system-settings tools (Registry Editor, Group Policy, System Configuration, diskpart, bcdedit). **Favorite apps** are optional names Echo can suggest, not a limit. The old **Allowed apps** list moved into Favorite apps when you upgraded. Shortcuts open exactly as saved. Shells and script hosts such as PowerShell, cmd or Python can be opened but never receive arguments from Echo; commands go through the terminal and its approvals. Windows Store apps are resolved through their installed Windows registration. Echo checks the window or a screenshot after requesting a launch; launching does not prove the app is ready or that game input will work.

Echo can click, right-click, double-, triple- and middle-click, move, drag, scroll up, down and sideways, type, press shortcuts and hold keys or a mouse button, including together. Relative mouse movement lets it attempt camera movement in games that capture the pointer. Holds and waits last at most five seconds, with up to ten seconds per batch. With a Claude 5 model, Echo uses **Claude's own computer tool** (the one Claude was trained on, including zoom), through the same checks; turn it off in Settings › Permissions to compare with Echo's general tool. Each batch uses a recent screenshot and returns a new capture so Echo can check the result. Changed window or monitor geometry requires another capture. Desktop control always asks first, even when ordinary approvals are off. Choose **For this chat** to let Echo keep acting on what it sees for the rest of that chat, so a game or a long task doesn't stop at every step. If the same request also read web pages, email or other outside content, every action asks again and **For this chat** isn't offered. Keys are sent with hardware scan codes, which more games accept.

If Echo can capture the screen but cannot click, check the agent's **Desktop control** toolset and both permissions above. Desktop controls use the computer-action tool. Shell text such as `where="host" click ...` is not a desktop command, and installing a package or enabling sandbox networking will not turn it into one. Echo now receives a specific correction for these misplaced terminal options.

Use **Stop everything** to cancel work. Held keys and mouse buttons are released when a new computer-action batch ends, fails or is cancelled. Other apps can still change the screen while Echo works; check its results, particularly around destructive controls. Some games reject simulated input, and these short, model-driven batches are suited to slower interactions rather than real-time gameplay.

Images stay in this chat's temporary observation store, separate from personal memory and Creations, for up to seven days or until its 512 MB limit evicts older captures. Chat references remain afterward and show an unavailable message. At most three recent observations are included in model context. With a cloud model, those images are sent to that provider under your existing model privacy settings; Private and Offline modes retain their restrictions.

### Connected apps, other agents and timing

Settings › Advanced › Connections & skills:

- **Sign in.** Hosted MCP servers that need an account (Notion, Linear, Atlassian and others) show
  **Sign-in needed**. **Sign in** opens their page in your browser; the reply comes back to EchoSpeak on
  this PC, and tokens stay encrypted for your Windows account and refresh by themselves. **Sign out** forgets them.
- **App views.** When a connected tool ships its own interactive view (a chart, a form, a viewer), it
  appears in the chat after the tool runs. It can reach only the addresses its server declared, and none
  in Private or Offline mode. A view can run its server's read-only tools; anything that changes things
  goes through Echo with its usual approvals. If a view offers to say something, the text waits in your composer.
- **Long tasks.** Renders and exports from connected apps can run for minutes; their progress shows under
  the step, and **Stop** cancels them on the app's side.
- **Other agents (A2A).** Add another AI agent, such as a friend's EchoSpeak, by its address. Echo checks
  that its card is signed by a key it publishes and shows that key's fingerprint; compare it with what
  the agent's owner gave you, then **Trust**. Echo asks you before every message it sends, refuses to
  send anything if the agent's key changes, and treats replies as outside content.

**Activity › Where the time went** shows where the last reply's time went: each model step, each tool, and time
spent waiting for you. To keep traces in your own tools, set an OpenTelemetry collector address in
Settings › Advanced › Traces. Traces never contain message text.

A tool result too long for the conversation (a big log, a long page) is kept whole for seven days;
Echo sees its beginning and end and reads the rest by searching it, instead of losing the middle.

## 5. Voice

- **Settings › Voice**: **Download** a local Whisper model (tiny, base or small) for
  speech-to-text. Nothing leaves your PC.
- **Voice** opens a full conversation view beside the sidebar, with Echo centered
  and the chat transcript and tool/approval activity fading in at the bottom. The
  composer returns when you choose **Back to chat**. **Pause / Listen** controls the
  microphone; pressing Pause also stops speech playback.
- Dictation remains a separate microphone shortcut for writing a message. Voice
  conversations use your selected local or cloud chat model with configured speech
  recognition and playback. Compatible Gemini Live models use native audio.
- **More chat controls** holds automatic read-aloud, sound, wake word, screen monitor
  and available reasoning effort. **Wake** listens for "Echo" while idle outside
  voice conversation mode. Wake checks run locally too.
- **Settings › Advanced › Companion** previews the new Echo avatar's listening,
  thinking, speaking and working states. Appearance changes apply to voice and the
  floating desktop companion, including the voice avatar size.
- **Hear a reply**: the speaker button next to **Copy** under each of Echo's replies reads it
  aloud; press it again to stop. Automatic read-aloud and voice conversations use the same voice.
- Speech output uses Windows voices, Piper, **ElevenLabs** (cloud), or optional **Drama-3** (local). Choose one under
  **Settings › Voice › Read aloud** and press **Play sample** to hear it. For ElevenLabs,
  add your API key in the ElevenLabs group, then pick a voice, model and speed. Each reply read
  aloud sends its text to ElevenLabs and uses characters on your plan; Private and Offline modes
  turn it off. Gemini Live conversations keep their own native voice.

### Optional Drama-3 speech

In **Settings › Voice**, choose **Drama-3** for read-aloud. Your existing local or cloud AI model still handles the conversation. **Built with Fish Audio.** Read the linked Fish Audio Community License before importing or downloading a model; these model terms differ from EchoSpeak's MIT license.

1. Choose a trusted `audiocpp_cli.exe` with its DLLs and press **Verify runtime**. It must include the `fish_drama3` speech loader. If you already have the Windows C++ toolchain, the optional build action prepares a pinned compatible runtime for you. Regular GGUF chat runtimes and older audio.cpp binaries do not work here.
2. Accept the model license and explicitly download a quantization, or **Link model** to use a compatible GGUF already on your PC. Downloads are about 16–24 GiB, show progress and can be cancelled/resumed. Linking does not copy your file.
3. Choose CPU or NVIDIA CUDA and press **Play sample**. This is the actual speech check; a verified runtime alone does not prove the model fits your hardware. More CPU expert layers can reduce GPU demand but need RAM and can be slower. Your local chat model shares those resources.
4. Optionally add a short local PCM reference WAV and its exact transcript under **Memory and voice reference**. Use only a voice you have the right to use. Leaving it blank uses the model's default voice.

The speaker button, automatic read-aloud and standard voice conversations use this selection. Native Gemini Live uses its own audio. Drama models load only when speech is requested and unload afterward; long replies use bounded clips and may pause between them. **Cancel sample** or the existing playback Stop cancels a pending Drama worker. Missing voice files never prevent normal chat or force setup to run again.

## 6. Memory

- Echo saves facts you ask it to remember, and recalls them when they matter.
  **Settings › Memory** lists, edits and deletes them.
- Long chats get a rolling summary so earlier context isn't lost.
- **Settings › Advanced › Memory & documents** has the full list, compaction, the Obsidian sync
  and uploaded documents. Search can use an embedding model already loaded in your model server.
  For private local search, select **Install** under **Local search model** to download the
  optional ONNX model (about 90 MB), then restart EchoSpeak. The installer does not include
  this model and EchoSpeak never downloads it automatically.

## 7. Channels and automations

- **Settings › Channels**: Discord, Telegram, Twitch and Twitter bots. Each needs its own token.
  Discord users can be owner, trusted or public by id.
- **Settings › Automations**: routines that run a prompt on a schedule, and the heartbeat,
  which checks in on a timer and reports where you choose.
- Webhooks (`POST /webhooks/<path>`) run routines and must be signed with the webhook secret.
  They are answered at once, before the routine finishes. A webhook with the same body as an earlier one
  does not run the routine again, and the answer says `"duplicate": true`. An app that always sends the same
  body should add something that changes, such as a time or a number.

## 8. Your data

Everything lives in one data folder:

- Linux app: `~/.local/share/ai.echospeak.desktop/runtime`
- From source: `apps/backend/data` (override with `ECHOSPEAK_DATA_DIR`)

It holds your settings, chats, memories, agents, projects, routines and downloaded
models. What agents learned is in `learning/experience.db`; deleting it resets learning
without touching anything else. Back it up by copying the folder while EchoSpeak is closed. Treat that backup
as private: it can contain account credentials and personal conversations.
Echo's personality is editable in **Settings › Personality**.

## 9. Troubleshooting

| Problem | Try |
| --- | --- |
| "Model not reachable" | Start LM Studio or Ollama and load a model, then **Settings › Models › Test**. |
| Replies are slow at first | The first message loads the model; later ones are faster. |
| Commands fail in the sandbox | Start Docker Desktop, or switch **Terminal** to **This PC**. |
| Voice says unavailable | Download a Whisper model in **Settings › Voice**. |
| Something looks wrong | Check the status in Settings. If desktop startup fails, use **Open logs** on its recovery screen; review logs for personal data before sharing. |

## Research, native Live audio and local creations

Artifacts, research and tool activity share one right sidebar. Switch its tabs to
keep your preview, source passage and filter in place. The shared expand/close
controls work across all views; incoming tools do not switch the tab you are reading.
Artifact previews have a saved-version picker and **Edit with Echo**. Select a passage
in a text/source view for **Edit selection with Echo**. This prepares a chat draft;
you review and send it, and Echo is asked to preserve the original as an earlier version.
During voice mode the right panel is tucked away so Echo fills the conversation area;
returning to chat restores the panel you had open.

The **Activity** button at the top of a chat opens and closes the side panel. It has three
fixed tabs: **Activity** (what is happening), **Sources** (what was read) and **Results**
(what the chat made). The **+** opens your own tools next to the chat: browser, terminal,
files, changes and pull requests. A dot means something is new; the panel remembers the tab
you used in each chat.

Open **Activity**, then **Sources**, to see that chat's sources,
page passages and working notes. Search-result snippets are marked separately from
pages Echo actually read. The notebook keeps working evidence for seven days, apart
from permanent personal memory. Expired working evidence is cleaned up automatically.

Click a retained citation in an answer to open its source passage in that same panel.
**Edit working notes** lets you record findings, open questions and conflicts; **Export
report** downloads a Markdown copy. With a project attached, enter a **Project brief**
and use **Save findings to project** to keep notes and up to 20 read sources from the
current filter for later project chats. Web evidence stays separate from instructions
and personal memory; it is only retained beyond the notebook's expiry when you choose
to save it to a project or export it.

Browser refreshes and brief connection drops reattach to an existing chat run without
submitting the prompt twice.
**Stop** still stops that exact chat. Restarting the backend preserves partial output
and marks the run interrupted; it does not automatically repeat tools or resume a
chat request after a backend process restart.

In **Creations**, **Edit with Echo** opens the image's chat with an editable draft.
Describe your changes and send it. Gemini supports image-reference edits; the local
ComfyUI preset supports one image-to-image reference. Cloud references are uploaded
only through the existing approval flow. Originals remain saved, and **Related versions**
shows their variants. Video editing is not included. Interrupted Google Veo, MiniMax
and ComfyUI jobs with saved provider IDs reconnect without a new submission. If
automatic recovery fails, use **Reconnect to existing job**. A timed-out synchronous
image request without a remote ID cannot be safely retried automatically.

Windows installation repairs standard EchoSpeak shortcuts that point to recognized
installation paths. The app does not rewrite shortcuts each time it starts. For a pin
that still points to an independent older copy, unpin it and pin the current app from
Windows search. Reinstalling preserves the application's separate runtime data folder.

To try native Gemini audio, save a Gemini key and select an accessible Live model.
Choose **Voice** to open the voice conversation. Audio goes
to Google and API charges may apply. Gemini's PCM reply plays in the chat; **Read**
can also enable native playback for typed Live requests. In Voice mode the microphone
can listen while the reply plays; speaking interrupts playback. Live sessions attempt
bounded resumption without replaying completed tool actions. Generated tools still
go through EchoSpeak's normal permissions and approvals. Native mic currently supports
direct chats. Use dictation or a standard chat model for the transcription path, including
local Whisper when configured.

### Pictures made on this PC (preview, off by default)

Echo can make pictures itself, without a cloud service or another app. It needs Linux and an NVIDIA card with 8 GB of
memory. Turn it on in **Creations › Creation settings › Pictures on this PC (preview)**, then ask Echo for a picture.
The first time, a card in the chat shows the size of the download and your free disk space, and asks before it fetches
anything. **Stop** keeps what was fetched, and **Continue** goes on from there. Offline mode and the Downloads switch in
Settings › Privacy also stop it. Every file is checked against a fixed fingerprint.

Echo offers Z-Image-Turbo, which is free for any use. Creation settings lists three more models you can download, choose
and remove: FLUX.3 Image Klein, Qwen-Image-2.1-Turbo and FLUX.2 klein 4B. Each shows its size, whether it should fit an
8 GB card, and its licence. FLUX.3 is free for personal use and has conditions for a business. Qwen-Image-2.1-Turbo is for
research or evaluation only. Both ask you to confirm that you read the licence. For FLUX.3, Echo
downloads a smaller copy made by Unsloth, and shows the maker's own page and usage policy. Models that share a file download it
once, and removing one keeps what another needs. Changing an existing picture isn't possible on this PC yet.

Echo first looks at the free memory. When the picture fits beside the chat model (about 2.2 GB free on the graphics card and
6 GB of normal memory), the chat model stays loaded. When it doesn't, the chat model leaves the graphics card and is loaded
again for its next words. Either way Echo can't answer with a local model until the picture is done.

**LoRAs** are small add-ons that teach Z-Image-Turbo a style. Download one made for Z-Image as a `.safetensors` file, then
tell Echo "I downloaded a LoRA" or add it under **Creations › Creation settings › LoRAs**. Echo links to the file where it
is, fills in its trigger words when the file names them, and uses it in new pictures while it is on. Up to three work
together. Echo refuses a file made for another model, and tells you when a LoRA had no effect. It checks a LoRA's name and
trigger words, but it can't see what it was trained on, so only use ones you trust.
**Stop** ends the picture and frees the card. The result appears in the chat and in Creations; the terminal shows where
the file is saved. The first download is offered in the app, not in the terminal. If you chose Google or ComfyUI for
images, that stays your choice, and a local picture that fails never turns into a paid one.

**What Echo refuses, with every provider:** sexual content with anyone who is or looks under 18, sexual or undressed
pictures of real people, edits that undress someone, and all other sexual or nude content. It also refuses a realistic
picture of a named real person, and offers a made-up person or a clearly drawn style instead. No setting turns this off.
This is a check of the words in the request. It misses things, such as names it doesn't know, and sometimes refuses a
harmless request. The finished
picture isn't checked yet; that is why this is a preview and off by default. A page or file Echo has read can't order a
picture without your approval. Every saved picture has a mark inside the file that says it was made by AI; other
programs can remove it. Videos are not marked yet.

In **Creations › generation settings**, select the NVIDIA GPU for managed Windows
setup. Setup checks the driver/runtime combination, available disk space and CUDA
execution before downloading model weights. Failed or cancelled downloads retain
partial files and resume on retry; completed downloads are verified before use.
Server and workflow checks are distinct from a real render: after enabling generation,
use **Test local generation** from an existing chat to submit a small real creation.
The test uses the managed starter model and appears in Creations. Hardware beyond the
managed Windows/NVIDIA path can connect its own ComfyUI installation.
