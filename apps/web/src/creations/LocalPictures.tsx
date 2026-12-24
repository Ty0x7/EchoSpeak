import React, { useCallback, useEffect, useState } from "react";
import { Group, Row, Toggle } from "../settings/controls";
import type { SettingsMap } from "../settings/useSettings";
import { creationRequest, gb, type PictureLora, type PicturesStatus } from "./api";

/** Pictures made on this PC (preview, off by default): the models, what each one needs, and downloads. */
export function LocalPictures({ s, save, apiBase }: { s: SettingsMap; save(patch: SettingsMap): Promise<void>; apiBase: string }) {
  const [pictures, setPictures] = useState<PicturesStatus | null>(null);
  const [error, setError] = useState("");
  const [agreed, setAgreed] = useState<Record<string, boolean>>({});
  const on = Boolean(s.local_pictures_enabled);
  const send = useCallback(async (path: string, body?: unknown) => {
    try { setPictures(await creationRequest(apiBase, `/creations/pictures${path}`, path ? "POST" : "GET", body)); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  }, [apiBase]);
  useEffect(() => { void send(""); }, [send, on]);
  const running = Boolean(pictures?.install.running);
  useEffect(() => { if (!running) return; const timer = setInterval(() => void send(""), 1500); return () => clearInterval(timer); }, [running, send]);
  const install = pictures?.install;
  return <Group title="Pictures on this PC (preview)" description="Echo makes the picture itself. Free, and nothing is uploaded. When there isn't room for both, the chat model steps aside and comes back after. Requests are checked, but finished pictures aren't checked yet, so this is off until you turn it on. Nothing is downloaded until you press Download.">
    <Row label="Make pictures on this PC"><Toggle label="Make pictures on this PC" checked={on} onChange={value => void save({ local_pictures_enabled: value })} /></Row>
    {on && pictures && !pictures.supported && <p role="status">{pictures.reason}</p>}
    {on && pictures?.supported && install && pictures.models.map(m => {
      const busy = running && install.model === m.id;
      const kept = !m.installed && m.removable_bytes > 0;
      const facts = [m.recommended && "Recommended.", !m.tested && "Not tested here yet.", m.fits].filter(Boolean).join(" ");
      return <Row key={m.id} label={m.label} help={<>By {m.maker}. {facts}<br />{m.license.summary} <a href={m.license.url} target="_blank" rel="noreferrer">{m.license.name}</a>
        {m.license.policy && <> · <a href={m.license.policy} target="_blank" rel="noreferrer">Usage policy</a></>}
        {m.license.page && <> · <a href={m.license.page} target="_blank" rel="noreferrer">The maker's page</a></>}
        {m.license.copy && <><br />{m.license.copy}</>}
        {!m.installed && <><br />Download: {gb(m.download_bytes)} GB. You have {gb(pictures.free_bytes)} GB free.</>}
        {m.license.notice && <><br /><small>{m.license.notice}</small></>}
        {!m.installed && m.license.confirm && <><br /><label><input type="checkbox" checked={Boolean(agreed[m.id])} onChange={e => setAgreed(v => ({ ...v, [m.id]: e.target.checked }))} /> {m.license.confirm}</label></>}</>}>
        <div className="creation-actions" style={{ marginTop: 0 }}>
        {m.installed && (pictures.current === m.id ? <span>In use</span> : <button className="es-btn es-btn-sm" onClick={() => void send("/choose", { model: m.id })}>Use this one</button>)}
        {busy ? <button className="es-btn es-btn-sm" onClick={() => void send("/cancel")}>Stop</button>
          : !m.installed && <button className="es-btn es-btn-sm" disabled={running || Boolean(m.license.confirm && !agreed[m.id])} onClick={() => void send("/install", { model: m.id, accept_license: Boolean(agreed[m.id]) })}>{kept ? "Continue" : "Download"}</button>}
        {(m.installed || kept) && !busy && <button className="es-btn es-btn-sm" disabled={running} onClick={() => { if (window.confirm(`Remove ${m.label}? This frees ${gb(m.removable_bytes)} GB. Your pictures stay.`)) void send("/remove", { model: m.id }); }}>Remove</button>}
        </div>
      </Row>;
    })}
    {on && pictures?.supported && <Loras pictures={pictures} send={send} />}
    {running && install && <><progress max={install.total || 1} value={install.downloaded} aria-label="Picture maker download" /><p role="status">Downloading the picture maker: {gb(install.downloaded)} of {gb(install.total)} GB</p></>}
    {(error || (!running && install?.error)) && <p role="alert">{error || install?.error}</p>}
  </Group>;
}

const mb = (bytes: number) => `${Math.max(1, Math.round(bytes / 1e6))} MB`;

/** Style add-ons the person downloaded: link one, switch it on, set how strong it is. The files stay where they are. */
function Loras({ pictures, send }: { pictures: PicturesStatus; send(path: string, body?: unknown): Promise<void> }) {
  const [path, setPath] = useState("");
  const change = (lora: PictureLora, patch: Partial<Pick<PictureLora, "on" | "strength" | "trigger">>) => void send("/loras", { action: "change", name: lora.id, ...patch });
  return <>
    <Row label="LoRAs" help={<>Small add-ons that teach Z-Image a style. Download one yourself, then add it here or tell Echo "I downloaded a LoRA". Up to 3 work together. Echo can't see what a LoRA was trained on, so only use ones you trust.</>}>
      <button className="es-btn es-btn-sm" onClick={() => void send("")}>Look in Downloads</button>
    </Row>
    {pictures.found_loras.map(found => <Row key={found.path} label={found.name} help={`In Downloads, ${mb(found.size_bytes)}. Not added yet.`}>
      <button className="es-btn es-btn-sm es-btn-primary" onClick={() => void send("/loras", { action: "add", path: found.path })}>Add</button>
    </Row>)}
    {pictures.loras.map(lora => <Row key={lora.id} label={lora.name} help={<>{lora.missing ? "The file is gone. Put it back or remove this one." : mb(lora.size_bytes)}
      <br /><label>Trigger words <input className="st-input" key={lora.trigger} defaultValue={lora.trigger} placeholder="Words its maker says to use" maxLength={200} aria-label={`Trigger words for ${lora.name}`} onBlur={e => { if (e.target.value.trim() !== lora.trigger) change(lora, { trigger: e.target.value }); }} /></label></>}>
      <div className="creation-actions" style={{ marginTop: 0, alignItems: "center" }}>
        <label className="st-row-help">Strength <input type="range" key={lora.strength} min={0.1} max={2} step={0.1} defaultValue={lora.strength} aria-label={`Strength of ${lora.name}`}
          onPointerUp={e => change(lora, { strength: Number(e.currentTarget.value) })} onKeyUp={e => change(lora, { strength: Number(e.currentTarget.value) })} /> {lora.strength}</label>
        <Toggle label={`Use ${lora.name}`} checked={lora.on} onChange={value => change(lora, { on: value })} />
        <button className="es-btn es-btn-sm" onClick={() => void send("/loras", { action: "remove", name: lora.id })}>Remove</button>
      </div>
    </Row>)}
    <Row label="Add from another folder">
      <div className="creation-actions" style={{ marginTop: 0 }}>
        <input className="st-input" value={path} onChange={e => setPath(e.target.value)} placeholder="Path to a .safetensors file" aria-label="Path to a LoRA file" />
        <button className="es-btn es-btn-sm" disabled={!path.trim()} onClick={() => void send("/loras", { action: "add", path }).then(() => setPath(""))}>Add</button>
      </div>
    </Row>
  </>;
}
