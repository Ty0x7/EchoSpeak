import React, { useEffect, useState } from "react";
import { PixelSprite } from "../site/echo/PixelEcho";
import { creationRequest } from "../creations/api";
import { openDesktopExternalUrl, isDesktopRuntime } from "../desktop/bridge";
import { SecretField, Select } from "../settings/controls";
import type { SettingsMap } from "../settings/useSettings";
import { CLOUD, cloudOf, gb, pcFacts, running, suggestion } from "./firstStart";
import type { FirstModel } from "./useFirstModel";

const STAYS = "Free. What you write stays on this PC.";

function openLink(url: string) {
  if (isDesktopRuntime()) void openDesktopExternalUrl(url).catch(() => window.open(url, "_blank", "noopener"));
  else window.open(url, "_blank", "noopener");
}

function Card({ tag, title, children, actions }: { tag?: string; title: string; children: React.ReactNode; actions?: React.ReactNode }) {
  return <section className="fs-card" aria-label={title}>
    {tag ? <span className="setup-tag is-recommended">{tag}</span> : null}
    <h4>{title}</h4>
    {children}
    {actions ? <div className="fs-actions">{actions}</div> : null}
  </section>;
}

/** The one suggestion, or what is happening with it. */
function Suggested({ model, onKey }: { model: FirstModel; onKey(): void }) {
  const { look, state, name, message } = model;
  if (state === "ready") return <Card tag="Ready" title={name}><p role="status">Echo can answer with this model.</p></Card>;
  if (state === "checking") return <Card title={name}><p role="status">Waiting for its first answer. The first time can take a few minutes.</p><span className="fs-bar is-waiting" aria-hidden><i /></span></Card>;
  if (state === "failed") return <Card title={`${name} didn't answer`} actions={<button type="button" className="es-btn es-btn-primary" onClick={model.again}>Try again</button>}>
    <p role="alert">Close other heavy programs and try again, or choose something else under Other ways.</p>{message ? <small className="fs-detail">{message}</small> : null}</Card>;
  if (!look) return <Card title="Looking at your PC…"><p role="status">{model.lookError ? "I couldn't look at this PC. Try again, or restart EchoSpeak." : "One moment."}</p>
    {model.lookError ? <div className="fs-actions"><button type="button" className="es-btn" onClick={() => void model.refresh()}>Try again</button></div> : null}</Card>;

  const { best, download, program, job } = look;
  const error = message ? <p role="alert">{message}</p> : null;
  switch (suggestion(look)) {
    case "job": {
      const active = running(job);
      const label = download?.model === job!.model ? download.label : job!.model;
      const size = download?.model === job!.model ? download.size_gb : 0;
      return <Card title={active ? `Downloading ${label}` : label} actions={active
        ? <button type="button" className="es-btn" disabled={job!.status !== "downloading"} onClick={() => void model.stop()}>Stop</button>
        : <button type="button" className="es-btn es-btn-primary" onClick={() => void model.download()}>Continue the download</button>}>
        <p role="status">{active ? "You can go on with the next step." : job!.detail}</p>
        {active ? <><progress max={1} value={job!.progress || undefined} aria-label="Download" />
          <small className="fs-detail">{size && job!.progress ? `${gb(job!.progress * size)} of ${gb(size)}` : job!.detail}</small></> : null}{error}
      </Card>;
    }
    case "use": return <Card tag="Already on this PC" title={best!.model} actions={<button type="button" className="es-btn es-btn-primary" onClick={() => void model.useLocal(best!)}>Use this model</button>}>
      <p>In {best!.program}{best!.size_gb ? `, ${gb(best!.size_gb)}` : ""}. Nothing to download. {STAYS}</p>{error}</Card>;
    case "download": return <Card tag="Best fit for this PC" title={download!.label} actions={<button type="button" className="es-btn es-btn-primary" onClick={() => void model.download()}>Download {gb(download!.size_gb)}</button>}>
      <p>{download!.about} {STAYS}</p><small className="fs-detail">Licence: {download!.licence}. {program.name} downloads and runs it.</small>{error}</Card>;
    case "open-program": return <Card title={`Open ${program.name}`} actions={<button type="button" className="es-btn es-btn-primary" onClick={() => void model.refresh()}>Check again</button>}>
      <p>It is on this PC but not running. {program.id === "lmstudio" ? "Turn on its local server too (Developer tab). " : ""}Open it, and I'll notice by myself.</p></Card>;
    case "get-program": return <Card tag="Best fit for this PC" title={`${download!.label}, with ${program.name}`} actions={<button type="button" className="es-btn es-btn-primary" onClick={() => openLink(program.url)}>Get {program.name}</button>}>
      <p>{program.name} is a free program that runs models. Install it and come back: I'll notice by myself. Then I'll ask before downloading the model ({gb(download!.size_gb)}).</p>
      <small className="fs-detail">{STAYS}</small></Card>;
    default: return <Card title="Use your own cloud key" actions={<button type="button" className="es-btn es-btn-primary" onClick={onKey}>Add a key</button>}>
      <p>{look.download_problem} A cloud model works on any PC with internet.</p></Card>;
  }
}

/** The person's own key with a provider: what it costs and where messages go, before anything is saved. */
function CloudKey({ s, save, apiBase, model }: { s: SettingsMap; save(patch: SettingsMap): Promise<void>; apiBase: string; model: FirstModel }) {
  const [provider, setProvider] = useState(cloudOf(s));
  const [models, setModels] = useState<{ id: string; chat: boolean }[]>([]);
  const [note, setNote] = useState("");
  const [picked, setPicked] = useState("");
  const hasKey = Boolean(s[provider]?.api_key);
  const label = CLOUD.find(row => row.value === provider)?.label || provider;
  const chosen = picked || String(s[provider]?.model || "");
  useEffect(() => {
    let current = true;
    setModels([]); setNote("");
    if (hasKey) void creationRequest(apiBase, `/provider/models?provider=${provider}`).then(data => {
      if (!current) return;
      const rows = data.catalog?.length ? data.catalog : (data.models || []).map((id: string) => ({ id, chat: true }));
      setModels(rows.filter((row: { chat: boolean }) => row.chat));
      if (!rows.length) setNote(String(data.message || `${label} gave no list of models. Check the key and your internet.`));
    }).catch(e => { if (current) setNote(e instanceof Error ? e.message : String(e)); });
    return () => { current = false; };
  }, [apiBase, provider, hasKey, s[provider]?.api_key]);
  const options = models.map(row => ({ value: row.id, label: row.id }));
  return <div className="fs-key" id="fs-key">
    <p><strong>This costs money.</strong> {label} bills your account for what Echo uses, and gets your messages and the files Echo reads.</p>
    <label>Provider<Select wide value={provider} options={CLOUD} onChange={value => { setProvider(value); setPicked(""); }} /></label>
    <label>API key<SecretField isSet={hasKey} placeholder={`Paste your ${label} key`} onCommit={value => void save({ [provider]: { api_key: value } })} /></label>
    {hasKey ? <label>Model<Select wide value={chosen} options={options.length ? [...(chosen ? [] : [{ value: "", label: "Choose a model" }]), ...options] : [{ value: chosen, label: chosen || "Loading the list…" }]} onChange={setPicked} /></label> : null}
    {note ? <p role="alert">{note}</p> : null}
    <button type="button" className="es-btn" disabled={!hasKey || !chosen || model.state === "checking"} onClick={() => void model.useCloud(provider, chosen)}>Use this model</button>
    <small className="fs-detail">Echo sends one short test first.</small>
  </div>;
}

export function ModelStep({ s, save, apiBase, model, welcome }: { s: SettingsMap; save(patch: SettingsMap): Promise<void>; apiBase: string; model: FirstModel; welcome: boolean }) {
  const [more, setMore] = useState(false);
  const { look } = model;
  const busy = model.state === "checking";
  const shown = look ? suggestion(look) : "key";
  const others = (look?.models || []).filter(row => model.state !== "none" ? row.model !== model.name : !(shown === "use" && row.model === look?.best?.model && row.provider === look?.best?.provider));
  const canDownload = look?.download && !look.download_problem && look.program.running && !running(look.job) && (model.state !== "none" || shown === "use")
    && !look.models.some(row => row.model === look.download!.model);
  const showKey = () => { setMore(true); window.setTimeout(() => document.getElementById("fs-key")?.querySelector("select")?.focus(), 60); };
  return <div className="fs-step">
    <div className="fs-hello">
      <span className="fs-echo px" data-mood={busy || running(look?.job || null) ? "stand" : "rest"} aria-hidden><span className="px-jump"><PixelSprite /></span><span className="px-shadow" /></span>
      <div><h3>{welcome ? "Hi, I'm Echo. Let's pick my model." : "Echo's model"}</h3>
        <p>A model is the part that thinks. {!welcome || !look ? "" : shown === "key" ? "I looked at your PC first." : "I looked at your PC and picked one that fits."}</p></div>
    </div>
    {look ? <ul className="fs-facts" aria-label="Your PC">{pcFacts(look.pc).map(fact => <li key={fact}>{fact}</li>)}</ul> : null}
    <Suggested model={model} onKey={showKey} />
    <button type="button" className="fs-more" aria-expanded={more} onClick={() => setMore(!more)}>Other ways</button>
    {more ? <div className="fs-others">
      {others.map(row => <div className="fs-row" key={row.provider + row.model}><span><strong>{row.model}</strong><small>In {row.program}{row.size_gb ? `, ${gb(row.size_gb)}` : ""}</small></span>
        <button type="button" className="es-btn es-btn-sm" disabled={busy} onClick={() => void model.useLocal(row)}>Use</button></div>)}
      {canDownload ? <div className="fs-row"><span><strong>{look!.download!.label}</strong><small>The best fit for this PC. {gb(look!.download!.size_gb)} to download, {look!.download!.licence} licence.</small></span>
        <button type="button" className="es-btn es-btn-sm" disabled={busy} onClick={() => { model.forget(); void model.download(); }}>Download</button></div> : null}
      <CloudKey s={s} save={save} apiBase={apiBase} model={model} />
    </div> : null}
  </div>;
}
