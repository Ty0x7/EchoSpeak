"""Desktop lab: the real web app in Chromium against the real backend and a scripted model.

Checks the unified desktop experience end to end (docs/research/agent-first.md):

- one list of chats (no Chat / Agents / Code switch), each row with who answers, project and state;
- the terminal's filters (Everyone / Only Echo / Other agents / This project);
- a new chat: who answers and which project are chosen in the message box, an agent gets a second chat of its own
  with its own title, and its first chat stays as it was;
- the 8-bit Echo on the message box: beside the text, over no button, still with reduced motion;
- the Agents page: a card per agent, and one agent's chats;
- the header: agent · model · project · approval mode, for Echo and for a named agent;
- a message sent from the desktop lands in the conversation that is open (read back from the backend);
- a conversation started elsewhere (the terminal's API path) appears in the desktop list;
- attaching a folder asks about trust, and the answer is what the backend stores.

Isolated data folder, auth off, ports chosen at random (the app on 5176, an allowed dev origin).
Needs: apps/backend/.venv, apps/web/node_modules, a Python with playwright, and /usr/bin/chromium.

    <python with playwright> apps/web/tooling/desktop_lab.py [--out DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "apps" / "terminal" / "tests"))
from fake_model import MODEL, FakeModel  # noqa: E402

APP_PORT = 5176
REPLY = "Noted. The parser fix is in iso_week; the round trip test covers 2020, 2026 and 2032."


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Api:
    def __init__(self, base: str) -> None:
        self.base = base

    def call(self, method: str, path: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as response:
            raw = response.read()
        return json.loads(raw) if raw else None

    def say(self, thread_id: str, text: str, agent_id: str = "") -> None:
        body = {"message": text, "thread_id": thread_id, "client_request_id": f"lab-{time.time_ns()}"}
        if agent_id:
            body["agent_id"] = agent_id
        req = urllib.request.Request(self.base + "/query/stream", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as response:
            for line in response:
                if b'"type": "final"' in line or b'"type":"final"' in line:
                    return

    def history(self, thread_id: str) -> list[str]:
        return [h for h in (self.call("GET", f"/history?thread_id={thread_id}") or {}).get("history") or [] if isinstance(h, str)]


def start(tmp: Path, model_url: str) -> tuple[list[subprocess.Popen], Api]:
    dirs = {n: tmp / n for n in ("data", "logs", "home", "rt", "cwd")}
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ECHOSPEAK_", "API_", "XDG_RUNTIME", "TMUX"))}
    env.update({
        "ECHOSPEAK_DATA_DIR": str(dirs["data"]), "ECHOSPEAK_LOGS_DIR": str(dirs["logs"]), "ECHOSPEAK_HOME": str(dirs["home"]),
        "SOUL_PATH": str(dirs["data"] / "SOUL.md"), "ECHOSPEAK_RUNTIME_DIR": str(dirs["rt"]),
        "API_AUTH_ENABLED": "false", "USE_LOCAL_MODELS": "true", "LOCAL_MODEL_PROVIDER": "vllm",
        "LOCAL_MODEL_URL": model_url, "LOCAL_MODEL_NAME": MODEL, "ECHOSPEAK_DISABLE_WARMUP": "1",
        "LEARNING_ENABLED": "0", "CHECKIN_MODE": "off", "LEAN_QUARANTINE_READER": "off", "PYTHONUNBUFFERED": "1",
        "ASSISTANT_MODE": "unified",
    })
    backend = subprocess.Popen([str(ROOT / "apps/backend/.venv/bin/python"), "app.py", "--mode", "api", "--host", "127.0.0.1",
                                "--port", str(port)], cwd=str(ROOT / "apps/backend"), env=env,
                               stdout=open(tmp / "backend.log", "wb"), stderr=subprocess.STDOUT)
    api = Api(f"http://127.0.0.1:{port}")
    deadline = time.monotonic() + 120
    while True:
        try:
            api.call("GET", "/health")
            break
        except Exception:
            if backend.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError((tmp / "backend.log").read_text()[-3000:])
            time.sleep(0.5)
    web_env = {**os.environ, "VITE_API_BASE_URL": api.base}
    web = subprocess.Popen(["npx", "vite", "--port", str(APP_PORT), "--strictPort", "--host", "127.0.0.1"],
                           cwd=str(ROOT / "apps/web"), env=web_env, stdout=open(tmp / "vite.log", "wb"),
                           stderr=subprocess.STDOUT, start_new_session=True)
    deadline = time.monotonic() + 90
    while True:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{APP_PORT}/", timeout=3)
            break
        except Exception:
            if web.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError((tmp / "vite.log").read_text()[-3000:])
            time.sleep(0.5)
    return [backend, web], api


def project_place(page) -> list[int]:
    """Where the project starts, from the left and from the bottom of the message box."""
    return page.evaluate("""() => { const c = document.querySelector('.composer-card').getBoundingClientRect(), p = document.querySelector('.composer-project-pick').getBoundingClientRect();
      return [Math.round(p.left - c.left), Math.round(c.bottom - p.bottom)]; }""")


def one_tool_row(page) -> list[str]:
    """What is wrong with the message box's tool row: a control on another line, outside the box, or over another one."""
    return page.evaluate("""() => {
      const card = document.querySelector('.composer-card').getBoundingClientRect(), bad = [];
      const all = [...document.querySelectorAll('.composer-bottom button')].map(el => [el.getAttribute('aria-label') || el.innerText, el.getBoundingClientRect()]).filter(([, b]) => b.width);
      const mid = b => (b.top + b.bottom) / 2, line = mid(document.querySelector('.composer-permissions').getBoundingClientRect());
      for (const [name, b] of all) {
        if (b.left < card.left || b.right > card.right || b.bottom > card.bottom) bad.push(name + ' is outside the box');
        if (Math.abs(mid(b) - line) > 8) bad.push(name + ' is on another line');
      }
      all.forEach(([n, a], i) => all.slice(i + 1).forEach(([m, b]) => { if (a.right > b.left + 1 && b.right > a.left + 1 && a.bottom > b.top + 1 && b.bottom > a.top + 1) bad.push(n + ' is over ' + m); }));
      const project = document.querySelector('.composer-project-pick').getBoundingClientRect();
      const steer = document.querySelector('.send-button').getBoundingClientRect();
      if (project.right > steer.left) bad.push('the project runs into Send');
      if (project.width < 24) bad.push('the project is squeezed away');
      return bad; }""")


def project_row(page, api: Api, tmp: Path, checks: dict, notes: dict, out: Path) -> None:
    """The project sits beside effort and permissions, whatever its name and the window's width."""
    folder = tmp / "cwd" / "a-project-folder-with-a-very-long-name-that-cannot-fit"
    folder.mkdir()
    chat = api.call("POST", "/threads", {"title": "Long folder name", "source": "web"})["thread_id"]
    api.call("POST", "/projects/attach-folder", {"path": str(folder), "trust_state": "trusted", "session_id": chat})
    api.say(chat, "hello")
    page.reload()
    page.wait_for_selector("#es-sec-chats .cl-open", timeout=60000)
    wrong: list[str] = []
    for width in (1440, 1100, 900, 700, 560, 390):
        page.set_viewport_size({"width": width, "height": 900})
        if width == 1440:
            page.locator("#es-sec-chats .cl-open", has_text="Long folder name").first.click()
            page.wait_for_selector(".composer-project-clear", timeout=20000)
            notes["box height, open chat"] = str(page.evaluate("() => document.querySelector('.composer-card').offsetHeight"))
        page.wait_for_timeout(500)
        wrong += [f"{width}: {problem}" for problem in one_tool_row(page)]
        page.screenshot(path=str(out / f"12-long-name-{width}.png"))
    notes["tool row"] = "; ".join(wrong) or "nothing wrong at any width"
    checks["one tool row at every width, with a long project name"] = not wrong
    page.set_viewport_size({"width": 1440, "height": 900})
    page.locator(".composer-project-clear").click()
    page.wait_for_function("() => document.querySelector('.composer-project-pick')?.innerText.trim() === 'No project'", timeout=10000)
    row = next(r for r in api.call("GET", "/sessions/overview?limit=100")["items"] if r["thread_id"] == chat)
    checks["the cross takes the chat out of its project"] = not row.get("project")


FACES = """() => {
  const rgb = c => (c.match(/\\d+(\\.\\d+)?/g) || []).slice(0, 3).map(Number), lum = c => { const [r, g, b] = rgb(c).map(v => (v /= 255) <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
  const bad = [];
  let blue = 0, white = 0;
  for (const face of document.querySelectorAll('.lm-face')) {
    const style = getComputedStyle(face), box = face.getBoundingClientRect();
    if (!box.width) continue;
    if (face.dataset.tone === 'light') { white++; if (style.backgroundImage !== 'none') bad.push('Echo is not white'); continue; }
    const colours = style.backgroundImage.match(/rgb\\([^)]*\\)/g) || [];
    if (!colours.length || !colours.every(c => { const [r, g, b] = rgb(c); return b > 200 && b > r + 80; })) { bad.push('an agent is not blue: ' + (face.closest('[class]').parentElement.className || '')); continue; }
    blue++;
    let around = face.parentElement;
    while (around && /rgba\\(.*, 0\\)|transparent/.test(getComputedStyle(around).backgroundColor)) around = around.parentElement;
    const behind = around ? lum(getComputedStyle(around).backgroundColor) : 0, darkest = Math.min(...colours.map(lum));
    if ((darkest + .05) / (behind + .05) < 3) bad.push('an agent is hard to see on its background');
  }
  return [blue, white, bad]; }"""


def dark_faces(page, where: str, seen: dict) -> None:
    """In dark mode every agent is blue and at least 3 to 1 against what is behind it; Echo stays white."""
    theme = page.evaluate("() => { const old = document.documentElement.getAttribute('data-es-theme'); document.documentElement.setAttribute('data-es-theme', 'dark'); return old; }")
    page.wait_for_timeout(150)
    seen[where] = page.evaluate(FACES)
    page.evaluate("t => t === null ? document.documentElement.removeAttribute('data-es-theme') : document.documentElement.setAttribute('data-es-theme', t)", theme)


def step_one(page, api: Api, agents: dict[str, str], contact: dict, checks: dict, notes: dict, out: Path) -> None:
    """Every chat has someone who answers: a new chat with Jarvis beside the one he already has, and the Agents page."""
    old_title = api.call("GET", f"/threads/{contact['thread_id']}")["title"]
    old_said = len(api.history(contact["thread_id"]))
    page.locator(".es-side-start .es-nav-new").click()
    page.wait_for_selector(".nc-bar", timeout=20000)
    page.wait_for_function("() => document.querySelector('.welcome-title')?.innerText.trim() === 'What should Echo do?'", timeout=20000)
    checks["new chat: To Echo, in no project"] = [page.locator(".nc-pick").inner_text(), page.locator(".composer-project-pick").inner_text()] == ["Echo", "No project"]
    place = project_place(page)
    page.screenshot(path=str(out / "6-new-chat.png"))

    def clear_of_everything() -> list[str]:
        return page.evaluate("""() => {
          const echo = document.querySelector('.composer-echo').getBoundingClientRect(), hit = [];
          for (const el of document.querySelectorAll('.welcome-title>span, .welcome-typewriter>span:last-child, .input-bar button, .input-bar textarea, .panel-header button')) {
            const box = el.getBoundingClientRect();
            if (box.width && box.right > echo.left && box.left < echo.right && box.bottom > echo.top + 1 && box.top < echo.bottom - 1) hit.push(el.className || el.innerText || el.tagName);
          }
          return hit; }""")

    covered: set[str] = set()
    for _ in range(24):  # through his steps, bounces and hops, while the text types itself
        covered.update(clear_of_everything())
        page.wait_for_timeout(250)
    notes["Echo covered"] = ", ".join(covered) or "nothing"
    checks["the 8-bit Echo covers no text and no button"] = not covered

    uncut = "() => { const s = document.querySelector('.composer-project-pick>span'); return s.scrollWidth <= s.clientWidth; }"
    checks["'No project' is not cut off"] = page.evaluate(uncut)
    composer = page.locator("textarea").first
    composer.fill("Plan a weekend in Lisbon")
    page.locator(".nc-pick").first.click()
    page.wait_for_selector(".nc-menu", timeout=5000)
    page.screenshot(path=str(out / "7-who-should-answer.png"))
    faces: dict[str, list] = {}
    dark_faces(page, "left bar and picker", faces)
    page.locator(".nc-menu button", has_text="Jarvis").first.click()
    page.wait_for_function("() => document.querySelector('.welcome-title')?.innerText.trim() === 'What should Jarvis do?'", timeout=20000)
    checks["choosing Jarvis keeps what was typed"] = composer.input_value() == "Plan a weekend in Lisbon"
    page.locator(".composer-project-pick").click()
    page.locator(".nc-menu button", has_text="work").first.click()
    page.wait_for_function("() => document.querySelector('.composer-project-pick')?.innerText.trim() === 'work'", timeout=10000)
    composer.press("Enter")

    def jarvis_rows() -> list[dict]:
        rows = (api.call("GET", "/sessions/overview?limit=100") or {}).get("items") or []
        return [r for r in rows if r["agents"][0]["id"] == agents["jarvis"] and r["kind"] == "agent" and r["message_count"] > 0]

    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not (len(jarvis_rows()) == 2 and all(r["status"] == "idle" for r in jarvis_rows())):
        time.sleep(0.5)
    rows = jarvis_rows()
    fresh = next((r for r in rows if r["thread_id"] != contact["thread_id"]), {})
    notes["Jarvis chats"] = " | ".join(f"{r['title']} [{(r['project'] or {}).get('name', '-')}]" for r in rows)
    checks["Jarvis has two chats"] = len(rows) == 2
    checks["the new one is named after its topic, in its project"] = bool(fresh) and fresh["title"] not in ("", "Jarvis", "New Session") and (fresh["project"] or {}).get("name") == "work"
    checks["the message is in it"] = any("weekend in Lisbon" in h for h in api.history(fresh["thread_id"])) if fresh else False
    checks["his first chat is as it was"] = (api.call("GET", f"/threads/{contact['thread_id']}")["title"], len(api.history(contact["thread_id"]))) == (old_title, old_said)
    page.wait_for_timeout(1500)
    checks["Jarvis answered, not Echo"] = page.locator(".lm-head .lm-name").all_inner_texts() == ["Jarvis"]
    checks["once it has started, who answers is fixed"] = page.locator(".nc-bar").count() == 0 and page.locator(".composer-echo").count() == 0
    page.screenshot(path=str(out / "8-jarvis-new-chat.png"))
    dark_faces(page, "a chat with Jarvis", faces)
    now = project_place(page)
    checks["a short project name is not cut off"] = page.evaluate(uncut)
    notes["project's place, new chat and started chat"] = f"{place} {now}"  # the names before it are cut to fit, so it may shift a little
    checks["the project stays in the same row and place once the chat has started"] = now[1] == place[1] and abs(now[0] - place[0]) <= 40

    page.locator(".es-nav-item", has_text="Agents").click()
    page.wait_for_selector(".ap-card", timeout=10000)
    checks["Agents page: a card per agent"] = page.locator(".ap-card h2").all_inner_texts()[:1] == ["Echo"] and page.locator("article.ap-card").count() == len(agents)
    page.wait_for_timeout(500)
    page.screenshot(path=str(out / "9-agents.png"))
    dark_faces(page, "Agents page", faces)
    page.get_by_role("button", name="Open Jarvis").click()
    page.wait_for_selector(".ap-two", timeout=10000)
    checks["Jarvis's page lists both chats"] = page.locator('section[aria-label="Chats with Jarvis"] .ap-line').count() == 2
    page.screenshot(path=str(out / "10-jarvis.png"))
    dark_faces(page, "Jarvis's page", faces)
    notes["dark faces, blue and white"] = "; ".join(f"{k}: {v[0]} and {v[1]} {', '.join(v[2])}".strip() for k, v in faces.items())
    checks["dark mode: agents are blue and easy to see, Echo is white"] = all(v[0] and not v[2] for v in faces.values())
    page.locator('section[aria-label="Chats with Jarvis"] .ap-line', has_text="Main chat with Jarvis").click()
    page.wait_for_function("() => document.body.innerText.includes('who is on the team?')", timeout=20000)
    checks["the old chat opens from there"] = True

    page.emulate_media(reduced_motion="reduce")
    page.locator(".es-side-start .es-nav-new").click()
    page.wait_for_selector(".composer-echo", timeout=20000)
    page.wait_for_timeout(600)
    place = "() => { const e = document.querySelector('.composer-echo .px-jump').getBoundingClientRect(); return [e.x, e.y, e.width, e.height].join() }"
    seen = set()
    for _ in range(10):
        seen.add(page.evaluate(place))
        page.wait_for_timeout(300)
    checks["reduced motion: Echo stands still, the text is there at once"] = len(seen) == 1 and page.locator(".welcome-title").inner_text().strip() == "What should Echo do?"
    page.emulate_media(reduced_motion="no-preference")


def main() -> int:
    from playwright.sync_api import sync_playwright

    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(os.environ.get("CLAUDE_JOB_DIR", tempfile.gettempdir())) / "desktoplab"))
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    checks: dict[str, bool] = {}
    notes: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="echodesk-") as tmp_name, FakeModel(REPLY, delay=0.01) as model:
        tmp = Path(tmp_name)
        procs, api = start(tmp, model.url)
        try:
            week = api.call("POST", "/threads", {"title": "Week 53 parser", "source": "web"})["thread_id"]
            api.say(week, "why does 2026-W53 come back as 2027-W01?")
            folder = tmp / "cwd" / "work"
            folder.mkdir()
            api.call("POST", "/projects/attach-folder", {"path": str(folder), "trust_state": "trusted", "session_id": week})
            notes_thread = api.call("POST", "/threads", {"title": "Release notes for 11.14", "source": "web"})["thread_id"]
            api.say(notes_thread, "draft the release notes")
            agents = {a["name"].lower(): a["id"] for a in api.call("GET", "/lean/agents").get("items") or []}
            room = api.call("POST", "/lean/rooms", {"name": "Jarvis", "agent_ids": [agents["jarvis"]], "kind": "direct"})
            api.say(room["thread_id"], "who is on the team?", agent_id=agents["jarvis"])

            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"])
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                errors: list[str] = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto(f"http://127.0.0.1:{APP_PORT}/app", wait_until="domcontentloaded")
                try:
                    page.wait_for_selector(".cl-row", timeout=60000)
                except Exception:
                    page.screenshot(path=str(out / "0-failed-to-load.png"))
                    (out / "0-failed-to-load.txt").write_text(page.inner_text("body")[:4000] + "\n\nERRORS:\n" + "\n".join(errors))
                    raise
                page.wait_for_timeout(1500)
                page.screenshot(path=str(out / "1-unified-sidebar.png"))
                sidebar = page.locator("aside, nav, .es-sidebar-refined").first.inner_text()
                body = page.inner_text("body")
                checks["no Chat / Agents / Code switch"] = page.locator('[role="tablist"][aria-label="Environment"]').count() == 0
                checks["one list: Echo, project and Jarvis conversations"] = all(t in body for t in ("Week 53 parser", "Release notes for 11.14", "Jarvis"))
                checks["rows say who answers and the project"] = "Echo · work" in body
                checks["filters shown"] = page.locator(".cl-head option").all_inner_texts()[:3] == ["Everyone", "Only Echo", "Other agents"]
                checks["Agents is a page, not a second list"] = page.locator(".es-nav-item", has_text="Agents").count() == 1 and page.locator("#es-sec-agents").count() == 0

                page.locator(".cl-head select").select_option("agents")
                page.wait_for_timeout(400)
                listed = page.locator("#es-sec-chats").inner_text()
                checks["Agents filter shows only agent conversations"] = "Jarvis" in listed and "Week 53 parser" not in listed
                page.screenshot(path=str(out / "2-agents-filter.png"))
                page.locator(".cl-head select").select_option("all")
                page.wait_for_timeout(400)

                page.locator("#es-sec-chats .cl-open", has_text="Week 53 parser").first.click()
                page.wait_for_selector(".es-identity", timeout=20000)
                page.wait_for_timeout(1200)
                identity = page.locator(".es-identity").inner_text()
                notes["echo header"] = identity
                checks["header: Echo, model, project, approvals"] = all(t in identity for t in ("Echo", "work", "Ask for risky actions"))
                checks["header names the model"] = MODEL.split("/")[-1][:10] in identity or "fake" in identity
                page.screenshot(path=str(out / "3-echo-conversation.png"))

                composer = page.locator("textarea").first
                composer.fill("does the fix cover 2032?")
                composer.press("Enter")
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline and not any("does the fix cover 2032?" in h for h in api.history(week)):
                    time.sleep(0.5)
                time.sleep(2)
                checks["a desktop message lands in the open conversation"] = any("does the fix cover 2032?" in h for h in api.history(week))
                checks["and in no other"] = not any("does the fix cover 2032?" in h for h in api.history(notes_thread))

                page.locator("#es-sec-chats .cl-open", has_text="Jarvis").first.click()
                page.wait_for_timeout(1500)
                identity = page.locator(".es-identity").inner_text() if page.locator(".es-identity").count() else ""
                notes["jarvis header"] = identity
                checks["header follows the agent: Jarvis"] = identity.startswith("Jarvis")
                page.screenshot(path=str(out / "4-jarvis-conversation.png"))

                # A conversation the terminal starts (the same API) shows up in the desktop list.
                tui = api.call("POST", "/threads", {"title": "Started in the terminal", "source": "web"})["thread_id"]
                api.say(tui, "hello from the terminal")
                page.wait_for_function("() => document.body.innerText.includes('Started in the terminal')", timeout=40000)
                checks["a terminal conversation appears in the desktop list"] = True

                # Attaching a folder asks about trust; Cancel attaches it read-only.
                page.locator("#es-sec-chats .cl-open", has_text="Release notes").first.click()
                page.wait_for_timeout(1000)
                second = tmp / "cwd" / "notes-folder"
                second.mkdir()
                asked: list[str] = []
                page.once("dialog", lambda dialog: (asked.append(dialog.message), dialog.dismiss()))
                # The native folder picker can't open in a headless browser, so only it is stubbed. The click, the
                # trust question and the attach request are the app's own.
                page.route("**/projects/pick-folder", lambda route: route.fulfill(
                    status=200, content_type="application/json", body=json.dumps({"path": str(second)})))
                page.locator(".composer-project-pick").click()
                button = page.locator(".nc-menu .nc-last")
                dropped = button.count() > 0
                if dropped:
                    button.click()
                page.wait_for_timeout(2500)
                checks["attaching a folder asks about trust"] = bool(asked) and "Let Echo work in" in asked[0]
                projects = api.call("GET", "/projects") or []
                projects = projects.get("items", projects) if isinstance(projects, dict) else projects
                stored = next((p for p in projects if str(p.get("workspace_root", "")).rstrip("/") == str(second)), None)
                notes["drop"] = f"dispatched={dropped} dialog={asked[:1]} stored={stored and stored.get('trust_state')}"
                checks["Cancel stores it read-only (untrusted)"] = bool(stored) and stored.get("trust_state") != "trusted"

                project_row(page, api, tmp, checks, notes, out)
                step_one(page, api, agents, room, checks, notes, out)

                page.set_viewport_size({"width": 390, "height": 844})
                page.wait_for_timeout(800)
                page.screenshot(path=str(out / "5-narrow.png"))
                if page.locator(".composer-echo").count():
                    checks["narrow: Echo is on the screen and beside the text"] = page.evaluate("""() => {
                      const e = document.querySelector('.composer-echo').getBoundingClientRect(), t = document.querySelector('.welcome-typewriter').getBoundingClientRect();
                      return e.right <= innerWidth && e.top >= t.bottom - 1 }""")
                checks["no page errors"] = not errors
                notes["page errors"] = " | ".join(errors[:3])
                browser.close()
        finally:
            for proc in procs:
                try:
                    os.killpg(proc.pid, signal.SIGTERM) if proc.args[0] == "npx" else proc.send_signal(signal.SIGTERM)
                except Exception:
                    pass
            for proc in procs:
                try:
                    proc.wait(timeout=20)
                except Exception:
                    proc.kill()
    (out / "checks.json").write_text(json.dumps({"checks": checks, "notes": notes}, indent=2))
    for name, ok in checks.items():
        print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    for name, text in notes.items():
        print(f"  note {name}: {text}")
    print(f"captures in {out}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
