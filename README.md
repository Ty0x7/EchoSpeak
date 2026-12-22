<p align="center">
  <img src="assets/brand/readme-hero.svg" alt="EchoSpeak. A local-first AI agent that shows its work." width="100%" />
</p>

<p align="center">
  <a href="https://ty0x7.github.io/EchoSpeak/">Website</a> ·
  <a href="docs/GUIDE.md">User guide</a> ·
  <a href="docs/ARCHITECTURE.md">Architecture</a> ·
  <a href="CHANGES.md">Changelog</a> ·
  <a href="CONTRIBUTING.md">Contributing</a>
</p>

<p align="center">
  <img alt="Version" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FTy0x7%2FEchoSpeak%2Fmain%2Fapps%2Fdesktop%2Fsrc-tauri%2Ftauri.conf.json&query=%24.version&label=version&color=1b53d6" />
  <img alt="Platform: Linux" src="https://img.shields.io/badge/platform-Linux-1b53d6" />
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-1b53d6" /></a>
</p>

EchoSpeak is an open-source AI agent for coding, research and everyday work. It runs on your computer, works with the model you choose, and asks before it does anything risky. Every step it takes is there to read: the files it changed, the commands it ran, and whether they passed.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/brand/app-dark.webp" />
  <img src="assets/brand/app-light.webp" alt="Echo finds why tasks due today disappear, runs the failing test, fixes the file and runs the test again" width="100%" />
</picture>

<sub>The desktop app on a small sample project. The file edits and test runs are real; the model's replies are scripted for the picture.</sub>

## What it does

| | |
|---|---|
| **Works in your project** | Attach a folder you trust and switch on editing and commands in **Settings › Permissions**. Echo reads, edits and tests your code, keeps a checklist you can follow, and saves a copy of a file before overwriting it, so a change can be undone. |
| **Asks first** | Deletes, messages, desktop control and commands outside the sandbox wait for your OK. You choose how much it may do alone. |
| **Runs commands in a sandbox** | On Linux, commands run in a [bubblewrap](https://github.com/containers/bubblewrap) sandbox with the internet off until you allow it. Without bubblewrap or Docker, they run directly on your PC and each one asks first. |
| **Uses local or cloud models** | Ollama, LM Studio, llama.cpp, vLLM and LocalAI on your PC, or a cloud provider with your own key. Each agent can use a different model. |
| **Keeps what matters** | Chats, projects, memory and research notes stay in one data folder on your computer. You can read, edit and back them up. |
| **Works as a team** | Echo, a researcher and a builder come built in. Add your own, or put several in a group chat. |
| **Speaks and listens** | Talk to Echo. After you download a speech model in **Settings › Voice**, recognition runs on your PC. |
| **Connects to your tools** | Add apps through MCP, the open standard for connecting tools to AI. |

## Get started

Current versions of EchoSpeak run on **Linux** and are built from source. An older Windows installer exists; a current one is coming later. Install `bubblewrap` from your distribution so commands can run in the sandbox.

**1. Get a model.** Install [Ollama](https://ollama.com) or [LM Studio](https://lmstudio.ai) and download a model that fits your computer. The [local model notes](docs/local-models/README.md) show what we measured on an 8 GB graphics card.

**2. Choose how to use it.**

<details open>
<summary><b>Desktop app</b></summary>

You need Rust, Node.js 22, Python 3.12 and your distribution's WebKitGTK packages, listed in the [Linux guide](apps/desktop/LINUX.md#build).

```bash
git clone https://github.com/Ty0x7/EchoSpeak.git
cd EchoSpeak/apps/desktop
scripts/build-sidecar.sh --make-venv   # once
scripts/build-linux.sh                 # AppImage, DEB and RPM
```

The script prints where each package is.
</details>

<details>
<summary><b>Terminal</b></summary>

You need Python 3.12, and `~/.local/bin` on your PATH. The terminal client shares its chats, agents and settings with the desktop app.

```bash
git clone https://github.com/Ty0x7/EchoSpeak.git
cd EchoSpeak
apps/terminal/install.sh --with-backend --link
echospeak
```

More in the [terminal guide](apps/terminal/README.md).
</details>

<details>
<summary><b>Browser, for development</b></summary>

```bash
# Backend
cd apps/backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py --mode api

# Web app, in a second terminal
cd apps/web
npm install
npm run dev        # http://localhost:5174/app
```
</details>

**3. Say hello.** Open EchoSpeak, pick your model, and use **Test response** to check it answers.

## Privacy

With a local model, your conversation stays on your computer. If you choose a cloud model, EchoSpeak sends it what the request needs, under your own key. Echo can also search the web and read pages, which uses the internet, and so do the apps you connect.

## How it works

```mermaid
flowchart LR
    D["Desktop app<br/>Tauri + React"] --> B
    T["Terminal<br/>Python"] --> B
    B["Shared backend<br/>chats · tools · approvals · memory"] --> M["Your model<br/>local or cloud"]
    B --> S["Sandbox<br/>commands and tests"]
```

| Folder | What's inside |
|---|---|
| [`apps/backend`](apps/backend) | The agent, its tools, approvals, memory and API (Python, FastAPI) |
| [`apps/web`](apps/web) | The app's interface and the website (React, TypeScript) |
| [`apps/desktop`](apps/desktop) | The desktop app (Tauri, Rust) |
| [`apps/terminal`](apps/terminal) | The terminal client (Python) |
| [`docs`](docs) | Guides, architecture, research and release notes |

## Project status

EchoSpeak is in active development, and things change often. The [changelog](CHANGES.md) says what is new and what hasn't been checked live yet. The [feature register](docs/feature-register.md) says what is on, what is switched off and why.

Our [research](https://ty0x7.github.io/EchoSpeak/#/research) shares what we measure about running agents on modest hardware, including what didn't work. The [charter](CHARTER.md) says what the project holds to.

## Contributing

Bug reports and focused pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md). For a security problem, follow [SECURITY.md](SECURITY.md) instead of opening a detailed issue.

## License

[MIT](LICENSE)
