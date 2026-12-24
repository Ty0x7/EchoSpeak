import React, { useRef, useState } from "react";
import ReactDOM from "react-dom/client";
import "../../theme/tokens.css";
import "../../theme/blueprint.css";
import { globalCss } from "../../app/globalCss";
import leanCss from "../../lean/lean.css?inline";
import settingsCss from "../../settings/settings.css?inline";
import workspaceCss from "../../theme/workspace.css?inline";
import { installThemeSync } from "../../theme/theme";
import { WelcomeTitle } from "../../dashboard/WelcomeTitle";
import { FirstRunSetup } from "../FirstRunSetup";
import { StarterJobs } from "../StarterJobs";
import { fakeBackend, PCS } from "./fakeBackend";
import "./demo.css";

/* The real first-start screens on a made-up backend: no server, no model program and no saved settings are touched.
   Run `npm run dev` and open /first-start-demo.html. `?pc=` picks the PC. Not part of any build. */
const API = "http://made-up.invalid";
const kind = new URLSearchParams(window.location.search).get("pc") || "card";
const answer = fakeBackend(PCS[kind] ? kind : "card");
const realFetch = window.fetch.bind(window);
window.fetch = async (input, init) => {
  const url = input instanceof Request ? input.url : String(input);
  if (url.startsWith("/") || url.startsWith(window.location.origin)) return realFetch(input, init);
  const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
  const [status, data] = await answer(url.replace(API, ""), (init?.method || "GET").toUpperCase(), body);
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
};
installThemeSync();

function Demo() {
  const [text, setText] = useState("");
  const [chat, setChat] = useState(0);
  const box = useRef<HTMLTextAreaElement>(null);
  return <div className="demo">
    <nav aria-label="Made-up PCs"><strong>Made-up data</strong>
      <select aria-label="Which PC" value={kind} onChange={e => { window.location.search = `?pc=${e.target.value}`; }}>{Object.entries(PCS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select>
      <button type="button" className="es-btn es-btn-sm" onClick={() => window.dispatchEvent(new Event("echospeak:open-setup"))}>Open setup</button>
    </nav>
    <div className="echo-root demo-app">
      <style>{globalCss}</style><style>{leanCss}</style><style>{settingsCss}</style><style>{workspaceCss}</style>
      <div className="demo-chat"><div className="conversation-welcome"><WelcomeTitle text="What should Echo do?" /></div>
        <textarea ref={box} aria-label="Message" rows={3} placeholder="Message Echo" value={text} onChange={e => setText(e.target.value)} />
        {text ? null : <StarterJobs key={chat} apiBase={API} onPick={value => { setText(value); box.current?.focus(); }} />}
      </div>
      <FirstRunSetup apiBase={API} onReady={() => setChat(value => value + 1)} />
    </div>
  </div>;
}

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(<Demo />);
