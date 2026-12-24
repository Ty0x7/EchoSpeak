import React, { useCallback, useEffect, useState } from "react";
import { Group, Row, Toggle } from "../settings/controls";
import type { SettingsMap } from "../settings/useSettings";
import { creationRequest, gb, type PicturesStatus } from "./api";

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
    {running && install && <><progress max={install.total || 1} value={install.downloaded} aria-label="Picture maker download" /><p role="status">Downloading the picture maker: {gb(install.downloaded)} of {gb(install.total)} GB</p></>}
    {(error || (!running && install?.error)) && <p role="alert">{error || install?.error}</p>}
  </Group>;
}
